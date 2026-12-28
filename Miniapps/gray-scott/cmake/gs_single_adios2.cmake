# One ADIOS2 per process (#182).
#
# A ParaView install can have its own ADIOS2 for its ADIOS2 readers (the
# Shaheen site module shipped 2.12.1 until December 2026). Catalyst loads
# ParaView's Python modules, which load vtkIOADIOS2 and with it that ADIOS2.
# If gray-scott links a different ADIOS2, both end up in one process: the two
# libadios2_core libraries export the same C++ symbols, and the unversioned
# libadios2_core_derived.so and libadios2sys.so are loaded once and shared by
# both. The run completes, then corrupts the heap at exit
# ("malloc_consolidate(): unaligned fastbin chunk detected", SIGABRT in a
# static destructor). Seen on Shaheen III, 6 Dec 2026: gray-scott on ADIOS2
# 2.13 (52de5a205) with the site ParaView 6.2.1 module.
#
# gs_find_second_adios2(<out> <adios2 config dir> <paraview cmake dirs...>)
# sets <out> to the ADIOS2 config directory a ParaView uses when it is not
# <adios2 config dir>, or to "" when there is none or it is the same. That is
# the one in its prefix, or one installed apart from it (the site stacks since
# December 2026), found on the library path in ParaView's own libvtkIOADIOS2.
# Each ParaView cmake dir is a VTK_DIR (<prefix>/lib*/cmake/paraview-X/vtk)
# or a catalyst_DIR (<prefix>/lib*/cmake/catalyst-2.0).
#
# An ADIOS2 that ParaView finds only through LD_LIBRARY_PATH cannot be seen
# here, at configure time.

# The ADIOS2 config directory in a libdir, or "".
function(_gs_adios2_in out libdir)
  set(_dir "${libdir}/cmake/adios2")
  if(EXISTS "${_dir}/adios2-config.cmake" OR EXISTS "${_dir}/ADIOS2Config.cmake")
    get_filename_component(_dir "${_dir}" REALPATH)
    set(${out} "${_dir}" PARENT_SCOPE)
  else()
    set(${out} "" PARENT_SCOPE)
  endif()
endfunction()

function(gs_find_second_adios2 out adios2_dir)
  set(${out} "" PARENT_SCOPE)
  if(NOT adios2_dir)
    return()
  endif()
  get_filename_component(_ours "${adios2_dir}" REALPATH)
  foreach(_d IN LISTS ARGN)
    if(NOT _d)
      continue()
    endif()
    get_filename_component(_d "${_d}" REALPATH)
    # walk up to the directory that holds lib*/cmake
    set(_prefix "")
    set(_cur "${_d}")
    foreach(_i RANGE 4)
      get_filename_component(_name "${_cur}" NAME)
      get_filename_component(_cur "${_cur}" DIRECTORY)
      if(_name STREQUAL "cmake")
        get_filename_component(_prefix "${_cur}" DIRECTORY)
        break()
      endif()
    endforeach()
    if(NOT _prefix)
      continue()
    endif()
    # A multiarch install keeps cmake in <P>/lib/<triplet>/cmake: the walk
    # above then stops at <P>/lib, so step up once more to <P>. Judged by the
    # layout, not the prefix's name: the directory holding cmake must look
    # like a triplet (x86_64-linux-gnu), so a standard install whose prefix
    # happens to end in lib (/stack/lib/lib/cmake) keeps its own prefix.
    get_filename_component(_pname "${_prefix}" NAME)
    get_filename_component(_curname "${_cur}" NAME)
    if(_pname MATCHES "^lib(32|64)?$" AND _curname MATCHES "^[A-Za-z0-9_]+-[A-Za-z0-9_]+-[A-Za-z0-9_.-]+$")
      get_filename_component(_prefix "${_prefix}" DIRECTORY)
    endif()
    # _cur is the libdir that holds the cmake directory found above, e.g.
    # lib/x86_64-linux-gnu on a multiarch install; it is searched last so lib
    # and lib64 keep their precedence.
    foreach(_libdir IN ITEMS "${_prefix}/lib" "${_prefix}/lib64" "${_cur}")
      _gs_adios2_in(_theirs "${_libdir}")
      if(_theirs AND NOT _theirs STREQUAL _ours)
        set(${out} "${_theirs}" PARENT_SCOPE)
        return()
      endif()
      # The library path of ParaView's ADIOS2 reader. The loader takes the
      # first ADIOS2 on it, so the search stops there, ours or not.
      file(GLOB _readers "${_libdir}/libvtkIOADIOS2-*.so")
      foreach(_reader IN LISTS _readers)
        file(STRINGS "${_reader}" _paths REGEX "/lib(32|64)?(/[^/:]+)?/?(:|$)")
        string(REPLACE ":" ";" _paths "${_paths}")
        string(REPLACE "\${ORIGIN}" "${_libdir}" _paths "${_paths}")
        string(REPLACE "$ORIGIN" "${_libdir}" _paths "${_paths}")
        foreach(_path IN LISTS _paths)
          _gs_adios2_in(_theirs "${_path}")
          if(_theirs STREQUAL _ours)
            break()
          elseif(_theirs)
            set(${out} "${_theirs}" PARENT_SCOPE)
            return()
          endif()
        endforeach()
      endforeach()
    endforeach()
  endforeach()
endfunction()
