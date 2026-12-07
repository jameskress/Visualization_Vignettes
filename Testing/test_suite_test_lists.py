#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_suite_test_lists.py -- every script that names its tests runs them all
#
# The cluster suite scripts, the workstation recorder and the CI scripts each
# spell out which vignettes to run (`--test_number 0 1 2 ...`), because ex11
# must run on its own under a virtual display. Adding a vignette therefore
# means editing every one of those lists, and a list that is missed does not
# fail: that site simply never runs the new vignette, and its dashboard column
# stays empty. ex13 nearly went out with a log line that still said "tests 0
# to 10, 12"; these tests make a missed list itself a failure.
#
# A script may leave a vignette out on purpose (CI cannot run every one), but
# only through DELIBERATELY_LEFT_OUT below, with the reason beside it.
#
# Author: James Kress, <james@jameskress.com>

import os
import re
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

SUITE_DIRS = {"ParaView": "ParaView_Vignettes", "VisIt": "VisIt_Vignettes"}

# script (relative to the repository): {tool: {vignette number: reason}}
DELIBERATELY_LEFT_OUT = {
    ".github/scripts/ci_paraview.sh": {
        "ParaView": {
            5: "font rasterization under llvmpipe differs from the GPU baseline "
            "by 1.8-3.5% (see the comment in the script)",
        },
    },
    ".github/scripts/ci_visit.sh": {
        "VisIt": {
            2: "a long animation, several minutes under llvmpipe",
            4: "a long animation, several minutes under llvmpipe",
            5: "its text annotation does not survive a change of font rasterizer",
            9: "its datasets are written by pvbatch, and the image has no ParaView",
            12: "its datasets are written by pvbatch, and the image has no ParaView",
        },
    },
}


def vignette_numbers(repo, tool):
    """Every exNN number in a tool's vignette directory."""
    base = os.path.join(repo, SUITE_DIRS[tool])
    found = set()
    for name in os.listdir(base):
        match = re.match(r"^ex(\d\d)_\w+$", name)
        if match and os.path.isdir(os.path.join(base, name)):
            found.add(int(match.group(1)))
    return found


def scripts_with_lists(repo):
    """Relative paths of every script that runs the suite with a test list."""
    paths = []
    testing = os.path.join(repo, "Testing")
    for name in sorted(os.listdir(testing)):
        if name.endswith("_suite.sbat") or name == "record_local_run.sh":
            paths.append("Testing/" + name)
    for name in ("ci_paraview.sh", "ci_visit.sh"):
        if os.path.isfile(os.path.join(repo, ".github", "scripts", name)):
            paths.append(".github/scripts/" + name)
    return paths


def _tool_of(invocation, script):
    match = re.search(r"--test_type\s+(ParaView|VisIt)", invocation)
    if match:
        return match.group(1)
    name = os.path.basename(script).lower()
    if "visit" in name:
        return "VisIt"
    if "pv" in name or "paraview" in name:
        return "ParaView"
    raise ValueError("cannot tell which tool {0} runs".format(script))


def listed_tests(repo, script):
    """{tool: [numbers named by --test_number, in every invocation]}.

    A `${TESTS:-0 1 2}` default counts as its default; a bare `$TESTS` (the
    caller's own selection) and an invocation with no --test_number (which
    runs everything) name nothing."""
    with open(os.path.join(repo, script), encoding="utf-8") as handle:
        text = handle.read().replace("\\\n", " ")
    result = {}
    for line in text.splitlines():
        if "test_suite.py" not in line or line.lstrip().startswith("#"):
            continue
        match = re.search(r"--test_number\s+(\$\{TESTS:-([\d ]+)\}|[\d ]+)", line)
        if not match:
            continue
        numbers = match.group(2) if match.group(2) is not None else match.group(1)
        result.setdefault(_tool_of(line, script), []).extend(
            int(n) for n in numbers.split()
        )
    return result


def problems(repo):
    """Every list that misses, repeats or invents a vignette."""
    found = []
    for script in scripts_with_lists(repo):
        left_out = DELIBERATELY_LEFT_OUT.get(script, {})
        for tool, numbers in sorted(listed_tests(repo, script).items()):
            expected = vignette_numbers(repo, tool) - set(left_out.get(tool, {}))
            named = set(numbers)
            for n in sorted(expected - named):
                found.append(
                    "{0}: never runs {1} ex{2:02d} (add it to its --test_number "
                    "list, or to DELIBERATELY_LEFT_OUT with a reason)".format(
                        script, tool, n
                    )
                )
            for n in sorted(named - vignette_numbers(repo, tool)):
                found.append(
                    "{0}: runs {1} ex{2:02d}, which does not exist".format(
                        script, tool, n
                    )
                )
            for n in sorted(set(left_out.get(tool, {})) & named):
                found.append(
                    "{0}: runs {1} ex{2:02d}, which DELIBERATELY_LEFT_OUT says it "
                    "leaves out".format(script, tool, n)
                )
            for n in sorted({n for n in numbers if numbers.count(n) > 1}):
                found.append("{0}: runs {1} ex{2:02d} twice".format(script, tool, n))
    return found


def prepare_machine_problems(repo):
    """ci_visit.sh's prepare_machine --tests must match the tests it runs."""
    script = ".github/scripts/ci_visit.sh"
    path = os.path.join(repo, script)
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as handle:
        # Join backslash continuations first, as listed_tests() does: a
        # --tests on a continued line would otherwise read as no list at all.
        text = handle.read().replace("\\\n", " ")
    match = re.search(r"prepare_machine\.py[^\n]*--tests\s+([\d ]+)", text)
    if not match:
        return []
    prepared = {int(n) for n in match.group(1).split()}
    run = set(listed_tests(repo, script).get("VisIt", []))
    if prepared != run:
        return [
            "{0}: prepare_machine --tests {1} but the suite runs {2}".format(
                script, sorted(prepared), sorted(run)
            )
        ]
    return []


class MadeUpRepository(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        for tool, suite in SUITE_DIRS.items():
            for n in range(4):
                os.makedirs(os.path.join(self.root, suite, "ex{0:02d}_x".format(n)))
        os.makedirs(os.path.join(self.root, "Testing"))

    def script(self, name, body):
        with open(os.path.join(self.root, "Testing", name), "w") as handle:
            handle.write(body)

    def test_a_complete_list_passes(self):
        self.script(
            "a_visit_suite.sbat",
            "python test_suite.py $COMMON --test_number 0 2 3\n"
            "run_with_display.sh python test_suite.py $COMMON --test_number 1\n",
        )
        self.assertEqual(problems(self.root), [])

    def test_a_vignette_missing_from_a_list_is_refused(self):
        self.script(
            "a_visit_suite.sbat", "python test_suite.py $COMMON --test_number 0 1 2\n"
        )
        self.assertTrue(
            any("never runs VisIt ex03" in p for p in problems(self.root)),
            problems(self.root),
        )

    def test_a_tests_default_counts_and_a_bare_tests_does_not(self):
        self.script(
            "a_pv_suite.sbat",
            "python test_suite.py ../ --test_type ParaView \\\n"
            "  --test_number ${TESTS:-0 1 2} --timeout 1800\n",
        )
        self.script(
            "b_visit_suite.sbat",
            "python test_suite.py $COMMON --test_number $TESTS\n"
            "python test_suite.py $COMMON --test_number 0 1 2 3\n",
        )
        self.assertEqual(
            problems(self.root),
            [
                "Testing/a_pv_suite.sbat: never runs ParaView ex03 (add it to its "
                "--test_number list, or to DELIBERATELY_LEFT_OUT with a reason)"
            ],
        )

    def test_a_vignette_run_twice_is_refused(self):
        self.script(
            "a_visit_suite.sbat",
            "python test_suite.py $COMMON --test_number 0 1 2 3\n"
            "python test_suite.py $COMMON --test_number 1\n",
        )
        self.assertTrue(any("VisIt ex01 twice" in p for p in problems(self.root)))

    def test_a_vignette_that_does_not_exist_is_refused(self):
        self.script(
            "a_visit_suite.sbat",
            "python test_suite.py $COMMON --test_number 0 1 2 3 4\n",
        )
        self.assertTrue(
            any("ex04, which does not exist" in p for p in problems(self.root))
        )

    def test_a_script_without_a_list_names_nothing(self):
        self.script(
            "record_local_run.sh",
            "python3 test_suite.py ../ --test_type ParaView --timeout 1800\n",
        )
        self.assertEqual(problems(self.root), [])


class PrepareMachineList(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        os.makedirs(os.path.join(self.root, ".github", "scripts"))

    def write(self, body):
        path = os.path.join(self.root, ".github", "scripts", "ci_visit.sh")
        with open(path, "w") as handle:
            handle.write(body)

    def test_a_continued_prepare_line_is_read(self):
        self.write(
            "python3 Testing/prepare_machine.py \\\n"
            "    --tests 0 1 14\n"
            "python test_suite.py $COMMON --test_number 0 1 14 15\n"
        )
        found = prepare_machine_problems(self.root)
        self.assertEqual(len(found), 1, found)
        self.assertIn("[0, 1, 14]", found[0])

    def test_matching_lists_pass(self):
        self.write(
            "python3 Testing/prepare_machine.py --tests 0 15\n"
            "python test_suite.py $COMMON --test_number 0 15\n"
        )
        self.assertEqual(prepare_machine_problems(self.root), [])


class RealRepository(unittest.TestCase):
    def test_every_list_runs_every_vignette(self):
        self.assertEqual(problems(REPO), [])

    def test_ci_visit_prepares_what_it_runs(self):
        self.assertEqual(prepare_machine_problems(REPO), [])

    def test_the_scripts_are_found(self):
        found = scripts_with_lists(REPO)
        self.assertIn("Testing/ibex_pv_suite.sbat", found)
        self.assertIn(".github/scripts/ci_visit.sh", found)
        self.assertGreaterEqual(len(found), 9)


if __name__ == "__main__":
    unittest.main()
