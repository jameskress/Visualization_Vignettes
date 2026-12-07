# Runs test_teardown_guard and checks its exit status and how long it ran.
# -DEXE= -DWORKDIR= -DROLE= -DTIMEOUT= -DREADER_AFTER= -DMAX_WAIT= -DMIN_S= -DMAX_S=
file(REMOVE_RECURSE "${WORKDIR}")
file(MAKE_DIRECTORY "${WORKDIR}")
string(TIMESTAMP t0 "%s" UTC)
execute_process(COMMAND "${EXE}" "${WORKDIR}" ${ROLE} ${TIMEOUT} ${READER_AFTER} ${MAX_WAIT}
                RESULT_VARIABLE rc ERROR_VARIABLE err)
string(TIMESTAMP t1 "%s" UTC)
math(EXPR elapsed "${t1} - ${t0}")
message("${err}exit ${rc} after ${elapsed} s (expected ${MIN_S} to ${MAX_S} s)")
if(NOT rc STREQUAL "0")
  message(FATAL_ERROR "expected exit status 0")
endif()
if(elapsed LESS ${MIN_S} OR elapsed GREATER ${MAX_S})
  message(FATAL_ERROR "the guard ended the process after ${elapsed} s, expected ${MIN_S} to ${MAX_S} s")
endif()
