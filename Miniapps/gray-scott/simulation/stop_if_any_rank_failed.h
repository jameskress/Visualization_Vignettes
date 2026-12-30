#ifndef __STOP_IF_ANY_RANK_FAILED_H__
#define __STOP_IF_ANY_RANK_FAILED_H__

#include <climits>
#include <iostream>
#include <string>

#include <mpi.h>

// Collective over comm: end the job if any rank passes a non-empty error.
// Every rank must reach the same decision: a rank that went on while another
// waited to abort would hang in the next collective. The lowest failing rank
// reports, so there is always a message and only one (at 100k ranks, one line
// per rank would bury it).
inline void stop_if_any_rank_failed(const std::string &error, MPI_Comm comm, int rank)
{
    int first_bad = error.empty() ? INT_MAX : rank;
    MPI_Allreduce(MPI_IN_PLACE, &first_bad, 1, MPI_INT, MPI_MIN, comm);
    if (first_bad == INT_MAX)
        return;
    if (rank == first_bad)
        // One string, so output from a library or another rank cannot split it.
        std::cerr << "Error (rank " + std::to_string(rank) + "): " + error + ".\n" << std::flush;
    // Let the reporting rank finish writing before any rank's abort ends the job.
    MPI_Barrier(comm);
    MPI_Abort(MPI_COMM_WORLD, 1);
}

#endif // __STOP_IF_ANY_RANK_FAILED_H__
