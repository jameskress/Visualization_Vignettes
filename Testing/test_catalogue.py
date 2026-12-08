#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_catalogue.py -- every vignette has a complete vignettes.json entry
#
# The catalogue is what the site's "Find a vignette" page and people's AI
# assistants search (#171). A vignette without an entry cannot be found, so
# check_submission.py refuses one; these tests prove each refusal on a small
# made-up repository, then check the real one.
#
# Author: James Kress, <james@jameskress.com>

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import catalogue  # noqa: E402
import check_submission  # noqa: E402


def good_entry():
    return {
        "title": "Read your data",
        "summary": "Reads three files and checks what was read.",
        "level": "first steps",
        "tools": {
            "ParaView": "ParaView_Vignettes/ex13_pvReadYourData",
            "VisIt": "VisIt_Vignettes/ex13_visitReadYourData",
        },
        "tasks": ["read raw binary"],
        "data_types": ["structured grid"],
        "scale": "laptop",
        "concepts": ["byte order"],
        "synonyms": ["import"],
        "thumbnail": "ParaView_Vignettes/ex13_pvReadYourData/Testing/Baseline/a.png",
        "run": {
            "ParaView": {
                "local": "pvbatch ex13_pvReadYourData.py",
                "ibex": "sbatch ex13_ibex_runScript.sbat",
            },
            "VisIt": {
                "local": "visit -noconfig -cli -nowin -s ex13_visitReadYourData.py"
            },
        },
    }


class MadeUpRepository(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        pv = os.path.join(self.root, "ParaView_Vignettes", "ex13_pvReadYourData")
        vi = os.path.join(self.root, "VisIt_Vignettes", "ex13_visitReadYourData")
        os.makedirs(os.path.join(pv, "Testing", "Baseline"))
        os.makedirs(vi)
        for path in (
            os.path.join(pv, "ex13_pvReadYourData.py"),
            os.path.join(pv, "ex13_ibex_runScript.sbat"),
            os.path.join(pv, "Testing", "Baseline", "a.png"),
            os.path.join(vi, "ex13_visitReadYourData.py"),
        ):
            open(path, "w").close()

    def write(self, document):
        with open(os.path.join(self.root, catalogue.CATALOGUE_FILE), "w") as handle:
            json.dump(document, handle)

    def assertRefused(self, document, fragment):
        self.write(document)
        found = catalogue.problems(self.root)
        self.assertTrue(
            any(fragment in line for line in found),
            "expected a problem mentioning {0!r}, got {1}".format(fragment, found),
        )

    def test_a_complete_entry_passes(self):
        self.write({"_about": "test", "ex13": good_entry()})
        self.assertEqual(catalogue.problems(self.root), [])

    def test_a_vignette_without_an_entry_is_refused(self):
        self.assertRefused({"_about": "test"}, "no entry for ex13")

    def test_no_catalogue_at_all_is_refused(self):
        self.assertTrue(
            any("no entry for ex13" in p for p in catalogue.problems(self.root))
        )

    def test_each_missing_field_is_refused(self):
        for key in catalogue.REQUIRED_KEYS:
            with self.subTest(field=key):
                entry = good_entry()
                del entry[key]
                self.assertRefused({"ex13": entry}, "missing field '{0}'".format(key))

    def test_an_empty_list_is_refused(self):
        entry = good_entry()
        entry["synonyms"] = []
        self.assertRefused({"ex13": entry}, "'synonyms' must be a non-empty list")

    def test_a_level_outside_the_set_is_refused(self):
        entry = good_entry()
        entry["level"] = "expert"
        self.assertRefused({"ex13": entry}, "level 'expert'")

    def test_a_tool_directory_left_out_is_refused(self):
        entry = good_entry()
        del entry["tools"]["VisIt"]
        del entry["run"]["VisIt"]
        self.assertRefused(
            {"ex13": entry}, "does not list VisIt_Vignettes/ex13_visitReadYourData"
        )

    def test_a_missing_thumbnail_is_refused(self):
        entry = good_entry()
        entry[
            "thumbnail"
        ] = "ParaView_Vignettes/ex13_pvReadYourData/Testing/Baseline/b.png"
        self.assertRefused({"ex13": entry}, "thumbnail")

    def test_a_null_thumbnail_is_allowed(self):
        entry = good_entry()
        entry["thumbnail"] = None
        self.write({"ex13": entry})
        self.assertEqual(catalogue.problems(self.root), [])

    def test_a_run_command_naming_a_missing_script_is_refused(self):
        entry = good_entry()
        entry["run"]["ParaView"]["shaheen"] = "sbatch ex13_shaheen_runScript.sbat"
        self.assertRefused({"ex13": entry}, "names ex13_shaheen_runScript.sbat")

    def test_a_script_from_the_current_directory_is_checked(self):
        entry = good_entry()
        entry["run"]["ParaView"]["local"] = "pvbatch ./missing.py"
        self.assertRefused({"ex13": entry}, "names missing.py")

    def test_a_repository_wrapper_is_not_checked(self):
        entry = good_entry()
        entry["run"]["ParaView"][
            "local"
        ] = "../../Scripts/run_with_display.sh pvbatch ./ex13_pvReadYourData.py"
        self.write({"ex13": entry})
        self.assertEqual(catalogue.problems(self.root), [])

    def test_a_directory_that_is_not_text_is_reported_not_raised(self):
        for bad in (["ParaView_Vignettes/ex13_pvReadYourData"], None):
            with self.subTest(directory=bad):
                entry = good_entry()
                entry["tools"]["ParaView"] = bad
                self.assertRefused({"ex13": entry}, "directory must be text")

    def test_a_visit_command_without_noconfig_is_refused(self):
        entry = good_entry()
        entry["run"]["VisIt"][
            "local"
        ] = "visit -cli -nowin -s ex13_visitReadYourData.py"
        self.assertRefused({"ex13": entry}, "VisIt local command must pass -noconfig")

    def test_a_path_qualified_visit_without_noconfig_is_refused(self):
        entry = good_entry()
        entry["run"]["VisIt"][
            "local"
        ] = "/opt/visit/bin/visit -cli -nowin -s ex13_visitReadYourData.py"
        self.assertRefused({"ex13": entry}, "VisIt local command must pass -noconfig")

    def test_an_sbatch_visit_recipe_needs_no_noconfig(self):
        entry = good_entry()
        entry["run"]["VisIt"]["ibex"] = "sbatch ex13_ibex_runScript.sbat"
        open(
            os.path.join(
                self.root,
                "VisIt_Vignettes",
                "ex13_visitReadYourData",
                "ex13_ibex_runScript.sbat",
            ),
            "w",
        ).close()
        self.write({"ex13": entry})
        self.assertEqual(catalogue.problems(self.root), [])

    def test_a_tool_without_a_local_command_is_refused(self):
        entry = good_entry()
        entry["run"]["VisIt"] = {
            "ibex": "visit -cli -nowin -s ex13_visitReadYourData.py"
        }
        self.assertRefused({"ex13": entry}, "needs at least a 'local' run command")

    def test_an_entry_without_a_directory_is_refused(self):
        self.assertRefused(
            {"ex13": good_entry(), "ex99": good_entry()},
            "ex99 has no vignette directory",
        )

    def test_an_entry_that_is_not_an_object_is_refused(self):
        self.assertRefused({"ex13": "todo"}, "the entry must be an object")

    def test_an_in_situ_gs_vignette_needs_an_entry_too(self):
        os.makedirs(
            os.path.join(self.root, "In_Situ_Vignettes", "gs01_firstInSituImage")
        )
        self.assertRefused({"ex13": good_entry()}, "no entry for gs01")

    def test_a_catalogue_that_does_not_parse_is_refused(self):
        with open(os.path.join(self.root, catalogue.CATALOGUE_FILE), "w") as handle:
            handle.write("{not json")
        self.assertTrue(
            any("does not parse" in p for p in catalogue.problems(self.root))
        )

    def test_check_submission_reports_catalogue_problems(self):
        self.write({"_about": "test"})
        self.assertNotEqual(check_submission.main(["--repo", self.root]), 0)


class RealRepository(unittest.TestCase):
    def test_every_vignette_has_a_complete_entry(self):
        self.assertEqual(catalogue.problems(), [])


if __name__ == "__main__":
    unittest.main()
