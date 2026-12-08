#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_vignette_headers.py -- every vignette opens with what it teaches
#
#   python3 -m unittest -v Testing/test_vignette_headers.py
#
# The vignettes are for teaching first and regression second (AGENTS.md,
# "What this repository is"). The September additions opened with the failure
# they guard against, so a reader met "why this exists" before learning what
# the script shows (#180). This fails when a vignette's header does not open
# with a WHAT YOU WILL LEARN section, with at least one item, straight after
# its title.
#
# It also pins the property that made adding those sections safe: the
# dashboard compares only runs of the same vignette code, and code_digest
# ignores comments and docstrings, so a header edit does not start a
# vignette's history again.
#
# Standard library only, so it runs on a bare runner.
#
import glob
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import dashboard  # noqa: E402

TITLE = re.compile(r"# (ex|gs)\d\d_\w+ +-- ")


def vignette_scripts():
    """The main script of every ParaView and VisIt vignette (helpers such as
    ex11_make_state.py are left out)."""
    out = []
    for suite in ("ParaView_Vignettes", "VisIt_Vignettes"):
        for directory in sorted(glob.glob(os.path.join(ROOT, suite, "ex[0-9][0-9]_*"))):
            scripts = [
                p
                for p in sorted(glob.glob(os.path.join(directory, "ex[0-9][0-9]_*.py")))
                if "make_state" not in os.path.basename(p)
            ]
            out.extend(scripts)
    # The Gray-Scott in situ vignettes (#170) have no single script: the
    # lesson is a settings file plus an actions file, and the validator,
    # which owns the verdict, carries the header.
    out.extend(
        sorted(
            glob.glob(
                os.path.join(
                    ROOT, "In_Situ_Vignettes", "gs[0-9][0-9]_*", "gs*_validate.py"
                )
            )
        )
    )
    return out


def header(path):
    """The leading comment block of a script, one line per item."""
    lines = []
    with open(path) as handle:
        for line in handle:
            if not line.startswith("#"):
                break
            lines.append(line.rstrip("\n"))
    return lines


class VignetteHeaders(unittest.TestCase):
    def test_finds_every_vignette(self):
        self.assertEqual(len(vignette_scripts()), 34)

    def test_header_opens_with_what_you_will_learn(self):
        for path in vignette_scripts():
            name = os.path.relpath(path, ROOT)
            with self.subTest(vignette=name):
                lines = header(path)
                title = next(
                    (i for i, line in enumerate(lines) if TITLE.match(line)), None
                )
                self.assertIsNotNone(title, "no '# exNN_name -- summary' title")
                rest = lines[title + 1 :]
                # Title continuation lines, then the first bare "#".
                blank = next(i for i, line in enumerate(rest) if line.rstrip() == "#")
                after = rest[blank + 1 :]
                self.assertEqual(
                    after[0],
                    "# WHAT YOU WILL LEARN",
                    "the first section after the title must be WHAT YOU WILL LEARN",
                )
                items = []
                for line in after[2:]:
                    if line.rstrip() == "#":
                        break
                    items.append(line)
                self.assertTrue(
                    any(item.startswith("#   - ") for item in items),
                    "WHAT YOU WILL LEARN needs at least one '#   - ' item",
                )

    def test_header_edits_keep_the_code_digest(self):
        code = "import os\n\nprint(os.getcwd())\n"
        commented = (
            "#\n# ex99_demo -- a demo\n#\n# WHAT YOU WILL LEARN\n#\n"
            "#   - something\n#\n" + code
        )
        documented = '"""A module docstring."""\n' + code
        self.assertEqual(
            dashboard.code_digest([code]), dashboard.code_digest([commented])
        )
        self.assertEqual(
            dashboard.code_digest([code]), dashboard.code_digest([documented])
        )
        self.assertNotEqual(
            dashboard.code_digest([code]),
            dashboard.code_digest([code.replace("getcwd", "getpid")]),
        )


if __name__ == "__main__":
    unittest.main()
