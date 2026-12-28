#include <fstream>
#include <iostream>
#include <sstream>
#include <cstdint>
#include <vector>
#include <string>
#include <functional>
#include <memory>
#include <mpi.h>
#include <filesystem>

#include <sys/resource.h>

#include "../../gray-scott/common/timer.hpp"
#include "gray-scott.h"
#include "stop_if_any_rank_failed.h"
#include "writer.h"
#include "writerType.h"

#ifdef USE_ADIOS2
#include "restart.h"
#endif

#include "../../gray-scott/common/perf_logger.hpp"
#include "../../gray-scott/common/run_metadata.hpp"
#include "../../gray-scott/common/alloc_count.hpp"
#include "../../gray-scott/common/reader_done_marker.hpp"
#include "../../gray-scott/common/teardown_guard.hpp"
#include "../../gray-scott/common/startup_marks.hpp"
#include "json.hpp"

int unknownArg = 0;
std::string fileName = "";
std::string loggingLevel = "INFO";

// print program usage message to user
void printUsage(int argc, char **argv, int rank, int numTasks)
{
    if (rank == 0)
    {
        fprintf(stderr,
                "\n\tUSAGE: %s \n"
                "\t\tRequired Arguments:\n"
                "\t\t\t--settings-file=<path+file>\n"
                "\t\tAdditional Arguments:\n"
                "\t\t\t--logging-level=<string> (default INFO [OFF, ERROR, WARNING, INFO, TRACE, INVALID])\n"
                "\t\t\t--help || --h || -h\n\n",
                argv[0]);
        printf("\n\t--Ran with :: Number of tasks=%d--\n\n", numTasks);
    }
    MPI_Abort(MPI_COMM_WORLD, -1);
}

// output_type values this binary can run, from the same macros as the
// writer selection below, and the CMake option that adds each optional one.
struct OutputTypeInfo
{
    const char *name;
    const char *cmake_option; // nullptr: always built
    bool built;
};

static const std::vector<OutputTypeInfo> &output_types()
{
    static const std::vector<OutputTypeInfo> types = {
        {"none", nullptr, true},
        {"pvti", nullptr, true},
#ifdef USE_ASCENT
        {"ascent", "ENABLE_ASCENT", true},
#else
        {"ascent", "ENABLE_ASCENT", false},
#endif
#ifdef USE_CATALYST
        {"catalyst_io", "ENABLE_CATALYST", true},
        {"catalyst_insitu", "ENABLE_CATALYST", true},
#else
        {"catalyst_io", "ENABLE_CATALYST", false},
        {"catalyst_insitu", "ENABLE_CATALYST", false},
#endif
#ifdef USE_ADIOS2
        {"adios", "ENABLE_ADIOS2", true},
#else
        {"adios", "ENABLE_ADIOS2", false},
#endif
#ifdef USE_KOMBYNE
        {"kombyne", "ENABLE_KOMBYNELITE", true},
#else
        {"kombyne", "ENABLE_KOMBYNELITE=ON or ENABLE_KOMBYNE_STUB", false},
#endif
    };
    return types;
}

// Stop before the simulation allocates or reads a checkpoint when this
// binary cannot run the requested output_type. Every rank reads the same
// settings, so every rank reaches the same verdict; rank 0 explains it.
static void check_output_type(const std::string &output_type, MPI_Comm app_comm, int rank)
{
    std::string built;
    const OutputTypeInfo *match = nullptr;
    for (const auto &t : output_types())
    {
        if (t.built)
            built += (built.empty() ? "" : ", ") + std::string(t.name);
        if (output_type == t.name)
            match = &t;
    }
    if (match && match->built)
        return;
    if (rank == 0)
    {
        if (output_type.empty())
            std::cerr << "Error: output_type not set.";
        else if (match)
            std::cerr << "Error: output_type \"" << output_type << "\" needs a build configured with "
                      << match->cmake_option << "=ON; this one was not.";
        else
            std::cerr << "Error: unknown output_type \"" << output_type << "\".";
        std::cerr << " This binary supports: " << built << "." << std::endl;
    }
    // Let rank 0 finish writing before any rank's abort ends the job. Only the
    // simulation's ranks get here (an in transit reader may share the world).
    MPI_Barrier(app_comm);
    MPI_Abort(MPI_COMM_WORLD, 1);
}

// The Catalyst implementation must be one the writer knows, and AdiosCatalyst
// needs its ADIOS2 XML (#221). Checked here, before any allocation, for the
// same reason as check_output_type: a mistake found inside catalyst_initialize
// costs a whole job and reads as a Catalyst failure.
static void check_catalyst_implementation(const Settings &s, MPI_Comm app_comm, int rank)
{
    if (s.output_type != "catalyst_io" && s.output_type != "catalyst_insitu")
        return;
    std::string error;
    if (s.catalyst_implementation != "paraview" && s.catalyst_implementation != "adios")
        error = "unknown catalyst_implementation \"" + s.catalyst_implementation +
                "\" (use \"paraview\" or \"adios\")";
    else if (s.catalyst_implementation == "adios" && s.adios_config.empty())
        error = "catalyst_implementation \"adios\" needs adios_config (the ADIOS2 XML shared with AdiosReplay)";
    else if (s.catalyst_implementation == "adios" && !std::ifstream(s.adios_config).good())
        error = "catalyst_implementation \"adios\": adios_config \"" + s.adios_config + "\" cannot be read";
    // adios_config is read on each rank's own view of the file system.
    stop_if_any_rank_failed(error, app_comm, rank);
}

#ifdef USE_KOMBYNE
// Kombyne needs its pipeline file, and a stub build needs libkombyne.so at run
// time. Without this check the run finished with exit code 0 and no output.
static void check_kombyne(const Settings &s, MPI_Comm app_comm, int rank)
{
    if (s.output_type != "kombyne")
        return;
    std::string error;
    if (s.kombynelite_script_path.empty())
        error = "output_type \"kombyne\" needs kombynelite_script_path (the Kombyne pipeline file)";
    else if (!std::ifstream(s.kombynelite_script_path).good())
        error = "kombynelite_script_path \"" + s.kombynelite_script_path + "\" cannot be read";
#ifdef GS_KOMBYNE_STUB
    else
        error = WriterKombyne::loadError();
#endif
    stop_if_any_rank_failed(error, app_comm, rank);
}
#endif

// method to check user input args and set up the program
void checkArgs(int argc, char **argv, int rank, int numTasks)
{
    char repeatargs[2048];
    sprintf(repeatargs, "\n\tRunning %s with:\n", argv[0]);

    char unrecognizedArgs[2048];
    sprintf(unrecognizedArgs, "\n\t!!WARNING!! Passed unrecognized argument:\n");

    for (int i = 1; i < argc; i++)
    {
        std::string longvarNm(argv[i]);
        std::string optionName = longvarNm.substr(0, longvarNm.find("=", 1, 1) + 1);
        std::string optionValue = longvarNm.substr(longvarNm.find("=", 1, 1) + 1, longvarNm.length());
        if (optionName == "")
            optionName = longvarNm;

        if (optionName == "--help" || optionName == "-h" || optionName == "--h")
        {
            printUsage(argc, argv, rank, numTasks);
        }
        else if (optionName == "--settings-file=")
        {
            fileName = optionValue;
            char str[1024];
            sprintf(str, "\t\t--settings-file=%s\n", optionValue.c_str());
            strcat(repeatargs, str);
        }
        else if (optionName == "--logging-level=")
        {
            loggingLevel = optionValue;
            char str[1024];
            sprintf(str, "\t\t--logging-level=%s\n", optionValue.c_str());
            strcat(repeatargs, str);
        }
        else
        {
            unknownArg = 1;
            char str[1024];
            sprintf(str, "\t\t%s\n", longvarNm.c_str());
            strcat(unrecognizedArgs, str);
        }
    }

    // test for required args
    if (fileName == "")
    {
        if (rank == 0)
        {
            if (unknownArg == 1)
                printf("%s\n", unrecognizedArgs);
            printf("\n\n\t-*-*-ERROR-*-*- \t%s\n", repeatargs);
            printUsage(argc, argv, rank, numTasks);
        }
        MPI_Abort(MPI_COMM_WORLD, -1);
    }
    else
    {
        if (rank == 0)
        {
            if (unknownArg == 1)
                printf("%s\n", unrecognizedArgs);
            printf("%s\n", repeatargs);
        }
    }
}

void print_settings(const Settings &s, int restart_step)
{
    std::cout << "grid:                 " << s.L << "x" << s.L << "x" << s.L << std::endl;
    if (restart_step > 0)
        std::cout << "restart:          from step " << restart_step << std::endl;
    else
        std::cout << "restart:              no" << std::endl;
    std::cout << "checkpoint:           " << (s.checkpoint ? "yes" : "no") << std::endl;
    if (s.checkpoint)
    {
        std::cout << "checkpoint_freq:      " << s.checkpoint_freq << std::endl;
        std::cout << "checkpoint_output:    " << s.checkpoint_output << std::endl;
    }
    std::cout << "steps:                " << s.steps << std::endl;
    std::cout << "burn_in_steps:        " << s.burn_in_steps << std::endl;
    std::cout << "plotgap:              " << s.plotgap << std::endl;
    std::cout << "F:                    " << s.F << std::endl;
    std::cout << "k:                    " << s.k << std::endl;
    std::cout << "dt:                   " << s.dt << std::endl;
    std::cout << "Du:                   " << s.Du << std::endl;
    std::cout << "Dv:                   " << s.Dv << std::endl;
    std::cout << "noise:                " << s.noise << std::endl;
    std::cout << "output_file_name:     " << s.output_file_name << std::endl;
    std::cout << "output_type:          " << s.output_type << std::endl;
    std::cout << "overwrite_last_step:  " << (s.overwrite_last_step ? "yes" : "no") << std::endl;
#ifdef USE_CATALYST
    std::cout << "catalyst_script_path: " << s.catalyst_script_path << std::endl;
    std::cout << "catalyst_lib_path:    " << s.catalyst_lib_path << std::endl;
    std::cout << "catalyst_implementation: " << s.catalyst_implementation << std::endl;
#endif
#ifdef USE_ADIOS2
    std::cout << "adios_config:         " << s.adios_config << std::endl;
    std::cout << "adios_span:           " << (s.adios_span ? "yes" : "no") << std::endl;
    std::cout << "adios_memory_selection: " << (s.adios_memory_selection ? "yes" : "no") << std::endl;
#endif
#ifdef USE_KOMBYNE
    std::cout << "kombynelite_script_path: " << s.kombynelite_script_path << std::endl;
#endif
}

void print_simulator_settings(const GrayScott &s)
{
    std::cout << "process layout:       " << s.npx << "x" << s.npy << "x" << s.npz << std::endl;
    std::cout << "local grid size:      " << s.size_x << "x" << s.size_y << "x" << s.size_z << std::endl;
}

int main(int argc, char **argv)
{
    // Start-up marks (#255): this one before anything else, so the time
    // from the job's launch to here is srun plus loading the libraries.
    gs::StartupMarks startup;
    startup.set(gs::StartupMarks::kProcessStart);
    int provided; // This will store the level of thread support MPI actually gave us
    MPI_Init_thread(&argc, &argv, MPI_THREAD_MULTIPLE, &provided);
    startup.set(gs::StartupMarks::kMpiInitDone);

    // Logic to get the application's color for splitting
    int mpi_split_color = 13; // Default to 13 for writer
    for (int i = 1; i < argc; ++i)
    {
        if (std::string(argv[i]) == "--mpi-split-color" && i + 1 < argc)
        {
            mpi_split_color = std::stoi(argv[i + 1]);
        }
    }

    MPI_Comm app_comm;
    MPI_Comm_split(MPI_COMM_WORLD, mpi_split_color, 0, &app_comm);
    startup.set(gs::StartupMarks::kCommSplitDone);

    int rank, procs, len;
    char my_hostname[MPI_MAX_PROCESSOR_NAME];
    MPI_Comm_rank(app_comm, &rank);
    MPI_Comm_size(app_comm, &procs);
    MPI_Get_processor_name(my_hostname, &len);

#ifdef USE_ADIOS2
    if (provided < MPI_THREAD_MULTIPLE)
    {
        if (rank == 0)
        {
            std::cerr << "Warning: MPI thread support level is insufficient for SST's MPI DataPlane." << std::endl;
        }
    }
#endif

    //----Test and then set args
    checkArgs(argc, argv, rank, procs);
    //--

    // vtk logger
    vtkLogger::Init(argc, argv);
    // Only show what we asked for on stderr:
    vtkLogger::SetStderrVerbosity(vtkLogger::ConvertToVerbosity(loggingLevel.c_str()));
    vtkLogger::SetThreadName("Rank_" + std::to_string(rank));

    // Only Rank 0 gets to write to write to reduce contention. Update this if you want to seee more
    if (rank == 0) {
        // Put every log message in "everything.log":
        vtkLogger::LogToFile("everything.log", vtkLogger::APPEND, vtkLogger::ConvertToVerbosity(loggingLevel.c_str()));
        // Only log INFO, WARNING, ERROR to "latest_readable.log":
        vtkLogger::LogToFile("latest_readable.log", vtkLogger::TRUNCATE, vtkLogger::VERBOSITY_INFO);
    }

    //----Print run setup info
    if (rank == 0)
    {
        printf("\t - Number of tasks=%d My rank=%d Running on %s\n", procs, rank, my_hostname);
    }
    //--

    Settings settings = Settings::from_json(fileName);
    check_output_type(settings.output_type, app_comm, rank);
    check_catalyst_implementation(settings, app_comm, rank);
#ifdef USE_KOMBYNE
    check_kombyne(settings, app_comm, rank);
#endif
    // The checkpoint test is completed % checkpoint_freq; zero would divide by zero.
    if (settings.checkpoint && settings.checkpoint_freq <= 0)
    {
        if (rank == 0)
            std::cerr << "Error: checkpoint is on but checkpoint_freq is " << settings.checkpoint_freq
                      << "; it must be positive." << std::endl;
        MPI_Abort(MPI_COMM_WORLD, 1);
    }
    GrayScott sim(settings, app_comm);
    sim.init();

    int restart_step = 0;
    double restart_read_s = 0.0; // slowest rank's checkpoint read (#78)
#ifdef USE_ADIOS2
    vtkLog(TRACE, "Setting up ADIOS2 for checkpointing");
    adios2::ADIOS adios(settings.adios_config, app_comm);
    adios2::IO io_ckpt = adios.DeclareIO("SimulationCheckpoint");

    if (settings.restart)
    {
        // Read through a separate IO with the same engine settings: the
        // attributes a read brings into an IO would otherwise suppress the
        // current run's (seed included) in every later checkpoint.
        adios2::IO io_restart = adios.DeclareIO("SimulationRestart");
        io_restart.SetEngine(io_ckpt.EngineType());
        io_restart.SetParameters(io_ckpt.Parameters());
        // Time the checkpoint read: at scale it can take minutes, and the
        // in transit reader must be willing to wait that long (#78).
        const double t_read0 = MPI_Wtime();
        restart_step = ReadRestart(app_comm, settings, sim, io_restart);
        double t_read = MPI_Wtime() - t_read0;
        MPI_Allreduce(&t_read, &restart_read_s, 1, MPI_DOUBLE, MPI_MAX, app_comm);
        sim.set_step(static_cast<std::uint64_t>(restart_step));
        vtkLog(INFO, "Restarting simulation from step " << restart_step);
        if (rank == 0)
            std::cout << "restart read:     " << restart_read_s << " s (slowest rank)" << std::endl;
    }
#endif
    // With or without a restart, after the set-up (settings, allocation,
    // ADIOS2) and the checkpoint read if there is one. Taken in one place,
    // so comm_split_done -> restart_read_done is always "set-up and read";
    // the next interval holds the backend's open (plus the logger's run
    // directory and create_writer, which have their own timers), and
    // restart_read_s gives the read alone.
    startup.set(gs::StartupMarks::kRestartReadDone);

    // ------------------- PerfLogger -------------------
    // One directory per run under settings.perf_dir; see README.md,
    // Performance, for the files and the schema.
    const std::string run_dir = PerfLogger::makeRunDir(
        settings.perf_dir, settings.output_type + "_np" + std::to_string(procs), app_comm);
    PerfLogger perf(run_dir, rank, my_hostname,
                    {"create_writer", "writer_open", "printSelf", "halo", "stencil",
                     "compute_step", "wrap", "execute", "io", "endstep_barrier", "write_step",
                     "create_checkpoint", "total_step"},
                    {"halo_bytes", "backend_bytes", "allocs_step", "alloc_bytes_step",
                     "allocs_wrap", "alloc_bytes_wrap", "allocs_write"},
                    app_comm);
    perf.setStepPrint({{"stencil", "Stencil"}, {"halo", "Halo"}, {"wrap", "Wrap"},
                       {"execute", "Execute"}});
    // Field data handed to the backend per write (u and v, doubles): none
    // for "none"; ADIOS2 writes each rank's interior block; PVTI its piece,
    // the interior plus the shared plane above (#181); the other mesh-based
    // backends take the full block with its halo layer.
    const double interior_points = static_cast<double>(sim.size_x) * sim.size_y * sim.size_z;
    const double piece_points = static_cast<double>(sim.size_x + 1) * (sim.size_y + 1) * (sim.size_z + 1);
    const double halo_points = static_cast<double>(sim.size_x + 2) * (sim.size_y + 2) * (sim.size_z + 2);
    double backend_bytes = 2.0 * sizeof(double) * halo_points;
    if (settings.output_type == "none")
        backend_bytes = 0.0;
    else if (settings.output_type == "adios")
        backend_bytes = 2.0 * sizeof(double) * interior_points;
    else if (settings.output_type == "pvti")
        backend_bytes = 2.0 * sizeof(double) * piece_points;

    // ------------------- Writer creation -------------------
    perf.start("create_writer");
    std::shared_ptr<Writer> writer_main;
    // check_output_type() has already stopped on an empty, unknown or
    // not-built output_type, so one of these branches matches.
    if (settings.output_type == "pvti")
    {
        writer_main = WriterType::Create(WriterType::WRITER_TYPE_PVTI);
    }
#ifdef USE_ASCENT
    else if (settings.output_type == "ascent")
    {
        writer_main = WriterType::Create(WriterType::WRITER_TYPE_ASCENT);
    }
#endif
#ifdef USE_CATALYST
    else if (settings.output_type == "catalyst_io" || settings.output_type == "catalyst_insitu")
    {
        writer_main = WriterType::Create(WriterType::WRITER_TYPE_CATALYST);
    }
#endif
#ifdef USE_ADIOS2
    else if (settings.output_type == "adios")
    {
        writer_main = WriterType::Create(WriterType::WRITER_TYPE_ADIOS);
        auto adios_writer = std::dynamic_pointer_cast<WriterADIOS>(writer_main);
        if (adios_writer)
            adios_writer->SetADIOS(adios);
    }
#endif
#ifdef USE_KOMBYNE
    else if (settings.output_type == "kombyne")
    {
        writer_main = WriterType::Create(WriterType::WRITER_TYPE_KOMBYNE);
    }
#endif
    else if (settings.output_type == "none")
    {
        writer_main = WriterType::Create(WriterType::WRITER_TYPE_NONE);
    }
    else
    {
        // Unreachable while output_types() matches the branches above.
        std::cerr << "Internal error: no writer for output_type " << settings.output_type << std::endl;
        MPI_Abort(MPI_COMM_WORLD, 1);
    }

    writer_main->CreateWriter(settings, sim, app_comm, rank);
    perf.stop("create_writer");

    perf.start("writer_open");
    if (writer_main->streamsToReader())
        gs::RemoveStaleReaderDoneMarker(settings.output_file_name, rank);
    writer_main->open(settings.output_file_name, (restart_step > 0), rank);
    perf.stop("writer_open");
    startup.set(gs::StartupMarks::kWriterOpenDone);

    perf.start("printSelf");
    writer_main->printSelf();
    perf.stop("printSelf");

    // ------------------- Run metadata -------------------
    {
        nlohmann::json meta = collect_run_metadata(app_comm);
        // loop_start is taken here, not at loop_t0, so that metadata.json
        // can hold the marks; what lies between is the marks' own
        // MPI_Allreduce (all ranks, the one collective of the marks), rank 0
        // writing that file, the settings print and two barriers.
        startup.set(gs::StartupMarks::kLoopStart);
        const std::string startup_json = startup.toJson(app_comm);
        if (rank == 0)
        {
            std::ifstream sf(fileName);
            std::stringstream raw;
            raw << sf.rdbuf();
            // Rank 0 only: nothing here may throw, or the other ranks would
            // wait in the next collective.
            std::error_code ec;
            const std::filesystem::path abs_path = std::filesystem::absolute(fileName, ec);
            meta["settings_file"] = {{"path", fileName},
                                     {"absolute_path", ec ? std::string() : abs_path.string()}};
            nlohmann::json parsed = nlohmann::json::parse(raw.str(), nullptr, false);
            // The settings were parsed for the run already; keep the text if
            // this strict parse fails rather than recording null.
            if (parsed.is_discarded())
                meta["settings_text"] = raw.str();
            else
                meta["settings"] = parsed;
            meta["mpi"]["decomposition"] = {sim.npx, sim.npy, sim.npz};
            meta["mpi"]["local_size_rank0"] = {sim.size_x, sim.size_y, sim.size_z};
            meta["problem"] = {{"L", settings.L},          {"steps", settings.steps},
                               {"restart_step", restart_step},
                               {"restart_read_s", restart_read_s},
                               {"burn_in_steps", settings.burn_in_steps},
                               {"plotgap", settings.plotgap}, {"F", settings.F},
                               {"k", settings.k},          {"Du", settings.Du},
                               {"Dv", settings.Dv},        {"dt", settings.dt},
                               {"noise", settings.noise},  {"seed", settings.seed}};
            meta["backend"] = {{"output_type", settings.output_type},
                               {"version", writer_main->backendVersion()},
                               {"script", writer_main->backendScript()},
                               // the setting in effect, which can differ from the settings file's
                               {"overwrite_last_step", writer_main->overwritesLastStep(settings)}};
            // "paraview" (in situ) or "adios" (AdiosCatalyst, in transit);
            // null for the other output types, which load no Catalyst.
            const bool catalyst_out = settings.output_type == "catalyst_io" ||
                                      settings.output_type == "catalyst_insitu";
            meta["backend"]["catalyst_implementation"] =
                catalyst_out ? nlohmann::json(settings.catalyst_implementation) : nlohmann::json(nullptr);
            // The implementation library catalyst_initialize loaded, by its
            // real path. "version" above is only the Catalyst API and VTK, the
            // same for every AdiosCatalyst build, and AdiosCatalyst v0.1 has no
            // version of its own; the install path is what names the build.
            // Null when no Catalyst is loaded or the library was not found.
            nlohmann::json impl_lib = nullptr;
            if (catalyst_out && meta.count("libraries"))
                for (const auto &lib : meta["libraries"])
                    if (lib.is_string() &&
                        std::filesystem::path(lib.get<std::string>()).filename().string().rfind(
                            "libcatalyst-" + settings.catalyst_implementation, 0) == 0)
                    {
                        impl_lib = lib;
                        break;
                    }
            // Likewise the Kombyne that a stub build loaded: the Kombyne API has
            // no version call. Null with Kombyne-lite, which is linked in.
            if (settings.output_type == "kombyne" && meta.count("libraries"))
                for (const auto &lib : meta["libraries"])
                    if (lib.is_string() &&
                        std::filesystem::path(lib.get<std::string>()).filename().string().rfind("libkombyne.so", 0) == 0)
                    {
                        impl_lib = lib;
                        break;
                    }
            meta["backend"]["implementation_library"] = impl_lib;
            meta["vtk_version"] = vtkVersion::GetVTKVersion();
            meta["halo_bytes_per_step_rank0"] = sim.halo_bytes_per_step();
            meta["command_line"] = std::vector<std::string>(argv, argv + argc);
            meta["allocation_counter"] = gs_alloc_counting_enabled();
            const nlohmann::json marks = nlohmann::json::parse(startup_json, nullptr, false);
            meta["startup"] = marks.is_discarded() ? nlohmann::json() : marks;
        }
        // replace: a non-UTF-8 path must not make rank 0 throw here.
        perf.writeMetadata(meta.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace));
    }

    if (rank == 0)
    {
        std::cout << "========================================" << std::endl;
        print_settings(settings, restart_step);
        print_simulator_settings(sim);
        std::cout << "========================================" << std::endl;
    }

    // ------------------- Main simulation loop -------------------
    // Rank 0's marks after the loop starts (summary.json); no first output
    // stays null.
    perf.declareMark("first_step_done");
    perf.declareMark("first_output_done");
    bool first_output = true;

    MPI_Barrier(app_comm);
    const double loop_t0 = MPI_Wtime();
    for (int it = restart_step; it < settings.steps; it++)
    {
        MPI_Barrier(app_comm);
        perf.start("total_step");

        perf.start("compute_step");
        const AllocSnapshot step_alloc; // #25: the solver step must not allocate
        sim.iterate();
        // Read both deltas before any logger call: building a counter name
        // can allocate, and argument order is unspecified.
        const std::uint64_t step_allocs = step_alloc.delta_calls();
        const std::uint64_t step_alloc_bytes = step_alloc.delta_bytes();
        perf.stop("compute_step");
        perf.setCounter("allocs_step", static_cast<double>(step_allocs));
        perf.setCounter("alloc_bytes_step", static_cast<double>(step_alloc_bytes));
        perf.add("halo", sim.last_halo_seconds());
        perf.add("stencil", sim.last_stencil_seconds());
        perf.setCounter("halo_bytes", static_cast<double>(sim.halo_bytes_per_step()));

        MPI_Barrier(app_comm);

        // With timers on, the PerfLogger prints a "[Step N] ..." line instead.
        if (rank == 0 && !PerfLogger::timersEnabled())
            std::cout << "\tSimulation at step " << it << std::endl;
        vtkLog(INFO, "Simulation at step " << it);

        if (it >= settings.burn_in_steps && it % settings.plotgap == 0)
        {
            if (rank == 0)
                vtkLog(INFO, "\t Processing sim data using Writer interface @ output step " << it / settings.plotgap);

            // Backends read the ghosted arrays; bring the halo to this step
            // first (it is one step behind after iterate). Same for every
            // backend, timed as halo work. See mesh_blueprint.h (#20).
            perf.add("halo", sim.refresh_halos());

            perf.start("write_step");
            const ProcessAllocSnapshot write_alloc; // backend threads included
            writer_main->write(it, sim, rank, procs);
            const std::uint64_t write_allocs = write_alloc.delta_calls();
            perf.stop("write_step");
            if (first_output && rank == 0)
                perf.setMark("first_output_done", gs::unix_now_s());
            first_output = false;
            perf.setCounter("allocs_write", static_cast<double>(write_allocs));
            const Writer::Phases &ph = writer_main->lastPhases();
            if (ph.split)
            {
                perf.add("wrap", ph.wrap_s);
                perf.add("execute", ph.execute_s);
                perf.add("io", ph.io_s);
                perf.add("endstep_barrier", ph.barrier_s);
            }
            else
            {
                perf.add("execute", perf.elapsed("write_step"));
            }
            perf.setCounter("backend_bytes", backend_bytes);
            perf.setCounter("allocs_wrap", static_cast<double>(ph.wrap_allocs));
            perf.setCounter("alloc_bytes_wrap", static_cast<double>(ph.wrap_alloc_bytes));
        }

#ifdef USE_ADIOS2
        // A checkpoint records the number of completed iterations: after
        // iterate() in loop pass `it`, that is it + 1. A restart resumes the
        // loop and the noise step from that number, so no iteration runs twice.
        const int completed = it + 1;
        if (settings.checkpoint && (completed % settings.checkpoint_freq) == 0)
        {
            perf.start("create_checkpoint");
            vtkLog(INFO, "Writing checkpoint after " << completed << " iterations");
            WriteCkpt(app_comm, completed, settings, sim, io_ckpt);
            perf.stop("create_checkpoint");
        }
#endif

        perf.stop("total_step");
        // The setup timers (create_writer, writer_open, printSelf) land in
        // the first step's record only: logStep zeroes every timer.
        perf.logStep(it);
        if (it == restart_step && rank == 0)
            perf.setMark("first_step_done", gs::unix_now_s());
    }
    MPI_Barrier(app_comm);
    perf.setRunTotals(MPI_Wtime() - loop_t0, settings.steps - restart_step);


    // The performance log first: it is collective, and a writer close that
    // never returns (ADIOS2 SST over RDMA) must not cost the run its timings.
    perf.finalize();

    // Everything that matters is written; bound what is left (#75). With a
    // streaming output the close and MPI_Finalize also wait for the in
    // transit reader, which may still be working on the last steps: that
    // time is not counted until the reader marks itself done.
    std::unique_ptr<gs::ReaderDoneWatch> reader_watch;
    std::function<bool()> reader_done;
    if (writer_main->streamsToReader() && settings.teardown_timeout_s > 0.0)
    {
        reader_watch = std::make_unique<gs::ReaderDoneWatch>(settings.output_file_name, app_comm);
        reader_done = [w = reader_watch.get()] { return w->done(); };
    }
    TeardownGuard guard(settings.teardown_timeout_s, rank, "gray-scott", reader_done,
                        settings.teardown_reader_wait_s);
    if (std::getenv("GS_TEST_STUCK_TEARDOWN")) // test hook: a close that never returns
        for (;;)
            std::this_thread::sleep_for(std::chrono::seconds(1));
    writer_main->close(rank);
    sim.free_mpi_resources();
    MPI_Finalize();
    guard.disarm();
}
