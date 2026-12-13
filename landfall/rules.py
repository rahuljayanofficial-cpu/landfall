"""Named porting rules.

The build log is classified into errors; each rule matches one class of error
and makes one small, reviewable change, committed on its own. A rule only acts
on evidence read from the SDP (a library that is absent, a symbol that another
library really exports), never on a guess.
"""
import os
import re

BUILD_FILES = ("Makefile", "makefile", "GNUmakefile", "CMakeLists.txt")

PATTERNS = [
    ("missing-library", re.compile(r"cannot find -l([\w+.-]+?)(?::|\s|$)")),
    ("missing-header", re.compile(r"fatal error: ([\w./+-]+\.h(?:pp)?): No such file or directory")),
    ("undefined-symbol", re.compile(r"undefined reference to [`']([\w$]+)'")),
    ("implicit-function", re.compile(r"implicit declaration of function [`'‘]([\w$]+)[`'’]")),
    ("undeclared-name", re.compile(r"error: [`'‘]([\w$]+)[`'’] undeclared")),
    ("warning-as-error", re.compile(r"\[-Werror=([\w-]+)\]")),
    ("header-error", re.compile(r"error: #error (.+?)\s*$")),
    ("compiler-error", re.compile(r"\berror: (.+)$")),
]


def classify(log):
    """Distinct errors in order of first appearance: [{'kind', 'what', 'line'}]."""
    seen, errors = set(), []
    for line in log.splitlines():
        for kind, rx in PATTERNS:
            m = rx.search(line)
            if m:
                key = (kind, m.group(1))
                if key not in seen:
                    seen.add(key)
                    errors.append({"kind": kind, "what": m.group(1), "line": line.strip()[:300]})
                break
    return errors


def _build_files(src):
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            if f in BUILD_FILES or f.endswith(".mk"):
                yield os.path.join(root, f)


class Rule:
    id = name = why = ""

    def matches(self, err, sdp):
        return False

    def apply(self, src, err, sdp):
        """Change the source tree; return the files changed (empty: nothing to do)."""
        return []


class LibcProvides(Rule):
    """-ldl, -lpthread, -lrt: the SDP has no such library and libc defines the calls."""
    probe = {"dl": "dlopen", "pthread": "pthread_create", "rt": "clock_gettime"}

    def __init__(self, lib, rid):
        self.lib, self.id = lib, rid
        self.name = "link-libc-%s" % lib
        self.why = ("QNX SDP 8.0 ships no lib%s; %s() is defined in its libc.so, so -l%s is dropped "
                    "from the build files" % (lib, self.probe[lib], lib))

    def matches(self, err, sdp):
        return (err["kind"] == "missing-library" and err["what"] == self.lib and not sdp.has_library(self.lib)
                and self.probe[self.lib] in sdp.exports("libc"))

    def apply(self, src, err, sdp):
        rx, changed = re.compile(r"[ \t]?(?<![\w-])-l%s\b" % re.escape(self.lib)), []
        for path in _build_files(src):
            with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
                text = f.read()
            new = rx.sub("", text)
            if new != text:
                with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
                    f.write(new)
                changed.append(os.path.relpath(path, src).replace("\\", "/"))
        return changed


class XopenSourceValue(Rule):
    """'#define _XOPEN_SOURCE' with no value: glibc accepts it, QNX's <sys/platform.h> does not."""
    id, name = "R004", "xopen-source-value"
    define = re.compile(r"^([ \t]*#[ \t]*define[ \t]+_XOPEN_SOURCE)[ \t]*((?:/\*.*\*/|//.*)?)[ \t]*$", re.M)
    flag = re.compile(r"-D_XOPEN_SOURCE(?![=\w])")

    def accepted(self, sdp):
        """The _XOPEN_SOURCE values the SDP's own <sys/platform.h> accepts, read from the header."""
        try:
            with open("%s/usr/include/sys/platform.h" % sdp.target, encoding="utf-8", errors="replace") as f:
                return sorted({int(v) for v in re.findall(r"_XOPEN_SOURCE-0\s*==\s*(\d+)", f.read())})
        except OSError:
            return []

    def matches(self, err, sdp):
        return err["kind"] == "header-error" and "XOPEN_SOURCE is not supported" in err["what"] and bool(self.accepted(sdp))

    def apply(self, src, err, sdp):
        value = self.accepted(sdp)[-1]
        self.why = ("QNX SDP 8.0's <sys/platform.h> accepts _XOPEN_SOURCE only as %s, so a define without a value "
                    "gets %d (the highest it accepts)" % (", ".join(map(str, self.accepted(sdp))), value))
        changed = []
        for root, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d != ".git"]
            for f in files:
                if not (f.endswith((".c", ".h", ".cc", ".cpp", ".hpp", ".mk")) or f in BUILD_FILES):
                    continue
                path = os.path.join(root, f)
                with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
                    text = fh.read()
                new = self.define.sub(lambda m: "%s %d%s" % (m.group(1), value, (" " + m.group(2)) if m.group(2) else ""), text)
                new = self.flag.sub("-D_XOPEN_SOURCE=%d" % value, new)
                if new != text:
                    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
                        fh.write(new)
                    changed.append(os.path.relpath(path, src).replace("\\", "/"))
        return changed


RULES = [LibcProvides("dl", "R001"), LibcProvides("pthread", "R002"), LibcProvides("rt", "R003"), XopenSourceValue()]


def pick(errors, applied, sdp):
    """The first (error, rule) pair whose rule has not been applied yet."""
    for err in errors:
        for rule in RULES:
            if rule.id not in applied and rule.matches(err, sdp):
                return err, rule
    return None, None
