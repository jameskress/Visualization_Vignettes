//
// Visualization Vignettes -- In Situ Vignettes
//
// insitu_harness.h
//
// Minimal, dependency-light support code shared by every in situ vignette.
//
// Design rules this harness enforces (each one exists because the miniapp
// audit found a real defect of that class):
//
//   1. Every check is COLLECTIVE. A rank that fails a check must not return
//      early on its own -- in situ APIs (catalyst_execute, ascent::execute,
//      vtkXMLPWriter::Write) are collective, and a lone early return
//      deadlocks the job. check_all() reduces across the communicator so
//      every rank takes the same branch.
//
//   2. Failures are LOUD. No silent `catch (...) {}`. A vignette that cannot
//      do its job exits non-zero so CTest and the batch script notice.
//
//   3. Memory growth is MEASURED, not assumed. rss_kb() lets a vignette
//      assert that a "zero-copy" path really is zero-copy.
//
#ifndef INSITU_HARNESS_H
#define INSITU_HARNESS_H

#include <mpi.h>

#include <cstdio>
#include <string>
#include <vector>

namespace insitu
{

// ---------------------------------------------------------------------------
// Resident set size in KiB, or 0 if it cannot be determined on this platform.
//
// smaps_rollup (Linux 4.14 and newer) counts the pages when it is read. VmRSS
// in /proc/self/status is a running counter the kernel updates in batches: on
// 29 Dec 2026 it was up to 1.2 MiB behind here, more than a small field, so it
// is no substitute: a check on it fails with no defect. Where smaps_rollup is
// missing (an older kernel, some sandboxes, macOS) this returns 0, and
// vignettes must treat 0 as "unavailable" and skip RSS assertions.
//
// The first use of a library brings its code into memory and counts too: call
// it once before the first reading (is00_zeroCopyAdapter's warm-up).
// ---------------------------------------------------------------------------
inline long read_kb(const char *path, const char *format)
{
    std::FILE *f = std::fopen(path, "r");
    if (!f)
        return 0;

    char line[256];
    long kb = 0;
    while (std::fgets(line, sizeof(line), f))
    {
        if (std::sscanf(line, format, &kb) == 1)
            break;
    }
    std::fclose(f);
    return kb;
}

// A test names a missing file here (is00_zeroCopyAdapter/rss_unavailable.cpp).
#ifndef INSITU_SMAPS_ROLLUP
#define INSITU_SMAPS_ROLLUP "/proc/self/smaps_rollup"
#endif

inline long rss_kb()
{
    return read_kb(INSITU_SMAPS_ROLLUP, "Rss: %ld kB");
}

// ---------------------------------------------------------------------------
// A ghosted scalar block laid out exactly like GrayScott's u/v arrays:
// (nx+2) * (ny+2) * (nz+2) doubles, one ghost layer on every face.
//
// Index arithmetic is done in size_t, not int. The miniapp does it in int
// (gray-scott.h l2i) and silently overflows past ~1290^3 local points.
// ---------------------------------------------------------------------------
struct GhostedBlock
{
    size_t nx = 0, ny = 0, nz = 0;          // interior extent
    size_t ox = 0, oy = 0, oz = 0;          // global offset of the interior
    std::vector<double> u;
    std::vector<double> v;

    GhostedBlock(size_t nx_, size_t ny_, size_t nz_,
                 size_t ox_ = 0, size_t oy_ = 0, size_t oz_ = 0)
        : nx(nx_), ny(ny_), nz(nz_), ox(ox_), oy(oy_), oz(oz_),
          u(padded_size(), 1.0), v(padded_size(), 0.0)
    {
    }

    size_t padded_size() const { return (nx + 2) * (ny + 2) * (nz + 2); }
    size_t interior_size() const { return nx * ny * nz; }

    // Padded (ghosted) linear index.
    size_t idx(size_t x, size_t y, size_t z) const
    {
        return x + y * (nx + 2) + z * (nx + 2) * (ny + 2);
    }

    // Fill the interior with a reproducible, step-dependent pattern so a
    // downstream renderer produces a stable image and a checksum is
    // meaningful.
    void seed(int step)
    {
        for (size_t z = 1; z <= nz; ++z)
            for (size_t y = 1; y <= ny; ++y)
                for (size_t x = 1; x <= nx; ++x)
                {
                    const size_t i = idx(x, y, z);
                    const double gx = static_cast<double>(ox + x - 1);
                    const double gy = static_cast<double>(oy + y - 1);
                    const double gz = static_cast<double>(oz + z - 1);
                    u[i] = 0.5 + 0.5 * ((gx + gy + gz + step) / 64.0);
                    v[i] = 1.0 - u[i];
                }
    }

    double checksum() const
    {
        double s = 0.0;
        for (size_t z = 1; z <= nz; ++z)
            for (size_t y = 1; y <= ny; ++y)
                for (size_t x = 1; x <= nx; ++x)
                    s += u[idx(x, y, z)];
        return s;
    }
};

// ---------------------------------------------------------------------------
// A 3D domain decomposition that does NOT require the global extent to divide
// by the rank count: the first (L % p) ranks along an axis take one extra
// plane. This is the split the miniapp's old origin fudge got wrong
// ("(dx / nx) * spacing", integer division, correct only when L % p == 0),
// so vignettes that test ghosts use it with a deliberately awkward L.
// ---------------------------------------------------------------------------
struct Decomposition
{
    MPI_Comm cart = MPI_COMM_NULL; // periodic Cartesian communicator
    int dims[3] = {0, 0, 0};
    int coords[3] = {0, 0, 0};
    size_t global = 0;             // points per axis (cubic domain)
    size_t n[3] = {0, 0, 0};       // interior points of this rank per axis
    size_t offset[3] = {0, 0, 0};  // global index of this rank's first point

    static void split(size_t L, int parts, int part, size_t &count, size_t &start)
    {
        const size_t base = L / static_cast<size_t>(parts);
        const size_t extra = L % static_cast<size_t>(parts);
        const size_t p = static_cast<size_t>(part);
        count = base + (p < extra ? 1 : 0);
        start = p * base + (p < extra ? p : extra);
    }

    Decomposition(MPI_Comm comm, size_t L) : global(L)
    {
        int size = 1;
        MPI_Comm_size(comm, &size);
        MPI_Dims_create(size, 3, dims);
        int periods[3] = {1, 1, 1};
        MPI_Cart_create(comm, 3, dims, periods, 0, &cart);
        int rank = 0;
        MPI_Comm_rank(cart, &rank);
        MPI_Cart_coords(cart, rank, 3, coords);
        for (int a = 0; a < 3; ++a)
            split(L, dims[a], coords[a], n[a], offset[a]);
    }

    ~Decomposition()
    {
        if (cart != MPI_COMM_NULL)
            MPI_Comm_free(&cart);
    }

    Decomposition(const Decomposition &) = delete;
    Decomposition &operator=(const Decomposition &) = delete;
};

// ---------------------------------------------------------------------------
// Fill the one-layer halo of `field` (laid out like GhostedBlock) from the
// periodic neighbours: x faces, then y faces including the x halo, then z
// faces including both, so edges and corners arrive without extra messages.
// Collective over d.cart.
// ---------------------------------------------------------------------------
inline void exchange_halos(const Decomposition &d, const GhostedBlock &b,
                           std::vector<double> &field)
{
    const size_t px = b.nx + 2, py = b.ny + 2, pz = b.nz + 2;
    for (int axis = 0; axis < 3; ++axis)
    {
        int lo = 0, hi = 0;
        MPI_Cart_shift(d.cart, axis, 1, &lo, &hi);
        // The plane at local index `at` along `axis`, the other two axes over
        // their full padded range.
        auto plane = [&](size_t at, std::vector<double> &buf, bool pack) {
            size_t k = 0;
            const size_t na = axis == 0 ? py : px;
            const size_t nb = axis == 2 ? py : pz;
            for (size_t bidx = 0; bidx < nb; ++bidx)
                for (size_t aidx = 0; aidx < na; ++aidx)
                {
                    size_t x, y, z;
                    if (axis == 0) { x = at; y = aidx; z = bidx; }
                    else if (axis == 1) { x = aidx; y = at; z = bidx; }
                    else { x = aidx; y = bidx; z = at; }
                    double &v = field[x + y * px + z * px * py];
                    if (pack)
                        buf[k++] = v;
                    else
                        v = buf[k++];
                }
        };
        const size_t last = axis == 0 ? b.nx : axis == 1 ? b.ny : b.nz;
        const size_t count = axis == 0 ? py * pz : axis == 1 ? px * pz : px * py;
        std::vector<double> send(count), recv(count);
        // Send my last interior plane up, receive my low halo from below.
        plane(last, send, true);
        MPI_Sendrecv(send.data(), static_cast<int>(count), MPI_DOUBLE, hi, 10 + axis,
                     recv.data(), static_cast<int>(count), MPI_DOUBLE, lo, 10 + axis,
                     d.cart, MPI_STATUS_IGNORE);
        plane(0, recv, false);
        // Send my first interior plane down, receive my high halo from above.
        plane(1, send, true);
        MPI_Sendrecv(send.data(), static_cast<int>(count), MPI_DOUBLE, lo, 20 + axis,
                     recv.data(), static_cast<int>(count), MPI_DOUBLE, hi, 20 + axis,
                     d.cart, MPI_STATUS_IGNORE);
        plane(last + 1, recv, false);
    }
}

// ---------------------------------------------------------------------------
// Collective assertion. Every rank must call it with its own local verdict;
// the returned verdict is the AND across the communicator, so all ranks
// agree on whether to continue. Rank 0 prints the one-line result.
// ---------------------------------------------------------------------------
class Checks
{
public:
    Checks(MPI_Comm comm, const std::string &vignette)
        : m_comm(comm), m_vignette(vignette)
    {
        MPI_Comm_rank(m_comm, &m_rank);
        MPI_Comm_size(m_comm, &m_size);
        if (m_rank == 0)
            std::printf("\n=== %s (%d rank%s) ===\n",
                        m_vignette.c_str(), m_size, m_size == 1 ? "" : "s");
    }

    bool check_all(const std::string &name, bool local_ok, const std::string &detail = "")
    {
        int ok = local_ok ? 1 : 0;
        int all_ok = 0;
        MPI_Allreduce(&ok, &all_ok, 1, MPI_INT, MPI_MIN, m_comm);

        // Report the lowest-numbered failing rank so the log names a culprit.
        int culprit = local_ok ? m_size : m_rank;
        int first_bad = m_size;
        MPI_Allreduce(&culprit, &first_bad, 1, MPI_INT, MPI_MIN, m_comm);

        if (m_rank == 0)
        {
            std::printf("  [%s] %-42s", all_ok ? "PASS" : "FAIL", name.c_str());
            if (!all_ok)
                std::printf("  (first failing rank: %d)", first_bad);
            if (!detail.empty())
                std::printf("  %s", detail.c_str());
            std::printf("\n");
            std::fflush(stdout);
        }

        if (!all_ok)
            ++m_failures;
        return all_ok != 0;
    }

    // Returns the process exit code. Identical on every rank by construction.
    int finish() const
    {
        if (m_rank == 0)
        {
            if (m_failures == 0)
                std::printf("=== %s: ALL CHECKS PASSED ===\n\n", m_vignette.c_str());
            else
                std::printf("=== %s: %d CHECK(S) FAILED ===\n\n",
                            m_vignette.c_str(), m_failures);
            std::fflush(stdout);
        }
        return m_failures == 0 ? 0 : 1;
    }

    int rank() const { return m_rank; }
    int size() const { return m_size; }

private:
    MPI_Comm m_comm;
    std::string m_vignette;
    int m_rank = 0;
    int m_size = 1;
    int m_failures = 0;
};

} // namespace insitu

#endif // INSITU_HARNESS_H
