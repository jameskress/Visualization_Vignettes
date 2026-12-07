#ifndef GS_READER_DONE_MARKER_HPP
#define GS_READER_DONE_MARKER_HPP

// "The in transit reader has finished" marker (#243).
//
// A streaming writer (ADIOS2 SST) cannot tell a stuck teardown from a slow
// reader: its close waits until the reader has released the last steps, and
// in an MPMD job MPI_Finalize waits until the reader's ranks get there too.
// When the reader's last steps took longer than teardown_timeout_s, every
// writer rank's TeardownGuard fired, the writers exited without
// MPI_Finalize, and the reader, still working, died in its next collective
// (PMPI_Barrier: Other MPI error), failing a run whose results were written.
//
// So the reader marks its end: once Run() has written every output and the
// timings on every reader rank, reader rank 0 creates <stream>.reader-done.
// The writer's guard counts teardown time only from then on.
//
// Checking for the marker must not load the parallel file system from every
// writer rank, and the check runs on the guard's thread while the main thread
// may be stuck inside MPI, so it uses no MPI. One rank per node (chosen with
// MPI before the guard is armed) looks for the marker on the shared file
// system and, once it is there, creates a flag in node-local /dev/shm; the
// node's other ranks only look for that flag.

#include <mpi.h>

#include <cerrno>
#include <cstdio>
#include <fstream>
#include <functional>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>

namespace gs
{

inline std::string ReaderDoneMarkerPath(const std::string &stream) { return stream + ".reader-done"; }

inline bool PathExists(const std::string &path)
{
    struct stat st;
    return ::stat(path.c_str(), &st) == 0;
}

// Reader side: call on every reader rank after Run() returned. Collective
// over `comm`.
inline void MarkReaderDone(const std::string &stream, MPI_Comm comm)
{
    MPI_Barrier(comm); // every reader rank has finished its outputs
    int rank = 0;
    MPI_Comm_rank(comm, &rank);
    if (rank != 0)
        return;
    const std::string path = ReaderDoneMarkerPath(stream);
    std::ofstream out(path);
    out << "reader finished\n";
    if (!out)
        std::fprintf(stderr, "analysis-reader: could not create %s; the writer's teardown guard "
                             "will wait for it up to teardown_reader_wait_s\n",
                     path.c_str());
}

// Writer side: remove a marker left by an earlier run before the stream is
// opened (rank 0 only; the open that follows is collective).
inline void RemoveStaleReaderDoneMarker(const std::string &stream, int rank)
{
    if (rank == 0)
        ::unlink(ReaderDoneMarkerPath(stream).c_str());
}

// Writer side: built on the main thread before the guard is armed
// (collective over `comm`); done() is then safe to call from any thread.
class ReaderDoneWatch
{
public:
    ReaderDoneWatch(const std::string &stream, MPI_Comm comm, const std::string &shm_dir = "/dev/shm")
        : marker_(ReaderDoneMarkerPath(stream))
    {
        MPI_Comm node;
        MPI_Comm_split_type(comm, MPI_COMM_TYPE_SHARED, 0, MPI_INFO_NULL, &node);
        int node_rank = 0;
        MPI_Comm_rank(node, &node_rank);
        leader_ = node_rank == 0;
        long leader_pid = leader_ ? static_cast<long>(::getpid()) : 0;
        MPI_Bcast(&leader_pid, 1, MPI_LONG, 0, node);
        MPI_Comm_free(&node);
        flag_ = shm_dir + "/gs-reader-done-" + std::to_string(std::hash<std::string>{}(marker_)) + "-" +
                std::to_string(leader_pid);
        if (leader_)
            ::unlink(flag_.c_str());
        MPI_Barrier(comm); // no rank reads a stale flag
    }

    // Without MPI, for tests: this rank's role and the node flag given.
    ReaderDoneWatch(std::string marker, std::string flag, bool leader)
        : marker_(std::move(marker)), flag_(std::move(flag)), leader_(leader)
    {
    }

    ReaderDoneWatch(const ReaderDoneWatch &) = delete;
    ReaderDoneWatch &operator=(const ReaderDoneWatch &) = delete;

    ~ReaderDoneWatch()
    {
        if (leader_)
            ::unlink(flag_.c_str());
    }

    bool done() const
    {
        if (!leader_)
            return PathExists(flag_);
        if (!PathExists(marker_))
            return false;
        std::ofstream(flag_) << "1\n";
        return true;
    }

    const std::string &marker() const { return marker_; }

private:
    std::string marker_;
    std::string flag_;
    bool leader_ = false;
};

} // namespace gs

#endif
