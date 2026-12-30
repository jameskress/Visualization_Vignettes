#ifndef __WRITERKOMBYNE_H__
#define __WRITERKOMBYNE_H__

#include "writer.h"
#include "mesh_blueprint.h"

#include <vector>
#include <vtkLogger.h>

// The Kombyne C API, from Kombyne-lite or from the public stub
#include <kombyne_execution.h>
#include <kombyne_data.h>
#include <kombyne_core_types.h>

class WriterKombyne : public Writer
{
public:
    WriterKombyne();
    ~WriterKombyne();

    void CreateWriter(const Settings &settings, const GrayScott &sim, MPI_Comm comm, int rank) override;
    void open(const std::string &fname, bool append, int rank) override;
    void write(int step, const GrayScott &sim, int rank, int numRanks) override;
    void close(int rank) override;
    void printSelf() override;
    std::string backendVersion() const override { return GS_KOMBYNE_VERSION; }
    std::string backendScript() const override { return settings.kombynelite_script_path; }

#ifdef GS_KOMBYNE_STUB
    // Why this rank cannot load libkombyne.so; empty when it can. The stub's
    // own message leaves out the loader's reason (a missing dependency, say).
    static std::string loadError();
    // Real path of the libkombyne.so in use; empty when none is loaded.
    static std::string libraryPath();
#endif

private:
    MPI_Comm m_comm = MPI_COMM_NULL;
    // Kombyne C-style handle for the pipeline collection
    kb_pipeline_collection_handle m_pipeline_collection = KB_HANDLE_NULL;
    // Borrowed by Kombyne every step (#23), so built once and kept here.
    gs_mesh::Ghosts m_ghosts;
    std::vector<double> m_x, m_y, m_z;
};

#endif // __WRITERKOMBYNE_H__
