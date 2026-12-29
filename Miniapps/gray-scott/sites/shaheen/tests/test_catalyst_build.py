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
find() { echo "$1/lib64/cmake/vtk-9.5"; }
export -f module cmake find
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

    def test_the_modules_loaded_in_order(self):
        # A module of the site's default tree, or a compiler or Python left
        # from the caller's shell, would mix two builds in one process.
        (shaheen,), (ibex,) = self.pinned("shaheen"), self.pinned("ibex")
        gpu = "use /sw/rl9g/modulefiles/compilers /sw/rl9g/modulefiles/libs"
        mpi = ["purge", gpu, "load openmpi/4.1.4/gnu11.2.1-cuda11.8"]
        for script, expected in (
            (
                "shaheen/MODULES-catalyst.sh",
                [
                    "swap PrgEnv-cray PrgEnv-gnu/8.6.0",
                    "unload gcc-native",
                    "load gcc-native/13.2",
                    "unload cray-python",
                    "unload cray-libsci",
                    "unload paraview",
                    "use %s/modules" % shaheen,
                    "load paraview/6.2.1-mesa",
                ],
            ),
            (
                "ibex/MODULES-catalyst.sh",
                ["purge", "use %s/modules" % ibex, "load paraview/6.2.1-gnu-mesa"],
            ),
            ("ibex/MODULES-ascent.sh", mpi + ["load gcc/13.2.0"]),
            # CPU nodes do not list the GPU nodes' tree: both scripts add it.
            ("ibex/build-gs-ascent.sh", mpi + ["load gcc/13.2.0"]),
            ("ibex/build-vtk-noviskores.sh", mpi + ["load gcc/13.2.0"]),
        ):
            with self.subTest(script=script):
                open(self.log, "w").close()
                path = os.path.join(SITES, script)
                if "/build-" in script:  # its lines up to the first directory
                    with open(path) as f:
                        lines = f.read().split("\n")
                    last = [x.startswith("module list") for x in lines].index(True)
                    path = os.path.join(self.t, "head.sh")
                    with open(path, "w") as f:
                        f.write("\n".join(lines[:last]))
                prefix = " " + os.path.join(self.t, "new")
                r = self.bash("source " + path + prefix, PE_ENV="CRAY")
                self.assertEqual(r.returncode, 0, r.stdout)
                with open(self.log) as f:
                    said = [x.split(" ", 1)[1] for x in f.read().splitlines()]
                self.assertEqual(said[: len(expected)], expected)
                rest = [x for x in said[len(expected) :] if "load cmake/" not in x]
                self.assertEqual(rest, [])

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
                for option in ("CATALYST=ON", "ADIOS2=ON", "ASCENT=OFF"):
                    self.assertIn("-DENABLE_" + option, asked)
                # The reader needs Ascent: CMake stops when it is on.
                self.assertIn("-DBUILD_ANALYSIS_READER=OFF", asked)
                if site == "ibex":  # Shaheen's are build-gray-scott.sh's
                    self.assertIn("-DENABLE_TIMERS=ON", asked)
                    self.assertIn("-DCMAKE_INSTALL_PREFIX=" + prefix, asked)
                    source = os.path.dirname(os.path.dirname(tree))
                    self.assertEqual(asked[asked.index("-S") + 1], source)
                    build = prefix + ".build"
                    self.assertEqual(asked[asked.index("-B") + 1], build)
                    with open(self.log) as f:
                        steps = [x.split() for x in f if x.startswith("cmake --")]
                    self.assertEqual(steps[-2][1:3], ["--build", build])
                    self.assertEqual(steps[-1][1:3], ["--install", build])
                with open(os.path.join(prefix, "MODULES.sh")) as f:
                    self.assertIn("_vis2=" + vis2, f.read())
                # An install that is there is left alone.
                r = self.bash(script)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("not overwriting", r.stdout)

    def test_ibexs_ascent_build_is_of_its_own_checkout(self):
        # It built a fixed tree of 8 Dec 2026, whatever checkout it was in:
        # the verdicts fail a run whose gray-scott has other source (#182).
        tree = os.path.join(self.t, "tree", "sites", "ibex")
        os.makedirs(tree)
        for name in ("build-gs-ascent.sh", "MODULES-ascent.sh"):
            shutil.copy(os.path.join(SITES, "ibex", name), tree)
        prefix = os.path.join(self.t, "install")
        build = "bash %s/build-gs-ascent.sh %s" % (tree, prefix)
        r = self.bash(build)
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(self.log) as f:
            steps = [x.split() for x in f if x.startswith("cmake ")]
        asked = steps[0]
        self.assertEqual(asked[asked.index("-S") + 1], os.path.join(self.t, "tree"))
        self.assertEqual(asked[asked.index("-B") + 1], prefix + ".build")
        self.assertIn("-DCMAKE_INSTALL_PREFIX=" + prefix, asked)
        self.assertIn("--fresh", asked)
        for option in ("ENABLE_ASCENT=ON", "ENABLE_CATALYST=OFF"):
            self.assertIn("-D" + option, asked)
        (vtk,) = [a for a in asked if a.startswith("-DVTK_DIR=")]
        self.assertRegex(vtk, r"/vtk-pv621-noviskores/\S+/vtk-9\.5$")
        self.assertEqual(steps[1][1:3], ["--build", prefix + ".build"])
        self.assertEqual(steps[2][1:3], ["--install", prefix + ".build"])
        # The install's MODULES.sh runs the program beside it, from anywhere;
        # the repository's names an install.
        show = "echo $GS_BIN $GS_BIN_ASCENT"
        r = self.bash("cd /; source %s/MODULES.sh && %s" % (prefix, show))
        self.assertEqual(r.stdout.split(), [prefix + "/gray-scott"] * 2)
        r = self.bash("source %s/MODULES-ascent.sh && %s" % (tree, show))
        self.assertRegex(r.stdout, r"^/ibex/user/\S+/gray-scott ")
        r = self.bash(build)  # an install that is there is left alone
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not overwriting", r.stdout)

    def test_the_library_check_uses_paraviews_lib_and_this_builds_programs(self):
        # Catalyst can be installed apart from ParaView, whose lib/ is the one
        # the programs' libraries are found in. The reader is left out only
        # when CMake was told not to build it: skipped quietly, an Ascent of
        # another compiler gets through, as on 23 Nov 2026.
        with open(os.path.join(SITES, "shaheen", "build-gray-scott.sh")) as f:
            lines = f.read().split("\n")
        first = [x.startswith("VTK_DIR=") for x in lines].index(True)
        last = ["the installed programs mix" in x for x in lines].index(True)
        code = "\n".join(lines[first : last + 1])
        stub = "source %s\n" % os.path.join(SITES, "shaheen", "build-provenance.sh")
        stub += 'bp_python() { echo "$LD_LIBRARY_PATH $*"; }; bp_die() { exit 1; }\n'
        stub += "PREFIX=/p BP_LIBPROV=check.py BP_GCC_MAJOR=13 LD_LIBRARY_PATH=/x\n"
        both = ["/p/gray-scott", "/p/analysis-reader"]
        for reader, programs in (
            ("BUILD_ANALYSIS_READER:BOOL=ON", both),
            ("BUILD_ANALYSIS_READER:BOOL=OFF", both[:1]),
            ("BUILD_ANALYSIS_READER:BOOL=0", both[:1]),
            ("BUILD_ANALYSIS_READER:BOOL=false", both[:1]),
            ("", both),
        ):
            with self.subTest(reader=reader):
                with open(os.path.join(self.t, "CMakeCache.txt"), "w") as f:
                    f.write("catalyst_DIR:PATH=/c/lib/cmake/catalyst-2.1\n")
                    f.write("VTK_DIR:PATH=/pv/install/lib/cmake/paraview-6.2/vtk\n")
                    f.write(reader + "\n")
                r = self.bash("cd %s\nset -e\n%s%s" % (self.t, stub, code))
                self.assertEqual(r.returncode, 0, r.stdout)
                said = r.stdout.split()
                self.assertEqual(
                    said[:3], ["/pv/install/lib:/x", "check.py", "--binaries"]
                )
                self.assertEqual(said[3 : said.index("--expect-compiler")], programs)
                self.assertIn("--strict", said)


if __name__ == "__main__":
    unittest.main()
