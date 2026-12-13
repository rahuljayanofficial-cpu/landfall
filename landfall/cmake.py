"""CMake projects: configure for QNX 8.0 with a toolchain file, freeze ctest's list, build.

The test list comes from `ctest --show-only=json-v1` right after the first configure, before any source
is patched: each test's command, working folder, environment, WILL_FAIL, pass/fail regular expressions
and timeout, exactly as the project declared them.
"""
import hashlib
import json
import os
import re
import shlex

# Portable: it reads the SDP from the environment that qnxsdp-env sets, so the same file works for anyone.
TOOLCHAIN = """# QNX SDP 8.0 toolchain file, written by Landfall. Load the SDP environment (qnxsdp-env) first.
set(CMAKE_SYSTEM_NAME QNX)
set(CMAKE_SYSTEM_PROCESSOR {proc})
set(CMAKE_C_COMPILER qcc)
set(CMAKE_C_COMPILER_TARGET {variant})
set(CMAKE_CXX_COMPILER q++)
set(CMAKE_CXX_COMPILER_TARGET {variant}_cxx)
set(CMAKE_FIND_ROOT_PATH "$ENV{{QNX_TARGET}}" "$ENV{{QNX_TARGET}}/{arch}")
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
"""


TOKEN = re.compile(r'\[(=*)\[(.*?)\]\1\]|"((?:[^"\\]|\\.)*)"|([^\s()"]+)', re.S)
ADD_TEST = re.compile(r"^add_test\((.*)\)\s*$", re.M)


def _args(text):
    """CMake arguments: [=[bracket]=], "quoted" (with escapes) and plain."""
    out = []
    for m in TOKEN.finditer(text):
        out.append(m.group(2) if m.group(2) is not None else
                   re.sub(r"\\(.)", r"\1", m.group(3)) if m.group(3) is not None else m.group(4))
    return out


def declared_commands(build):
    """name -> argv as the project declared it, from the CTestTestfile.cmake files configure wrote.
    Known before anything is built (ctest's JSON leaves out the command of a test whose program
    does not exist yet)."""
    commands = {}
    for root, dirs, files in os.walk(build):
        dirs[:] = [d for d in dirs if d != "CMakeFiles"]
        if "CTestTestfile.cmake" in files:
            with open(os.path.join(root, "CTestTestfile.cmake"), encoding="utf-8", errors="replace") as f:
                for m in ADD_TEST.finditer(f.read()):
                    args = _args(m.group(1))
                    if args:
                        commands[args[0]] = args[1:]
    return commands


def resolved_argv(test):
    """The command as ctest runs it: a bare program name is looked for in the test's folder first."""
    argv = list(test["argv"])
    if argv and "/" not in argv[0] and "\\" not in argv[0] and os.path.isfile(os.path.join(test["cwd"], argv[0])):
        argv[0] = test["cwd"].replace("\\", "/").rstrip("/") + "/" + argv[0]
    return argv


def _prefix(path):
    """A case-insensitive pattern for a host folder, in either slash form, as CMake writes it."""
    return re.compile(re.escape(path.replace("\\", "/")).replace("/", r"[\\/]"), re.I if os.name == "nt" else 0)


class CMake:
    def __init__(self, sdp, cmake, src, build, toolchain_path):
        self.sdp, self.cmake, self.src, self.build = sdp, cmake, src, build
        self.ctest = os.path.join(os.path.dirname(cmake), "ctest" + (".exe" if os.name == "nt" else ""))
        self.toolchain_path = toolchain_path
        with open(toolchain_path, "w", newline="\n") as f:
            f.write(TOOLCHAIN.format(proc="x86_64" if sdp.arch == "x86_64" else "aarch64", variant=sdp.variant, arch=sdp.arch))

    def configure_argv(self):
        return [self.cmake, "-S", self.src, "-B", self.build, "-G", "Unix Makefiles",
                "-DCMAKE_MAKE_PROGRAM=" + self.sdp.tool("make"), "-DCMAKE_TOOLCHAIN_FILE=" + self.toolchain_path,
                "-DCMAKE_BUILD_TYPE=Release"]

    def configure(self):
        return self.sdp.run(self.configure_argv(), cwd=self.src)

    def compile(self):
        return self.sdp.run([self.cmake, "--build", self.build, "-j", "2"], cwd=self.src)

    def commands(self):
        """The same build for someone else, from the top of the patched tree (PORT: the port folder)."""
        return ['PORT=${PORT:-$(cd "$(dirname "$0")" && pwd)}',
                "cmake -S . -B build -G 'Unix Makefiles' -DCMAKE_TOOLCHAIN_FILE=\"$PORT/qnx-toolchain.cmake\" -DCMAKE_BUILD_TYPE=Release",
                "cmake --build build -j 2"]

    def tests(self):
        """ctest's list as Landfall test records (host paths; mapped to the target at run time)."""
        rc, out = self.sdp.run([self.ctest, "--show-only=json-v1"], cwd=self.build)
        try:
            data = json.loads(out[out.index("{"):])
        except ValueError:
            return None
        declared, tests = declared_commands(self.build), []
        for t in data.get("tests", []):
            props = {p["name"]: p["value"] for p in t.get("properties", [])}
            env = dict(e.split("=", 1) for e in props.get("ENVIRONMENT", []) if "=" in e)
            tests.append({"name": t["name"], "argv": declared.get(t["name"], t.get("command") or []), "cwd": props.get("WORKING_DIRECTORY", self.build),
                          "env": env, "will_fail": bool(props.get("WILL_FAIL")),
                          "pass_regex": props.get("PASS_REGULAR_EXPRESSION", []),
                          "fail_regex": props.get("FAIL_REGULAR_EXPRESSION", []),
                          "timeout": int(float(props.get("TIMEOUT", 0) or 0))})
        return tests

    def frozen(self, tests):
        stable = [{k: self.stable(v) for k, v in t.items()} for t in tests]
        digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
        return {"entry": "ctest", "count": len(tests), "sha256": digest, "tests": tests}

    def stable(self, value):
        """The record without this machine's folders, so the digest depends only on the project."""
        if isinstance(value, str):
            return _prefix(self.src).sub("$SRC", _prefix(self.build).sub("$BUILD", value))
        if isinstance(value, list):
            return [self.stable(v) for v in value]
        if isinstance(value, dict):
            return {k: self.stable(v) for k, v in value.items()}
        return value


def to_target(test, src, build, rdir):
    """A ctest record with host folders mapped into the copy on the target: (cmd, cwd, env)."""
    def m(a):
        return _prefix(src).sub(rdir + "/src", _prefix(build).sub(rdir + "/build", a)).replace("\\", "/")
    cmd = " ".join(shlex.quote(m(a)) for a in resolved_argv(test))
    return cmd, m(test["cwd"]), {k: m(v) for k, v in test["env"].items()}
