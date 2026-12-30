#!/usr/bin/env python3
"""Tests for the vignettes' Gray-Scott builds on Shaheen and Ibex.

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
        "load gcc/"*) GCC_LOADED=${2#gcc/} ;;
        "load gcc-native/"*) GCC_LOADED=${2#gcc-native/}; GCC_LOADED=${GCC_LOADED%.*} ;;
        "swap PrgEnv-"*) PE_ENV=${SWAP_GIVES:-GNU} ;;
    esac
}
# FAIL_AT: the step that fails, as cmake's first argument.
cmake() { echo "cmake $*" >> "$LOG"; [ "$1" != "${FAIL_AT:-}" ]; }
gcc() { [ "${GCC_IS:-}" != missing ] || return 127; echo "${GCC_IS:-${GCC_LOADED:-11}}"; }
mpirun() { echo "mpirun (Open MPI) ${MPI_IS:-4.1.4}"; }
find() { echo "$1/lib64/cmake/vtk-9.5"; }
export -f module cmake gcc mpirun find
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

    def test_the_install_named_follows_the_paraview_named(self):
        # Moving to a newer ParaView changes one line. The install was named on
        # another: left as it was, the old program ran with the new ParaView.
        for site in ("shaheen", "ibex"):
            with self.subTest(site=site):
                (vis2,) = self.pinned(site)
                newer = vis2.split(".", 1)[0] + ".2027.1.2"
                with open(os.path.join(SITES, site, "MODULES-catalyst.sh")) as f:
                    text = f.read().replace("_vis2=" + vis2, "_vis2=" + newer)
                os.makedirs(os.path.join(self.t, site))
                modules = os.path.join(self.t, site, "MODULES-catalyst.sh")
                with open(modules, "w") as f:
                    f.write(text)
                r = self.bash("source %s && echo $PARAVIEW_DIR $GS_BIN" % modules)
                paraview, named = r.stdout.split()
                self.assertTrue(paraview.startswith(newer + "/"), paraview)
                self.assertTrue(
                    named.endswith("/catalyst-pv2027.1.2/gray-scott"), named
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

    def test_a_module_that_did_not_load_is_refused(self):
        # `module` can fail and return 0, and a later load can work: the run,
        # or a build, went on with another compiler, or without MPI. Ibex's
        # ParaView module does not load without its MPI, and links the
        # system's compiler.
        gnu = {"PE_ENV": "GNU"}
        cray = {"PE_ENV": "CRAY", "SWAP_GIVES": "CRAY"}
        for script, env, said in (
            ("shaheen/MODULES-catalyst.sh", dict(gnu, GCC_IS="7"), "gcc 7 "),
            ("shaheen/MODULES-catalyst.sh", cray, "CRAY"),
            ("shaheen/MODULES-ascent.sh", dict(gnu, GCC_IS="7"), "gcc 7 "),
            ("shaheen/MODULES-ascent.sh", cray, "CRAY"),
            ("ibex/MODULES-ascent.sh", {"GCC_IS": "8.5.0"}, "8.5.0"),
            ("ibex/MODULES-ascent.sh", {"MPI_IS": "5.0.1"}, "4.1.4"),
        ):
            with self.subTest(script=script, env=env):
                r = self.bash(
                    "source %s; echo rc=$? bin=${GS_BIN:-none}"
                    % os.path.join(SITES, script),
                    **env
                )
                self.assertIn("rc=1 bin=none", r.stdout)
                self.assertIn(said, r.stdout)
                # It says why in a script that stops at any error, too.
                gone = "set -e; source " + os.path.join(SITES, script)
                r = self.bash(gone, GCC_IS="missing", PE_ENV="GNU")
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertRegex(r.stdout, r"gcc (is version )?none\b")
        # The builds with these modules; the second is a copy, in a folder here.
        vtk = os.path.join(self.t, "build-vtk.sh")
        with open(os.path.join(SITES, "ibex", "build-vtk-noviskores.sh")) as f:
            text = re.sub(r"(?m)^D=.*$", "D=" + self.t, f.read())
        with open(vtk, "w") as f:
            f.write(text)
        for script in (os.path.join(SITES, "ibex", "build-gs-ascent.sh"), vtk):
            for env in ({"MPI_IS": "5.0.1"}, {"GCC_IS": "11.5.0"}, {}):
                with self.subTest(script=script, env=env):
                    open(self.log, "w").close()
                    prefix = tempfile.mkdtemp(dir=self.t)
                    r = self.bash("bash %s %s" % (script, prefix), **env)
                    with open(self.log) as f:
                        built = "\ncmake " in f.read()
                    self.assertEqual(
                        (r.returncode == 0, built, "BUILD_DONE" in r.stdout),
                        (not env,) * 3,
                        r.stdout,
                    )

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
            (
                "shaheen/MODULES-ascent.sh",
                [
                    "swap PrgEnv-cray PrgEnv-gnu/8.6.0",
                    "unload gcc-native",
                    "load gcc-native/13.2",
                    "unload cray-python",
                    "unload cray-libsci",
                    "unload paraview",
                ],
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
                    shutil.copy(
                        os.path.join(SITES, "ibex", "MODULES-ascent.sh"), self.t
                    )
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

    def test_the_ascent_environment_runs_the_build_beside_it(self):
        for site in ("shaheen", "ibex"):
            with self.subTest(site=site):
                source = os.path.join(SITES, site, "MODULES-ascent.sh")
                install = os.path.join(self.t, site)
                os.makedirs(install)
                shutil.copy(source, os.path.join(install, "MODULES.sh"))
                show = "echo $GS_BIN $GS_BIN_ASCENT"
                r = self.bash("cd /; source %s/MODULES.sh && %s" % (install, show))
                self.assertEqual(r.stdout.split(), [install + "/gray-scott"] * 2)
                r = self.bash("source %s && %s" % (source, show))
                named = r.stdout.split()
                self.assertTrue(
                    named[0].endswith("/vv-gs-builds/ascent-0.9.6/gray-scott")
                )
                self.assertEqual(named, named[:1] * 2)
        # Ibex's writer loads the minimal VTK from the library path.
        r = self.bash(
            "source %s && echo $LD_LIBRARY_PATH" % source, LD_LIBRARY_PATH="/x"
        )
        self.assertRegex(r.stdout, r"/vtk-pv621-noviskores/lib64:\S+:/x$")

    def test_the_build_scripts_can_be_run_as_the_documents_show(self):
        for site in ("shaheen", "ibex"):
            for name in os.listdir(os.path.join(SITES, site)):
                if name.startswith("build-gs-"):
                    path = os.path.join(SITES, site, name)
                    self.assertTrue(os.access(path, os.X_OK), path)

    def test_an_ibex_build_that_fails_leaves_no_install(self):
        for name in ("build-gs-ascent.sh", "build-gs-catalyst.sh"):
            script = os.path.join(SITES, "ibex", name)
            prefix = os.path.join(self.t, name)
            for fail in ("--fresh", "--build", "--install"):
                with self.subTest(script=name, fail=fail):
                    r = self.bash("bash %s %s" % (script, prefix), FAIL_AT=fail)
                    self.assertNotEqual(r.returncode, 0, r.stdout)
                    self.assertNotIn("BUILD_DONE", r.stdout)
                    self.assertEqual(os.listdir(prefix), [])
            with self.subTest(script=name, compiler="another"):
                r = self.bash("bash %s %s" % (script, prefix), GCC_IS="8.5.0")
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("gcc is version 8.5.0", r.stdout)
            with self.subTest(script=name, then="again, by a relative path"):
                r = self.bash("cd %s && bash %s ./%s" % (self.t, script, name))
                self.assertEqual(r.returncode, 0, r.stdout)
                self.assertIn("=%s/gray-scott" % prefix, r.stdout)
                self.assertEqual(os.listdir(prefix), ["MODULES.sh"])
                with open(self.log) as f:
                    self.assertIn("--install %s.build\n" % prefix, f.read())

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
                # Catalyst has a prefix of its own here, and the CTest checks
                # look beside it for the library that is ParaView's.
                self.assertIn(
                    "-DGS_CATALYST_IMPLEMENTATION_DIR="
                    + vis2
                    + "/paraview-build-6.2.1/install/lib/catalyst",
                    asked,
                )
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
                # A relative prefix: the path it prints can be used anywhere.
                again = "cd %s && bash %s/build-gs-catalyst.sh rel-%s"
                r = self.bash(again % (self.t, tree, site))
                self.assertIn("=%s/rel-%s/gray-scott" % (self.t, site), r.stdout)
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
        for option in (
            "ENABLE_ASCENT=ON",
            "ENABLE_CATALYST=OFF",
            "ENABLE_ADIOS2=ON",
            "ENABLE_TIMERS=ON",
            "BUILD_ANALYSIS_READER=ON",
        ):
            self.assertIn("-D" + option, asked)
        for name, directory in (
            ("VTK_DIR", r"vtk-pv621-noviskores/\S+/vtk-9\.5"),
            ("Ascent_DIR", r"ascent-0\.9\.6-gcc13-meshindex/\S+/cmake/ascent"),
            ("ADIOS2_DIR", r"adios2-52de5a205-noarena-gcc13/lib64/cmake/adios2"),
        ):
            (value,) = [a for a in asked if a.startswith("-D%s=" % name)]
            self.assertRegex(value, r"=/ibex/\S+/deps/%s$" % directory)
        self.assertEqual(steps[1][1:3], ["--build", prefix + ".build"])
        self.assertEqual(steps[2][1:3], ["--install", prefix + ".build"])
        with open(os.path.join(prefix, "MODULES.sh")) as f:
            installed = f.read()
        with open(os.path.join(tree, "MODULES-ascent.sh")) as f:
            self.assertEqual(installed, f.read())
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
            ("BUILD_ANALYSIS_READER:BOOL=NO", both[:1]),
            ("BUILD_ANALYSIS_READER:BOOL=n", both[:1]),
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
