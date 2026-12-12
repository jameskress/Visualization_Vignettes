#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_check_submission.py -- the checks a pull request of results must pass
#
#   python3 -m unittest -v Testing/test_check_submission.py
#
# Author: James Kress, <james@jameskress.com>

import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_submission as cs  # noqa: E402

VIGNETTE = os.path.join("ParaView_Vignettes", "ex01_pvScreenshot", "Testing")
NOW = datetime.datetime(2026, 11, 22, 12, 0, 0)


def record(**changes):
    rec = {
        "test_name": "ex01_pvScreenshot",
        "metrics_schema": 7,
        "run_id": "mycluster-cpu-2026-11-22",
        "execution_time": 3.2,
        "run_succeeded": True,
        "machine_info": {"node": "cn01"},
    }
    rec.update(changes)
    return rec


def machine(**changes):
    """A complete Testing/machines.json entry for mycluster-cpu."""
    entry = {
        "site": "Other",
        "system": "My cluster",
        "partition": "cpu",
        "summary": "A CPU node of my cluster, rendering with Mesa.",
        "node_selection": "--partition=cpu",
        "cpu": "AMD EPYC 9654, 2 sockets, 96 cores each",
        "logical_cpus": 192,
        "smt": False,
        "memory_gb": 384,
        "gpu": "none",
        "rendering": "Mesa (software)",
        "os": "Rocky Linux 9.4",
        "scheduler": "Slurm",
        "launcher": "srun",
        "whole_node": "yes",
        "energy": [],
        "tools": ["ParaView"],
        "batch_script": "Testing/mycluster_pv_suite.sbat",
    }
    entry.update(changes)
    return entry


def git(repo, *args):
    subprocess.run(
        ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        os.makedirs(os.path.join(self.repo, VIGNETTE, "Baseline"))
        self.catalogue()

    def catalogue(self):
        """A complete vignettes.json entry for the one made-up vignette, so
        these tests see only the problems they are about (the catalogue's
        own checks are in test_catalogue.py)."""
        directory = os.path.dirname(VIGNETTE)
        open(os.path.join(self.repo, directory, "ex01_pvScreenshot.py"), "w").close()
        entry = {
            "title": "Screenshot",
            "summary": "Saves one image.",
            "level": "first steps",
            "tools": {"ParaView": directory},
            "tasks": ["render an image"],
            "data_types": ["polygonal surface"],
            "scale": "laptop",
            "concepts": ["pipeline"],
            "synonyms": ["picture"],
            "thumbnail": None,
            "run": {"ParaView": {"local": "pvbatch ex01_pvScreenshot.py"}},
        }
        with open(os.path.join(self.repo, "vignettes.json"), "w") as fh:
            json.dump({"ex01": entry}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, config, document, raw=None):
        path = os.path.join(VIGNETTE, "performance_metrics_{0}.json".format(config))
        with open(os.path.join(self.repo, path), "w", encoding="utf-8") as fh:
            fh.write(raw if raw is not None else json.dumps(document, indent=4))
        return path

    def describe(self, **entries):
        os.makedirs(os.path.join(self.repo, "Testing"), exist_ok=True)
        with open(os.path.join(self.repo, "Testing", "machines.json"), "w") as fh:
            json.dump(entries, fh)

    def problems(self, path, base=None):
        return cs.check_file(self.repo, path, base, now=NOW)

    def test_a_good_file_passes(self):
        path = self.write("mycluster-cpu", {"2026-11-22T10:00:00.5": record()})
        self.assertEqual(self.problems(path), [])

    def test_structure(self):
        path = self.write("mycluster-cpu", None, raw="{not json")
        self.assertIn("does not parse", self.problems(path)[0])
        path = self.write("mycluster-cpu", [record()])
        self.assertIn("not a JSON object", self.problems(path)[0])
        path = self.write("mycluster-cpu", None, raw="null")
        self.assertIn("not a JSON object", self.problems(path)[0])
        path = self.write(
            "mycluster-cpu",
            {
                "yesterday": record(),
                "2026-02-30T10:00:00": record(),
                "2026-11-22T10:00:00.123": record(),
                "2026-11-22T10:00:00": record(test_name="ex02_pvAnimation"),
                "2026-11-22T11:00:00": "a string",
            },
        )
        found = " | ".join(self.problems(path))
        self.assertIn("[yesterday]: key is not an ISO-8601 timestamp", found)
        self.assertIn("[2026-02-30T10:00:00]: key is not", found)
        self.assertNotIn("[2026-11-22T10:00:00.123]: key", found)
        self.assertIn("test_name 'ex02_pvAnimation'", found)
        self.assertIn("record is not an object", found)

    def test_configuration_names(self):
        self.assertIsNone(cs.name_problem("mycluster-egl-a100"))
        self.assertIn("letters, digits", cs.name_problem("my cluster"))
        self.assertIn("looks like a host name", cs.name_problem("node7.example.org"))
        # A host already given a public name in dashboard.PUBLIC_NAMES.
        self.assertIsNone(cs.name_problem("KW61316.kaust.edu.sa"))
        path = self.write("login1.example.org", {"2026-11-22T10:00:00": record()})
        self.assertIn("looks like a host name", self.problems(path)[0])

    def test_new_records_only_against_base(self):
        old = {"2026-01-01T00:00:00": record(metrics_schema=None, run_id=None)}
        path = self.write("mycluster-cpu", old)
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "base")
        new = dict(old)
        new["2026-11-22T10:00:00"] = record(
            metrics_schema=4, run_id="", execution_time="3", run_succeeded=None
        )
        self.write("mycluster-cpu", new)
        found = self.problems(path, base="HEAD")
        # The old record is not judged by today's rules; the new one is.
        self.assertFalse(any("2026-01-01" in p for p in found), found)
        joined = " | ".join(found)
        for text in (
            "metrics_schema 4",
            "no run_id",
            "execution_time is not a number",
            "run_succeeded is not true or false",
        ):
            self.assertIn(text, joined)
        # Without a base only the structure is checked.
        self.assertEqual(self.problems(path), [])

    def test_a_file_new_to_the_base_is_all_new(self):
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-qm", "empty", "--allow-empty")
        path = self.write("mycluster-cpu", {"2026-11-22T10:00:00": record(run_id=None)})
        self.assertIn("no run_id", self.problems(path, base="HEAD")[0])

    def test_host_name_fallback_and_future(self):
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-qm", "empty", "--allow-empty")
        path = self.write(
            "cn01",
            {
                "2026-11-22T10:00:00": record(),
                "2027-01-01T00:00:00": record(),
            },
        )
        joined = " | ".join(self.problems(path, base="HEAD"))
        self.assertIn("the configuration is the host name 'cn01'", joined)
        self.assertIn("[2027-01-01T00:00:00]: timestamp is in the future", joined)

    def test_baseline_directory_names(self):
        site = os.path.join(self.repo, VIGNETTE, "Baseline", "node7.example.org")
        os.makedirs(site)
        self.assertEqual(cs.baseline_problems(self.repo), [])  # no image yet
        open(os.path.join(site, "ex01.png"), "w").close()
        self.assertIn("looks like a host name", cs.baseline_problems(self.repo)[0])

    def test_a_misplaced_file_is_found(self):
        stray = os.path.join("ParaView_Vignettes", "ex01_pvScreenshot")
        with open(
            os.path.join(self.repo, stray, "performance_metrics_mycluster-cpu.json"),
            "w",
        ) as fh:
            json.dump({"2026-11-22T10:00:00": record()}, fh)
        files = cs.history_files(self.repo)
        self.assertEqual(
            files, [os.path.join(stray, "performance_metrics_mycluster-cpu.json")]
        )
        self.assertIn("so nothing reads it", self.problems(files[0])[0])

    def test_a_bad_file_reports_name_and_parse(self):
        path = self.write("node7.example.org", None, raw="{")
        found = " | ".join(self.problems(path))
        self.assertIn("looks like a host name", found)
        self.assertIn("does not parse", found)

    def test_main_exit_codes(self):
        out = io.StringIO()
        self.describe(**{"mycluster-cpu": machine(), "bad name": machine()})
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.write("mycluster-cpu", {"2026-11-22T10:00:00": record()})
            self.assertEqual(cs.main(["--repo", self.repo]), 0)
            self.write("bad name", {"2026-11-22T10:00:00": record()})
            self.assertEqual(cs.main(["--repo", self.repo]), 1)
        self.assertIn("configuration name 'bad name'", out.getvalue())


class RecordsOnly(Checks):
    """A pull request with records carries nothing else (James, 8 Dec 2026)."""

    def branch(self, *extra):
        self.describe(**{"mycluster-cpu": machine()})
        self.write("mycluster-cpu", {"2026-11-22T10:00:00": record()})
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "base")
        git(self.repo, "branch", "base")
        self.write(
            "mycluster-cpu",
            {"2026-11-22T10:00:00": record(), "2026-11-23T10:00:00": record()},
        )
        for name in extra:
            with open(os.path.join(self.repo, name), "w") as fh:
                fh.write("changed\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "change")
        return cs.changed_paths(self.repo, "base")

    def test_records_alone_pass(self):
        self.assertEqual(cs.mixed_change_problems(self.branch()), [])

    def test_records_with_a_doc_are_refused(self):
        found = cs.mixed_change_problems(self.branch("AGENTS.md"))
        self.assertEqual(len(found), 1)
        self.assertIn("1 history file(s) and 1 other file(s) (AGENTS.md)", found[0])

    def test_main_refuses_a_mixed_branch(self):
        self.branch("notes.md")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(cs.main(["--repo", self.repo, "--base", "base"]), 1)
        self.assertIn("records-only pull request", out.getvalue())

    def test_a_renamed_record_counts_with_another_change(self):
        self.branch()
        old = os.path.join(VIGNETTE, "performance_metrics_mycluster-cpu.json")
        git(self.repo, "mv", old, os.path.join(VIGNETTE, "notes.json"))
        with open(os.path.join(self.repo, "AGENTS.md"), "w") as fh:
            fh.write("changed\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "rename")
        found = cs.mixed_change_problems(cs.changed_paths(self.repo, "base"))
        self.assertEqual(len(found), 1, found)

    def test_an_unknown_base_is_a_problem_not_a_pass(self):
        self.branch("notes.md")
        self.assertIsNone(cs.changed_paths(self.repo, "no-such-base"))
        found = cs.mixed_change_problems(None, "no-such-base")
        self.assertEqual(len(found), 1)
        self.assertIn("records-only check did not run", found[0])

    def test_a_non_ascii_path_is_read_as_is(self):
        # git quotes such paths in --name-only output ("caf\303\251.md")
        # unless -z is given; the quoted text is no path at all.
        paths = self.branch("café.md")
        self.assertIn("café.md", paths)
        found = cs.mixed_change_problems(paths)
        self.assertIn("(café.md)", found[0])

    def test_code_alone_passes(self):
        self.assertEqual(
            cs.mixed_change_problems(["Testing/dashboard.py", "AGENTS.md"]), []
        )

    def test_only_history_files_count_as_records(self):
        self.assertTrue(
            cs.is_history_file(
                "ParaView_Vignettes/ex01_pvScreenshot/Testing/"
                "performance_metrics_ibex-cpu.json"
            )
        )
        for path in (
            "ParaView_Vignettes/ex01_pvScreenshot/Testing/Baseline/a.png",
            "Testing/machines.json",
            "performance_metrics_x.json",
        ):
            with self.subTest(path=path):
                self.assertFalse(cs.is_history_file(path))


class MachineDescriptions(Checks):
    """Every configuration with results has a complete machines.json entry."""

    def test_results_without_a_description_fail(self):
        self.write("mycluster-cpu", {"2026-11-22T10:00:00": record()})
        problems = cs.machine_problems(self.repo, {"mycluster-cpu"})
        self.assertEqual(len(problems), 1)
        self.assertIn("has results but no entry", problems[0])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(cs.main(["--repo", self.repo]), 1)
        self.describe(**{"mycluster-cpu": machine()})
        self.assertEqual(cs.machine_problems(self.repo, {"mycluster-cpu"}), [])
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(cs.main(["--repo", self.repo]), 0)

    def test_every_required_field_is_checked(self):
        for key in cs.machines.REQUIRED_KEYS:
            entry = machine()
            del entry[key]
            self.describe(**{"mycluster-cpu": entry})
            problems = cs.machine_problems(self.repo, {"mycluster-cpu"})
            self.assertTrue(
                any("missing '{0}'".format(key) in p for p in problems), key
            )

    def test_field_types(self):
        cases = {
            "logical_cpus": "192",
            "smt": "no",
            "energy": "none",
            "tools": ["Blender"],
            "site": "Mars",
            "summary": "  ",
        }
        for key, bad in cases.items():
            self.describe(**{"mycluster-cpu": machine(**{key: bad})})
            self.assertTrue(cs.machine_problems(self.repo, {"mycluster-cpu"}), key)

    def test_a_retired_configuration_may_leave_numbers_null(self):
        entry = machine(logical_cpus=None, memory_gb=None)
        self.describe(**{"mycluster-cpu": entry})
        self.assertTrue(cs.machine_problems(self.repo, {"mycluster-cpu"}))
        with open(
            os.path.join(self.repo, "Testing", "retired_configurations.json"), "w"
        ) as fh:
            json.dump({"mycluster-cpu": {"since": "2026-11-01"}}, fh)
        self.assertEqual(cs.machine_problems(self.repo, {"mycluster-cpu"}), [])

    def test_a_disagreeing_record_is_a_note_not_a_failure(self):
        self.describe(**{"mycluster-cpu": machine(gpu="1 x NVIDIA A100-SXM4-80GB")})
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "base")
        info = {
            "node": "cn01",
            "logical_cpus": 64,
            "gpus": [{"name": "NVIDIA L40"}],
        }
        path = self.write(
            "mycluster-cpu", {"2026-11-22T10:00:00": record(machine_info=info)}
        )
        notes = cs.machine_notes(self.repo, path, "HEAD")
        self.assertEqual(len(notes), 2)
        self.assertIn("64 logical CPUs", notes[0])
        self.assertIn("NVIDIA L40", notes[1])
        same = {
            "node": "cn01",
            "logical_cpus": 192,
            "gpus": [{"name": "NVIDIA A100-SXM4-80GB"}],
        }
        self.write("mycluster-cpu", {"2026-11-22T10:00:00": record(machine_info=same)})
        self.assertEqual(cs.machine_notes(self.repo, path, "HEAD"), [])

    def test_a_malformed_entry_fails_without_crashing_the_notes(self):
        self.describe(**{"mycluster-cpu": "invalid"})
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "base")
        path = self.write("mycluster-cpu", {"2026-11-22T10:00:00": record()})
        self.assertEqual(cs.machine_notes(self.repo, path, "HEAD"), [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(cs.main(["--repo", self.repo, "--base", "HEAD"]), 1)
        self.assertIn("entry is not an object", out.getvalue())


class RealRepository(unittest.TestCase):
    def test_the_committed_records_pass(self):
        repo = cs.REPO_ROOT
        problems = []
        for path in cs.history_files(repo):
            problems.extend(cs.check_file(repo, path))
        problems.extend(cs.baseline_problems(repo))
        configs = {
            os.path.basename(p)[len(cs.PREFIX) : -len(".json")]
            for p in cs.history_files(repo)
        }
        problems.extend(cs.machine_problems(repo, configs))
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
