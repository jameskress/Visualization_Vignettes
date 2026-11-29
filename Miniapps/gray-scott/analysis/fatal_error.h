#pragma once

// How the analysis reader stops on an error (#199).
//
// Every error in the reader ends the job: there is nothing to recover. The
// one thing that matters is that the cause gets printed before anything
// else can go wrong. Two things used to get in the way:
//
// * Unwinding. An exception thrown out of a backend's step loop destroyed
//   the backend before main()'s catch could print it, and the destructors
//   call collectives (BP5 and SST Close(), catalyst_finalize). When only some
//   ranks threw, as BP5's TwoLevelShm aggregators do on a failed write, those
//   ranks entered Close() while the others were still in the step's own
//   collective. MPICH then aborted with "PMPI_Gather: Message truncated" and
//   the real error (a full quota, EDQUOT) was never printed; another run hung.
//   So a backend's Run() is called inside a catch that aborts at once, while
//   the backend is still alive, and destructors skip their collectives when
//   ReaderUnwinding() says an exception is in flight.
// * MPMD. World rank 0 is a simulation rank, so every rank that fails prints
//   its own line (#78).

#include <mpi.h>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <iostream>
#include <string>
#include <system_error>

// True while an exception is propagating. Every exception in the reader ends
// in MPI_Abort, so a destructor that runs now must not enter a collective:
// the other ranks may be in a different one, or in none. On success it is
// false and the destructors behave as before.
inline bool ReaderUnwinding()
{
    return std::uncaught_exceptions() > 0;
}

// Prints "[analysis-reader rank R] Fatal error: <what>" on this rank and
// aborts the whole job. saved_errno is errno as close to the failure as the
// caller could take it; it is printed when non-zero. ADIOS2's own messages
// already carry the system error text (FilePOSIX: "couldn't write to file
// ... errno 28: No space left on device"), so this is a second witness, not
// the only one.
[[noreturn]] inline void AbortReader(const std::string &what, int saved_errno = 0)
{
    int rank = -1;
    int initialized = 0;
    MPI_Initialized(&initialized);
    if (initialized)
        MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    std::cout.flush();
    std::cerr << "[analysis-reader rank " << rank << "] Fatal error: " << what;
    if (saved_errno != 0)
        std::cerr << " (errno " << saved_errno << ": " << std::strerror(saved_errno) << ")";
    std::cerr << std::endl;
    MPI_Abort(MPI_COMM_WORLD, 1);
    std::abort(); // MPI_Abort does not return; this keeps [[noreturn]] honest
}

// The same for an exception just caught: its what(), plus the error code of a
// std::system_error (std::ios_base::failure is one, and ADIOS2 throws it for
// transport errors).
[[noreturn]] inline void AbortReader(const std::string &context, const std::exception &e, int saved_errno)
{
    std::string what = context.empty() ? std::string(e.what()) : context + ": " + e.what();
    if (const auto *se = dynamic_cast<const std::system_error *>(&e))
        what += std::string(" [") + se->code().category().name() + " error " +
                std::to_string(se->code().value()) + "]";
    AbortReader(what, saved_errno);
}
