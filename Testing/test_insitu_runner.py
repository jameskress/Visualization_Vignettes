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
import stat
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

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
    mkdir -p "$run"
    [ -n "${FAKE_NO_BUILD:-}" ] || cat > "$run/gs_build.json" <<JSON
{"commit": "abc123", "describe": "v1-2-gabc123", "dirty": false,
 "install": "/sw/gs/$v/bin", "provenance": "/sw/gs/build-provenance.json",
 "modules": ["PrgEnv-gnu", "paraview/6.2.1"], "spec_hash": "h$v"}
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
{"vignette": "gs99_demo", "status": "$STATUS", "message": "",
 "assertions": [
   {"name": "ascent: final image matches", "passed": true, "detail": ""},
   {"name": "catalyst: final image matches", "passed": ${FAKE_CATALYST:-true},
    "detail": ""},
   {"name": "catalyst: step log complete", "passed": true, "detail": ""}]}
JSON
  printf '%s\n' "variant,ranks,sim_s_per_step,vis_s_per_step,vis_first_step_s,bytes_written" \
    "ascent,$r,0.5,0.25,1.5,1000" "catalyst,$r,0.5,,,2000" \
    > "$OUT/np$r/gs99_demo_insitu_timing.csv"
done
exit "${FAKE_EXIT:-0}"
"""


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
        for name in ("FAKE_STATUS", "FAKE_EXIT", "FAKE_CATALYST", "FAKE_NO_BUILD"):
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
        self.assertEqual(ascent["build_tree"], "/sw/gs/ascent/bin")

    def test_without_gs_build_json_the_build_fields_are_null(self):
        os.environ["FAKE_NO_BUILD"] = "1"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 0)
        ascent = {e["variant"]: e for e in result["insitu"]}["ascent"]
        for key in ("build_commit", "build_modules", "build_tree"):
            self.assertIsNone(ascent[key])

    def test_image_verdict_is_every_assertion_of_the_variant(self):
        os.environ["FAKE_CATALYST"] = "false"
        os.environ["FAKE_STATUS"] = "failed"
        code, result = self.run_it("--tool", "insitu")
        self.assertEqual(code, 1)
        by_variant = {e["variant"]: e for e in result["insitu"]}
        self.assertTrue(by_variant["ascent"]["image_verdict"])
        self.assertFalse(by_variant["catalyst"]["image_verdict"])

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
        cmd, env = run_tests.build_insitu_command(
            self.vignette,
            run_tests.build_parser().parse_args(
                [
                    self.vignette,
                    "--tool",
                    "insitu",
                    "--ranks",
                    "4",
                    "--launcher",
                    "srun",
                ]
            ),
        )
        self.assertEqual(cmd, ["bash", os.path.join(self.vignette, "run_local.sh")])
        self.assertEqual(env["RANKS"], "4")
        self.assertEqual(env["GS_LAUNCHER"], "srun")
        self.assertEqual(env["GS_OUTPUT"], os.path.join(self.vignette, "output"))


if __name__ == "__main__":
    unittest.main()
