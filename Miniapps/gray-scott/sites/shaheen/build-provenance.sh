#!/bin/bash
# Build provenance for the Shaheen III stack (sites/shaheen/README.md, "Build
# provenance"). Sourced by every build script here: build-ascent.sh (Ascent
# with Conduit and the rest of its dependencies), build-adios2.sh,
# build-paraview.sh, build-gray-scott.sh and build-darshan.sh.
#
#   bp_env_gnu              bp_check_environment, load the GNU programming
#                           environment (MODULES.sh), then bp_check_compiler
#   bp_check_environment    stop if a variable is set that would install
#                           outside the prefix, or only links into it
#   bp_lock DIR...          stop if another build holds DIR, else hold it
#                           until this script ends
#   bp_install BUILD DIR    cmake --install BUILD into the prefix DIR, whose
#                           records of an older build it removes first
#   bp_check_compiler       stop unless the compiler really is GCC $BP_GCC_MAJOR:
#                           PE_ENV, the module list, both wrappers' --version,
#                           and a probe compiled with -fopenmp, read back
#   bp_check_install DIR    stop if any ELF file under DIR was built by another
#                           compiler or needs another environment's OpenMP
#                           runtime or MPI library
#   bp_library_check REPORT ARGS...
#                           library_provenance.py ARGS, its report to REPORT
#   bp_write DIR COMPONENT SRC -- CONFIGURE ARGS...
#                           write DIR/build-provenance.json (after
#                           bp_check_install, whose result it includes);
#                           with BP_MANIFEST set to CMake's
#                           install_manifest.txt, its programs are only
#                           those that this install put in DIR, and the
#                           flags and package paths in the CMakeCache.txt
#                           beside it are recorded
#
# A build script sources this file, calls bp_env_gnu before configuring, and
# bp_check_install then bp_write on every install directory it made. set -e
# in the script is assumed: every check stops the build by exiting.
# Why checks and not just loads: the 23 Nov 2026 mesh-index Ascent build ran
# `module load PrgEnv-gnu`, which failed against the loaded PrgEnv-cray
# ("conflicts with the currently loaded module(s)"). The script went on, the
# cc/CC wrappers stayed CCE, and every Ascent library came out built by
# CrayClang 19 with libcraymp and libmpi_cray beside the GCC 13 stack. The
# sweep then ran it for six days. A failed module command does not stop a
# script, and a successful one does not prove what the wrappers will run;
# only the compiler's own output does.

BP_GCC_MAJOR=${BP_GCC_MAJOR:-13}   # MODULES.sh: gcc-native/13.2 is GCC 13.3.1
BP_HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BP_LIBPROV=$BP_HERE/2026-WOIV-scripts/library_provenance.py

bp_die() {
    echo "BUILD STOPPED: $*" >&2
    exit 1
}

bp_python() {
    # The system python3 (3.6 on Shaheen III) is enough; -I keeps a user's
    # site packages and PYTHONPATH out.
    python3 -I "$@"
}

# CMake's install and make both put DESTDIR in front of the prefix, and
# CMAKE_INSTALL_MODE can install links into the build directory. The checks
# and the record would then describe what an older build left in the prefix.
bp_check_environment() {
    local name
    for name in DESTDIR CMAKE_INSTALL_MODE; do
        [ -z "${!name:-}" ] \
            || bp_die "$name is set (${!name}): the install would not be the files in the prefix that are checked and recorded; unset $name"
    done
}

# bp_lock DIR...
# Hold each DIR (an install prefix, a build directory) until this script
# ends, however it ends short of SIGKILL. Without it a second build with the
# same prefix can install between this one's checks and its record, which
# then pairs that build's program with this one's modules. A directory is
# the lock: mkdir is atomic on every file system the builds use, between
# nodes too. A signal is trapped because bash would otherwise die of it at
# once, free the lock and leave its cmake --install running; with a trap it
# waits for the command it is running, then ends.
BP_LOCKS=()
BP_LOCK_OWNER=
bp_unlock() {
    local lock
    trap '' HUP INT TERM   # half way through it, a stop would leave a lock
    for lock in "${BP_LOCKS[@]}"; do
        # Not another build's, taken after somebody removed this one's.
        [ "$(cat "$lock/owner" 2>/dev/null)" = "$BP_LOCK_OWNER" ] || continue
        rm -f "$lock/owner" || true
        rmdir "$lock" || true
    done
    BP_LOCKS=()
}
bp_exit_on_stop() {
    trap 'bp_stopped 129' HUP
    trap 'bp_stopped 130' INT
    trap 'bp_stopped 143' TERM
}
bp_stopped() {
    bp_unlock   # not left to EXIT's trap, which this may have cut short
    exit "$1"
}
bp_lock() {
    local dir lock held made stop=
    trap bp_unlock EXIT
    bp_exit_on_stop
    [ -n "$BP_LOCK_OWNER" ] \
        || BP_LOCK_OWNER="$(hostname) pid $$ since $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    for dir in "$@"; do
        lock=$(realpath "$dir")/.build-lock
        for held in "${BP_LOCKS[@]}"; do
            [ "$held" != "$lock" ] || continue 2
        done
        # A stop between the mkdir and the list bp_unlock reads would leave
        # the lock behind: this shell notes it and ends after both. The
        # subshell ignores it, since Ctrl-C reaches mkdir too.
        trap 'stop=129' HUP
        trap 'stop=130' INT
        trap 'stop=143' TERM
        made=0
        (
            trap '' HUP INT TERM
            mkdir "$lock" || exit 1
            echo "$BP_LOCK_OWNER" > "$lock/owner" || { rm -rf "$lock"; exit 2; }
        ) || made=$?
        [ "$made" != 0 ] || BP_LOCKS+=("$lock")
        bp_exit_on_stop
        [ -z "$stop" ] || bp_stopped "$stop"
        [ "$made" != 2 ] || bp_die "cannot write $lock/owner"
        if [ "$made" != 0 ]; then
            [ -d "$lock" ] || bp_die "cannot make $lock"
            bp_die "$lock exists ($(cat "$lock/owner" 2>/dev/null || echo "no owner recorded")): another build is using this directory, or one was killed there. If none is running, remove $lock"
        fi
    done
}

# bp_library_check REPORT ARGS...
# library_provenance.py ARGS, its report to REPORT. This shell puts REPORT in
# its place, as bp_write does its record: after kill -9 a python that still
# runs then changes nothing in a prefix that may be another build's by now.
bp_library_check() {
    local report=$1 status=0
    shift
    bp_python "$BP_LIBPROV" "$@" --json "$report.new.$$" || status=$?
    rm -f "$report.new.$$.tmp"  # of a report that could not be written
    [ ! -f "$report.new.$$" ] || mv -f "$report.new.$$" "$report" || return 1
    return "$status"
}

# bp_install BUILD PREFIX
# cmake --install, after removing what an older build recorded in PREFIX: a
# build that stops from here on must not leave that beside its own programs.
bp_install() {
    rm -f "$2/build-provenance.json" "$2/build-libraries.json" "$2/build-check.json" \
        "$2"/build-*.json.new.*
    cmake --install "$1"
}

bp_env_gnu() {
    bp_check_environment
    # shellcheck source=/dev/null
    source "$BP_HERE/MODULES.sh"
    bp_check_environment   # again: a module can set them too
    bp_check_compiler
}

bp_check_compiler() {
    local want=$BP_GCC_MAJOR w v tmp
    [ "${PE_ENV:-}" = GNU ] \
        || bp_die "PE_ENV is '${PE_ENV:-unset}', not GNU: PrgEnv-gnu is not loaded (module swap PrgEnv-\${PE_ENV,,} PrgEnv-gnu)"
    local mods
    mods=$(module -t list 2>&1)
    echo "$mods" | grep -q '^PrgEnv-gnu' || bp_die "PrgEnv-gnu is not in the module list"
    if echo "$mods" | grep -qE '^PrgEnv-(cray|aocc|intel|nvidia|nvhpc)'; then
        bp_die "another PrgEnv is loaded beside PrgEnv-gnu: $(echo "$mods" | grep '^PrgEnv-' | tr '\n' ' ')"
    fi
    for w in cc CC; do
        command -v $w >/dev/null || bp_die "no $w compiler wrapper on PATH"
        v=$($w --version 2>&1 | head -1)
        case "$v" in
            *[Cc]ray*|*clang*) bp_die "$w is '$v', not GCC $want" ;;
        esac
        # GNU's own banner, e.g. "gcc-13 (SUSE Linux) 13.3.1 20250313" under
        # PrgEnv-gnu with gcc-native/13.2 on Shaheen III.
        echo "$v" | grep -qE "^(gcc|g\+\+|cc|c\+\+)(-[0-9]+)? \(.*\) $want\.[0-9]+" \
            || bp_die "$w is '$v', not GCC $want"
    done
    # What the wrappers actually produce: a probe with OpenMP, read back.
    tmp=$(mktemp -d)
    printf '#include <omp.h>\nint main(){int n=0;\n#pragma omp parallel\n{n=omp_get_num_threads();}\nreturn n<0;}\n' > "$tmp/probe.cpp"
    CC -fopenmp "$tmp/probe.cpp" -o "$tmp/probe" > "$tmp/probe.log" 2>&1 \
        || { cat "$tmp/probe.log" >&2; rm -rf "$tmp"; bp_die "CC cannot compile an OpenMP probe"; }
    if ! bp_python "$BP_LIBPROV" --scan "$tmp" --expect-compiler "gcc-$want" --strict; then
        rm -rf "$tmp"
        bp_die "the compiler wrappers do not build with GCC $want and libgomp"
    fi
    rm -rf "$tmp"
    echo "build provenance: compiler checked: $(CC --version 2>&1 | head -1), PE_ENV=$PE_ENV"
}

# bp_check_prefix BUILD_DIR PREFIX
# The install prefix the configure step in BUILD_DIR recorded must be
# PREFIX, where the install checks and build-provenance.json go: CMake can
# be given another one in ways no argument check sees (--install-prefix, a
# -C cache script, a project include that sets the variable). Both the
# cache's value and the one `cmake --install` will use, written into
# cmake_install.cmake, must be PREFIX. A relative value is taken from
# BUILD_DIR.
bp_check_prefix() {
    local build=${1:?bp_check_prefix BUILD_DIR PREFIX} prefix=${2:?bp_check_prefix BUILD_DIR PREFIX}
    local file got
    for file in CMakeCache.txt cmake_install.cmake; do
        [ -f "$build/$file" ] || bp_die "no $build/$file: CMake did not configure $build"
        if [ "$file" = CMakeCache.txt ]; then
            got=$(sed -n 's|^CMAKE_INSTALL_PREFIX:[A-Z]*=||p' "$build/$file" | tail -n 1)
        else
            got=$(sed -n 's|^ *set(CMAKE_INSTALL_PREFIX "\(.*\)")\r\{0,1\}$|\1|p' "$build/$file" | head -n 1)
        fi
        got=${got%$'\r'}
        [ -n "$got" ] || bp_die "no CMAKE_INSTALL_PREFIX in $build/$file"
        case "$got" in /*) ;; *) got=$build/$got ;; esac
        [ "$(realpath -m "$got")" = "$(realpath -m "$prefix")" ] \
            || bp_die "$build/$file installs to $got, not to the install prefix $prefix: give the prefix only as the script's argument"
    done
}

# bp_check_install DIR [ALLOW_REGEX]
bp_check_install() {
    local dir=${1:?bp_check_install DIR [ALLOW_REGEX]}
    local args=(--scan "$dir" --expect-compiler "gcc-$BP_GCC_MAJOR" --strict)
    [ -n "${2:-}" ] && args+=(--allow "$2")
    bp_library_check "$dir/build-check.json" "${args[@]}" \
        || bp_die "$dir holds objects not built for gcc-$BP_GCC_MAJOR (see $dir/build-check.json)"
}

# bp_write DIR COMPONENT SRC -- CONFIGURE ARGS...
# DIR: the install; COMPONENT: its name; SRC: the source tree (a git
# checkout, or "" when there is none). Everything after -- is recorded as
# the configure command line. The build script (the outermost file bash is
# running) and its log ($BP_LOG, if set) are recorded with the script's
# checksum. BP_MANIFEST, if set, is the install_manifest.txt of this install.
bp_write() {
    local dir=${1:?bp_write DIR COMPONENT SRC -- ARGS} comp=${2:?} src=${3-}
    shift 3
    [ "${1:-}" = "--" ] && shift
    mkdir -p "$dir"
    [ -z "${BP_MANIFEST:-}" ] || [ -f "$BP_MANIFEST" ] \
        || bp_die "no $BP_MANIFEST: nothing says which programs this build installed"
    local new=$dir/build-provenance.json.new.$$
    BP_MANIFEST=${BP_MANIFEST:-} BP_OUT=$new \
    BP_DIR=$dir BP_COMP=$comp BP_SRC=$src BP_SCRIPT=$(readlink -f "${BASH_SOURCE[${#BASH_SOURCE[@]}-1]:-$0}") \
    BP_CC=$(cc --version 2>&1 | head -1) BP_CXX=$(CC --version 2>&1 | head -1) \
    BP_MODULES=$(module -t list 2>&1) BP_LOG=${BP_LOG:-} BP_GCC_MAJOR=$BP_GCC_MAJOR \
    bp_python - "$@" <<'EOF' || { rm -f "$new"; return 1; }
import datetime, getpass, hashlib, json, os, re, socket, subprocess, sys

# git finds the repository from the source directory alone: variables that
# point it at another repository from anywhere (a git hook, a wrapper) are
# dropped (`git rev-parse --local-env-vars`, less GIT_CONFIG_COUNT and
# GIT_CONFIG_PARAMETERS, which carry settings such as safe.directory).
GIT_ENV = {k: v for k, v in os.environ.items() if k not in (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG",
    "GIT_DIR", "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_INTERNAL_SUPER_PREFIX",
    "GIT_NO_REPLACE_OBJECTS", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
    "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_WORK_TREE")}

def git(*args):
    src = os.environ["BP_SRC"]
    if not src or not os.path.isdir(src):
        return None
    try:
        return subprocess.run(["git", "-C", src] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, universal_newlines=True,
                              env=GIT_ENV, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None

# git's answers are the source's only when the commit git checks out holds
# its files (for gray-scott, its own cmake/gs_build_info.cmake, as that
# script checks) at its path: a source copied into another, unrelated
# checkout is found by git, but that checkout's commit is not the copy's.
own = "cmake/gs_build_info.cmake" if os.environ["BP_COMP"] == "gray-scott" else "."
# In HEAD, not only in the index: a file only staged is not committed.
tracked = bool(git("ls-tree", "--name-only", "HEAD", "--", own))

def sha256(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None

e = os.environ
script = e["BP_SCRIPT"]

# A git archive export (as gray-scott is built here) has no .git: git
# archive writes its commit into cmake/git_archive_commit.txt, and a hex
# value there wins over git, as in gray-scott's cmake/gs_build_info.cmake.
# A run's gs_build.json is matched to this record by that commit (#182).
exported = None
if e["BP_SRC"]:
    try:
        with open(os.path.join(e["BP_SRC"], "cmake", "git_archive_commit.txt"),
                  encoding="utf-8", errors="replace") as f:
            exported = f.readline().strip()
    except OSError:
        pass
    if not re.fullmatch(r"[0-9a-f]{7,64}", exported or ""):
        exported = None
# A gray-scott source copied another way: GS_SOURCE_COMMIT, after the
# archive file and git, as cmake/gs_build_info.cmake takes it.
head = git("rev-parse", "HEAD") if tracked else None
given = None
if not exported and not head and e["BP_COMP"] == "gray-scott":
    given = e.get("GS_SOURCE_COMMIT") or None
# The SHA-256 of each program installed at the top of DIR (gray-scott and
# analysis-reader for build-gray-scott.sh): a run's gs_build.json is matched
# to this record by its binary's digest, which survives a copy or a chmod.
# With the install's own list (BP_MANIFEST), only what this install put
# there: DIR may still hold an older build's programs.
installed = None
if e["BP_MANIFEST"]:
    top = os.path.realpath(e["BP_DIR"])
    with open(e["BP_MANIFEST"], encoding="utf-8", errors="surrogateescape") as f:
        paths = [line.rstrip("\r\n") for line in f]
    installed = {os.path.basename(p) for p in paths
                 if os.path.realpath(os.path.dirname(p)) == top}
programs = {}
for name in sorted(os.listdir(e["BP_DIR"])):
    path = os.path.join(e["BP_DIR"], name)
    if installed is not None and name not in installed:
        continue
    if os.path.isfile(path) and os.access(path, os.X_OK):
        programs[name] = sha256(path)
# What the configure line does not show: variables that CMake or configure
# read from the environment, and the values CMake ended up with (its cache
# also keeps flags from an earlier configure of the same build directory).
# What may leave the build environment, since every job's libraries report
# copies this record: the compiler flags and the variables of CMake's own
# that shape a build (KNOWN); of any other CMAKE_ variable only that it was
# set, and of no other variable anything. A value (of these, of the cache, or
# an argument) is withheld whole when it, or its name, looks like a token, a
# password or a key, or when it is a URL with a user in it. A pattern can
# miss one: keep secrets out of a build's flags all the same.
WITHHELD = "<...>"
SECRET = re.compile(
    r"(?i)token|secret|passw|passphrase|credential|creds|authorization|bearer"
    r"|(api|access|private|auth|encryption|signing)[_-]?key"
    r"|(^|[\s;,\"'_-])D?(keys?|pwd|pat|pass(?!_through))(?![a-z])|(?-i:[a-z]Key(?![a-z]))"
    r"|gh[pousr]_\w{20}|glpat-\w|\bhf_\w{20}|\bAKIA\w{12}"
    r"|[?&][\w-]*(key|sig|signature)=|://[^/\s]*@")
KNOWN = re.compile(
    r"(C|CXX|CPP|F|FC|LD)FLAGS|CMAKE_("
    r"(PREFIX|INCLUDE|LIBRARY|PROGRAM|FRAMEWORK|APPBUNDLE)_PATH"
    r"|BUILD_TYPE|CONFIGURATION_TYPES|CONFIG_TYPE|TOOLCHAIN_FILE"
    r"|GENERATOR(_\w+)?|(BUILD|INSTALL)_PARALLEL_LEVEL|INSTALL_PREFIX"
    r"|POLICY_VERSION_MINIMUM|EXPORT_COMPILE_COMMANDS"
    r"|(C|CXX|Fortran)_(COMPILER(_LAUNCHER)?|LINKER_LAUNCHER))")

def public(value, name=""):
    return WITHHELD if SECRET.search(value) or SECRET.search(name) else value

def public_arguments(args):
    out, before = [], ""
    for a in args:
        name, eq, value = a.partition("=")
        if SECRET.search(before) and before.startswith("-") and "=" not in before:
            a = WITHHELD   # --api-key VALUE
        elif eq and re.fullmatch(r"[\w.+-]+(:[A-Z]+)?", name):   # -DNAME:TYPE=VALUE
            a = name + "=" + public(value, name)
        elif not re.fullmatch(r"-[\w.+-]*", a):   # all but an option's name
            a = public(a)
        out.append(a)
        before = a
    return out

environment = {k: public(v) if KNOWN.fullmatch(k) else WITHHELD
               for k, v in e.items() if v and (KNOWN.fullmatch(k) or re.fullmatch(r"CMAKE_\w+", k))}
cache = None
if e["BP_MANIFEST"]:
    try:
        with open(os.path.join(os.path.dirname(e["BP_MANIFEST"]), "CMakeCache.txt"),
                  encoding="utf-8", errors="replace") as f:
            entries = re.findall(r"(?m)^([\w.+]+):[A-Z]+=(.*)$", f.read())
        cache = {k: public(v, k) for k, v in entries if v and re.fullmatch(
            r"CMAKE_(BUILD_TYPE|TOOLCHAIN_FILE|PREFIX_PATH"
            r"|(C|CXX|EXE_LINKER|SHARED_LINKER)_FLAGS\w*|(C|CXX)_COMPILER)"
            r"|\w+_(ROOT|DIR)", k)}
    except OSError:
        pass
check = os.path.join(e["BP_DIR"], "build-check.json")
record = {
    "schema": 1,
    "component": e["BP_COMP"],
    "install": os.path.abspath(e["BP_DIR"]),
    "built_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "host": socket.gethostname(),
    "user": getpass.getuser(),
    "script": script,
    "script_sha256": sha256(script),
    "log": e["BP_LOG"] or None,
    "compiler": {
        "family": "gcc-" + e.get("BP_GCC_MAJOR", ""),
        "cc": e["BP_CC"],
        "CC": e["BP_CXX"],
        "PE_ENV": e.get("PE_ENV"),
        "CRAYPE_VERSION": e.get("CRAYPE_VERSION"),
        "CRAY_MPICH_VERSION": e.get("CRAY_MPICH_VERSION"),
    },
    "modules": [m for m in e["BP_MODULES"].splitlines() if m and not m.endswith(":")],
    "source": {
        "dir": e["BP_SRC"] or None,
        "commit": exported or head or given,
        "describe": "archive" if exported else (
            git("describe", "--tags", "--always", "--dirty") if head
            else ("GS_SOURCE_COMMIT" if given else None)),
        "diff_stat": git("diff", "--stat", "HEAD") if head else None,
    },
    "configure": public_arguments(sys.argv[1:]),
    "environment": environment,
    "cmake_cache": cache,
    "programs": programs,
}
if os.path.exists(check):
    with open(check) as f:
        c = json.load(f)
    record["install_check"] = {k: c.get(k) for k in ("elf_files", "compilers", "allow", "notes")}
with open(e["BP_OUT"], "w") as f:
    json.dump(record, f, indent=1, sort_keys=True)
EOF
    mv -f "$new" "$dir/build-provenance.json" || return 1
    echo "build provenance: wrote $dir/build-provenance.json"
}
