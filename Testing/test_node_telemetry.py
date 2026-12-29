#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_node_telemetry.py -- the schema-8 node telemetry and platform fields
#
#   python3 -m unittest -v Testing/test_node_telemetry.py
#
# Fake /proc, /sys and pm_counters trees, so it runs on any runner.
#
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import node_telemetry  # noqa: E402


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
    os.chmod(path, mode)


class FakeProc(object):
    def __init__(self, root):
        self.root = root

    def add(self, pid, hwm_kb, step=None, slurm_step=None):
        base = os.path.join(self.root, str(pid))
        env = "PATH=/bin\0" + ("VV_SLURM_STEP_NAME=%s\0" % step if step else "")
        if slurm_step is not None:
            env += "SLURM_STEP_ID=%s\0" % slurm_step
        write(os.path.join(base, "environ"), env)
        write(
            os.path.join(base, "status"),
            "Name:\tx\nVmHWM:\t%d kB\nVmRSS:\t1 kB\n" % hwm_kb,
        )


class StepHighWaterMark(unittest.TestCase):
    def test_only_the_steps_processes_are_summed(self):
        with tempfile.TemporaryDirectory() as root:
            proc = FakeProc(root)
            proc.add(10, 1000, "vv-a")
            proc.add(11, 2000, "vv-a")
            proc.add(12, 4000, "vv-b")
            proc.add(13, 8000)
            write(os.path.join(root, "self", "status"), "")
            found = node_telemetry.step_hwm_kb("vv-a", proc=root)
            self.assertEqual(found, {10: 1000, 11: 2000})

    def test_a_name_that_is_a_prefix_does_not_match(self):
        with tempfile.TemporaryDirectory() as root:
            FakeProc(root).add(10, 1000, "vv-abc")
            self.assertEqual(node_telemetry.step_hwm_kb("vv-ab", proc=root), {})

    def test_the_cache_forgets_exited_processes(self):
        with tempfile.TemporaryDirectory() as root:
            proc = FakeProc(root)
            proc.add(10, 1000, "vv-a")
            cache = {}
            node_telemetry.step_hwm_kb("vv-a", proc=root, cache=cache)
            self.assertIn(10, cache)
            os.rename(os.path.join(root, "10"), os.path.join(root, "x10"))
            node_telemetry.step_hwm_kb("vv-a", proc=root, cache=cache)
            self.assertNotIn(10, cache)


class LateStartingRanks(unittest.TestCase):
    """#279: slurmstepd forks each rank as root, then sets its user and execs
    it with the step's environment. A scan that saw the pid before then
    cached it as not ours for good, and the step was never found (the
    gh200 ex07 run of 10 Dec 2026)."""

    @unittest.skipUnless(os.path.isdir("/proc/self"), "reads the real /proc")
    def test_a_process_seen_before_it_execs_is_found_after(self):
        import subprocess

        env = dict(os.environ)
        env.pop("VV_SLURM_STEP_NAME", None)
        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import os, sys, time; time.sleep(0.4); "
                "e = dict(os.environ, VV_SLURM_STEP_NAME='vv-late', SLURM_STEP_ID='7'); "
                "os.execve('/bin/sleep', ['sleep', '5'], e)",
            ],
            env=env,
        )
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        # The first scan already sees the rank: the launcher starts before the
        # telemetry does, so on a busy node this order is real.
        cache, groups = {}, {}
        self.assertEqual(node_telemetry.step_hwm_kb("vv-late", cache=cache), {})
        found = {}
        for _ in range(40):
            time.sleep(0.05)
            found = node_telemetry.step_hwm_kb("vv-late", cache=cache, groups=groups)
            if found:
                break
        self.assertIn(child.pid, found)
        self.assertEqual(groups[child.pid], "7")

    def test_a_process_that_becomes_ours_is_found(self):
        with tempfile.TemporaryDirectory() as root:
            FakeProc(root).add(10, 1000, "vv-a")
            cache = {}
            # Still root's when first seen (slurmstepd before setuid).
            other = os.getuid() + 1
            self.assertEqual(
                node_telemetry.step_hwm_kb("vv-a", proc=root, uid=other, cache=cache),
                {},
            )
            found = node_telemetry.step_hwm_kb("vv-a", proc=root, cache=cache)
            self.assertEqual(found, {10: 1000})

    def test_an_old_process_that_is_not_ours_is_not_read_again(self):
        with tempfile.TemporaryDirectory() as root:
            proc = FakeProc(root)
            proc.add(10, 1000)
            cache = {}
            clock = [100.0]
            with mock.patch.object(node_telemetry.time, "monotonic", lambda: clock[0]):
                node_telemetry.step_hwm_kb("vv-a", proc=root, cache=cache)
                clock[0] += node_telemetry.RECHECK_S + 0.1
                with mock.patch(
                    "builtins.open", side_effect=AssertionError("read again")
                ):
                    # Only os.stat and listdir: no file of pid 10 is opened.
                    self.assertEqual(
                        node_telemetry.step_hwm_kb("vv-a", proc=root, cache=cache), {}
                    )


class MissedStep(unittest.TestCase):
    """#279: a run whose srun step the poller missed records no "whole tool
    tree" figure (it held only the harness's processes) and says so."""

    MB = 1024 * 1024
    # The gh200 ex07 run of 10 Dec 2026, as run_tests.py saw it.
    MISSED = {
        "ranks_outside_tree": True,
        "srun_steps_expected": 1,
        "step_pss_samples": 25,
        "step_hwm_samples": 25,
        "tool_tree_pss_peak_bytes": 19 * 1024 * 1024,
    }

    def test_the_rule(self):
        import drift

        self.assertIs(drift.steps_all_sampled(self.MISSED), False)
        self.assertIs(
            drift.steps_all_sampled({"srun_steps_expected": 1, "step_pss_steps": 1}),
            True,
        )
        # A VisIt engine seen without a full PSS sample is a missed step too.
        self.assertIs(
            drift.steps_all_sampled(
                {"srun_steps_expected": 1, "step_pss_steps": 1, "step_hwm_steps": 2}
            ),
            False,
        )
        # No srun step (pvbatch on Ibex, VisIt's ex11): nothing to miss.
        self.assertIsNone(drift.steps_all_sampled({"step_pss_samples": 20}))

    def test_a_missed_step_records_no_tree_figure(self):
        import metrics

        fields = metrics.node_telemetry_fields(dict(self.MISSED))
        self.assertTrue(fields["step_pss_missed"])
        self.assertNotIn("tool_tree_pss_peak_mb", fields)

    def test_a_sampled_step_and_a_run_without_srun_keep_it(self):
        import metrics

        hit = dict(self.MISSED, step_pss_steps=1, step_hwm_steps=1)
        local = {"step_pss_samples": 20, "tool_tree_pss_peak_bytes": 350 * self.MB}
        for run_result in (hit, local):
            fields = metrics.node_telemetry_fields(run_result)
            self.assertNotIn("step_pss_missed", fields)
            self.assertIn("tool_tree_pss_peak_mb", fields)

    def test_the_dashboard_leaves_out_a_recorded_miss(self):
        import dashboard

        def rec(tree, **extra):
            return dict(
                {
                    "metrics_schema": 9,
                    "srun_steps_expected": 1,
                    "step_hwm_samples": 25,
                    "memory_usage_mb": 450.0,
                    "tool_tree_pss_peak_mb": tree,
                },
                **extra
            )

        rows = [
            ("2026-12-10T09:56:00", rec(503.6, step_pss_steps=1, step_hwm_steps=1)),
            # Recorded before the fix: no step_pss_missed, no step counts.
            ("2026-12-10T10:15:00", rec(18.9)),
            ("2026-12-10T10:34:00", rec(517.0, step_pss_steps=1, step_hwm_steps=1)),
        ]
        tree = [
            value
            for _, _, value, _ in dashboard.comparable_rows(
                rows, "tool_tree_pss_peak_mb"
            )
        ]
        self.assertEqual(tree, [503.6, 517.0])
        memory = dashboard.comparable_rows(rows, "memory_usage_mb")
        self.assertEqual(len(memory), 3)
        # The reader is told why a run is missing from the chart.
        self.assertTrue(
            dashboard.left_out(rows, "tool_tree_pss_peak_mb").startswith(
                "1 run left out"
            )
        )
        self.assertEqual(dashboard.left_out(rows, "memory_usage_mb"), "")
        # A miss recorded since #279 has no figure at all, and still counts.
        rows.append(
            (
                "2026-12-15T10:00:00",
                {
                    "metrics_schema": 9,
                    # Its step count was unknown, so the record has none.
                    "step_pss_missed": True,
                    "memory_usage_mb": 450.0,
                },
            )
        )
        self.assertTrue(
            dashboard.left_out(rows, "tool_tree_pss_peak_mb").startswith(
                "2 runs left out"
            )
        )
        self.assertIn(".chart-box .sub{", dashboard.CSS)  # the card's note is styled
        style = dashboard.VersionStyle({"6.2.1"})
        card = dashboard.render_vignette_card("ParaView", "ex07_x", rows, style, [])
        why = (
            "2 runs left out, because the memory sampler may not have seen every "
            "MPI rank that srun (Slurm's launcher) started"
        )
        self.assertIn(dashboard.esc(why), card)
        # Every run missed: there is no chart to carry the note, and the
        # reader is still told (CodeRabbit on #284).
        missed = [r for r in rows if dashboard.drift.step_missed(r[1])]
        for metrics_kept in ({"memory_usage_mb": 450.0}, {}):
            only = [
                (ts, dict({"step_pss_missed": True}, **metrics_kept))
                for ts, _ in missed
            ]
            card = dashboard.render_vignette_card("ParaView", "ex07_x", only, style, [])
            self.assertIn("No chart of Peak memory, whole tool tree", card)
            self.assertEqual(card.count(dashboard.esc(why)), 1)
        # The others are too small for a chart: the same (CodeRabbit).
        small = dict(memory_usage_mb=450.0, tool_tree_pss_peak_mb=0.4)
        for kept in (small, dict(tool_tree_pss_peak_mb=0.4)):
            # `only` is now the misses without any figure: in the second round
            # the card has no chart at all.
            some = only + [("2026-12-16T10:00:00", dict(kept, metrics_schema=9))]
            card = dashboard.render_vignette_card("ParaView", "ex07_x", some, style, [])
            self.assertIn("(every other value is under 1 MB): 2 runs left out", card)
            self.assertEqual(card.count("whole tool tree"), 1)
            self.assertEqual("grid-charts" in card, "memory_usage_mb" in kept)

    def test_a_run_whose_step_count_is_unknown_is_a_miss(self):
        # VisIt off a workstation that left no results JSON: nobody said how
        # many engines it started, so none can be shown to be covered.
        import metrics

        unknown = dict(self.MISSED, step_pss_steps=1, step_hwm_steps=1)
        del unknown["srun_steps_expected"]
        fields = metrics.node_telemetry_fields(unknown)
        self.assertTrue(fields["step_pss_missed"])
        self.assertNotIn("tool_tree_pss_peak_mb", fields)

    def test_an_older_record_of_unknown_step_count_says_it_by_its_scope(self):
        # Recorded before step_pss_missed existed: the scope still says that
        # srun started the ranks (independent review of #284).
        import dashboard
        import drift
        import metrics

        unknown = dict(self.MISSED)
        del unknown["srun_steps_expected"]
        record = metrics.gather_metrics("ex07_x", 0.0, 2.0, unknown)
        self.assertEqual(record["cpu_measurement_scope"], metrics.SRUN_SCOPE)
        del record["step_pss_missed"]
        record["tool_tree_pss_peak_mb"] = 18.9
        self.assertTrue(drift.step_missed(record))
        rows = [("2026-12-10T10:15:00", record)]
        self.assertEqual(dashboard.comparable_rows(rows, "tool_tree_pss_peak_mb"), [])
        # The same record of a run without srun keeps its figure.
        local = dict(record, cpu_measurement_scope="child-tree-sampled")
        self.assertFalse(drift.step_missed(local))
        # Slurm's accounting can fail for a run whose steps were all sampled.
        sampled = dict(
            record, srun_steps_expected=1, step_pss_steps=1, step_hwm_steps=1
        )
        self.assertFalse(drift.step_missed(sampled))

    def test_a_run_on_several_nodes_is_a_miss(self):
        # Independent review of #284: the poller reads this node's processes
        # only. It found the step, so a tree without the other node's ranks
        # was recorded as the whole.
        import metrics

        hit = dict(self.MISSED, step_pss_steps=1, step_hwm_steps=1)
        for nodes, missed in ((1, False), (2, True)):
            with self.subTest(nodes=nodes):
                fields = metrics.node_telemetry_fields(dict(hit, job_nodes=nodes))
                self.assertEqual("step_pss_missed" in fields, missed)
                self.assertEqual("tool_tree_pss_peak_mb" not in fields, missed)
        # Without srun there is no step to miss.
        local = {"step_hwm_samples": 20, "step_pss_samples": 20, "job_nodes": 2}
        self.assertNotIn("step_pss_missed", metrics.node_telemetry_fields(local))

    def test_an_in_situ_run_under_srun_is_a_miss(self):
        # gs01 on Shaheen, 29 Dec 2026: 2 steps sampled, but its run_local.sh
        # does not say how many it started. The ranks' own peak stays.
        import metrics

        run_result = {
            "ranks_outside_tree": True,
            "job_nodes": 1,
            "step_hwm_samples": 313,
            "step_pss_samples": 293,
            "step_hwm_steps": 2,
            "step_pss_steps": 2,
            "step_pss_peak_bytes": 1094 * self.MB,
            "tool_tree_pss_peak_bytes": 1100 * self.MB,
        }
        fields = metrics.node_telemetry_fields(run_result)
        self.assertTrue(fields["step_pss_missed"])
        self.assertEqual(fields["step_pss_peak_mb"], 1094)
        self.assertNotIn("tool_tree_pss_peak_mb", fields)

    def test_a_run_without_the_telemetry_missed_nothing(self):
        # VV_NO_NODE_TELEMETRY=1: no sampler ran.
        import drift
        import metrics

        off = {"ranks_outside_tree": True, "srun_steps_expected": 1}
        self.assertNotIn("step_pss_missed", metrics.node_telemetry_fields(off))
        self.assertFalse(drift.step_missed({"srun_steps_expected": 1}))

    def test_a_miss_leaves_only_the_tree_figure_out(self):
        import metrics

        fields = metrics.node_telemetry_fields(
            dict(
                self.MISSED, step_hwm_steps=2, step_pss_steps=1, step_hwm_bytes=2**20
            )
        )
        self.assertEqual(fields["step_hwm_mb"], 1.0)
        self.assertNotIn("tool_tree_pss_peak_mb", fields)


class BeforeTheLaunch(unittest.TestCase):
    def test_processes_there_before_the_launch_are_not_read_again(self):
        # Review of #279: re-reading every process of the node for 2 s
        # tripled a scan's cost on a short vignette.
        with tempfile.TemporaryDirectory() as root:
            FakeProc(root).add(10, 1000)
            cache, before = {}, node_telemetry.process_ids(root)
            self.assertEqual(before, {10})
            node_telemetry.step_hwm_kb("vv-a", proc=root, cache=cache, before=before)
            with mock.patch("builtins.open", side_effect=AssertionError("read again")):
                self.assertEqual(
                    node_telemetry.step_hwm_kb(
                        "vv-a", proc=root, cache=cache, before=before
                    ),
                    {},
                )

    def test_a_number_the_kernel_used_again_is_a_new_process(self):
        # A process there before the launch ends and a rank gets its number:
        # like any new process, it is looked at again until it has exec'd.
        with tempfile.TemporaryDirectory() as root:
            proc = FakeProc(root)
            proc.add(10, 1000)
            cache, before = {}, node_telemetry.process_ids(root)

            def scan():
                return node_telemetry.step_hwm_kb(
                    "vv-a", proc=root, cache=cache, before=before
                )

            self.assertEqual(scan(), {})
            os.rename(os.path.join(root, "10"), os.path.join(root, "gone"))
            self.assertEqual(scan(), {})
            proc.add(10, 1000)  # the rank, before its exec
            self.assertEqual(scan(), {})
            proc.add(10, 1000, "vv-a")
            self.assertEqual(scan(), {10: 1000})

    def test_the_list_reaches_the_scan(self):
        # From run_tests to NodeTelemetry to step_hwm_kb: dropped on the way,
        # every scan would read every process of the node again.
        import run_tests

        given, scanned = [], []

        class Telemetry(node_telemetry.NodeTelemetry):
            def __init__(self, **kwargs):
                given.append(kwargs.get("before"))
                # The runner names a step only inside a Slurm job.
                super().__init__(gpu=False, **dict(kwargs, step_name="vv-a"))

        def scan(*args, **kwargs):
            scanned.append(set(kwargs["before"]))
            return {}

        with tempfile.TemporaryDirectory() as out, mock.patch.object(
            run_tests, "process_ids", return_value={7, 8}
        ), mock.patch.object(run_tests, "NodeTelemetry", Telemetry), mock.patch.object(
            node_telemetry, "step_hwm_kb", scan
        ):
            env = dict(os.environ)
            env.pop("VV_NO_NODE_TELEMETRY", None)
            with mock.patch.dict(os.environ, env, clear=True):
                run_tests._execute(
                    [sys.executable, "-c", "import time; time.sleep(0.3)"],
                    out,
                    env,
                    20,
                )
        self.assertEqual(given, [{7, 8}])
        self.assertTrue(scanned)
        self.assertEqual(scanned[0], {7, 8})

    def test_the_runner_lists_them_before_it_launches(self):
        # The order is the whole point: a list taken after Popen could hold
        # a rank, which would then be read once, too early.
        import run_tests

        order = []

        class Stop(Exception):
            pass

        def launch(*args, **kwargs):
            order.append("launch")
            raise OSError("no such program")

        def pids():
            order.append("list")
            return {1}

        with tempfile.TemporaryDirectory() as out, mock.patch.object(
            run_tests, "process_ids", pids
        ), mock.patch.object(run_tests.subprocess, "Popen", launch), mock.patch.object(
            run_tests, "site_energy_interval", return_value=None
        ):  # inside a Slurm job it asks scontrol first
            run_tests._execute(["no-such-program"], out, dict(os.environ), 5)
        self.assertEqual(order[0], "list")
        self.assertEqual(order.count("list"), 1)
        self.assertIn("launch", order)


class SequentialSteps(unittest.TestCase):
    """CodeRabbit on #140: VisIt's engines run one after another."""

    def test_groups_come_from_the_slurm_step(self):
        with tempfile.TemporaryDirectory() as root:
            proc = FakeProc(root)
            proc.add(10, 300, "vv-a", slurm_step="4294967291")  # the harness
            proc.add(11, 1000, "vv-a", slurm_step="72")  # engine 1, rank 0
            proc.add(12, 1000, "vv-a", slurm_step="72")  # engine 1, rank 1
            proc.add(13, 1500, "vv-a", slurm_step="73")  # engine 2
            groups = {}
            found = node_telemetry.step_hwm_kb("vv-a", proc=root, groups=groups)
            self.assertEqual(len(found), 4)
            self.assertEqual(groups[11], "72")
            # The harness's own step is the tool tree, not a step's ranks.
            sums = node_telemetry.step_sums(found, groups, "4294967291")
            self.assertEqual(sums, {"72": 2000, "73": 1500})

    def test_figures_are_per_step_and_the_tree_is_separate(self):
        telemetry = node_telemetry.NodeTelemetry(step_name="vv-a", gpu=False)
        telemetry._memory_samples = 1
        # pid 11 reused in step 73 is a different process from pid 11 in 72.
        telemetry._hwm = {
            (10, "b"): 300,
            (11, "72"): 1000,
            (12, "72"): 1000,
            (11, "73"): 1500,
        }
        telemetry._step_pss_peak = {"72": 1400, "73": 1200}
        telemetry._tree_pss_peak = 1650
        telemetry._pss_samples = 3
        telemetry._own_step = "b"
        out = telemetry.figures()
        # The engines never ran together: the larger step, never their sum,
        # and the harness's own processes are not in the step figures.
        self.assertEqual(out["step_hwm_bytes"], 2000 * 1024)
        self.assertEqual(out["step_pss_peak_bytes"], 1400 * 1024)
        self.assertEqual(out["tool_tree_pss_peak_bytes"], 1650 * 1024)
        self.assertEqual(out["step_hwm_steps"], 2)
        self.assertEqual(out["step_hwm_processes"], 4)

    def test_pss_is_read_from_smaps_rollup(self):
        with tempfile.TemporaryDirectory() as root:
            write(
                os.path.join(root, "7", "smaps_rollup"),
                "00400000-ff [rollup]\nRss:  900 kB\nPss:  640 kB\n",
            )
            self.assertEqual(node_telemetry.pss_kb(7, proc=root), 640)
            self.assertIsNone(node_telemetry.pss_kb(8, proc=root))

    def test_a_partial_poll_does_not_count(self):
        from unittest import mock

        telemetry = node_telemetry.NodeTelemetry(step_name="vv-a", gpu=False)
        telemetry._own_step = "b"

        def scan(*a, groups=None, **k):
            groups.update({1: "72", 2: "72"})
            return {1: 500, 2: 500}

        import itertools

        # Poll 1: rank 2 unreadable. Poll 2: both read. Later polls: unreadable.
        reads = itertools.chain([400, None, 300, 350], itertools.repeat(None))

        with mock.patch.object(
            node_telemetry, "step_hwm_kb", side_effect=scan
        ), mock.patch.object(
            node_telemetry, "pss_kb", side_effect=lambda pid, proc="/proc": next(reads)
        ):
            telemetry.start()
            time.sleep(0.35)
            telemetry.stop()
        # Only the complete poll (300 + 350) counts, not the partial 400.
        self.assertEqual(telemetry._step_pss_peak, {"72": 650})

    def test_the_pss_poll_paces_itself_on_large_processes(self):
        from unittest import mock

        telemetry = node_telemetry.NodeTelemetry(step_name="vv-a", gpu=False)
        calls = []

        def slow_pss(pid, proc="/proc"):
            calls.append(pid)
            time.sleep(0.05)  # a large process: 50 ms per read
            return 1000

        with mock.patch.object(
            node_telemetry, "step_hwm_kb", side_effect=lambda *a, **k: {1: 500}
        ), mock.patch.object(node_telemetry, "pss_kb", side_effect=slow_pss):
            telemetry.start()
            time.sleep(1.2)
            telemetry.stop()
        # At most 10% of a core: about one 50 ms read per 0.5 s, not ten a
        # second, while the cheap VmHWM poll keeps its 0.1 s period.
        self.assertLessEqual(len(calls), 4)
        self.assertGreaterEqual(telemetry._memory_samples, 6)

    def test_a_new_step_is_polled_at_once_despite_the_pacing(self):
        """A short step that starts between two paced polls of a large run
        still gets its PSS sample, so the run keeps the exact figure."""
        from unittest import mock

        telemetry = node_telemetry.NodeTelemetry(step_name="vv-a", gpu=False)
        telemetry._own_step = "own"
        scans = []

        def scan(*args, **kwargs):
            # By scan number, not by clock: the second step is there for
            # scans 3 and 4 only, well inside the 2 s the pacing then waits.
            scans.append(1)
            groups = kwargs["groups"]
            found = {1: 500}
            groups[1] = "0"
            if len(scans) in (3, 4):
                found[2] = 400
                groups[2] = "1"
            return found

        def slow_pss(pid, proc="/proc"):
            time.sleep(0.2)  # 0.2 s per read: the pacing waits 2 s
            return 1000

        with mock.patch.object(
            node_telemetry, "step_hwm_kb", side_effect=scan
        ), mock.patch.object(node_telemetry, "pss_kb", side_effect=slow_pss):
            telemetry.start()
            deadline = time.time() + 10
            while len(scans) < 6 and time.time() < deadline:
                time.sleep(0.05)
            telemetry.stop()
        figures = telemetry.figures()
        self.assertEqual(figures["step_hwm_steps"], 2)
        self.assertEqual(figures["step_pss_steps"], 2)


class PowerAndGpu(unittest.TestCase):
    def test_pm_power_reads_values_and_the_hotter_cpu(self):
        with tempfile.TemporaryDirectory() as pm:
            write(os.path.join(pm, "power"), "612 W 1700000000 us\n")
            write(os.path.join(pm, "cpu_power"), "410 W 1700000000 us\n")
            write(os.path.join(pm, "cpu0_temp"), "51 C 1700000000 us\n")
            write(os.path.join(pm, "cpu1_temp"), "57 C 1700000000 us\n")
            self.assertEqual(
                node_telemetry.read_pm_power(pm),
                {"node_w": 612.0, "cpu_w": 410.0, "temp_c": 57.0},
            )

    def test_no_pm_counters_is_none(self):
        self.assertIsNone(node_telemetry.read_pm_power("/nonexistent/pm"))

    def test_nvidia_line_with_an_unsupported_field(self):
        self.assertEqual(
            node_telemetry.parse_nvidia_line("0, 2732, 12, [N/A]"),
            (0, 2732.0, 12.0, None),
        )
        self.assertIsNone(node_telemetry.parse_nvidia_line("No devices were found"))

    def test_power_figures_from_a_sampled_run(self):
        with tempfile.TemporaryDirectory() as pm:
            write(os.path.join(pm, "power"), "500 W 1 us\n")
            telemetry = node_telemetry.NodeTelemetry(power=True, gpu=False, pm_dir=pm)
            telemetry.POWER_PERIOD_S = 0.05
            telemetry.start()
            time.sleep(0.2)
            figures = telemetry.stop().figures()
            self.assertEqual(figures["power_peak_node_w"], 500.0)
            self.assertEqual(figures["power_mean_node_w"], 500.0)
            self.assertGreaterEqual(figures["power_samples"], 2)
            self.assertNotIn("gpu_telemetry", figures)
            self.assertNotIn("step_hwm_bytes", figures)

    def test_gpu_energy_integrates_power_over_the_run(self):
        e = node_telemetry.gpu_energy_j
        # Trapezoids between samples: 100 W then 200 W over 1 s is 150 J.
        self.assertAlmostEqual(e([(0.0, 100.0), (1.0, 200.0)]), 150.0)
        # The ends hold the nearest sample: 0.5 s before the first at 100 W,
        # 0.5 s after the last at 200 W.
        self.assertAlmostEqual(e([(1.0, 100.0), (2.0, 200.0)], 0.5, 2.5), 300.0)
        # One sample in a run shorter than the sampling period still counts
        # the whole run.
        self.assertAlmostEqual(e([(0.2, 60.0)], 0.0, 0.7), 42.0)
        # A missing power reading ([N/A]) is skipped; none at all is None.
        self.assertAlmostEqual(e([(0.0, 10.0), (1.0, None), (2.0, 10.0)]), 20.0)
        # A sample timed after the run ended does not stretch the run: 0 to
        # 1 s at 50 W is 50 J, whatever arrives at 1.2 s.
        self.assertAlmostEqual(e([(0.2, 50.0), (1.2, 50.0)], 0.0, 1.0), 50.0)
        self.assertIsNone(e([(0.0, None)]))
        self.assertIsNone(e([]))

    def test_gpu_energy_from_a_sampled_run(self):
        """A fake nvidia-smi at a steady 50 W: energy is 50 W times the run's
        length, per GPU, and gpu_energy_joules sums the GPUs."""
        from unittest import mock

        import metrics

        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "nvidia-smi")
            with open(fake, "w") as fh:
                fh.write(
                    "#!/bin/sh\nwhile true; do echo '0, 10, 5, 50'; "
                    "echo '1, 0, 0, 25'; sleep 0.1; done\n"
                )
            os.chmod(fake, 0o755)
            with mock.patch.object(node_telemetry.shutil, "which", return_value=fake):
                telemetry = node_telemetry.NodeTelemetry(gpu=True).start()
                time.sleep(1.0)
                figures = telemetry.stop().figures()
        length = telemetry._ended - telemetry._began
        gpus = {g["index"]: g for g in figures["gpu_telemetry"]}
        self.assertAlmostEqual(gpus[0]["energy_j"], 50 * length, delta=0.2)
        self.assertAlmostEqual(gpus[1]["energy_j"], 25 * length, delta=0.2)
        fields = metrics.node_telemetry_fields(figures)
        self.assertAlmostEqual(fields["gpu_energy_joules"], 75 * length, delta=0.4)

    def test_gpu_energy_total_needs_every_gpu(self):
        import metrics

        one = {"gpu_telemetry": [{"index": 0, "energy_j": 10.0}, {"index": 1}]}
        self.assertNotIn("gpu_energy_joules", metrics.node_telemetry_fields(one))

    def test_a_second_stop_keeps_the_first_end(self):
        telemetry = node_telemetry.NodeTelemetry(gpu=False).start()
        telemetry.stop()
        ended = telemetry._ended
        time.sleep(0.05)
        telemetry.stop()
        self.assertEqual(telemetry._ended, ended)

    def test_nothing_sampled_records_nothing(self):
        telemetry = node_telemetry.NodeTelemetry(power=False, gpu=False)
        self.assertEqual(telemetry.start().stop().figures(), {})


class Platform(unittest.TestCase):
    def test_platform_fields_from_a_fake_root(self):
        with tempfile.TemporaryDirectory() as root:
            cpu = os.path.join(root, "sys", "devices", "system", "cpu")
            write(
                os.path.join(cpu, "cpu0", "cpufreq", "scaling_driver"), "acpi-cpufreq\n"
            )
            write(os.path.join(cpu, "cpu0", "cpufreq", "cpuinfo_max_freq"), "3710000\n")
            write(os.path.join(cpu, "cpufreq", "boost"), "1\n")
            write(os.path.join(cpu, "smt", "active"), "0\n")
            for n in range(8):
                os.makedirs(
                    os.path.join(root, "sys", "devices", "system", "node", "node%d" % n)
                )
            write(
                os.path.join(
                    root, "sys", "kernel", "mm", "transparent_hugepage", "enabled"
                ),
                "always [madvise] never\n",
            )
            write(
                os.path.join(
                    root,
                    "sys",
                    "kernel",
                    "mm",
                    "hugepages",
                    "hugepages-2048kB",
                    "nr_hugepages",
                ),
                "0\n",
            )
            write(
                os.path.join(root, "proc", "cpuinfo"),
                "processor\t: 0\nmicrocode\t: 0xa101148\n",
            )
            write(
                os.path.join(root, "proc", "cmdline"),
                "root=nfs:secret-host:/img quiet\n",
            )
            out = node_telemetry.host_platform(root)
            self.assertEqual(out["cpu_driver"], "acpi-cpufreq")
            self.assertEqual(out["cpu_max_mhz"], 3710)
            self.assertTrue(out["cpu_boost"])
            self.assertFalse(out["smt_active"])
            self.assertEqual(out["numa_nodes"], 8)
            self.assertEqual(out["thp"], "madvise")
            self.assertEqual(out["hugepages_2m"], 0)
            self.assertEqual(out["cpu_microcode"], "0xa101148")
            # The command line names a host: only a digest is kept.
            self.assertEqual(len(out["kernel_cmdline_digest"]), 12)
            self.assertNotIn("secret-host", repr(out))

    def test_missing_files_are_left_out(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(node_telemetry.host_platform(root), {})


class DashboardSystemSettings(unittest.TestCase):
    def test_schema8_settings_are_system_changes(self):
        """The platform fields node_telemetry records reach the dashboard's
        system-change markers; a setting seen for the first time is not a
        change."""
        import dashboard

        def rec(run, kernel, boost=None):
            info = {"release": kernel}
            if boost is not None:
                info["cpu_boost"] = boost
            return {"run_id": run, "machine_info": info}

        rows = {
            "ex00": [
                ("2026-01-01T00:00:00", rec("a", "5.14")),
                ("2026-02-01T00:00:00", rec("b", "5.14", True)),
                ("2026-03-01T00:00:00", rec("c", "6.4", False)),
                ("2026-04-01T00:00:00", rec("d", "6.4", False)),
            ]
        }
        self.assertEqual(
            dashboard.platform_changes(rows),
            [
                (
                    "2026-03-01T00:00:00",
                    [("kernel", "5.14", "6.4"), ("boost", "on", "off")],
                )
            ],
        )

    def test_a_node_like_one_seen_before_is_not_a_change(self):
        """A shared pool's nodes differ: alternating between two kinds of
        node marks the second kind once, then nothing (ibex-cpu's microcode
        and kernel command line vary by node)."""
        import dashboard

        def rec(run, microcode):
            return {"run_id": run, "machine_info": {"cpu_microcode": microcode}}

        rows = {
            "ex00": [
                ("2026-01-01T00:00:00", rec("a", "0xb002162")),
                ("2026-01-02T00:00:00", rec("b", "0x830104d")),
                ("2026-01-03T00:00:00", rec("c", "0xb002162")),
                ("2026-01-04T00:00:00", rec("d", "0x830104d")),
            ]
        }
        self.assertEqual(
            dashboard.platform_changes(rows),
            [
                (
                    "2026-01-02T00:00:00",
                    [("CPU microcode", "0xb002162", "0x830104d")],
                )
            ],
        )


class NvidiaSmiLifetime(unittest.TestCase):
    def test_an_immediate_stop_still_ends_nvidia_smi(self):
        """stop() right after start() must not leave nvidia-smi polling."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "nvidia-smi")
            with open(fake, "w") as fh:
                fh.write(
                    "#!/bin/sh\nwhile true; do echo '0, 10, 5, 50'; sleep 0.05; done\n"
                )
            os.chmod(fake, 0o755)
            with mock.patch.object(node_telemetry.shutil, "which", return_value=fake):
                telemetry = node_telemetry.NodeTelemetry(gpu=True)
                telemetry.start().stop()
            self.assertIsNotNone(telemetry._smi)
            self.assertIsNotNone(telemetry._smi.poll(), "nvidia-smi still running")
            telemetry.figures()  # no error after an instant stop

    def test_stop_does_not_wait_for_nvidia_smi_to_exit(self):
        """stop() kills nvidia-smi rather than asking it to exit: the real one
        takes about 0.56 s to act on SIGTERM, and that time landed on every
        vignette of a GPU machine. This fake ignores SIGTERM altogether."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "nvidia-smi")
            with open(fake, "w") as fh:
                fh.write(
                    "#!/bin/sh\ntrap '' TERM\n"
                    "while true; do echo '0, 10, 5, 50'; sleep 0.05; done\n"
                )
            os.chmod(fake, 0o755)
            with mock.patch.object(node_telemetry.shutil, "which", return_value=fake):
                telemetry = node_telemetry.NodeTelemetry(gpu=True).start()
                time.sleep(0.2)
                began = time.time()
                telemetry.stop()
                took = time.time() - began
            self.assertLess(took, 1.0)
            self.assertIsNotNone(telemetry._smi.poll(), "nvidia-smi still running")


class ExactPeakAsMemory(unittest.TestCase):
    """metrics.prefer_exact_peak: which runs take their memory from the ranks' PSS."""

    MB = 1024 * 1024

    def run_result(self, **changes):
        result = {
            "ranks_outside_tree": True,
            "job_nodes": 1,
            "step_pss_peak_bytes": 541 * self.MB,
            "step_pss_steps": 1,
            "step_hwm_steps": 1,
            "srun_steps_expected": 1,
            "step_hwm_bytes": 600 * self.MB,
            "succeeded": True,
            "returncode": 0,
            "slurm_steps": [
                {
                    "step": "1.79",
                    "total_mem_bytes": 231 * self.MB,
                    "max_task_mem_bytes": 231 * self.MB,
                    "cpu_seconds": 3.0,
                }
            ],
            "local_tree": {"peak_pss_bytes": 0, "tree_cpu_seconds": 0.1},
        }
        result.update(changes)
        return result

    def gather(self, run_result):
        import metrics

        return metrics.gather_metrics("ex01_pvScreenshot", 0.0, 2.0, run_result)

    def test_single_node_srun_takes_the_exact_peak(self):
        import metrics

        record = self.gather(self.run_result())
        self.assertEqual(record["memory_usage_mb"], 541.0)
        self.assertEqual(record["memory_measurement_scope"], metrics.STEP_PSS_SCOPE)
        self.assertEqual(record["slurm_memory_mb"], 231.0)
        self.assertEqual(record["slurm_memory_scope"], metrics.SLURM_SCOPE)
        # The ranks alone, the processes the new figure covers.
        self.assertEqual(record["slurm_step_memory_mb"], 231.0)
        self.assertEqual(record["step_hwm_mb"], 600.0)  # the upper bound

    def test_an_unsampled_step_still_gets_the_exact_peak(self):
        import metrics

        steps = [{"step": "1.0", "total_mem_bytes": 0, "cpu_seconds": 1.0}]
        record = self.gather(self.run_result(slurm_steps=steps))
        self.assertEqual(record["memory_usage_mb"], 541.0)
        self.assertEqual(record["memory_measurement_scope"], metrics.STEP_PSS_SCOPE)
        self.assertNotIn("slurm_memory_mb", record)
        self.assertNotIn("slurm_step_memory_mb", record)
        record = self.gather(self.run_result(slurm_steps=[]))
        self.assertEqual(record["memory_usage_mb"], 541.0)

    def test_other_runs_keep_their_figure(self):
        import metrics

        for changes in (
            {"job_nodes": 2},  # ranks on nodes the poller cannot read
            {"job_nodes": None},  # not under Slurm
            {"step_pss_peak_bytes": None},  # nothing sampled
        ):
            record = self.gather(self.run_result(**changes))
            self.assertEqual(record["memory_usage_mb"], 231.0, changes)
            self.assertEqual(
                record["memory_measurement_scope"], metrics.SLURM_SCOPE, changes
            )
            self.assertNotIn("slurm_memory_mb", record)
        # A local tree keeps PSS, which counts shared pages once.
        local = {
            "peak_pss_mb": 300.0,
            "step_pss_peak_bytes": 541 * self.MB,
            "job_nodes": 1,
        }
        record = self.gather(local)
        self.assertEqual(record["memory_usage_mb"], 300.0)
        self.assertEqual(record["memory_measurement_scope"], metrics.PSS_SCOPE)

    def test_a_step_without_a_pss_sample_keeps_slurms_figure(self):
        import metrics

        # Two engine steps seen, only one with a complete PSS sample.
        record = self.gather(self.run_result(step_pss_steps=1, step_hwm_steps=2))
        self.assertEqual(record["memory_measurement_scope"], metrics.SLURM_SCOPE)
        self.assertEqual(record["memory_usage_mb"], 231.0)

    def test_a_step_neither_scan_saw_keeps_slurms_figure(self):
        import metrics

        # The vignette started two engine steps; one began and ended between
        # two scans, so both counts say one.
        record = self.gather(
            self.run_result(step_pss_steps=1, step_hwm_steps=1, srun_steps_expected=2)
        )
        self.assertEqual(record["memory_measurement_scope"], metrics.SLURM_SCOPE)
        # The number of steps started unknown (no results JSON): Slurm's.
        record = self.gather(self.run_result(srun_steps_expected=None))
        self.assertEqual(record["memory_measurement_scope"], metrics.SLURM_SCOPE)
        # Every step the vignette started was sampled: the exact figure.
        record = self.gather(
            self.run_result(step_pss_steps=2, step_hwm_steps=2, srun_steps_expected=2)
        )
        self.assertEqual(record["memory_measurement_scope"], metrics.STEP_PSS_SCOPE)

    def test_the_slurm_figure_has_its_own_scope(self):
        import drift

        self.assertEqual(drift.scope_of("slurm_memory_mb"), "slurm_memory_scope")
        self.assertEqual(drift.scope_of("step_hwm_mb"), None)


class PmEnergyGuard(unittest.TestCase):
    """run_tests.pm_energy: readings that cannot be right are not recorded."""

    def reading(self, node, cpu, memory):
        return {
            "node_joules": node,
            "cpu_joules": cpu,
            "memory_joules": memory,
            "generation": 7,
        }

    def test_a_normal_reading(self):
        import run_tests

        used = run_tests.pm_energy(self.reading(0, 0, 0), self.reading(600, 300, 170))
        self.assertEqual(
            used, {"node_joules": 600, "cpu_joules": 300, "memory_joules": 170}
        )

    def test_unchanged_counters_are_no_reading(self):
        import run_tests

        self.assertIsNone(
            run_tests.pm_energy(self.reading(5, 5, 5), self.reading(5, 5, 5))
        )

    def test_a_stale_node_counter_is_no_reading(self):
        import run_tests

        self.assertIsNone(
            run_tests.pm_energy(self.reading(5, 5, 5), self.reading(5, 5, 9))
        )

    def test_parts_a_little_past_the_node_are_kept(self):
        import run_tests

        # Read a few milliseconds apart on a short run: within 2% or 5 J.
        used = run_tests.pm_energy(self.reading(0, 0, 0), self.reading(586, 420, 170))
        self.assertEqual(used["cpu_joules"], 420)

    def test_a_part_larger_than_the_node_drops_the_split(self):
        import metrics
        import run_tests

        # Shaheen, 24 Nov: CPU 206003 J against 5935 J for the node.
        used = run_tests.pm_energy(
            self.reading(0, 0, 0), self.reading(5935, 206003, 1785)
        )
        self.assertEqual(used["node_joules"], 5935)
        self.assertIsNone(used["cpu_joules"])
        self.assertIsNone(used["memory_joules"])
        fields = metrics.node_telemetry_fields(
            {"ranks_outside_tree": True, "pm_energy": used}
        )
        self.assertEqual(fields["energy_pm_node_joules"], 5935.0)
        self.assertNotIn("energy_cpu_joules", fields)


class Rapl(unittest.TestCase):
    """RAPL CPU energy: packages and DRAM only, wrap-safe, silent when unreadable."""

    def zone(self, root, name, kind, uj, wrap=1000, readable=True):
        path = os.path.join(root, name)
        os.makedirs(path)
        write(os.path.join(path, "name"), kind + "\n")
        write(os.path.join(path, "max_energy_range_uj"), "{0}\n".format(wrap))
        write(os.path.join(path, "energy_uj"), "{0}\n".format(uj))
        if not readable:
            os.chmod(os.path.join(path, "energy_uj"), 0)
        return path

    def test_only_readable_package_and_dram_zones(self):
        with tempfile.TemporaryDirectory() as root:
            self.zone(root, "intel-rapl:0", "package-0", 5)
            self.zone(root, "intel-rapl:0:0", "core", 5)
            self.zone(root, "intel-rapl:0:1", "dram", 5)
            self.zone(root, "intel-rapl:1", "package-1", 5, readable=os.getuid() == 0)
            zones = node_telemetry.rapl_zones(root)
            kinds = sorted(k for k, _ in zones.values())
            if os.getuid() != 0:
                self.assertEqual(kinds, ["dram", "package"])
            self.assertNotIn(os.path.join(root, "intel-rapl:0:0"), zones)

    def test_no_powercap_records_nothing(self):
        telemetry = node_telemetry.NodeTelemetry(
            gpu=False, rapl=True, powercap_dir="/nonexistent"
        )
        self.assertEqual(telemetry.start().stop().figures(), {})

    def test_a_wrap_is_counted_once(self):
        self.assertEqual(node_telemetry.rapl_delta(900, 100, 1000), 200)
        self.assertEqual(node_telemetry.rapl_delta(100, 900, 1000), 800)

    def test_energy_across_a_wrap(self):
        """A counter that wraps at 65532.6 J (the workstation's), read at
        65000 J and then at 500 J: 1032.6 J used, not a negative number."""
        wrap = 65532610987
        with tempfile.TemporaryDirectory() as root:
            zone = self.zone(root, "intel-rapl:0", "package-0", 65000000000, wrap)
            telemetry = node_telemetry.NodeTelemetry(
                gpu=False, rapl=True, powercap_dir=root
            ).start()
            write(os.path.join(zone, "energy_uj"), "500000000\n")
            figures = telemetry.stop().figures()
        self.assertEqual(figures["rapl_package_joules"], 1032.6)
        self.assertEqual(figures["rapl_samples"], 2)

    def test_which_runs_get_rapl(self):
        import run_tests

        f = run_tests.rapl_is_the_runs
        self.assertTrue(f(False, {}))  # outside Slurm: the user's own machine
        one = {"SLURM_JOB_ID": "1", "SLURM_JOB_NUM_NODES": "1"}
        self.assertTrue(f(True, one))  # owns its one node
        self.assertFalse(f(False, one))  # a shared node
        two = {"SLURM_JOB_ID": "1", "SLURM_JOB_NUM_NODES": "2"}
        self.assertFalse(f(True, two))  # RAPL would see one node of two

    def test_one_stalled_package_of_two_drops_the_package_figure(self):
        with tempfile.TemporaryDirectory() as root:
            moving = self.zone(root, "intel-rapl:0", "package-0", 1000000, 10**12)
            self.zone(root, "intel-rapl:1", "package-1", 1000000, 10**12)
            telemetry = node_telemetry.NodeTelemetry(
                gpu=False, rapl=True, powercap_dir=root
            ).start()
            write(os.path.join(moving, "energy_uj"), "9000000\n")
            figures = telemetry.stop().figures()
        self.assertNotIn("rapl_package_joules", figures)

    def test_a_counter_that_did_not_move_records_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            self.zone(root, "intel-rapl:0", "package-0", 5000000)
            telemetry = node_telemetry.NodeTelemetry(
                gpu=False, rapl=True, powercap_dir=root
            ).start()
            figures = telemetry.stop().figures()
        self.assertEqual(figures, {})

    def hwmon(self, root, name, sensors):
        path = os.path.join(root, name)
        os.makedirs(path)
        write(os.path.join(path, "name"), "amd_energy\n")
        for i, (label, uj) in enumerate(sensors, start=1):
            write(os.path.join(path, "energy{0}_label".format(i)), label + "\n")
            write(os.path.join(path, "energy{0}_input".format(i)), "{0}\n".format(uj))
        return path

    def test_amd_energy_sockets_only(self):
        """Shaheen ppn (24 Nov): amd_energy gives Esocket* and per-core
        counters; only the sockets count, as package energy."""
        with tempfile.TemporaryDirectory() as root:
            self.hwmon(
                root, "hwmon3", [("Ecore000", 5), ("Esocket0", 7), ("Esocket1", 9)]
            )
            zones = node_telemetry.amd_energy_zones(root)
            labels = sorted(os.path.basename(z) for z in zones)
            self.assertEqual(labels, ["energy2_input", "energy3_input"])
            self.assertEqual({k for k, _ in zones.values()}, {"package"})

    def test_powercap_wins_over_amd_energy(self):
        with tempfile.TemporaryDirectory() as caps, tempfile.TemporaryDirectory() as mons:
            self.zone(caps, "intel-rapl:0", "package-0", 5)
            self.hwmon(mons, "hwmon3", [("Esocket0", 7)])
            zones, source = node_telemetry.cpu_energy_zones(caps, mons)
            self.assertEqual(source, "powercap")
            self.assertEqual(len(zones), 1)
            _, source = node_telemetry.cpu_energy_zones("/nonexistent", mons)
            self.assertEqual(source, "amd_energy")

    def test_two_sockets_are_summed(self):
        with tempfile.TemporaryDirectory() as mons:
            path = self.hwmon(
                mons, "hwmon3", [("Esocket0", 1000000), ("Esocket1", 2000000)]
            )
            telemetry = node_telemetry.NodeTelemetry(
                gpu=False, rapl=True, powercap_dir="/nonexistent", hwmon_dir=mons
            ).start()
            write(os.path.join(path, "energy1_input"), "3000000\n")
            write(os.path.join(path, "energy2_input"), "5000000\n")
            figures = telemetry.stop().figures()
        self.assertEqual(figures["rapl_package_joules"], 5.0)  # 2 J + 3 J
        self.assertEqual(figures["rapl_source"], "amd_energy")

    def test_the_counter_source_is_a_scope(self):
        import drift

        self.assertEqual(drift.scope_of("rapl_package_joules"), "rapl_source")

    def test_the_site_energy_interval_is_kept(self):
        import run_tests

        shaheen = "JobAcctGatherFrequency  = task=600,energy=600\n"
        ibex = "JobAcctGatherFrequency  = task=30,network=30,energy=30\n"
        none = "JobAcctGatherFrequency  = 30\n"
        self.assertEqual(run_tests.site_energy_interval(shaheen), 600)
        self.assertEqual(run_tests.site_energy_interval(ibex), 30)
        self.assertIsNone(run_tests.site_energy_interval(none))
        self.assertIsNone(run_tests.site_energy_interval(""))


if __name__ == "__main__":
    unittest.main()
