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
# DOCKER (default: docker) and CLEAN_RETRY_WAIT (default: 5 s) may be set
# for tests.
set -u

WS=${1:?usage: ci_clean_workspace.sh <workspace>}
DOCKER=${DOCKER:-docker}
WAIT=${CLEAN_RETRY_WAIT:-5}

# Refuse anything that is not an absolute path at least two levels deep, so
# an empty or mistyped argument can never become `rm -rf /`.
case "$WS" in
  /*/*) ;;
  *) echo "ci_clean_workspace: refusing to clean '$WS'" >&2; exit 2 ;;
esac
WS=${WS%/}

stale=()
if command -v "$DOCKER" >/dev/null 2>&1; then
  ids=$("$DOCKER" ps -q 2>/dev/null || true)
  if [ -n "$ids" ]; then
    # One line per container: id, then each mount's source path.
    # shellcheck disable=SC2086
    while read -r id sources; do
      [ -n "$id" ] || continue
      for src in $sources; do
        src=${src%/}
        if [ "$src" = "$WS" ] || [ "${src#"$WS"/}" != "$src" ]; then
          stale+=("$id")
          break
        fi
      done
    done < <("$DOCKER" inspect --format '{{.Id}} {{range .Mounts}}{{.Source}} {{end}}' $ids 2>/dev/null || true)
  fi
fi

if [ "${#stale[@]}" -gt 0 ]; then
  echo "Stopping ${#stale[@]} container(s) left running in this workspace by an earlier job:"
  printf '  %s\n' "${stale[@]}"
  "$DOCKER" rm -f "${stale[@]}" || true
fi

if ! rm -rf "$WS" 2>/dev/null; then
  echo "First delete failed; retrying in ${WAIT} s"
  sleep "$WAIT"
  rm -rf "$WS" || { echo "ci_clean_workspace: could not delete $WS" >&2; exit 1; }
fi
mkdir -p "$WS"
echo "Workspace clean: $WS"
