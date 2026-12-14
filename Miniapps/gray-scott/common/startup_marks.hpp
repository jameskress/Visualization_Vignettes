#pragma once
//
// Start-up marks (#255): where a run's time goes before its first step.
//
// Each mark is a Unix time in seconds (microsecond resolution), taken on
// every rank with the system clock: MPI_Wtime can be a per-node clock, and
// these are compared with the job script's own timestamps. toJson() reduces
// every mark to its min and max over a communicator with one MPI_Allreduce
// and returns the "startup" object of metadata.json as text (no nlohmann
// here: the simulation and the analysis reader each use their own copy).
//
// The simulation and the reader take the same marks, in this order:
//   process_start      first line of main(), before MPI_Init_thread
//   mpi_init_done      MPI_Init_thread returned
//   comm_split_done    the communicator split (the reader's dup) returned
//   restart_read_done  the set-up done, with the checkpoint read if there is
//                      one; taken with or without a restart, in both programs
//   writer_open_done   the backend is open (Catalyst, Ascent, ADIOS2)
//   loop_start         just before metadata.json is written
// See README.md, Performance.

#include <chrono>
#include <cstdio>
#include <string>

#include <mpi.h>

namespace gs
{

inline double unix_now_s()
{
    using namespace std::chrono;
    return static_cast<double>(
               duration_cast<microseconds>(system_clock::now().time_since_epoch()).count()) /
           1e6;
}

class StartupMarks
{
public:
    enum Mark
    {
        kProcessStart,
        kMpiInitDone,
        kCommSplitDone,
        kRestartReadDone,
        kWriterOpenDone,
        kLoopStart,
        kCount
    };

    static const char *name(int m)
    {
        static const char *const names[kCount] = {"process_start",    "mpi_init_done",
                                                  "comm_split_done",  "restart_read_done",
                                                  "writer_open_done", "loop_start"};
        return names[m];
    }

    void set(Mark m) { t_[m] = unix_now_s(); }
    // The same time as an earlier mark (a step this run does not have).
    void setEqual(Mark m, Mark as) { t_[m] = t_[as]; }
    double get(Mark m) const { return t_[m]; }

    // Collective over comm: the min and max of every mark across its ranks,
    // in one MPI_Allreduce (MIN over each mark and its negation), as the
    // JSON object {"clock": "unix_s", "<mark>": {"min": t, "max": t}, ...}.
    std::string toJson(MPI_Comm comm) const
    {
        double v[2 * kCount];
        for (int i = 0; i < kCount; i++)
        {
            v[2 * i] = t_[i];
            v[2 * i + 1] = -t_[i];
        }
        MPI_Allreduce(MPI_IN_PLACE, v, 2 * kCount, MPI_DOUBLE, MPI_MIN, comm);
        std::string out = "{\"clock\": \"unix_s\"";
        char buf[128];
        for (int i = 0; i < kCount; i++)
        {
            std::snprintf(buf, sizeof buf, ", \"%s\": {\"min\": %.6f, \"max\": %.6f}", name(i),
                          v[2 * i], -v[2 * i + 1]);
            out += buf;
        }
        return out + "}";
    }

private:
    double t_[kCount] = {};
};

} // namespace gs
