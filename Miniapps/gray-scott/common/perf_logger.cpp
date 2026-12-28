#include "perf_logger.hpp"

#include <sys/resource.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <limits>
#include <stdexcept>

#include "simulation/json.hpp"

namespace fs = std::filesystem;

namespace
{
struct Usage
{
    double rss_MB, user_s, sys_s;
};

Usage usage_now()
{
    struct rusage u;
    getrusage(RUSAGE_SELF, &u);
    return {u.ru_maxrss / 1024.0, // ru_maxrss is the high-water mark, in KiB on Linux
            u.ru_utime.tv_sec + u.ru_utime.tv_usec / 1e6,
            u.ru_stime.tv_sec + u.ru_stime.tv_usec / 1e6};
}

bool mpi_usable()
{
    int init = 0, fin = 0;
    MPI_Initialized(&init);
    MPI_Finalized(&fin);
    return init && !fin;
}
} // namespace

PerfLogger::PerfLogger(const std::string &run_dir, int rank, const std::string &hostname,
                       const std::vector<std::string> &timers,
                       const std::vector<std::string> &counters, MPI_Comm comm)
    : rank_(rank), hostname_(hostname), run_dir_(run_dir), comm_(comm), timer_names_(timers),
      counter_names_(counters)
{
    for (size_t i = 0; i < timer_names_.size(); i++)
        timer_index_[timer_names_[i]] = static_cast<int>(i);
    for (size_t i = 0; i < counter_names_.size(); i++)
        counter_index_[counter_names_[i]] = static_cast<int>(i);
    acc_.assign(timer_names_.size(), 0.0);
    cur_counters_.assign(counter_names_.size(), 0.0);
    started_.resize(timer_names_.size());

    std::error_code ec;
    fs::create_directories(run_dir_, ec);
    // Every rank must reach the run directory (it may be rank-local on a
    // non-shared file system). Agree on the outcome so all ranks stop
    // together instead of some waiting in the next collective.
    int ok = ec ? 0 : 1;
    if (comm_ != MPI_COMM_NULL)
        MPI_Allreduce(MPI_IN_PLACE, &ok, 1, MPI_INT, MPI_MIN, comm_);
    if (!ok)
        throw std::runtime_error("PerfLogger: cannot create " + run_dir_ +
                                 (ec ? ": " + ec.message() : std::string(" on another rank")));
}

// Logging must not stop a run, but a missing or partial record must not go
// unnoticed either: report and carry on.
static void report_write(const std::ofstream &out, const std::string &path)
{
    if (!out)
        std::fprintf(stderr, "PerfLogger: could not write %s; this run's performance record is incomplete\n",
                     path.c_str());
}

PerfLogger::~PerfLogger()
{
    // A logger that was never finalized still keeps its step records, but
    // only finalize() may use MPI (the destructor may run after MPI_Finalize).
    if (!finalized_)
        writeStepFile();
}

std::string PerfLogger::makeRunDir(const std::string &base, const std::string &label,
                                   MPI_Comm comm)
{
    int rank = 0;
    MPI_Comm_rank(comm, &rank);
    std::string dir;
    std::string error;
    if (rank == 0)
    {
        char stamp[32];
        std::time_t now = std::time(nullptr);
        std::strftime(stamp, sizeof stamp, "%Y%m%d-%H%M%S", std::gmtime(&now));
        const std::string stem = base + "/" + stamp + "_" + label;
        try
        {
            fs::create_directories(base);
            // create_directory is atomic and returns false if the directory
            // already exists, so two jobs starting in the same second (a job
            // array sharing one perf_dir) never get the same directory.
            dir = stem;
            for (int n = 2; !fs::create_directory(dir); n++)
                dir = stem + "_" + std::to_string(n);
        }
        catch (const std::exception &e)
        {
            error = e.what();
            dir.clear();
        }
    }
    // len < 0 tells every rank that rank 0 failed, so all of them stop
    // together instead of the others waiting in the next broadcast.
    int len = error.empty() ? static_cast<int>(dir.size()) : -1;
    MPI_Bcast(&len, 1, MPI_INT, 0, comm);
    if (len < 0)
        throw std::runtime_error("performance log: cannot create a run directory under '" + base +
                                 "'" + (error.empty() ? std::string() : ": " + error));
    dir.resize(len);
    MPI_Bcast(&dir[0], len, MPI_CHAR, 0, comm);
    return dir;
}

int PerfLogger::timerIndex(const std::string &name) const
{
    auto it = timer_index_.find(name);
    return it == timer_index_.end() ? -1 : it->second;
}

void PerfLogger::start(const std::string &name)
{
#ifdef ENABLE_TIMERS
    const int i = timerIndex(name);
    if (i >= 0)
        started_[i] = std::chrono::steady_clock::now();
#else
    (void)name;
#endif
}

void PerfLogger::stop(const std::string &name)
{
#ifdef ENABLE_TIMERS
    const auto end = std::chrono::steady_clock::now();
    const int i = timerIndex(name);
    if (i >= 0)
        acc_[i] += std::chrono::duration<double>(end - started_[i]).count();
#else
    (void)name;
#endif
}

void PerfLogger::add(const std::string &name, double seconds)
{
#ifdef ENABLE_TIMERS
    const int i = timerIndex(name);
    if (i >= 0)
        acc_[i] += seconds;
#else
    (void)name;
    (void)seconds;
#endif
}

double PerfLogger::elapsed(const std::string &name) const
{
    const int i = timerIndex(name);
    return i >= 0 ? acc_[i] : 0.0;
}

void PerfLogger::resetTimer(const std::string &name)
{
    const int i = timerIndex(name);
    if (i >= 0)
        acc_[i] = 0.0;
}

void PerfLogger::setCounter(const std::string &name, double value)
{
    auto it = counter_index_.find(name);
    if (it != counter_index_.end())
        cur_counters_[it->second] = value;
}

void PerfLogger::setStepPrint(const std::vector<std::pair<std::string, std::string>> &timer_labels)
{
    step_print_.clear();
    for (const auto &tl : timer_labels)
    {
        const int i = timerIndex(tl.first);
        if (i >= 0)
            step_print_.emplace_back(i, tl.second);
    }
}

void PerfLogger::logStep(int step)
{
#ifdef ENABLE_TIMERS
    const Usage u = usage_now();
    records_.push_back({step, u.rss_MB, u.user_s, u.sys_s, acc_, cur_counters_});

    if (!step_print_.empty() && comm_ != MPI_COMM_NULL)
    {
        std::vector<double> local(step_print_.size()), mx(step_print_.size());
        for (size_t k = 0; k < step_print_.size(); k++)
            local[k] = acc_[step_print_[k].first];
        MPI_Reduce(local.data(), mx.data(), static_cast<int>(local.size()), MPI_DOUBLE, MPI_MAX,
                   0, comm_);
        if (rank_ == 0)
        {
            std::string line = "[Step " + std::to_string(step) + "]";
            char buf[96];
            for (size_t k = 0; k < step_print_.size(); k++)
            {
                std::snprintf(buf, sizeof buf, "%s %s %.3f ms", k ? " |" : "",
                              step_print_[k].second.c_str(), mx[k] * 1e3);
                line += buf;
            }
            std::printf("%s\n", line.c_str());
        }
    }
#else
    (void)step;
#endif
    std::fill(acc_.begin(), acc_.end(), 0.0);
    std::fill(cur_counters_.begin(), cur_counters_.end(), 0.0);
}

void PerfLogger::writeMetadata(const std::string &meta_json)
{
    if (rank_ != 0)
        return;
    nlohmann::json meta = nlohmann::json::parse(meta_json, nullptr, false);
    if (meta.is_discarded() || !meta.is_object())
        meta = nlohmann::json::object();
    meta["schema_version"] = kSchemaVersion;
    meta["run_dir"] = run_dir_;
    meta["timers_enabled"] = timersEnabled();
    meta["timer_names"] = timer_names_;
    meta["counter_names"] = counter_names_;
    const std::string path = run_dir_ + "/metadata.json";
    std::ofstream out(path);
    out << meta.dump(2, ' ', false, nlohmann::json::error_handler_t::replace) << "\n";
    out.close();
    report_write(out, path);
}

void PerfLogger::setRunTotals(double loop_wall_s, int steps_run)
{
    loop_wall_s_ = loop_wall_s;
    steps_run_ = steps_run;
}

void PerfLogger::declareMark(const std::string &name)
{
    if (rank_ != 0)
        return;
    for (const auto &m : marks_)
        if (m.first == name)
            return;
    marks_.emplace_back(name, std::numeric_limits<double>::quiet_NaN());
}

void PerfLogger::setMark(const std::string &name, double unix_s)
{
    if (rank_ != 0)
        return;
    for (auto &m : marks_)
        if (m.first == name)
        {
            m.second = unix_s;
            return;
        }
    marks_.emplace_back(name, unix_s);
}

std::string PerfLogger::stepLines() const
{
    std::string lines;
    for (const Record &r : records_)
    {
        nlohmann::json t = nlohmann::json::object(), c = nlohmann::json::object();
        for (size_t i = 0; i < timer_names_.size(); i++)
            t[timer_names_[i]] = r.t[i];
        for (size_t i = 0; i < counter_names_.size(); i++)
            c[counter_names_[i]] = r.c[i];
        nlohmann::json j = {{"step", r.step},     {"rank", rank_},     {"host", hostname_},
                            {"rss_MB", r.rss_MB}, {"user_s", r.user_s}, {"sys_s", r.sys_s},
                            {"t", t},             {"c", c}};
        lines += j.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace);
        lines += "\n";
    }
    return lines;
}

static void write_lines(const std::string &dir, const char *pattern, int number,
                        const std::string &lines)
{
    std::error_code ec;
    fs::create_directories(dir + "/steps", ec);
    char name[48];
    std::snprintf(name, sizeof name, pattern, number);
    const std::string path = dir + name;
    std::ofstream out(path, std::ios::binary);
    out.write(lines.data(), static_cast<std::streamsize>(lines.size()));
    out.close();
    report_write(out, path);
}

void PerfLogger::writeStepFile() const
{
    if (records_.empty())
        return;
    write_lines(run_dir_, "/steps/rank_%05d.jsonl", rank_, stepLines());
}

void PerfLogger::writeNodeStepFile() const
{
    // One file per node instead of one per rank: at 122880 ranks, as many
    // files created at once in one directory are slow to write and slower
    // to read back. The ranks of a node send their lines to the node's
    // lowest rank, which writes steps/node_<its rank>.jsonl in rank order.
    // The lines are the same as in a per-rank file (each carries its rank).
    MPI_Comm node = MPI_COMM_NULL;
    MPI_Comm_split_type(comm_, MPI_COMM_TYPE_SHARED, rank_, MPI_INFO_NULL, &node);
    int node_rank = 0, node_size = 1;
    MPI_Comm_rank(node, &node_rank);
    MPI_Comm_size(node, &node_size);

    const std::string lines = stepLines();
    long long mine = static_cast<long long>(lines.size());
    std::vector<long long> sizes(node_rank == 0 ? node_size : 0);
    MPI_Gather(&mine, 1, MPI_LONG_LONG, sizes.data(), 1, MPI_LONG_LONG, 0, node);

    // A node whose lines are too big falls back to one file per rank,
    // decided together so no rank waits in a gather.
    int fits = 1;
    std::vector<int> counts, displs;
    if (node_rank == 0)
    {
        long long total = 0;
        for (long long n : sizes)
            total += n;
        // MPI counts are ints, and the leader must hold the whole node's
        // lines at once: past 256 MB (a few MB is typical) each rank
        // writes its own file instead.
        constexpr long long kNodeBudget = 256LL << 20;
        static_assert(kNodeBudget <= std::numeric_limits<int>::max(), "MPI counts are ints");
        fits = total <= kNodeBudget ? 1 : 0;
        if (fits)
        {
            counts.resize(node_size);
            displs.resize(node_size);
            int at = 0;
            for (int i = 0; i < node_size; i++)
            {
                counts[i] = static_cast<int>(sizes[i]);
                displs[i] = at;
                at += counts[i];
            }
        }
    }
    MPI_Bcast(&fits, 1, MPI_INT, 0, node);
    if (!fits)
    {
        if (!records_.empty())
            write_lines(run_dir_, "/steps/rank_%05d.jsonl", rank_, lines);
        MPI_Comm_free(&node);
        return;
    }

    std::string all;
    if (node_rank == 0)
        all.resize(static_cast<size_t>(displs.back()) + counts.back());
    MPI_Gatherv(lines.data(), static_cast<int>(mine), MPI_CHAR, node_rank == 0 ? &all[0] : nullptr,
                counts.data(), displs.data(), MPI_CHAR, 0, node);
    if (node_rank == 0 && !all.empty())
        write_lines(run_dir_, "/steps/node_%05d.jsonl", rank_, all);
    MPI_Comm_free(&node);
}

void PerfLogger::finalize()
{
    if (finalized_)
        return;
    finalized_ = true;

    if (comm_ == MPI_COMM_NULL || !mpi_usable())
    {
        writeStepFile();
        return;
    }
    // The high-water mark before the node's lines are gathered, so the
    // leader's gather buffer does not count as the run's memory.
    const double rss_high_water_MB = usage_now().rss_MB;
#ifdef ENABLE_TIMERS
    writeNodeStepFile();
#endif

    int procs = 1;
    MPI_Comm_size(comm_, &procs);

    // Per-rank totals over all steps, then min/sum/max across ranks.
    const size_t nt = timer_names_.size(), nc = counter_names_.size();
    std::vector<double> local(nt + nc + 1, 0.0);
    for (const Record &r : records_)
    {
        for (size_t i = 0; i < nt; i++)
            local[i] += r.t[i];
        for (size_t i = 0; i < nc; i++)
            local[nt + i] += r.c[i];
    }
    local[nt + nc] = rss_high_water_MB;
    const int n = static_cast<int>(local.size());
    std::vector<double> mn(n), mx(n), sum(n);
    MPI_Reduce(local.data(), mn.data(), n, MPI_DOUBLE, MPI_MIN, 0, comm_);
    MPI_Reduce(local.data(), mx.data(), n, MPI_DOUBLE, MPI_MAX, 0, comm_);
    MPI_Reduce(local.data(), sum.data(), n, MPI_DOUBLE, MPI_SUM, 0, comm_);

    if (rank_ != 0)
        return;

    const int steps = static_cast<int>(records_.size());
    const int total_i = timerIndex("total_step");
    const double total_mean = total_i >= 0 ? sum[total_i] / procs : 0.0;
    const double per_step_ms = steps_run_ > 0 ? 1e3 * loop_wall_s_ / steps_run_ : 0.0;

    nlohmann::json s;
    s["schema_version"] = kSchemaVersion;
    s["ranks"] = procs;
    s["timers_enabled"] = timersEnabled();
    s["steps_run"] = steps_run_;
    s["loop_wall_s"] = loop_wall_s_;
    s["loop_wall_per_step_ms"] = per_step_ms;
    s["rss_high_water_MB"] = {{"min", mn[n - 1]}, {"mean", sum[n - 1] / procs}, {"max", mx[n - 1]}};
    if (!marks_.empty())
    {
        nlohmann::json after = {{"clock", "unix_s"}};
        for (const auto &m : marks_)
            after[m.first] = std::isnan(m.second) ? nlohmann::json(nullptr) : nlohmann::json(m.second);
        s["startup_after_loop"] = after;
    }

    if (timersEnabled())
    {
        // Imbalance: max/mean - 1 across ranks of the per-rank total.
        // Fraction: mean total over the mean total_step.
        nlohmann::json timers = nlohmann::json::object();
        for (size_t i = 0; i < nt; i++)
        {
            const double mean = sum[i] / procs;
            timers[timer_names_[i]] = {
                {"total_s", {{"min", mn[i]}, {"mean", mean}, {"max", mx[i]}}},
                {"per_step_ms_mean", steps > 0 ? 1e3 * mean / steps : 0.0},
                {"imbalance", mean > 0 ? mx[i] / mean - 1.0 : 0.0},
                {"fraction_of_step", total_mean > 0 ? mean / total_mean : 0.0}};
        }
        s["timers"] = timers;
        nlohmann::json counters = nlohmann::json::object();
        for (size_t i = 0; i < nc; i++)
            counters[counter_names_[i]] = {{"total_all_ranks", sum[nt + i]},
                                           {"per_rank_min", mn[nt + i]},
                                           {"per_rank_max", mx[nt + i]}};
        s["counters"] = counters;
    }

    {
        const std::string path = run_dir_ + "/summary.json";
        std::ofstream out(path);
        out << s.dump(2, ' ', false, nlohmann::json::error_handler_t::replace) << "\n";
        out.close();
        report_write(out, path);
    }

    if (timersEnabled())
    {
        std::printf("\n==== Performance summary: %d ranks, %d steps, loop %.3f s (%.3f ms/step)\n",
                    procs, steps, loop_wall_s_, per_step_ms);
        std::printf("%-18s %12s %12s %12s %10s %9s\n", "timer", "min s", "mean s", "max s",
                    "imbalance", "of step");
        for (size_t i = 0; i < nt; i++)
        {
            if (mx[i] == 0.0)
                continue;
            const double mean = sum[i] / procs;
            std::printf("%-18s %12.6f %12.6f %12.6f %9.1f%% %8.1f%%\n", timer_names_[i].c_str(),
                        mn[i], mean, mx[i], mean > 0 ? 100.0 * (mx[i] / mean - 1.0) : 0.0,
                        total_mean > 0 ? 100.0 * mean / total_mean : 0.0);
        }
        std::printf("rss high water: max %.1f MB per rank\n", mx[n - 1]);
        std::printf("run directory: %s\n\n", run_dir_.c_str());
    }
}
