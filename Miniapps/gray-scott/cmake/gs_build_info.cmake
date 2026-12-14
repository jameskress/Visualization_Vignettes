# Writes gs_build_info.h with the git state of the source tree and the
# compiler settings, for the run metadata (#26). Runs on every build (see
# the gs_build_info target); configure_file rewrites the header only when
# its contents change, so an unchanged tree recompiles nothing.
#
# Inputs (-D): SRC_DIR, OUT_FILE, TEMPLATE, and the GS_CXX_* / GS_BUILD_TYPE /
# GS_ENABLED_BACKENDS values from the configure step.

set(GS_GIT_COMMIT "unknown")
set(GS_GIT_DESCRIBE "unknown")
set(GS_GIT_DIRTY "-1")  # -1: not a git checkout
# A tree exported with git archive (as the Shaheen builds are) carries its
# commit in cmake/git_archive_commit.txt: git archive fills it in
# (export-subst in .gitattributes), while a checkout keeps the unexpanded
# placeholder. A hexadecimal value therefore means an export, and it wins
# over any git query, which would find the enclosing repository's commit if
# the export were unpacked inside another checkout. The tree is marked
# "archive", not dirty: it is that commit as exported, provided nobody
# patched it afterwards (an export cannot detect that; export again instead).
# git finds the repository from SRC_DIR alone: variables that point it at
# another repository from anywhere (a git hook, a dotfiles wrapper) are
# dropped (`git rev-parse --local-env-vars`, less GIT_CONFIG_COUNT and
# GIT_CONFIG_PARAMETERS, which carry settings such as safe.directory).
foreach(_var GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_CONFIG
    GIT_DIR GIT_GRAFT_FILE
    GIT_IMPLICIT_WORK_TREE GIT_INDEX_FILE GIT_INTERNAL_SUPER_PREFIX
    GIT_NO_REPLACE_OBJECTS GIT_OBJECT_DIRECTORY GIT_PREFIX
    GIT_REPLACE_REF_BASE GIT_SHALLOW_FILE GIT_WORK_TREE)
  unset(ENV{${_var}})
endforeach()
set(_archived "")
if(EXISTS "${SRC_DIR}/cmake/git_archive_commit.txt")
  file(STRINGS "${SRC_DIR}/cmake/git_archive_commit.txt" _archived LIMIT_COUNT 1)
endif()
find_package(Git QUIET)
# 7 to 64 hexadecimal digits, as the verdict takes it.
string(LENGTH "${_archived}" _archived_length)
if(_archived MATCHES "^[0-9a-f]+$" AND _archived_length GREATER 6
   AND _archived_length LESS 65)
  set(GS_GIT_COMMIT "${_archived}")
  set(GS_GIT_DESCRIBE "archive")
elseif(GIT_FOUND)
  # git's answers are this tree's only when the commit git checks out holds
  # this script at this tree's path (in HEAD, not only staged): a tree
  # copied into another, unrelated checkout is found by git, but that
  # checkout's commit and status are not the copy's (the verdict in
  # In_Situ_Vignettes/common/gs_vignette.py applies the same rule).
  execute_process(COMMAND ${GIT_EXECUTABLE} ls-tree --name-only HEAD -- cmake/gs_build_info.cmake
    WORKING_DIRECTORY ${SRC_DIR} RESULT_VARIABLE _tracked
    OUTPUT_VARIABLE _tracked_name OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
  set(_rc 1)
  if(_tracked EQUAL 0 AND NOT _tracked_name STREQUAL "")
    execute_process(COMMAND ${GIT_EXECUTABLE} rev-parse HEAD
      WORKING_DIRECTORY ${SRC_DIR} OUTPUT_VARIABLE _commit
      RESULT_VARIABLE _rc OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
  endif()
  if(_rc EQUAL 0)
    set(GS_GIT_COMMIT "${_commit}")
    execute_process(COMMAND ${GIT_EXECUTABLE} describe --always --tags --dirty
      WORKING_DIRECTORY ${SRC_DIR} OUTPUT_VARIABLE GS_GIT_DESCRIBE
      OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
    # Tracked files only: build trees and scratch files do not make a run dirty.
    execute_process(COMMAND ${GIT_EXECUTABLE} status --porcelain --untracked-files=no
      WORKING_DIRECTORY ${SRC_DIR} OUTPUT_VARIABLE _status ERROR_QUIET)
    if(_status STREQUAL "")
      set(GS_GIT_DIRTY "0")
    else()
      set(GS_GIT_DIRTY "1")
    endif()
  endif()
endif()

# Neither an export nor a checkout (copied another way, inside another
# checkout or not): the GS_SOURCE_COMMIT environment variable, if set.
if(GS_GIT_COMMIT STREQUAL "unknown" AND DEFINED ENV{GS_SOURCE_COMMIT}
   AND NOT "$ENV{GS_SOURCE_COMMIT}" STREQUAL "")
  set(GS_GIT_COMMIT "$ENV{GS_SOURCE_COMMIT}")
  set(GS_GIT_DESCRIBE "GS_SOURCE_COMMIT")
endif()

# Flags go into a C string literal: escape backslashes first, then quotes,
# so a flag such as -DFOO=\"bar\" stays one valid literal.
string(REPLACE "\\" "\\\\" GS_CXX_FLAGS "${GS_CXX_FLAGS}")
string(REPLACE "\"" "\\\"" GS_CXX_FLAGS "${GS_CXX_FLAGS}")
configure_file(${TEMPLATE} ${OUT_FILE} @ONLY)
