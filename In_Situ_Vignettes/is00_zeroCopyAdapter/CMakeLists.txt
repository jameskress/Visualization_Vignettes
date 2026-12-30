#
# is00_zeroCopyAdapter
#
# Needs Conduit and MPI only -- no renderer, no display, no GPU. That is
# deliberate: this is the vignette you can still run when the graphics stack
# is broken, and it is the one that catches the defect class (silent deep
# copies in the adapter) that costs the most at scale.
#
add_insitu_vignette(is00_zeroCopyAdapter
  SOURCES is00_zeroCopyAdapter.cpp
  LIBS    conduit::conduit conduit::conduit_blueprint
  RANKS   1 2 4
  ARGS    --size=32 --cycles=100
)

# Each defect the memory checks are for, put back on purpose. As in
# is01_ghostCorrectness, a case passes only when the check that fault targets
# prints its [FAIL] line, not on any non-zero exit.
set(IS00_CATCHES_copy "\\[FAIL\\] held zero-copy meshes take no field memory")
set(IS00_CATCHES_copy-one "${IS00_CATCHES_copy}")
set(IS00_CATCHES_leak "\\[FAIL\\] RSS stays flat across publish cycles")
# A sanitizer build skips the memory checks, so there is nothing to catch.
set(IS00_FAULTS copy copy-one leak)
if(INSITU_ENABLE_ASAN)
  set(IS00_FAULTS "")
endif()
foreach(FAULT IN LISTS IS00_FAULTS)
  add_test(NAME is00_zeroCopyAdapter.catches_${FAULT}
           COMMAND ${MPIEXEC_EXECUTABLE} ${MPIEXEC_NUMPROC_FLAG} 2
                   ${MPIEXEC_PREFLAGS} $<TARGET_FILE:is00_zeroCopyAdapter>
                   ${MPIEXEC_POSTFLAGS} --size=32 --cycles=100 --fault=${FAULT})
  set_tests_properties(is00_zeroCopyAdapter.catches_${FAULT} PROPERTIES
    TIMEOUT 600 PROCESSORS 2
    PASS_REGULAR_EXPRESSION "${IS00_CATCHES_${FAULT}}"
    # Without the exact memory figure there is no check to catch the fault.
    SKIP_REGULAR_EXPRESSION "RSS unavailable on this platform")
endforeach()

# Where the exact memory figure cannot be read, the reading says so.
add_executable(is00_rss_unavailable rss_unavailable.cpp)
target_link_libraries(is00_rss_unavailable PRIVATE insitu_common)
add_test(NAME is00_zeroCopyAdapter.rss_unavailable COMMAND is00_rss_unavailable)

# The Python validator re-checks the emitted log independently of the exit
# code, so a vignette that starts exiting 0 while printing FAIL is still caught.
find_package(Python3 COMPONENTS Interpreter QUIET)
if(Python3_FOUND)
  add_test(NAME is00_zeroCopyAdapter.validate
           COMMAND ${Python3_EXECUTABLE}
                   ${CMAKE_CURRENT_SOURCE_DIR}/is00_validate.py
                   --binary $<TARGET_FILE:is00_zeroCopyAdapter>
                   --mpiexec ${MPIEXEC_EXECUTABLE}
                   --ranks 2)
  set_tests_properties(is00_zeroCopyAdapter.validate PROPERTIES TIMEOUT 600)
endif()

install(FILES is00_actions.yaml is00_validate.py DESTINATION .)
