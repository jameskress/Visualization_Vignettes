//
// Visualization Vignettes -- In Situ Vignettes
//
// is00_zeroCopyAdapter
//
// WHAT THIS VIGNETTE PROVES
// -------------------------
// An in situ adapter is only worth having if handing the simulation's memory
// to the analysis library is actually free. This vignette measures whether it
// is, and fails the build if it is not.
//
// It exists because the gray-scott miniapp's own adapters do the opposite of
// what their comments claim. Every simulation-side writer materialises the
// field two or three extra times per output step:
//
//   writerAscent.cpp:67    mesh["fields/u/values"].set(sim.u_noghost().data(),
//                                                      sim.u_noghost().size());
//
// That single line calls u_noghost() twice -- two full heap allocations and
// two full element-wise copies of the field -- and then conduit::Node::set()
// deep-copies a third time. The zero-copy call the code actually wants,
// set_external(), sits commented out one line above it in
// writerCatalyst.cpp:198. The analysis-side reader gets this right
// (ascent_backend.cpp:54), so the repository already contains both the wrong
// and the right pattern; nothing tells you which one you compiled.
//
// THE CHECKS
// ----------
//   1. IDENTITY   set_external leaves each field's Conduit node pointing at
//                 the simulation's own buffer -- pointer equality, not a copy.
//   2. ALIASING   writing through the simulation buffer after publish is
//                 visible through the node. If it is not, something copied.
//   3. FOOTPRINT  many published meshes held at the same time cost almost no
//                 memory. The same number of deep copies is measured next to
//                 them, so the log shows the real cost and the check is seen
//                 to notice a copy.
//   4. NO LEAK    N publish cycles, each mesh freed, grow memory by less than
//                 one field (or 256 KiB, for smaller fields).
//   5. VALIDITY   the resulting mesh passes conduit::blueprint::mesh::verify
//                 on every rank -- collectively, so one bad rank cannot slip
//                 through while the others render.
//
// Checks 3 and 4 can be seen to work: --fault=copy makes the "zero-copy" path
// copy both fields, --fault=copy-one only one of them, --fault=leak keeps a
// copy every cycle, and CTest runs each expecting the matching check to fail.
// Check 3 sees copies that stay in the mesh, not a temporary that an adapter
// makes and frees on each publish, as u_noghost() above does.
//
// Dependencies: Conduit + MPI only. Conduit ships inside both Ascent and
// ParaView-Catalyst, so this vignette builds anywhere either backend does,
// and it does not need a GPU, a display, or a rendering context.
//
#include "insitu_harness.h"

#include <conduit.hpp>
#include <conduit_blueprint.hpp>

#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#ifdef __linux__
#include <sys/prctl.h>
#endif

// GCC defines __SANITIZE_ADDRESS__; Clang answers __has_feature.
#if defined(__has_feature)
#if __has_feature(address_sanitizer)
#define INSITU_CLANG_ASAN
#endif
#endif

namespace
{

// How the field gets handed to Conduit.
enum class Publish
{
    ZeroCopy, // set_external -- node borrows the simulation's buffer
    DeepCopy, // set          -- node allocates and copies (what the miniapp does today)
    CopyV     // set_external for u, set for v (only as a fault)
};

// A defect put back on purpose, to see the memory checks catch it.
enum class Fault
{
    None,
    Copy,    // the "zero-copy" path deep-copies
    CopyOne, // the "zero-copy" path deep-copies one of the two fields
    Leak     // every publish cycle leaves one deep copy behind
};

// Build a Blueprint uniform mesh describing one rank's interior points.
//
// Note what is NOT here: the "+ dx/nx * spacing" origin fudge that both
// writerAscent.cpp:58 and writerCatalyst.cpp:173 use to shove neighbouring
// subdomains together. That expression is an integer division, so it only
// lands correctly when L is an exact multiple of the process count. The
// honest fix is to publish the ghost layer and let the backend consume it;
// is01_ghostCorrectness is where that gets tested.
void build_mesh(conduit::Node &mesh,
                insitu::GhostedBlock &block,
                int step,
                double spacing,
                Publish mode)
{
    mesh.reset();

    mesh["state/cycle"] = static_cast<conduit::int64>(step);
    mesh["state/time"] = static_cast<double>(step) * 0.2;
    mesh["state/domain_id"] = static_cast<conduit::int64>(0);

    conduit::Node &coords = mesh["coordsets/coords"];
    coords["type"] = "uniform";
    coords["dims/i"] = static_cast<conduit::int64>(block.nx + 2);
    coords["dims/j"] = static_cast<conduit::int64>(block.ny + 2);
    coords["dims/k"] = static_cast<conduit::int64>(block.nz + 2);
    // Origin is shifted back by one cell because we publish the ghost layer.
    coords["origin/x"] = (static_cast<double>(block.ox) - 1.0) * spacing;
    coords["origin/y"] = (static_cast<double>(block.oy) - 1.0) * spacing;
    coords["origin/z"] = (static_cast<double>(block.oz) - 1.0) * spacing;
    coords["spacing/dx"] = spacing;
    coords["spacing/dy"] = spacing;
    coords["spacing/dz"] = spacing;

    mesh["topologies/mesh/type"] = "uniform";
    mesh["topologies/mesh/coordset"] = "coords";

    for (const char *name : {"u", "v"})
    {
        const std::string base = std::string("fields/") + name;
        mesh[base + "/association"] = "vertex";
        mesh[base + "/topology"] = "mesh";
    }

    if (mode == Publish::ZeroCopy)
    {
        // The whole point. Conduit records the pointer and the length; it does
        // not allocate. block MUST outlive every use of this node -- which is
        // exactly why block is taken by reference and never by value, and why
        // the miniapp's `set(sim.u_noghost().data(), ...)` would be a
        // use-after-free the moment someone "optimised" it to set_external.
        mesh["fields/u/values"].set_external(block.u.data(), block.u.size());
        mesh["fields/v/values"].set_external(block.v.data(), block.v.size());
    }
    else if (mode == Publish::CopyV)
    {
        mesh["fields/u/values"].set_external(block.u.data(), block.u.size());
        mesh["fields/v/values"].set(block.v.data(), block.v.size());
    }
    else
    {
        mesh["fields/u/values"].set(block.u.data(), block.u.size());
        mesh["fields/v/values"].set(block.v.data(), block.v.size());
    }
}

// Publish and verify twice before the first memory reading. The first
// call brings about 1 MiB of Conduit's code into memory, once per process:
// counted as growth, it failed this check on small fields (29 Dec 2026).
// The meshes are returned and must be kept: freed, any copy in them would be
// reused by the first mesh measured, and hide a copy there.
std::vector<conduit::Node> warm_up(insitu::GhostedBlock &block, double spacing, Publish mode)
{
    std::vector<conduit::Node> kept(2);
    for (conduit::Node &mesh : kept)
    {
        conduit::Node info;
        build_mesh(mesh, block, 0, spacing, mode);
        conduit::blueprint::mesh::verify(mesh, info);
    }
    insitu::rss_kb();
    return kept;
}

// Memory, in KiB, that `count` published meshes take while all of them are
// held. Freed meshes would show nothing: the allocator hands the same memory
// to the next copy.
long measure_held(insitu::GhostedBlock &block, int count, double spacing, Publish mode)
{
    std::vector<conduit::Node> held(static_cast<size_t>(count));
    const long before = insitu::rss_kb();
    for (int i = 0; i < count; ++i)
        build_mesh(held[static_cast<size_t>(i)], block, i, spacing, mode);
    return insitu::rss_kb() - before;
}

// Run `cycles` publish cycles, freeing each mesh, and report how
// much memory grew, in KiB.
long measure_growth(insitu::GhostedBlock &block, int cycles, double spacing, Publish mode,
                    Fault fault)
{
    std::vector<std::unique_ptr<conduit::Node>> leaked;
    const long before = insitu::rss_kb();

    for (int step = 0; step < cycles; ++step)
    {
        conduit::Node mesh;
        block.seed(step);
        build_mesh(mesh, block, step, spacing, mode);

        // Touch the data the way a real backend would, so nothing is
        // optimised away and any lazy allocation actually happens. The
        // verdict on validity is check 5's.
        conduit::Node info;
        conduit::blueprint::mesh::verify(mesh, info);

        if (fault == Fault::Leak)
        {
            leaked.emplace_back(new conduit::Node);
            build_mesh(*leaked.back(), block, step, spacing, Publish::DeepCopy);
        }
    }

    return insitu::rss_kb() - before;
}

} // namespace

int main(int argc, char **argv)
{
#ifdef __linux__
    // Huge pages come 2 MiB at a time, larger than the fields measured here.
    prctl(PR_SET_THP_DISABLE, 1, 0, 0, 0);
#endif
    MPI_Init(&argc, &argv);

    MPI_Comm comm = MPI_COMM_WORLD;
    int rank = 0, nranks = 1;
    MPI_Comm_rank(comm, &rank);
    MPI_Comm_size(comm, &nranks);

    // Local interior extent per rank. Kept small by default so the vignette
    // runs in a few seconds in CI; override for a scaling study.
    size_t n = 48;
    int cycles = 200;
    Fault fault = Fault::None;
    const double spacing = 0.1;

    for (int i = 1; i < argc; ++i)
    {
        const std::string a(argv[i]);
        if (a.rfind("--size=", 0) == 0)
            n = static_cast<size_t>(std::strtoull(a.substr(7).c_str(), nullptr, 10));
        else if (a.rfind("--cycles=", 0) == 0)
            cycles = std::atoi(a.substr(9).c_str());
        else if (a == "--fault=copy")
            fault = Fault::Copy;
        else if (a == "--fault=copy-one")
            fault = Fault::CopyOne;
        else if (a == "--fault=leak")
            fault = Fault::Leak;
        else
        {
            // An unknown option is an error: a mistyped --fault that ran as a
            // normal run would look like a fault nobody caught.
            const bool help = a == "-h" || a == "--help";
            if (rank == 0)
                (help ? std::cout : std::cerr)
                    << "usage: is00_zeroCopyAdapter [--size=N] [--cycles=N] "
                       "[--fault=copy|copy-one|leak]\n";
            MPI_Finalize();
            return help ? 0 : 2;
        }
    }

    if (n == 0 || cycles <= 0)
    {
        if (rank == 0)
            std::cerr << "error: --size and --cycles must be positive\n";
        MPI_Abort(comm, 2);
    }

    insitu::Checks checks(comm, "is00_zeroCopyAdapter");

    // Stack the ranks along Z so each one owns a distinct global slab.
    insitu::GhostedBlock block(n, n, n, 0, 0, static_cast<size_t>(rank) * n);
    block.seed(0);

    const size_t field_bytes = block.padded_size() * sizeof(double);
    if (rank == 0)
        std::printf("  local block: %zu^3 interior (+ghost) = %.1f MiB per field, "
                    "%d cycles%s\n",
                    n, static_cast<double>(field_bytes) / (1024.0 * 1024.0), cycles,
                    fault == Fault::None ? "" : "  (fault injected)");

    // The path under test. A copy fault replaces it in checks 1 to 4, the
    // warm-up included, as the real defect would.
    const Publish zero_copy = fault == Fault::Copy      ? Publish::DeepCopy
                              : fault == Fault::CopyOne ? Publish::CopyV
                                                        : Publish::ZeroCopy;

    // --- Check 1: identity -------------------------------------------------
    conduit::Node mesh;
    build_mesh(mesh, block, 0, spacing, zero_copy);

    const bool same_buffers =
        mesh["fields/u/values"].data_ptr() == static_cast<const void *>(block.u.data()) &&
        mesh["fields/v/values"].data_ptr() == static_cast<const void *>(block.v.data());
    checks.check_all("set_external aliases the simulation buffer",
                     same_buffers);

    // --- Check 2: aliasing -------------------------------------------------
    // Mutate through the simulation's array and read back through the node.
    const size_t probe = block.idx(1, 1, 1);
    const double sentinel = -12345.678;
    block.u[probe] = sentinel;

    const double *via_node = mesh["fields/u/values"].value();
    const bool aliased = via_node[probe] == sentinel;
    checks.check_all("writes through the sim buffer reach the node", aliased);
    block.u[probe] = 0.0;

    // --- Checks 3 and 4: memory --------------------------------------------
    const char *held_check = "held zero-copy meshes take no field memory";
    const char *control_check = "held deep copies are seen by the same reading";
    const char *growth_check = "RSS stays flat across publish cycles";
    const std::vector<conduit::Node> warm = warm_up(block, spacing, zero_copy);
    // Collective, so that no rank skips checks the others make. Below 16^3 a
    // mesh's own bookkeeping (about 10 KiB) hides the cost of its fields.
    const long rss_here = insitu::rss_kb();
    long rss_everywhere = 0;
    MPI_Allreduce(&rss_here, &rss_everywhere, 1, MPI_LONG, MPI_MIN, comm);
#if defined(__SANITIZE_ADDRESS__) || defined(INSITU_CLANG_ASAN)
    const bool sanitizer = true; // it holds freed memory back, which reads as growth
#else
    const bool sanitizer = false;
#endif
    if (rss_everywhere == 0 || n < 16 || sanitizer)
    {
        const char *why = n < 16 ? "needs --size of 16 or more"
                          : sanitizer ? "not measurable under AddressSanitizer"
                                      : "RSS unavailable on this platform";
        if (rank == 0)
            for (const char *name : {held_check, control_check, growth_check})
                std::printf("  [SKIP] %s  (%s)\n", name, why);
    }
    else
    {
        // Two fields per mesh. Hold up to 20 meshes, fewer for large fields so
        // the deep copies stay near 32 MiB per rank. Two at least, since a copy
        // that starts after the first publish must show: above about 100^3
        // the copies take four fields (some 530 MiB per rank at 256^3).
        const long field_kb = static_cast<long>(field_bytes / 1024);
        const int held = static_cast<int>(
            std::max(2L, std::min(20L, 32L * 1024L / (2L * field_kb))));
        const long copies_kb = 2L * field_kb * held;

        // Zero-copy first: memory freed by the deep copies would be reused
        // and hide a copy made here.
        const long zero_kb = measure_held(
            block, held, spacing, zero_copy);
        const long growth_kb = measure_growth(block, cycles, spacing, zero_copy, fault);
        const long deep_kb = measure_held(block, held, spacing, Publish::DeepCopy);

        // The numbers printed are the worst rank's, not rank 0's.
        long worst[2] = {zero_kb, growth_kb}, worst_all[2] = {0, 0}, deep_min = 0;
        MPI_Allreduce(worst, worst_all, 2, MPI_LONG, MPI_MAX, comm);
        MPI_Allreduce(&deep_kb, &deep_min, 1, MPI_LONG, MPI_MIN, comm);

        // An honest mesh needs about 10 KiB, whatever its size, so 1 MiB is
        // ample; for small fields a quarter of the cost of real copies, half of
        // what copying one of the two fields takes.
        const long held_limit = std::min(copies_kb / 4, 1024L);
        // One field, but room for a few pages where fields are tiny or pages
        // are 64 KiB.
        const long growth_limit = std::max(field_kb, 256L);
        char detail[192];
        std::snprintf(detail, sizeof(detail), "%d meshes: %+ld KiB (limit %ld, copies cost %ld)",
                      held, worst_all[0], held_limit, copies_kb);
        checks.check_all(held_check, zero_kb < held_limit, detail);

        std::snprintf(detail, sizeof(detail), "%d cycles: %+ld KiB (limit %ld)",
                      cycles, worst_all[1], growth_limit);
        checks.check_all(growth_check, growth_kb < growth_limit, detail);

        // The control. A reading that misses real copies proves nothing above.
        // Not judged with a fault: what the fault freed is reused here.
        if (fault == Fault::None)
        {
            std::snprintf(detail, sizeof(detail), "%d meshes: %+ld KiB (at least %ld)",
                          held, deep_min, copies_kb / 2);
            checks.check_all(control_check, deep_kb >= copies_kb / 2, detail);
        }
    }

    // --- Check 5: validity -------------------------------------------------
    conduit::Node final_mesh;
    block.seed(cycles);
    build_mesh(final_mesh, block, cycles, spacing, Publish::ZeroCopy);

    conduit::Node verify_info;
    const bool valid = conduit::blueprint::mesh::verify(final_mesh, verify_info);
    if (!valid)
        verify_info.print();
    checks.check_all("mesh passes blueprint::mesh::verify", valid);

    // Checksum agreement guards against a rank publishing a stale or empty
    // block -- the failure mode the miniapp's `if (!sim.size_x) return;`
    // guards produce silently.
    const double local_sum = block.checksum();
    double global_sum = 0.0;
    MPI_Allreduce(&local_sum, &global_sum, 1, MPI_DOUBLE, MPI_SUM, comm);
    checks.check_all("every rank contributed a non-empty field",
                     local_sum > 0.0 && global_sum > 0.0);

    const int rc = checks.finish();
    MPI_Finalize();
    return rc;
}
