# cmake -DGS_SOURCE_DIR=<Miniapps/gray-scott> -DWORK=<scratch dir> -P test_single_adios2.cmake
# Checks gs_find_second_adios2 (cmake/gs_single_adios2.cmake, #182) on fake
# install trees: a ParaView prefix that ships its own ADIOS2 must be caught,
# one built against our ADIOS2 (or with none) must not.
include("${GS_SOURCE_DIR}/cmake/gs_single_adios2.cmake")

file(REMOVE_RECURSE "${WORK}")
set(pv "${WORK}/pv")
set(ours "${WORK}/adios2-ours/lib64/cmake/adios2")
file(MAKE_DIRECTORY "${pv}/lib/cmake/paraview-6.2/vtk" "${pv}/lib/cmake/catalyst-2.0" "${ours}")
file(WRITE "${ours}/adios2-config.cmake" "")

set(fails 0)
macro(expect what got want)
  if(NOT "${got}" STREQUAL "${want}")
    message(SEND_ERROR "${what}: got '${got}', want '${want}'")
    math(EXPR fails "${fails}+1")
  endif()
endmacro()

# 1. ParaView ships no ADIOS2: fine.
gs_find_second_adios2(r "${ours}" "${pv}/lib/cmake/paraview-6.2/vtk" "${pv}/lib/cmake/catalyst-2.0")
expect("no ADIOS2 in ParaView" "${r}" "")

# 2. ParaView ships its own ADIOS2 (the Shaheen site module): caught, from VTK_DIR or catalyst_DIR.
file(MAKE_DIRECTORY "${pv}/lib/cmake/adios2")
file(WRITE "${pv}/lib/cmake/adios2/adios2-config.cmake" "")
gs_find_second_adios2(r "${ours}" "${pv}/lib/cmake/paraview-6.2/vtk")
expect("second ADIOS2 via VTK_DIR" "${r}" "${pv}/lib/cmake/adios2")
gs_find_second_adios2(r "${ours}" "${pv}/lib/cmake/catalyst-2.0")
expect("second ADIOS2 via catalyst_DIR" "${r}" "${pv}/lib/cmake/adios2")

# 3. gray-scott built against ParaView's own ADIOS2: fine, also through a symlink.
gs_find_second_adios2(r "${pv}/lib/cmake/adios2" "${pv}/lib/cmake/paraview-6.2/vtk")
expect("same ADIOS2" "${r}" "")
file(CREATE_LINK "${pv}" "${WORK}/pv-link" SYMBOLIC)
gs_find_second_adios2(r "${WORK}/pv-link/lib/cmake/adios2" "${pv}/lib/cmake/catalyst-2.0")
expect("same ADIOS2 through a symlink" "${r}" "")

# 3b. A multiarch ParaView install (<prefix>/lib/x86_64-linux-gnu/cmake/...)
# that ships its ADIOS2 in that same libdir: caught too.
set(ma "${WORK}/pv-multiarch/lib/x86_64-linux-gnu")
file(MAKE_DIRECTORY "${ma}/cmake/paraview-6.2/vtk" "${ma}/cmake/adios2")
file(WRITE "${ma}/cmake/adios2/adios2-config.cmake" "")
gs_find_second_adios2(r "${ours}" "${ma}/cmake/paraview-6.2/vtk")
expect("second ADIOS2 in a multiarch libdir" "${r}" "${ma}/cmake/adios2")

# 3c. VTK in the multiarch libdir, ParaView's ADIOS2 in the standard
# <prefix>/lib: caught too.
set(mb "${WORK}/pv-multiarch-b")
file(MAKE_DIRECTORY "${mb}/lib/x86_64-linux-gnu/cmake/paraview-6.2/vtk" "${mb}/lib/cmake/adios2")
file(WRITE "${mb}/lib/cmake/adios2/adios2-config.cmake" "")
gs_find_second_adios2(r "${ours}" "${mb}/lib/x86_64-linux-gnu/cmake/paraview-6.2/vtk")
expect("multiarch VTK, ADIOS2 in lib" "${r}" "${mb}/lib/cmake/adios2")

# 3d. A standard install whose prefix ends in lib (/stack/lib): its own
# lib64 ADIOS2 is still found, and an unrelated /stack/lib/cmake/adios2 one
# level up is not mistaken for ParaView's.
set(sl "${WORK}/stack/lib")
file(MAKE_DIRECTORY "${sl}/lib/cmake/paraview-6.2/vtk")
file(MAKE_DIRECTORY "${WORK}/stack/lib/cmake/adios2")
file(WRITE "${WORK}/stack/lib/cmake/adios2/adios2-config.cmake" "")
gs_find_second_adios2(r "${ours}" "${sl}/lib/cmake/paraview-6.2/vtk")
expect("prefix ending in lib, no ParaView ADIOS2" "${r}" "")
file(MAKE_DIRECTORY "${sl}/lib64/cmake/adios2")
file(WRITE "${sl}/lib64/cmake/adios2/adios2-config.cmake" "")
gs_find_second_adios2(r "${ours}" "${sl}/lib/cmake/paraview-6.2/vtk")
expect("prefix ending in lib, ADIOS2 in its lib64" "${r}" "${sl}/lib64/cmake/adios2")

# 3e. ParaView's ADIOS2 in a prefix of its own (the site stacks since December
# 2026): found on the library path that its ADIOS2 reader was linked with.
set(st "${WORK}/site")
set(theirs "${st}/adios2-2.13.0/install/lib/cmake/adios2")
file(MAKE_DIRECTORY "${st}/pv/install/lib/cmake/paraview-6.2/vtk" "${theirs}")
file(WRITE "${theirs}/adios2-config.cmake" "")
file(WRITE "${st}/pv/install/lib/libvtkIOADIOS2-pv6.2.so"
  "ELF\nlibadios2_cxx.so.2.13\n$ORIGIN:/none/lib:${st}/adios2-2.13.0/install/lib:/opt/x/lib64\n")
gs_find_second_adios2(r "${ours}" "${st}/pv/install/lib/cmake/paraview-6.2/vtk")
expect("ParaView's ADIOS2 beside it" "${r}" "${theirs}")
gs_find_second_adios2(r "${theirs}" "${st}/pv/install/lib/cmake/paraview-6.2/vtk")
expect("built against the ADIOS2 beside ParaView" "${r}" "")

# 3f. Two ADIOS2 on that path: the loader takes the first, so only the first
# counts. Naming the second would send the user to the mix this prevents.
set(later "${st}/later/lib/cmake/adios2")
file(MAKE_DIRECTORY "${later}")
file(WRITE "${later}/adios2-config.cmake" "")
file(WRITE "${st}/pv/install/lib/libvtkIOADIOS2-pv6.2.so"
  "ELF\n${st}/adios2-2.13.0/install/lib:${st}/later/lib\n${st}/later/lib\n")
gs_find_second_adios2(r "${theirs}" "${st}/pv/install/lib/cmake/paraview-6.2/vtk")
expect("built against the first of two on the path" "${r}" "")
gs_find_second_adios2(r "${later}" "${st}/pv/install/lib/cmake/paraview-6.2/vtk")
expect("built against the second of two on the path" "${r}" "${theirs}")

# 3g. The path can be relative to the library, or end in a slash.
foreach(path "$ORIGIN/../../../adios2-2.13.0/install/lib"
             "\${ORIGIN}/../../../adios2-2.13.0/install/lib"
             "${st}/adios2-2.13.0/install/lib/")
  file(WRITE "${st}/pv/install/lib/libvtkIOADIOS2-pv6.2.so" "ELF\n${path}\n")
  gs_find_second_adios2(r "${ours}" "${st}/pv/install/lib/cmake/paraview-6.2/vtk")
  expect("ParaView's ADIOS2 at ${path}" "${r}" "${theirs}")
endforeach()

# 4. No ADIOS2 in gray-scott, or no ParaView: nothing to compare.
gs_find_second_adios2(r "" "${pv}/lib/cmake/catalyst-2.0")
expect("ADIOS2 off" "${r}" "")
gs_find_second_adios2(r "${ours}")
expect("no ParaView dirs" "${r}" "")

if(fails)
  message(FATAL_ERROR "${fails} check(s) failed")
endif()
message(STATUS "gs_find_second_adios2: all checks passed")
