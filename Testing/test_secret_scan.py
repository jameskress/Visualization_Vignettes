#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_secret_scan.py -- the secret scan sees every commit and prints no secret
#
#   python3 -m unittest -v Testing/test_secret_scan.py
#
# The Lint job runs gitleaks over the commits of a pull request, and a
# pre-commit hook runs it at commit time (#291). While it was written, several
# faults left the job green or put a secret in the public log. These tests
# run the steps' own scripts with stand-in tools and hold the fixes:
#
#   * a commit range git cannot read stops the step (gitleaks itself passes);
#   * when git warns or is killed, gitleaks stops and passes: the step fails;
#   * merge commits are compared with their parents (-m), and files marked
#     binary are read (--text), except those gitleaks skips by name; a file
#     renamed from such a name is read whole (--no-renames);
#   * the step fails when gitleaks finds something, and it is not skipped:
#     the step before it hands over the pull request's commits;
#   * the scan's own CI log never quotes a line: --redact hides the value a
#     rule found, but not a second secret beside it, and gitleaks' own errors
#     can quote a file, so its raw messages stay out of the log;
#   * the hook reads staged changes, so in CI the step must do the work, with
#     the same gitleaks version.
#
# Needs PyYAML, bash and git; no network.
#
import json
import os
import shutil
import subprocess
import tempfile
import unittest

try:
    import yaml
except ImportError:
    yaml = None

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


@unittest.skipIf(yaml is None, "PyYAML not installed")
class SecretScan(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(REPO, ".github/workflows/lint.yml")) as handle:
            self.workflow = yaml.safe_load(handle)
        self.job = self.workflow["jobs"]["pre-commit"]
        steps = self.job["steps"]
        self.checkout = steps[0]
        self.hooks = next(s for s in steps if s.get("id") == "hooks")
        self.step = next(
            s for s in steps if s.get("name") == "Scan the commits for secrets"
        )
        with open(os.path.join(REPO, ".pre-commit-config.yaml")) as handle:
            self.config = yaml.safe_load(handle)
        repos = self.config["repos"]
        self.repo = next(r for r in repos if r["repo"].endswith("/gitleaks"))

    def test_same_version_in_the_hook_and_in_ci(self):
        self.assertEqual(self.repo["rev"], "v" + self.step["env"]["GITLEAKS_VERSION"])

    def test_the_hook_runs_and_does_not_print_the_rest_of_the_line(self):
        (hook,) = self.repo["hooks"]
        self.assertEqual(hook["id"], "gitleaks")
        self.assertEqual(hook["args"], ["--no-color"])
        # Any other key (stages, files, exclude, entry) can switch the hook off.
        self.assertLessEqual(set(hook), {"id", "language_version", "args"})
        for key in ("default_stages", "files", "exclude"):
            self.assertNotIn(key, self.config)

    def test_the_job_runs_for_every_pull_request_and_fails_with_the_step(self):
        # YAML reads the key "on" as true.
        self.assertEqual(self.workflow[True]["pull_request"], {"branches": ["**"]})
        self.assertEqual(self.workflow[True]["push"], {"branches": ["master"]})
        for key in ("if", "continue-on-error"):
            self.assertNotIn(key, self.job)
        self.assertEqual(set(self.step), {"name", "if", "env", "run"})
        self.assertEqual(
            set(self.step["env"]), {"RANGE", "GITLEAKS_VERSION", "GITLEAKS_SHA256"}
        )

    def test_the_checkout_has_the_whole_history(self):
        self.assertIn("actions/checkout", self.checkout["uses"])
        self.assertEqual(
            self.checkout["with"], {"fetch-depth": 0, "persist-credentials": False}
        )

    def test_the_hooks_step_hands_over_the_pull_requests_commits(self):
        self.assertEqual(
            self.step["if"],
            "${{ !cancelled() && steps.hooks.outputs.commits != '' }}",
        )
        self.assertEqual(
            self.step["env"]["RANGE"], "${{ steps.hooks.outputs.commits }}"
        )
        self.assertEqual(
            self.hooks["env"]["PR_HEAD"], "${{ github.event.pull_request.head.sha }}"
        )
        top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, top)
        subprocess.run(GIT + ["init", "-q"], cwd=top, check=True)
        subprocess.run(
            GIT + ["commit", "-q", "--allow-empty", "-m", "one"], cwd=top, check=True
        )
        output = os.path.join(top, "output")
        for event, want in (("pull_request", "HEAD..abc"), ("push", "HEAD")):
            open(output, "w").close()
            env = dict(
                os.environ,
                EVENT=event,
                PR_BASE="HEAD",
                PR_HEAD="abc",
                PUSH_BEFORE="HEAD",
                PUSH_SHA="HEAD",
                RUNNER_TEMP=top,
                GITHUB_OUTPUT=output,
            )
            subprocess.run(
                ["bash", "-e", "-c", self.hooks["run"]],
                cwd=top,
                env=env,
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=60,
            )
            with open(output) as handle:
                self.assertEqual(handle.read(), "commits=" + want + "\n")

    def run_step(self, commit_range, gitleaks=""):
        """Run the step in a two-commit repository; return (code, gitleaks args)."""
        top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, top)
        work, temp, fakes = (os.path.join(top, d) for d in ("work", "temp", "bin"))
        for path in (work, temp, fakes):
            os.mkdir(path)
        for args in (
            ["init", "-q"],
            ["commit", "-q", "--allow-empty", "-m", "one"],
            ["commit", "-q", "--allow-empty", "-m", "two"],
        ):
            subprocess.run(GIT + args, cwd=work, check=True)
        log = os.path.join(top, "args")
        finding = {
            "File": "a.py",
            "StartLine": 3,
            "RuleID": "some-rule",
            "Commit": "abc",
            "Line": "QUOTED",
            "Match": "QUOTED",
            "Secret": "QUOTED",
        }
        report = "echo '%s' > %s/gitleaks.json" % (json.dumps([finding]), temp)
        # The download, the checksum and the unpacking are not under test.
        for name in ("curl", "sha256sum", "tar"):
            self.script(os.path.join(fakes, name), "cat > /dev/null < /dev/null")
        body = 'printf "%s\\n" "$@" > ' + log
        self.script(os.path.join(temp, "gitleaks"), "\n".join((body, report, gitleaks)))
        env = dict(
            os.environ,
            PATH=fakes + os.pathsep + os.environ["PATH"],
            RUNNER_TEMP=temp,
            GITHUB_WORKSPACE=work,
            RANGE=commit_range,
            GITLEAKS_VERSION="0",
            GITLEAKS_SHA256="0",
        )
        done = subprocess.run(
            ["bash", "-e", "-c", self.step["run"]],
            cwd=work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
        )
        self.output = done.stdout.decode()
        if not os.path.exists(log):
            return done.returncode, None
        with open(log) as handle:
            return done.returncode, handle.read().splitlines()

    @staticmethod
    def script(path, body):
        with open(path, "w") as handle:
            handle.write("#!/bin/bash\n" + body + "\n")
        os.chmod(path, 0o755)

    def test_scans_the_range_with_merges_and_without_printing_secrets(self):
        code, args = self.run_step("HEAD~1..HEAD")
        self.assertEqual(code, 0)
        self.assertEqual(
            [a for a in args if not a.endswith("gitleaks.json")],
            ["git", "--redact", "--no-color", "--no-banner", "--log-level", "debug"]
            + ["--report-format", "json", "--report-path"]
            + ["--log-opts=-m --text --no-renames HEAD~1..HEAD", "."],
        )
        self.assertIn("'a.py' line 3: 'some-rule', commit abc", self.output)
        self.assertNotIn("QUOTED", self.output)

    def test_the_download_is_checked(self):
        self.assertIn("| sha256sum -c -\n", self.step["run"])

    def test_a_finding_fails_the_step(self):
        self.assertNotEqual(self.run_step("HEAD~1..HEAD", "exit 1")[0], 0)

    def test_a_scan_that_stopped_early_fails_the_step(self):
        said = "echo '7:00AM ERR error=\"stderr is not empty\"' >&2"
        self.assertNotEqual(self.run_step("HEAD~1..HEAD", said)[0], 0)

    def test_a_partial_scan_warning_alone_fails_the_step(self):
        said = "echo '7:00AM WRN partial scan completed' >&2"
        self.assertNotEqual(self.run_step("HEAD~1..HEAD", said)[0], 0)

    def test_a_git_that_was_killed_fails_the_step(self):
        # gitleaks 8.30.1 says this at debug level only, and exits 0.
        said = "echo '7:00AM DBG command aborted error=\"signal: killed\"' >&2"
        self.assertNotEqual(self.run_step("HEAD~1..HEAD", said)[0], 0)

    def test_gitleaks_own_messages_stay_out_of_the_log(self):
        # A rule with a broken pattern makes gitleaks 8.30.1 crash, quote the
        # pattern, write no report and exit 2.
        crash = "echo 'panic: Compile(QUOTED)' >&2; rm %s; exit 2"
        said = "echo '7:00AM ERR error=\"QUOTED\"' >&2; echo QUOTED"
        for stand_in in (crash % '"$(dirname "$0")/gitleaks.json"', said):
            code, _ = self.run_step("HEAD~1..HEAD", stand_in)
            self.assertNotEqual(code, 0)
            self.assertNotIn("QUOTED", self.output)
            self.assertIn("did not finish", self.output)
        # The debug messages of a scan that did finish can hold a decoded secret.
        for code in (0, 1):
            said = "echo '7:00AM DBG segment found QUOTED' >&2; exit %d" % code
            self.assertEqual(self.run_step("HEAD~1..HEAD", said)[0], code)
            self.assertNotIn("QUOTED", self.output)

    def test_the_log_says_how_much_was_scanned(self):
        said = "echo '7:00AM INF 2 commits scanned.' >&2"
        self.assertEqual(self.run_step("HEAD~1..HEAD", said)[0], 0)
        self.assertIn("2 commits scanned", self.output)

    def test_a_range_git_cannot_read_fails_the_step(self):
        code, args = self.run_step("nosuchcommit..HEAD")
        self.assertNotEqual(code, 0)
        self.assertIsNone(args, "gitleaks ran on a range git cannot read")


if __name__ == "__main__":
    unittest.main()
