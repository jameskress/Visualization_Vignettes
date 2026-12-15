# Configure Gray-Scott against the Shaheen stack, from a build directory one
# level below Miniapps/gray-scott (source MODULES.sh first). Extra arguments
# go to CMake after these and override them (the last -D of a variable wins),
# e.g. -DAscent_DIR=...; build-gray-scott.sh, which takes the install prefix
# as its own argument (and refuses another -DCMAKE_INSTALL_PREFIX), does
# all of this and checks and records the build's provenance.
cmake \
-Dcatalyst_DIR=/scratch/kressjm/Visualization_Vignettes/software/paraview-6.2.1-gcc13-blocksort-build/install/lib/cmake/catalyst-2.0 \
-DVTK_DIR=/scratch/kressjm/Visualization_Vignettes/software/paraview-6.2.1-gcc13-blocksort-build/install/lib/cmake/paraview-6.2/vtk \
-DAscent_DIR=/scratch/kressjm/Visualization_Vignettes/software/ascent-0.9.6-gcc13-install/ascent-checkout/lib/cmake/ascent \
-DADIOS2_DIR=/scratch/kressjm/Visualization_Vignettes/software/adios2-r213-8d7270164-gcc13-install/lib64/cmake/adios2 \
-Dkombynelite_DIR=/scratch/kressjm/Visualization_Vignettes/software/kombynelite-v1.5-linux-x86_64/lib/cmake/kombynelite \
-DENABLE_TIMERS=1 \
-DCMAKE_BUILD_TYPE=RelWithDebInfo \
-DENABLE_ASCENT=ON \
-DENABLE_CATALYST=ON \
-DENABLE_ADIOS2=ON \
-DENABLE_KOMBYNELITE=OFF \
-DCMAKE_INSTALL_PREFIX=../install \
-DBUILD_ANALYSIS_READER=ON \
"$@" \
"${GS_SOURCE_DIR:-../}"
