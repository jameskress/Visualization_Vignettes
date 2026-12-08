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
//
// The flag lives in a directory other users can write to, so the leader
// creates it only as a new file (O_EXCL, never through a symbolic link) and a
// follower accepts it only as a regular file owned by this user. If the
// node's flag cannot be used (no /dev/shm, or a planted entry at its path),
// the node's followers check the marker on the shared file system
// themselves instead.

#include <mpi.h>

#include <cerrno>
#include <cstdio>
#include <fcntl.h>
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
// (collective over `comm`); done() is then called from the guard's thread
// only (it records whether it has written the node flag).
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
        flag_ = shm_dir + "/gs-reader-done-" + std::to_string(std::hash<std::string>{}(marker_)) + "-" +
                std::to_string(leader_pid);
        // The leader proves it can create the flag as a new file of its own
        // (and that nothing else sits at its path), then removes it again.
        int flag_ok = 1;
        if (leader_)
        {
            ::unlink(flag_.c_str());
            flag_ok = CreateFlag(flag_) ? 1 : 0;
            ::unlink(flag_.c_str());
        }
        MPI_Bcast(&flag_ok, 1, MPI_INT, 0, node);
        MPI_Comm_free(&node);
        flag_ok_ = flag_ok != 0;
        if (leader_ && !flag_ok_)
            std::fprintf(stderr, "teardown guard: cannot use the node flag %s; this node's ranks will check %s "
                                 "on the shared file system instead\n",
                         flag_.c_str(), marker_.c_str());
        MPI_Barrier(comm); // no rank reads a stale flag
    }

    // Without MPI, for tests: this rank's role and the node flag given.
    ReaderDoneWatch(std::string marker, std::string flag, bool leader, bool flag_ok = true,
                    int marker_every = 6)
        : marker_(std::move(marker)), flag_(std::move(flag)), leader_(leader), flag_ok_(flag_ok),
          marker_every_(marker_every > 0 ? marker_every : 1)
    {
    }

    ReaderDoneWatch(const ReaderDoneWatch &) = delete;
    ReaderDoneWatch &operator=(const ReaderDoneWatch &) = delete;

    ~ReaderDoneWatch()
    {
        if (leader_ && flag_written_)
            ::unlink(flag_.c_str());
    }

    bool done() const
    {
        if (!leader_)
        {
            if (!flag_ok_)
                return PathExists(marker_);
            if (IsOwnRegularFile(flag_))
                return true;
            // The leader may have found the reader done and still failed to
            // publish the flag (something planted at its path after setup).
            // Every marker_every_-th poll, look at the shared marker too: one
            // file system check per rank a minute at the default poll, so a
            // lost flag costs a minute, not the whole reader-wait deadline.
            return ++polls_ % marker_every_ == 0 && PathExists(marker_);
        }
        if (!PathExists(marker_))
            return false;
        if (flag_ok_ && !flag_written_)
            flag_written_ = CreateFlag(flag_);
        return true;
    }

    const std::string &marker() const { return marker_; }

private:
    // A new file only: fails, rather than follows or reuses, anything already
    // at `path` (a planted file or symbolic link included).
    static bool CreateFlag(const std::string &path)
    {
        const int fd = ::open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (fd < 0)
            return false;
        ::close(fd);
        return true;
    }

    static bool IsOwnRegularFile(const std::string &path)
    {
        struct stat st;
        return ::lstat(path.c_str(), &st) == 0 && S_ISREG(st.st_mode) && st.st_uid == ::getuid();
    }

    std::string marker_;
    std::string flag_;
    bool leader_ = false;
    bool flag_ok_ = true;
    mutable bool flag_written_ = false;
    int marker_every_ = 6;
    mutable long polls_ = 0;
};

} // namespace gs

#endif
