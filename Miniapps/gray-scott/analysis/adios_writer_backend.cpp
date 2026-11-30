#include "adios_writer_backend.h"
#include "fatal_error.h"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cstdlib>
#include <filesystem>
#include <sstream>
#include <stdexcept>
#include <system_error>
#include <unistd.h>

namespace
{
    adios2::ADIOS MakeAdios(MPI_Comm comm)
    {
        if (std::filesystem::exists("adios2.xml"))
            return adios2::ADIOS("adios2.xml", comm);
        return adios2::ADIOS(comm);
    }

    std::string Lower(std::string text)
    {
        std::transform(text.begin(), text.end(), text.begin(),
                       [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        return text;
    }

    // SST with a marshalling other than BP5 (FFS) ignores a memory selection
    // and sends the first values of the buffer as if they were contiguous
    // (ADIOS2 2.11, SstWriter.tcc). Before ADIOS2 2.9.2 its BP5 marshalling
    // did the same. BP5 files honour it.
    bool HonoursMemorySelection(adios2::IO &io)
    {
        const std::string engine = Lower(io.EngineType());
        if (engine != "sst" && engine != "effis") // effis is SST under another name
            return true;
#if !defined(ADIOS2_VERSION) || ADIOS2_VERSION < 20902
        return false;
#endif
        // SST reads only the exact key MarshalMethod (ADIOS2 2.11,
        // SstParamParser.cpp); any other spelling is ignored, so read the
        // same key the engine does.
        const auto params = io.Parameters();
        const auto it = params.find("MarshalMethod");
        if (it != params.end())
            return Lower(it->second) == "bp5";
        return true; // SST marshals with BP5 by default
    }
    // GS_READER_TEST_FAIL_WRITE: a comma-separated list of ranks of the
    // reader communicator whose first write fails (the test hook in
    // adios_writer_backend.h). Unset in every real run.
    bool TestFailsWrite(MPI_Comm comm)
    {
        const char *list = std::getenv("GS_READER_TEST_FAIL_WRITE");
        if (list == nullptr || *list == '\0')
            return false;
        int rank = 0;
        MPI_Comm_rank(comm, &rank);
        std::stringstream ss(list);
        std::string item;
        while (std::getline(ss, item, ','))
            if (!item.empty() && std::stoi(item) == rank)
                return true;
        return false;
    }
} // end anonymous namespace

AdiosWriterBackend::AdiosWriterBackend(const BackendOptions &opts)
    : m_opts(opts),
      m_perf_logger("reader_timers",
                    [&]() { int rank; MPI_Comm_rank(opts.comm, &rank); return rank; }(),
                    [&]() { char hostname[256]; gethostname(hostname, sizeof(hostname)); return std::string(hostname); }(),
                    {"ADIOS_Wait", "ADIOS_Read_U", "ADIOS_Read_V", "ADIOS_EndStep", "Halo_Exchange", "Step_Latency", "ADIOS_Write_Time", "total_step",
                     "Read_Setup", "Read_Alloc"},
                    {"minflt_alloc", "minflt_endstep"}),
      m_reader(m_opts, m_perf_logger),
      m_adios(MakeAdios(m_reader.GetComm()))
{
    m_io_out = m_adios.DeclareIO("AnalysisOutput");
    if (m_io_out.EngineType().empty())
        m_io_out.SetEngine("BP5");
    m_test_fail_write = TestFailsWrite(m_reader.GetComm());
    // A slab's owned points are a prefix of its buffer, so an engine that
    // ignores the memory selection still sends the right values. A brick's
    // are not. Packing them into a contiguous buffer does not help either:
    // with ADIOS2 2.11 an 8-reader brick written through SST with FFS read
    // back wrong even then, while the same packed blocks through BP5
    // marshalling were bitwise identical. Refuse the combination.
    if (m_opts.read_decomposition == "brick" && !HonoursMemorySelection(m_io_out))
        throw std::runtime_error(
            "AnalysisOutput: SST cannot carry a brick decomposition with this ADIOS2 "
            "(it needs MarshalMethod=BP5 and ADIOS2 2.9.2 or later); use a BP5 file or -D slab");
    m_writer = m_io_out.Open(m_opts.adios_output_file, adios2::Mode::Write);
    m_writer_open = true;
}

AdiosWriterBackend::~AdiosWriterBackend()
{
    // Close() is collective. While an exception is in flight the other ranks
    // may be in a different collective (fatal_error.h, #199): leave the file
    // as it is, the job is about to be aborted anyway.
    if (m_writer_open && !ReaderUnwinding())
    {
        // A Close() that fails (the last metadata write on a full disk) is
        // reported and stops the job: swallowed, it left the other ranks in
        // MPI_Finalize and a file that does not read back.
        try
        {
            m_writer.Close();
        }
        catch (const std::exception &e)
        {
            const int saved_errno = errno;
            AbortReader("ADIOS2 Close of " + m_opts.adios_output_file + " failed", e, saved_errno);
        }
        catch (...)
        {
            AbortReader("ADIOS2 Close of " + m_opts.adios_output_file + " failed (unknown exception)");
        }
    }
}

void AdiosWriterBackend::Run()
{
    const auto &opts = m_reader.GetOptions();

    while (m_reader.NextStep())
    {
        m_perf_logger.start("total_step");
        const size_t step = m_reader.CurrentStep();

        // Members, kept across steps: a fresh pair of field-sized buffers
        // each step is zero-filled and page-faulted in again (ascent_backend.cpp).
        std::vector<double> &u_buf = m_u_buf;
        std::vector<double> &v_buf = m_v_buf;
        RepartitionInfo read_info;
        m_reader.ReadRepartition(opts.u_var, u_buf, read_info);
        m_reader.ReadRepartition(opts.v_var, v_buf, read_info);
        // The deferred reads complete at EndStep(); then the simulation can go
        // on while we write (#42).
        const double faults = ProcessMinorFaults();
        m_reader.EndStep();
        m_perf_logger.setCounter("minflt_endstep", ProcessMinorFaults() - faults);
        m_perf_logger.setCounter("minflt_alloc", m_reader.TakeAllocFaults());

        // ReadRepartition adds the neighbour's first plane on every axis
        // where this piece is not the last. Write only the owned points: the
        // buffer holds local_dims, of which the owned box starts at zero, so
        // a memory selection picks it out on any axis (slab or brick).
        const auto &write_dims = read_info.owned_dims;
        size_t owned_count = write_dims.empty() ? 0 : 1;
        for (size_t n : write_dims)
            owned_count *= n;

        m_perf_logger.start("ADIOS_Write_Time");
        // A failed write (a full disk or quota) throws on some ranks only:
        // with BP5's TwoLevelShm aggregation the aggregators rethrow after
        // draining their node (the release_213 ADIOS2 on Shaheen), while the
        // other ranks wait in EndStep's metadata gather. Report it here and
        // abort, before anything can unwind into a collective (fatal_error.h,
        // #199). ADIOS2 2.9 and 2.11 can instead hang inside EndStep, in a
        // collective of their own, before anything is thrown.
        try
        {
            m_writer.BeginStep();
            for (auto *field : {&opts.u_var, &opts.v_var})
            {
                if (field->empty())
                    continue;
                auto var = m_io_out.InquireVariable<double>(*field);
                if (!var)
                    var = m_io_out.DefineVariable<double>(*field, read_info.global_dims, read_info.local_start, write_dims);
                else
                    var.SetSelection({read_info.local_start, write_dims});
                if (owned_count == 0)
                    continue; // more readers than planes: this one owns nothing
                // The whole buffer box when nothing is trimmed: same as no memory
                // selection, and ADIOS2 2.9 has no argument-free overload.
                var.SetMemorySelection({adios2::Dims(read_info.local_dims.size(), 0), read_info.local_dims});
                m_writer.Put(var, (field == &opts.u_var ? u_buf : v_buf).data());
            }
            if (m_test_fail_write)
            {
                // Stands in for an aggregator's rethrow: the other ranks are
                // in EndStep's collectives while this one is not.
                m_test_fail_write = false;
                errno = ENOSPC;
                throw std::system_error(ENOSPC, std::generic_category(),
                                        "GS_READER_TEST_FAIL_WRITE: simulated write failure in EndStep");
            }
            m_writer.EndStep(); // the Puts are deferred: the buffers live until here
        }
        catch (const std::exception &e)
        {
            const int saved_errno = errno;
            AbortReader("ADIOS2 write of step " + std::to_string(step) + " to " + m_opts.adios_output_file +
                            " failed (check the disk quota and free space first)",
                        e, saved_errno);
        }
        m_perf_logger.stop("ADIOS_Write_Time");

        m_perf_logger.stop("total_step");
        m_perf_logger.logStep(step);
    }
    // Write the timings now, before teardown can get stuck (#75). The
    // destructor closes the file; by then main() has armed the guard. BP5
    // has written every step's data and metadata at its EndStep.
    m_perf_logger.finalize();
}
