# Fails if a library search path has an empty entry, which the dynamic loader
# reads as the current directory.
#
#   cmake -DREADELF=<readelf> -DEXES=<program;...> -P test_library_path.cmake
#     the RPATH or RUNPATH written in each program
#   cmake -DSITES=<dir> -P test_library_path.cmake
#     LD_LIBRARY_PATH=...:$LD_LIBRARY_PATH in the scripts and READMEs below
#     <dir>: it ends in an empty entry when the variable was not set. Write
#     LD_LIBRARY_PATH=...${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
#     Also an empty entry written out (/dir:). Only the usual spellings are
#     known, not every one that a shell accepts.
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
    file(STRINGS ${_f} _lines REGEX "LD_LIBRARY_PATH[+]?=")
    foreach(_l IN LISTS _lines)
      # Leave out the safe form, ${LD_LIBRARY_PATH:+:...}, then look for the
      # variable last (/dir:$LD_LIBRARY_PATH) or first, and for an empty entry
      # written out (/dir:, :/dir or /a::/b).
      string(REGEX REPLACE "[$]{LD_LIBRARY_PATH:[+]:[$](LD_LIBRARY_PATH|{LD_LIBRARY_PATH})}" "" _rest "${_l}")
      if(_rest MATCHES "LD_LIBRARY_PATH[+]?=(\"[^\"]*|[^ ]*):\"?[$]({LD_LIBRARY_PATH(:?-)?}|LD_LIBRARY_PATH([^}A-Za-z0-9_]|$))"
         OR _rest MATCHES "LD_LIBRARY_PATH=\"?[$]({LD_LIBRARY_PATH(:?-)?}|LD_LIBRARY_PATH)\"?:"
         OR _rest MATCHES "LD_LIBRARY_PATH[+]?=[\"']?:"
         OR _rest MATCHES "LD_LIBRARY_PATH[+]?=(\"[^\"]*|'[^']*|[^ \"';`]*)::"
         OR _rest MATCHES "LD_LIBRARY_PATH[+]?=(\"[^\"]*:\"|'[^']*:'|[^ \"';`]*:([ ;`]|$))")
        string(APPEND _bad "\n  ${_f}: ${_l}")
      endif()
    endforeach()
  endforeach()
endif()

if(_bad)
  message(FATAL_ERROR "a library search path has, or can get, an empty entry (the current directory):${_bad}")
endif()
