#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_insitu_runner.py -- run_tests.py --tool insitu (#184)
#
# An in situ vignette is run through its own run_local.sh, which launches
# each variant with that backend's modules and validates them together, one
# results JSON per rank count in output/np<R>/. That JSON is the verdict, as
# for VisIt. The record gains an "insitu" list, one entry per variant, from
# the timing CSV, the assertions, and each run directory's gs_build.json and
# metadata.json (field names agreed with the in situ session, 12 Dec 2026).
#
# Author: James Kress, <james@jameskress.com>

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_submission  # noqa: E402
import run_tests  # noqa: E402

FAKE_RUN_LOCAL = r"""#!/bin/bash
# Fake gs99 run_local.sh: what the real one leaves behind, for $RANKS.
set -u
OUT="${GS_OUTPUT:-$(cd "$(dirname "$0")" && pwd)/output}"
STATUS="${FAKE_STATUS:-ok}"
for r in $RANKS; do
  mkdir -p "$OUT/np$r"
  for v in ${VARIANTS:-ascent catalyst}; do
    run="$OUT/runs/${v}_np$r"
    rm -rf "$run"; mkdir -p "$run"
    [ -n "${FAKE_NO_BUILD:-}" ] || cat > "$run/gs_build.json" <<JSON
{"commit": "abc123", "describe": "v1-2-gabc123", "dirty": false,
 "install": "/sw/gs/$v/bin", "provenance": "/sw/gs/build-provenance.json",
 "modules": ["PrgEnv-gnu", "paraview/6.2.1"${FAKE_MODULE:+, \"$FAKE_MODULE\"}], "spec_hash": "h$v"}
JSON
    perf="$run/perf/20261212-120000_${v}_np$r"
    mkdir -p "$perf"
    echo '{"startup_after_loop": {"clock": "unix_s", "first_step_done": 4.0, "first_output_done": null}}' \
      > "$perf/summary.json"
    cat > "$perf/metadata.json" <<JSON
{"git": {"commit": "abc123", "describe": "v1-2-gabc123", "dirty": false,
 "is_checkout": true},
 "backend": {"output_type": "$v", "version": "9.9"},
 "startup": {"clock": "unix_s", "process_start": {"min": 1.0, "max": 1.5},
             "loop_start": {"min": 3.0, "max": 3.25}}}
JSON
  done
  cat > "$OUT/np$r/gs99_demo_results.json" <<JSON
{"vignette": "gs99_demo", "status": "$STATUS", "message": "${FAKE_MESSAGE:-}",
 ${FAKE_IMAGES:+\"images\": $FAKE_IMAGES,}
 "assertions": [
   {"name": "ascent: final image matches the baseline", "passed": true, "detail": ""},
   {"name": "${FAKE_CATALYST_LABEL:-catalyst}: final image ${FAKE_CATALYST_NAME:-matches the baseline}",
    "passed": ${FAKE_CATALYST:-true}, "detail": "${FAKE_DETAIL:-}"},
   {"name": "catalyst: step log complete", "passed": ${FAKE_STEPLOG:-true}, "detail": ""}]}
JSON
  csv="$OUT/np$r/gs99_demo_insitu_timing.csv"
  echo "variant,ranks,sim_s_per_step,vis_s_per_step,vis_first_step_s,bytes_written" > "$csv"
  for v in ${VARIANTS:-ascent catalyst}; do
    case $v in
      ascent) echo "ascent,$r,0.5,0.25,1.5,1000" >> "$csv" ;;
      *) echo "$v,$r,0.5,,,2000" >> "$csv" ;;
    esac
  done
  [ -z "${FAKE_NO_CSV:-}" ] || rm "$csv"
done
exit "${FAKE_EXIT:-0}"
"""


class GroupToStop(unittest.TestCase):
    """Which process group a stop may signal. Only the answer is tested, so
    nothing here signals anything."""

    def test_never_every_process_and_never_our_own_group(self):
        # killpg(1) is kill(-1): every process the user owns, the desktop
        # session included; killpg(0) is the caller's own group.
        # The real group is 1 inside a PID namespace, so one is stood in.
        with mock.patch.object(os, "getpgrp", return_value=4242, create=True):
            for pid in (1, 0, -1, None, "7", 4242):
                with self.subTest(pid=pid):
                    self.assertIsNone(run_tests._group_to_stop(pid))

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_launch_s_own_group(self):
        other = max(os.getpgrp(), 1) + 1
        self.assertEqual(run_tests._group_to_stop(other), other)


class Runner(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.vignette = os.path.join(self.root, "In_Situ_Vignettes", "gs99_demo")
        os.makedirs(self.vignette)
        script = os.path.join(self.vignette, "run_local.sh")
        with open(script, "w") as fh:
            fh.write(FAKE_RUN_LOCAL)
        os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
        self.saved = dict(os.environ)
        self.addCleanup(self.restore_env)
        for name in (
            "FAKE_STATUS",
            "FAKE_EXIT",
            "FAKE_CATALYST",
            "FAKE_CATALYST_NAME",
            "FAKE_STEPLOG",
            "FAKE_DETAIL",
            "FAKE_MESSAGE",
            "FAKE_MODULE",
            "FAKE_IMAGES",
            "FAKE_NO_BUILD",
            "FAKE_NO_CSV",
            "GS_PYTHON",
            "MPI_EXEC_PATH",
            "SRUN_PATH",
            "VV_NO_METRICS",
            "VARIANTS",
            "OMP_NUM_THREADS",
            "GS_LAUNCHER",
            "SLURM_CPUS_PER_TASK",
            "SLURM_JOB_ID",
        ):
            os.environ.pop(name, None)

    def restore_env(self):
        os.environ.clear()
        os.environ.update(self.saved)

    def run_it(self, *extra):
        code = run_tests.main(
            [self.vignette, "--ranks", "2", "--no-metrics", "--launcher", "mpiexec"]
            + list(extra)
        )
        with open(os.path.join(self.vignette, "Testing", "run_result.json")) as fh:
            return code, json.load(fh)

    def test_auto_detects_the_in_situ_suite(self):
        self.assertEqual(run_tests.detect_tool("run_local.sh", self.vignette), "insitu")

    def test_a_passing_run(self):
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 0)
        self.assertTrue(result["succeeded"])
        self.assertIn("results JSON", result["verdict_source"])

    def test_the_insitu_block(self):
        _, result = self.run_it("--tool", "insitu")
        by_variant = {e["variant"]: e for e in result["insitu"]}
        self.assertEqual(sorted(by_variant), ["ascent", "catalyst"])
        ascent = by_variant["ascent"]
        self.assertEqual(ascent["ranks"], 2)
        self.assertEqual(ascent["vis_s_per_step"], 0.25)
        self.assertEqual(ascent["bytes_written"], 1000)
        self.assertTrue(ascent["image_verdict"])
        self.assertEqual(ascent["backend"], "ascent")
        self.assertEqual(ascent["backend_version"], "9.9")
        self.assertEqual(ascent["git_commit"], "abc123")
        self.assertEqual(ascent["startup"]["loop_start"], {"min": 3.0, "max": 3.25})
        self.assertEqual(ascent["startup_after_loop"]["first_step_done"], 4.0)
        # An incomplete step log leaves the seconds blank: null, not 0.
        self.assertIsNone(by_variant["catalyst"]["vis_s_per_step"])

    def test_build_fields_come_from_gs_build_json(self):
        _, result = self.run_it("--tool", "insitu")
        ascent = {e["variant"]: e for e in result["insitu"]}["ascent"]
        self.assertEqual(ascent["build_commit"], "abc123")
        self.assertEqual(ascent["build_modules"], ["PrgEnv-gnu", "paraview/6.2.1"])
        # Which install it was, without publishing where it is: a
        # workstation's is under someone's home directory.
        self.assertEqual(len(ascent["build_install_id"]), 12)
        catalyst = {e["variant"]: e for e in result["insitu"]}["catalyst"]
        self.assertNotEqual(ascent["build_install_id"], catalyst["build_install_id"])
        self.assertNotIn("/sw/gs", json.dumps(result["insitu"]))

    def test_a_module_loaded_by_its_path_is_recorded_without_it(self):
        for path in (
            "/home/someone/modules/mpi/5",
            "~/modules/mpi",
            "C:/modules/mpi",
            "file:///home/someone/mpi",
            "mpi@/home/someone/mpi",
        ):
            with self.subTest(path=path):
                os.environ["FAKE_MODULE"] = path
                _, result = self.run_it("--tool", "insitu")
                for entry in result["insitu"]:
                    self.assertEqual(entry["build_modules"][2:], ["<...>"])
                self.assertEqual(check_submission.private_paths(result["insitu"]), [])

    def test_without_gs_build_json_the_build_fields_are_null(self):
        os.environ["FAKE_NO_BUILD"] = "1"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 0)
        ascent = {e["variant"]: e for e in result["insitu"]}["ascent"]
        for key in ("build_commit", "build_modules", "build_install_id"):
            self.assertIsNone(ascent[key])

    def test_a_failed_verdict_says_which_check_failed(self):
        # Only "run_local.sh exited 1 (results JSON status failed)" was shown:
        # a gray-scott of other source looked like any other failure.
        os.environ.update(
            FAKE_STATUS="failed",
            FAKE_EXIT="1",
            FAKE_MESSAGE="1 assertion(s) failed",
            FAKE_CATALYST_NAME="is right",
            FAKE_CATALYST="false",
            FAKE_DETAIL="built from abc, " + "x" * 5000,
        )
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertIn("run_local.sh exited 1", result["error"])
        self.assertIn("catalyst: final image is right (built from abc", result["error"])
        self.assertLess(len(result["error"]), 1000)

    def test_a_simulation_that_crashed_is_named_before_what_was_missing(self):
        # The verdict then stops at the missing performance record, whose
        # message alone hid the exit status.
        os.environ.update(
            FAKE_STATUS="error",
            FAKE_EXIT="1",
            FAKE_MESSAGE="RuntimeError: found 0 records",
            FAKE_CATALYST_NAME="simulation exited cleanly",
            FAKE_CATALYST="false",
            FAKE_DETAIL="exit status 139; see simulation.log",
        )
        _, result = self.run_it("--tool", "insitu")
        self.assertRegex(
            result["error"], r"exit status 139; see simulation\.log.*found 0 records"
        )

    def test_what_stopped_the_verdict_is_said_once(self):
        # vignette_common's abort records it as a failed check as well.
        message = "RuntimeError: found 0 records"
        document = {
            "status": "error",
            "message": message,
            "assertions": [
                {"name": "vignette completed", "passed": False, "detail": message}
            ],
        }
        why = run_tests._why_it_failed(document, "error.log")
        self.assertEqual(why, message + ". See error.log")
        # A refused launch: its check's detail is in the message.
        document["message"] = "ascent did not run: the launch stopped"
        document["assertions"][0].update(
            name="simulation exited cleanly", detail="the launch stopped"
        )
        why = run_tests._why_it_failed(document, "error.log")
        self.assertEqual(why, document["message"] + ". See error.log")

    def test_a_refused_launch_says_so_and_where_the_reason_is(self):
        os.environ.update(
            FAKE_STATUS="error",
            FAKE_EXIT="1",
            FAKE_MESSAGE="RuntimeError: ascent did not run",
        )
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertIn("RuntimeError: ascent did not run", result["error"])
        self.assertIn(os.path.join("Testing", "error.log"), result["error"])

    def test_image_verdict_is_the_baseline_assertion(self):
        os.environ["FAKE_CATALYST"] = "false"
        os.environ["FAKE_STATUS"] = "failed"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        by_variant = {e["variant"]: e for e in result["insitu"]}
        self.assertTrue(by_variant["ascent"]["image_verdict"])
        self.assertFalse(by_variant["catalyst"]["image_verdict"])

    # Pre-review of #269 (14 Dec 2026).
    def test_another_failed_assertion_is_not_an_image_failure(self):
        os.environ["FAKE_STEPLOG"] = "false"
        os.environ["FAKE_STATUS"] = "failed"
        _, result = self.run_it("--tool", "insitu")
        catalyst = {e["variant"]: e for e in result["insitu"]}["catalyst"]
        self.assertTrue(catalyst["image_verdict"])

    def test_a_missing_baseline_fails_in_the_suite(self):
        # The validator only notes it (so run_local.sh works before a bless).
        os.environ["FAKE_CATALYST_NAME"] = "written (no baseline)"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertFalse(result["succeeded"])
        self.assertIn("no baseline image for catalyst", result["error"])
        catalyst = {e["variant"]: e for e in result["insitu"]}["catalyst"]
        self.assertIsNone(catalyst["image_verdict"])

    def test_a_variant_that_drew_nothing_needs_no_baseline(self):
        # gs09 counts spots and draws no picture (/code-review of #269).
        os.environ["FAKE_CATALYST_NAME"] = "was never drawn"
        for images, passes in (
            ('["gs99_demo_ascent.png"]', True),
            ("[]", True),
            # It drew one, and nobody has blessed it.
            ('["gs99_demo_ascent.png", "gs99_demo_catalyst.png"]', False),
        ):
            with self.subTest(images=images):
                os.environ["FAKE_IMAGES"] = images
                code, result = self.run_it("--tool", "insitu")
                self.assertEqual(result["succeeded"], passes, result.get("error"))
                self.assertEqual(code, 0 if passes else 1)

    def test_a_picture_named_after_no_variant_needs_a_baseline_too(self):
        # gs12 draws two looks, "same" and "cutaway", from one variant's data.
        os.environ["FAKE_IMAGES"] = '["gs99_demo_ascent.png", "gs99_demo_same.png"]'
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertIn("no baseline image for same:", result["error"])
        os.environ["FAKE_CATALYST_LABEL"] = "same"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 0, result.get("error"))

    def test_a_variant_with_a_baseline_that_drew_nothing_fails(self):
        # Somebody blessed a picture for it: it should have drawn one.
        os.environ["FAKE_CATALYST_NAME"] = "was never drawn"
        os.environ["FAKE_IMAGES"] = '["gs99_demo_ascent.png"]'
        baselines = os.path.join(self.vignette, "Testing", "Baseline")
        # Another variant's, whose name ends the same, says nothing of it.
        os.makedirs(baselines)
        open(os.path.join(baselines, "gs99_demo_fine_catalyst.png"), "w").close()
        self.assertEqual(self.run_it("--tool", "insitu")[0], 0)
        shutil.rmtree(baselines)
        for where in (baselines, os.path.join(baselines, "site-a")):
            with self.subTest(where=os.path.relpath(where, self.vignette)):
                os.makedirs(where)
                open(os.path.join(where, "gs99_demo_catalyst.png"), "w").close()
                code, result = self.run_it("--tool", "insitu")
                self.assertEqual(code, 1)
                self.assertIn("catalyst drew no image", result["error"])
                shutil.rmtree(baselines)

    def test_a_variants_list_in_the_shell_does_not_drop_a_backend(self):
        os.environ["VARIANTS"] = "ascent"
        _, result = self.run_it("--tool", "insitu")
        self.assertEqual(
            sorted(e["variant"] for e in result["insitu"]), ["ascent", "catalyst"]
        )

    def test_one_thread_per_rank_unless_asked(self):
        def threads(*extra):
            cmd, env, _ = run_tests.build_insitu_command(
                self.vignette,
                self.parsed("--launcher", "mpiexec", *extra),
            )
            return env["OMP_NUM_THREADS"]

        os.environ["OMP_NUM_THREADS"] = "128"  # a site module's default
        self.assertEqual(threads(), "1")
        self.assertEqual(threads("--threads", "8"), "8")

    def parsed(self, *extra):
        args = run_tests.build_parser().parse_args(
            [self.vignette, "--tool", "insitu"] + list(extra)
        )
        args.threads_requested = args.threads  # as main() records it
        return args

    def test_auto_launcher_uses_srun_in_an_allocation(self):
        os.environ["SLURM_JOB_ID"] = "1"
        with mock.patch.object(
            run_tests, "find_executable", lambda name, var: "/usr/bin/" + name
        ):
            self.assertTrue(
                run_tests.resolve_insitu_launcher("auto").startswith("srun ")
            )
        os.environ.pop("SLURM_JOB_ID")
        with mock.patch.object(
            run_tests, "find_executable", lambda name, var: "/usr/bin/" + name
        ):
            self.assertEqual(run_tests.resolve_insitu_launcher("auto"), "mpiexec")
        self.assertIsNone(run_tests.resolve_insitu_launcher("none"))

    def test_no_launcher_is_a_launch_failure(self):
        code, result = self.run_it("--tool", "insitu", "--launcher", "none")
        self.assertEqual(code, 1)
        self.assertIn("needs an MPI launcher", result["error"])

    def test_under_srun_the_ranks_are_outside_the_sampled_tree(self):
        seen = {}

        def execute(
            cmd,
            output_dir,
            env,
            timeout,
            announce_verdict=True,
            ranks_outside_tree=None,
            own_group=False,
        ):
            seen["outside"] = ranks_outside_tree
            seen["own_group"] = own_group
            return {"returncode": 0, "timed_out": False}

        with mock.patch.object(run_tests, "_execute", execute):
            run_tests.run_local_insitu(
                self.vignette, self.root, self.parsed("--launcher", "srun")
            )
        self.assertTrue(seen["outside"])

    def test_the_step_count_of_an_srun_run_is_not_guessed(self):
        # One step per backend, which run_local.sh does not report: a count
        # of one would record a part of the run as all of it.
        _, result = self.run_it("--tool", "insitu", "--launcher", "srun")
        self.assertIs(result["ranks_outside_tree"], True)
        self.assertNotIn("srun_steps_expected", result)
        self.assertEqual(result["threads"], 1)

    def test_tool_auto_runs_the_in_situ_suite(self):
        code, result = self.run_it("--tool", "auto")
        self.assertEqual(code, 0)
        self.assertEqual(len(result["insitu"]), 2)

    def test_skipped_with_a_nonzero_exit_is_a_failure(self):
        os.environ["FAKE_STATUS"] = "skipped"
        os.environ["FAKE_EXIT"] = "2"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertFalse(result.get("skipped"))

    def test_a_stale_timing_csv_is_not_read(self):
        np_dir = os.path.join(self.root, "np2")
        os.makedirs(np_dir)
        path = os.path.join(np_dir, "gs99_demo_insitu_timing.csv")
        with open(path, "w") as fh:
            fh.write("variant,ranks\nascent,2\n")
        old = time.time() - 3600
        os.utime(path, (old, old))
        self.assertEqual(run_tests._timing_rows(np_dir, time.time()), [])
        self.assertEqual(len(run_tests._timing_rows(np_dir, None)), 1)

    def test_an_earlier_runs_directory_is_not_read(self):
        # A launch that fails before it replaces its run directory leaves the
        # last run's, which the suite no longer clears.
        self.assertEqual(self.run_it("--tool", "insitu")[0], 0)
        output = os.path.join(self.vignette, "output")
        document = {"assertions": []}
        now = time.time()
        old = now - 3600
        os.utime(os.path.join(output, "runs", "ascent_np2"), (old, old))
        entries = run_tests.insitu_entries(output, 2, document, now - 60)
        self.assertEqual([e["variant"] for e in entries], ["catalyst"])
        self.assertEqual(len(run_tests.insitu_entries(output, 2, document)), 2)

    def test_exit_2_means_the_vignette_did_not_run(self):
        for status, entries in (("2", 0), ("1", 2)):
            os.environ["FAKE_EXIT"] = status
            code, result = self.run_it("--tool", "insitu")
            self.assertEqual((code, len(result["insitu"])), (1, entries))
        # Nor does it report the verdict it found there.
        os.environ["FAKE_EXIT"] = "2"
        result = self.run_it("--tool", "insitu")[1]
        self.assertNotIn("vignette_status", result)
        self.assertIn("did not run", result["error"])

    def test_two_perf_directories_are_not_guessed_between(self):
        run_dir = os.path.join(self.root, "run")
        for stamp in ("a", "b"):
            os.makedirs(os.path.join(run_dir, "perf", stamp))
            open(os.path.join(run_dir, "perf", stamp, "metadata.json"), "w").close()
        self.assertIsNone(run_tests._perf_dir(run_dir))

    def test_a_nonzero_exit_fails_even_with_an_ok_json(self):
        os.environ["FAKE_EXIT"] = "1"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertFalse(result["succeeded"])

    def test_a_stale_results_json_is_not_the_verdict(self):
        np2 = os.path.join(self.vignette, "output", "np2")
        os.makedirs(np2)
        with open(os.path.join(np2, "gs99_demo_results.json"), "w") as fh:
            json.dump({"status": "ok"}, fh)
        old = time.time() - 3600
        os.utime(os.path.join(np2, "gs99_demo_results.json"), (old, old))
        script = os.path.join(self.vignette, "run_local.sh")
        with open(script, "w") as fh:
            fh.write("#!/bin/bash\nexit 0\n")
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertEqual(result["verdict_source"], "missing results JSON")

    def test_ranks_and_launcher_reach_run_local(self):
        cmd, env, problem = run_tests.build_insitu_command(
            self.vignette, self.parsed("--ranks", "4", "--launcher", "srun")
        )
        self.assertIsNone(problem)
        self.assertEqual(cmd, ["bash", os.path.join(self.vignette, "run_local.sh")])
        self.assertEqual(env["RANKS"], "4")
        # srun ends the step when a rank crashes, and spans the nodes asked.
        self.assertEqual(
            env["GS_LAUNCHER"], "srun --kill-on-bad-exit=1 --nodes=1 --ntasks={ranks}"
        )
        self.assertEqual(env["GS_OUTPUT"], os.path.join(self.vignette, "output"))

    # Second review of #269 (14 Dec 2026).
    def test_a_launcher_asked_for_wins_over_the_sites(self):
        os.environ["GS_LAUNCHER"] = "srun --ntasks={ranks}"
        _, env, _ = run_tests.build_insitu_command(
            self.vignette, self.parsed("--launcher", "mpiexec")
        )
        self.assertEqual(env["GS_LAUNCHER"], "mpiexec")

    def test_auto_keeps_the_sites_launcher_spec(self):
        os.environ["GS_LAUNCHER"] = "srun --cpu-bind=cores --ntasks={ranks}"
        _, env, _ = run_tests.build_insitu_command(
            self.vignette, self.parsed("--launcher", "auto")
        )
        self.assertEqual(env["GS_LAUNCHER"], "srun --cpu-bind=cores --ntasks={ranks}")
        os.environ.pop("GS_LAUNCHER")

    def test_threads_follow_the_jobs_cpus_per_task(self):
        os.environ["SLURM_CPUS_PER_TASK"] = "4"
        self.addCleanup(os.environ.pop, "SLURM_CPUS_PER_TASK", None)
        _, env, _ = run_tests.build_insitu_command(
            self.vignette, self.parsed("--launcher", "srun")
        )
        self.assertEqual(env["OMP_NUM_THREADS"], "4")
        self.assertIn("--cpus-per-task=4", env["GS_LAUNCHER"])

    def assert_gone(self, pid):
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        os.kill(pid, 9)
        self.fail("a rank was left running")

    def write_locking_runner(self, on_term="exit 143"):
        """run_local.sh's lock and TERM trap, and a rank that ignores TERM."""
        script = os.path.join(self.vignette, "run_local.sh")
        with open(script, "w") as fh:
            fh.write(
                "#!/bin/bash\n"
                'OUT="$GS_OUTPUT"; mkdir -p "$OUT"; LOCK="$OUT/.run_local.lock"\n'
                'mkdir "$LOCK"; trap \'rm -rf "$LOCK"\' EXIT; trap \''
                + on_term
                + "' TERM\n"
                "bash -c 'trap \"\" TERM; sleep 300' &\n"
                'echo $! > "$OUT/rank.pid"\n'
                "wait\n"
            )
        os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_timeout_stops_the_ranks_and_frees_the_lock(self):
        self.write_locking_runner()
        code, result = self.run_it("--tool", "insitu", "--timeout", "2")
        self.assertEqual(code, 1)
        self.assertIn("timed out", result["error"])
        out = os.path.join(self.vignette, "output")
        self.assertFalse(os.path.exists(os.path.join(out, ".run_local.lock")))
        self.assert_gone(int(open(os.path.join(out, "rank.pid")).read()))

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_timeout_says_how_the_run_ended(self):
        # test_suite.py asks for it (#267): ranks that had to be killed did not
        # end by themselves, even when run_local.sh, their launcher, did.
        note = os.path.join(self.vignette, "note")
        for ignores, says in (("trap '' TERM; ", "killed"), ("", "ended by itself")):
            with self.subTest(ignores=ignores), mock.patch.dict(
                os.environ, {run_tests.LAUNCHER_NOTE_ENV: note}
            ):
                with open(os.path.join(self.vignette, "run_local.sh"), "w") as fh:
                    fh.write(
                        "#!/bin/bash\ntrap 'exit 143' TERM\n"
                        "(%swhile :; do sleep 0.1; done) &\nwait\n" % ignores
                    )
                self.run_it("--tool", "insitu", "--timeout", "1")
                with open(note) as fh:
                    self.assertIn(says, fh.read())

    def start(self, *extra, **popen):
        """run_tests.py on the locking runner; returns it and its rank."""
        import subprocess

        pid_file = os.path.join(self.vignette, "output", "rank.pid")
        if os.path.exists(pid_file):
            os.remove(pid_file)
        runner = subprocess.Popen(
            [
                sys.executable,
                os.path.join(HERE, "run_tests.py"),
                self.vignette,
                "--tool",
                "insitu",
                "--ranks",
                "2",
                "--no-metrics",
                "--launcher",
                "mpiexec",
            ]
            + list(extra),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **popen
        )
        for _ in range(200):
            if os.path.exists(pid_file) and os.path.getsize(pid_file):
                break
            time.sleep(0.05)
        with open(pid_file) as fh:
            return runner, int(fh.read())

    def assert_stopped(self, runner, rank, why):
        runner.wait(timeout=30)
        lock = os.path.join(self.vignette, "output", ".run_local.lock")
        self.assertFalse(os.path.exists(lock), why)
        self.assert_gone(rank)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_an_interrupted_run_stops_the_ranks_and_frees_the_lock(self):
        # SIGHUP is a closed terminal or a dropped ssh: the run, in a session
        # of its own, gets none of the terminal's signals.
        self.write_locking_runner()
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(sig=sig):
                runner, rank = self.start()
                runner.send_signal(sig)
                self.assert_stopped(runner, rank, sig)

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_second_signal_does_not_cut_the_stop_short(self):
        # The rank ignores SIGTERM, so it lives until the SIGKILL that ends
        # the grace: an impatient second Ctrl-C used to skip that.
        self.write_locking_runner()
        runner, rank = self.start()
        for sig in (signal.SIGINT, signal.SIGINT, signal.SIGTERM):
            runner.send_signal(sig)
            time.sleep(0.7)
        self.assert_stopped(runner, rank, "second signal")

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_signal_while_a_timeout_is_stopping_the_run(self):
        # run_local.sh takes two seconds to clean up, within its grace.
        stopping = os.path.join(self.vignette, "output", "stopping")
        self.write_locking_runner(on_term='touch "$OUT/stopping"; sleep 2; exit 143')
        runner, rank = self.start("--timeout", "1")
        for _ in range(200):
            if os.path.exists(stopping):
                break
            time.sleep(0.05)
        runner.send_signal(signal.SIGTERM)
        self.assert_stopped(runner, rank, "signal in the timeout's stop")

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX process groups")
    def test_a_rank_that_outlives_run_local_is_stopped_too(self):
        # The interrupt comes when run_local.sh has ended and the sampler is
        # being stopped: the launch is over, a rank it left is not.
        script = os.path.join(self.vignette, "run_local.sh")
        with open(script, "w") as fh:
            fh.write(
                "#!/bin/bash\n"
                'mkdir -p "$GS_OUTPUT"; sleep 300 > /dev/null 2>&1 &\n'
                'echo $! > "$GS_OUTPUT/rank.pid"\n'
            )
        with mock.patch.object(
            run_tests._PeakRssSampler, "stop", side_effect=KeyboardInterrupt
        ), self.assertRaises(KeyboardInterrupt):
            self.run_it("--tool", "insitu")
        with open(os.path.join(self.vignette, "output", "rank.pid")) as fh:
            self.assert_gone(int(fh.read()))

    @unittest.skipUnless(os.path.isdir("/proc/self"), "needs /proc")
    def test_a_rank_in_a_group_of_its_own_is_stopped(self):
        # Open MPI's mpiexec makes each rank lead its own process group; if
        # it dies first, no signal to the run's group reaches them.
        script = os.path.join(self.vignette, "run_local.sh")
        with open(script, "w") as fh:
            fh.write(
                "#!/bin/bash\n"
                "set -m\n"  # each background job in its own group
                'mkdir -p "$GS_OUTPUT"\n'
                "bash -c 'trap \"\" TERM; sleep 300' > /dev/null 2>&1 &\n"
                'echo $! > "$GS_OUTPUT/rank.pid"\n'
                "wait\n"
            )
        runner, rank = self.start()
        self.assertEqual(os.getpgid(rank), rank)
        runner.send_signal(signal.SIGTERM)
        runner.wait(timeout=30)
        self.assert_gone(rank)

    @unittest.skipUnless(os.path.isdir("/proc/self"), "needs /proc")
    def test_other_processes_names_do_not_break_the_stop(self):
        # The kernel cuts a name at 15 bytes, in the middle of a character if
        # it falls there. Any user's process on the host can have such a name.
        names = {
            b"100": b"100 (a) b\xc3) S 1 7 7 0 -1",
            b"101": b"101 (rank \xe2\x82) S 1 101 7 0 -1",
            b"102": b"102 (ended) Z 1 7 7 0 -1",
            b"103": b"103 (cut",
            b"104": b"",
            b"106": b"106 (odd) S x y z",
            b"105": b"105 (other) S 1 9 9 0 -1",
        }
        proc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, proc)
        for pid, text in names.items():
            os.makedirs(os.path.join(proc, pid.decode()))
            with open(os.path.join(proc, pid.decode(), "stat"), "wb") as fh:
                fh.write(text)
        with mock.patch.object(run_tests, "PROC", proc):
            self.assertEqual(sorted(run_tests._session_members(7)), [100, 101])

    @unittest.skipUnless(os.path.isdir("/proc/self"), "needs /proc")
    def test_the_ranks_are_stopped_before_the_measurements(self):
        # Joining the sampler can take a second or two, and a parent may kill
        # run_tests.py soon after the interrupt.
        order = []

        def named(owner, name, label):
            real = getattr(owner, name)

            def call(*args, **kwargs):
                order.append(label)
                return real(*args, **kwargs)

            return mock.patch.object(owner, name, call)

        class Popen(subprocess.Popen):
            def wait(self, timeout=None):
                # _execute's wait for the run, not one for scontrol.
                if timeout is not None and "run_local.sh" in str(self.args):
                    order.append("interrupt")
                    raise KeyboardInterrupt
                return super(Popen, self).wait()

        with mock.patch.object(run_tests.subprocess, "Popen", Popen), named(
            run_tests, "_stop_group", "ranks"
        ), named(run_tests._PeakRssSampler, "stop", "measurements"), self.assertRaises(
            KeyboardInterrupt
        ):
            self.run_it("--tool", "insitu", "--timeout", "60")
        order = order[order.index("interrupt") :]
        self.assertEqual(order[:3], ["interrupt", "ranks", "measurements"])

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "POSIX signals")
    def test_nohup_is_respected(self):
        self.write_locking_runner()
        runner, rank = self.start(
            preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN)
        )
        runner.send_signal(signal.SIGHUP)
        time.sleep(1)
        # Not even stopping: that would have freed the lock by now.
        self.assertIsNone(runner.poll())
        self.assertTrue(
            os.path.exists(os.path.join(self.vignette, "output", ".run_local.lock"))
        )
        runner.send_signal(signal.SIGTERM)
        self.assert_stopped(runner, rank, "after nohup")

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "POSIX signals")
    def test_stop_signals_raise_once_and_are_restored(self):
        before = signal.getsignal(signal.SIGTERM)
        for sig, raised in (
            (signal.SIGTERM, SystemExit),
            (signal.SIGHUP, SystemExit),
            (signal.SIGINT, KeyboardInterrupt),
        ):
            with self.subTest(sig=sig), self.assertRaises(raised):
                with run_tests.stop_signals_raise():
                    try:
                        os.kill(os.getpid(), sig)
                        time.sleep(5)
                    finally:
                        os.kill(os.getpid(), signal.SIGTERM)  # ignored now
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

    def test_srun_is_known_by_name_wherever_it_is(self):
        for spec in (
            "srun -n {ranks}",
            "/opt/slurm/bin/srun --ntasks={ranks}",
            "env OMP_PROC_BIND=true srun -n {ranks}",
        ):
            self.assertEqual(run_tests.launcher_name(spec), "srun", spec)
        self.assertEqual(
            run_tests.launcher_name("mpirun -np {ranks} --bind-to none"), "mpirun"
        )
        self.assertEqual(
            run_tests.launcher_name("/usr/bin/mpiexec -n {ranks}"), "mpiexec"
        )

    @unittest.skipUnless(hasattr(signal, "raise_signal"), "Python 3.8")
    def test_a_signal_during_the_launch_waits_for_its_pid(self):
        # Raised inside Popen, it would leave a run nobody can stop.
        launched = []
        with self.assertRaises(SystemExit) as raised:
            with run_tests.stop_signals_raise(), run_tests.signals_held():
                signal.raise_signal(signal.SIGTERM)
                launched.append("pid known")
        self.assertEqual(launched, ["pid known"])
        self.assertEqual(raised.exception.code, 128 + signal.SIGTERM)
        real = run_tests.subprocess.Popen

        def popen(*args, **kwargs):
            process = real(*args, **kwargs)
            signal.raise_signal(signal.SIGTERM)
            launched.append(process.pid)
            return process

        with mock.patch.object(run_tests.subprocess, "Popen", popen), self.assertRaises(
            SystemExit
        ):
            self.write_locking_runner()
            self.run_it("--tool", "insitu")
        self.assert_gone(launched[-1])

    def test_the_record_names_the_launcher_and_keeps_the_spec(self):
        os.environ["GS_LAUNCHER"] = "/opt/x/mpiexec -n {ranks} --bind-to core"
        code, result = self.run_it("--tool", "insitu", "--launcher", "auto")
        self.assertEqual(result["launcher"], "mpiexec")
        # Without directories: the record is published.
        self.assertEqual(result["launcher_spec"], "mpiexec -n {ranks} --bind-to core")

    def test_a_launcher_spec_is_published_without_private_values(self):
        for spec, public in (
            ("mpiexec", "mpiexec"),
            ("srun --ntasks={ranks} --cpu-bind=cores", None),
            ("mpirun -np {ranks} --map-by ppr:{ranks}:node -x OMP_NUM_THREADS", None),
            ("srun -N1 -n{ranks} --kill-on-bad-exit=1 --mem-bind=local", None),
            ("mpiexec -n {ranks} --bind-to none --map-by l3cache:pe=2", None),
            ("'/home/me/my mpi/bin/mpiexec' -n {ranks}", "mpiexec -n {ranks}"),
            # Anything else a value can hold is left out: a user's name, a
            # host, a secret, a network, each as a path or not (pre-review).
            ("mpirun --hostfile=/home/me/hosts", "mpirun --hostfile=<...>"),
            ("env L=/home/me/a:/home/me/b mpiexec", "env L=<...> mpiexec"),
            ("env TOKEN=abc /opt/bin/srun", "env TOKEN=<...> srun"),
            ("mpirun ~/bin/wrap -np {ranks}", "mpirun <...> -np {ranks}"),
            ("mpiexec --wdir /home/alice", "mpiexec --wdir <...>"),
            ("mpiexec --host alice-ws:4 -n 4", "mpiexec --host <...> -n 4"),
            ("mpiexec -Halice -n 4", "mpiexec -H<...> -n 4"),
            (
                "mpiexec -x KEY=s3 -mca if 10.0.0.0/8",
                "mpiexec -x KEY=<...> -mca <...> <...>",
            ),
            ("srun --export=ALL,KEY=s3", "srun --export=<...>"),
            ("srun -w nid001 --mail-user=me", "srun -w <...> --mail-user=<...>"),
            # srun's -x is --exclude, a host; Open MPI's names a variable.
            ("srun -x nid00012 -n {ranks}", "srun -x <...> -n {ranks}"),
            ("/opt/bin/srun -xnid00012", "srun -x<...>"),
            # A number that says who, not how many.
            ("srun --uid=188188 -A 1234 -n 4", "srun --uid=<...> -A <...> -n 4"),
            (
                "srun --account 1234 -A77 --gid 5",
                "srun --account <...> -A<...> --gid <...>",
            ),
            # Layout values that the spec exists to record.
            ("srun --hint=nomultithread --hint compute_bound", None),
            ("srun --cpu-bind=v,cores --mem-bind=v,none -K1 -G 4 --n 4", None),
            ("srun --distribution=block:cyclic -m block:block", None),
            ("mpirun --npernode 4 --npersocket 2 --cpu-set 0,1,2", None),
            ("mpirun -npernode 4 -npersocket 2", None),
            ("mpiexec -bind-to core -map-by numa -n 4", None),
            ("env OMP_PROC_BIND=close OMP_PLACES=cores mpiexec -n 4", None),
            # Their words after another option are somebody's name.
            (
                "srun -x cores --account=cores --nodelist=local cores",
                "srun -x <...> --account=<...> --nodelist=<...> <...>",
            ),
        ):
            with self.subTest(spec=spec):
                self.assertEqual(run_tests.public_launcher_spec(spec), public or spec)

    def test_layout_values_are_published_in_the_forms_the_launchers_take(self):
        for spec in (
            "mpirun -n {ranks} --map-by ppr:2:socket:PE=4",
            "mpirun -n {ranks} --bind-to core:overload-allowed --cpu-set 0-3",
            "srun --nodes=2-4 --cpu-bind=mask_cpu:0xff --gpu-bind=single:1",
            "srun -m plane=4 --distribution=*:cyclic -n {ranks}",
            "env OMP_PLACES=cores(4) mpiexec.hydra -perhost 4 -n {ranks}",
            "orterun -x OMP_NUM_THREADS -n {ranks}",
        ):
            with self.subTest(spec=spec):
                self.assertEqual(run_tests.public_launcher_spec(spec), spec)

    def test_known_launchers_are_named(self):
        for spec, name in (
            ("/opt/x/bin/mpiexec.hydra -n {ranks}", "mpiexec.hydra"),
            ("aprun -n {ranks}", "aprun"),
            ("jsrun -n {ranks}", "jsrun"),
        ):
            with self.subTest(spec=spec):
                self.assertEqual(run_tests.launcher_name(spec), name)

    def test_a_wrapper_script_is_not_named_in_the_record(self):
        # Its file name can be a user's.
        os.environ["GS_LAUNCHER"] = "/home/alice/alice_wrap.sh -n {ranks}"
        _, result = self.run_it("--tool", "insitu", "--launcher", "auto")
        self.assertEqual(result["launcher"], "other")
        self.assertEqual(result["launcher_spec"], "<...> -n {ranks}")
        self.assertNotIn("alice", json.dumps(result["launcher"]))

    def test_a_launcher_named_by_its_directory_is_the_one_used(self):
        # Found in $MPI_EXEC_PATH and then run as a bare "mpiexec", it was
        # another one on PATH, or none.
        there = os.path.join(self.root, "my {mpi}")
        os.makedirs(there)
        for name in ("mpiexec", "srun"):
            path = os.path.join(there, name)
            with open(path, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(path, 0o755)
        import shlex

        os.environ["MPI_EXEC_PATH"] = os.environ["SRUN_PATH"] = there
        for asked in ("auto", "mpiexec"):
            spec = run_tests.resolve_insitu_launcher(asked)
            # As gs_vignette.py reads it.
            self.assertEqual(
                shlex.split(spec.format(ranks=2)),
                [os.path.join(there, "mpiexec"), "-n", "2"],
            )
        spec = run_tests.resolve_insitu_launcher("srun")
        self.assertEqual(
            shlex.split(spec.format(ranks=2))[0], os.path.join(there, "srun")
        )
        # Without it the bare name is kept: the MODULES.sh of the build may
        # bring its own MPI, whose launcher must win.
        del os.environ["MPI_EXEC_PATH"]
        self.assertEqual(run_tests.resolve_insitu_launcher("mpiexec"), "mpiexec")

    def test_mpirun_spreads_the_ranks_over_the_nodes_asked_for(self):
        # As for ParaView: Open MPI fills the first node otherwise, and the
        # record would call it a two-node run.
        for ranks, per_node in (("8", "4"), ("5", "3")):
            _, env, _ = run_tests.build_insitu_command(
                self.vignette,
                self.parsed("--launcher", "mpirun", "--nodes", "2", "--ranks", ranks),
            )
            self.assertEqual(
                env["GS_LAUNCHER"],
                "mpirun -n {ranks} --map-by ppr:" + per_node + ":node",
            )

    def test_threads_are_not_bound_to_one_core(self):
        # Open MPI binds each rank to a core or two, which its threads would
        # then share.
        self.assertEqual(
            run_tests.resolve_insitu_launcher("mpiexec", threads=8),
            "mpiexec -n {ranks} --bind-to none",
        )
        self.assertEqual(
            run_tests.resolve_insitu_launcher("mpiexec", threads=1), "mpiexec"
        )

    def test_a_run_without_its_timing_csv_fails(self):
        os.environ["FAKE_NO_CSV"] = "1"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        self.assertIn("no timing CSV", result["error"])

    def test_the_verdict_gets_this_python_and_no_metrics(self):
        _, env, _ = run_tests.build_insitu_command(
            self.vignette, self.parsed("--launcher", "mpiexec", "--no-metrics")
        )
        self.assertEqual(env["GS_PYTHON"], sys.executable)
        self.assertEqual(env["VV_NO_METRICS"], "1")
        os.environ["GS_PYTHON"] = "/usr/bin/python3"
        _, env, _ = run_tests.build_insitu_command(
            self.vignette, self.parsed("--launcher", "mpiexec")
        )
        self.assertEqual(env["GS_PYTHON"], "/usr/bin/python3")
        self.assertNotIn("VV_NO_METRICS", env)

    def test_the_baseline_assertion_name_is_the_validators(self):
        source = os.path.join(
            os.path.dirname(HERE), "In_Situ_Vignettes", "common", "gs_vignette.py"
        )
        with open(source) as fh:
            self.assertIn(
                '"{0}' + run_tests.BASELINE_ASSERTION + '".format(label)', fh.read()
            )

    def test_the_build_records_name_is_the_launchers(self):
        source = os.path.join(
            os.path.dirname(HERE), "In_Situ_Vignettes", "common", "gs_vignette.py"
        )
        with open(source) as fh:
            self.assertIn(
                '\nBUILD_RECORD = "{0}"\n'.format(run_tests.GS_BUILD_FILE), fh.read()
            )


if __name__ == "__main__":
    unittest.main()
