# Fails if a library search path has an empty entry, which the dynamic loader
# reads as the current directory.
#
#   cmake -DREADELF=<readelf> -DEXES=<program;...> -P test_library_path.cmake
#     the RPATH or RUNPATH written in each program
#   cmake -DSITES=<dir> -P test_library_path.cmake
#     LD_LIBRARY_PATH=...:$LD_LIBRARY_PATH in the scripts and READMEs below
#     <dir>: it ends in an empty entry when the variable was not set. Write
#     LD_LIBRARY_PATH=...${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
cmake_minimum_required(VERSION 3.16)

set(_bad "")

foreach(_exe IN LISTS EXES)
  # LC_ALL=C: readelf translates its labels.
  execute_process(COMMAND ${CMAKE_COMMAND} -E env LC_ALL=C ${READELF} -d ${_exe}
    RESULT_VARIABLE _rc OUTPUT_VARIABLE _out ERROR_VARIABLE _err)
  if(NOT _rc EQUAL 0 OR NOT _out MATCHES "NEEDED")
    message(FATAL_ERROR "cannot read the dynamic section of ${_exe}: ${_out}${_err}")
  endif()
  if(_out MATCHES "Library r(un)?path: \\[([^\n]*)\\]")
    set(_path "${CMAKE_MATCH_2}")
    message(STATUS "${_exe}: ${_path}")
    if(":${_path}:" MATCHES "::")
      string(APPEND _bad "\n  ${_exe}: ${_path}")
    endif()
  endif()
endforeach()

if(SITES)
  file(GLOB_RECURSE _files ${SITES}/*.sh ${SITES}/*.bash ${SITES}/*.sbat ${SITES}/*.md)
  if(NOT _files)
    message(FATAL_ERROR "no scripts or READMEs below ${SITES}")
  endif()
  foreach(_f IN LISTS _files)
    # Jobs that generate_experiments.py wrote here are not site scripts.
    if(_f MATCHES "/generated_scripts")
      continue()
    endif()
    # The variable last (/dir:$LD_LIBRARY_PATH), then first.
    file(STRINGS ${_f} _lines REGEX "LD_LIBRARY_PATH=(\"[^\"]*|[^ ]*):[$]({LD_LIBRARY_PATH(:-)?}|LD_LIBRARY_PATH([^}A-Za-z0-9_]|$))")
    file(STRINGS ${_f} _first REGEX "LD_LIBRARY_PATH=\"?[$]({LD_LIBRARY_PATH(:-)?}|LD_LIBRARY_PATH):")
    list(APPEND _lines ${_first})
    foreach(_l IN LISTS _lines)
      string(APPEND _bad "\n  ${_f}: ${_l}")
    endforeach()
  endforeach()
endif()

if(_bad)
  message(FATAL_ERROR "a library search path has, or can get, an empty entry (the current directory):${_bad}")
endif()
