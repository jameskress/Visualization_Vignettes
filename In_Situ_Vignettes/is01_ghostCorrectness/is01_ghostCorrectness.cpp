//
// Visualization Vignettes -- In Situ Vignettes
//
// is01_ghostCorrectness
//
// WHAT YOU WILL LEARN
// -------------------
//   - how to describe one rank's block of a decomposed grid to an in situ
//     backend: a Conduit Mesh Blueprint uniform mesh over the block's full
//     ghosted array, with its origin at (offset - 1) * spacing
//   - the ownership rule that makes the pieces fit with no seams and no
//     overlaps: a cell belongs to the rank that owns its low corner point, so
//     cells whose low corner is in the low halo are ghosts ("ascent_ghosts" 1,
//     "vtkGhostType" DUPLICATECELL), and every global cell, the periodic
//     wrap-around cells included, is owned exactly once
//   - why the halo must be exchanged before the backend reads it, and how a
//     periodic halo exchange on a Cartesian communicator does it
//   - how to test all of that without a renderer: from the published tree
//     alone, compared with a one-rank reference computed on the full grid
//
// WHY IT IS TESTED
// ----------------
// The miniapp's writers once shifted each block's origin with an integer
// division that is right only when the grid divides evenly across ranks, and
// marked one layer too many as ghost. Both were fixed when every writer moved
// to the shared builder (Miniapps/gray-scott/simulation/mesh_blueprint.h,
// #21) and checked per backend by tests/ghost_volume (#24). This vignette
// pins the contract that builder follows, without the miniapp, on a global
// extent (37 by default, a prime) that no rank count divides evenly. Each
// former defect can be put back with --fault so the checks are seen to catch
// it: CTest runs those cases and expects them to fail.
//
// THE CHECKS (every one collective; see insitu_harness.h)
// ----------------------------------------------------------
//   1. COVERAGE   the blocks' interiors add up to the global grid
//   2. OWNERSHIP  read back from the published coordset and ghost field:
//                 every global cell is owned by exactly one rank
//   3. HALO       every published halo point holds the value of the point it
//                 mirrors on the neighbouring rank (the analytic field at the
//                 wrapped global index)
//   4. VOLUME     cells with every corner below the threshold, counted and
//                 integrated over owned cells only, equal the one-rank count
//                 exactly and the volume to 1e-12 relative
//   5. VALIDITY   conduit::blueprint::mesh::verify passes on every rank
//   With Ascent (INSITU_ENABLE_ASCENT): the same tree is contoured and
//   rendered, one image per rank count, to look at side by side.
//
// Dependencies: Conduit + MPI (Ascent optional).
//
#include "insitu_harness.h"

#include <conduit.hpp>
#include <conduit_blueprint.hpp>
#if defined(INSITU_HAVE_ASCENT)
#include <ascent.hpp>
#endif

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

namespace
{

constexpr double kSpacing = 0.1;
constexpr double kPi = 3.14159265358979323846;

// A smooth field that is periodic on the global grid, so the wrap-around
// cells are as ordinary as any other.
double field_at(size_t L, long gx, long gy, long gz)
{
    const double w = 2.0 * kPi / static_cast<double>(L);
    return 0.5 + 0.25 * std::sin(w * gx) * std::cos(w * gy) +
           0.25 * std::sin(w * gz + 0.7);
}

size_t wrap(long i, size_t L)
{
    const long n = static_cast<long>(L);
    return static_cast<size_t>(((i % n) + n) % n);
}

enum class Fault
{
    None,
    Origin, // the old even-split origin: rank coordinate * (L / p)
    Mask,   // one layer too many marked as ghost
    Halo    // halo never exchanged
};

// Build the Blueprint tree for this rank's block, the way a writer must:
// uniform coordset over the full ghosted array, u attached without a copy,
// ascent_ghosts from the low-corner ownership rule.
void describe(conduit::Node &mesh, const insitu::Decomposition &d,
              insitu::GhostedBlock &b, std::vector<std::int32_t> &ghosts, Fault fault)
{
    mesh.reset();
    mesh["state/cycle"] = static_cast<conduit::int64>(0);
    int rank = 0;
    MPI_Comm_rank(d.cart, &rank);
    mesh["state/domain_id"] = static_cast<conduit::int64>(rank);

    conduit::Node &c = mesh["coordsets/coords"];
    c["type"] = "uniform";
    c["dims/i"] = static_cast<conduit::int64>(b.nx + 2);
    c["dims/j"] = static_cast<conduit::int64>(b.ny + 2);
    c["dims/k"] = static_cast<conduit::int64>(b.nz + 2);
    const char *axes[3] = {"x", "y", "z"};
    for (int a = 0; a < 3; ++a)
    {
        double first = static_cast<double>(d.offset[a]);
        if (fault == Fault::Origin)
            // What the old writers effectively did: assume every rank has
            // L / p points, which is only true when p divides L.
            first = static_cast<double>(d.coords[a]) *
                    static_cast<double>(d.global / static_cast<size_t>(d.dims[a]));
        c[std::string("origin/") + axes[a]] = (first - 1.0) * kSpacing;
    }
    c["spacing/dx"] = kSpacing;
    c["spacing/dy"] = kSpacing;
    c["spacing/dz"] = kSpacing;
    mesh["topologies/mesh/type"] = "uniform";
    mesh["topologies/mesh/coordset"] = "coords";

    mesh["fields/u/association"] = "vertex";
    mesh["fields/u/topology"] = "mesh";
    mesh["fields/u/values"].set_external(b.u.data(), b.u.size());

    const size_t cx = b.nx + 1, cy = b.ny + 1, cz = b.nz + 1;
    const size_t layer = fault == Fault::Mask ? 1 : 0;
    ghosts.assign(cx * cy * cz, 0);
    for (size_t k = 0; k < cz; ++k)
        for (size_t j = 0; j < cy; ++j)
            for (size_t i = 0; i < cx; ++i)
                if (i <= layer || j <= layer || k <= layer)
                    ghosts[i + cx * (j + cy * k)] = 1;
    mesh["fields/ascent_ghosts/association"] = "element";
    mesh["fields/ascent_ghosts/topology"] = "mesh";
    mesh["fields/ascent_ghosts/values"].set_external(ghosts.data(), ghosts.size());
}

// What a backend sees, read back from the tree: point dims, origin, spacing,
// the vertex field and the element ghost flags.
struct Published
{
    long dims[3];
    double origin[3];
    double spacing;
    const double *u;
    const std::int32_t *ghost;

    explicit Published(const conduit::Node &mesh)
    {
        const conduit::Node &c = mesh["coordsets/coords"];
        dims[0] = c["dims/i"].to_int64();
        dims[1] = c["dims/j"].to_int64();
        dims[2] = c["dims/k"].to_int64();
        origin[0] = c["origin/x"].to_double();
        origin[1] = c["origin/y"].to_double();
        origin[2] = c["origin/z"].to_double();
        spacing = c["spacing/dx"].to_double();
        u = mesh["fields/u/values"].as_double_ptr();
        ghost = mesh["fields/ascent_ghosts/values"].as_int32_ptr();
    }

    // Global point index along axis a of local point i (rounded from the
    // published coordinate, so a wrong origin gives a wrong index).
    long global(int a, long i) const
    {
        return std::lround(origin[a] / spacing) + i;
    }
};

// Threshold count and volume over owned cells: a cell counts when all eight
// corners are below `iso`. The same rule as tests/ghost_volume (#24).
void threshold(const Published &p, double iso, long &count, double &volume)
{
    count = 0;
    const long px = p.dims[0], py = p.dims[1];
    const long cx = px - 1, cy = py - 1, cz = p.dims[2] - 1;
    for (long k = 0; k < cz; ++k)
        for (long j = 0; j < cy; ++j)
            for (long i = 0; i < cx; ++i)
            {
                if (p.ghost[i + cx * (j + cy * k)])
                    continue;
                bool all = true;
                for (int corner = 0; corner < 8 && all; ++corner)
                {
                    const long x = i + (corner & 1), y = j + ((corner >> 1) & 1),
                               z = k + ((corner >> 2) & 1);
                    all = p.u[x + px * (y + py * z)] <= iso;
                }
                if (all)
                    ++count;
            }
    volume = static_cast<double>(count) * p.spacing * p.spacing * p.spacing;
}

// The one-rank answer on the full periodic grid, computed directly.
void reference(size_t L, double iso, long &count, double &volume)
{
    count = 0;
    const long n = static_cast<long>(L);
    for (long k = 0; k < n; ++k)
        for (long j = 0; j < n; ++j)
            for (long i = 0; i < n; ++i)
            {
                bool all = true;
                for (int corner = 0; corner < 8 && all; ++corner)
                    all = field_at(L, i + (corner & 1), j + ((corner >> 1) & 1),
                                   k + ((corner >> 2) & 1)) <= iso;
                if (all)
                    ++count;
            }
    volume = static_cast<double>(count) * kSpacing * kSpacing * kSpacing;
}

// The vignette, between MPI_Init and MPI_Finalize: everything that holds an
// MPI handle (the Cartesian communicator in Decomposition) is destroyed when
// this returns, before MPI_Finalize, as the standard requires.
int run(int argc, char **argv)
{
    MPI_Comm world = MPI_COMM_WORLD;
    int rank = 0, nranks = 1;
    MPI_Comm_rank(world, &rank);
    MPI_Comm_size(world, &nranks);

    size_t L = 37;
    double iso = 0.45;
    Fault fault = Fault::None;
    // --image wins; IS01_IMAGE lets CTest name one image per rank count.
    std::string image = std::getenv("IS01_IMAGE") ? std::getenv("IS01_IMAGE") : "";
    for (int i = 1; i < argc; ++i)
    {
        const std::string a(argv[i]);
        if (a.rfind("--global=", 0) == 0)
            L = static_cast<size_t>(std::strtoull(a.substr(9).c_str(), nullptr, 10));
        else if (a.rfind("--iso=", 0) == 0)
            iso = std::atof(a.substr(6).c_str());
        else if (a.rfind("--image=", 0) == 0)
            image = a.substr(8);
        else if (a == "--fault=origin")
            fault = Fault::Origin;
        else if (a == "--fault=mask")
            fault = Fault::Mask;
        else if (a == "--fault=halo")
            fault = Fault::Halo;
        else
        {
            if (rank == 0)
                std::cout << "usage: is01_ghostCorrectness [--global=L] [--iso=V] "
                             "[--image=NAME] [--fault=origin|mask|halo]\n";
            return a == "-h" || a == "--help" ? 0 : 2;
        }
    }
    if (L < 4)
    {
        if (rank == 0)
            std::cerr << "error: --global must be at least 4\n";
        MPI_Abort(world, 2);
    }

    insitu::Checks checks(world, "is01_ghostCorrectness");
    insitu::Decomposition d(world, L);
    if (rank == 0)
        std::printf("  global %zu^3 points, ranks %d x %d x %d, threshold u <= %g%s\n", L,
                    d.dims[0], d.dims[1], d.dims[2], iso,
                    fault == Fault::None ? "" : "  (fault injected)");

    // A rank with an empty block would publish nothing and could not take
    // part in the collectives below; say so instead of deadlocking.
    const bool nonempty = d.n[0] > 0 && d.n[1] > 0 && d.n[2] > 0;
    if (!checks.check_all("every rank has a non-empty block", nonempty))
        return checks.finish();

    // --- 1. Coverage ---------------------------------------------------------
    insitu::GhostedBlock b(d.n[0], d.n[1], d.n[2], d.offset[0], d.offset[1], d.offset[2]);
    unsigned long long mine = b.interior_size(), total = 0;
    MPI_Allreduce(&mine, &total, 1, MPI_UNSIGNED_LONG_LONG, MPI_SUM, world);
    char detail[160];
    std::snprintf(detail, sizeof(detail), "%llu of %zu points", total, L * L * L);
    checks.check_all("block interiors add up to the global grid",
                     total == static_cast<unsigned long long>(L * L * L), detail);

    // Interior from the analytic field; the halo only from the neighbours.
    std::fill(b.u.begin(), b.u.end(), 0.0);
    for (size_t z = 1; z <= b.nz; ++z)
        for (size_t y = 1; y <= b.ny; ++y)
            for (size_t x = 1; x <= b.nx; ++x)
                b.u[b.idx(x, y, z)] =
                    field_at(L, static_cast<long>(b.ox + x - 1),
                             static_cast<long>(b.oy + y - 1), static_cast<long>(b.oz + z - 1));
    if (fault != Fault::Halo)
        insitu::exchange_halos(d, b, b.u);

    conduit::Node mesh;
    std::vector<std::int32_t> ghosts;
    describe(mesh, d, b, ghosts, fault);
    const Published p(mesh);

    // --- 2. Ownership, from the published tree ------------------------------
    std::vector<int> owners(L * L * L, 0);
    {
        const long cx = p.dims[0] - 1, cy = p.dims[1] - 1, cz = p.dims[2] - 1;
        for (long k = 0; k < cz; ++k)
            for (long j = 0; j < cy; ++j)
                for (long i = 0; i < cx; ++i)
                    if (!p.ghost[i + cx * (j + cy * k)])
                        ++owners[wrap(p.global(0, i), L) +
                                 L * (wrap(p.global(1, j), L) + L * wrap(p.global(2, k), L))];
    }
    std::vector<int> all_owners(owners.size(), 0);
    MPI_Allreduce(owners.data(), all_owners.data(), static_cast<int>(owners.size()), MPI_INT,
                  MPI_SUM, world);
    long unowned = 0, shared = 0;
    for (int o : all_owners)
    {
        unowned += o == 0;
        shared += o > 1;
    }
    std::snprintf(detail, sizeof(detail), "%ld unowned, %ld owned more than once", unowned,
                  shared);
    checks.check_all("every global cell is owned exactly once", unowned == 0 && shared == 0,
                     detail);

    // --- 3. Halo ---------------------------------------------------------------
    long wrong = 0;
    {
        const long px = p.dims[0], py = p.dims[1], pz = p.dims[2];
        for (long k = 0; k < pz; ++k)
            for (long j = 0; j < py; ++j)
                for (long i = 0; i < px; ++i)
                {
                    const bool halo = i == 0 || j == 0 || k == 0 || i == px - 1 ||
                                      j == py - 1 || k == pz - 1;
                    if (!halo)
                        continue;
                    const double want =
                        field_at(L, p.global(0, i), p.global(1, j), p.global(2, k));
                    if (std::fabs(p.u[i + px * (j + py * k)] - want) > 1e-14)
                        ++wrong;
                }
    }
    long all_wrong = 0;
    MPI_Allreduce(&wrong, &all_wrong, 1, MPI_LONG, MPI_SUM, world);
    std::snprintf(detail, sizeof(detail), "%ld halo points differ", all_wrong);
    checks.check_all("halo points hold the neighbours' values", all_wrong == 0, detail);

    // --- 4. Threshold volume against the one-rank reference -------------------
    long count = 0, ref_count = 0;
    double volume = 0.0, ref_volume = 0.0;
    threshold(p, iso, count, volume);
    long all_count = 0;
    double all_volume = 0.0;
    MPI_Allreduce(&count, &all_count, 1, MPI_LONG, MPI_SUM, world);
    MPI_Allreduce(&volume, &all_volume, 1, MPI_DOUBLE, MPI_SUM, world);
    reference(L, iso, ref_count, ref_volume);
    const double rel = ref_volume > 0 ? std::fabs(all_volume - ref_volume) / ref_volume : 1.0;
    std::snprintf(detail, sizeof(detail), "%ld cells, %.6f (reference %ld, %.6f)", all_count,
                  all_volume, ref_count, ref_volume);
    checks.check_all("threshold volume equals the one-rank reference",
                     ref_count > 0 && all_count == ref_count && rel <= 1e-12, detail);

    // --- 5. Validity -------------------------------------------------------------
    conduit::Node info;
    const bool valid = conduit::blueprint::mesh::verify(mesh, info);
    if (!valid)
        info.print();
    checks.check_all("mesh passes blueprint::mesh::verify", valid);

#if defined(INSITU_HAVE_ASCENT)
    // --- Render: the same tree contoured and drawn, one image per rank count.
    if (!image.empty())
    {
        ascent::Ascent a;
        conduit::Node opts;
        opts["mpi_comm"] = MPI_Comm_c2f(world);
        opts["exceptions"] = "forward";
        a.open(opts);
        a.publish(mesh);
        conduit::Node actions;
        conduit::Node &add = actions.append();
        add["action"] = "add_pipelines";
        add["pipelines/pl/f1/type"] = "contour";
        add["pipelines/pl/f1/params/field"] = "u";
        add["pipelines/pl/f1/params/iso_values"] = iso;
        conduit::Node &scene = actions.append();
        scene["action"] = "add_scenes";
        scene["scenes/s/plots/p/type"] = "pseudocolor";
        scene["scenes/s/plots/p/pipeline"] = "pl";
        scene["scenes/s/plots/p/field"] = "u";
        scene["scenes/s/image_name"] = image;
        bool rendered = true;
        try
        {
            a.execute(actions);
        }
        catch (const std::exception &e)
        {
            rendered = false;
            if (rank == 0)
                std::printf("  ascent: %s\n", e.what());
        }
        a.close();
        checks.check_all("Ascent rendered the contour", rendered, image + ".png");
    }
#else
    if (!image.empty() && rank == 0)
        std::printf("  [SKIP] --image needs a build with INSITU_ENABLE_ASCENT=ON\n");
#endif

    return checks.finish();
}

} // namespace

int main(int argc, char **argv)
{
    MPI_Init(&argc, &argv);
    const int rc = run(argc, argv);
    MPI_Finalize();
    return rc;
}
