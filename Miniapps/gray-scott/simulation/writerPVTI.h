#ifndef __WRITERPVTI_H__
#define __WRITERPVTI_H__

#include "writer.h"
#include "mesh_blueprint.h"
#include "gray-scott.h"
#include "settings.h"
#include <mpi.h>
#include <vector>
#include <vtkVersion.h>
#include <vtkSmartPointer.h>
#include <vtkXMLPImageDataWriter.h>
#include <vtkImageData.h>
#include <vtkPointData.h>
#include <vtkDoubleArray.h>
#include <vtkFloatArray.h>
#include <vtkLogger.h>
#include <vtkMPIController.h>

class WriterPVTI : public Writer
{
    void CreateWriter(const Settings &settings, const GrayScott &sim, MPI_Comm comm, int rank) override;
    void open(const std::string &fname, bool append, int rank) override;
    void write(int step, const GrayScott &sim, int rank, int numRanks) override;
    void close(int rank) override;
    void printSelf() override;
    std::string backendVersion() const override
    {
        // "owned-cell pieces" marks the #181 layout in each run's metadata:
        // wrap includes a gather and io writes less than before it.
        return std::string("VTK ") + vtkVersion::GetVTKVersion() + " vtkXMLPImageDataWriter, owned-cell pieces";
    }

private:
    // This rank's piece of u and v (owned points plus the shared plane
    // above), gathered each write and borrowed by its image data (#181).
    std::vector<double> u_piece, v_piece;
};

#endif
