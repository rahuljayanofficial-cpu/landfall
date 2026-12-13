"""The QNX 8.0 target: reach it over ssh, copy the built tree, run the frozen tests there."""
import os
import re
import shlex
import subprocess
import tarfile
import tempfile
import time

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Landfall publishes no timings of the target: a line that reports a speed is replaced in what it keeps.
TIMING = re.compile(r"^.*(?:per second|cycles per|throughput|bytes/s|[kMG]bit/s|[kMG]bps).*$", re.I | re.M)
REDACTED = "[a line reporting a speed was removed: Landfall publishes no timings of the target]"


def redact(text):
    return TIMING.sub(REDACTED, text)
RESULT = re.compile(r"^LANDFALL-RESULT name=(\S+) status=(\w+) code=(-?\d+) signal=(-?\d+)\s*$", re.M)
SKIP_DIRS = {".git", "CMakeFiles"}
SKIP_EXT = (".o", ".d", ".obj", ".tar", ".a")


def _mode(path):
    """Windows keeps no execute bit: mark QNX programs, shared libraries and scripts executable."""
    with open(path, "rb") as f:
        head = f.read(4)
    executable = head == b"\x7fELF" or head[:2] == b"#!"

    def fix(info):
        info.mode = 0o755 if executable else 0o644
        return info
    return fix


class Target:
    def __init__(self, host, port, key, known_hosts, user="root", root="/tmp/landfall"):
        self.dest, self.port, self.root = "%s@%s" % (user, host), str(port), root
        self.tools = {}       # name -> host file: extra commands for the tests, in <root>/bin (disclosed in the report)
        self.opts = ["-i", key, "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=" + known_hosts,
                     "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR"]

    def ssh(self, command, timeout=600):
        p = subprocess.run(["ssh"] + self.opts + ["-p", self.port, self.dest, command],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr

    def put(self, local, remote, timeout=600):
        p = subprocess.run(["scp", "-O", "-q"] + self.opts + ["-P", self.port, local, "%s:%s" % (self.dest, remote)],
                           capture_output=True, text=True, errors="replace", timeout=timeout)
        if p.returncode:
            raise SystemExit("copy to the target failed: " + p.stderr.strip())

    def wait(self, seconds=300):
        """uname -a of the target, retrying until its sshd answers."""
        end = time.time() + seconds
        while time.time() < end:
            try:
                rc, out, err = self.ssh("uname -a", timeout=40)
            except subprocess.TimeoutExpired:
                rc, out = -1, ""
            if rc == 0 and out.startswith("QNX"):
                return out.strip()
            time.sleep(5)
        raise SystemExit("no QNX target answered ssh at %s port %s" % (self.dest, self.port))

    def deploy(self, trees, name, runner):
        """Copy the built trees (sources, programs, shared libraries, test data; no .git, no objects).
        trees: [(local folder, folder under the copy on the target, "" for its top)]."""
        fd, archive = tempfile.mkstemp(suffix=".tar")
        os.close(fd)
        try:
            with tarfile.open(archive, "w") as tar:
                for top, under in trees:
                    for root, dirs, files in os.walk(top):
                        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                        for f in files:
                            if not f.endswith(SKIP_EXT):
                                path = os.path.join(root, f)
                                arc = os.path.relpath(path, top).replace("\\", "/")
                                tar.add(path, arcname=under + "/" + arc if under else arc, filter=_mode(path))
            rdir = "%s/%s" % (self.root, name)
            self._check("rm -rf %s && mkdir -p %s %s/bin" % (rdir, rdir, self.root))
            self.put(archive, "%s/%s.tar" % (self.root, name))
            self.put(runner, "%s/bin/landfall-run" % self.root)
            for tool, path in self.tools.items():
                self.put(path, "%s/bin/%s" % (self.root, tool))
            self._check("cd %s && tar -xf ../%s.tar && rm ../%s.tar && chmod +x %s/bin/*"
                        % (rdir, name, name, self.root))
            return rdir
        finally:
            os.remove(archive)

    def _check(self, command):
        rc, out, err = self.ssh(command)
        if rc:
            raise SystemExit("on the target, '%s' failed: %s" % (command, (err or out).strip()))

    def run_tests(self, rdir, tests, seconds, log_path):
        """Run every frozen test once, each under landfall-run's timer; return one result per test."""
        lines = ["#!/bin/sh", "cd %s || exit 99" % rdir, 'PATH="$PATH:%s/bin"; export PATH' % self.root]
        for t in tests:
            cmd = t["cmd"]
            simple = not re.search(r"[|&;<>()`$]", cmd)      # a plain command: exec it, so signals reach us
            body = shlex.quote(("exec " if simple else "") + cmd)
            env = " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in t["env"].items())
            lines += ["echo LANDFALL-BEGIN %s" % t["name"],
                      "if cd %s; then %s %s/bin/landfall-run -t %d -n %s -- sh -c %s 2>&1; "
                      "else echo 'LANDFALL-RESULT name=%s status=error code=-1 signal=0'; fi"
                      % (shlex.quote(t.get("cwd") or rdir), env, self.root, t.get("timeout") or seconds,
                         shlex.quote(t["name"]), body, t["name"]),
                      "echo LANDFALL-END %s" % t["name"]]
        fd, script = tempfile.mkstemp(suffix=".sh")
        with os.fdopen(fd, "w", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        try:
            self.put(script, "%s/landfall-tests.sh" % rdir)
        finally:
            os.remove(script)
        try:
            rc, out, err = self.ssh("sh %s/landfall-tests.sh" % rdir,
                                    timeout=sum((t.get("timeout") or seconds) + 30 for t in tests) + 120)
        except subprocess.TimeoutExpired as e:
            out, err = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), "host timeout"
        out = redact(out)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(out + ("\n[stderr]\n" + err if err else ""))
        results, tests_by_name = {}, {t["name"]: t for t in tests}
        for block in out.split("LANDFALL-BEGIN ")[1:]:
            name = block.split("\n", 1)[0].strip()
            m = RESULT.search(block)
            if m:
                status, code = m.group(2), int(m.group(3))
                if status == "fail" and code in (126, 127) and re.search(r"cannot execute|not found", block):
                    status = "error"                      # the shell could not start it: not a test verdict
                text = ANSI.sub("", block[len(name):m.start()])
                status = ctest_verdict(tests_by_name.get(name, {}), status, text)
                said = [l.strip() for l in text.splitlines() if l.strip()]
                results[name] = {"status": status, "code": code, "signal": int(m.group(4)), "last_output": said[-6:]}
        return [dict(name=t["name"], **results.get(t["name"], {"status": "lost", "code": -1, "signal": 0, "last_output": []}))
                for t in tests]


def ctest_verdict(test, status, output):
    """What ctest would decide from the same run: PASS/FAIL_REGULAR_EXPRESSION, then WILL_FAIL."""
    if status not in ("pass", "fail"):
        return status
    if test.get("pass_regex"):
        status = "pass" if any(re.search(rx, output) for rx in test["pass_regex"]) else "fail"
    if test.get("fail_regex") and any(re.search(rx, output) for rx in test["fail_regex"]):
        status = "fail"
    if test.get("will_fail"):
        status = "fail" if status == "pass" else "pass"
    return status
