#ifndef GS_TEARDOWN_GUARD_HPP
#define GS_TEARDOWN_GUARD_HPP

// Bounded teardown (#75).
//
// In transit runs can finish every step, write every output and the
// performance log, and then never exit: ADIOS2 SST's RDMA data plane can
// hang in its writer teardown (libfabric fi_close spinning on a lock), and
// every other rank then waits in MPI_Finalize. Nothing in SST bounds that.
//
// Arm a TeardownGuard once everything that matters is written, just before
// closing the output and calling MPI_Finalize. If the guard is still armed
// after `seconds`, it logs why and ends the process with status 0: the
// results are on disk, so a stuck shutdown must not cost the job its
// remaining allocation. seconds <= 0 disables it.

#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <functional>
#include <mutex>
#include <string>
#include <thread>

class TeardownGuard
{
public:
    // reader_done (optional): for a streaming writer, true once the in transit
    // reader has finished its work (reader_done_marker.hpp). Until then the
    // writer is waiting for the reader, not stuck, so the guard keeps
    // waiting (up to max_reader_wait seconds in all) and gives teardown its
    // full `seconds` again from the moment the reader is done. Called on the
    // guard's thread: it must not use MPI.
    TeardownGuard(double seconds, int rank, std::string who, std::function<bool()> reader_done = {},
                  double max_reader_wait = 3600.0, double poll_seconds = 10.0)
        : who_(std::move(who)), rank_(rank)
    {
        if (seconds <= 0.0)
            return;
        armed_ = true;
        watcher_ = std::thread([this, seconds, reader_done, max_reader_wait, poll_seconds] {
            using dsec = std::chrono::duration<double>;
            const auto start = std::chrono::steady_clock::now();
            std::unique_lock<std::mutex> lock(mutex_);
            auto disarmed = [this] { return !armed_; };
            if (cv_.wait_for(lock, dsec(seconds), disarmed))
                return;
            if (reader_done && !reader_done())
            {
                if (rank_ == 0)
                    log("teardown has waited %.0f s, but the in transit reader has not finished; "
                        "waiting for it (up to %.0f s in all)",
                        seconds, max_reader_wait);
                bool done = false;
                while (!done)
                {
                    const double waited = dsec(std::chrono::steady_clock::now() - start).count();
                    if (waited >= max_reader_wait)
                        break;
                    if (cv_.wait_for(lock, dsec(std::min(poll_seconds, max_reader_wait - waited)), disarmed))
                        return;
                    done = reader_done();
                }
                if (done)
                {
                    if (rank_ == 0)
                        log("the in transit reader has finished; teardown gets %.0f s more", seconds);
                    if (cv_.wait_for(lock, dsec(seconds), disarmed))
                        return;
                }
            }
            log("teardown did not finish within %.0f s (output close or MPI_Finalize is stuck); "
                "every output and the performance log are already written, so exiting now (#75)",
                seconds);
            std::fflush(stdout);
            std::_Exit(0);
        });
    }

    TeardownGuard(const TeardownGuard &) = delete;
    TeardownGuard &operator=(const TeardownGuard &) = delete;

    // Teardown finished in time.
    void disarm()
    {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            armed_ = false;
        }
        cv_.notify_all();
        if (watcher_.joinable())
            watcher_.join();
    }

    ~TeardownGuard() { disarm(); }

private:
    // One line on stderr, with the wall-clock time for matching against the
    // job's other logs.
    template <typename... Args> void log(const char *fmt, Args... args) const
    {
        char when[32];
        const std::time_t now = std::time(nullptr);
        std::strftime(when, sizeof when, "%Y-%m-%d %H:%M:%S", std::localtime(&now));
        std::fprintf(stderr, "[%s rank %d %s] ", who_.c_str(), rank_, when);
        std::fprintf(stderr, fmt, args...);
        std::fprintf(stderr, "\n");
        std::fflush(stderr);
    }

    std::string who_;
    int rank_;
    bool armed_ = false;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::thread watcher_;
};

#endif
