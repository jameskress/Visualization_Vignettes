#
# is01_ghostCorrectness
#
# Conduit and MPI only; with INSITU_ENABLE_ASCENT=ON it also contours and
# renders the published tree, one image per rank count (is01_np<N>.png in the
# test's working directory), to compare side by side.
#
set(IS01_LIBS conduit::conduit conduit::conduit_blueprint)
if(INSITU_ENABLE_ASCENT)
  list(APPEND IS01_LIBS ascent::ascent_mpi)
endif()

add_insitu_vignette(is01_ghostCorrectness
  SOURCES is01_ghostCorrectness.cpp
  LIBS    ${IS01_LIBS}
  RANKS   1 2 3 4 8
  ARGS    --global=37
)
if(INSITU_ENABLE_ASCENT)
  target_compile_definitions(is01_ghostCorrectness PRIVATE INSITU_HAVE_ASCENT)
  foreach(NP 1 2 3 4 8)
    # add_insitu_vignette passes one ARGS list to every rank count, so the
    # per-count image name comes through the environment (IS01_IMAGE).
    set_tests_properties(is01_ghostCorrectness.np${NP} PROPERTIES
      ENVIRONMENT "IS01_IMAGE=is01_np${NP}"
      WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR})
  endforeach()
endif()

# Each defect the shared builder fixed, put back on purpose: the vignette
# must catch it. Two ranks on a 37-point grid split 19 + 18, so the old
# even-split origin is wrong there.
#
# Each case passes only when the check that fault targets prints its [FAIL]
# line, not on any non-zero exit: a usage error, a failed MPI launch or a
# crash must not count as "caught". PASS_REGULAR_EXPRESSION ignores the exit
# code, so the match is the whole verdict.
set(IS01_CATCHES_origin "\\[FAIL\\] every global cell is owned exactly once")
set(IS01_CATCHES_mask   "\\[FAIL\\] every global cell is owned exactly once")
set(IS01_CATCHES_halo   "\\[FAIL\\] halo points hold the neighbours' values")
foreach(FAULT origin mask halo)
  add_test(NAME is01_ghostCorrectness.catches_${FAULT}
           COMMAND ${MPIEXEC_EXECUTABLE} ${MPIEXEC_NUMPROC_FLAG} 2
                   ${MPIEXEC_PREFLAGS} $<TARGET_FILE:is01_ghostCorrectness>
                   ${MPIEXEC_POSTFLAGS} --global=37 --fault=${FAULT})
  set_tests_properties(is01_ghostCorrectness.catches_${FAULT} PROPERTIES
    TIMEOUT 600 PROCESSORS 2
    PASS_REGULAR_EXPRESSION "${IS01_CATCHES_${FAULT}}")
endforeach()

find_package(Python3 COMPONENTS Interpreter QUIET)
if(Python3_FOUND)
  add_test(NAME is01_ghostCorrectness.validate
           COMMAND ${Python3_EXECUTABLE}
                   ${CMAKE_CURRENT_SOURCE_DIR}/is01_validate.py
                   --binary $<TARGET_FILE:is01_ghostCorrectness>
                   --mpiexec ${MPIEXEC_EXECUTABLE}
                   --ranks 1 3)
  set_tests_properties(is01_ghostCorrectness.validate PROPERTIES TIMEOUT 600)
endif()

install(FILES is01_validate.py DESTINATION .)
