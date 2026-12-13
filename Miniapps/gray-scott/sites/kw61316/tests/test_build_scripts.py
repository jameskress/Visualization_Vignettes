#!/usr/bin/env python3
#
# Visualization Vignettes
#
# test_build_scripts.py -- the workstation's gray-scott build and run scripts
# (#182, review of 10 Dec 2026)
#
# The scripts run against shims on PATH: a cmake that records its calls and
# does nothing, and a git that maps the pinned ADIOS2 commits and URL onto a
# small local repository. The scripts themselves take no test-only switches.
#
# Author: James Kress, <james@jameskress.com>

import os
import shutil
import stat
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.dirname(HERE)
DEPS_SCRIPT = os.path.join(SITE, "build-gs-deps.sh")
MODULES_ASCENT = os.path.join(SITE, "MODULES-ascent.sh")
BUILD_ASCENT = os.path.join(SITE, "build-gs-ascent.sh")
BUILD_CATALYST = os.path.join(SITE, "build-gs-catalyst.sh")
REAL_GIT = shutil.which("git")

FAKE_CMAKE = """#!/bin/bash
echo "cmake $*" >> "$SHIM_LOG"
if [ "$1" = --version ]; then echo "cmake version 3.31.9"; exit 0; fi
if [ "$1" = --install ]; then
    # Install whatever the build directory was for: <prefix>.build -> <prefix>
    prefix=${2%.build}
    mkdir -p "$prefix/lib/cmake/adios2"
    touch "$prefix/lib/cmake/adios2/adios2-config.cmake"
fi
exit 0
"""

# Maps the pins in build-gs-deps.sh onto the test repository. Every other
# argument reaches the real git unchanged.
FAKE_GIT = """#!/bin/bash
echo "git $*" >> "$SHIM_LOG"
args=()
for a in "$@"; do
    a=${a//52de5a205/$PIN_BASE}
    a=${a//b0c82ae5a/$PIN_REVERT}
    [ "$a" = https://github.com/ornladios/ADIOS2.git ] && a=$PIN_ORIGIN
    args+=("$a")
done
exec "$REAL_GIT" "${args[@]}"
"""


def write_exe(path, text):
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


def git(repo, *args):
    return subprocess.run(
        [REAL_GIT, "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t"]
        + list(args),
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.bin = os.path.join(self.root, "bin")
        os.makedirs(self.bin)
        write_exe(os.path.join(self.bin, "cmake"), FAKE_CMAKE)
        write_exe(os.path.join(self.bin, "git"), FAKE_GIT)
        self.log = os.path.join(self.root, "shim.log")
        self.deps = os.path.join(self.root, "deps")
        self.env = dict(
            os.environ,
            PATH=self.bin + os.pathsep + os.environ["PATH"],
            SHIM_LOG=self.log,
            REAL_GIT=REAL_GIT,
        )

    def deps_run(self, *args):
        return subprocess.run(
            ["bash", DEPS_SCRIPT, self.deps] + list(args),
            env=self.env,
            capture_output=True,
            text=True,
        )


class OnlySelector(Base):
    def test_an_unknown_part_is_refused_before_anything_is_made(self):
        done = self.deps_run("--only", "paraveiw")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertNotIn("BUILD_DONE", done.stdout)
        self.assertFalse(os.path.exists(self.deps))


class Adios2Source(Base):
    """A clone interrupted before checkout or revert is repaired on retry."""

    def setUp(self):
        super().setUp()
        origin = os.path.join(self.root, "adios2-origin")
        os.makedirs(origin)
        git(origin, "init", "-q")
        for name, text in (("a.txt", "one"), ("a.txt", "two"), ("b.txt", "base")):
            with open(os.path.join(origin, name), "w") as fh:
                fh.write(text)
            git(origin, "add", ".")
            git(origin, "commit", "-qm", name + " " + text)
        log = git(origin, "log", "--format=%H").splitlines()
        base, revert = log[0], log[1]  # newest is the pinned base
        with open(os.path.join(origin, "c.txt"), "w") as fh:
            fh.write("later")
        git(origin, "add", ".")
        git(origin, "commit", "-qm", "after the pin")
        self.env.update(PIN_BASE=base, PIN_REVERT=revert, PIN_ORIGIN=origin)
        self.base, self.revert, self.origin = base, revert, origin
        self.src = os.path.join(self.deps, "adios2.src")

    def assert_prepared(self):
        self.assertEqual(git(self.src, "rev-parse", "HEAD^"), self.base)
        self.assertIn(
            "This reverts commit " + self.revert,
            git(self.src, "log", "-1", "--format=%B"),
        )

    def test_a_fresh_clone_is_prepared(self):
        done = self.deps_run("--only", "adios2")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assert_prepared()

    def test_a_clone_interrupted_before_checkout_is_prepared_on_retry(self):
        os.makedirs(self.deps)
        subprocess.run([REAL_GIT, "clone", "-q", self.origin, self.src], check=True)
        done = self.deps_run("--only", "adios2")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assert_prepared()

    def test_a_prepared_tree_is_kept(self):
        self.assertEqual(self.deps_run("--only", "adios2").returncode, 0)
        head = git(self.src, "rev-parse", "HEAD")
        shutil.rmtree(os.path.join(self.deps, "adios2-52de5a205-noarena"))
        done = self.deps_run("--only", "adios2")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(git(self.src, "rev-parse", "HEAD"), head)


class AscentRetry(Base):
    """An install interrupted after ascent-checkout/ exists is redone."""

    def test_a_partial_checkout_is_removed_before_the_helper_runs(self):
        inst = os.path.join(self.deps, "ascent-0.9.6-meshindex")
        partial = os.path.join(inst, "ascent-checkout", "lib")
        os.makedirs(partial)
        src = inst + ".src"
        helper_dir = os.path.join(src, "scripts", "build_ascent")
        os.makedirs(helper_dir)
        seen = os.path.join(self.root, "seen")
        write_exe(
            os.path.join(helper_dir, "build_ascent.sh"),
            '#!/bin/bash\n[ -e "$install_dir/ascent-checkout" ] '
            '&& echo present > "%s" || echo absent > "%s"\n' % (seen, seen),
        )
        # The patch is reported as applied already (git apply --check -R).
        write_exe(
            os.path.join(self.bin, "git"),
            '#!/bin/bash\necho "git $*" >> "$SHIM_LOG"\n'
            'case " $* " in *" apply --check -R "*) exit 0 ;; '
            '*" apply "*) exit 1 ;; *" submodule "*) exit 0 ;; esac\n'
            'exec "$REAL_GIT" "$@"\n',
        )
        done = self.deps_run("--only", "ascent")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(open(seen).read().strip(), "absent")


class ModulesAscent(Base):
    def source(self, deps):
        prefix = os.path.join(self.root, "install-ascent")
        os.makedirs(prefix, exist_ok=True)
        write_exe(os.path.join(prefix, "gray-scott"), "#!/bin/bash\n")
        script = (
            # GS_BIN seeded: a caller's own value must not decide the result.
            "export LD_LIBRARY_PATH=/keep GS_BIN=/before; "
            'GS_DEPS="%s" GS_PREFIX_ASCENT="%s"; '
            'export GS_DEPS GS_PREFIX_ASCENT; source "%s"; rc=$?; '
            'echo "rc=$rc ld=$LD_LIBRARY_PATH bin=${GS_BIN:-}"'
            % (deps, prefix, MODULES_ASCENT)
        )
        return subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True
        ).stdout.strip()

    def test_missing_libraries_leave_the_environment_alone(self):
        empty = os.path.join(self.root, "empty-deps")
        os.makedirs(os.path.join(empty, "adios2-52de5a205-noarena"))
        os.makedirs(os.path.join(empty, "vtk-pv621-noviskores"))
        self.assertEqual(self.source(empty), "rc=1 ld=/keep bin=/before")

    def test_found_libraries_are_put_on_the_path(self):
        deps = os.path.join(self.root, "deps-ok")
        for sub, lib in (
            ("adios2-52de5a205-noarena/lib", "libadios2_core.so"),
            ("vtk-pv621-noviskores/lib", "libvtkCommonCore-9.5.so"),
        ):
            os.makedirs(os.path.join(deps, sub))
            open(os.path.join(deps, sub, lib), "w").close()
        out = self.source(deps)
        self.assertTrue(out.startswith("rc=0 ld="), out)
        self.assertIn("vtk-pv621-noviskores/lib", out)
        self.assertIn("adios2-52de5a205-noarena/lib", out)


class ParaViewRetry(Base):
    """A recursive clone that failed in a submodule leaves the main checkout;
    the retry must still fetch the submodules."""

    def test_an_existing_checkout_gets_its_submodules(self):
        os.makedirs(os.path.join(self.deps, "paraview-superbuild"))
        write_exe(
            os.path.join(self.bin, "git"), '#!/bin/bash\necho "git $*" >> "$SHIM_LOG"\n'
        )
        write_exe(os.path.join(self.bin, "ninja"), "#!/bin/bash\n")
        done = self.deps_run("--only", "paraview")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("submodule update --init --recursive", open(self.log).read())


class InstallMarkers(Base):
    """A config file appears before an install finishes, so only a marker
    written after a successful install means the part can be reused."""

    def test_vtk_without_its_marker_is_installed_again(self):
        vtk = os.path.join(self.deps, "vtk-pv621-noviskores")
        os.makedirs(os.path.join(vtk, "lib", "cmake", "vtk-9.5"))
        open(
            os.path.join(vtk, "lib", "cmake", "vtk-9.5", "vtk-config.cmake"), "w"
        ).close()
        os.makedirs(
            os.path.join(
                self.deps, "paraview-6.2.1", "superbuild", "paraview", "src", "VTK"
            )
        )
        done = self.deps_run("--only", "vtk")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("cmake --install " + vtk + ".build", open(self.log).read())
        self.assertTrue(os.path.exists(os.path.join(vtk, ".vv-install-complete")))

    def test_ascent_without_its_marker_is_installed_again(self):
        inst = os.path.join(self.deps, "ascent-0.9.6-meshindex")
        config = os.path.join(inst, "ascent-checkout", "lib", "cmake", "ascent")
        os.makedirs(config)
        open(os.path.join(config, "AscentConfig.cmake"), "w").close()
        helper_dir = os.path.join(inst + ".src", "scripts", "build_ascent")
        os.makedirs(helper_dir)
        seen = os.path.join(self.root, "seen")
        write_exe(
            os.path.join(helper_dir, "build_ascent.sh"),
            '#!/bin/bash\ntouch "%s"\n' % seen,
        )
        write_exe(
            os.path.join(self.bin, "git"),
            '#!/bin/bash\ncase " $* " in *" apply --check -R "*) exit 0 ;; '
            '*" apply "*) exit 1 ;; esac\nexit 0\n',
        )
        done = self.deps_run("--only", "ascent")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(os.path.exists(seen), "the helper did not run")
        self.assertTrue(os.path.exists(os.path.join(inst, ".vv-install-complete")))


class AscentDepsRetry(Base):
    """Ascent's helper skips any dependency directory that exists, so a
    dependency left half installed failed every retry; and a clone that
    failed in a submodule (src/blt) was never completed."""

    def setUp(self):
        super().setUp()
        self.inst = os.path.join(self.deps, "ascent-0.9.6-meshindex")
        helper_dir = os.path.join(self.inst + ".src", "scripts", "build_ascent")
        os.makedirs(helper_dir)
        self.seen = os.path.join(self.root, "seen")
        write_exe(
            os.path.join(helper_dir, "build_ascent.sh"),
            '#!/bin/bash\n[ -e "$install_dir/conduit-v0.9.5" ] '
            '&& echo present > "%s" || echo absent > "%s"\n' % (self.seen, self.seen),
        )
        write_exe(
            os.path.join(self.bin, "git"),
            '#!/bin/bash\necho "git $*" >> "$SHIM_LOG"\n'
            'case " $* " in *" apply --check -R "*) exit 0 ;; '
            '*" apply "*) exit 1 ;; esac\nexit 0\n',
        )

    def test_a_partial_dependency_is_removed_before_the_helper_runs(self):
        os.makedirs(os.path.join(self.inst, "conduit-v0.9.5", "lib"))
        done = self.deps_run("--only", "ascent")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(open(self.seen).read().strip(), "absent")

    def test_a_partial_source_tree_is_removed_before_the_helper_runs(self):
        os.makedirs(os.path.join(self.inst + ".build", "source", "conduit-v0.9.9"))
        helper = os.path.join(
            self.inst + ".src", "scripts", "build_ascent", "build_ascent.sh"
        )
        write_exe(
            helper,
            '#!/bin/bash\n[ -e "$prefix/source/conduit-v0.9.9" ] '
            '&& echo present > "%s" || echo absent > "%s"\n' % (self.seen, self.seen),
        )
        done = self.deps_run("--only", "ascent")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(open(self.seen).read().strip(), "absent")

    def test_an_existing_checkout_gets_its_submodules(self):
        done = self.deps_run("--only", "ascent")
        self.assertEqual(done.returncode, 0, done.stderr)
        log = open(self.log).read()
        self.assertIn(
            "-C " + self.inst + ".src submodule update --init --recursive", log
        )


class RelativePrefix(Base):
    """A relative install prefix was resolved after the scripts cd into the
    build directory, so the binary went under Miniapps/gray-scott."""

    def run_build(self, script):
        write_exe(os.path.join(self.bin, "find"), "#!/bin/bash\necho /x\n")
        os.makedirs(self.deps)
        for sub in (
            "ascent-0.9.6-meshindex/ascent-checkout/lib/cmake/ascent/AscentConfig.cmake",
            "paraview-6.2.1/install/lib/cmake/catalyst-2.0/catalyst-config.cmake",
        ):
            os.makedirs(os.path.dirname(os.path.join(self.deps, sub)), exist_ok=True)
            open(os.path.join(self.deps, sub), "w").close()
        os.makedirs(os.path.join(self.deps, "paraview-6.2.1/install/lib/cmake/adios2"))
        open(
            os.path.join(self.deps, "ascent-0.9.6-meshindex", ".vv-install-complete"),
            "w",
        ).close()
        work = os.path.join(self.root, "work")
        os.makedirs(work)
        done = subprocess.run(
            ["bash", script, self.deps, "./install"],
            env=self.env,
            cwd=work,
            capture_output=True,
            text=True,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        prefixes = [
            line.split("-DCMAKE_INSTALL_PREFIX=")[1].split()[0]
            for line in open(self.log)
            if "-DCMAKE_INSTALL_PREFIX=" in line
        ]
        self.assertEqual(prefixes, [os.path.join(work, "install")])

    def test_ascent_build(self):
        self.run_build(BUILD_ASCENT)

    def test_catalyst_build(self):
        self.run_build(BUILD_CATALYST)


class AscentBuildGuards(Base):
    """With the deps directory present but VTK or ADIOS2 missing, the search
    failed under pipefail and the script exited with no message."""

    def run_without(self, missing):
        os.makedirs(self.deps)
        marked = os.path.join(self.deps, "ascent-0.9.6-meshindex")
        config = os.path.join(marked, "ascent-checkout", "lib", "cmake", "ascent")
        os.makedirs(config)
        open(os.path.join(config, "AscentConfig.cmake"), "w").close()
        open(os.path.join(marked, ".vv-install-complete"), "w").close()
        present = {
            "vtk": "vtk-pv621-noviskores/lib/cmake/vtk-9.7/vtk-config.cmake",
            "adios2": "adios2-52de5a205-noarena/lib/cmake/adios2/adios2-config.cmake",
        }
        for name, sub in present.items():
            if name != missing:
                path = os.path.join(self.deps, sub)
                os.makedirs(os.path.dirname(path))
                open(path, "w").close()
        return subprocess.run(
            ["bash", BUILD_ASCENT, self.deps, os.path.join(self.root, "inst")],
            env=self.env,
            capture_output=True,
            text=True,
        )

    def test_missing_vtk_is_named(self):
        done = self.run_without("vtk")
        self.assertEqual(done.returncode, 1)
        self.assertIn("no Viskores-off VTK", done.stderr)

    def test_missing_adios2_is_named(self):
        done = self.run_without("adios2")
        self.assertEqual(done.returncode, 1)
        self.assertIn("no ADIOS2", done.stderr)


if __name__ == "__main__":
    unittest.main()
