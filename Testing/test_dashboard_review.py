"""Display bugs found in the 13 Dec 2026 review of the published site."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dashboard  # noqa: E402
import speed_index  # noqa: E402


class ExemptGate(unittest.TestCase):
    """ex08 on a CPU-only machine passes as exempt, but its row read
    "pass" beside "Numeric FAIL" with no reason given."""

    verdicts = {"passed": True, "gpu_exempt": True, "image": "PASS", "numeric": "FAIL"}

    def test_an_exempt_failure_says_why(self):
        text = dashboard.verdict_text(self.verdicts, "numeric")
        self.assertNotEqual(text, "FAIL")
        self.assertIn("exempt", text)

    def test_other_gates_are_unchanged(self):
        self.assertEqual(dashboard.verdict_text(self.verdicts, "image"), "PASS")
        self.assertEqual(
            dashboard.verdict_text({"passed": False, "numeric": "FAIL"}, "numeric"),
            "FAIL",
        )


class PValue(unittest.TestCase):
    """The biggest-changes table printed p = 0.000."""

    def test_small_p_is_bounded_not_zero(self):
        self.assertEqual(dashboard.p_text(0.00004), "&lt;0.001")
        self.assertEqual(dashboard.p_text(0.0431), "0.043")


class SpeedIndexKey(unittest.TestCase):
    """The key gave "(12 of 13)" as its example while every row had 16."""

    def test_key_names_no_fixed_vignette_count(self):
        self.assertNotIn("12 of 13", speed_index.BLOCK)
        self.assertNotIn("13 vignettes", speed_index.BLOCK)


class SharedUnit(unittest.TestCase):
    """Vignette pages put render01's peak memory in GB beside every other
    machine's in MB, so the panels could not be read against each other."""

    def points(self, values):
        return [
            ("2026-12-0%dT00:00:00" % (i + 1), "6.2.1", v, None)
            for i, v in enumerate(values)
        ]

    def test_panels_can_share_one_unit(self):
        style = dashboard.VersionStyle(["6.2.1"])
        small = self.points([500.0, 600.0])
        _, alone = dashboard.svg_run_chart("Peak memory", "MB", small, style, {}, [])
        _, shared = dashboard.svg_run_chart(
            "Peak memory", "MB", small, style, {}, [], unit_values=[600.0, 3000.0]
        )
        self.assertEqual(alone, "MB")
        self.assertEqual(shared, "GB")


class LatestBars(unittest.TestCase):
    """The fastest-machine chart drew its bars from 8 px left of zero, into
    the machine names, and labelled only 0 and 50 on a 94 s axis."""

    runs = [
        ("ibex-cpu", 52.2, "2026-12-07T00:00:00"),
        ("ibex-egl-gtx1080ti", 94.0, "2026-12-07T00:00:00"),
    ]

    def test_bars_start_at_zero(self):
        import re

        svg = dashboard.svg_latest_bars(self.runs)
        zero = re.search(r"<text x='([\d.]+)'[^>]*>0</text>", svg).group(1)
        for x in re.findall(r"<rect class='s\d' x='([\d.]+)'", svg):
            self.assertAlmostEqual(float(x), float(zero))

    def test_axis_has_enough_ticks(self):
        import re

        svg = dashboard.svg_latest_bars(self.runs)
        ticks = re.findall(r"text-anchor='middle'>([\d.]+)</text>", svg)
        self.assertGreaterEqual(len(ticks), 4)


class MainGuardLast(unittest.TestCase):
    """Classes appended below `if __name__ == "__main__"` are skipped when a
    test file is run directly (CodeRabbit, #271)."""

    def test_every_test_file_ends_with_its_main_guard(self):
        import ast
        import glob

        late = []
        for path in sorted(
            glob.glob(os.path.join(os.path.dirname(__file__), "test_*.py"))
        ):
            with open(path, encoding="utf-8") as fh:
                body = ast.parse(fh.read()).body
            guards = [
                i
                for i, node in enumerate(body)
                if isinstance(node, ast.If) and "__main__" in ast.dump(node.test)
            ]
            if guards and guards[-1] != len(body) - 1:
                late.append(os.path.basename(path))
        self.assertEqual(late, [])


if __name__ == "__main__":
    unittest.main()
