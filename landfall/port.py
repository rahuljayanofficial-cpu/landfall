"""landfall port: clone, freeze the tests, build with named rules, run on QNX, keep or reject patches, write the port."""
import datetime
import json
import os
import re
import shutil
import stat
import subprocess

from . import discover, rules

GIT = ["git", "-c", "user.name=Landfall", "-c", "user.email=landfall@localhost", "-c", "core.autocrlf=false"]
MAX_ATTEMPTS = 12


def git(src, *args):
    p = subprocess.run(GIT + list(args), cwd=src, capture_output=True, text=True, errors="replace")
    if p.returncode:
        raise SystemExit("git %s failed: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout.strip()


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


def build_once(sdp, src):
    """The project's default make target, then the test programs its test target builds.
    Returns (ok, log, commands): the commands are what a user runs to rebuild the same thing."""
    make = ["make"] + ["'%s'" % v if " " in v else v for v in sdp.make_vars]
    rc, out = sdp.run([sdp.tool("make")] + sdp.make_vars, cwd=src)
    log, commands = "$ %s\n%s" % (" ".join(make), out), [" ".join(make)]
    if rc == 0:
        for b in discover.discover(sdp, src).build:
            cmd = cross_command(sdp, b["cmd"], b["env"])
            rc, out = sdp.run([sdp.tool("sh"), "-c", cmd], cwd=src, extra_env=b["env"])
            log += "\n$ %s\n%s" % (cmd, out)
            commands.append(cmd)
            if rc:
                break
    return rc == 0, log, commands


def build_runner(sdp, repo_root, cache):
    """Compile the target-side runner (runner/landfall-run.c) with qcc, once."""
    source = os.path.join(repo_root, "runner", "landfall-run.c")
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


def port(url, ref, name, sdp, target, work, seconds):
    W = os.path.abspath(os.path.join(work, name))
    src, logs, out = os.path.join(W, "src"), os.path.join(W, "logs"), os.path.join(W, "port")
    _rmtree(W)
    os.makedirs(logs)
    clone = ["clone", "-q", "--depth", "1"] + (["--branch", ref] if ref else []) + [url, src]
    git(W, *clone)
    base = git(src, "rev-parse", "HEAD")
    say("landfall: %s @ %s from %s" % (name, base[:10], url))
    say("toolchain: " + sdp.describe())

    # 1. Freeze the project's own test list before anything is changed.
    frozen = discover.discover(sdp, src).frozen()
    with open(os.path.join(W, "frozen-tests.json"), "w") as f:
        json.dump(frozen, f, indent=1)
    if not frozen["count"]:
        return finish(W, name, url, base, sdp, None, frozen, [], [], "blocked",
                      ["no test target found in the Makefile (tried: %s)" % ", ".join(discover.TEST_TARGETS)])
    say("1. froze %d tests from 'make %s': %s (sha256 %s)" % (
        frozen["count"], frozen["entry"], ", ".join(t["name"] for t in frozen["tests"]), frozen["sha256"][:12]))

    # 2. Build; on failure classify the errors and apply one named rule at a time.
    patches = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        ok, log, commands = build_once(sdp, src)
        with open(os.path.join(logs, "build-%d.log" % attempt), "w", encoding="utf-8") as f:
            f.write(log)
        if ok:
            say("2. build %d: ok" % attempt)
            with open(os.path.join(W, "build-qnx.sh"), "w", newline="\n") as f:
                f.write("#!/bin/sh\n# Rebuild %s for QNX 8.0 (%s), from the top of the patched tree.\nset -e\n%s\n"
                        % (name, sdp.variant, "\n".join(commands)))
            break
        errors = rules.classify(log.replace(sdp.base, "$QNX_BASE").replace(sdp.base.replace("/", "\\"), "$QNX_BASE"))
        err, rule = rules.pick(errors, {p["id"] for p in patches}, sdp)
        first = errors[0] if errors else {"kind": "unknown", "what": "?", "line": log.strip()[-300:]}
        say("2. build %d: failed, %s %s: %s" % (attempt, first["kind"], first["what"], first["line"]))
        changed = rule.apply(src, err, sdp) if rule else []
        if not changed:
            blocking = ["%s %s: %s" % (e["kind"], e["what"], e["line"]) for e in errors] or [first["line"]]
            return finish(W, name, url, base, sdp, None, frozen, patches, [], "blocked", blocking)
        git(src, "add", "-A")
        git(src, "commit", "-q", "-m", "landfall %s %s\n\n%s.\nTrigger: %s" % (rule.id, rule.name, rule.why, err["line"]))
        patches.append({"id": rule.id, "rule": rule.name, "why": rule.why, "trigger": err["line"],
                        "files": changed, "commit": git(src, "rev-parse", "--short", "HEAD"), "status": "applied"})
        say("   %s %s -> %s (commit %s)" % (rule.id, rule.name, ", ".join(changed), patches[-1]["commit"]))
    else:
        return finish(W, name, url, base, sdp, None, frozen, patches, [], "blocked", ["still failing after %d builds" % MAX_ATTEMPTS])

    # 3. No patch may change the test list.
    after = discover.discover(sdp, src).frozen()
    if after["sha256"] != frozen["sha256"]:
        for p in patches:
            p["status"] = "rejected"
        return finish(W, name, url, base, sdp, None, frozen, patches, [], "blocked",
                      ["the patches changed the frozen test list (%d tests before, %d after)" % (frozen["count"], after["count"])])
    say("3. test list unchanged after %d patch(es): %d tests" % (len(patches), after["count"]))

    # 4. Run every frozen test on the QNX target, each under the timer of landfall-run.
    uname = target.wait()
    runner = build_runner(sdp, os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.join(work, ".runner"))
    rdir = target.deploy(src, name, runner)
    results = target.run_tests(rdir, frozen["tests"], seconds, os.path.join(logs, "target-tests.log"))
    t = tally(results)
    say("4. target: %s" % uname)
    say("   ran %d tests: %d passed, %d failed, %d crashed, %d hung, %d could not start, %d lost" % (
        len(results), t["pass"], t["fail"], t["crash"], t["hung"], t["error"], t["lost"]))

    # 5. The ratchet. The patches above were needed for the first build, so no test passed before them;
    #    a patch stays only if no test that passed before it fails after it.
    for p in patches:
        p["status"] = "kept"
    status = "ported" if t["pass"] == len(results) else "partly ported"
    return finish(W, name, url, base, sdp, uname, frozen, patches, results, status, [])


def finish(W, name, url, base, sdp, uname, frozen, patches, results, status, blocking):
    out = os.path.join(W, "port")
    os.makedirs(os.path.join(out, "patches"), exist_ok=True)
    src = os.path.join(W, "src")
    kept = [p for p in patches if p["status"] == "kept"]
    if kept:
        git(src, "format-patch", "-q", "-o", os.path.join(out, "patches"), base + "..HEAD")
    t = tally(results)
    summary = {
        "library": name, "upstream": url, "commit": base, "status": status,
        "toolchain": sdp.describe(), "target": uname, "when": datetime.datetime.now().isoformat(timespec="seconds"),
        "tests": {"frozen": frozen["count"], "frozen_sha256": frozen["sha256"], "passed": t["pass"],
                  "failed": t["fail"], "crashed": t["crash"], "hung": t["hung"],
                  "could_not_start": t["error"], "lost": t["lost"]},
        "patches": {"applied": len(patches), "kept": len(kept),
                    "rejected": sum(1 for p in patches if p["status"] == "rejected")},
        "patch_list": patches, "results": results, "blocking": blocking,
    }
    with open(os.path.join(out, "results.json"), "w") as f:
        json.dump(summary, f, indent=1)
    with open(os.path.join(out, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(readme(summary, frozen, sdp))
    shutil.copy(os.path.join(W, "frozen-tests.json"), out)
    if os.path.exists(os.path.join(W, "build-qnx.sh")):
        shutil.copy(os.path.join(W, "build-qnx.sh"), out)
    say("5. %s: port written to %s (%d patch(es): %d applied, %d kept, %d rejected)" % (
        status, out, len(patches), len(patches), len(kept), summary["patches"]["rejected"]))
    for b in blocking:
        say("   blocking: " + b)
    return 0 if status == "ported" else 1


def readme(s, frozen, sdp):
    t = s["tests"]
    lines = ["# %s for QNX 8.0" % s["library"], "",
             "Ported by Landfall from %s at commit `%s`. The upstream licence applies to the upstream code and to these patches." % (s["upstream"], s["commit"]),
             "", "- Status: **%s**" % s["status"], "- Toolchain: %s" % s["toolchain"],
             "- Target: %s" % (s["target"] or "not reached"), "",
             "## Tests on the QNX target", "",
             "The test list was frozen from `make %s` before any change (%d tests, sha256 `%s`)." % (frozen["entry"], t["frozen"], t["frozen_sha256"][:16]),
             "", "| Test | Result |", "|---|---|"]
    lines += ["| %s | %s%s%s |" % (r["name"], r["status"], " (signal %d)" % r["signal"] if r["signal"] else "",
                                    "" if r["status"] == "pass" or not r.get("last_output") else ": `%s`" % r["last_output"][-1].replace("|", "/"))
              for r in s["results"]]
    lines += ["", "Passed %d, failed %d, crashed %d, hung %d, could not start %d, lost %d." % (
        t["passed"], t["failed"], t["crashed"], t["hung"], t["could_not_start"], t["lost"]), "",
        "## Patches", ""]
    lines += ["- `%s` %s (%s): %s. Files: %s." % (p["id"], p["rule"], p["status"], p["why"], ", ".join(p["files"])) for p in s["patch_list"]] or ["None needed."]
    if s["blocking"]:
        lines += ["", "## Still blocking", ""] + ["- " + b for b in s["blocking"]]
    lines += ["", "## Build it yourself", "", "With the QNX SDP 8.0 environment loaded (qnxsdp-env):", "", "```sh",
              "git clone %s %s && cd %s && git checkout %s" % (s["upstream"], s["library"], s["library"], s["commit"][:12]),
              "git am ../patches/*.patch",
              "sh ../build-qnx.sh      # the exact commands Landfall ran: the library, then its test programs",
              "```", "", "Then copy the tree to the target and run the commands listed in `frozen-tests.json` from its top folder,",
              "with the environment given there.", ""]
    return "\n".join(lines)
