"""Why a test did not pass: the assertion it stopped at, what kind of check it is, and where the checked
value is set. Read from the test's own output and the project's sources; nothing is guessed from names."""
import os
import re

SOURCE_EXT = (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh")
TEST_DIRS = {"test", "tests", "testing", "unit-tests", "unittests", "unit_tests", "t"}
TEST_FILE = re.compile(r"^(test_|tests?\.)|_tests?\.", re.I)
SKIP_DIRS = {".git", "build", "CMakeFiles"}
FLOAT = r"(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?"
FLOAT_EQ = re.compile(r"(%s)\s*[=!]=\s*([\w.>\-\[\]]+)|([\w.>\-\[\]]+)\s*[=!]=\s*(%s)" % (FLOAT, FLOAT))
MISSING = re.compile(r"([\w.+-]+): (?:cannot execute - No such file or directory|not found|command not found)"
                     r"|toybox: Unknown command ([\w.+-]+)")
SIGNALS = {4: "SIGILL", 6: "SIGABRT", 7: "SIGEMT", 8: "SIGFPE", 9: "SIGKILL", 10: "SIGBUS", 11: "SIGSEGV"}


def is_test_path(rel):
    """A file of the project's tests: under a test folder, or named like one."""
    parts = rel.replace("\\", "/").split("/")
    return any(p.lower() in TEST_DIRS for p in parts[:-1]) or bool(TEST_FILE.search(parts[-1]))


def _sources(src):
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith(SOURCE_EXT):
                path = os.path.join(root, f)
                yield os.path.relpath(path, src).replace("\\", "/"), path


def _grep(src, wanted, tests):
    """(file, line number, text) of source lines for which wanted(text) is true."""
    hits = []
    for rel, path in _sources(src):
        if is_test_path(rel) != tests:
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, text in enumerate(f, 1):
                if wanted(text):
                    hits.append((rel, n, text.strip()))
    return hits


def assertion(src, output):
    """The assertion a failed test printed last: (message, [(file, line, code)]) or (None, [])."""
    for line in reversed(output):
        msg = re.sub(r"^[\W_]+", "", line).strip()          # drop markers such as x, FAIL:, [-]
        if len(msg) >= 8:
            sites = _grep(src, lambda text: '"' in text and msg in text, tests=True)
            if sites:
                return msg, sites
    return None, []


def explain(src, result, seconds):
    """One line for the report, from the result and the sources."""
    status = result["status"]
    if status == "hung":
        return "ended by the timer after %d s (the whole process group was killed)" % seconds
    if status == "crash":
        sig = result.get("signal", 0)
        return "killed by signal %d%s" % (sig, " (%s)" % SIGNALS[sig] if sig in SIGNALS else "")
    if status == "error":
        return "could not start on the target: %s" % ((result.get("last_output") or ["?"])[-1])
    if status == "lost":
        return "no result came back from the target"
    for line in result.get("last_output") or []:
        m = MISSING.search(line)
        if m:
            return "the test runs the command `%s`, which the target does not have: `%s`" % (m.group(1) or m.group(2), line.strip())
    msg, sites = assertion(src, result.get("last_output") or [])
    if not sites:
        last = (result.get("last_output") or ["(no output)"])[-1]
        return "exit code %d; last output: %s" % (result["code"], last)
    rel, n, code = sites[0]
    text = "stopped at %s:%d `%s`" % (rel, n, code)
    if len(sites) > 1:
        text += " (the same message is printed at %s)" % ", ".join(":%d" % s[1] for s in sites[1:4])
    m = FLOAT_EQ.search(code)
    if m:
        literal, operand = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        text += "; it compares a floating-point value with == against the literal %s, so it needs a bit-exact match" % literal
        field = re.split(r"->|\.", operand)[-1]
        if re.match(r"^[A-Za-z_]\w*$", field):
            assign = re.compile(r"\b%s\s*=(?!=)(?!\s*[-+]?[\d.]+[fFlL]?\s*;)" % field)   # not a plain reset to 0
            setters = _grep(src, lambda t: assign.search(t) is not None, tests=False)
            setters = [s for s in setters if not s[2].startswith(("//", "/*", "*"))]
            if setters:
                text += "; the value is set at %s" % ", ".join("%s:%d `%s`" % s for s in setters[:2])
    return text
