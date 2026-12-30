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


# Where a list of numbers may end: the next option, a shell operator, a
# redirection, a comment or a closing quote of an echo.
_LIST_END = re.compile(r"^(--?\w|[|;&<>#)]|\d*>)")


def numbers_after(rest, where):
    """The test numbers at the start of `rest` (shell whitespace, tabs
    included), up to the next option or shell operator. Anything else there
    is refused rather than read as the end of the list: "0 1 2x" or a typo
    must not pass as "0 1"."""
    numbers = []
    for word in rest.split():
        attached = re.match(r"^(\d+)[;&|)]", word)  # "5;" ends the list too
        if word.isdigit():
            numbers.append(int(word))
        elif attached:
            numbers.append(int(attached.group(1)))
            break
        elif _LIST_END.match(word):
            break
        else:
            raise ValueError(
                "{0}: cannot read the test list at {1!r}".format(where, word)
            )
    return numbers


def listed_tests(repo, script):
    """{tool: [numbers named by --test_number, in every invocation]}.

    A `${TESTS:-0 1 2}` default counts as its default; a bare `$TESTS` (the
    caller's own selection) and an invocation with no --test_number (which
    runs everything) name nothing. Raises ValueError for a list it cannot
    read."""
    with open(os.path.join(repo, script), encoding="utf-8") as handle:
        text = handle.read().replace("\\\n", " ")
    result = {}
    for line in text.splitlines():
        if "test_suite.py" not in line or line.lstrip().startswith("#"):
            continue
        match = re.search(r"--test_number\s+(.*)", line)
        if not match:
            continue
        rest = match.group(1)
        default = re.match(r"\$\{TESTS:-([^}]*)\}", rest)
        if default:
            rest = default.group(1)
        elif rest.startswith("$"):
            continue  # the caller's own selection
        result.setdefault(_tool_of(line, script), []).extend(
            numbers_after(rest, script)
        )
    return result


def problems(repo):
    """Every list that misses, repeats or invents a vignette."""
    found = []
    for script in scripts_with_lists(repo):
        try:
            listed = listed_tests(repo, script)
        except ValueError as exc:
            found.append(str(exc))
            continue
        left_out = DELIBERATELY_LEFT_OUT.get(script, {})
        for tool, numbers in sorted(listed.items()):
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
    match = re.search(r"prepare_machine\.py[^\n]*--tests\s+([^\n]*)", text)
    if not match:
        return []
    try:
        prepared = set(numbers_after(match.group(1), script))
    except ValueError as exc:
        return [str(exc)]
    run = set(listed_tests(repo, script).get("VisIt", []))
    if prepared != run:
        return [
            "{0}: prepare_machine --tests {1} but the suite runs {2}".format(
                script, sorted(prepared), sorted(run)
            )
        ]
    return []


DOCS = ("Testing/RUNBOOK.md", "Testing/LOCAL_VALIDATION.md")


def doc_list_problems(repo):
    """Every "everything except ex11" recipe in the documents must name every
    vignette but ex11. A list of ten or more numbers is taken for one; a
    shorter list picks a few on purpose."""
    found = []
    for doc in DOCS:
        with open(os.path.join(repo, doc), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        for number, line in enumerate(lines, 1):
            match = re.search(r"--test_number\s+(\d.*)", line)
            if not match:
                continue
            named = numbers_after(match.group(1).rstrip("\\"), doc)
            expected = vignette_numbers(repo, "ParaView") - {11}
            if len(named) >= 10 and set(named) != expected:
                found.append("{0}:{1}: runs {2}".format(doc, number, named))
    return found


class DocumentedLists(unittest.TestCase):
    def test_the_recipes_run_every_vignette(self):
        # Fourteen recipes still ended at ex12 on 28 Dec 2026, after ex13,
        # ex14 and ex15 had been added.
        self.assertEqual(
            vignette_numbers(REPO, "ParaView"), vignette_numbers(REPO, "VisIt")
        )
        self.assertEqual(doc_list_problems(REPO), [])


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


class ListParsing(unittest.TestCase):
    def test_tabs_separate_numbers(self):
        self.assertEqual(numbers_after("0 1\t2\t 3 --timeout 9", "x"), [0, 1, 2, 3])

    def test_a_list_ends_at_an_option_or_operator(self):
        self.assertEqual(numbers_after("4 5; echo done", "x"), [4, 5])
        self.assertEqual(numbers_after("4 5 2>&1 | tee log", "x"), [4, 5])

    def test_an_unreadable_word_is_refused_not_dropped(self):
        with self.assertRaises(ValueError):
            numbers_after("0 1 2x 3", "x")

    def test_a_tab_list_naming_a_missing_vignette_is_caught(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        for suite in SUITE_DIRS.values():
            for n in range(4):
                os.makedirs(os.path.join(root, suite, "ex{0:02d}_x".format(n)))
        os.makedirs(os.path.join(root, "Testing"))
        with open(os.path.join(root, "Testing", "a_visit_suite.sbat"), "w") as h:
            h.write("python test_suite.py $COMMON --test_number 0 1 2 3\t99\n")
        self.assertTrue(
            any("ex99, which does not exist" in p for p in problems(root)),
            problems(root),
        )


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
