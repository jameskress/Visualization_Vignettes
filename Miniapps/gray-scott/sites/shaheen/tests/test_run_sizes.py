#!/usr/bin/env python3
"""Tests for the generator's disk sizing (generate_experiments.py, #198).

The Paper 2 sweep's feeder reserved disk per run from a table of name
patterns (20 TiB for every hero data run). The hero3072 in transit ADIOS2
data runs need 24 TiB (three 8192^3 steps of u and v) beside the 8.1 TiB
8192^3 checkpoint in a 31 TiB quota, so they could never fit, and both died
at the quota after 21.85 TB (investigations/fullscale-failures-investigation-
2026-11-29.md, section 3). The generator now sizes every run from its
settings; these tests pin the estimator to what the sweep's runs actually
wrote (their data_output.json records, 22-29 Nov 2026), and the manifest and
the --quota-tib/--quota-files refusal to the generated jobs.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_run_sizes.py
"""
import csv
import glob
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SHAHEEN = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(SHAHEEN, "..", "..", "..", ".."))
GENERATOR = os.path.join(SHAHEEN, "2026-WOIV-scripts", "generate_experiments.py")
ORCHESTRATE = os.path.join(os.path.dirname(GENERATOR), "orchestrate.py")
TIB = 1024**4
HERO = "paper2_transit_hero3072_N3072_adios_data"


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_experiments", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def init(nodes, grid, steps):
    return {
        "id": f"init_N{nodes:04d}_L{grid}",
        "paper": "init",
        "type": "inline",
        "backend": "adios",
        "workload": "initialization",
        "sim_nodes": nodes,
        "grid_size": grid,
        "total_steps": steps,
    }


INITS = {
    1024: init(8, 1024, 65000),
    2048: init(64, 2048, 65000),
    4096: init(1024, 4096, 130000),
    8192: init(2048, 8192, 200000),
}


def inline(run_id, nodes, grid, backend, workload, paper="paper2", steps=41):
    parent = INITS[grid]
    return {
        "id": run_id,
        "paper": paper,
        "type": "inline",
        "backend": backend,
        "workload": workload,
        "sim_nodes": nodes,
        "grid_size": grid,
        "parent_id": parent["id"],
        "total_steps": parent["total_steps"] + steps,
    }


def transit(run_id, nodes, stage, grid, pipeline, workload):
    parent = INITS[grid]
    return {
        "id": run_id,
        "paper": "paper2",
        "type": "intransit",
        "backend": "adios",
        "workload": workload,
        "sim_nodes": nodes,
        "stage_nodes": stage,
        "grid_size": grid,
        "stage_pipeline": pipeline,
        "parent_id": parent["id"],
        "total_steps": parent["total_steps"] + 41,
    }


# What the sweep's runs wrote (runs/<id>_data_output.json on Shaheen: the
# files and bytes of the output its reduction deleted; checkpoints measured
# under runs/init_*/data). Only complete runs: a run that died part way
# wrote less.
MEASURED = [
    (
        inline("paper2_strong_N0256_adios_data_r01", 256, 4096, "adios", "data_save"),
        3298580150268,
        260,
    ),
    (
        inline("paper2_strong_N4096_adios_data_r01", 4096, 4096, "adios", "data_save"),
        3299259766814,
        4100,
    ),
    (
        inline("paper2_weak_N0008_adios_data_r03", 8, 1024, "adios", "data_save"),
        51540859175,
        12,
    ),
    (
        inline(
            "paper2_strong_N0256_catalyst_data_r01", 256, 4096, "catalyst", "data_save"
        ),
        3639274623669,
        49155,
    ),
    (
        inline(
            "paper2_strong_N4096_catalyst_data_r01", 4096, 4096, "catalyst", "data_save"
        ),
        3834527612661,
        786435,
    ),
    (
        inline("paper2_weak_N0008_catalyst_data_r01", 8, 1024, "catalyst", "data_save"),
        57292767981,
        1539,
    ),
    (
        inline("paper2_strong_N0256_ascent_data_r01", 256, 4096, "ascent", "data_save"),
        2792417883072,
        49155,
    ),
    (
        inline(
            "paper2_strong_N2048_ascent_data_r01", 2048, 4096, "ascent", "data_save"
        ),
        2909007299172,
        393219,
    ),
    (
        inline("paper2_weak_N0008_ascent_data_r01", 8, 1024, "ascent", "data_save"),
        43987767387,
        1539,
    ),
    # Paper 1's inline data runs overwrite their last step: one step is kept.
    (
        inline(
            "paper1_func_N0064_inline_catalyst_data",
            64,
            2048,
            "catalyst",
            "data_save",
            "paper1",
            501,
        ),
        152780721375,
        4097,
    ),
    (
        inline(
            "paper1_func_N0064_inline_ascent_data",
            64,
            2048,
            "ascent",
            "data_save",
            "paper1",
            501,
        ),
        117842496716,
        4097,
    ),
    (
        transit(
            "paper2_transit_small_N0064_adios_data_r01",
            64,
            4,
            2048,
            "adios_data",
            "data_save",
        ),
        412316940138,
        8,
    ),
    (
        transit(
            "paper2_transit_small_N0064_catalyst_data_r01",
            64,
            4,
            2048,
            "catalyst_data",
            "data_save",
        ),
        439585724304,
        99,
    ),
    (
        transit(
            "paper2_transit_compressed_N0512_catalyst_data_r01",
            512,
            32,
            4096,
            "catalyst_data",
            "data_save",
        ),
        3519259176726,
        771,
    ),
    (
        transit(
            "paper2_transit_compressed_N0512_ascent_data_r01",
            512,
            32,
            4096,
            "ascent_data",
            "data_save",
        ),
        2696065930952,
        771,
    ),
    (inline("paper2_strong_N0256_baseline_r01", 256, 4096, "baseline", "none"), 0, 0),
    (INITS[8192], 8796336926730, None),  # written with one subfile per node
    (INITS[4096], 1099602406628, None),
]


class Estimator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gen = load_generator()
        cls.args = types.SimpleNamespace(results_dir="/scratch/test/runs")

    def sizes(self, experiments, **quota):
        args = types.SimpleNamespace(results_dir="/scratch/test/runs", **quota)
        return self.gen.size_runs(experiments, args)

    def test_matches_what_the_sweep_wrote(self):
        experiments = list(INITS.values()) + [
            exp for exp, _, _ in MEASURED if exp["workload"] != "initialization"
        ]
        sizes = self.sizes(experiments)
        for exp, actual_bytes, actual_files in MEASURED:
            with self.subTest(run=exp["id"]):
                s = sizes[exp["id"]]
                if actual_bytes == 0:
                    self.assertEqual(s["data_bytes"], 0)
                else:
                    # At most 0.1% below what was written (the reservation
                    # must hold it), and within 2% above.
                    ratio = s["data_bytes"] / actual_bytes
                    self.assertGreaterEqual(ratio, 0.999)
                    self.assertLess(ratio, 1.02)
                if actual_files is not None:
                    self.assertEqual(s["data_files"], actual_files)

    def test_output_steps_follow_restart_and_plotgap(self):
        config = {"steps": 130041, "plotgap": 20, "burn_in_steps": 0}
        self.assertEqual(self.gen.output_steps(config, 130000), 3)
        self.assertEqual(self.gen.output_steps(dict(config, steps=130101), 130000), 6)
        # A baseline's plotgap is past its last step: nothing is written.
        self.assertEqual(self.gen.output_steps(dict(config, plotgap=132041), 130000), 0)

    def test_hero_adios_data_cannot_fit_beside_its_checkpoint(self):
        hero = transit(HERO + "_r01", 3072, 192, 8192, "adios_data", "data_save")
        sizes = self.sizes([INITS[8192], hero], quota_tib=31.0)
        s = sizes[hero["id"]]
        # Three 8192^3 steps of u and v: 24 TiB, not the 20 TiB the feeder's
        # table reserved.
        self.assertGreater(s["bytes"], 24 * TIB)
        self.assertGreater(s["held_bytes"], 8 * TIB)  # the 8192^3 checkpoint
        self.assertFalse(s["fits"])
        # The same run at 4096^3 fits easily.
        small = transit(
            "paper2_transit_compressed_N0512_adios_data_r01",
            512,
            32,
            4096,
            "adios_data",
            "data_save",
        )
        self.assertTrue(
            self.sizes([INITS[8192], INITS[4096], small])[small["id"]]["fits"]
        )

    def test_files_count_one_per_rank_per_step(self):
        run = inline(
            "paper2_strong_N4096_ascent_data_r01", 4096, 4096, "ascent", "data_save"
        )
        s = self.sizes([INITS[4096], run])[run["id"]]
        self.assertEqual(s["data_files"], 3 * (4096 * 64 + 1))
        # A file quota of 500,000 refuses it; bytes alone would not.
        self.assertFalse(
            self.sizes([INITS[4096], run], quota_files=500000)[run["id"]]["fits"]
        )
        self.assertTrue(
            self.sizes([INITS[4096], run], quota_tib=31.0)[run["id"]]["fits"]
        )

    def test_renders_keep_images_only(self):
        run = inline(
            "paper2_strong_N0256_catalyst_render_r01",
            256,
            4096,
            "catalyst",
            "rendering",
        )
        s = self.sizes([INITS[4096], run])[run["id"]]
        self.assertEqual(s["data_bytes"], 0)
        self.assertEqual(s["images"], 3)
        self.assertLess(s["bytes"], 0.01 * TIB)

    def test_paper1_kombyne_render_counts_three_images_per_step(self):
        # Its template writes an x, a y and a z slice each output step
        # (CodeRabbit on #209); every other render writes one.
        kombyne = inline(
            "paper1_func_N0064_inline_kombyne_render",
            64,
            2048,
            "kombyne",
            "rendering",
            "paper1",
            501,
        )
        catalyst = dict(
            kombyne, id="paper1_func_N0064_inline_catalyst_render", backend="catalyst"
        )
        sizes = self.sizes([INITS[2048], kombyne, catalyst])
        self.assertEqual(sizes[kombyne["id"]]["output_steps"], 26)
        self.assertEqual(sizes[kombyne["id"]]["images"], 78)
        self.assertEqual(sizes[catalyst["id"]]["images"], 26)
        self.assertEqual(
            sizes[kombyne["id"]]["files"] - sizes[catalyst["id"]]["files"], 52
        )

    def test_sizing_needs_no_staging_resources(self):
        # With --catalyst-stage, sizing a run that is not generated must not
        # run the staging checks (reader RUNPATH, tarball), which belong to
        # the generated runs (CodeRabbit on #209).
        run = transit(
            "paper2_transit_small_N0064_catalyst_render_r01",
            64,
            4,
            2048,
            "catalyst_render",
            "rendering",
        )

        def unavailable():
            raise SystemExit("staging resource unavailable")

        saved = (
            self.gen.CATALYST_STAGE,
            self.gen.check_runpath,
            self.gen.catalyst_stage_tarball,
        )
        self.gen.CATALYST_STAGE = "tar"
        self.gen.check_runpath = unavailable
        self.gen.catalyst_stage_tarball = unavailable
        try:
            sizes = self.sizes([INITS[2048], run])
        finally:
            (
                self.gen.CATALYST_STAGE,
                self.gen.check_runpath,
                self.gen.catalyst_stage_tarball,
            ) = saved
        self.assertEqual(sizes[run["id"]]["images"], 3)

    def test_reader_overwrite_keeps_one_step(self):
        run = transit(
            "paper2_transit_hero_N4096_catalyst_data_r01",
            4096,
            256,
            8192,
            "catalyst_data",
            "data_save",
        )
        before = self.sizes([INITS[8192], run])[run["id"]]
        self.gen.TRANSIT_DATA_OVERWRITE = True
        try:
            after = self.sizes([INITS[8192], run])[run["id"]]
        finally:
            self.gen.TRANSIT_DATA_OVERWRITE = False
        self.assertFalse(before["fits"])
        self.assertTrue(after["fits"])
        self.assertAlmostEqual(
            after["data_bytes"] * 3 / before["data_bytes"], 1.0, places=6
        )


def write_stub(path, body):
    with open(path, "w") as f:
        f.write("#!/bin/bash\n" + body + "\n")
    os.chmod(path, 0o755)


class Generated(unittest.TestCase):
    """The generator end to end: the manifest, the recorded estimate, and
    the refusal with --quota-tib/--quota-files."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vv-sizes-test-")
        cls.bin = os.path.join(cls.tmp, "bin")
        os.makedirs(cls.bin)
        for b in ("gray-scott", "analysis-reader"):
            write_stub(os.path.join(cls.bin, b), "exit 0")
        cls.plain = cls.generate("plain")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def generate(cls, name, *extra, stale=()):
        out = os.path.join(cls.tmp, name)
        scripts = os.path.join(out, "scripts")
        os.makedirs(scripts, exist_ok=True)
        for run_id in stale:
            write_stub(os.path.join(scripts, run_id + ".sbat"), "exit 0")
        r = subprocess.run(
            [
                sys.executable,
                GENERATOR,
                "--repo-path",
                REPO,
                "--bin-path",
                cls.bin,
                "--results-dir",
                os.path.join(out, "runs"),
                "--output-dir",
                scripts,
                "--repeats",
                "1",
            ]
            + list(extra),
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise RuntimeError(f"generator failed:\n{r.stdout}\n{r.stderr}")
        with open(os.path.join(scripts, "run_sizes.tsv")) as f:
            rows = {row["id"]: row for row in csv.DictReader(f, delimiter="\t")}
        ids = {
            os.path.basename(p)[:-5] for p in glob.glob(os.path.join(scripts, "*.sbat"))
        }
        return types.SimpleNamespace(out=out, stdout=r.stdout, rows=rows, ids=ids)

    def test_manifest_lists_every_run(self):
        rows = self.plain.rows
        self.assertEqual(set(rows), self.plain.ids)
        self.assertEqual(
            list(next(iter(rows.values())))[:4], ["id", "nodes", "bytes", "files"]
        )
        hero = rows[HERO]
        self.assertEqual(hero["nodes"], "3264")
        self.assertGreater(int(hero["bytes"]), 24 * TIB)
        self.assertEqual(hero["fits"], "no")
        self.assertEqual(rows["paper2_strong_N0256_adios_data"]["fits"], "yes")

    def test_without_quota_options_runs_are_kept_and_warned(self):
        self.assertIn(HERO, self.plain.ids)
        self.assertIn(f"WARNING: cannot fit {HERO}", self.plain.stdout)

    def test_settings_record_the_estimate(self):
        for run_id in (HERO, "paper2_strong_N0256_catalyst_data", "init_N2048_L8192"):
            with open(
                os.path.join(self.plain.out, "runs", run_id, "settings.json")
            ) as f:
                expected = json.load(f)["expected_output"]
            row = self.plain.rows[run_id]
            self.assertEqual(expected["bytes"], int(row["bytes"]))
            self.assertEqual(expected["files"], int(row["files"]))
            self.assertEqual(expected["fits"], row["fits"] == "yes")

    def test_quota_tib_refuses_runs_that_cannot_fit(self):
        g = self.generate("quota", "--quota-tib", "31", stale=[HERO])
        self.assertNotIn(HERO, g.ids, "a stale script would still be submitted")
        self.assertIn(f"Refusing {HERO}", g.stdout)
        # Still in the manifest, so a feeder refuses it too.
        self.assertEqual(g.rows[HERO]["fits"], "no")
        self.assertFalse(os.path.exists(os.path.join(g.out, "runs", HERO)))
        self.assertIn("paper2_strong_N0256_adios_data", g.ids)
        self.assertEqual(g.ids, {i for i, r in g.rows.items() if r["fits"] == "yes"})

    def test_quota_refusal_removes_every_repeat_layout(self):
        # Scripts of the same configuration from a generation with another
        # repeat count (CodeRabbit on #209); a fitting run's are kept.
        kept = "paper2_strong_N0256_adios_data_r01"
        g = self.generate(
            "layouts",
            "--quota-tib",
            "31",
            stale=[HERO + "_r01", HERO + "_r03", HERO + "_r100", kept],
        )
        scripts = os.path.join(g.out, "scripts")
        self.assertFalse(os.path.exists(os.path.join(scripts, HERO + "_r01.sbat")))
        self.assertFalse(os.path.exists(os.path.join(scripts, HERO + "_r03.sbat")))
        # Three digits: --repeats 99 --counters makes _r100 (#262 review).
        self.assertFalse(os.path.exists(os.path.join(scripts, HERO + "_r100.sbat")))
        self.assertTrue(os.path.exists(os.path.join(scripts, kept + ".sbat")))

    def test_quota_files_refuses_runs_with_too_many_files(self):
        g = self.generate("files", "--quota-files", "300000")
        # 3 x (65536 + 1) files fits; 3 x (131072 + 1) does not.
        self.assertIn("paper2_strong_N1024_catalyst_data", g.ids)
        self.assertNotIn("paper2_strong_N2048_catalyst_data", g.ids)
        self.assertIn("paper2_strong_N2048_adios_data", g.ids)

    def only_file(self, name, *ids):
        path = os.path.join(self.tmp, name + "-only.txt")
        with open(path, "w") as f:
            f.write("\n".join(ids) + "\n")
        return path

    def test_only_runs_with_a_refused_id_generates_the_rest(self):
        # A known ID the quota refuses is refused, not "unknown", and the
        # other selected runs are still generated (CodeRabbit on #209).
        fits = "paper2_strong_N0256_adios_data"
        g = self.generate(
            "only-refused",
            "--quota-tib",
            "31",
            "--only-runs",
            self.only_file("only-refused", HERO, fits),
        )
        self.assertEqual(g.ids, {fits})
        self.assertIn(f"Refusing {HERO}", g.stdout)
        self.assertEqual(g.rows[HERO]["fits"], "no")
        self.assertEqual(set(g.rows), self.plain.ids)

    def test_untouched_runs_are_sized_from_their_recorded_settings(self):
        # A sweep generated with three-step reader output, then one render
        # regenerated with --transit-data-overwrite: the hero Catalyst data
        # run keeps its recorded three-step settings and script, so the
        # manifest must not size it at one step (CodeRabbit on #209).
        data = "paper2_transit_hero3072_N3072_catalyst_data"
        render = "paper2_transit_hero3072_N3072_catalyst_render"
        first = self.generate("recorded")
        self.assertEqual(first.rows[data]["fits"], "no")
        g = self.generate(
            "recorded",
            "--transit-data-overwrite",
            "--only-runs",
            self.only_file("recorded", render),
        )
        self.assertEqual(g.rows[data]["bytes"], first.rows[data]["bytes"])
        self.assertEqual(g.rows[data]["fits"], "no")
        self.assertEqual(g.rows[data]["sized_from"], "recorded settings")
        self.assertEqual(g.rows[render]["sized_from"], "generated settings")
        # --sizes-only reads every run's recorded settings too.
        g = self.generate("recorded", "--transit-data-overwrite", "--sizes-only")
        self.assertEqual(g.rows[data]["bytes"], first.rows[data]["bytes"])

    def test_each_script_variant_is_judged_by_its_own_settings(self):
        # A --repeats 1 generation with --transit-data-overwrite, then a
        # --repeats 3 one without it and --quota-tib 31 (CodeRabbit on #209):
        # the old one-step hero Catalyst data script fits by its recorded
        # settings and stays; the old three-step ADIOS2 one does not and
        # goes; a stray repeat with no run directory falls back to today's
        # sizing of its configuration and goes, saying so.
        data = "paper2_transit_hero3072_N3072_catalyst_data"
        self.generate("variants", "--transit-data-overwrite")
        scripts = os.path.join(self.tmp, "variants", "scripts")
        write_stub(os.path.join(scripts, data + "_r05.sbat"), "exit 0")
        g = self.generate("variants", "--repeats", "3", "--quota-tib", "31")
        self.assertTrue(os.path.exists(os.path.join(scripts, data + ".sbat")))
        self.assertIn(f"Kept {os.path.join(scripts, data + '.sbat')}", g.stdout)
        self.assertFalse(os.path.exists(os.path.join(scripts, HERO + ".sbat")))
        self.assertFalse(os.path.exists(os.path.join(scripts, data + "_r05.sbat")))
        self.assertIn("no recorded settings", g.stdout)
        self.assertNotIn(data + "_r01", g.ids)

    def test_an_unknown_id_removes_nothing(self):
        # The --only-runs check comes before the Paper 1 Kombyne cleanup
        # too (CodeRabbit on #209): a typo stops the generation first.
        out = os.path.join(self.tmp, "typo")
        scripts = os.path.join(out, "scripts")
        os.makedirs(scripts)
        kombyne = os.path.join(scripts, "paper1_func_N0064_inline_kombyne_render.sbat")
        write_stub(kombyne, "exit 0")
        r = subprocess.run(
            [
                sys.executable,
                GENERATOR,
                "--repo-path",
                REPO,
                "--bin-path",
                self.bin,
                "--results-dir",
                os.path.join(out, "runs"),
                "--output-dir",
                scripts,
                "--repeats",
                "1",
                "--only-runs",
                self.only_file("typo", "paper2_strong_N0256_adios_dta"),
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("adios_dta", r.stderr)
        self.assertTrue(os.path.exists(kombyne))

    def test_existing_checkpoints_are_counted_as_they_are(self):
        # The checkpoints on Shaheen hold one subfile per node, not the
        # template's one (CodeRabbit on #209): count the files on disk.
        ckpt = os.path.join(
            self.tmp, "ckpt", "runs", "init_N0008_L1024", "data", "checkpoint.bp"
        )
        os.makedirs(ckpt)
        for i in range(1500):
            open(os.path.join(ckpt, f"data.{i}"), "w").close()
        render = "paper2_weak_N0008_catalyst_render"
        g = self.generate("ckpt", "--sizes-only", "--quota-files", "1700")
        self.assertEqual(g.rows["init_N0008_L1024"]["data_files"], "1500")
        self.assertGreaterEqual(int(g.rows[render]["held_files"]), 1500)
        self.assertEqual(g.rows[render]["fits"], "no")
        self.assertEqual(g.rows["init_N0008_L1024"]["sized_from"], "checkpoint on disk")

    def test_refusal_keeps_an_existing_run_directory(self):
        # Refusal removes scripts only; what an earlier generation left in
        # the run directory stays (README, Disk sizing).
        kept = os.path.join(self.tmp, "keepdir", "runs", HERO, "results.txt")
        os.makedirs(os.path.dirname(kept))
        open(kept, "w").close()
        self.generate("keepdir", "--quota-tib", "31")
        self.assertTrue(os.path.exists(kept))

    def test_sizes_only_writes_the_manifest_alone(self):
        g = self.generate("sizes", "--sizes-only")
        self.assertEqual(g.ids, set())
        self.assertFalse(os.path.exists(os.path.join(g.out, "runs")))
        self.assertEqual(g.rows, self.plain.rows)

    # --- the feeder's functions (large-runs/feed_sizes.sh) ------------------

    def orchestrate(self, g, *flags, runs="runs"):
        cmd = [sys.executable, ORCHESTRATE, "--script-dir", os.path.join(g, "scripts")]
        cmd += ["--results-dir", os.path.join(g, runs), "--no-shuffle", *flags]
        # No scancel, which --clean calls for the run's reductions by name.
        env = dict(os.environ, PATH=os.path.join(self.tmp, "no programs"))
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        lines = r.stdout.splitlines()
        chosen = {x.split()[-1] for x in lines if x.startswith("Experiment: ")}
        left = {x.split()[2] for x in lines if x.startswith("  [NOT LISTED] ")}
        left |= {x.split()[2] for x in lines if x.startswith("  [OTHER RESULTS] ")}
        return r, chosen, left

    def test_the_orchestrator_leaves_out_an_earlier_generation_s_scripts(self):
        """With fewer gaps or repeats than before, the earlier scripts stay and
        still write to their own results directory (CodeRabbit on #316)."""
        first = self.generate("again", "--transit-gaps", "100", "--repeats", "2")
        g = self.generate(
            "again", "--results-dir", os.path.join(self.tmp, "again", "runs2")
        )
        old = first.ids - g.rows.keys()
        self.assertTrue(any("_g100_" in i and i.endswith("_r02") for i in old))
        self.assertTrue(old < g.ids)
        r, chosen, left = self.orchestrate(g.out, "--submit", "--dry-run", runs="runs2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(left, old)
        self.assertTrue(chosen)
        self.assertLessEqual(chosen, g.rows.keys())
        r, chosen, left = self.orchestrate(g.out, "--clean", runs="runs2")
        self.assertTrue(chosen)
        self.assertEqual(chosen & old, set())
        self.assertTrue(
            os.path.exists(os.path.join(g.out, "scripts", min(old) + ".sbat"))
        )

    def test_the_orchestrator_leaves_out_a_listed_run_s_older_script(self):
        """A run is listed, but its script not written again, when it is an
        initialisation with a checkpoint or --only-runs names others."""
        first = self.generate("moved")
        init = "init_N0064_L2048"
        there = ("--results-dir", os.path.join(self.tmp, "moved", "runs2"))
        os.makedirs(os.path.join(there[1], init, "data", "checkpoint.bp"))
        g = self.generate("moved", *there)
        self.assertIn(f"Keeping {init}", g.stdout)
        self.assertIn(init, g.rows)
        r, chosen, left = self.orchestrate(g.out, "--submit", "--dry-run", runs="runs2")
        self.assertEqual((r.returncode, left), (0, {init}), r.stderr)
        self.assertEqual(chosen & {init}, set())
        one = "paper2_strong_N0256_baseline"
        only = self.only_file("moved", one)
        g = self.generate("moved", *there[:1], there[1] + "3", "--only-runs", only)
        self.assertGreater(len(first.ids), 100)
        r, chosen, left = self.orchestrate(
            g.out, "--submit", "--dry-run", runs="runs23"
        )
        self.assertEqual((r.returncode, chosen), (0, {one}), r.stderr)
        # The same directory by another name is the same one.
        link = os.path.join(g.out, "link")
        os.symlink(os.path.join(g.out, "runs23"), link)
        r, chosen, left = self.orchestrate(g.out, "--submit", "--dry-run", runs="link")
        self.assertEqual((r.returncode, chosen), (0, {one}), r.stderr)

    def test_the_orchestrator_with_no_list_or_a_damaged_one(self):
        out = os.path.join(self.tmp, "nolist")
        os.makedirs(os.path.join(out, "scripts"))
        os.makedirs(os.path.join(out, "runs"))
        write_stub(os.path.join(out, "scripts", "paper2_a_N0064_x_data.sbat"), "exit 0")
        r, chosen, left = self.orchestrate(out)
        self.assertEqual((r.returncode, len(chosen), len(left)), (0, 1, 0), r.stderr)
        self.assertIn("no run_sizes.tsv", r.stdout)
        for text in (
            "",
            "nodes\tbytes\n64\t1\n",
            "id\tnodes\n",
            "id\tnodes\npaper2_a_N0064_x_data\t6",
        ):
            with self.subTest(text):
                with open(os.path.join(out, "scripts", "run_sizes.tsv"), "w") as f:
                    f.write(text)
                r, chosen, left = self.orchestrate(out)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("run_sizes.tsv", r.stderr)
                self.assertEqual(chosen, set())

    def feed(self, *calls):
        script = ". {}; {}".format(
            os.path.join(SHAHEEN, "large-runs", "feed_sizes.sh"), "; ".join(calls)
        )
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.split(), r.stderr

    def test_feeder_reads_the_manifest(self):
        scripts = os.path.join(self.plain.out, "scripts")
        hero = os.path.join(scripts, HERO + ".sbat")
        small = os.path.join(scripts, "paper2_transit_small_N0064_adios_data.sbat")
        out, _ = self.feed(
            f"need_of {hero}",
            f"files_of {hero}",
            f"size_refused {hero} && echo refused",
            f"need_of {small}",
            f"size_refused {small} || echo fits",
        )
        row = self.plain.rows[HERO]
        self.assertEqual(out[0], str(-(-int(row["bytes"]) // TIB)))  # 25, not 20
        self.assertEqual(out[1:], [row["files"], "refused", "1", "fits"])

    def test_feeder_counts_a_run_without_a_row_as_the_whole_quota(self):
        out, err = self.feed(
            "need_of /nonexistent/x.sbat",
            "files_of /nonexistent/x.sbat",
            "size_refused /nonexistent/x.sbat || echo unknown",
        )
        self.assertEqual(out, ["31", "2000000", "unknown"])
        self.assertIn("no run_sizes.tsv row for /nonexistent/x.sbat", err)


if __name__ == "__main__":
    unittest.main()
