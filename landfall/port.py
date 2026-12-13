"""landfall port: clone, freeze the tests, build with named rules, run on QNX, gate later patches, write the port."""
import datetime
import json
import os
import re
import shlex
import shutil
import stat
import subprocess

from . import cmake as cmakefile, diagnose, discover, report, rules

GIT = ["git", "-c", "user.name=Landfall", "-c", "user.email=landfall@localhost", "-c", "core.autocrlf=false"]
MAX_ATTEMPTS = 12


def git(src, *args, check=True):
    p = subprocess.run(GIT + list(args), cwd=src, capture_output=True, text=True, errors="replace")
    if p.returncode and check:
        raise SystemExit("git %s failed: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout.strip() if not p.returncode else None


def say(msg):
    print(msg, flush=True)


def _rmtree(path):
    def retry(func, p, _):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if os.path.exists(path):
        shutil.rmtree(path, onerror=retry)


PATH_FLAGS = {"CPATH": "-I", "C_INCLUDE_PATH": "-I", "CPLUS_INCLUDE_PATH": "-I", "LIBRARY_PATH": "-L"}


def cross_command(sdp, cmd, env):
    """A native recipe may pass header and library folders in CPATH/LIBRARY_PATH, which a cross
    compiler does not search; give them to qcc as -I/-L flags instead."""
    flags = ["%s%s" % (flag, d) for var, flag in PATH_FLAGS.items()
             for d in re.split(r";|:(?!/)", env.get(var, "")) if d]
    if flags and cmd.startswith(sdp.cc):
        cmd = "%s %s%s" % (sdp.cc, " ".join(flags), cmd[len(sdp.cc):])
    return cmd


class MakeProject:
    """A project built by its own Makefile; tests frozen from the commands of its test target."""
    kind = "make"

    def __init__(self, sdp, src, W):
        self.sdp, self.src = sdp, src

    def freeze(self):
        return discover.discover(self.sdp, self.src).frozen(), ""

    listed = freeze

    def frozen_from(self, frozen):
        return "make %s" % frozen["entry"]

    def publishable(self, frozen):
        return frozen

    def script_tests(self, frozen):
        return frozen["tests"]

    def build(self):
        """The default make target, then the test programs its test target builds: (ok, log, commands)."""
        sdp = self.sdp
        make = ["make"] + ["'%s'" % v if " " in v else v for v in sdp.make_vars]
        rc, out = sdp.run([sdp.tool("make")] + sdp.make_vars, cwd=self.src)
        log, commands = "$ %s\n%s" % (" ".join(make), out), [" ".join(make)]
        if rc == 0:
            for b in discover.discover(sdp, self.src).build:
                cmd = cross_command(sdp, b["cmd"], b["env"])
                rc, out = sdp.run([sdp.tool("sh"), "-c", cmd], cwd=self.src, extra_env=b["env"])
                log += "\n$ %s\n%s" % (cmd, out)
                commands.append(cmd)
                if rc:
                    break
        return rc == 0, log, commands

    def trees(self):
        return [(self.src, "")]

    def target_tests(self, frozen, rdir):
        return [dict(t, cwd=rdir) for t in frozen["tests"]]

    def port_files(self, W):
        return []


class CMakeProject:
    """A CMake project, configured for QNX with a toolchain file; tests frozen from ctest's own list."""
    kind = "cmake"

    def __init__(self, sdp, src, W, cmake_exe):
        if not cmake_exe or not os.path.exists(cmake_exe):
            raise SystemExit("this is a CMake project: give the cmake program with --cmake or LANDFALL_CMAKE")
        self.sdp, self.src, self.build_dir = sdp, src, os.path.join(W, "build")
        self.cm = cmakefile.CMake(sdp, cmake_exe, src, self.build_dir, os.path.join(W, "qnx-toolchain.cmake"))

    def freeze(self):
        rc, out = self.cm.configure()
        if rc:
            return None, out
        return self.listed()[0], out

    def listed(self):
        tests = self.cm.tests()
        return (self.cm.frozen(tests) if tests is not None else None), ""

    def frozen_from(self, frozen):
        return "ctest --show-only=json-v1"

    def publishable(self, frozen):
        """The list without this machine's folders: $SRC and $BUILD stand for the source and build trees."""
        return self.cm.stable(frozen)

    def script_tests(self, frozen):
        return self.cm.stable([dict(t, argv=cmakefile.resolved_argv(t)) for t in frozen["tests"]])

    def build(self):
        rc, out = self.cm.configure()
        log = "$ %s\n%s" % (" ".join(self.cm.configure_argv()), out)
        if rc == 0:
            rc, out = self.cm.compile()
            log += "\n$ cmake --build\n%s" % out
        return rc == 0, log, self.cm.commands()

    def trees(self):
        return [(self.src, "src"), (self.build_dir, "build")]

    def target_tests(self, frozen, rdir):
        out = []
        for t in frozen["tests"]:
            cmd, cwd, env = cmakefile.to_target(t, self.src, self.build_dir, rdir)
            out.append(dict(t, cmd=cmd, cwd=cwd, env=env))
        return out

    def port_files(self, W):
        return [os.path.join(W, "qnx-toolchain.cmake")]


def build_runner(sdp, repo_root, cache):
    """Compile the target-side runner (runner/landfall-run.c) with qcc, once."""
    source = os.path.join(repo_root, "runner", "landfall-run.c")
    cache = os.path.abspath(cache)
    binary = os.path.join(cache, "landfall-run-" + sdp.arch)
    if not os.path.exists(binary) or os.path.getmtime(binary) < os.path.getmtime(source):
        os.makedirs(cache, exist_ok=True)
        rc, out = sdp.run([sdp.tool("qcc"), "-V" + sdp.variant, "-Wall", "-O2", "-o", binary, source], cwd=cache)
        if rc:
            raise SystemExit("could not build the target runner:\n" + out)
    return binary


def tally(results):
    keys = ("pass", "fail", "crash", "hung", "error", "lost")
    return {k: sum(1 for r in results if r["status"] == k) for k in keys}


def counts(results):
    t = tally(results)
    return "%d passed, %d failed, %d crashed, %d hung, %d could not start, %d lost" % (
        t["pass"], t["fail"], t["crash"], t["hung"], t["error"], t["lost"])


def first_error(log, sdp, W):
    """The classified errors of a log, with this machine's folders taken out: (errors, the first one)."""
    log = cmakefile._prefix(sdp.base).sub("$QNX_BASE", cmakefile._prefix(W).sub(".", log))
    errors = rules.classify(log)
    if errors:
        return errors, errors[0]
    lines = [l.strip() for l in log.splitlines() if l.strip() and not l.startswith(("make", "--"))]
    said = [l for l in lines if re.search(r"error|caught signal|failed", l, re.I)] or lines or ["(no output)"]
    return errors, {"kind": "unclassified", "what": "", "line": said[0][:300]}


def port(url, ref, name, sdp, target, work, seconds, tries=(), cmake_exe=None):
    W = os.path.abspath(os.path.join(work, name))
    src, logs = os.path.join(W, "src"), os.path.join(W, "logs")
    _rmtree(W)
    os.makedirs(logs)
    clone = ["clone", "-q", "--depth", "1"] + (["--branch", ref] if ref else []) + [url, src]
    git(W, *clone)
    base = git(src, "rev-parse", "HEAD")
    say("landfall: %s @ %s from %s" % (name, base[:10], url))
    say("toolchain: " + sdp.describe())
    run = {"W": W, "name": name, "url": url, "base": base, "sdp": sdp, "uname": None, "seconds": seconds,
           "tools": dict(getattr(target, "tools", {})),
           "patches": [], "results": [], "tried": []}
    if os.path.exists(os.path.join(src, "Makefile")) or os.path.exists(os.path.join(src, "makefile")):
        proj = MakeProject(sdp, src, W)
    elif os.path.exists(os.path.join(src, "CMakeLists.txt")):
        proj = CMakeProject(sdp, src, W, cmake_exe)
    else:
        return finish(run, None, None, "blocked", ["no Makefile and no CMakeLists.txt at the top of the project"])
    run["proj"] = proj

    # 1. Freeze the project's own test list before anything is changed.
    frozen, log = proj.freeze()
    with open(os.path.join(logs, "freeze.log"), "w", encoding="utf-8") as f:
        f.write(log)
    if frozen is None:
        errors, first = first_error(log, sdp, W)
        return finish(run, proj, None, "blocked", ["the unpatched project does not configure for QNX: %s" % first["line"]])
    with open(os.path.join(W, "frozen-tests.json"), "w") as f:
        json.dump(proj.publishable(frozen), f, indent=1)
    if not frozen["count"]:
        return finish(run, proj, frozen, "blocked", ["no tests found (%s)" % (
            "tried make targets: " + ", ".join(discover.TEST_TARGETS) if proj.kind == "make" else "ctest lists none")])
    say("1. froze %d tests from '%s': %s (sha256 %s)" % (
        frozen["count"], proj.frozen_from(frozen), ", ".join(t["name"] for t in frozen["tests"]), frozen["sha256"][:12]))

    # 2. Build; on failure classify the errors and apply one named rule at a time.
    patches = run["patches"]
    for attempt in range(1, MAX_ATTEMPTS + 1):
        ok, log, commands = proj.build()
        with open(os.path.join(logs, "build-%d.log" % attempt), "w", encoding="utf-8") as f:
            f.write(log)
        if ok:
            say("2. build %d: ok" % attempt)
            write_build_script(W, name, sdp, proj, commands)
            break
        errors, first = first_error(log, sdp, W)
        err, rule = rules.pick(errors, {p["id"] for p in patches}, sdp, proj.kind)
        say("2. build %d: failed, %s %s: %s" % (attempt, first["kind"], first["what"], first["line"]))
        changed = rule.apply(src, err, sdp) if rule else []
        if not changed:
            blocking = ["%s %s: %s" % (e["kind"], e["what"], e["line"]) for e in errors] or [first["line"]]
            return finish(run, proj, frozen, "blocked", blocking)
        git(src, "add", "-A")
        git(src, "commit", "-q", "-m", "landfall %s %s\n\n%s.\nTrigger: %s" % (rule.id, rule.name, rule.why, err["line"]))
        patches.append({"id": rule.id, "rule": rule.name, "why": rule.why, "trigger": err["line"],
                        "files": changed, "commit": git(src, "rev-parse", "--short", "HEAD"), "status": "applied"})
        say("   %s %s -> %s (commit %s)" % (rule.id, rule.name, ", ".join(changed), patches[-1]["commit"]))
    else:
        return finish(run, proj, frozen, "blocked", ["still failing after %d builds" % MAX_ATTEMPTS])

    # 3. No patch may change the test list.
    after = proj.listed()[0]
    if not after or after["sha256"] != frozen["sha256"]:
        for p in patches:
            p["status"], p["reason"] = "rejected", "the patches changed the frozen test list"
        return finish(run, proj, frozen, "blocked", ["the patches changed the frozen test list (%d tests before, %s after)"
                                                     % (frozen["count"], after["count"] if after else "none")])
    say("3. test list unchanged after %d patch(es): %d tests" % (len(patches), after["count"]))

    # 4. Run every frozen test on the QNX target, each under the timer of landfall-run.
    run["uname"] = target.wait()
    run["runner"] = build_runner(sdp, os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.join(work, ".runner"))
    results = on_target(run, proj, target, frozen, "target-tests.log")
    say("4. target: %s" % run["uname"])
    say("   ran %d tests: %s" % (len(results), counts(results)))
    run["first_run"] = {"counts": counts(results), "results": []}
    for r in results:
        d = diagnose.explain(src, r, seconds) if r["status"] != "pass" else ""
        run["first_run"]["results"].append({"name": r["name"], "status": r["status"], "diagnosis": d})
        if d:
            say("   %s (%s): %s" % (r["name"], r["status"], d))
    # The patches above were needed for the first build, so no test could pass before them: they stay.
    for p in patches:
        p["status"] = "kept"

    # 5. The gate: every later patch is built, the frozen tests are run again on the target, and the patch
    #    stays only if no test that passed before it fails after it, and at least one more test passes.
    for n, patch in enumerate(tries, 1):
        entry, results = gate(run, proj, target, frozen, results, patch, n)
        patches.append(entry)
        say("   %s %s: %s" % (entry["id"], entry["status"].upper(), entry["reason"]))

    run["results"] = results
    t = tally(results)
    status = "ported" if t["pass"] == len(results) else "partly ported" if t["pass"] else "blocked"
    blocking = []
    for r in results:
        if r["status"] != "pass":
            r["diagnosis"] = diagnose.explain(src, r, seconds)
            blocking.append("%s (%s): %s" % (r["name"], r["status"], r["diagnosis"]))
    return finish(run, proj, frozen, status, blocking)


def on_target(run, proj, target, frozen, log_name):
    rdir = target.deploy(proj.trees(), run["name"], run["runner"])
    return target.run_tests(rdir, proj.target_tests(frozen, rdir), run["seconds"],
                            os.path.join(run["W"], "logs", log_name))


def compare(before, now):
    """The gate's measure: (tests that passed before and not now, tests that pass now and did not before)."""
    was = {r["name"]: r["status"] for r in before}
    worse = ["%s (%s before, %s after)" % (r["name"], was.get(r["name"], "absent"), r["status"]) for r in now
             if was.get(r["name"]) == "pass" and r["status"] != "pass"]
    worse += ["%s (pass before, absent after)" % name for name, st in was.items()
              if st == "pass" and name not in {r["name"] for r in now}]
    better = [r["name"] for r in now if was.get(r["name"]) != "pass" and r["status"] == "pass"]
    return worse, better


def gate(run, proj, target, frozen, before, patch, n):
    """Try one later patch. Returns (patch record, the results that now stand)."""
    src, sdp, label = os.path.join(run["W"], "src"), run["sdp"], os.path.basename(patch)
    entry = {"id": "T%02d" % n, "rule": "candidate " + label, "why": "a later patch given with --try",
             "trigger": "", "files": [], "commit": "", "status": "rejected", "reason": ""}
    run["tried"].append((entry, os.path.abspath(patch)))
    say("5. gate %s: %s" % (entry["id"], label))
    if git(src, "apply", "--check", os.path.abspath(patch), check=False) is None:
        entry["reason"] = "it does not apply to the ported tree"
        return entry, before
    entry["files"] = [l.split("\t")[-1] for l in git(src, "apply", "--numstat", os.path.abspath(patch)).splitlines() if l]
    touched = [f for f in entry["files"] if diagnose.is_test_path(f)]
    if touched:
        entry["reason"] = "it changes the project's own tests (%s); a patch may not change what the tests check" % ", ".join(touched)
        return entry, before
    with open(patch, encoding="utf-8", errors="replace") as f:
        about = f.read().split("diff --git", 1)[0].strip()
    git(src, "apply", os.path.abspath(patch))
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", "landfall try %s\n\n%s\n\nKept by the Landfall gate: no test that passed before it fails after it."
        % (os.path.splitext(label)[0], about or "A later patch given with --try."))
    entry["commit"] = git(src, "rev-parse", "--short", "HEAD")

    def revert(reason):
        git(src, "reset", "-q", "--hard", "HEAD~1")
        entry["reason"], entry["commit"] = reason, ""
        return entry, before

    ok, log, _ = proj.build()
    with open(os.path.join(run["W"], "logs", "try-%d-build.log" % n), "w", encoding="utf-8") as f:
        f.write(log)
    if not ok:
        return revert("the build fails with it: %s" % first_error(log, sdp, run["W"])[1]["line"])
    after = proj.listed()[0]
    if not after or after["sha256"] != frozen["sha256"]:
        return revert("it changes the frozen test list")
    now = on_target(run, proj, target, frozen, "try-%d-tests.log" % n)
    say("   ran %d tests: %s" % (len(now), counts(now)))
    worse, better = compare(before, now)
    was = {r["name"]: r["status"] for r in before}
    entry["tests"] = {"before": counts(before), "after": counts(now), "worse": worse, "better": better}
    if worse:
        for r in now:
            if r["status"] != "pass" and was[r["name"]] == "pass":
                r["diagnosis"] = diagnose.explain(src, r, run["seconds"])
        entry["regressions"] = [{"name": r["name"], "status": r["status"], "diagnosis": r["diagnosis"]}
                                for r in now if "diagnosis" in r]
        return revert("regression: %s" % "; ".join(worse))
    if not better:
        return revert("no effect: no test went from failing to passing")
    entry["status"], entry["reason"] = "kept", "%s now pass%s; no test that passed before fails" % (
        ", ".join(better), "" if len(better) > 1 else "es")
    return entry, now


def write_build_script(W, name, sdp, proj, commands):
    with open(os.path.join(W, "build-qnx.sh"), "w", newline="\n") as f:
        f.write("#!/bin/sh\n# Rebuild %s for QNX 8.0 (%s) from the top of the patched tree, with the SDP environment\n"
                "# loaded (qnxsdp-env). The same build Landfall ran, without this machine's paths.\nset -e\n%s\n" % (name, sdp.variant, "\n".join(commands)))


def finish(run, proj, frozen, status, blocking):
    W, sdp, patches, results = run["W"], run["sdp"], run["patches"], run["results"]
    out, src = os.path.join(W, "port"), os.path.join(W, "src")
    _rmtree(out)
    os.makedirs(os.path.join(out, "patches"))
    if any(p["status"] == "kept" for p in patches):
        git(src, "format-patch", "-q", "-o", os.path.join(out, "patches"), run["base"] + "..HEAD")
    for f in sorted(os.listdir(src)) if os.path.isdir(src) else []:      # keep the upstream licence with the patches
        if re.match(r"(LICEN[CS]E|COPYING|NOTICE)(\.\w+)?$", f, re.I) and os.path.isfile(os.path.join(src, f)):
            shutil.copy(os.path.join(src, f), os.path.join(out, "UPSTREAM-" + f))
    for entry, path in run["tried"]:
        if entry["status"] == "rejected":
            os.makedirs(os.path.join(out, "rejected"), exist_ok=True)
            shutil.copy(path, os.path.join(out, "rejected", os.path.basename(path)))
    frozen = frozen or {"entry": "", "count": 0, "sha256": "", "tests": []}
    t = tally(results)
    summary = {
        "library": run["name"], "upstream": run["url"], "commit": run["base"], "status": status,
        "build_system": proj.kind if proj else None,
        "toolchain": sdp.describe(), "target": run["uname"], "when": datetime.datetime.now().isoformat(timespec="seconds"),
        "tests": {"frozen": frozen["count"], "frozen_from": proj.frozen_from(frozen) if proj and frozen["count"] else None,
                  "frozen_sha256": frozen["sha256"], "passed": t["pass"], "failed": t["fail"], "crashed": t["crash"],
                  "hung": t["hung"], "could_not_start": t["error"], "lost": t["lost"]},
        "patches": {"tried": len(patches), "kept": sum(1 for p in patches if p["status"] == "kept"),
                    "rejected": sum(1 for p in patches if p["status"] == "rejected")},
        "patch_list": patches, "results": results, "blocking": blocking,
        "target_tools": {k: os.path.basename(v) for k, v in run.get("tools", {}).items()},
        "first_run": run.get("first_run"),
    }
    with open(os.path.join(out, "results.json"), "w") as f:
        json.dump(summary, f, indent=1)
    with open(os.path.join(out, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(readme(summary, proj))
    report.write(out)
    if proj and frozen["count"]:
        with open(os.path.join(out, "run-tests-qnx.sh"), "w", newline="\n") as f:
            f.write(run_script(run["name"], proj, frozen))
    for path in [os.path.join(W, "frozen-tests.json"), os.path.join(W, "build-qnx.sh")] + (proj.port_files(W) if proj else []):
        if os.path.exists(path):
            shutil.copy(path, out)
    p = summary["patches"]
    say("6. %s: %d of %d tests pass; port written to %s (%d patch(es) tried: %d kept, %d rejected)" % (
        status, t["pass"], frozen["count"], out, p["tried"], p["kept"], p["rejected"]))
    for b in blocking:
        say("   blocking: " + b)
    return 0 if status == "ported" else 1


def run_script(name, proj, frozen):
    """The frozen tests as a plain sh script for the target, for anyone who has the built tree there."""
    cmake = proj.kind == "cmake"
    lines = ["#!/bin/sh",
             "# Run %s's own tests on a QNX 8.0 target, as Landfall froze them (without Landfall's timer)." % name,
             "# Usage: sh run-tests-qnx.sh [folder]   the built tree on the target%s (default: .)" % (
                 ", with src/ and build/ inside it" if cmake else ""),
             'TOP=$(cd "${1:-.}" && pwd); SRC="$TOP/src"; BUILD="$TOP/build"; passed=0; failed=0',
             'check() { if { [ "$3" = 1 ] && [ "$2" -ne 0 ]; } || { [ "$3" = 0 ] && [ "$2" -eq 0 ]; }; then',
             '  passed=$((passed + 1)); echo "pass  $1"; else failed=$((failed + 1)); echo "FAIL  $1 (exit $2)"; fi; }']
    for t in proj.script_tests(frozen):
        if cmake:      # $SRC and $BUILD expand inside the double quotes
            where, env = '"%s"' % t["cwd"], " ".join('%s="%s"' % kv for kv in t["env"].items())
            cmd = " ".join('"%s"' % a for a in t["argv"])
        else:
            where, env = '"$TOP"', " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in t["env"].items())
            cmd = "sh -c %s" % shlex.quote(t["cmd"])
        lines.append("(cd %s && env %s %s) >/dev/null 2>&1; check %s $? %d" % (
            where, env, cmd, shlex.quote(t["name"]), 1 if t.get("will_fail") else 0))
    lines += ['echo "$passed passed, $failed failed"', '[ "$failed" -eq 0 ]', ""]
    return "\n".join(lines)


def readme(s, proj):
    t, kept = s["tests"], [p for p in s["patch_list"] if p["status"] == "kept"]
    rejected = [p for p in s["patch_list"] if p["status"] == "rejected"]
    lines = ["# %s for QNX 8.0" % s["library"], "",
             "Ported by Landfall from %s at commit `%s`. The upstream licence (copied here as `UPSTREAM-*`) applies to the upstream code and to these patches." % (s["upstream"], s["commit"]),
             "", "- Status: **%s** (%d of %d tests pass on the target)" % (s["status"], t["passed"], t["frozen"]),
             "- Toolchain: %s" % s["toolchain"], "- Target: %s" % (s["target"] or "not reached")]
    lines += ["- Given to the target for the tests: %s" % ", ".join("`%s` (the SDP's `%s`)" % kv for kv in s["target_tools"].items())] if s.get("target_tools") else []
    lines += ["",
             "## Tests on the QNX target", ""]
    if t["frozen"]:
        lines += ["The test list was frozen from `%s` before any change (%d tests, sha256 `%s`) and checked again after every patch."
                  % (t["frozen_from"], t["frozen"], t["frozen_sha256"][:16]), "", "| Test | Result |", "|---|---|"]
        lines += ["| %s | %s%s |" % (r["name"], r["status"], " (signal %d)" % r["signal"] if r["signal"] else "") for r in s["results"]]
        lines += ["", "Passed %d, failed %d, crashed %d, hung %d, could not start %d, lost %d." % (
            t["passed"], t["failed"], t["crashed"], t["hung"], t["could_not_start"], t["lost"])]
    lines += ["", "## Patches kept", ""]
    lines += ["- `%s` %s: %s. Files: %s.%s" % (p["id"], p["rule"], p["why"] if not p["id"].startswith("T") else p["reason"],
                                              ", ".join(p["files"]), "" if not p.get("tests") else " Tests before: %s; after: %s." % (
                                                  p["tests"]["before"], p["tests"]["after"])) for p in kept] or ["None needed."]
    if rejected:
        lines += ["", "## Patches rejected by the gate", "",
                  "Each was tried on top of the kept patches and reverted. The patch files are in `rejected/`.", ""]
        for p in rejected:
            lines.append("- `%s` %s: %s." % (p["id"], p["rule"], p["reason"]))
            lines += ["  - %s %s." % (r["name"], r["diagnosis"]) for r in p.get("regressions", [])]
    if s["blocking"]:
        lines += ["", "## Still blocking", ""] + ["- " + b for b in s["blocking"]]
    lines += ["", "## Build it yourself", "", "With the QNX SDP 8.0 environment loaded (qnxsdp-env), from this folder:", "", "```sh",
              "PORT=$PWD",
              "git clone %s ../%s-qnx && cd ../%s-qnx && git checkout %s" % (s["upstream"], s["library"], s["library"], s["commit"][:12]),
              "git am $PORT/patches/*.patch",
              "sh $PORT/build-qnx.sh      # the commands Landfall ran",
              "```", ""]
    if s["build_system"] == "cmake":
        lines += ["`qnx-toolchain.cmake` is the toolchain file the build uses. To run the tests, copy the source tree as `src/`",
                  "and the build tree as `build/` into one folder on the target, then run `sh run-tests-qnx.sh <that folder>`.", ""]
    else:
        lines += ["To run the tests, copy the built tree to the target and run `sh run-tests-qnx.sh <that folder>` there.", ""]
    lines += ["`run-tests-qnx.sh` runs exactly the commands in `frozen-tests.json`, with their environment and folder.", ""]
    return "\n".join(lines)
