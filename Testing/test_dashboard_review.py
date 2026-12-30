"""Display bugs found in the 13 Dec 2026 review of the published site."""

import datetime
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dashboard  # noqa: E402
import site_pages  # noqa: E402
import speed_index  # noqa: E402


class ExemptGate(unittest.TestCase):
    """ex08 run with --non_gpu_machine passes as exempt, but its row read
    "pass" beside "Numeric FAIL" with no reason given."""

    verdicts = {
        "run": True,
        "image": "PASS",
        "numeric": "FAIL",
        "passed": True,
        "gpu_exempt": True,
    }

    def test_an_exempt_failure_says_why(self):
        text = dashboard.verdict_text(self.verdicts, "numeric")
        self.assertIn("exempt", text)
        # And what the check found stays visible (CodeRabbit on #271).
        self.assertTrue(text.endswith("</span>: FAIL"), text)

    def test_it_claims_nothing_about_the_hardware(self):
        # shaheen3-mesa-ppn renders in software on a node with two L40 GPUs;
        # "this machine has none" was false there (pre-review of #271, 28 Dec
        # 2026). Nor does the record say that the run used no GPU: only that
        # it was started with --non_gpu_machine (CodeRabbit on #271).
        text = dashboard.verdict_text(self.verdicts, "numeric")
        _, detail = dashboard.status_of({"verdicts": self.verdicts})
        for said in (text, detail):
            self.assertNotIn("this machine", said)
            self.assertNotIn("used", said)
            # ex00 and ex08 both run without a GPU; their baseline is from one.
            self.assertNotIn("needs a GPU", said)
            self.assertIn("--non_gpu_machine", said)

    def test_the_status_names_the_gates_that_failed(self):
        # ex00's text gate has no column: all 30 exempt records failed it and
        # no page said so (pre-review of #271).
        for verdicts, named in (
            ({"run": True, "numeric": "PASS", "text": False}, "text"),
            ({"run": False}, "run"),
            ({"run": True, "image": "FAIL", "numeric": "FAIL"}, "image, numeric"),
        ):
            verdicts = dict(verdicts, passed=True, gpu_exempt=True)
            status, detail = dashboard.status_of({"verdicts": verdicts})
            self.assertEqual(status, "pass")
            self.assertIn("these failed: {0} (".format(named), detail)

    def test_nothing_failed_is_not_called_exempt(self):
        verdicts = {"run": True, "numeric": "PASS", "passed": True, "gpu_exempt": True}
        self.assertEqual(
            dashboard.status_of({"verdicts": verdicts}), ("pass", "all gates passed")
        )

    def test_a_gate_without_a_column_is_named_in_the_row(self):
        # Both tables of a machine page: latest results and every run.
        import test_dashboard_redesign as redesign

        rec = redesign.record("r0", "6.2.1")
        rec["verdicts"] = dict(run=True, passed=True, gpu_exempt=True, text=False)
        rows = {"ex00_x": [("2026-12-07T00:00:00", rec)]}
        state = dashboard.config_state("ParaView", rows, datetime.datetime(2026, 12, 8))
        html = dashboard.render_tool_section(
            "ParaView", rows, state, dashboard.VersionStyle(["6.2.1"]), []
        )
        self.assertEqual(html.count(">exempt: text failed</span>"), 2)
        rec["verdicts"] = dict(rec["verdicts"], text=True)
        self.assertNotIn("exempt", dashboard.status_cell(rec))

    def test_an_undescribed_machine_is_not_a_site(self):
        # With a broken machines.json render-01 falls back to "Other", and the
        # front page counted that as a site; the landing page did not.
        import test_dashboard_redesign as redesign

        now = datetime.datetime(2026, 12, 8)
        rows = {"ex00_x": [("2026-12-07T00:00:00", redesign.record("r", "6.2.1"))]}
        histories = {(c, "ParaView"): rows for c in ("ibex-x", "nobody-knows")}
        states = {
            key: dashboard.config_state("ParaView", rows, now) for key in histories
        }
        html = dashboard.render_index(
            histories, states, "now", now, {"ParaView": ["a"], "VisIt": []}
        )
        self.assertRegex(html, r"2 active\s+configurations at 1 sites?,")

    def test_the_pages_define_exempt(self):
        # A title shows on hover only, so never on a phone.
        self.assertIn("<dt>Exempt</dt>", dashboard.how_to_read())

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
        self.assertIn(">exempt</span>: FAIL</td>", html)
        self.assertIn(">exempt: numeric failed</span>", html)
        self.assertNotIn("<td>FAIL</td>", html)
        # The image cell is a second call of its own.
        rec["verdicts"] = dict(self.verdicts, image="FAIL")
        html = dashboard.render_tool_section(
            "ParaView", rows, state, dashboard.VersionStyle(["6.2.1"]), []
        )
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


class VignetteCount(unittest.TestCase):
    """The front page said 15 VisIt vignettes, counting those with a recorded
    run, while the repository had 16 (28 Dec 2026)."""

    def test_a_vignette_without_a_recorded_run_is_counted(self):
        record = {
            "execution_time": 2.0,
            "metrics_schema": 9,
            "machine_info": {"paraview_version": "6.2.1", "visit_version": "3.5.0"},
        }
        with tempfile.TemporaryDirectory() as root:
            for name, recorded in (
                ("ParaView_Vignettes/ex00_pvQuery", True),
                ("VisIt_Vignettes/ex00_visitQuery", True),
                ("VisIt_Vignettes/ex01_visitScreenshot", False),
                ("VisIt_Vignettes/extracts", False),
            ):
                path = os.path.join(root, name)
                os.makedirs(os.path.join(path, "Testing"))
                open(os.path.join(path, "script.py"), "w").close()
                if recorded:
                    metrics = "Testing/performance_metrics_box.json"
                    with open(os.path.join(path, metrics), "w") as handle:
                        json.dump({"2026-12-01T10:00:00": record}, handle)
            # A directory left behind by an old run holds no script.
            os.makedirs(os.path.join(root, "VisIt_Vignettes/ex99_old/Testing/Baseline"))
            out = os.path.join(root, "site")
            dashboard.build_site(os.path.join(out, "dashboard"), repo_root=root)
            site_pages.build(out, root)
            with open(os.path.join(out, "dashboard", "index.html")) as handle:
                self.assertIn(
                    "1 ParaView and 2 VisIt vignettes on 1 active", handle.read()
                )
            # Neither page asks for a baseline: none of these has one.
            with open(os.path.join(out, "root", "index.html")) as handle:
                landing = handle.read()
            self.assertIn("1 ParaView, 2 VisIt; 1 with no recorded run", landing)
            self.assertIn("1 ParaView and 2 VisIt vignettes, and in situ", landing)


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
            self.assertIn(">exempt</span>: " + raw, text)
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

    def test_a_machine_page_names_the_floor_of_a_chart_it_leaves_out(self):
        import test_dashboard_redesign as redesign

        rows = []
        for day in range(1, 4):
            rec = redesign.record("r{0}".format(day), "6.2.1")
            rec["io_read_mb"] = 0.2
            rows.append(("2026-12-0{0}T00:00:00".format(day), rec))
        html = dashboard.render_vignette_card(
            "ParaView", "ex08_x", rows, dashboard.VersionStyle(["6.2.1"]), []
        )
        self.assertIn("(under 1 MB)", html)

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


class ReadableInBothThemes(unittest.TestCase):
    """The axis numbers and title of the fastest-machine chart had no colour
    of their own: black on the dark theme's near-black card, 1.2:1 (re-review
    of #271, 28 Dec 2026)."""

    def test_chart_text_has_a_colour_from_the_theme(self):
        css = dashboard.CSS
        self.assertRegex(css, r"(?m)^svg text\{[^}]*fill:var\(--ink2\)")
        self.assertNotRegex(css, r"svg[^{\n]*\.atitle\{[^}]*fill:(?!var)")

    def test_the_exempt_label_is_not_in_the_faint_colour(self):
        # It is the verdict itself; --muted on white is 3.8:1.
        text = dashboard.verdict_text(ExemptGate.verdicts, "numeric")
        self.assertIn("class='exempt'", text)
        self.assertIn(".exempt{color:var(--ink2)}", dashboard.CSS)


class DashboardWorkflow(unittest.TestCase):
    """What the site is built from starts a build, and a re-run of an older
    build must not publish over a newer change to any of it."""

    def setUp(self):
        here = os.path.dirname(os.path.abspath(__file__))
        self.here = here
        path = os.path.join(here, "..", ".github", "workflows", "dashboard.yml")
        with open(path, encoding="utf-8") as handle:
            self.text = handle.read()
        self.lists = re.findall(r"    paths:\n((?:      - '.*'\n)+)", self.text)

    def test_every_trigger_is_in_the_newest_input_list(self):
        self.assertEqual(len(self.lists), 2)
        self.assertEqual(self.lists[0], self.lists[1])
        newest = self.text.split("NEWEST=", 1)[1].split("if git -C", 1)[0]
        for path in re.findall(r"'(.*)'", self.lists[0]):
            self.assertIn(path, newest)

    def test_every_module_the_generators_import_is_a_trigger(self):
        todo, seen = ["dashboard", "site_pages", "check_submission"], set()
        while todo:
            name = todo.pop()
            if name in seen:
                continue
            seen.add(name)
            self.assertIn("'Testing/{0}.py'".format(name), self.lists[0])
            with open(os.path.join(self.here, name + ".py"), encoding="utf-8") as f:
                found = re.findall(r"(?m)^\s*(?:import|from) (\w+)", f.read())
            todo += [
                m for m in found if os.path.isfile(os.path.join(self.here, m + ".py"))
            ]


class RunLabels(unittest.TestCase):
    """With 15 runs the last label, "run 15", was cut to "run 1" at the
    chart's right edge (seen 28 Dec 2026)."""

    def test_no_run_label_passes_the_right_edge(self):
        for n in (5, 10, 15, 20, 100):
            points = [("t{0:03d}".format(i), "6.2.1", 1.0 + i, "") for i in range(n)]
            svg, _ = dashboard.svg_run_chart(
                "Time", "s", points, dashboard.VersionStyle(["6.2.1"]), {}, []
            )
            labels = re.findall(
                r'x="([\d.]+)" y="\d+" text-anchor="(\w+)">(run \d+)<', svg
            )
            self.assertTrue(labels)
            for x, anchor, text in labels:
                # 10 px type: about 6 px a character.
                past = {"middle": 3 * len(text), "end": 0}[anchor]
                self.assertLessEqual(float(x) + past, 340, (n, text))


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
