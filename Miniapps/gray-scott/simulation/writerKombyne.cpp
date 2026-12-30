#include "writerKombyne.h"

#include <chrono>
#include <vector>

#include "stop_if_any_rank_failed.h"

#ifdef GS_KOMBYNE_STUB
#include <cstdlib>
#include <dlfcn.h>
#include <filesystem>
#include <link.h>
#include <strings.h>

// In the stub (its header misspells the name): opens the library and looks up
// every function; 0 when all are there. kb_initialize calls it again, which
// then does nothing.
extern "C" int kombyne_initialize(void);

std::string WriterKombyne::loadError()
{
    // The stub's own switch: with it set, kb_initialize loads nothing.
    const char *enabled = std::getenv("KB_ENABLED");
    if (enabled && (std::string(enabled) == "0" || strcasecmp(enabled, "false") == 0))
        return "output_type \"kombyne\" but KB_ENABLED=" + std::string(enabled) + " turns Kombyne off";
    // Same name and flags as the stub. Left open: the stub loads it next.
    if (!dlopen("libkombyne.so", RTLD_NOW | RTLD_LOCAL))
    {
        const char *why = dlerror();
        return "cannot load libkombyne.so (" + std::string(why ? why : "no reason given") +
               "); add its directory to LD_LIBRARY_PATH";
    }
    // Before any rank calls kb_initialize: there, a rank whose library lacks a
    // function would return while the others wait for it.
    if (kombyne_initialize() != 0)
        return "libkombyne.so lacks functions of the Kombyne API";
    return "";
}

std::string WriterKombyne::libraryPath()
{
    // RTLD_NOLOAD: only the copy that is already loaded.
    void *handle = dlopen("libkombyne.so", RTLD_NOW | RTLD_LOCAL | RTLD_NOLOAD);
    if (!handle)
        return "";
    std::string path;
    struct link_map *map = nullptr;
    if (dlinfo(handle, RTLD_DI_LINKMAP, &map) == 0 && map && map->l_name)
        path = map->l_name;
    dlclose(handle);
    std::error_code ec;
    const std::filesystem::path real = std::filesystem::canonical(path, ec);
    return ec ? path : real.string();
}
#endif

WriterKombyne::WriterKombyne() = default;
WriterKombyne::~WriterKombyne() = default;

void WriterKombyne::CreateWriter(const Settings &_settings, const GrayScott &sim, MPI_Comm comm, int rank)
{
    settings = _settings;
    m_comm = comm;
    m_ghosts.build(sim);
    m_x = gs_mesh::axis_points(sim.offset_x, sim.size_x);
    m_y = gs_mesh::axis_points(sim.offset_y, sim.size_y);
    m_z = gs_mesh::axis_points(sim.offset_z, sim.size_z);

    MPI_Comm split_comm;
    kb_role role;
    const kb_return status = kb_initialize(comm, "producer", "Gray-Scott Kombyne Producer",
                                           KB_ROLE_SIMULATION_AND_ANALYSIS, 0, 0, "session.txt",
                                           &split_comm, &role);
    stop_if_any_rank_failed(status == KB_RETURN_OKAY ? "" : "kb_initialize failed; see Kombyne's message above",
                            comm, rank);
}

void WriterKombyne::open(const std::string &fname, bool append, int rank)
{
    vtkLog(INFO, "Initializing Kombyne Session");

    // Allocate the pipeline collection
    m_pipeline_collection = kb_pipeline_collection_alloc();

    // main.cpp has already checked that the file is set and readable.
    const std::string &script_path = settings.kombynelite_script_path;
    kb_pipeline_collection_set_filename(m_pipeline_collection, script_path.c_str());
    const kb_return status = kb_pipeline_collection_initialize(m_pipeline_collection);
    stop_if_any_rank_failed(status == KB_RETURN_OKAY ? "" : "Kombyne could not load the pipeline file \"" + script_path + "\"",
                            m_comm, rank);
}

void WriterKombyne::write(int step, const GrayScott &sim, int rank, int numRanks)
{
    if (m_pipeline_collection == KB_HANDLE_NULL)
        return;

    // 1. I/O Control Variables
    int input_step = step;
    int output_step = input_step;

    if (settings.overwrite_last_step)
    {
        output_step = 0;
        if (rank == 0)
            vtkLog(INFO, "Kombyne: Executing OVERWRITE step " << input_step << " (Output Index: 0)");
    }
    else
    {
        if (rank == 0)
            vtkLog(INFO, "Kombyne: Co-processing data for step " << input_step);
    }

    bool is_plot_step = (step >= settings.burn_in_steps && step % settings.plotgap == 0);
    if (!is_plot_step)
        return;

    // --- DATA PACKAGING (#23) ---
    // Same geometry and ownership as the shared Blueprint description
    // (mesh_blueprint.h), in Kombyne's own objects: a rectilinear grid over
    // the full ghosted array, u and v borrowed (KB_MEM_BORROW, no copy), and
    // the low-halo cells masked as ghosts in Kombyne's convention (0 =
    // ghost). The caller has refreshed the halo. The old adaptor copied u
    // and v without halos and built explicit per-point coordinates, which
    // left a one-cell gap between ranks.
    using clock = std::chrono::steady_clock;
    const auto t0 = clock::now();
    const AllocSnapshot wrap_alloc;

    auto pipeline_data = kb_pipeline_data_alloc();
    kb_pipeline_data_set_promises(pipeline_data, KB_PROMISE_STATIC_FIELDS);

    const int px = static_cast<int>(sim.size_x + 2);
    const int py = static_cast<int>(sim.size_y + 2);
    const int pz = static_cast<int>(sim.size_z + 2);
    const int npts = px * py * pz;
    const int ncells = (px - 1) * (py - 1) * (pz - 1);

    auto rgrid = kb_rgrid_alloc();
    const int dims[3] = {px, py, pz};
    kb_rgrid_set_dims(rgrid, dims);

    auto hx = kb_var_alloc();
    auto hy = kb_var_alloc();
    auto hz = kb_var_alloc();
    kb_var_setd(hx, KB_MEM_BORROW, 1, px, m_x.data());
    kb_var_setd(hy, KB_MEM_BORROW, 1, py, m_y.data());
    kb_var_setd(hz, KB_MEM_BORROW, 1, pz, m_z.data());
    kb_rgrid_set_coords(rgrid, hx, hy, hz);

    auto hghost = kb_var_alloc();
    kb_var_setuc(hghost, KB_MEM_BORROW, 1, ncells, m_ghosts.kombyne_cells.data());
    kb_rgrid_set_ghost_cells(rgrid, hghost);

    auto fields = kb_fields_alloc();
    auto var_u = kb_var_alloc();
    auto var_v = kb_var_alloc();
    // Kombyne only reads them; its API takes non-const.
    kb_var_setd(var_u, KB_MEM_BORROW, 1, npts, const_cast<double *>(sim.u_ghost().data()));
    kb_var_setd(var_v, KB_MEM_BORROW, 1, npts, const_cast<double *>(sim.v_ghost().data()));
    kb_fields_add_var(fields, "U", KB_CENTERING_POINTS, var_u);
    kb_fields_add_var(fields, "V", KB_CENTERING_POINTS, var_v);
    kb_rgrid_set_fields(rgrid, fields);

    const double time = static_cast<double>(input_step) * settings.dt;
    kb_pipeline_data_add(pipeline_data, rank, numRanks, output_step, time, (kb_mesh_handle)rgrid);
    const auto t1 = clock::now();
    // Kombyne has no getter for a variable's pointer; KB_MEM_BORROW is the
    // API's zero-copy guarantee, so there is nothing further to compare.
    phases.wrap_allocs = wrap_alloc.delta_calls();
    phases.wrap_alloc_bytes = wrap_alloc.delta_bytes();

    // Execute (Kombyne's own output happens inside).
    const kb_return status = kb_simulation_execute(m_pipeline_collection, pipeline_data, KB_HANDLE_NULL);
    if (status != KB_RETURN_OKAY)
    {
        // One string, so ranks that fail together do not split each other's message.
        std::cerr << "[gray-scott rank " + std::to_string(rank) + "] Kombyne execute failed at step " +
                         std::to_string(step) + "; see Kombyne's message above. Stopping the run.\n"
                  << std::flush;
        MPI_Abort(MPI_COMM_WORLD, 1);
    }
    const auto t2 = clock::now();

    kb_pipeline_data_free(pipeline_data);

    phases.wrap_s = std::chrono::duration<double>(t1 - t0).count();
    phases.execute_s = std::chrono::duration<double>(t2 - t1).count();
    phases.io_s = 0.0;
    phases.split = true;
}

void WriterKombyne::close(int rank)
{
    vtkLog(INFO, "Finalizing Kombyne Session");
    if (m_pipeline_collection != KB_HANDLE_NULL)
    {
        kb_pipeline_collection_free(m_pipeline_collection);
        m_pipeline_collection = KB_HANDLE_NULL;
    }
    kb_finalize();
}

void WriterKombyne::printSelf()
{
    vtkLog(INFO, "This is writer type Kombyne");
}
