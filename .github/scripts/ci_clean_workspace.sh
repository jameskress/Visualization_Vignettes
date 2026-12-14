#!/usr/bin/env bash
#
# Visualization Vignettes
#
# ci_clean_workspace.sh -- empty a self-hosted job's workspace safely
#
#   bash .github/scripts/ci_clean_workspace.sh "$GITHUB_WORKSPACE"
#
# WHY THIS EXISTS
#
# Every job on the shared self-hosted runner uses the same workspace folder,
# and the test jobs bind-mount it into a `docker run` container. When GitHub
# cancels a job (a new push to a pull request cancels its older run), the
# runner kills the `docker` client but the container keeps running and keeps
# writing into the folder. The next job's `rm -rf` then failed with
# "Directory not empty" (master VisIt Tests, 8 Dec 2026, two seconds after a
# pull request's ParaView Tests was cancelled), and its checkout failed with
# EBUSY on a file the container still held open (master image build, same
# night).
#
# So, before deleting: stop every running container that has this workspace,
# or anything inside it, as a bind-mount source. Containers of other
# workspaces (other runners, other repositories, SAGE) are never touched.
# Then delete, and retry once after a short wait in case a process was still
# exiting.
#
# Exit status: 0 clean; 1 delete or recreate failed; 2 refused path; 3 a container would
# not stop; 4 docker is installed but cannot list containers. In cases 2-4
# the workspace is left untouched.
#
# DOCKER (default: docker) and CLEAN_RETRY_WAIT (default: 5 s) may be set
# for tests.
set -u

WS=${1:?usage: ci_clean_workspace.sh <workspace>}
DOCKER=${DOCKER:-docker}
WAIT=${CLEAN_RETRY_WAIT:-5}

# Normalize first (trailing slashes, "." and ".." components, without
# following links, so the path still matches docker's mount sources), then
# refuse anything that is not an absolute path at least two levels deep. An
# empty, mistyped or shallow argument ("/", "/home/", "/a/b/..") can never
# become `rm -rf` of a system folder.
case "$WS" in
  /*) WS=$(realpath -ms -- "$WS") ;;
  *) WS="" ;;
esac
case "$WS" in
  /*/*) ;;
  *) echo "ci_clean_workspace: refusing to clean '${1}'" >&2; exit 2 ;;
esac

stale=()
if command -v "$DOCKER" >/dev/null 2>&1; then
  # If docker is installed but cannot list containers, a cancelled job's
  # container may still be writing here: stop rather than delete under it.
  if ! ids=$("$DOCKER" ps -q 2>/dev/null); then
    echo "ci_clean_workspace: docker cannot list containers; not deleting $WS" >&2
    exit 4
  fi
  if [ -n "$ids" ]; then
    # One line per mount: container id, a tab, the mount's full source path
    # (spaces kept; no word splitting or globbing). A container that exits
    # between `ps` and `inspect` makes inspect fail, so on failure list and
    # inspect once more; a second failure means we cannot tell what is
    # mounted here, so stop rather than delete under a running container.
    inspect_mounts() {
      # shellcheck disable=SC2086
      "$DOCKER" inspect --format '{{range .Mounts}}{{$.Id}}{{"\t"}}{{.Source}}{{"\n"}}{{end}}' $1 2>/dev/null
    }
    if ! mounts=$(inspect_mounts "$ids"); then
      if ! ids=$("$DOCKER" ps -q 2>/dev/null) || { [ -n "$ids" ] && ! mounts=$(inspect_mounts "$ids"); }; then
        echo "ci_clean_workspace: docker cannot inspect the running containers; not deleting $WS" >&2
        exit 4
      fi
    fi
    while IFS=$'\t' read -r id src; do
      if [ -z "$id" ] || [ -z "$src" ]; then continue; fi
      src=${src%/}
      if [ "$src" = "$WS" ] || [ "${src#"$WS"/}" != "$src" ]; then
        case " ${stale[*]} " in *" $id "*) ;; *) stale+=("$id") ;; esac
      fi
    done <<< "$mounts"
  fi
fi

still_running() {
  # A container counts as stopped only if docker says so, or no longer lists
  # it. If its state cannot be read while it is still listed (or docker
  # cannot list at all), it counts as running.
  local id state listed running=()
  for id in "$@"; do
    if state=$("$DOCKER" inspect --format '{{.State.Running}}' "$id" 2>/dev/null); then
      [ "$state" = false ] || running+=("$id")
    elif ! listed=$("$DOCKER" ps -q --no-trunc 2>/dev/null) || grep -q "^${id}" <<< "$listed"; then
      running+=("$id")
    fi
  done
  echo "${running[@]}"
}

if [ "${#stale[@]}" -gt 0 ]; then
  echo "Stopping ${#stale[@]} container(s) left running in this workspace by an earlier job:"
  printf '  %s\n' "${stale[@]}"
  "$DOCKER" rm -f "${stale[@]}" >/dev/null 2>&1 || true
  stuck=$(still_running "${stale[@]}")
  if [ -n "$stuck" ]; then
    echo "Still running; retrying removal in ${WAIT} s"
    sleep "$WAIT"
    # shellcheck disable=SC2086
    "$DOCKER" rm -f $stuck >/dev/null 2>&1 || true
    # shellcheck disable=SC2086
    stuck=$(still_running $stuck)
    if [ -n "$stuck" ]; then
      echo "ci_clean_workspace: could not stop container(s) $stuck; not deleting $WS" >&2
      exit 3
    fi
  fi
fi

if ! rm -rf "$WS" 2>/dev/null; then
  echo "First delete failed; retrying in ${WAIT} s"
  sleep "$WAIT"
  rm -rf "$WS" || { echo "ci_clean_workspace: could not delete $WS" >&2; exit 1; }
fi
mkdir -p "$WS" || { echo "ci_clean_workspace: could not recreate $WS" >&2; exit 1; }
echo "Workspace clean: $WS"
