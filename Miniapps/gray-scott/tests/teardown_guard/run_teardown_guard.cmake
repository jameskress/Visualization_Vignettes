# Runs test_teardown_guard and checks its exit status and how long it ran.
# -DEXE= -DWORKDIR= -DROLE= -DTIMEOUT= -DREADER_AFTER= -DMAX_WAIT= -DMIN_S= -DMAX_S=
# optional: -DEXPECT=<regex the guard's stderr must match>
#           -DKEEP=<file that must still hold "keep" afterwards>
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
if(DEFINED EXPECT AND NOT EXPECT STREQUAL "" AND NOT err MATCHES "${EXPECT}")
  message(FATAL_ERROR "the guard's messages do not match: ${EXPECT}")
endif()
if(DEFINED KEEP AND NOT KEEP STREQUAL "")
  file(READ "${KEEP}" kept)
  if(NOT kept MATCHES "^keep")
    message(FATAL_ERROR "${KEEP} was overwritten through the planted link: '${kept}'")
  endif()
endif()
