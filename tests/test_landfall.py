"""Host unit tests for Landfall's rules, test discovery, diagnosis and gate decision.

    python -m unittest discover -s tests

No SDP and no target needed: the SDP is replaced by a small fake that answers from fixed facts.
"""
import os
import tempfile
import unittest

from landfall import cmake, diagnose, discover, port, rules, target


class FakeSDP:
    """Answers like the QNX SDP 8.0 facts the rules read: no libdl/libpthread/librt; libc defines the calls."""
    arch, variant, cc = "x86_64", "gcc_ntox86_64", "qcc -Vgcc_ntox86_64"

    def __init__(self, root):
        self.target = root
        inc = os.path.join(root, "usr", "include", "sys")
        os.makedirs(inc)
        with open(os.path.join(inc, "platform.h"), "w") as f:
            f.write("#if _XOPEN_SOURCE-0 == 500\n#elif _XOPEN_SOURCE-0 == 600\n#elif _XOPEN_SOURCE-0 == 700\n"
                    "#else\n#error This version of XOPEN_SOURCE is not supported\n#endif\n")

    def has_library(self, name):
        return name not in ("dl", "pthread", "rt")

    def exports(self, lib):
        return {"libc": {"dlopen", "pthread_create", "clock_gettime"}, "libsocket": {"socket", "inet_pton"}}.get(lib, set())


def tree(files):
    root = tempfile.mkdtemp()
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", newline="\n") as f:
            f.write(text)
    return root


def read(root, rel):
    with open(os.path.join(root, rel)) as f:
        return f.read()


class Classify(unittest.TestCase):
    def test_kinds_in_order_of_first_appearance(self):
        log = "\n".join([
            "x.c:1:10: fatal error: sys/epoll.h: No such file or directory",
            "ld: cannot find -ldl: No such file or directory",
            "parse.h:3: error: #error This version of XOPEN_SOURCE is not supported",
            "rtpw.c:(.text+0x1a): undefined reference to `socket'",
            "ld: cannot find -ldl: No such file or directory",
            "ld: libpcap.a(fad-getad.o): undefined reference to symbol 'getifaddrs@@libsocket.so.4'",
        ])
        got = [(e["kind"], e["what"]) for e in rules.classify(log)]
        self.assertEqual(got, [("missing-header", "sys/epoll.h"), ("missing-library", "dl"),
                               ("header-error", "This version of XOPEN_SOURCE is not supported"),
                               ("undefined-symbol", "socket"), ("undefined-symbol", "getifaddrs")])


class Rules(unittest.TestCase):
    def setUp(self):
        self.sdp = FakeSDP(tempfile.mkdtemp())

    def test_libc_provides_matches_only_on_evidence(self):
        dl = rules.LibcProvides("dl", "R001")
        self.assertTrue(dl.matches({"kind": "missing-library", "what": "dl"}, self.sdp))
        self.assertFalse(dl.matches({"kind": "missing-library", "what": "m"}, self.sdp))
        self.sdp.exports = lambda lib: set()          # libc without dlopen: no evidence, no rule
        self.assertFalse(dl.matches({"kind": "missing-library", "what": "dl"}, self.sdp))

    def test_libc_provides_drops_only_the_flag(self):
        src = tree({"Makefile": "LDLIBS = -lm -ldl -ldlx\nall:\n\tcc -o a a.c -ldl\n", "src/sub.mk": "X=-ldl\n"})
        changed = rules.LibcProvides("dl", "R001").apply(src, {}, self.sdp)
        self.assertEqual(sorted(changed), ["Makefile", "src/sub.mk"])
        self.assertEqual(read(src, "Makefile"), "LDLIBS = -lm -ldlx\nall:\n\tcc -o a a.c\n")

    def test_xopen_source_gets_the_highest_accepted_value(self):
        rule = rules.XopenSourceValue()
        err = {"kind": "header-error", "what": "This version of XOPEN_SOURCE is not supported"}
        self.assertTrue(rule.matches(err, self.sdp))
        src = tree({"src/parse.h": "#define _XOPEN_SOURCE /* glibc2 needs this */\n#define _XOPEN_SOURCE_EXTENDED 1\n",
                    "Makefile": "CFLAGS = -D_XOPEN_SOURCE -D_XOPEN_SOURCE=600\n"})
        self.assertEqual(sorted(rule.apply(src, err, self.sdp)), ["Makefile", "src/parse.h"])
        self.assertEqual(read(src, "src/parse.h"), "#define _XOPEN_SOURCE 700 /* glibc2 needs this */\n#define _XOPEN_SOURCE_EXTENDED 1\n")
        self.assertEqual(read(src, "Makefile"), "CFLAGS = -D_XOPEN_SOURCE=700 -D_XOPEN_SOURCE=600\n")

    def test_libsocket_for_cmake_projects(self):
        rule = rules.LinkLibsocket()
        err = {"kind": "undefined-symbol", "what": "socket", "line": ""}
        self.assertTrue(rule.matches(err, self.sdp))
        self.assertFalse(rule.matches(dict(err, what="dlopen"), self.sdp))     # libc has it: not this rule
        src = tree({"CMakeLists.txt": "cmake_minimum_required(VERSION 3.13)\nproject(x VERSION 1.0\n  LANGUAGES C)\nadd_executable(t t.c)\n"})
        self.assertEqual(rule.apply(src, err, self.sdp), ["CMakeLists.txt"])
        text = read(src, "CMakeLists.txt")
        self.assertLess(text.index("LANGUAGES C)"), text.index("link_libraries(socket)"))
        self.assertLess(text.index("link_libraries(socket)"), text.index("add_executable"))
        self.assertEqual(rules.pick([err], set(), self.sdp, "make"), (None, None))   # CMake only

    def test_pick_skips_applied_rules_and_other_build_systems(self):
        errors = [{"kind": "missing-library", "what": "dl", "line": ""}]
        self.assertEqual(rules.pick(errors, set(), self.sdp)[1].id, "R001")
        self.assertEqual(rules.pick(errors, {"R001"}, self.sdp), (None, None))


class Discover(unittest.TestCase):
    def test_logical_lines_join_continuations(self):
        joined = discover.logical_lines(["A=1 \\", "  B=2 ./t", "./u"])
        self.assertEqual([" ".join(l.split()) for l in joined], ["A=1 B=2 ./t", "./u"])

    def test_split_assignments(self):
        env, rest = discover.split_assignments("LD_LIBRARY_PATH=build X=1 ./utests -v")
        self.assertEqual((env, rest), ({"LD_LIBRARY_PATH": "build", "X": "1"}, "./utests -v"))

    def test_cross_command_turns_search_paths_into_flags(self):
        sdp = FakeSDP(tempfile.mkdtemp())
        got = port.cross_command(sdp, "qcc -Vgcc_ntox86_64 -o t t.c", {"C_INCLUDE_PATH": "build", "LIBRARY_PATH": "build:lib"})
        self.assertEqual(got, "qcc -Vgcc_ntox86_64 -Ibuild -Lbuild -Llib -o t t.c")


class Diagnose(unittest.TestCase):
    def test_test_paths(self):
        self.assertTrue(diagnose.is_test_path("crypto/test/sha1_driver.c"))
        self.assertTrue(diagnose.is_test_path("tests/unit-tests/test_parse.c"))
        self.assertTrue(diagnose.is_test_path("src/foo_test.c"))
        self.assertFalse(diagnose.is_test_path("src/parsers/parse.c"))

    def test_points_at_the_assertion_and_the_setter(self):
        src = tree({"tests/t.c": 'mu_assert("minutes should be 11.12", 11.12 == pos->minutes);\n',
                    "src/p.c": "pos->minutes = 0;\npos->minutes = atof(cursor);\n"})
        why = diagnose.explain(src, {"status": "fail", "code": 1, "signal": 0,
                                     "last_output": ["\u2022 ok", "\u00d7 minutes should be 11.12"]}, 120)
        self.assertIn("tests/t.c:1", why)
        self.assertIn("bit-exact", why)
        self.assertIn("src/p.c:2 `pos->minutes = atof(cursor);`", why)

    def test_a_command_missing_on_the_target(self):
        why = diagnose.explain(".", {"status": "fail", "code": 254, "signal": 0, "last_output": [
            "rtpw_test.sh[239]: ps: cannot execute - No such file or directory", "1", "rtpw_test.sh : error"]}, 120)
        self.assertIn("command `ps`", why)

    def test_other_outcomes(self):
        self.assertIn("SIGSEGV", diagnose.explain(".", {"status": "crash", "code": -1, "signal": 11}, 120))
        self.assertIn("120 s", diagnose.explain(".", {"status": "hung", "code": -1, "signal": 9}, 120))


class Gate(unittest.TestCase):
    def r(self, **st):
        return [{"name": n, "status": s} for n, s in st.items()]

    def test_regression_is_found(self):
        worse, better = port.compare(self.r(a="pass", b="fail"), self.r(a="fail", b="pass"))
        self.assertEqual((worse, better), (["a (pass before, fail after)"], ["b"]))

    def test_gain_without_regression(self):
        self.assertEqual(port.compare(self.r(a="pass", b="fail"), self.r(a="pass", b="pass")), ([], ["b"]))

    def test_no_effect(self):
        self.assertEqual(port.compare(self.r(a="pass", b="fail"), self.r(a="pass", b="hung")), ([], []))


class CMakeTests(unittest.TestCase):
    def test_paths_map_to_the_target_copy(self):
        src, build = "C:/w/libx/src", "C:/w/libx/build"
        t = {"argv": ["C:/w/libx/build/aes_calc", "-v", "c:\\w\\libx\\src\\test\\words.txt"],
             "cwd": "C:/w/libx/build", "env": {"DATA": "C:/w/libx/src/data"}}
        cmd, cwd, env = cmake.to_target(t, src, build, "/tmp/landfall/libx")
        if os.name == "nt":
            self.assertEqual(cmd, "/tmp/landfall/libx/build/aes_calc -v /tmp/landfall/libx/src/test/words.txt")
        self.assertEqual((cwd, env), ("/tmp/landfall/libx/build", {"DATA": "/tmp/landfall/libx/src/data"}))

    def test_declared_commands_from_ctest_files(self):
        build = tree({"CTestTestfile.cmake": 'add_test([=[t one]=] "t1" "-v")\nset_tests_properties([=[t one]=] PROPERTIES X "add_test")\n',
                      "sub/CTestTestfile.cmake": 'add_test([=[t2]=] "C:/b/sub/t2" "a b" "q\\"x")\n'})
        self.assertEqual(cmake.declared_commands(build), {"t one": ["t1", "-v"], "t2": ["C:/b/sub/t2", "a b", 'q"x']})
        open(os.path.join(build, "t1"), "w").close()
        self.assertEqual(cmake.resolved_argv({"argv": ["t1", "-v"], "cwd": build})[0], build.replace("\\", "/") + "/t1")

    def test_ctest_verdicts(self):
        self.assertEqual(target.ctest_verdict({"will_fail": True}, "fail", ""), "pass")
        self.assertEqual(target.ctest_verdict({"pass_regex": ["OK"]}, "fail", "all OK"), "pass")
        self.assertEqual(target.ctest_verdict({"fail_regex": ["FAILED"]}, "pass", "1 FAILED"), "fail")
        self.assertEqual(target.ctest_verdict({"will_fail": True}, "crash", ""), "crash")


if __name__ == "__main__":
    unittest.main()
