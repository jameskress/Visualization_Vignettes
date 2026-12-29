#!/usr/bin/env python3
"""Tests for build provenance (sites/shaheen/README.md, "Build provenance").

From 23 Nov 2026 the Paper 2 sweep ran an Ascent that CCE had built by
accident: `module load PrgEnv-gnu` failed against PrgEnv-cray, the build
script went on, and every rank then held libgomp and libcraymp (and
libmpi_gnu_123 and libmpi_cray). Inline Ascent volume runs spun for hours and
the in transit Ascent renders took 6x longer per frame. These tests pin the
checks that now stop that:

* build-provenance.sh stops a build whose environment or compiler is not
  GCC 13 (it checks; it does not just load), refuses an install holding
  objects of another compiler or runtime, and writes build-provenance.json;
* library_provenance.py finds the mix in a program's libraries;
* the generator puts that check in every job, and refuses a --bin-path whose
  programs mix builds.

Only Python, bash and (for the compiled cases) gcc are needed; the Cray
`module` command and compiler wrappers are stubbed.

    python -m unittest -v Miniapps/gray-scott/sites/shaheen/tests/test_build_provenance.py
"""
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SHAHEEN = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(SHAHEEN, "..", "..", "..", ".."))
SCRIPTS = os.path.join(SHAHEEN, "2026-WOIV-scripts")
GENERATOR = os.path.join(SCRIPTS, "generate_experiments.py")
BP = os.path.join(SHAHEEN, "build-provenance.sh")
sys.path.insert(0, SCRIPTS)
import library_provenance as lp  # noqa: E402

GCC = shutil.which("gcc")
GXX = shutil.which("g++")


def gcc_major():
    out = subprocess.run(
        [GCC, "-dumpversion"], stdout=subprocess.PIPE, universal_newlines=True
    )
    return out.stdout.strip().split(".")[0]


# The ldd lines of the sweep's gray-scott with the CCE-built Ascent
# (runs/<id>_tel_ldd.txt, 25 Nov 2026), cut to the libraries that matter.
CCE_LDD = """== /scratch/x/install-meshindex/gray-scott
\tlinux-vdso.so.1 (0x00007fff41ff7000)
\tlibascent_mpi.so => /scratch/x/ascent-checkout/lib/libascent_mpi.so (0x00007f20b2189000)
\tlibgomp.so.1 => /usr/lib64/libgomp.so.1 (0x00007f93e370d000)
\tlibmpi_gnu_123.so.12 => /opt/cray/pe/mpich/8.1.32/ofi/gnu/12.3/lib/libmpi_gnu_123.so.12 (0x00007f93e0dd2000)
\tlibcraymp.so.2 => /opt/cray/pe/lib64/cce/libcraymp.so.2 (0x00007f93e005c000)
\tlibmpi_cray.so.12 => /opt/cray/pe/lib64/libmpi_cray.so.12 (0x00007f93dd880000)
\tlibc.so.6 => /lib64/libc.so.6 (0x00007f93dc000000)
\t/lib64/ld-linux-x86-64.so.2 (0x00007f93ecb00000)
"""
GNU_LDD = """== /scratch/x/install-meshindex/gray-scott
\tlibascent_mpi.so => /scratch/x/ascent-checkout/lib/libascent_mpi.so (0x00007f20b2189000)
\tlibgomp.so.1 => /usr/lib64/libgomp.so.1 (0x00007f93e370d000)
\tlibmpi_gnu_123.so.12 => /opt/cray/pe/mpich/8.1.32/ofi/gnu/12.3/lib/libmpi_gnu_123.so.12 (0x00007f93e0dd2000)
\tlibc.so.6 => /lib64/libc.so.6 (0x00007f93dc000000)
"""


def write_stub(path, body):
    with open(path, "w") as f:
        f.write("#!/bin/bash\n" + body + "\n")
    os.chmod(path, 0o755)


class LibraryCheck(unittest.TestCase):
    """library_provenance.py on ldd captures (no compiler needed)."""

    def test_cce_ascent_mix_is_found(self):
        r = lp.check(lp.parse_ldd(CCE_LDD))
        prog = r["programs"]["/scratch/x/install-meshindex/gray-scott"]
        self.assertEqual(prog["openmp_runtimes"], ["libcraymp", "libgomp"])
        self.assertEqual(prog["mpi_libraries"], ["libmpi_cray", "libmpi_gnu_123"])
        text = " ".join(r["warnings"])
        self.assertIn("2 OpenMP runtimes", text)
        self.assertIn("2 MPI libraries", text)

    def test_clean_gnu_stack_has_no_warning(self):
        r = lp.check(lp.parse_ldd(GNU_LDD))
        self.assertEqual(r["warnings"], [])

    def test_missing_library_is_a_warning(self):
        r = lp.check(lp.parse_ldd("== /x/prog\n\tlibfoo.so.1 => not found\n"))
        self.assertIn("cannot find libfoo.so.1", " ".join(r["warnings"]))

    def test_report_is_loud_and_job_keeps_going(self):
        with tempfile.TemporaryDirectory() as t:
            ldd = os.path.join(t, "ldd.txt")
            with open(ldd, "w") as f:
                f.write(CCE_LDD)
            out = os.path.join(t, "libraries.json")
            r = subprocess.run(
                [
                    sys.executable,
                    os.path.join(SCRIPTS, "library_provenance.py"),
                    "--ldd-file",
                    ldd,
                    "--json",
                    out,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
            )
            self.assertEqual(r.returncode, 0, "without --strict a job must not stop")
            self.assertIn("WARNING: BUILD PROVENANCE", r.stdout)
            with open(out) as f:
                self.assertEqual(len(json.load(f)["warnings"]), 2)
            r = subprocess.run(
                [
                    sys.executable,
                    os.path.join(SCRIPTS, "library_provenance.py"),
                    "--ldd-file",
                    ldd,
                    "--strict",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            self.assertEqual(r.returncode, 1)

    def test_compiler_from_comment(self):
        self.assertEqual(
            lp.compiler_of(
                ["GCC: (SUSE Linux) 11.3.0", "Cray clang version 19.0.0  (cc4d36e)"]
            ),
            "cce 19.0.0",
        )
        self.assertEqual(
            lp.compiler_of(
                ["GCC: (SUSE Linux) 7.5.0", "GCC: (SUSE Linux) 13.3.1 20250313"]
            ),
            "gcc 13.3.1",
        )
        self.assertIsNone(lp.compiler_of([]))


@unittest.skipUnless(GCC and GXX, "needs gcc and g++")
class CompiledObjects(unittest.TestCase):
    """The ELF reader, the install scan and build-provenance.sh on real objects."""

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="vv-bp-test-")
        self.want = "gcc-" + gcc_major()

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def lib(self, name, extra_src="", libs=()):
        src = os.path.join(self.t, name + ".c")
        with open(src, "w") as f:
            f.write(
                "int %s_f(void){return 1;}\n%s\n" % (name.replace("-", "_"), extra_src)
            )
        out = os.path.join(self.t, "install", "lib", "lib%s.so" % name)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        # --no-as-needed: Ubuntu's gcc drops a library no symbol uses.
        cmd = [
            GCC,
            "-shared",
            "-fPIC",
            src,
            "-o",
            out,
            "-L" + self.t,
            "-Wl,--no-as-needed",
        ] + list(libs)
        subprocess.run(cmd, check=True)
        return out

    def fake_runtime(self, soname):
        """An empty shared library named like a runtime, to link against."""
        src = os.path.join(self.t, "empty.c")
        with open(src, "w") as f:
            f.write("int fake_runtime_symbol(void){return 0;}\n")
        stem = soname.split(".so")[0]
        subprocess.run(
            [
                GCC,
                "-shared",
                "-fPIC",
                src,
                "-o",
                os.path.join(self.t, stem + ".so"),
                "-Wl,-soname," + soname,
            ],
            check=True,
        )
        return "-l" + stem[3:]

    def test_elf_reader_matches_readelf(self):
        path = self.lib("plain", libs=[self.fake_runtime("libgomp.so.1")])
        comments, needed = lp.elf_info(path)
        self.assertEqual(lp.family(lp.compiler_of(comments)), self.want)
        self.assertIn("libgomp.so.1", needed)

    def test_scan_refuses_cce_objects_and_runtimes(self):
        self.lib("good")
        # What a CCE object looks like to the check: its .comment names Cray clang.
        self.lib(
            "cce",
            '__asm__(".section .comment\\n.string \\"Cray clang version 19.0.0\\"\\n.previous");',
        )
        self.lib("omp", libs=[self.fake_runtime("libcraymp.so.2")])
        self.lib("mpi", libs=[self.fake_runtime("libmpi_cray.so.12")])
        r = lp.scan(os.path.join(self.t, "install"), self.want)
        text = "\n".join(r["warnings"])
        self.assertIn("libcce.so: built by cce-19", text)
        self.assertIn("libomp.so: needs libcraymp.so.2", text)
        self.assertIn("libmpi.so: needs libmpi_cray.so.12", text)
        self.assertNotIn("libgood.so", text)
        # A prebuilt download can be noted instead of refused.
        r = lp.scan(os.path.join(self.t, "install"), self.want, allow=r"/libcce\.so$")
        self.assertNotIn("libcce.so", "\n".join(r["warnings"]))
        self.assertIn("libcce.so", "\n".join(r["notes"]))

    def run_bp(
        self,
        body,
        pe_env="GNU",
        modules="PrgEnv-gnu/8.6.0\ngcc-native/13.2",
        cc_version=None,
    ):
        """Run build-provenance.sh functions with stubbed module and wrappers."""
        bin_dir = os.path.join(self.t, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        for w, real in (("cc", GCC), ("CC", GXX)):
            if cc_version:
                write_stub(
                    os.path.join(bin_dir, w),
                    'if [ "$1" = --version ]; then echo "%s"; exit 0; fi\nexec %s "$@"'
                    % (cc_version, real),
                )
            else:
                write_stub(os.path.join(bin_dir, w), 'exec %s "$@"' % real)
        script = (
            "set -e\n"
            "module() { printf '%%b\\n' \"%s\"; }\n"
            "export PE_ENV=%s BP_GCC_MAJOR=%s\n"
            "source %s\n%s\n"
        ) % (modules.replace("\n", "\\n"), pe_env, gcc_major(), BP, body)
        env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"])
        return subprocess.run(
            ["bash", "-c", script],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=120,
        )

    def test_compiler_check_passes_on_gcc(self):
        r = self.run_bp("bp_check_compiler")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("compiler checked", r.stdout)

    def test_cray_environment_stops_the_build(self):
        # The 23 Nov build: PrgEnv-gnu failed to load, PrgEnv-cray stayed.
        r = self.run_bp(
            "bp_check_compiler; echo GO_ON",
            pe_env="CRAY",
            modules="PrgEnv-cray/8.6.0\ncce/19.0.0",
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not GNU", r.stdout)
        self.assertNotIn("GO_ON", r.stdout)

    def test_two_prgenvs_stop_the_build(self):
        r = self.run_bp(
            "bp_check_compiler", modules="PrgEnv-gnu/8.6.0\nPrgEnv-cray/8.6.0"
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("another PrgEnv", r.stdout)

    def test_cray_wrapper_stops_the_build(self):
        r = self.run_bp("bp_check_compiler", cc_version="Cray clang version 19.0.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not GCC", r.stdout)

    def test_wrong_gcc_major_stops_the_build(self):
        r = self.run_bp("BP_GCC_MAJOR=99; bp_check_compiler")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not GCC 99", r.stdout)

    def test_install_check_and_provenance_file(self):
        self.lib("good")
        inst = os.path.join(self.t, "install")
        r = self.run_bp(
            'bp_check_install %s; bp_write %s demo "" -- -DFOO=ON "a b"' % (inst, inst)
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(inst, "build-provenance.json")) as f:
            p = json.load(f)
        self.assertEqual(p["component"], "demo")
        self.assertEqual(p["configure"], ["-DFOO=ON", "a b"])
        self.assertEqual(p["compiler"]["PE_ENV"], "GNU")
        self.assertIn("PrgEnv-gnu/8.6.0", p["modules"])
        self.assertEqual(p["install_check"]["compilers"], {self.want: 1})
        for key in ("built_utc", "host", "script", "source"):
            self.assertIn(key, p)
        # A run's library check finds the file from the library's path.
        self.assertEqual(
            lp.find_provenance(os.path.join(inst, "lib", "libgood.so")),
            os.path.join(inst, "build-provenance.json"),
        )

    def test_an_environment_that_moves_the_install_stops_the_build(self):
        # DESTDIR puts it in $DESTDIR$PREFIX, and CMAKE_INSTALL_MODE can
        # leave links into the build directory: the prefix would keep an
        # older build's files, which the record would then describe.
        for name, value in (
            ("DESTDIR", "/elsewhere"),
            ("CMAKE_INSTALL_MODE", "ABS_SYMLINK"),
        ):
            with self.subTest(name=name):
                r = self.run_bp("export %s=%s; bp_env_gnu; echo GO_ON" % (name, value))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("BUILD STOPPED: %s is set" % name, r.stdout)
                self.assertNotIn("GO_ON", r.stdout)
        # So does one that a loaded module sets: a copy of the script with a
        # MODULES.sh of its own.
        copy = os.path.join(self.t, "scripts")
        os.makedirs(copy)
        shutil.copy(BP, copy)
        with open(os.path.join(copy, "MODULES.sh"), "w") as f:
            f.write("export DESTDIR=/elsewhere\n")
        r = self.run_bp(
            "source %s/build-provenance.sh; bp_check_compiler() { echo GO_ON; }; "
            "bp_env_gnu" % copy
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("BUILD STOPPED: DESTDIR is set", r.stdout)
        self.assertNotIn("GO_ON", r.stdout)
        # Set but empty changes nothing for CMake or make.
        r = self.run_bp("export DESTDIR= CMAKE_INSTALL_MODE=; bp_check_environment")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_the_record_shows_what_configured_the_build(self):
        # Flags reach a build from the environment, or stay in the cache of
        # a build directory used before: the configure line shows neither.
        inst = os.path.join(self.t, "install")
        build = os.path.join(self.t, "build")
        os.makedirs(inst)
        os.makedirs(build)
        manifest = os.path.join(build, "install_manifest.txt")
        open(manifest, "w").close()
        with open(os.path.join(build, "CMakeCache.txt"), "w") as f:
            f.write(
                "# a comment\n//help\n"
                "CMAKE_BUILD_TYPE:STRING=RelWithDebInfo\n"
                "CMAKE_CXX_FLAGS:STRING=-O1 -DX=1\n"
                "CMAKE_CXX_FLAGS-ADVANCED:INTERNAL=1\n"
                "Ascent_DIR:PATH=/a/b=c\n"
                "CMAKE_AR:FILEPATH=/usr/bin/ar\n"
            )
        setup = (
            "unset CFLAGS LDFLAGS CMAKE_PREFIX_PATH; "
            "export CXXFLAGS='-O1 -g' CMAKE_TOOLCHAIN_FILE=/t.cmake "
            "SLURM_SUBMIT_DIR=/home/me MY_SECRET=no; "
        )
        r = self.run_bp(
            setup + 'BP_MANIFEST=%s bp_write %s gray-scott "" --' % (manifest, inst)
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(inst, "build-provenance.json")) as f:
            p = json.load(f)
        self.assertEqual(
            p["cmake_cache"],
            {
                "CMAKE_BUILD_TYPE": "RelWithDebInfo",
                "CMAKE_CXX_FLAGS": "-O1 -DX=1",
                "Ascent_DIR": "/a/b=c",
            },
        )
        env = p["environment"]
        self.assertEqual(env["CXXFLAGS"], "-O1 -g")
        self.assertEqual(env["CMAKE_TOOLCHAIN_FILE"], "/t.cmake")
        # Every job's libraries report copies the record: no paths of the
        # person's that say nothing about the build.
        for name in ("CFLAGS", "MY_SECRET", "PATH", "HOME", "SLURM_SUBMIT_DIR"):
            self.assertNotIn(name, env)

    def test_the_record_withholds_what_could_be_a_secret(self):
        # Every job's libraries report copies the record (CodeRabbit on
        # #286): a value that names a token or a password, or a URL with a
        # user in it, stays in the build environment.
        inst = os.path.join(self.t, "install")
        build = os.path.join(self.t, "build")
        os.makedirs(inst)
        os.makedirs(build)
        manifest = os.path.join(build, "install_manifest.txt")
        open(manifest, "w").close()
        with open(os.path.join(build, "CMakeCache.txt"), "w") as f:
            f.write(
                "CMAKE_CXX_FLAGS:STRING=-O2 -DAPI_TOKEN=hush\n"
                "CMAKE_C_FLAGS:STRING=-O2\n"
                "Foo_DIR:PATH=https://me:hush@host/foo\n"
                "SITE_TOKEN_DIR:PATH=/hush\n"
            )
        r = self.run_bp(
            "export CFLAGS='-O2 \"-DDB_PASSWORD=a hush\"' CXXFLAGS=-O2 "
            "CMAKE_MINE=hush CMAKE_PREFIX_PATH=/a:/b "
            "CMAKE_CXX_COMPILER_LAUNCHER=ccache CMAKE_C_LINKER_LAUNCHER=ccache "
            "CMAKE_EXPORT_COMPILE_COMMANDS=ON; "
            'BP_MANIFEST=%s bp_write %s gray-scott "" -- cfg -DCMAKE_BUILD_TYPE=Release '
            "'-DMY_SECRET=a hush' --api-key hush -DX=git+https://hush@host/x -DY=1 "
            "https://me:hush@host/x 'https://me:hush@host/x?a=b'" % (manifest, inst)
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(inst, "build-provenance.json")) as f:
            text = f.read()
        self.assertNotIn("hush", text)
        p = json.loads(text)
        self.assertEqual(
            p["configure"],
            [
                "cfg",
                "-DCMAKE_BUILD_TYPE=Release",
                "-DMY_SECRET=<...>",
                "--api-key",
                "<...>",
                "-DX=<...>",
                "-DY=1",
                "<...>",
                "<...>",
            ],
        )
        self.assertEqual(
            p["cmake_cache"],
            {
                "CMAKE_CXX_FLAGS": "<...>",
                "CMAKE_C_FLAGS": "-O2",
                "Foo_DIR": "<...>",
                "SITE_TOKEN_DIR": "<...>",
            },
        )
        env = p["environment"]
        self.assertEqual(env["CFLAGS"], "<...>")
        self.assertEqual(env["CXXFLAGS"], "-O2")
        # CMake's own variables are recorded; of any other CMAKE_ name, only
        # that it was set.
        self.assertEqual(env["CMAKE_PREFIX_PATH"], "/a:/b")
        self.assertEqual(env["CMAKE_CXX_COMPILER_LAUNCHER"], "ccache")
        self.assertEqual(env["CMAKE_C_LINKER_LAUNCHER"], "ccache")
        self.assertEqual(env["CMAKE_EXPORT_COMPILE_COMMANDS"], "ON")
        self.assertEqual(env["CMAKE_MINE"], "<...>")

    def recorded_arguments(self, *args):
        inst = os.path.join(self.t, "arguments")
        r = self.run_bp(
            'bp_write %s x "" -- %s' % (inst, " ".join(shlex.quote(a) for a in args))
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(inst, "build-provenance.json")) as f:
            return json.load(f)["configure"]

    def test_what_looks_like_a_secret_is_withheld(self):
        secret = [
            "-DLICENSE_KEY=hush",
            "-DSSH_KEY=hush",
            "-DKEY=hush",
            "-DDB_PWD=hush",
            "-DDB_PASS=hush",
            "-DGITHUB_PAT=hush",
            "--pass",
            "hush",
            "--header",
            "Authorization: Bearer hush",
            "-Chttps://me:hush@h/x",
            "--header",
            "Authorization: Bearer hush==",
            "X-Token: hush=",
            "X-Token:hush==",
            "-DAPI_KEYS=hush",
            "-DACCESS_KEYID=hush",
            'CFLAGS=-O2 "-DKEY=a hush"',
            "KEY=hush",
            "-DARGS=A;KEY=hush",
            "-DARGS=A PWD=hush",
            "-DARGS=A,KEY=hush",
            "-DARGS='KEY=hush'",
            '-DARGS="KEY=hush"',
            "-DX=AKIA" + "hush" * 4,
            "-DLICENSE_KEYS=hush",
            "-DLicenseKey=hush",
            "-DCREDS=hush",
            "-HAuthorization: Basic hush",
            "bearer hush",
            "-HX-Token: hush",
            "--token:hush",
            "-DX=ghp_hush" + "0" * 32,
            "-DX=github_pat_hush0",
            "-DX=glpat-hush0",
            "-DX=hf_hush" + "0" * 30,
            "https://h/x?key=hush",
            "https://h/x?X-Amz-Signature=hush",
            "-DU=https://h/x?a=1&sig=hush",
        ]
        got = self.recorded_arguments(*secret)
        self.assertEqual(len(got), len(secret))
        self.assertNotIn("hush", " ".join(got))
        # And what a build is really given stays readable.
        plain = [
            "-DHDF5_PASS_THROUGH=ON",
            "-DKEYUTILS_DIR=/a/b",
            "-DCMAKE_INSTALL_RPATH=/a/path;/b/patches",
            "-DURL=https://github.com/a/b.git",
            "-DPASSES=3",
            "--prefix=/a/monkey",
            "-DHDF5_DIR=/a/half_float",
            "-DX=/a/halfhf_" + "a" * 20,
            "-DX=hf_short",
            "-fopenmp",
            "-Wl,-rpath,/a/lib:/b/lib",
            "patch=/a/b.patch",
        ]
        self.assertEqual(self.recorded_arguments(*plain), plain)

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_killed_build_keeps_its_lock_until_its_install_ends(self):
        # bash dies of a TERM at once and leaves cmake --install running: a
        # second build would then have the prefix to itself, and the first
        # one's install would land on top of it.
        for name, status in (("SIGTERM", 143), ("SIGHUP", 129), ("SIGINT", 130)):
            with self.subTest(signal=name):
                inst = os.path.join(self.t, name)
                lock = os.path.join(inst, ".build-lock")
                started, go, done = [
                    os.path.join(inst, f) for f in ("started", "go", "done")
                ]
                os.makedirs(inst)
                number = getattr(signal, name)
                build = subprocess.Popen(
                    [
                        "bash",
                        "-c",
                        "set -e; source %s; bp_lock %s; "
                        'sh -c \'trap "" HUP INT TERM; touch %s; n=0; '
                        "while [ ! -e %s ] && [ $n -lt 300 ]; do "
                        "sleep 0.1; n=$((n + 1)); done; touch %s'; echo ON"
                        % (BP, inst, started, go, done),
                    ],
                    stdout=subprocess.PIPE,
                    universal_newlines=True,
                    # bash cannot trap what nohup left ignored.
                    preexec_fn=lambda n=number: signal.signal(n, signal.SIG_DFL),
                )
                self.assertGreater(build.pid, 1)
                until = time.time() + 30
                while not os.path.exists(started) and time.time() < until:
                    time.sleep(0.05)
                build.send_signal(number)
                time.sleep(0.5)  # an untrapped signal would end it now
                running, held = build.poll() is None, os.path.isdir(lock)
                open(go, "w").close()
                out = build.communicate(timeout=60)[0]
                self.assertTrue(running and held)
                self.assertEqual((build.returncode, out), (status, ""))
                self.assertTrue(os.path.exists(done))
                self.assertFalse(os.path.exists(lock))

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_build_stopped_at_its_lock_leaves_none(self):
        # Stopped right after its mkdir, before the lock was on the list that
        # is freed (CodeRabbit on #286), or half way through freeing it: a
        # lock stayed behind, and every later build refused to start. To the
        # build alone (kill), or to its whole group (Ctrl-C).
        for target in ("$$", "0"):
            for name, status in (("TERM", 143), ("HUP", 129), ("INT", 130)):
                stop = 'command %%s "$@"; local s=$?; kill -s %s %s; return $s' % (
                    name,
                    target,
                )
                for command, want, said in (
                    ("mkdir", status, ""),
                    ("rm", 0, "HELD\n"),  # as it ends: its work is done
                ):
                    with self.subTest(command=command, signal=name, to=target):
                        inst = os.path.join(self.t, "-".join((command, name, target)))
                        os.makedirs(inst)
                        r = self.run_group(
                            "%s() { %s; }; bp_lock '%s'; echo HELD"
                            % (command, stop % command, inst)
                        )
                        self.assertEqual((r.returncode, r.stdout), (want, said))
                        self.assertEqual(os.listdir(inst), [])

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_build_stopped_as_it_begins_to_free_its_lock(self):
        # Before the clean-up at its exit ignores signals: the stop ends that
        # clean-up, so it frees the lock itself.
        inst = os.path.join(self.t, "install")
        os.makedirs(inst)
        r = self.run_group(
            'bp_lock %s; trap() { [ -n "$1$once" ] || { once=1; kill -s TERM $$; }; '
            'builtin trap "$@"; }; echo HELD' % inst
        )
        self.assertEqual((r.returncode, r.stdout), (143, "HELD\n"))
        self.assertEqual(os.listdir(inst), [])

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_build_stopped_at_another_builds_lock_leaves_it(self):
        inst = os.path.join(self.t, "install")
        lock = os.path.join(inst, ".build-lock")
        os.makedirs(lock)
        r = self.run_group(
            'mkdir() { command mkdir "$@" 2>/dev/null; kill -s TERM 0; return 1; }; '
            "bp_lock %s; echo HELD" % inst
        )
        self.assertEqual((r.returncode, r.stdout), (143, ""))
        self.assertTrue(os.path.isdir(lock))

    def run_group(self, body):
        """bp functions in a process group of their own, so that "kill 0"
        reaches it and nothing else, with no signal left ignored."""

        def default():
            for name in ("SIGHUP", "SIGINT", "SIGTERM"):
                signal.signal(getattr(signal, name), signal.SIG_DFL)

        return subprocess.run(
            ["bash", "-c", "set -e; source %s; %s" % (BP, body)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            start_new_session=True,
            preexec_fn=default,
            timeout=60,
        )

    def test_a_writer_that_outlives_a_killed_build_publishes_nothing(self):
        # After kill -9 the README's check looks for the build's cmake and
        # make. A record writer still running then must not put its record
        # into a prefix that another build may already have.
        for name, body in (
            ("build-provenance.json", 'bp_write %s demo "" --'),
            ("build-check.json", "bp_check_install %s"),
            (
                "build-libraries.json",
                "bp_library_check %s/build-libraries.json --binaries /bin/sh",
            ),
        ):
            with self.subTest(file=name):
                inst = os.path.join(self.t, name + ".d")
                os.makedirs(inst)
                started, go, done = [
                    os.path.join(self.t, name + "." + f)
                    for f in ("started", "go", "done")
                ]
                bin_dir = os.path.join(self.t, name + ".bin")
                os.makedirs(bin_dir)
                write_stub(
                    os.path.join(bin_dir, "python3"),
                    "touch %s; n=0; while [ ! -e %s ] && [ $n -lt 300 ]; do "
                    'sleep 0.1; n=$((n + 1)); done; %s "$@"; touch %s'
                    % (started, go, sys.executable, done),
                )
                for wrapper in ("cc", "CC"):
                    write_stub(os.path.join(bin_dir, wrapper), "echo stub")
                build = subprocess.Popen(
                    [
                        "bash",
                        "-c",
                        "set -e; module() { :; }; source %s; bp_lock %s; %s"
                        % (BP, inst, body % inst),
                    ],
                    env=dict(
                        os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"]
                    ),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.assertGreater(build.pid, 1)
                self.wait_for(started)
                build.kill()
                build.wait()
                open(go, "w").close()
                self.wait_for(done)
                # It did write one, under another name.
                self.assertTrue(
                    [f for f in os.listdir(inst) if f.startswith(name + ".new.")]
                )
                self.assertFalse(os.path.exists(os.path.join(inst, name)))

    def test_a_writer_that_fails_leaves_no_partial_file(self):
        inst = os.path.join(self.t, "install")
        os.makedirs(inst)
        os.makedirs(os.path.join(self.t, "failing"))
        # Each writer stops part way, as on a full disk.
        write_stub(
            os.path.join(self.t, "failing", "python3"),
            'if [ -n "${BP_OUT:-}" ]; then echo part > "$BP_OUT"; exit 1; fi\n'
            'for last; do :; done; echo part > "$last.tmp"; exit 1',
        )
        for body in (
            'bp_write %s demo "" --' % inst,
            "bp_library_check %s/build-libraries.json --binaries /bin/sh" % inst,
        ):
            with self.subTest(body=body):
                r = self.run_bp("PATH=%s/failing:$PATH; %s" % (self.t, body))
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertEqual(os.listdir(inst), [])

    def wait_for(self, path):
        until = time.time() + 30
        while not os.path.exists(path) and time.time() < until:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(path), path)

    def test_a_lock_that_is_not_this_builds_stays(self):
        inst = os.path.realpath(os.path.join(self.t, "install"))
        lock = os.path.join(inst, ".build-lock")
        os.makedirs(inst)
        # Somebody removed this build's lock and started another.
        r = self.run_bp("bp_lock %s; echo other pid 7 > %s/owner" % (inst, lock))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(os.listdir(lock), ["owner"])
        # Something else of that name: no lock can be made.
        shutil.rmtree(lock)
        open(lock, "w").close()
        r = self.run_bp("bp_lock %s; echo GO_ON" % inst)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("BUILD STOPPED: cannot make %s" % lock, r.stdout)
        self.assertNotIn("GO_ON", r.stdout)
        # A lock nobody could write a name into is not left behind.
        os.remove(lock)
        r = self.run_bp(
            'mkdir() { command mkdir "$@" && command mkdir "$1/owner"; }; '
            "bp_lock %s; echo GO_ON" % inst
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("BUILD STOPPED: cannot write %s/owner" % lock, r.stdout)
        self.assertNotIn("GO_ON", r.stdout)
        self.assertFalse(os.path.exists(lock))

    def test_build_gray_scott_installs_through_bp_install(self):
        with open(os.path.join(os.path.dirname(BP), "build-gray-scott.sh")) as f:
            code = [line for line in f if not line.lstrip().startswith("#")]
        self.assertIn('bp_install . "$PREFIX"\n', code)
        self.assertNotIn("cmake --install", "".join(code))

    def test_an_install_removes_the_record_of_the_build_before(self):
        # A build that stops after it installed would else leave the older
        # build's record beside its own programs.
        inst = os.path.join(self.t, "install")
        os.makedirs(inst)
        names = ("build-provenance.json", "build-libraries.json", "build-check.json")
        for name in names + ("gray-scott",):
            open(os.path.join(inst, name), "w").close()
        r = self.run_bp(
            "cmake() { ls %s; echo CMAKE $*; return 3; }; "
            "bp_install build %s; echo GO_ON" % (inst, inst)
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(
            r.stdout.split("\n"), ["gray-scott", "CMAKE --install build", ""]
        )

    def test_one_build_at_a_time_uses_a_directory(self):
        # Two builds of one commit with the same prefix: the second could
        # install between the first's checks and its record, which would
        # then pair the second's program with the first's modules
        # (CodeRabbit on #286).
        inst = os.path.realpath(os.path.join(self.t, "install"))
        lock = os.path.join(inst, ".build-lock")
        os.makedirs(inst)
        # A second build, in a shell of its own while the first holds it.
        other = "bash -c 'source %s; bp_lock %s; echo BOTH' || true; " % (BP, inst)
        r = self.run_bp("bp_lock %s; %stest -d %s; echo HELD" % (inst, other, lock))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("BUILD STOPPED: %s exists" % lock, r.stdout)
        self.assertIn(" pid ", r.stdout)
        self.assertIn("HELD", r.stdout)
        self.assertNotIn("BOTH", r.stdout)
        self.assertFalse(os.path.exists(lock))
        # Freed by a build that stops, too; the same directory named twice
        # (a prefix that is the build directory) is one lock.
        r = self.run_bp("bp_lock %s; bp_lock %s/.; echo TWICE; false" % (inst, inst))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("TWICE", r.stdout)
        self.assertFalse(os.path.exists(lock))

    def test_programs_are_only_those_this_build_installed(self):
        # The prefix may hold an older build's analysis-reader or a copy of
        # an earlier gray-scott: neither is this build's.
        inst = os.path.join(self.t, "install")
        build = os.path.join(self.t, "build")
        os.makedirs(inst)
        os.makedirs(build)
        for name in ("gray-scott", "analysis-reader", "gray-scott.prev"):
            write_stub(os.path.join(inst, name), "exit 0")
        # A program of the same name installed outside the prefix.
        other = os.path.join(self.t, "other")
        os.makedirs(other)
        write_stub(os.path.join(other, "analysis-reader"), "exit 1")
        manifest = os.path.join(build, "install_manifest.txt")
        with open(manifest, "w") as f:
            f.write("%s/./gray-scott\n%s/analysis-reader" % (inst, other))
        write = 'BP_MANIFEST=%s bp_write %s gray-scott "" --' % (manifest, inst)
        r = self.run_bp(write)
        self.assertEqual(r.returncode, 0, r.stdout)
        record = os.path.join(inst, "build-provenance.json")
        with open(record) as f:
            self.assertEqual(list(json.load(f)["programs"]), ["gray-scott"])
        # Without the list there is nothing to go by: no record is written.
        os.remove(record)
        os.remove(manifest)
        r = self.run_bp(write)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("BUILD STOPPED: no %s" % manifest, r.stdout)
        self.assertFalse(os.path.exists(record))

    def test_an_exported_source_records_its_commit(self):
        # gray-scott is built from a git archive export (README, "Build"),
        # which has no .git: its commit is in cmake/git_archive_commit.txt,
        # as cmake/gs_build_info.cmake reads it. Without it the record's
        # commit is null and no run can be tied to it (#182).
        src = os.path.join(self.t, "export")
        os.makedirs(os.path.join(src, "cmake"))
        commit = "5" * 40
        with open(os.path.join(src, "cmake", "git_archive_commit.txt"), "w") as f:
            f.write(commit + "\n")
        inst = os.path.join(self.t, "install")
        os.makedirs(inst)
        write_stub(os.path.join(inst, "gray-scott"), "exit 0")
        with open(os.path.join(inst, "README.md"), "w") as f:
            f.write("not a program\n")
        # The tree may sit inside some git repository; git must not find it.
        # A GS_SOURCE_COMMIT in the caller's shell must not stand in either.
        ceiling = "export GIT_CEILING_DIRECTORIES=%s; unset GS_SOURCE_COMMIT; " % self.t
        r = self.run_bp(ceiling + "bp_write %s gray-scott %s --" % (inst, src))
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(inst, "build-provenance.json")) as f:
            p = json.load(f)
        self.assertEqual(p["source"]["commit"], commit)
        self.assertEqual(p["source"]["describe"], "archive")
        # The installed programs' SHA-256, which a run's gs_build.json
        # matches the record by (a copy or chmod keeps it, unlike a time).
        with open(os.path.join(inst, "gray-scott"), "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(p["programs"], {"gray-scott": digest})
        # A checkout keeps the placeholder: git is asked, as before.
        with open(os.path.join(src, "cmake", "git_archive_commit.txt"), "w") as f:
            f.write("$Format:%H$\n")
        r = self.run_bp(ceiling + "bp_write %s gray-scott %s --" % (inst, src))
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(inst, "build-provenance.json")) as f:
            self.assertIsNone(json.load(f)["source"]["commit"])
        # A checkout whose HEAD holds the sources: git's commit is recorded.
        with open(os.path.join(src, "cmake", "gs_build_info.cmake"), "w") as f:
            f.write("# stand-in\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for args in (
            ["init", "-q"],
            ["add", "-A"],
            [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-q",
                "-m",
                "x",
            ],
        ):
            subprocess.run(
                ["git", "-C", src] + args,
                check=True,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        head = subprocess.run(
            ["git", "-C", src, "rev-parse", "HEAD"],
            check=True,
            env=env,
            stdout=subprocess.PIPE,
            universal_newlines=True,
        ).stdout.strip()
        r = self.run_bp(ceiling + "bp_write %s gray-scott %s --" % (inst, src))
        self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(inst, "build-provenance.json")) as f:
            self.assertEqual(json.load(f)["source"]["commit"], head)

    def test_a_copied_source_takes_gs_source_commit(self):
        # A source copied another way (no .git, the placeholder unexpanded)
        # gets its commit as cmake/gs_build_info.cmake does: from
        # GS_SOURCE_COMMIT, after the archive file and git. Inside another,
        # unrelated checkout git's commit is that checkout's, not the
        # copy's (#182).
        outer = os.path.join(self.t, "outer")
        src = os.path.join(outer, "vendor", "gray-scott")
        os.makedirs(os.path.join(src, "cmake"))
        with open(os.path.join(src, "cmake", "git_archive_commit.txt"), "w") as f:
            f.write("$Format:%H$\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for args in (
            ["init", "-q"],
            [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "x",
            ],
        ):
            subprocess.run(
                ["git", "-C", outer] + args,
                check=True,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        inst = os.path.join(self.t, "install")
        os.makedirs(inst)
        write_stub(os.path.join(inst, "gray-scott"), "exit 0")
        ceiling = "export GIT_CEILING_DIRECTORIES=%s; " % self.t

        def source(component, commit=None):
            set_commit = (
                "export GS_SOURCE_COMMIT=%s; " % commit
                if commit
                else "unset GS_SOURCE_COMMIT; "
            )
            r = self.run_bp(
                ceiling + set_commit + "bp_write %s %s %s --" % (inst, component, src)
            )
            self.assertEqual(r.returncode, 0, r.stdout)
            with open(os.path.join(inst, "build-provenance.json")) as f:
                return json.load(f)["source"]

        self.assertIsNone(source("gray-scott")["commit"])
        got = source("gray-scott", "6" * 40)
        self.assertEqual(
            (got["commit"], got["describe"]), ("6" * 40, "GS_SOURCE_COMMIT")
        )
        # GS_SOURCE_COMMIT is gray-scott's: another component's copy has none.
        self.assertIsNone(source("adios2", "6" * 40)["commit"])
        # Nor does one of its files added there lend the copy that
        # checkout's commit ...
        os.makedirs(os.path.join(src, "cmake"), exist_ok=True)
        with open(os.path.join(src, "cmake", "gs_build_info.cmake"), "w") as f:
            f.write("# stand-in\n")
        with open(os.path.join(src, "main.cpp"), "w") as f:
            f.write("int main() {}\n")
        subprocess.run(
            ["git", "-C", outer, "add", "vendor/gray-scott/main.cpp"],
            check=True,
            env=env,
            stdout=subprocess.PIPE,
        )
        self.assertIsNone(source("gray-scott")["commit"])
        # ... nor its own build script only staged there, not committed.
        subprocess.run(
            ["git", "-C", outer, "add", "vendor/gray-scott/cmake/gs_build_info.cmake"],
            check=True,
            env=env,
            stdout=subprocess.PIPE,
        )
        self.assertIsNone(source("gray-scott")["commit"])
        # ... nor a GIT_DIR in the environment (a git hook) another
        # repository's, even one that tracks the same file names.
        other = os.path.join(self.t, "other")
        os.makedirs(os.path.join(other, "cmake"))
        with open(os.path.join(other, "cmake", "gs_build_info.cmake"), "w") as f:
            f.write("# stand-in\n")
        for args in (
            ["init", "-q"],
            ["add", "cmake/gs_build_info.cmake"],
            [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-q",
                "-m",
                "x",
            ],
        ):
            subprocess.run(
                ["git", "-C", other] + args,
                check=True,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        ceiling += "export GIT_DIR=%s; " % os.path.join(other, ".git")
        self.assertIsNone(source("gray-scott")["commit"])
        # Only 7 to 64 hexadecimal digits are an export's commit, and a file
        # that is not text is none.
        with open(os.path.join(src, "cmake", "git_archive_commit.txt"), "w") as f:
            f.write("abc\n")
        self.assertIsNone(source("gray-scott")["commit"])
        with open(os.path.join(src, "cmake", "git_archive_commit.txt"), "wb") as f:
            f.write(b"\xff\xfe\n")
        self.assertIsNone(source("gray-scott")["commit"])

    def test_prefix_check_takes_the_configured_prefix(self):
        # CMake may be told the install prefix in ways no argument check
        # sees (--install-prefix, a -C cache script, a project include that
        # sets the variable): the prefix the install step will use, written
        # into cmake_install.cmake, and the cache's must both be the one the
        # checks and the record go to (pre-reviews of #286).
        build = os.path.join(self.t, "build")
        prefix = os.path.join(self.t, "install")
        os.makedirs(build)
        os.makedirs(prefix)
        os.symlink(prefix, os.path.join(self.t, "link"))
        cache = os.path.join(build, "CMakeCache.txt")
        install = os.path.join(build, "cmake_install.cmake")

        def check(cached, installs, end="\n"):
            for path in (cache, install):
                if os.path.exists(path):
                    os.remove(path)
            if cached is not None:
                with open(cache, "w", newline="") as f:
                    f.write("CMAKE_INSTALL_PREFIX:PATH=%s%s" % (cached, end))
            if installs is not None:
                with open(install, "w", newline="") as f:
                    f.write(
                        "# Set the install prefix%s"
                        "if(NOT DEFINED CMAKE_INSTALL_PREFIX)%s"
                        '  set(CMAKE_INSTALL_PREFIX "%s")%s'
                        "endif()%s" % (end, end, installs, end, end)
                    )
            return self.run_bp(
                "set -o pipefail; bp_check_prefix %s %s; echo GO_ON" % (build, prefix)
            )

        for same in (prefix, prefix + "/", "../install", os.path.join(self.t, "link")):
            with self.subTest(same=same):
                r = check(same, same)
                self.assertEqual(r.returncode, 0, r.stdout)
                self.assertIn("GO_ON", r.stdout)
        with self.subTest(same="CRLF"):
            r = check(prefix, prefix, end="\r\n")
            self.assertEqual(r.returncode, 0, r.stdout)
        for cached, installs in (
            ("/fromC", "/fromC"),
            ("../elsewhere", "../elsewhere"),
            (prefix, "/fromInclude"),
            ("/fromC", prefix),
            (None, prefix),
            (prefix, None),
            ("", prefix),
        ):
            with self.subTest(cached=cached, installs=installs):
                r = check(cached, installs)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("BUILD STOPPED", r.stdout)
                self.assertNotIn("GO_ON", r.stdout)

    def test_install_check_stops_on_a_cce_object(self):
        self.lib(
            "cce",
            '__asm__(".section .comment\\n.string \\"Cray clang version 19.0.0\\"\\n.previous");',
        )
        inst = os.path.join(self.t, "install")
        r = self.run_bp("bp_check_install %s; echo GO_ON" % inst)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("BUILD STOPPED", r.stdout)
        self.assertNotIn("GO_ON", r.stdout)


class BuildScripts(unittest.TestCase):
    def test_every_stack_build_script_checks_and_records(self):
        # Every build of the stack must check the compiler (not just load
        # modules), check its install and write build-provenance.json.
        for name in (
            "build-ascent.sh",
            "build-adios2.sh",
            "build-paraview.sh",
            "build-gray-scott.sh",
            "build-darshan.sh",
        ):
            with self.subTest(script=name):
                with open(os.path.join(SHAHEEN, name)) as f:
                    s = f.read()
                self.assertIn('source "$HERE/build-provenance.sh"', s)
                self.assertIn("bp_env_gnu", s)
                self.assertIn("bp_check_install", s)
                self.assertIn("bp_write", s)
                self.assertNotRegex(
                    s,
                    r"(?m)^\s*module load PrgEnv",
                    "module load of a PrgEnv fails silently",
                )
                r = subprocess.run(["bash", "-n", os.path.join(SHAHEEN, name)])
                self.assertEqual(r.returncode, 0)

    def test_build_gray_scott_refuses_another_install_prefix(self):
        # The record and the install checks go to the positional prefix; an
        # extra argument naming CMAKE_INSTALL_PREFIX (the last -D wins)
        # would install elsewhere and leave the prefix's older programs to
        # be recorded with this build (CodeRabbit on #286). Refused before
        # anything is made, in each form CMake takes it.
        script = os.path.join(SHAHEEN, "build-gray-scott.sh")
        # Every other form (a -C cache script) is caught after configuring,
        # from the prefix CMake recorded, before the build.
        with open(script) as f:
            s = f.read()
        # The commands in order; a comment may name them anywhere.
        commands = re.sub(r"(?m)^\s*#.*\n", "", s)
        order = [
            commands.index(c)
            for c in (
                'bash "$HERE/config.bash" "${ARGS[@]}"\n',
                'bp_check_prefix "$(pwd)" "$PREFIX"\n',
                "cmake --build . ",
                'bp_install . "$PREFIX"\n',
            )
        ]
        self.assertEqual(order, sorted(order))
        # The record lists the programs of this install only.
        self.assertRegex(
            s, r'BP_MANIFEST="?\$\(pwd\)/install_manifest.txt"? +(\\\n *)?bp_write'
        )
        with tempfile.TemporaryDirectory() as t:
            prefix = os.path.join(t, "install")
            # Should the refusal ever fail, the script must not go on to
            # configure and build in the checkout, even where the module
            # command exists (Shaheen): module fails here.
            stop = os.path.join(t, "no-module.sh")
            with open(stop, "w") as f:
                f.write(
                    'module() { echo "module disabled by the test" >&2; return 1; }\n'
                )
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("BASH_FUNC_module") and k != "MODULEPATH"
            }
            env["BASH_ENV"] = stop
            for extra in (
                ["-DCMAKE_INSTALL_PREFIX=/new"],
                ["-DCMAKE_INSTALL_PREFIX:PATH=/new"],
                ["-D", "CMAKE_INSTALL_PREFIX=/new"],
                ["-UCMAKE_INSTALL_PREFIX"],
                ["-UCMAKE_*"],
                ["-U", "CMAKE_INSTALL_*"],
                ["--install-prefix=/new"],
                ["--install-prefix", "/new"],
                # These configure another build directory than the one the
                # script builds and checks.
                ["--preset=default"],
                ["--preset", "default"],
                ["-B/elsewhere"],
                ["-B", "/elsewhere"],
                ["-S/elsewhere"],
                ["-S", "/elsewhere"],
            ):
                with self.subTest(extra=extra):
                    r = subprocess.run(
                        ["bash", script, "build-x", prefix] + extra,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        universal_newlines=True,
                        env=env,
                    )
                    self.assertEqual(r.returncode, 2, r.stdout)
                    self.assertIn("give ", r.stdout)
                    self.assertFalse(os.path.exists(prefix))
                    self.assertFalse(
                        os.path.exists(os.path.join(SHAHEEN, "..", "..", "build-x"))
                    )
            # config.bash would configure this tree, while the record
            # describes the checkout the script is in.
            r = subprocess.run(
                ["bash", script, "build-x", prefix],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                env=dict(env, GS_SOURCE_DIR="/elsewhere"),
            )
            self.assertEqual(r.returncode, 2, r.stdout)
            self.assertIn("GS_SOURCE_DIR", r.stdout)
            self.assertFalse(os.path.exists(prefix))
            # Another build is using the prefix: this one stops before it
            # makes or changes anything, and leaves that build's lock.
            lock = os.path.join(os.path.realpath(prefix), ".build-lock")
            os.makedirs(lock)
            r = subprocess.run(
                ["bash", script, "build-x", prefix],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                env=env,
            )
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("BUILD STOPPED: %s exists" % lock, r.stdout)
            self.assertEqual(os.listdir(prefix), [".build-lock"])
            self.assertFalse(
                os.path.exists(os.path.join(SHAHEEN, "..", "..", "build-x"))
            )
            # The same for the build directory, in a copy of the tree; the
            # prefix this build had taken is free again.
            tree = os.path.join(os.path.realpath(t), "gs")
            there = os.path.join(tree, "sites", "shaheen")
            os.makedirs(there)
            for name in ("build-gray-scott.sh", "build-provenance.sh"):
                shutil.copy(os.path.join(SHAHEEN, name), there)
            held = os.path.join(tree, "build-x", ".build-lock")
            os.makedirs(held)
            shutil.rmtree(lock)
            r = subprocess.run(
                ["bash", os.path.join(there, "build-gray-scott.sh"), "build-x", prefix],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                env=env,
            )
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("BUILD STOPPED: %s exists" % held, r.stdout)
            self.assertTrue(os.path.isdir(held))
            self.assertEqual(os.listdir(prefix), [])

    def test_build_paraview_takes_a_patched_source_tree(self):
        # The patched ParaView (README "ParaView") is built by build-paraview.sh
        # from the patched tree; a tree that is not 6.2.1, or an unknown option,
        # stops before anything is configured.
        script = os.path.join(SHAHEEN, "build-paraview.sh")
        with open(script) as f:
            s = f.read()
        self.assertIn("-Dparaview_SOURCE_SELECTION=source", s)
        self.assertIn("PARAVIEW_SOURCE.txt", s)
        with tempfile.TemporaryDirectory() as t:
            sb, pv = os.path.join(t, "sb"), os.path.join(t, "pv")
            os.makedirs(sb)
            os.makedirs(pv)
            with open(os.path.join(pv, "version.txt"), "w") as f:
                f.write("6.1.0\n")
            r = subprocess.run(
                ["bash", script, sb, os.path.join(t, "b"), "--paraview-source", pv],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
            )
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("is not 6.2.1", r.stdout)
            self.assertFalse(os.path.exists(os.path.join(t, "b")))
            # a 6.2.1 tree without the patch record does not start either
            with open(os.path.join(pv, "version.txt"), "w") as f:
                f.write("6.2.1\n")
            r = subprocess.run(
                ["bash", script, sb, os.path.join(t, "b"), "--paraview-source", pv],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
            )
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("no PATCH_PROVENANCE.txt", r.stdout)
            self.assertFalse(os.path.exists(os.path.join(t, "b")))
            r = subprocess.run(
                ["bash", script, sb, os.path.join(t, "b"), "--bogus"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
            )
            self.assertEqual(r.returncode, 2, r.stdout)

    def test_build_paraview_viskores_check_spares_vtkmetaio(self):
        # ParaView's own libvtkmetaio contains "vtkm"; the check must name
        # Viskores and VTK-m libraries, not that substring.
        with open(os.path.join(SHAHEEN, "build-paraview.sh")) as f:
            s = f.read()
        m = re.search(
            r"find \"\$B/install/lib\" -maxdepth 1 (\\\(.*?\\\)) -print", s, re.S
        )
        self.assertIsNotNone(m)
        expr = m.group(1).replace("\\\n", " ")
        with tempfile.TemporaryDirectory() as t:
            for name in ("libvtkmetaio-pv6.2.so.1", "libvtkCommonCore-pv6.2.so.1"):
                open(os.path.join(t, name), "w").close()
            find = "find %s -maxdepth 1 %s -print" % (t, expr)
            r = subprocess.run(
                ["bash", "-c", find], stdout=subprocess.PIPE, universal_newlines=True
            )
            self.assertEqual(r.stdout.strip(), "")
            for name in (
                "libviskores_cont.so",
                "libvtkm_cont-1.9.so",
                "libvtkmdiympi-pv6.2.so",
                "libvtkvtkm-pv6.2.so",
            ):
                open(os.path.join(t, name), "w").close()
            r = subprocess.run(
                ["bash", "-c", find], stdout=subprocess.PIPE, universal_newlines=True
            )
            self.assertEqual(len(r.stdout.split()), 4, r.stdout)

    def test_readme_recipe_does_not_load_a_prgenv(self):
        # The README's Ascent recipe said `module load PrgEnv-gnu`, the
        # command that failed on 23 Nov 2026 (prose may still name it).
        with open(os.path.join(SHAHEEN, "README.md")) as f:
            blocks = re.findall(r"(?s)```.*?```", f.read())
        bad = [
            line
            for b in blocks
            for line in b.splitlines()
            if re.search(r"module load PrgEnv-", line)
        ]
        self.assertEqual(
            bad, [], "a README recipe loads a PrgEnv instead of swapping it"
        )


class Generator(unittest.TestCase):
    """The generated jobs check their libraries; the generator checks --bin-path."""

    def generate(self, bin_dir, path_prefix=None, extra=()):
        t = tempfile.mkdtemp(prefix="vv-bp-gen-")
        self.addCleanup(shutil.rmtree, t, True)
        env = dict(os.environ)
        if path_prefix:
            env["PATH"] = path_prefix + os.pathsep + env["PATH"]
        r = subprocess.run(
            [
                sys.executable,
                GENERATOR,
                "--repo-path",
                REPO,
                "--bin-path",
                bin_dir,
                "--results-dir",
                os.path.join(t, "runs"),
                "--output-dir",
                os.path.join(t, "scripts"),
                "--telemetry",
                "--repeats",
                "1",
            ]
            + list(extra),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            env=env,
        )
        return r, t

    def stub_bin(self):
        d = tempfile.mkdtemp(prefix="vv-bp-bin-")
        self.addCleanup(shutil.rmtree, d, True)
        for b in ("gray-scott", "analysis-reader"):
            write_stub(os.path.join(d, b), "exit 0")
        return d

    def test_every_job_checks_its_libraries_before_the_run(self):
        r, t = self.generate(self.stub_bin())
        self.assertEqual(r.returncode, 0, r.stdout[-2000:])
        jobs = sorted(glob.glob(os.path.join(t, "scripts", "*.sbat")))
        self.assertGreater(len(jobs), 200)
        for job in jobs:
            with open(job) as f:
                s = f.read()
            run_id = os.path.basename(job)[:-5]
            check = s.find("library_provenance.py")
            start = s.find('echo "PHASE run_start')
            with self.subTest(job=run_id):
                self.assertNotEqual(check, -1, "no library provenance check")
                self.assertLess(check, start, "the check must come before the run")
                self.assertIn('--binaries "$EXE_SIM" "$EXE_STAGE"', s)
                self.assertIn("--expect-compiler gcc-13", s)
                self.assertIn("%s_libraries.json" % run_id, s)
                self.assertNotRegex(
                    s[check:start], r"--strict", "a job warns; it never stops on this"
                )

    def mixed_ldd(self):
        d = tempfile.mkdtemp(prefix="vv-bp-ldd-")
        self.addCleanup(shutil.rmtree, d, True)
        body = CCE_LDD.split("\n", 1)[1].replace("\\t", "\t")
        write_stub(os.path.join(d, "ldd"), "cat <<'EOF'\n%sEOF" % body)
        return d

    def test_generator_refuses_programs_that_mix_builds(self):
        # The sweep's 23 Nov install-meshindex: CCE Ascent beside GCC 13.
        r, t = self.generate(self.stub_bin(), path_prefix=self.mixed_ldd())
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mix builds", r.stdout)
        self.assertEqual(glob.glob(os.path.join(t, "scripts", "*.sbat")), [])

    def test_allow_mixed_builds_is_explicit(self):
        r, t = self.generate(
            self.stub_bin(),
            path_prefix=self.mixed_ldd(),
            extra=["--allow-mixed-builds"],
        )
        self.assertEqual(r.returncode, 0, r.stdout[-2000:])
        self.assertIn("--allow-mixed-builds: generating anyway", r.stdout)


class InspectionFailures(unittest.TestCase):
    # CodeRabbit on #201: a program ldd cannot inspect used to pass --strict
    # with an empty library list.
    def test_missing_program_is_a_warning(self):
        text, failed = lp.run_ldd(["/nonexistent/gray-scott"])
        self.assertEqual(len(failed), 1)
        report = lp.check(lp.parse_ldd(text), "gcc-13", failed)
        self.assertTrue(any("could not be inspected" in w for w in report["warnings"]))

    def test_strict_refuses_a_missing_program(self):
        self.assertEqual(
            lp.main(
                [
                    "--binaries",
                    "/nonexistent/gray-scott",
                    "--expect-compiler",
                    "gcc-13",
                    "--strict",
                ]
            ),
            1,
        )


if __name__ == "__main__":
    unittest.main()
