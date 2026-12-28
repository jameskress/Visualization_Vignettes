"""Display bugs found in the 13 Dec 2026 review of the published site."""

import datetime
import os
import re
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

    def test_it_claims_nothing_about_the_hardware(self):
        # shaheen3-mesa-ppn renders in software on a node with two L40 GPUs;
        # "this machine has none" was false there (pre-review of #271, 28 Dec
        # 2026). The record knows only that the run used no GPU.
        text = dashboard.verdict_text(self.verdicts, "numeric")
        _, detail = dashboard.status_of({"verdicts": self.verdicts})
        for said in (text, detail):
            self.assertNotIn("machine", said)
            self.assertIn("used none", said)

    def test_the_machine_page_row_shows_the_label(self):
        import test_dashboard_redesign as redesign

        rec = redesign.record("r0", "6.2.1")
        rec["verdicts"] = self.verdicts
        rows = {"ex08_x": [("2026-12-07T00:00:00", rec)]}
        now = datetime.datetime(2026, 12, 8)
        state = dashboard.config_state("ParaView", rows, now)
        html = dashboard.render_tool_section(
            "ParaView", rows, state, dashboard.VersionStyle(["6.2.1"]), []
        )
        self.assertIn("exempt (no GPU used)", html)
        self.assertNotIn("<td>FAIL</td>", html)

    def test_other_gates_are_unchanged(self):
        self.assertEqual(dashboard.verdict_text(self.verdicts, "image"), "PASS")
        self.assertEqual(
            dashboard.verdict_text({"passed": False, "numeric": "FAIL"}, "numeric"),
            "FAIL",
        )


class PValue(unittest.TestCase):
    """The biggest-changes table printed p = 0.000."""

    def test_small_p_is_bounded_not_zero(self):
        self.assertEqual(dashboard.p_text(0.00004), "< 0.001")
        self.assertEqual(dashboard.p_text(0.0431), "0.043")
        self.assertEqual(dashboard.p_text(0.001), "0.001")
        self.assertEqual(dashboard.p_phrase(0.0), "p < 0.001")
        self.assertEqual(dashboard.p_phrase(0.0431), "p = 0.043")

    def test_the_row_tooltip_never_says_zero(self):
        # The table cell said <0.001 while the same row's tooltip still said
        # "p = 0.000" (pre-review of #271, 14 Dec 2026).
        cell = {
            "cls": "real",
            "p": 0.0,
            "agree": True,
            "config": "render01-gpu-A6000",
            "vignette": "ex13_x",
            "old_s": 10.0,
            "new_s": 13.4,
            "n_old": 3,
            "n_new": 3,
            "change": 0.34,
        }
        table = dashboard.render_biggest("ParaView", "6.2.0", [cell])
        self.assertIn("&lt; 0.001</td>", table)
        self.assertNotIn("0.000", table)
        tip = dashboard.cell_tip(cell, "6.2.0", "6.2.1")
        self.assertNotIn("0.000", tip)
        self.assertIn("p < 0.001", tip)
        for cls in ("noise",):
            for agree in (True, False):
                tip = dashboard.cell_tip(dict(cell, cls=cls, agree=agree), "a", "b")
                self.assertNotIn("0.000", tip)


class SpeedIndexKey(unittest.TestCase):
    """The key gave "(12 of 13)" as its example while every row had 16."""

    def test_key_names_no_fixed_vignette_count(self):
        self.assertNotIn("12 of 13", speed_index.BLOCK)
        self.assertNotIn("13 vignettes", speed_index.BLOCK)


class ExemptVerdicts(unittest.TestCase):
    """Only FAIL got the exempt label; ERROR, MISSING OUTPUT and NO BASELINE
    beside "pass" contradicted it the same way."""

    def test_other_verdicts_keep_the_raw_value_after_the_label(self):
        for raw in ("ERROR", "MISSING OUTPUT", "NO BASELINE"):
            text = dashboard.verdict_text(
                {"numeric": raw, "passed": True, "gpu_exempt": True}, "numeric"
            )
            self.assertIn("exempt (no GPU used)", text)
            self.assertIn(raw, text)

    def test_pass_and_unexempt_failures_are_unchanged(self):
        self.assertEqual(
            dashboard.verdict_text(
                {"numeric": "PASS", "passed": True, "gpu_exempt": True}, "numeric"
            ),
            "PASS",
        )
        self.assertEqual(
            dashboard.verdict_text({"numeric": "ERROR", "passed": False}, "numeric"),
            "ERROR",
        )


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

    def test_a_vignette_page_row_uses_one_unit(self):
        # The wiring, not just the chart: metric_panels must pass the whole
        # row's values to every panel.
        import test_dashboard_redesign as redesign

        html = redesign.VignettePagePanels().page(
            {"memory_usage_mb": 600.0}, {"memory_usage_mb": 3000.0}
        )
        row = html.split("<h2>Peak memory</h2>")[1].split("<h2>")[0]
        units = re.findall(r"<div class='sub'>[^<]*&middot; (\w+)</div>", row)
        self.assertEqual(units, ["GB", "GB"])


class NotesMatchTheUnits(unittest.TestCase):
    """A row shown in GB or kJ sat above a note about "1 unit" and "kJ past
    10 kJ" per panel (pre-review of #271, 28 Dec 2026)."""

    def test_the_floor_is_named_in_its_own_unit(self):
        self.assertEqual(dashboard.floors_text(["io_read_mb", "disk_read_mb"]), "1 MB")
        self.assertEqual(
            dashboard.floors_text(["power_mean_node_w", "energy_joules"]),
            "1 W or 1 J",
        )

    def test_a_vignette_page_says_so(self):
        import test_dashboard_redesign as redesign

        html = redesign.VignettePagePanels().page(
            {"io_read_mb": 8.0}, {"io_read_mb": 9000.0}
        )
        self.assertIn("value is under 1 MB (noise", html)
        self.assertNotIn("1 unit", html)

    def test_every_energy_note_says_the_row_shares_its_unit(self):
        for group, note, metrics in dashboard.VIGNETTE_GROUPS:
            if any(dashboard.chart_info(m)[1] == "J" for m in metrics):
                self.assertIn("each row of panels shares one unit: J", note, group)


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
