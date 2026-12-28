#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_secret_scan.py -- the secret scan sees every commit and prints no secret
#
#   python3 -m unittest -v Testing/test_secret_scan.py
#
# The Lint job runs gitleaks over the commits of a pull request, and a
# pre-commit hook runs it at commit time (#291). While it was written, four
# faults left the job green or put a secret in the public log. These tests
# run the step's own script with a stand-in gitleaks and hold the fixes:
#
#   * a commit range git cannot read stops the step (gitleaks itself passes);
#   * merge commits are compared with their parents (-m);
#   * --redact alone still prints the rest of the line, a second secret
#     included; --no-color prints the redacted match only;
#   * the hook reads staged changes, so in CI the step must do the work, with
#     the same gitleaks version.
#
# Needs PyYAML, bash and git; no network.
#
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
            steps = yaml.safe_load(handle)["jobs"]["pre-commit"]["steps"]
        self.step = next(
            s for s in steps if s.get("name") == "Scan the commits for secrets"
        )
        with open(os.path.join(REPO, ".pre-commit-config.yaml")) as handle:
            repos = yaml.safe_load(handle)["repos"]
        self.repo = next(r for r in repos if r["repo"].endswith("/gitleaks"))

    def test_same_version_in_the_hook_and_in_ci(self):
        self.assertEqual(self.repo["rev"], "v" + self.step["env"]["GITLEAKS_VERSION"])

    def test_the_hook_does_not_print_the_rest_of_the_line(self):
        self.assertIn("--no-color", self.repo["hooks"][0].get("args", []))

    def run_step(self, commit_range):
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
        # The download, the checksum and the unpacking are not under test.
        for name in ("curl", "sha256sum", "tar"):
            self.script(os.path.join(fakes, name), "cat > /dev/null < /dev/null")
        self.script(os.path.join(temp, "gitleaks"), 'printf "%s\\n" "$@" > ' + log)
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
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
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
        self.assertIn("--log-opts=-m HEAD~1..HEAD", args)
        self.assertIn("--redact", args)
        self.assertIn("--no-color", args)

    def test_a_range_git_cannot_read_fails_the_step(self):
        code, args = self.run_step("nosuchcommit..HEAD")
        self.assertNotEqual(code, 0)
        self.assertIsNone(args, "gitleaks ran on a range git cannot read")


if __name__ == "__main__":
    unittest.main()
