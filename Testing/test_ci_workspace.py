#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_ci_workspace.py -- the self-hosted jobs clean up their containers
#
#   python3 -m unittest -v Testing/test_ci_workspace.py
#
# On 8 Dec 2026 two master runs failed in "Clean workspace" or checkout: a
# pull request's job had been cancelled, the runner stopped only the docker
# client, and the container kept writing into the workspace that every job
# on the shared runner uses. These tests hold the fix in place:
#
#   * every self-hosted job starts with the clean step that stops such
#     containers, and the script it runs is the checked-in one;
#   * every `docker run` in those jobs names its container, and the job
#     removes that container in a step that runs even on cancellation;
#   * the script stops containers of this workspace only, and refuses a
#     path that could delete more than a workspace.
#
# Needs PyYAML; the script test needs bash.
#
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "main.yml")
SCRIPT = os.path.join(ROOT, ".github", "scripts", "ci_clean_workspace.sh")
CLEAN_RUN = 'bash -c "$CI_CLEAN_WORKSPACE" ci_clean_workspace "$GITHUB_WORKSPACE"'
NAME_RE = re.compile(
    r'docker run\b[^\n]*?--name "(vv-ci-\$GITHUB_RUN_ID-\$GITHUB_RUN_ATTEMPT-[a-z0-9-]+)"'
)


def load_workflow():
    with open(WORKFLOW, encoding="utf-8") as f:
        return yaml.safe_load(f)


def runner_labels(runs_on):
    """The labels of a job's runs-on: a string, a list, or a group mapping."""
    if isinstance(runs_on, str):
        return [runs_on]
    if isinstance(runs_on, dict):
        return runner_labels(runs_on.get("labels", []))
    return list(runs_on or [])


def self_hosted_jobs(doc):
    for name, job in doc["jobs"].items():
        if "self-hosted" in runner_labels(job.get("runs-on")):
            yield name, job


class SelfHostedJobs(unittest.TestCase):
    def test_label_lists_and_groups_count_as_self_hosted(self):
        doc = {
            "jobs": {
                "plain": {"runs-on": "self-hosted"},
                "labels": {"runs-on": ["self-hosted", "linux"]},
                "group": {"runs-on": {"group": "g", "labels": ["self-hosted"]}},
                "hosted": {"runs-on": "ubuntu-latest"},
                "hosted_list": {"runs-on": ["ubuntu-latest"]},
            }
        }
        self.assertEqual(
            sorted(n for n, _ in self_hosted_jobs(doc)), ["group", "labels", "plain"]
        )


class Workflow(unittest.TestCase):
    def test_the_workflow_carries_the_checked_in_script(self):
        doc = load_workflow()
        with open(SCRIPT, encoding="utf-8") as f:
            self.assertEqual(
                doc.get("env", {}).get("CI_CLEAN_WORKSPACE"),
                f.read(),
                "main.yml env CI_CLEAN_WORKSPACE differs from "
                ".github/scripts/ci_clean_workspace.sh; copy the script in",
            )

    def test_every_self_hosted_job_cleans_before_anything_else(self):
        jobs = list(self_hosted_jobs(load_workflow()))
        self.assertGreaterEqual(len(jobs), 4)
        for name, job in jobs:
            first = job["steps"][0]
            self.assertEqual(first.get("name"), "Clean workspace", name)
            self.assertEqual(first.get("run", "").strip(), CLEAN_RUN, name)

    def test_every_container_is_named_and_removed_on_cancel(self):
        seen = 0
        for name, job in self_hosted_jobs(load_workflow()):
            runs = [s.get("run", "") for s in job["steps"]]
            text = "\n".join(runs).replace("\\\n", " ")
            starts = len(re.findall(r"\bdocker run\b", text))
            names = NAME_RE.findall(text)
            self.assertEqual(starts, len(names), "%s: unnamed docker run" % name)
            for cname in names:
                seen += 1
                removers = [
                    s
                    for s in job["steps"]
                    if 'docker rm -f "%s"' % cname in s.get("run", "")
                ]
                self.assertTrue(removers, "%s: nothing removes %s" % (name, cname))
                self.assertEqual(str(removers[0].get("if", "")), "always()", name)
        self.assertGreaterEqual(seen, 3)


FAKE_DOCKER = r"""#!/usr/bin/env bash
# ps -q lists the containers; inspect prints one "id<TAB>source" line per
# mount, or the running state; rm logs and, with STUCK set, leaves that
# container running.
case "$1" in
  ps) [ -n "${PS_FAIL:-}" ] && { echo "Cannot connect to the Docker daemon" >&2; exit 1; }
      for i in a b c d e; do
        if [ -n "${GONE_AFTER_RM:-}" ] && [ "$i" = "$GONE_AFTER_RM" ] && grep -qw -- "$i" "$LOG" 2>/dev/null; then continue; fi
        echo "$i"
      done ;;
  inspect)
    if [[ "$3" == *State.Running* ]]; then
      [ -n "${STATE_FAIL:-}" ] && [ "$4" = "$STATE_FAIL" ] && { echo "inspect failed" >&2; exit 1; }
      if [ -n "${STUCK:-}" ] && [ "$4" = "$STUCK" ]; then echo true
      elif grep -qw -- "$4" "$LOG" 2>/dev/null; then echo false
      else echo true; fi
      exit 0
    fi
    [ -n "${INSPECT_FAIL:-}" ] && { echo "inspect failed" >&2; exit 1; }
    printf 'a\t%s\n' "$WS"
    printf 'b\t/tmp/elsewhere\n'
    printf 'b\t%s/sub/dir\n' "$WS"
    printf 'c\t%s-other\n' "$WS"
    printf 'c\t/data\n'
    printf 'e\t%s archive\n' "$WS"
    ;;
  rm) shift; echo "$@" >> "$LOG" ;;
esac
"""


class Script(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ws = os.path.join(self.tmp, "runner", "ws")
        os.makedirs(os.path.join(self.ws, "paraview", "lib"))
        open(os.path.join(self.ws, "paraview", "lib", "f"), "w").close()
        self.log = os.path.join(self.tmp, "rm.log")
        self.docker = os.path.join(self.tmp, "docker")
        with open(self.docker, "w") as f:
            f.write(FAKE_DOCKER)
        os.chmod(self.docker, 0o755)

    def tearDown(self):
        for dirpath, dirnames, _ in os.walk(self.tmp):
            for d in dirnames:
                os.chmod(os.path.join(dirpath, d), 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, ws, extra=None):
        env = dict(os.environ, DOCKER=self.docker, LOG=self.log, WS=self.ws)
        env.update(extra or {})
        env["CLEAN_RETRY_WAIT"] = "0"
        return subprocess.run(
            ["bash", SCRIPT, ws], env=env, capture_output=True, text=True
        )

    def test_stops_only_this_workspaces_containers_and_empties_it(self):
        r = self.run_script(self.ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.log) as f:
            removed = f.read().split()
        # a mounts the workspace, b a folder inside it; c only shares a
        # prefix ("ws-other") and d mounts nothing.
        # e mounts "<ws> archive", a sibling folder whose name only starts
        # with the workspace path and a space.
        self.assertEqual(removed, ["-f", "a", "b"])
        self.assertEqual(os.listdir(self.ws), [])

    def test_no_containers_means_no_rm(self):
        with open(self.docker, "w") as f:
            f.write('#!/usr/bin/env bash\n[ "$1" = rm ] && echo rm >> "$LOG"\nexit 0\n')
        r = self.run_script(self.ws + "/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.log))
        self.assertEqual(os.listdir(self.ws), [])

    def test_refuses_paths_that_are_not_a_workspace(self):
        for bad in [
            "",
            "/",
            "/home",
            "/home/",
            "/home//",
            "/home/.",
            "/home/x/..",
            "relative/path",
        ]:
            r = self.run_script(bad)
            self.assertNotEqual(r.returncode, 0, bad)
        self.assertTrue(os.path.isdir(self.ws))

    def test_a_container_that_will_not_stop_blocks_the_delete(self):
        env_stuck = {"STUCK": "a"}
        r = self.run_script(self.ws, env_stuck)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("could not stop", r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.ws, "paraview", "lib", "f")))

    def test_docker_that_cannot_list_containers_blocks_the_delete(self):
        r = self.run_script(self.ws, {"PS_FAIL": "1"})
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("cannot list", r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.ws, "paraview", "lib", "f")))

    def test_a_failed_mount_inspection_blocks_the_delete(self):
        r = self.run_script(self.ws, {"INSPECT_FAIL": "1"})
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("cannot inspect", r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.ws, "paraview", "lib", "f")))

    def test_an_unknown_running_state_counts_as_running(self):
        # rm -f "succeeds" but a's state cannot be read while docker still
        # lists it: that is not proof it stopped.
        r = self.run_script(self.ws, {"STATE_FAIL": "a"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.ws, "paraview", "lib", "f")))

    def test_a_container_that_is_gone_does_not_block(self):
        # a's state cannot be read because docker no longer lists it at all.
        r = self.run_script(self.ws, {"STATE_FAIL": "a", "GONE_AFTER_RM": "a"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.listdir(self.ws), [])

    def test_trailing_slash_and_dots_still_clean_the_workspace(self):
        r = self.run_script(self.ws + "/./")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.ws), [])

    @unittest.skipIf(os.geteuid() == 0, "root can delete anything")
    def test_fails_loudly_when_the_folder_cannot_be_deleted(self):
        locked = os.path.join(self.ws, "paraview", "lib")
        os.chmod(locked, stat.S_IRUSR | stat.S_IXUSR)
        r = self.run_script(self.ws)
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not delete", r.stderr)

    def test_fails_loudly_when_the_folder_cannot_be_recreated(self):
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir)
        fake = os.path.join(bin_dir, "mkdir")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\necho 'mkdir: Permission denied' >&2\nexit 1\n")
        os.chmod(fake, 0o755)
        r = self.run_script(
            self.ws, {"PATH": bin_dir + os.pathsep + os.environ["PATH"]}
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not recreate", r.stderr)
        self.assertNotIn("Workspace clean", r.stdout)


if __name__ == "__main__":
    unittest.main()
