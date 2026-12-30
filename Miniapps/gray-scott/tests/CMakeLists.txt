# Numerical regression test for the simulation core (issue #15).
# Run from the build directory:  ctest --output-on-failure

add_executable(test_numerical_regression test_numerical_regression.cpp)
target_link_libraries(test_numerical_regression PRIVATE gray-scott-core)

set(GS_GOLDEN ${CMAKE_CURRENT_SOURCE_DIR}/golden/regression_L64_s500.txt)

# Extra mpiexec flags, e.g. --oversubscribe on a machine with fewer than 4 cores.
set(GS_TEST_MPIEXEC_PREFLAGS "" CACHE STRING "Extra flags placed before the test executable in mpiexec")
separate_arguments(_gs_preflags UNIX_COMMAND "${GS_TEST_MPIEXEC_PREFLAGS}")
# The Python checks (render, ghost volume) build their own launch command
# (#139): FindMPI's MPIEXEC_PREFLAGS go to them one item per argument, so an
# item with a space stays whole, and GS_TEST_MPIEXEC_PREFLAGS as one string.
set(_gs_py_mpi_preflags "")
foreach(_f IN LISTS MPIEXEC_PREFLAGS)
  list(APPEND _gs_py_mpi_preflags "--mpiexec-preflag=${_f}")
endforeach()

set(_gs_hashes "")
foreach(np 1 2 4)
  set(_hash ${CMAKE_CURRENT_BINARY_DIR}/regression_hash_np${np}.txt)
  list(APPEND _gs_hashes ${_hash})
  add_test(NAME gs_regression_np${np}
    COMMAND ${MPIEXEC_EXECUTABLE} ${MPIEXEC_NUMPROC_FLAG} ${np} ${MPIEXEC_PREFLAGS} ${_gs_preflags}
            $<TARGET_FILE:test_numerical_regression> ${MPIEXEC_POSTFLAGS}
            --golden=${GS_GOLDEN} --hash-out=${_hash})
  set_tests_properties(gs_regression_np${np} PROPERTIES
    PROCESSORS ${np}
    TIMEOUT 300
    FIXTURES_SETUP gs_regression_hashes)
endforeach()

# Bitwise equivalence across rank counts: all three hash files must match.
add_test(NAME gs_regression_bitwise_1_2_4
  COMMAND ${CMAKE_COMMAND} "-DHASH_FILES=${_gs_hashes}"
          -P ${CMAKE_CURRENT_SOURCE_DIR}/compare_hashes.cmake)
set_tests_properties(gs_regression_bitwise_1_2_4 PROPERTIES
  FIXTURES_REQUIRED gs_regression_hashes)

# Backend ghost volume test (#24): every enabled backend counts the cells
# with u <= 0.3 at step 100 on 1, 2, 4 and 8 ranks; counts must match across
# rank counts and across backends. Needs Python 3, and pvpython for the
# readers of PVTI and Kombyne output, bpls for ADIOS2. CI builds no backends,
# so none of these tests exist there.
find_package(Python3 COMPONENTS Interpreter QUIET)
set(GS_PVPYTHON "" CACHE FILEPATH "pvpython used to read PVTI and Kombyne output in the ghost volume test")
if(NOT GS_PVPYTHON)
  find_program(GS_PVPYTHON_FOUND pvpython)
  if(GS_PVPYTHON_FOUND)
    set(GS_PVPYTHON ${GS_PVPYTHON_FOUND})
  endif()
endif()
set(_gs_gv_dir ${CMAKE_CURRENT_BINARY_DIR}/ghost_volume)
set(_gs_gv ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/ghost_volume/ghost_volume.py
           --exe $<TARGET_FILE:gray-scott> --workdir ${_gs_gv_dir}
           --mpiexec ${MPIEXEC_EXECUTABLE} "--mpiexec-numproc-flag=${MPIEXEC_NUMPROC_FLAG}"
           ${_gs_py_mpi_preflags} "--mpiexec-preflags=${GS_TEST_MPIEXEC_PREFLAGS}")
set(_gs_gv_backends "")
# A stub build has a Kombyne to test only when it is told where one is.
set(_gs_test_kombyne ${ENABLE_KOMBYNELITE})
if(ENABLE_KOMBYNE_STUB)
  set(GS_KOMBYNE_LIBRARY_DIR "" CACHE PATH "Directory holding libkombyne.so, for the Kombyne tests of an ENABLE_KOMBYNE_STUB build")
  if(GS_KOMBYNE_LIBRARY_DIR)
    set(_gs_test_kombyne ON)
    # No trailing ":" when the variable is empty: it would mean the current directory.
    set(_gs_kombyne_env "LD_LIBRARY_PATH=${GS_KOMBYNE_LIBRARY_DIR}")
    if(NOT "$ENV{LD_LIBRARY_PATH}" STREQUAL "")
      string(APPEND _gs_kombyne_env ":$ENV{LD_LIBRARY_PATH}")
    endif()
  else()
    message(STATUS "Kombyne image and ghost volume tests: GS_KOMBYNE_LIBRARY_DIR not set; skipped")
  endif()
endif()
if(Python3_Interpreter_FOUND)
  if(ENABLE_CATALYST)
    get_filename_component(_cat_impl "${catalyst_DIR}/../../catalyst" ABSOLUTE)
    set(GS_CATALYST_IMPLEMENTATION_DIR "${_cat_impl}" CACHE PATH "Directory holding libcatalyst-paraview.so")
    add_test(NAME gs_ghost_volume_catalyst
      COMMAND ${_gs_gv} --backend catalyst --catalyst-lib ${GS_CATALYST_IMPLEMENTATION_DIR})
    list(APPEND _gs_gv_backends catalyst)
    # The same script in transit through Kitware's AdiosCatalyst (#221):
    # the simulation loads libcatalyst-adios.so, AdiosReplay runs the script
    # through ParaView Catalyst. Only with an AdiosCatalyst build given.
    set(GS_ADIOSCATALYST_DIR "" CACHE PATH
        "AdiosCatalyst build or install (bin/AdiosReplay, lib/catalyst) for the AdiosCatalyst tests")
    if(GS_ADIOSCATALYST_DIR)
      add_test(NAME gs_ghost_volume_adioscatalyst
        COMMAND ${_gs_gv} --backend adioscatalyst --catalyst-lib ${GS_CATALYST_IMPLEMENTATION_DIR}
                --adioscatalyst-dir ${GS_ADIOSCATALYST_DIR})
      list(APPEND _gs_gv_backends adioscatalyst)
    endif()
  endif()
  if(ENABLE_ASCENT)
    # Counts Ascent's own threshold extract with h5py.
    execute_process(COMMAND ${Python3_EXECUTABLE} -c "import h5py" RESULT_VARIABLE _gs_no_h5py OUTPUT_QUIET ERROR_QUIET)
    if(_gs_no_h5py EQUAL 0)
      add_test(NAME gs_ghost_volume_ascent COMMAND ${_gs_gv} --backend ascent)
      list(APPEND _gs_gv_backends ascent)
    else()
      message(STATUS "Ghost volume test: no h5py for ${Python3_EXECUTABLE}; Ascent skipped")
    endif()
  endif()
  if(GS_PVPYTHON)
    add_test(NAME gs_ghost_volume_pvti COMMAND ${_gs_gv} --backend pvti --pvpython ${GS_PVPYTHON})
    list(APPEND _gs_gv_backends pvti)
    if(_gs_test_kombyne)
      add_test(NAME gs_ghost_volume_kombyne COMMAND ${_gs_gv} --backend kombyne --pvpython ${GS_PVPYTHON})
      list(APPEND _gs_gv_backends kombyne)
    endif()
  endif()
  if(ENABLE_ADIOS2)
    find_program(GS_BPLS bpls HINTS ${ADIOS2_DIR}/../../../bin)
    if(GS_BPLS)
      add_test(NAME gs_ghost_volume_adios COMMAND ${_gs_gv} --backend adios --bpls ${GS_BPLS})
      list(APPEND _gs_gv_backends adios)
    endif()
  endif()
endif()
# adios_config readable on some ranks only must stop the run, not hang
# (#225 review). Needs per-rank working directories, which Open MPI's
# mpiexec gives (-wdir per app context); srun and MPICH skip it.
if(Python3_Interpreter_FOUND AND ENABLE_CATALYST)
  execute_process(COMMAND ${MPIEXEC_EXECUTABLE} --version
    OUTPUT_VARIABLE _gs_mpiexec_version ERROR_QUIET RESULT_VARIABLE _gs_mpiexec_rc)
  if(_gs_mpiexec_rc EQUAL 0 AND _gs_mpiexec_version MATCHES "Open MPI|OpenRTE")
    add_test(NAME gs_startup_divergent_adios_config
      COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/startup/divergent_adios_config.py
              $<TARGET_FILE:gray-scott>
              ${PROJECT_SOURCE_DIR}/configs/miniapp-settings/settings-catalyst-adios.json
              ${MPIEXEC_EXECUTABLE}
              ${_gs_py_mpi_preflags} "--mpiexec-preflags=${GS_TEST_MPIEXEC_PREFLAGS}")
    set_tests_properties(gs_startup_divergent_adios_config PROPERTIES TIMEOUT 120 PROCESSORS 2)
  endif()
endif()
# A Kombyne that cannot be used stops the run with an error (it used to end
# with exit code 0 and no output). A stub build needs no Kombyne for this.
if(Python3_Interpreter_FOUND AND GS_KOMBYNE)
  set(_gs_kf_stub "")
  if(ENABLE_KOMBYNE_STUB)
    add_library(gs_fake_kombyne SHARED startup/fake_kombyne.c)
    set_target_properties(gs_fake_kombyne PROPERTIES OUTPUT_NAME kombyne
      LIBRARY_OUTPUT_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}/fake_kombyne)
    # A second one with every function the stub looks up; all succeed except
    # kb_simulation_execute, so the stop at a failed step is tested too.
    file(STRINGS "${KOMBYNE_STUB_DIR}/kombyne_stub/kombyne_stub.c" _gs_kb_lines REGEX "dlsym\\(lib_handle, \"")
    set(_gs_kb_src "/* Generated by tests/CMakeLists.txt from the stub's list of functions. */\n")
    # Its kb_initialize waits for every rank, as a real one may.
    string(APPEND _gs_kb_src "#include <mpi.h>\nlong kb_initialize(MPI_Comm comm) { MPI_Barrier(comm); return 1; }\n")
    foreach(_line IN LISTS _gs_kb_lines)
      string(REGEX REPLACE ".*dlsym\\(lib_handle, \"([A-Za-z0-9_]+)\".*" "\\1" _fn "${_line}")
      if(_fn STREQUAL "kb_initialize")
        continue()
      endif()
      set(_rv 1) # KB_RETURN_OKAY, or a handle that is not KB_HANDLE_NULL
      if(_fn STREQUAL "kb_simulation_execute")
        set(_rv 0) # KB_RETURN_ERROR
      endif()
      string(APPEND _gs_kb_src "long ${_fn}(void) { return ${_rv}; }\n")
    endforeach()
    file(CONFIGURE OUTPUT failing_kombyne.c CONTENT "${_gs_kb_src}" @ONLY)
    add_library(gs_failing_kombyne SHARED ${CMAKE_CURRENT_BINARY_DIR}/failing_kombyne.c)
    target_link_libraries(gs_failing_kombyne PRIVATE MPI::MPI_C)
    set_target_properties(gs_failing_kombyne PROPERTIES OUTPUT_NAME kombyne
      LIBRARY_OUTPUT_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}/failing_kombyne)
    set(_gs_kf_stub --stub --fake-lib-dir=$<TARGET_FILE_DIR:gs_fake_kombyne>
                    --failing-lib-dir=$<TARGET_FILE_DIR:gs_failing_kombyne>)
  endif()
  add_test(NAME gs_startup_kombyne_failures
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/startup/kombyne_failures.py
            $<TARGET_FILE:gray-scott>
            ${PROJECT_SOURCE_DIR}/configs/miniapp-settings/settings-kombyne.json
            ${MPIEXEC_EXECUTABLE} ${_gs_kf_stub} "--mpiexec-numproc-flag=${MPIEXEC_NUMPROC_FLAG}"
            ${_gs_py_mpi_preflags} "--mpiexec-preflags=${GS_TEST_MPIEXEC_PREFLAGS}")
  set_tests_properties(gs_startup_kombyne_failures PROPERTIES TIMEOUT 300 PROCESSORS 2)
endif()
# Start-up marks (#255): two ranks, no backend, so it runs everywhere,
# CI included. metadata.json "startup" and summary.json "startup_after_loop";
# with ADIOS2, the analysis reader's marks too.
if(Python3_Interpreter_FOUND)
  set(_gs_sm_reader "")
  if(TARGET analysis-reader)
    set(_gs_sm_reader "--reader=$<TARGET_FILE:analysis-reader>")
  endif()
  add_test(NAME gs_startup_marks
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/startup/startup_marks.py
            $<TARGET_FILE:gray-scott>
            ${PROJECT_SOURCE_DIR}/configs/miniapp-settings/settings-none.json
            ${MPIEXEC_EXECUTABLE} ${_gs_sm_reader} "--mpiexec-numproc-flag=${MPIEXEC_NUMPROC_FLAG}"
            ${_gs_py_mpi_preflags} "--mpiexec-preflags=${GS_TEST_MPIEXEC_PREFLAGS}")
  set_tests_properties(gs_startup_marks PROPERTIES TIMEOUT 300 PROCESSORS 2)
endif()
# The AdiosCatalyst launcher's own logic (cleanup when a launch fails, which
# side failed): stand-in commands, no backend needed, so it runs everywhere.
if(Python3_Interpreter_FOUND)
  add_test(NAME gs_ghost_volume_launcher
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/ghost_volume/test_run_with_replay.py)
  set_tests_properties(gs_ghost_volume_launcher PROPERTIES TIMEOUT 120)
endif()
foreach(b IN LISTS _gs_gv_backends)
  set_tests_properties(gs_ghost_volume_${b} PROPERTIES
    LABELS backends TIMEOUT 1800 PROCESSORS 8 RESOURCE_LOCK gs_ghost_volume
    FIXTURES_SETUP gs_ghost_volume)
endforeach()
if(ENABLE_KOMBYNE_STUB AND TEST gs_ghost_volume_kombyne)
  set_property(TEST gs_ghost_volume_kombyne PROPERTY
    ENVIRONMENT "${_gs_kombyne_env}")
endif()
if(_gs_gv_backends)
  add_test(NAME gs_ghost_volume_compare COMMAND ${Python3_EXECUTABLE}
           ${CMAKE_CURRENT_SOURCE_DIR}/ghost_volume/ghost_volume.py --compare ${_gs_gv_dir}
           "--expect=$<JOIN:${_gs_gv_backends},,>")
  set_tests_properties(gs_ghost_volume_compare PROPERTIES
    LABELS backends FIXTURES_REQUIRED gs_ghost_volume)
  message(STATUS "Ghost volume test backends: ${_gs_gv_backends}")
endif()

# Backend render check (#24, label render): each backend renders the same
# views on 1 and 4 ranks, headless through EGL, and the images must match
# (tests/render/render_check.py). Needs Python 3 with numpy and Pillow; the
# images stay in the build tree under tests/render/<backend>/ for review.
execute_process(COMMAND ${Python3_EXECUTABLE} -c "import numpy, PIL" RESULT_VARIABLE _gs_no_pil OUTPUT_QUIET ERROR_QUIET)
set(_gs_rc_backends "")
if(Python3_Interpreter_FOUND AND _gs_no_pil EQUAL 0)
  set(_gs_rc ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/render/render_check.py
             --exe $<TARGET_FILE:gray-scott> --workdir ${CMAKE_CURRENT_BINARY_DIR}/render
             --mpiexec ${MPIEXEC_EXECUTABLE} "--mpiexec-numproc-flag=${MPIEXEC_NUMPROC_FLAG}"
             ${_gs_py_mpi_preflags} "--mpiexec-preflags=${GS_TEST_MPIEXEC_PREFLAGS}")
  if(ENABLE_CATALYST)
    add_test(NAME gs_render_catalyst COMMAND ${_gs_rc} --backend catalyst --catalyst-lib ${GS_CATALYST_IMPLEMENTATION_DIR})
    list(APPEND _gs_rc_backends catalyst)
  endif()
  if(ENABLE_ASCENT)
    add_test(NAME gs_render_ascent COMMAND ${_gs_rc} --backend ascent)
    list(APPEND _gs_rc_backends ascent)
  endif()
  if(_gs_test_kombyne)
    add_test(NAME gs_render_kombyne COMMAND ${_gs_rc} --backend kombyne)
    list(APPEND _gs_rc_backends kombyne)
  endif()
  if(GS_PVPYTHON)
    add_test(NAME gs_render_pvti COMMAND ${_gs_rc} --backend pvti --pvpython ${GS_PVPYTHON})
    list(APPEND _gs_rc_backends pvti)
  endif()
  foreach(b IN LISTS _gs_rc_backends)
    set_tests_properties(gs_render_${b} PROPERTIES
      LABELS "backends;render" TIMEOUT 1800 PROCESSORS 4)
  endforeach()
  if(ENABLE_KOMBYNE_STUB AND TEST gs_render_kombyne)
    set_property(TEST gs_render_kombyne PROPERTY
      ENVIRONMENT "${_gs_kombyne_env}")
  endif()
  # The .pvti read by pvbatch on several ranks must match one reader (#181).
  # gs_render_pvti reads in serial pvpython, which takes the writer's pieces
  # as written; ParaView's parallel reader splits the whole extent its own
  # way, which is where a file tied to the writer's decomposition goes wrong.
  # Two layouts: 2x2x1 writers at L = 64 (the seam of #181), and 2x2x2 at
  # L = 37, which no rank count divides.
  set(GS_PVBATCH "" CACHE FILEPATH "pvbatch for the PVTI parallel read test (default: next to GS_PVPYTHON)")
  if(NOT GS_PVBATCH AND GS_PVPYTHON)
    get_filename_component(_gs_pvbin "${GS_PVPYTHON}" DIRECTORY)
    find_program(GS_PVBATCH_FOUND pvbatch HINTS "${_gs_pvbin}" NO_DEFAULT_PATH)
    if(GS_PVBATCH_FOUND)
      set(GS_PVBATCH "${GS_PVBATCH_FOUND}")
    endif()
  endif()
  if(GS_PVBATCH)
    set(_gs_pr ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/pvti_parallel_read/pvti_parallel_read.py
               --exe $<TARGET_FILE:gray-scott> --pvbatch ${GS_PVBATCH}
               --mpiexec ${MPIEXEC_EXECUTABLE} "--mpiexec-numproc-flag=${MPIEXEC_NUMPROC_FLAG}"
               ${_gs_py_mpi_preflags} "--mpiexec-preflags=${GS_TEST_MPIEXEC_PREFLAGS}")
    add_test(NAME gs_pvti_parallel_read_w4
      COMMAND ${_gs_pr} --workdir ${CMAKE_CURRENT_BINARY_DIR}/pvti_parallel_read/w4_L64
              --writers 4 --L 64 --readers 2 3 4)
    add_test(NAME gs_pvti_parallel_read_w8_L37
      COMMAND ${_gs_pr} --workdir ${CMAKE_CURRENT_BINARY_DIR}/pvti_parallel_read/w8_L37
              --writers 8 --L 37 --readers 3 4 8)
    set_tests_properties(gs_pvti_parallel_read_w4 gs_pvti_parallel_read_w8_L37 PROPERTIES
      LABELS "backends;render" TIMEOUT 1800 PROCESSORS 8)
    message(STATUS "PVTI parallel read test: ${GS_PVBATCH}")
  endif()
  if(_gs_rc_backends)
    message(STATUS "Render check backends: ${_gs_rc_backends}")
  endif()
endif()

# Reader shared planes (label reader): the in transit reader's buffers hold
# exactly what the writer wrote, shared planes included, for slab and brick
# and for both ways of getting the planes (reader_shared_planes). Built with
# the analysis reader only, so not in CI.
if(TARGET analysis-reader)
  add_executable(test_reader_planes reader_planes/test_reader_planes.cpp ${PROJECT_SOURCE_DIR}/analysis/adios_reader.cpp)
  target_include_directories(test_reader_planes PRIVATE ${PROJECT_SOURCE_DIR})
  target_link_libraries(test_reader_planes PRIVATE common MPI::MPI_CXX adios2::cxx11_mpi nlohmann_json::nlohmann_json)
  foreach(decomp slab brick)
    foreach(planes exchange read)
      foreach(readers 3 4)
        math(EXPR _np "4 + ${readers}")
        set(_name gs_reader_planes_${decomp}_${planes}_r${readers})
        add_test(NAME ${_name}
          COMMAND ${MPIEXEC_EXECUTABLE} ${MPIEXEC_NUMPROC_FLAG} ${_np} ${MPIEXEC_PREFLAGS} ${_gs_preflags}
                  $<TARGET_FILE:test_reader_planes> ${MPIEXEC_POSTFLAGS}
                  4 ${decomp} ${planes} ${CMAKE_CURRENT_BINARY_DIR}/reader_planes/${_name}.bp)
        set_tests_properties(${_name} PROPERTIES LABELS reader PROCESSORS ${_np} TIMEOUT 120)
      endforeach()
    endforeach()
  endforeach()

  # A write error on some reader ranks is printed and aborts the job, rather
  # than hanging or ending in an MPI collective error (#199). The script
  # kills a hung run itself after --timeout seconds.
  if(Python3_Interpreter_FOUND)
    add_test(NAME gs_reader_write_error
      COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/reader_write_error/reader_write_error.py
              --sim $<TARGET_FILE:gray-scott> --reader $<TARGET_FILE:analysis-reader>
              --workdir ${CMAKE_CURRENT_BINARY_DIR}/reader_write_error --timeout 60
              --mpiexec ${MPIEXEC_EXECUTABLE} "--mpiexec-numproc-flag=${MPIEXEC_NUMPROC_FLAG}"
              ${_gs_py_mpi_preflags} "--mpiexec-preflags=${GS_TEST_MPIEXEC_PREFLAGS}")
    set_tests_properties(gs_reader_write_error PROPERTIES LABELS reader PROCESSORS 4 TIMEOUT 300)
  endif()
endif()

# One ADIOS2 per process (#182): the configure-time check that refuses to link
# an ADIOS2 other than the one Catalyst's ParaView ships.
add_test(NAME gs_single_adios2_check
  COMMAND ${CMAKE_COMMAND} -DGS_SOURCE_DIR=${PROJECT_SOURCE_DIR}
          -DWORK=${CMAKE_CURRENT_BINARY_DIR}/single_adios2
          -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/test_single_adios2.cmake)

# No empty entry in a library search path: the loader reads one as the current
# directory, so a library lying where a job runs would be loaded. Checked in
# the built programs and in the site scripts and READMEs.
set(_gs_lp_exes $<TARGET_FILE:gray-scott>)
if(TARGET analysis-reader)
  list(APPEND _gs_lp_exes $<TARGET_FILE:analysis-reader>)
endif()
if(CMAKE_READELF)
  add_test(NAME gs_library_path_programs
    COMMAND ${CMAKE_COMMAND} "-DREADELF=${CMAKE_READELF}" "-DEXES=${_gs_lp_exes}"
            -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/test_library_path.cmake)
endif()
add_test(NAME gs_library_path_sites
  COMMAND ${CMAKE_COMMAND} -DSITES=${PROJECT_SOURCE_DIR}/sites
          -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/test_library_path.cmake)

# Teardown guard with a slow in transit reader (#243): a writer's
# guard must wait for the reader to finish before counting its teardown time,
# or it ends the writers while the reader still works and the reader dies.
# Timings are in whole seconds (string(TIMESTAMP)), so the windows allow 1 s.
find_package(Threads REQUIRED)
add_executable(test_teardown_guard teardown_guard/test_teardown_guard.cpp)
target_link_libraries(test_teardown_guard PRIVATE MPI::MPI_CXX Threads::Threads)
# name role timeout reader_after max_wait min_s max_s [expect] [keep]
set(_gs_tg_cases
  "slow_reader_leader\;leader\;2\;4\;60\;6\;8"
  "slow_reader_follower\;follower\;2\;4\;60\;6\;8"
  "stuck_after_reader\;leader\;2\;0.5\;60\;2\;4"
  "reader_done_in_first_wait\;leader\;4\;3\;60\;6\;9"
  "reader_never_done\;leader\;1\;-1\;4\;4\;6\;reader has not finished after"
  "planted_link_follower\;follower-symlink\;1\;-1\;4\;4\;6\;reader has not finished after"
  "planted_link_leader\;leader-symlink\;1\;0.3\;60\;1\;3\;\;keep"
  "lost_flag_follower\;follower-lostflag\;2\;4\;15\;6\;9")
foreach(_case IN LISTS _gs_tg_cases)
  list(GET _case 0 _n)
  list(GET _case 1 _role)
  list(GET _case 2 _to)
  list(GET _case 3 _ra)
  list(GET _case 4 _mw)
  list(GET _case 5 _min)
  list(GET _case 6 _max)
  set(_exp "")
  set(_keep "")
  list(LENGTH _case _len)
  if(_len GREATER 7)
    list(GET _case 7 _exp)
  endif()
  if(_len GREATER 8)
    set(_keep ${CMAKE_CURRENT_BINARY_DIR}/teardown_guard_${_n}/target)
  endif()
  add_test(NAME gs_teardown_guard_${_n}
    COMMAND ${CMAKE_COMMAND} -DEXE=$<TARGET_FILE:test_teardown_guard>
            -DWORKDIR=${CMAKE_CURRENT_BINARY_DIR}/teardown_guard_${_n}
            -DROLE=${_role} -DTIMEOUT=${_to} -DREADER_AFTER=${_ra} -DMAX_WAIT=${_mw}
            -DMIN_S=${_min} -DMAX_S=${_max} "-DEXPECT=${_exp}" "-DKEEP=${_keep}"
            -P ${CMAKE_CURRENT_SOURCE_DIR}/teardown_guard/run_teardown_guard.cmake)
  set_tests_properties(gs_teardown_guard_${_n} PROPERTIES TIMEOUT 90)
endforeach()
