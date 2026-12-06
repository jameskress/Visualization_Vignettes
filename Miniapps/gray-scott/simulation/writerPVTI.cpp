#include "writerPVTI.h"
#include <vtkImageAlgorithm.h>
#include <vtkInformation.h>
#include <vtkInformationVector.h>
#include <vtkStreamingDemandDrivenPipeline.h>

#include <algorithm>
#include <chrono>

//--------------------------------------------------------------
//  image source
//--------------------------------------------------------------

class ImageSource : public vtkImageAlgorithm
{
public:
    ImageSource(int L, const GrayScott &sim, std::vector<double> &u_piece, std::vector<double> &v_piece);
    // Time spent building the vtkImageData in the last pipeline update (s).
    double wrap_seconds() const { return wrap_s_; }
    std::uint64_t wrap_allocs = 0, wrap_alloc_bytes = 0;
    const void *u_handed = nullptr;

private:
    double origin_[3], spacing_[3];
    int wholeExtent_[6], localExtent_[6];
    int L_;
    const GrayScott &sim_;
    std::vector<double> &u_piece_, &v_piece_;
    double wrap_s_ = 0.0;

    void setWholeExtent(int x1, int x2, int y1, int y2, int z1, int z2);
    void setLocalExtent(int x1, int x2, int y1, int y2, int z1, int z2);
    void setOrigin(double ox, double oy, double oz);
    void setSpacing(double sx, double sy, double sz);

    int RequestInformation(vtkInformation *, vtkInformationVector **, vtkInformationVector *outputVector);

    void ExecuteDataWithInformation(vtkDataObject *, vtkInformation *outInfo);

    int FillOutputPortInformation(int port, vtkInformation *info);
};

// Points in one rank's piece: its owned points plus the first plane of the
// neighbour above on each axis (#181).
static std::size_t piece_points(const GrayScott &sim)
{
    return (sim.size_x + 1) * (sim.size_y + 1) * (sim.size_z + 1);
}

ImageSource::ImageSource(int L, const GrayScott &sim, std::vector<double> &u_piece,
                         std::vector<double> &v_piece)
    : L_(L), sim_(sim), u_piece_(u_piece), v_piece_(v_piece)
{
    // The standard PVTI layout (#181): each piece holds the cells this rank
    // owns and nothing else, and neighbouring pieces share one point plane.
    // Same geometry and ownership as the shared Blueprint description
    // (mesh_blueprint.h): spacing 0.1, extents in global point indices, a
    // cell owned by the rank owning its low corner. So a piece runs from
    // offset to offset + size on each axis (the last point is the
    // neighbour's first, from the halo), and the whole extent is 0 to L,
    // the periodic wrap-around cells included.
    //
    // No vtkGhostType is written. Ghost flags in a file describe the
    // writer's decomposition, and ParaView's parallel .pvti reader ignores
    // the file's pieces and splits the whole extent its own way, so flags
    // that are right for the writer are wrong for the reader. Before #181
    // each piece was the full ghosted block (whole extent -1 to L) with the
    // low halo flagged; on 4 pvbatch ranks a flagged overlap layer landed
    // only where it was a ghost and was dropped, a seam at every boundary
    // (tests/pvti_parallel_read). Readers make their own ghosts
    // (GhostCells) when a filter needs them.
    this->setOrigin(0.0, 0.0, 0.0);
    this->setSpacing(gs_mesh::kSpacing, gs_mesh::kSpacing, gs_mesh::kSpacing);
    const int x0 = static_cast<int>(sim_.offset_x);
    const int y0 = static_cast<int>(sim_.offset_y);
    const int z0 = static_cast<int>(sim_.offset_z);
    this->setLocalExtent(x0, x0 + static_cast<int>(sim_.size_x), y0, y0 + static_cast<int>(sim_.size_y), z0,
                         z0 + static_cast<int>(sim_.size_z));
    this->setWholeExtent(0, this->L_, 0, this->L_, 0, this->L_);
    this->SetNumberOfInputPorts(0);
}

void ImageSource::setOrigin(double ox, double oy, double oz)
{
    this->origin_[0] = ox;
    this->origin_[1] = oy;
    this->origin_[2] = oz;
}

void ImageSource::setSpacing(double sx, double sy, double sz)
{
    this->spacing_[0] = sx;
    this->spacing_[1] = sy;
    this->spacing_[2] = sz;
}

void ImageSource::setLocalExtent(int x1, int x2, int y1, int y2, int z1, int z2)
{
    this->localExtent_[0] = x1;
    this->localExtent_[1] = x2;
    this->localExtent_[2] = y1;
    this->localExtent_[3] = y2;
    this->localExtent_[4] = z1;
    this->localExtent_[5] = z2;
}

void ImageSource::setWholeExtent(int x1, int x2, int y1, int y2, int z1, int z2)
{
    this->wholeExtent_[0] = x1;
    this->wholeExtent_[1] = x2;
    this->wholeExtent_[2] = y1;
    this->wholeExtent_[3] = y2;
    this->wholeExtent_[4] = z1;
    this->wholeExtent_[5] = z2;
}
int ImageSource::RequestInformation(vtkInformation *, vtkInformationVector **, vtkInformationVector *outputVector)
{
    vtkInformation *outInfo = outputVector->GetInformationObject(0);

    outInfo->Set(vtkStreamingDemandDrivenPipeline::WHOLE_EXTENT(), wholeExtent_, 6);
    outInfo->Set(vtkDataObject::ORIGIN(), origin_, 3);
    outInfo->Set(vtkDataObject::SPACING(), spacing_, 3);
    outInfo->Set(vtkStreamingDemandDrivenPipeline::UPDATE_EXTENT(), localExtent_, 6);

    // log object info
    std::stringstream streamOut;
    outInfo->Print(streamOut);
    vtkLog(MAX, "" << streamOut.str());

    vtkDataObject::SetPointDataActiveScalarInfo(outInfo, VTK_DOUBLE, 1);

    outInfo->Set(CAN_PRODUCE_SUB_EXTENT(), 1);

    return 1;
}

/**
 * Converting double result to float to save space
 */
void ImageSource::ExecuteDataWithInformation(vtkDataObject *, vtkInformation *outInfo)
{
    const auto t0 = std::chrono::steady_clock::now();
    const AllocSnapshot wrap_alloc;
    vtkImageData *imageData = vtkImageData::GetData(outInfo);
    imageData->SetExtent(localExtent_);
    imageData->SetSpacing(spacing_);
    imageData->SetOrigin(origin_);

    // The piece is a sub-block of the solver's ghosted arrays (local indices
    // 1 .. size + 1 on each axis), not contiguous in them, so u and v are
    // gathered into buffers the writer allocated once at start-up: one copy
    // per write, no allocation (#181). VTK borrows the buffers
    // (SetArray with save = 1). The halo is current: main.cpp refreshes it
    // before every write.
    const std::size_t gx = sim_.size_x + 2, gy = sim_.size_y + 2;
    const std::size_t nx = sim_.size_x + 1, ny = sim_.size_y + 1, nz = sim_.size_z + 1;
    const std::vector<double> &u = sim_.u_ghost();
    const std::vector<double> &v = sim_.v_ghost();
    std::size_t n = 0;
    for (std::size_t k = 1; k <= nz; k++)
        for (std::size_t j = 1; j <= ny; j++, n += nx)
        {
            // One row of the piece is contiguous in both arrays.
            const std::size_t row = 1 + gx * (j + gy * k);
            std::copy_n(u.begin() + row, nx, u_piece_.begin() + n);
            std::copy_n(v.begin() + row, nx, v_piece_.begin() + n);
        }
    const vtkIdType npts = static_cast<vtkIdType>(u_piece_.size());
    auto var_u = vtkSmartPointer<vtkDoubleArray>::New();
    var_u->SetName("u");
    var_u->SetArray(u_piece_.data(), npts, 1);
    auto var_v = vtkSmartPointer<vtkDoubleArray>::New();
    var_v->SetName("v");
    var_v->SetArray(v_piece_.data(), npts, 1);

    imageData->GetPointData()->AddArray(var_u);
    imageData->GetPointData()->AddArray(var_v);
    wrap_s_ = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    wrap_allocs = wrap_alloc.delta_calls();
    wrap_alloc_bytes = wrap_alloc.delta_bytes();
    u_handed = var_u->GetVoidPointer(0);
}

int ImageSource::FillOutputPortInformation(int port, vtkInformation *info)
{
    if (port == 0)
        return vtkImageAlgorithm::FillOutputPortInformation(port, info);

    return 0;
}

//--------------------------------------------------------------
//  Writer
//--------------------------------------------------------------
void WriterPVTI::CreateWriter(const Settings &_settings, const GrayScott &sim, MPI_Comm comm, int rank)
{
    settings = _settings;
    // The piece buffers (#181), allocated here so writes allocate nothing
    // field-sized.
    u_piece.assign(piece_points(sim), 0.0);
    v_piece.assign(piece_points(sim), 0.0);
    vtkLog(TRACE, "");
    controller = static_cast<vtkMPIController *>(vtkMultiProcessController::GetGlobalController());
    if (!controller)
    {
        vtkLog(TRACE, "");
        controller = vtkSmartPointer<vtkMPIController>::New();
        controller->Initialize();
        vtkMultiProcessController::SetGlobalController(controller);
        vtkLog(TRACE, "Finished creating vtkMPIController");
    }
}

void WriterPVTI::open(const std::string &fname, bool append, int rank)
{
    writer = vtkSmartPointer<vtkXMLPImageDataWriter>::New();
    writer->SetController(controller);
    vtkLog(TRACE, "Finished opening vtkXMLPImageDataWriter");
}

void WriterPVTI::write(int step, const GrayScott &sim, int rank, int numRanks)
{
    vtkLogStartScope(TRACE, "Writing: VTK");
    if (!sim.size_x || !sim.size_y || !sim.size_z)
    {
        return;
    }

    vtkLogStartScope(TRACE, "Creating custom ImageSource object");
    ImageSource *source = new ImageSource(int(settings.L), sim, u_piece, v_piece);
    vtkLogEndScope("Creating custom ImageSource object");

    // =================================================================
    // LOGIC: Overwrite Logic (Filename Masking)
    // =================================================================

    // 1. Determine the Step Index
    // If we want to overwrite, we force the index to 0.
    // This ensures the filename string is identical every time (e.g. "output-0000.pvti")
    int file_step_idx = (settings.overwrite_last_step) ? 0 : step;

    // 2. Prepare the Filename Pattern
    std::string fmt = settings.output_file_name;

    // Simple fix: Replace "ts" with "d" if it looks like a format specifier
    size_t pos = fmt.find("ts");
    if (pos != std::string::npos && pos > 0)
    {
        // Replace 'ts' with 'd' (e.g., %04ts -> %04d)
        fmt.replace(pos, 2, "d");
    }

    // Ensure the extension is .pvti for parallel writing
    size_t ext_pos = fmt.rfind(".vti");
    if (ext_pos != std::string::npos)
    {
        fmt.replace(ext_pos, 4, ".pvti");
    }

    // 3. Generate the Filename
    char filename[1024];
    snprintf(filename, sizeof(filename), fmt.c_str(), file_step_idx);

    // =================================================================

    writer->SetFileName(filename);
    writer->SetInputConnection(source->GetOutputPort());
    writer->SetNumberOfPieces(numRanks);
    writer->SetStartPiece(rank);
    writer->SetEndPiece(rank);
    writer->SetGhostLevel(0);

    writer->SetUseSubdirectory(true);

    writer->SetCompressorTypeToNone();
    // Wrap is the image build inside the pipeline update; the rest of
    // Write() is file I/O (and the rank 0 .pvti header).
    const auto t0 = std::chrono::steady_clock::now();
    writer->Write();
    const double total = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    phases.wrap_s = source->wrap_seconds();
    phases.execute_s = 0.0;
    phases.io_s = total - phases.wrap_s;
    phases.split = true;
    phases.wrap_allocs = source->wrap_allocs;
    phases.wrap_alloc_bytes = source->wrap_alloc_bytes;
    // Since #181 PVTI hands VTK its own piece buffers, filled by one gather
    // (docs/in-situ-backends.md, Zero-copy). VTK must borrow those buffers
    // and not copy them again.
    check_zero_copy(source->u_handed, u_piece.data(), "PVTI u piece");

    vtkLogEndScope("Writing: VTK");

    source->Delete();
}

void WriterPVTI::close(int rank)
{
    vtkLog(TRACE, "");
}

void WriterPVTI::printSelf()
{
    vtkLog(TRACE, "This is writer type PVTI ");
}
