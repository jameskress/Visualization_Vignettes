# ParaView 6.2 superbuild for the KVL workstation (KW61316), as built on 2026-11-07 (#19);
# ParaView 6.2.1 since 8 Dec 2026 (#182), built by build-gs-deps.sh with this file,
# with Viskores and ADIOS2 on like the Shaheen and Ibex site ParaView modules: the
# Catalyst vignette binary links this ParaView and its ADIOS2 2.12.1.
#
# The miniapp links VTK and Catalyst from this build, and Catalyst loads the same
# ParaView at run time, so there is only one VTK in the process.
#
# Needs CMake 3.26 or newer (the system has 3.22.1): CMake 3.31.9 lives under
# ~/packages/cmake-3.31.9-linux-x86_64. build-gs-deps.sh runs it for you; by hand,
# use the v6.2.1 tag of paraview-superbuild (a worktree, submodules initialized):
#
#   git -C ~/packages/paraview-src/paraview-superbuild worktree add ../superbuild-v6.2.1 v6.2.1
#   git -C ~/packages/paraview-src/superbuild-v6.2.1 submodule update --init
#   mkdir ~/packages/paraview-src/build_6.2.1 && cd ~/packages/paraview-src/build_6.2.1
#   ~/packages/cmake-3.31.9-linux-x86_64/bin/cmake -G Ninja \
#       -C <repo>/Miniapps/gray-scott/sites/kw61316/paraview-6.2.cmake \
#       ~/packages/paraview-src/superbuild-v6.2.1
#   ninja -j 48          # about 12 minutes on the workstation
#
# Result: <build dir>/install (build-gs-deps.sh: <deps>/paraview-6.2.1/install), with
#   lib/cmake/paraview-6.2/vtk   (VTK_DIR for the miniapp)
#   lib/cmake/catalyst-2.0       (catalyst_DIR)
#   lib/catalyst                 (catalyst_lib_path / CATALYST_IMPLEMENTATION_PATHS)

set(CMAKE_BUILD_TYPE "Release" CACHE STRING "")
set(paraview_SOURCE_SELECTION "6.2.1" CACHE STRING "")   # the dev stack (6.2.0 until 8 Dec 2026)
set(PARAVIEW_BUILD_EDITION "CANONICAL" CACHE STRING "")
set(SUPERBUILD_DEFAULT_INSTALL "paraview/TGZ" CACHE STRING "")
set(BUILD_TESTING OFF CACHE BOOL "")

set(ENABLE_paraview ON CACHE BOOL "")
set(ENABLE_catalyst ON CACHE BOOL "")
set(ENABLE_mpi ON CACHE BOOL "")
set(USE_SYSTEM_mpi ON CACHE BOOL "")          # Open MPI 4.1.2, same as the miniapp
set(ENABLE_python3 ON CACHE BOOL "")
set(USE_SYSTEM_python3 ON CACHE BOOL "")
set(Python3_EXECUTABLE "/usr/bin/python3" CACHE FILEPATH "")   # 3.10, has headers; another 3.12 on PATH does not
set(ENABLE_hdf5 ON CACHE BOOL "")
set(ENABLE_netcdf ON CACHE BOOL "")
set(ENABLE_nlohmannjson ON CACHE BOOL "")
set(ENABLE_openmp ON CACHE BOOL "")
set(ENABLE_cxx11 ON CACHE BOOL "")

# The site modules' settings (Shaheen, Ibex 2026.12; James, 7-8 Dec 2026): Viskores on
# with 64-bit IDs and OpenMP, VTK's Viskores overrides off, and ParaView's own ADIOS2.
set(ENABLE_viskores ON CACHE BOOL "")
set(ENABLE_adios2 ON CACHE BOOL "")
set(PARAVIEW_EXTRA_CMAKE_ARGUMENTS
  "-DVTK_USE_64BIT_IDS:BOOL=ON;-DViskores_USE_64BIT_IDS:BOOL=ON;-DVTK_ENABLE_VISKORES_OVERRIDES:BOOL=OFF;-DVTK_SMP_IMPLEMENTATION_TYPE:STRING=OpenMP"
  CACHE STRING "")
# ADIOS2 would find the system libcurl at configure time and then link against the
# curl this superbuild bundles into install/lib (no CURL_OPENSSL_4 symbols), and its
# tools fail to link. The vignettes need no remote files: no curl in ADIOS2.
set(adios2_extra_args "-DADIOS2_USE_CURL:STRING=OFF" CACHE STRING "")
