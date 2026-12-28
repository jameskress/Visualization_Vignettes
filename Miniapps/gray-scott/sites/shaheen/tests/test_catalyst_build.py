#!/usr/bin/env python3
"""Tests for the Catalyst build of Gray-Scott on Shaheen and Ibex.

The site's default ParaView 6.2.1 is rebuilt now and then under the same
version. On 28 Dec 2026 the Ibex scripts still named the build before, so its
MODULES-catalyst.sh refused to load, and a Shaheen run mixed two builds and
aborted at exit. These pin that both files name one build and load that one,
that a build is run with the ParaView it was made with, and what a build is
configured with. The `module`, `cmake` and compiler commands are stubbed.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_catalyst_build.py
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

SITES = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# `module load paraview/...` gives the build of the directory that the last
# `module use` added, as real modules do; without one, the site's default.
MODULE = """
module() {
    echo "module $*" >> "$LOG"
    case "$1 $2" in
        "use "*) USED=$2 ;;
        "load paraview/"*) export PARAVIEW_DIR=${USED:-/default/modules}
            PARAVIEW_DIR=${PARAVIEW_DIR%/modules}/paraview-build-6.2.1/install
            [ -z "${ANOTHER:-}" ] || PARAVIEW_DIR=$ANOTHER ;;
    esac
}
cmake() { echo "cmake $*" >> "$LOG"; }
export -f module cmake
"""


class CatalystBuild(unittest.TestCase):
    def setUp(self):
        self.t = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t)
        self.log = os.path.join(self.t, "log")
        self.stubs = os.path.join(self.t, "stubs.sh")
        with open(self.stubs, "w") as f:
            f.write(MODULE)

    def bash(self, script, **env):
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GS_", "BASH_FUNC_")) and k != "PARAVIEW_DIR"
        }
        clean.update(env, LOG=self.log, BASH_ENV=self.stubs)
        return subprocess.run(
            ["bash", "-c", script],
            env=clean,
            stdin=subprocess.DEVNULL,  # on a socket, bash skips BASH_ENV
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=60,
        )

    @staticmethod
    def pinned(site):
        with open(os.path.join(SITES, site, "MODULES-catalyst.sh")) as f:
            return re.findall(r"(?m)^_vis2=(/sw/vis2/\S+)$", f.read())

    def test_the_run_environment_is_the_build_it_names(self):
        for site in ("shaheen", "ibex"):
            with self.subTest(site=site):
                (vis2,) = self.pinned(site)
                pv = vis2 + "/paraview-build-6.2.1/install"
                install = os.path.join(self.t, site)
                os.makedirs(install)
                modules = os.path.join(install, "MODULES.sh")
                shutil.copy(os.path.join(SITES, site, "MODULES-catalyst.sh"), modules)
                show = "echo $PARAVIEW_DIR $GS_BIN $GS_BIN_CATALYST $GS_PVBATCH"
                show += " $CATALYST_LIB"
                tail = [pv + "/bin/pvbatch", pv + "/lib/catalyst"]
                # As installed, it runs the program beside it, from anywhere.
                binary = os.path.join(install, "gray-scott")
                open(binary, "w").close()
                os.chmod(binary, 0o755)
                r = self.bash("cd /; source %s && %s" % (modules, show))
                self.assertEqual(r.stdout.split(), [pv, binary, binary] + tail)
                # Also when that is gone: never another build in its place.
                os.remove(binary)
                r = self.bash("source %s && %s" % (modules, show))
                self.assertEqual(r.stdout.split(), [pv, binary, binary] + tail)
                # From the repository, the site's install made for that ParaView.
                modules = os.path.join(SITES, site, "MODULES-catalyst.sh")
                r = self.bash("source %s && %s" % (modules, show))
                named = r.stdout.split()[1]
                self.assertEqual(r.stdout.split(), [pv, named, named] + tail)
                version = vis2.split(".", 1)[1]
                self.assertTrue(
                    named.endswith("/catalyst-pv%s/gray-scott" % version), named
                )

    def test_another_paraview_is_refused(self):
        for site in ("shaheen", "ibex"):
            with self.subTest(site=site):
                modules = os.path.join(SITES, site, "MODULES-catalyst.sh")
                r = self.bash(
                    "source %s; echo rc=$? bin=${GS_BIN:-none}" % modules,
                    ANOTHER="/another/build",
                )
                self.assertIn("is /another/build, not /sw/vis2/", r.stdout)
                self.assertIn("rc=1 bin=none", r.stdout)

    def test_ibex_ascent_modules_come_from_the_tree_that_has_them(self):
        # A CPU node does not list the GPU nodes' module tree, which holds the
        # Open MPI and GCC of the Ascent build.
        r = self.bash("source %s/ibex/MODULES-ascent.sh" % SITES)
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(self.log) as f:
            said = f.read().splitlines()
        self.assertEqual(said[0], "module purge")
        self.assertTrue(said[1].startswith("module use /sw/rl9g/modulefiles/"), said)
        self.assertTrue(all(x.startswith("module load ") for x in said[2:]), said)

    def test_the_build_takes_everything_from_that_directory(self):
        for site in ("shaheen", "ibex"):
            with self.subTest(site=site):
                (vis2,) = self.pinned(site)
                tree = os.path.join(self.t, "tree-" + site, "sites", site)
                os.makedirs(tree)
                for name in ("build-gs-catalyst.sh", "MODULES-catalyst.sh"):
                    shutil.copy(os.path.join(SITES, site, name), tree)
                # Shaheen's goes through build-gray-scott.sh, which has its
                # own tests; here it says what it was asked for.
                with open(os.path.join(tree, "build-gray-scott.sh"), "w") as f:
                    f.write('mkdir -p "$2"; echo "cmake $*" >> "$LOG"\n')
                # A build that failed left its prefix empty: not in the way.
                prefix = os.path.join(self.t, "install-" + site)
                os.makedirs(prefix)
                script = "bash %s/build-gs-catalyst.sh %s" % (tree, prefix)
                r = self.bash(script)
                self.assertEqual(r.returncode, 0, r.stdout)
                with open(self.log) as f:
                    asked = [x for x in f if "VTK_DIR" in x][-1].split()
                for name in ("catalyst_DIR", "VTK_DIR", "ADIOS2_DIR"):
                    (value,) = [
                        a.split("=", 1)[1] for a in asked if a.startswith("-D" + name)
                    ]
                    self.assertTrue(value.startswith(vis2 + "/"), value)
                # Nothing found for another ParaView is kept in the cache.
                self.assertIn("--fresh", asked)
                self.assertIn("-DENABLE_CATALYST=ON", asked)
                self.assertIn("-DENABLE_ASCENT=OFF", asked)
                with open(os.path.join(prefix, "MODULES.sh")) as f:
                    self.assertIn("_vis2=" + vis2, f.read())
                # An install that is there is left alone.
                r = self.bash(script)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("not overwriting", r.stdout)

    def test_the_library_check_uses_paraviews_lib_and_this_builds_programs(self):
        # Catalyst can be installed apart from ParaView, whose lib/ is the one
        # the programs' libraries are found in.
        with open(os.path.join(SITES, "shaheen", "build-gray-scott.sh")) as f:
            lines = f.read().split("\n")
        first = [i for i, x in enumerate(lines) if x.startswith("VTK_DIR=")][0]
        with open(os.path.join(self.t, "CMakeCache.txt"), "w") as f:
            f.write("catalyst_DIR:PATH=/c/lib/cmake/catalyst-2.1\n")
            f.write("VTK_DIR:PATH=/pv/install/lib/cmake/paraview-6.2/vtk\n")
        last = [i for i, x in enumerate(lines) if x.startswith("LD_LIBRARY_PATH=")][0]
        code = "PREFIX=/p\n" + "\n".join(lines[first:last])
        # The reader is checked only when this build installed it.
        for programs in (["gray-scott"], ["gray-scott", "analysis-reader"]):
            with open(os.path.join(self.t, "install_manifest.txt"), "w") as f:
                f.write("/p/docs/analysis-reader\n")
                f.write("".join("/p/%s\n" % p for p in programs))
            r = self.bash("cd %s\n%s\necho $PV_LIB ${PROGRAMS[@]}" % (self.t, code))
            self.assertEqual(
                r.stdout.split(), ["/pv/install/lib"] + ["/p/" + p for p in programs]
            )


if __name__ == "__main__":
    unittest.main()
