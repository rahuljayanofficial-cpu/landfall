"""Freeze a project's own test list from its build files, before anything is patched.

Landfall asks make for a dry run (make -n) of the project's own test target
(check, test, tests, ...), follows the recipes it prints, and splits them into
the commands that build test programs (run on the host with qcc) and the
commands that run them (run on the QNX target). The run commands, with the
environment the project gives them, are the frozen test list: no patch may
change it afterwards.
"""
import hashlib
import json
import os
import re
import shlex

TEST_TARGETS = ("check", "test", "tests", "unit-tests", "unittests", "unittest")
MAKES = {"make", "gmake", "make.exe", "gmake.exe"}
COMPILERS = {"qcc", "q++", "gcc", "g++", "cc", "c++", "clang", "clang++"}
ASSIGN = re.compile(r'''^([A-Za-z_][A-Za-z0-9_]*)=("([^"]*)"|'([^']*)'|(\S*))\s*''')


class Plan:
    def __init__(self, entry):
        self.entry = entry          # the make target the tests came from
        self.build = []             # {"cmd", "env", "output"}
        self.tests = []             # {"name", "cmd", "env"}
        self.outputs = set()

    def frozen(self):
        tests = [{"name": t["name"], "cmd": t["cmd"], "env": t["env"]} for t in self.tests]
        digest = hashlib.sha256(json.dumps(tests, sort_keys=True).encode()).hexdigest()
        return {"entry": self.entry, "count": len(tests), "sha256": digest, "tests": tests}


def split_assignments(line):
    """'A="x" B=y cmd args' -> ({'A': 'x', 'B': 'y'}, 'cmd args')"""
    env, rest = {}, line.strip()
    while True:
        m = ASSIGN.match(rest)
        if not m:
            return env, rest
        env[m.group(1)] = next(g for g in m.groups()[2:] if g is not None)
        rest = rest[m.end():]


def _words(cmd):
    try:
        return shlex.split(cmd, posix=True)
    except ValueError:
        return cmd.split()


def _norm(path):
    path = path.replace("\\", "/")
    return path[2:] if path.startswith("./") else path


def dry_run(sdp, src, target, env):
    return sdp.run([sdp.tool("make"), "-n", target] + sdp.make_vars, cwd=src, extra_env=env)


def discover(sdp, src):
    """Return the Plan for the first test target the project's Makefile knows."""
    if not any(os.path.exists(os.path.join(src, f)) for f in ("Makefile", "makefile", "GNUmakefile")):
        return Plan(None)
    for target in TEST_TARGETS:
        rc, out = dry_run(sdp, src, target, {})
        if rc == 0 and out.strip():
            plan = Plan(target)
            _walk(sdp, src, out.splitlines(), {}, plan, 0)
            if plan.tests:
                return plan
    return Plan(None)


def logical_lines(lines):
    """make -n prints a recipe line continued with a backslash as several lines; join them again."""
    out, held = [], ""
    for line in lines:
        if line.rstrip().endswith("\\"):
            held += line.rstrip()[:-1] + " "
        else:
            out.append(held + line)
            held = ""
    return out + ([held] if held.strip() else [])


def _walk(sdp, src, lines, env, plan, depth):
    for raw in logical_lines(lines):
        if raw.startswith("make[") or not raw.strip():
            continue                                   # make's own "Entering directory" notes
        assigns, rest = split_assignments(raw)
        scope = dict(env, **assigns)
        words = _words(rest)
        if not words:
            continue
        head = os.path.basename(words[0]).lower()
        if head in MAKES and depth < 4:                # a recipe that calls make again
            for target in [w for w in words[1:] if not w.startswith("-") and "=" not in w] or ["all"]:
                rc, out = dry_run(sdp, src, target, scope)
                _walk(sdp, src, out.splitlines(), scope, plan, depth + 1)
        elif head in COMPILERS or head.startswith("nto") or "-o" in words and head.endswith(("gcc", "cc", "++")):
            out = words[words.index("-o") + 1] if "-o" in words and words.index("-o") + 1 < len(words) else None
            plan.build.append({"cmd": rest, "env": scope, "output": out})
            if out:
                plan.outputs.add(_norm(out))
        else:
            for part in re.split(r"&&|\|\||;", rest):
                part = part.strip().strip("()").strip()
                first = _words(part)[:1]
                if first and (_norm(first[0]) in plan.outputs or first[0].startswith("./")):
                    name = os.path.basename(first[0])
                    if name not in {t["name"] for t in plan.tests}:
                        plan.tests.append({"name": name, "cmd": part, "env": scope})
