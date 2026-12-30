#!/usr/bin/env python3
"""Tests for run_catalog.py (the sweep's attempt catalog).

Each test builds a small runs directory the way the Shaheen jobs and the
sweep's reruns leave one: the current results at the top of the run, earlier
ones moved into a set-aside subdirectory (layout-B/, pre-adios52de/), each
with its own slurm-<job>.out, settings.json, telemetry/<job>/ldd.txt and
<id>_*.json files. What they pin:

* every set-aside subdirectory with results is its own attempt, and the
  attempt's files are read from that subdirectory, not the top;
* a library directory behind a symlink swapped in place (the mesh-index
  Ascent, 29 Nov 2026) gets the variant in force at the attempt's start
  time; ldd's lib64/../lib64 spelling is the same directory;
* a run without "Run exit status: 0" is not completed ("No status line is
  not success", AGENTS.md);
* registry issues match on components, layout, settings, node and run id;
* a path the registry does not know is kept as found and listed.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_run_catalog.py
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "2026-WOIV-scripts")
sys.path.insert(0, SCRIPTS)
import run_catalog as rc  # noqa: E402

RUN = "paper2_strong_N0512_ascent_render_r01"
SW = "/sw/test"

REGISTRY = {
    "schema": 1,
    "utc_offset": "+03:00",
    "libdirs": {
        SW + "/adios2-a": "adios2-A",
        SW + "/adios2-b": "adios2-B",
        SW
        + "/ascent-link": [
            {"until": "2026-11-29T06:23", "variant": "ascent-cce"},
            {"variant": "ascent-gnu"},
        ],
        "/opt/mpich/lib": "mpich-gnu",
    },
    "bindirs": {SW + "/bin": "gs-1"},
    "sampler": {
        SW
        + "/node_sampler.sh": [
            {"until": "2026-11-30T19:00", "variant": "forking"},
            {"variant": "fork-free"},
        ]
    },
    "slots": {"layout-B": "rerun on S6", "failed-*": "failed attempt"},
    "stacks": [
        {"name": "gnu-B", "match": {"adios2": "adios2-B", "ascent": "ascent-gnu"}}
    ],
    "issues": [
        {
            "id": "cce",
            "effect": "invalid",
            "note": "CCE Ascent",
            "when": {"component.ascent": "*cce*", "id": "ascent"},
        },
        {
            "id": "layoutA",
            "effect": "invalid",
            "when": {"layout.jobwide_cpus_per_task": "3", "sim_nodes_min": 512},
        },
        {"id": "forking", "effect": "biased", "when": {"layout.sampler": "forking"}},
        {
            "id": "overwrite",
            "effect": "invalid",
            "when": {"settings.overwrite_last_step": "True"},
        },
        {"id": "badnode", "effect": "note", "when": {"nodes": ["nid00099"]}},
    ],
}


def script(cpt_jobwide=None, sim_cpt=6):
    head = "#!/bin/bash\n#SBATCH --account=k01\n#SBATCH --nodes=512\n"
    if cpt_jobwide:
        head += (
            "#SBATCH --cpus-per-task=%d\n#SBATCH --hint=nomultithread\n" % cpt_jobwide
        )
    return head + (
        'EXE_SIM="%s/bin/gray-scott"\n'
        "srun --overlap --network=no_vni --mpi=none \\\n"
        "    --nodes=$SLURM_NNODES %s/node_sampler.sh $TEL/nodes 1 &\n"
        "export LD_PRELOAD=%s/darshan/lib/libdarshan.so${LD_PRELOAD:+:$LD_PRELOAD}\n"
        "srun --network=job_vni --exclusive \\\n"
        "    --nodes=512 --ntasks=32768 --cpus-per-task=%d --cpu-bind=threads \\\n"
        "    $EXE_SIM \\\n"
        "    --settings-file=$OUTPUT_DIR/settings.json &\n"
    ) % (SW, SW, SW, sim_cpt)


def ldd(adios, ascent, omp=("libgomp.so.1",)):
    lines = ["== %s/bin/gray-scott" % SW, "\tlinux-vdso.so.1 (0x0)"]
    lines.append(
        "\tlibadios2_core_mpi.so.2.13 => %s/lib64/../lib64/libadios2_core_mpi.so.2.13 (0x1)"
        % adios
    )
    lines.append("\tlibascent_mpi.so => %s/lib/libascent_mpi.so (0x2)" % ascent)
    lines.append("\tlibmpi_gnu_123.so.12 => /opt/mpich/lib/libmpi_gnu_123.so.12 (0x3)")
    for name in omp:
        lines.append("\t%s => /usr/lib64/%s (0x4)" % (name, name))
    return "\n".join(lines) + "\n"


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.runs = os.path.join(self.tmp, "runs")
        os.makedirs(self.runs)
        self.reg_path = os.path.join(self.tmp, "registry.json")
        with open(self.reg_path, "w") as f:
            json.dump(REGISTRY, f)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def attempt(
        self,
        slot_dir,
        prefix_dir,
        job,
        start_utc,
        exit_line,
        sbat,
        ldd_text,
        settings=None,
        nodes="nid[00001-00002]",
    ):
        os.makedirs(os.path.join(slot_dir, "telemetry", job), exist_ok=True)
        with open(os.path.join(slot_dir, "slurm-%s.out" % job), "w") as f:
            f.write("PHASE job_start 0\n" + (exit_line + "\n" if exit_line else ""))
        with open(os.path.join(slot_dir, "settings.json"), "w") as f:
            json.dump(settings or {"output_type": "ascent", "L": 4096}, f)
        with open(os.path.join(slot_dir, "telemetry", job, "ldd.txt"), "w") as f:
            f.write(ldd_text)
        with open(os.path.join(slot_dir, "telemetry", job, "job.txt"), "w") as f:
            f.write("JobId=%s\n   NodeList=%s\n" % (job, nodes))
        with open(os.path.join(prefix_dir, RUN + "_metadata.json"), "w") as f:
            json.dump({"slurm_job_id": int(job), "start_time_utc": start_utc}, f)
        with open(os.path.join(prefix_dir, RUN + "_job.sbat"), "w") as f:
            f.write(sbat)

    def build(self):
        db = os.path.join(self.tmp, "c.sqlite")
        rc.main(["--registry", self.reg_path, "--db", db, self.runs])
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        rows = {r["attempt_id"]: dict(r) for r in con.execute("select * from attempts")}
        return con, rows

    def make_two_attempts(self, current_exit="Run exit status: 0"):
        top = os.path.join(self.runs, RUN)
        os.makedirs(top)
        # Current: GNU Ascent era, ADIOS2 B, S6, fork-free sampler.
        self.attempt(
            top,
            self.runs,
            "200",
            "2026-12-01T10:00:00Z",
            current_exit,
            script(sim_cpt=6),
            ldd(SW + "/adios2-b", SW + "/ascent-link"),
        )
        # Set aside: CCE era (same Ascent path!), layout A, forking sampler.
        old = os.path.join(top, "layout-B")
        os.makedirs(old)
        self.attempt(
            old,
            old,
            "100",
            "2026-11-25T10:00:00Z",
            "Run exit status: 0",
            script(cpt_jobwide=3, sim_cpt=3),
            ldd(
                SW + "/adios2-a",
                SW + "/ascent-link",
                ("libgomp.so.1", "libcraymp.so.1"),
            ),
            settings={"output_type": "ascent", "overwrite_last_step": True},
            nodes="nid[00098-00099]",
        )

    def test_set_aside_is_its_own_attempt(self):
        self.make_two_attempts()
        _, rows = self.build()
        self.assertEqual(sorted(rows), [RUN, RUN + "@layout-B"])
        self.assertEqual(rows[RUN]["job_id"], "200")
        self.assertEqual(rows[RUN + "@layout-B"]["job_id"], "100")
        self.assertEqual(rows[RUN]["superseded"], 0)
        self.assertEqual(rows[RUN + "@layout-B"]["superseded"], 1)
        self.assertEqual(rows[RUN + "@layout-B"]["slot_reason"], "rerun on S6")

    def test_swapped_symlink_resolves_by_start_time(self):
        self.make_two_attempts()
        _, rows = self.build()
        self.assertEqual(rows[RUN]["c_ascent"], "ascent-gnu")
        self.assertEqual(rows[RUN + "@layout-B"]["c_ascent"], "ascent-cce")
        # lib64/../lib64 is normalised onto the registered directory
        self.assertEqual(rows[RUN]["c_adios2"], "adios2-B")
        self.assertEqual(rows[RUN + "@layout-B"]["c_openmp"], "libcraymp+libgomp")
        self.assertNotEqual(rows[RUN]["stack_id"], rows[RUN + "@layout-B"]["stack_id"])
        self.assertEqual(rows[RUN]["stack_name"], "gnu-B")

    def test_issues_and_validity(self):
        self.make_two_attempts()
        con, rows = self.build()
        old = rows[RUN + "@layout-B"]
        self.assertEqual(
            set(old["issues"].split()),
            {"cce", "layoutA", "forking", "overwrite", "badnode"},
        )
        self.assertEqual(old["valid"], 0)
        self.assertIsNone(rows[RUN]["issues"])
        self.assertEqual(rows[RUN]["valid"], 1)
        self.assertEqual(rows[RUN]["l_sim_cpus_per_task"], "6")
        self.assertEqual(old["l_jobwide_cpus_per_task"], "3")
        n = con.execute(
            "select count(*) from attempt_issues where attempt_id=?",
            (RUN + "@layout-B",),
        ).fetchone()[0]
        self.assertEqual(n, 5)

    def test_no_status_line_is_not_success(self):
        self.make_two_attempts(current_exit=None)
        _, rows = self.build()
        self.assertEqual(rows[RUN]["status"], "no_status")
        self.assertEqual(rows[RUN]["valid"], 0)

    def test_failed_exit(self):
        self.make_two_attempts(current_exit="Run exit status: 143")
        _, rows = self.build()
        self.assertEqual(rows[RUN]["status"], "failed")
        self.assertEqual(rows[RUN]["exit_status"], 143)

    def test_unknown_time_on_a_timeline_is_unknown(self):
        reg = rc.Registry(REGISTRY)
        self.assertEqual(
            reg.lookup("libdirs", SW + "/ascent-link/lib", None), "unknown-time"
        )

    def test_unregistered_path_is_listed(self):
        self.make_two_attempts()
        top = os.path.join(self.runs, RUN)
        with open(os.path.join(top, "telemetry", "200", "ldd.txt"), "w") as f:
            f.write(ldd("/new/adios2-c", SW + "/ascent-link"))
        con, rows = self.build()
        self.assertEqual(rows[RUN]["c_adios2"], "/new/adios2-c/lib64")
        keys = [
            r[0]
            for r in con.execute("select key from unregistered where kind='libdirs'")
        ]
        self.assertIn("/new/adios2-c/lib64", keys)

    def test_data_and_telemetry_dirs_are_not_attempts(self):
        self.make_two_attempts()
        os.makedirs(os.path.join(self.runs, RUN, "data", "x"))
        os.makedirs(os.path.join(self.runs, RUN, "reader_timers.before123.456"))
        _, rows = self.build()
        self.assertEqual(len(rows), 2)

    def test_query_runs(self):
        self.make_two_attempts()
        self.build()
        db = os.path.join(self.tmp, "c.sqlite")
        for name in rc.QUERIES:
            rc.run_query(db, rc.QUERIES[name])  # every canned query is valid SQL

    # ---- review findings on #253 (each failed before its fix)

    def test_nodes_and_id_accept_a_string_or_a_list(self):
        reg = rc.Registry(
            {
                "issues": [
                    {"id": "n", "when": {"nodes": "nid00099"}},
                    {"id": "i", "when": {"id": ["catalyst", "ascent"]}},
                ]
            }
        )
        row = {"id": RUN, "slot": ""}
        hits = reg.issues(row, {}, {}, {}, ["nid00099"], None)
        self.assertEqual([h["id"] for h in hits], ["n", "i"])

    def test_het_and_array_job_ids_sort(self):
        ids = ["16513219+0", "9", "16513219_4", "100"]
        self.assertEqual(max(ids, key=rc._job_key), "16513219_4")
        self.assertEqual(sorted(ids, key=rc._job_key)[0], "9")

    def test_registry_entry_in_the_wrong_form_is_a_clear_error(self):
        reg = rc.Registry(
            {"libdirs": {"/x": {"until": "2026-11-29T06:23", "variant": "a"}}}
        )
        with self.assertRaisesRegex(ValueError, "registry entry"):
            reg.lookup("libdirs", "/x/lib", None)

    def test_a_failed_build_keeps_the_previous_catalog(self):
        self.make_two_attempts()
        con, _ = self.build()
        con.close()
        db = os.path.join(self.tmp, "c.sqlite")

        rows = [
            rc.index_attempt(
                rc.Registry(REGISTRY), RUN, "", self.runs, os.path.join(self.runs, RUN)
            )
        ]
        rows[0]["_components"] = {"bad": object()}  # not storable: insert fails
        with self.assertRaises(Exception):
            rc.write_db(db, rows, rc.Registry(REGISTRY))
        n = sqlite3.connect(db).execute("select count(*) from attempts").fetchone()[0]
        self.assertEqual(n, 2)

    # ---- CodeRabbit on #258 (each failed before its fix)

    def test_unreadable_root_stops_the_build_and_keeps_the_catalog(self):
        self.make_two_attempts()
        con, _ = self.build()
        con.close()
        db = os.path.join(self.tmp, "c.sqlite")
        with self.assertRaises(OSError):
            rc.main(
                [
                    "--registry",
                    self.reg_path,
                    "--db",
                    db,
                    os.path.join(self.tmp, "gone"),
                ]
            )
        n = sqlite3.connect(db).execute("select count(*) from attempts").fetchone()[0]
        self.assertEqual(n, 2)

    def test_the_same_attempt_in_two_roots_is_refused(self):
        self.make_two_attempts()
        other = os.path.join(self.tmp, "runs2")
        shutil.copytree(self.runs, other)
        with self.assertRaises(SystemExit):
            rc.main(
                [
                    "--registry",
                    self.reg_path,
                    "--db",
                    os.path.join(self.tmp, "d.sqlite"),
                    self.runs,
                    other,
                ]
            )

    def rerun_without_telemetry(self):
        """Job 100 ran with telemetry and exported its captures; job 200, a
        rerun without telemetry, took the run directory and left no
        simulation metadata."""
        top = os.path.join(self.runs, RUN)
        os.makedirs(os.path.join(top, "telemetry", "100"))
        with open(os.path.join(top, "telemetry", "100", "job.txt"), "w") as f:
            f.write("JobId=100\n   StartTime=2026-11-25T13:00:00\n")
        with open(os.path.join(top, "slurm-100.out"), "w") as f:
            f.write("Run exit status: 0\n")
        with open(os.path.join(top, "slurm-200.out"), "w") as f:
            f.write("PHASE job_start 1796000000\nRun exit status: 1\n")
        with open(os.path.join(top, "run_job.txt"), "w") as f:
            f.write("200\n")
        with open(os.path.join(self.runs, RUN + "_tel_job.txt"), "w") as f:
            f.write("100\n")
        with open(os.path.join(self.runs, RUN + "_telemetry.json"), "w") as f:
            json.dump(
                {"job_id": "100", "totals": {"energy_j": 5.0, "nodes_sampled": 2}}, f
            )
        with open(os.path.join(self.runs, RUN + "_tel_ldd.txt"), "w") as f:
            f.write(ldd(SW + "/adios2-a", SW + "/ascent-link"))
        with open(os.path.join(self.runs, RUN + "_job.sbat"), "w") as f:
            f.write(script())

    def test_the_directory_owner_is_the_attempt_not_old_exports(self):
        self.rerun_without_telemetry()
        _, rows = self.build()
        r = rows[RUN]
        self.assertEqual(r["job_id"], "200")
        self.assertEqual(r["status"], "failed")
        self.assertEqual(r["valid"], 0)
        # dated by job 200's own marker, not job 100's StartTime
        self.assertEqual(r["start_utc"], "2026-11-30T00:53:20Z")
        # job 100's ldd capture is not this attempt's software
        self.assertIsNone(r["c_adios2"])
        # nor are its measurements (second CodeRabbit review on #258)
        self.assertIsNone(r["energy_j"])
        self.assertIsNone(r["nodes_sampled"])
        self.assertEqual(r["telemetry_not_this_job"], "100")

    def test_own_telemetry_measurements_are_kept(self):
        self.make_two_attempts()
        with open(os.path.join(self.runs, RUN + "_telemetry.json"), "w") as f:
            json.dump({"job_id": "200", "totals": {"energy_j": 5.0}}, f)
        _, rows = self.build()
        self.assertEqual(rows[RUN]["energy_j"], 5.0)
        self.assertEqual(rows[RUN]["telemetry_job_id"], "200")

    def test_openmp_unknown_from_metadata_alone(self):
        top = os.path.join(self.runs, RUN)
        os.makedirs(top)
        with open(os.path.join(top, "slurm-5.out"), "w") as f:
            f.write("Run exit status: 0\n")
        with open(os.path.join(self.runs, RUN + "_metadata.json"), "w") as f:
            json.dump(
                {
                    "slurm_job_id": 5,
                    "libraries": [SW + "/adios2-b/lib64/libadios2_core_mpi.so.2.13"],
                },
                f,
            )
        _, rows = self.build()
        self.assertEqual(rows[RUN]["stack_source"], "metadata")
        self.assertIsNone(rows[RUN]["c_openmp"])

    def test_launch_options_are_part_of_the_layout(self):
        # --fixed-addresses and --catalyst-stage change timings, and the
        # job-wide ldd capture (the stack) shows neither (/code-review of #300).
        script = "srun -n 4 \\\n    $EXE_SIM \\\n"
        plain = rc._layout(script, {"catalyst_stage": {"enabled": False}})
        self.assertEqual(plain, rc._layout(script, {}))
        # Unset options add no key, so earlier catalogs' layout_ids still hold.
        self.assertNotIn("fixed_addresses", plain)
        self.assertNotIn("catalyst_staged", plain)
        ids = {rc._short_hash(plain)}
        for settings in (
            {"fixed_addresses": True},
            {"catalyst_stage": {"enabled": True, "method": "tar"}},
            {"fixed_addresses": True, "catalyst_stage": {"enabled": True}},
            {"counters": True},  # perf and DXT ran in it: not a timed repeat
        ):
            ids.add(rc._short_hash(rc._layout(script, settings)))
        self.assertEqual(len(ids), 5)


if __name__ == "__main__":
    unittest.main()
