# Landfall

Landfall ports a Linux C library to QNX 8.0, and only the library's own tests, run on a QNX 8.0
target, can accept a patch.

Give it a git URL. Landfall clones the project, freezes its test list, cross-builds it with the QNX
SDP 8.0, fixes Linux-only build errors with small named rules, and runs every test on a QNX target
over ssh. It then writes a port folder you can publish: the patches, the QNX build files, a script that
runs the tests on the target, and the target's results. Any later patch, from a person or an AI model,
goes through a gate. Landfall builds it, runs all the frozen tests on the target again, and keeps it only
if no test that passed before fails after it.

## What it does

1. **Freezes the test list** before anything is changed, and records its sha256:
   - Makefile projects: from the dry run of the test target (`make -n check`, `test`, `tests`, ...), in `landfall/discover.py`.
   - CMake projects: from the test list that configure writes, before anything is built. The commands come
     from `CTestTestfile.cmake`, and each test's folder, environment, `WILL_FAIL`, pass/fail expressions and
     timeout come from `ctest --show-only=json-v1` (`landfall/cmake.py`).
2. **Cross-builds** with the QNX SDP 8.0 compilers (`qcc -Vgcc_ntox86_64`). Make variables are given on
   the command line; CMake gets a QNX toolchain file (`CMAKE_SYSTEM_NAME QNX`, `qcc`, find root `$QNX_TARGET`).
3. **Fixes build errors with named rules**, one small commit each (`landfall/rules.py`). A rule acts
   only on evidence read from the SDP, and an error that no rule covers is reported, not guessed at.

   | Rule | Fixes | Evidence it needs |
   |---|---|---|
   | `R001`-`R003` link-libc-dl, -pthread, -rt | `cannot find -ldl` (`-lpthread`, `-lrt`) | the SDP has no such library, and `nto*-nm -D` shows libc defines `dlopen` (`pthread_create`, `clock_gettime`) |
   | `R004` xopen-source-value | `#error This version of XOPEN_SOURCE is not supported` | the values the SDP's `<sys/platform.h>` accepts |
   | `R005` link-libsocket (CMake) | `undefined reference to socket` (or any socket call) | libc does not define the symbol and `libsocket.so` does; links `socket` after `project()`, on QNX only |

4. **Runs every frozen test on the QNX target**, each under `landfall-run` (`runner/landfall-run.c`). This
   is a small QNX program. A timer delivers a pulse to its channel at the deadline, a waiter thread delivers
   another when the test exits, and `MsgReceive()` acts on whichever comes first. A hung test is killed with
   its whole process group, and whatever a finished test left running in its group is ended too. Crashes,
   hangs and tests that cannot start are reported, never skipped.
5. **Gates every later patch** (`--try`, in `landfall/port.py`):
   - a patch that edits the project's own tests is refused before it is built;
   - it must apply, the project must still build, and the frozen test list must be unchanged;
   - all frozen tests then run again on the target. If any test that passed before fails after, the patch is
     reverted. If no test goes from failing to passing, it is reverted as having no effect;
   - otherwise it is kept, as its own commit, with its author's description.
6. **Diagnoses what still fails** (`landfall/diagnose.py`). It finds the assertion the test printed last in
   the test sources, says what kind of check it is (for example an exact `==` on a floating-point value),
   and where the checked value is set. It also names a command that the test needs and the target lacks.
   Crashes are named by signal, and hangs by the timer.
7. **Writes the port**: `patches/` (from `git format-patch`), `build-qnx.sh`, `qnx-toolchain.cmake` (CMake
   projects), `run-tests-qnx.sh`, `frozen-tests.json`, `results.json`, `rejected/` (the refused patches), and a
   README that says what was patched and why, which tests pass, and what still blocks.

## Examples: real runs on QNX 8.0 (x86_64, in QEMU)

### libnmea (GPS NMEA 0183 parser, Makefile): 3 of 3 tests pass (2 of 3 with the rules alone)

`examples/libnmea/` is Landfall's output for https://github.com/jacketizer/libnmea (MIT) at commit
`91fd4338a8`, from one run (`logs/landfall-run.log`):

- It froze 3 tests from `make check`.
- Build 1 failed with `cannot find -ldl`, and `R001` fixed it. Build 2 failed with `#error This version of
  XOPEN_SOURCE is not supported`, and `R004` fixed it. Build 3 passed.
- On the target, 2 tests passed and 1 failed. `utests-parse` stopped at `tests/unit-tests/test_parse.c:22`.
  That check compares the minutes parsed by `atof()` with the literal `11.12` using `==`, so it needs a
  bit-exact match (Landfall's diagnosis). An exact `==` on a parsed double is not portable. On the QNX target
  the parsed value differs from the literal in its last bit, so the port computes the minutes exactly.
- Three later patches went through the gate. They are in `candidates/`, hand-written for this demo:
  - `01-test-tolerance` makes that check tolerant. It was **refused** before building, because it edits the
    project's own test.
  - `02-strtod-everywhere` reads numbers with `strtod()`, which also reads the hex checksum as a decimal
    number. All tests ran again on the target: `utests` passed before it and failed after it, at
    `test_lib.c:112` (a valid sentence's checksum). It was **reverted**.
  - `03-minutes-exact` reads the digits of the minutes as one integer and divides once by a power of ten.
    All tests ran again on the target: `utests-parse` now passes and nothing that passed before fails. It
    was **kept**.
- Result: 3 of 3 tests pass on QNX 8.0, the third thanks to the gated hand-written patch. Of 5 patches tried, 3 were kept and 2 rejected. The target's own
  output for each run is in `logs/`.

### libsrtp (Secure RTP, CMake): 12 of 14 tests pass, 2 blocked by a missing `ps`

`examples/libsrtp/` is Landfall's output for https://github.com/cisco/libsrtp (BSD-3-Clause) at commit
`a7bb7405c4`, from one run (`logs/landfall-run.log`):

- It froze 14 tests from ctest's list before any change.
- Build 1 failed when linking `rtp_decoder`: the SDP's static `libpcap.a` needs `getifaddrs`, which QNX
  keeps in `libsocket.so`. `R005 link-libsocket` added a five-line block to `CMakeLists.txt`
  (`link_libraries(socket)` inside `if(CMAKE_SYSTEM_NAME STREQUAL "QNX")`). Build 2 passed, and the
  test list was unchanged.
- CMake found the SDP's own OpenSSL (`libcrypto.so`) and `libpcap.a`, so libsrtp was built with its OpenSSL
  backend. That's why its list has no `aes_calc` or `sha1_driver` tests, which belong to the internal backend.
- On the target, 12 tests passed: the crypto, replay, ROC and SRTP drivers and the four unit-test programs.
- 2 failed, `rtpw_test` and `rtpw_test_gcm`. Landfall's diagnosis: each script checks its background
  receiver with `ps -e | grep`, and this minimal target image has no `ps`. The script stops there, before it
  sends any SRTP traffic. A second run gave the target the SDP's `toybox` as `ps` (`--target-tool`). That
  toybox has no `ps` applet (`toybox: Unknown command ps`), so the result stayed 12 of 14. Editing the test
  scripts is not an option: the gate refuses it.
- One line of `replay_driver`'s output reports a speed. It is replaced in the logs and in `results.json`,
  because Landfall publishes no timings of the target.

## Run it

You need Python 3.10+ (standard library only), git, an ssh client, the QNX SDP 8.0, and a QNX 8.0 target
reachable over ssh as root. A QEMU image made with `mkqnximage` works. For CMake projects you also need
CMake 3.21 or newer.

```sh
python -m landfall port https://github.com/jacketizer/libnmea.git \
    --sdp /path/to/qnx800 --host 127.0.0.1 --ssh-port 22 --key ~/.ssh/qnx_target_key --work landfall-work \
    --try my-fix.patch                      # optional, repeatable: later patches for the gate
python -m landfall port https://github.com/cisco/libsrtp.git --cmake /path/to/cmake ...
```

The port is written to `landfall-work/<name>/port/`, and every build and target log to `landfall-work/<name>/logs/`.
Open `port/report.html` in a browser: one page, in plain words, with the result, the rule, every step and every
test (click a test to see what it printed on QNX). `python -m landfall report <port folder>` writes it again,
and it shows the run itself too once `logs/landfall-run.log` is in the folder (as in `examples/`).

Each port folder rebuilds without Landfall: clone the upstream at the listed commit, `git am` the folder's
`patches/*.patch`, then run `sh <port>/build-qnx.sh` with the SDP environment loaded. Both examples were rebuilt
this way from clean clones on 14 Dec 2026. On Windows under Git Bash, set `QNX_HOST` and `QNX_TARGET` as `C:/...`
paths and run the script with Git's own `/usr/bin/sh`, because the SDP's `sh.exe` does not see variables that Git
Bash exports. From `cmd` after `qnxsdp-env.bat`, the SDP's `sh` works as it is.

If the tests need a command that the target image lacks, `--target-tool NAME=PATH` copies a host file to the
target as `NAME` and puts it on the tests' `PATH`; the report names it. (libsrtp's run with the SDP's `toybox` as
`ps` showed that this toybox has no `ps` applet, so the example keeps the run without it.)

Host tests for the rules, discovery, diagnosis and the gate's decision (no SDP or target needed):

```sh
python -m unittest discover -s tests
```

## Where QNX 8.0 is used

| What | Where |
|---|---|
| Cross build with SDP 8.0 `qcc`/`q++` (make variables, or a CMake toolchain file with `CMAKE_SYSTEM_NAME QNX`) | `landfall/sdp.py` (`SDP.make_vars`), `landfall/cmake.py` (`TOOLCHAIN`) |
| Rules from SDP evidence (`nto*-nm -D` on `libc.so` and `libsocket.so`, `<sys/platform.h>`) | `landfall/rules.py` |
| Test runner on the target: `ChannelCreate`, `ConnectAttach`, `timer_create` with `SIGEV_PULSE_INIT`, `MsgReceive`, `MsgSendPulse`, `posix_spawn` with `POSIX_SPAWN_SETPGROUP` | `runner/landfall-run.c` |
| Every test, and every gated patch, run over ssh on QNX 8.0 (`uname`: `QNX ... 8.0.0 ... x86_64`) | `landfall/target.py`, `examples/*/logs/` |

Landfall measures only the ported library's own tests (pass, fail, crash, hang). It never times or rates QNX itself.

## How it compares

- **qnx-ports/build-files** is QNX's collection of hand-written build files for open-source projects, each
  one made and kept up by a person. Landfall does not replace it. It starts a port of a project that is not
  in it and gives the evidence such a port needs: small patches with their reasons, QNX build files, and the
  project's own tests run on a QNX 8.0 target. libnmea and libsrtp, the two examples here, are not in
  build-files (checked 13 Dec 2026). A curated port can still do what Landfall can't. It can patch around
  problems that no rule covers, cover the many projects whose build is neither plain make nor CMake, and stay
  maintained.
- **QNX's agent-skills codelab** (qnx-agent-skills) sets up an AI coding agent for self-hosted
  development and porting on QNX. Landfall needs no AI. Its rules are deterministic, it runs from the host,
  and every decision comes from a test run on the target. The two fit together: a patch an agent proposes
  can go to Landfall with `--try`, and it is kept only if the frozen tests on QNX say so. The agent
  proposes, and the target's tests decide.

## Limits

- Five rules so far: an error that no rule covers ends the build loop with that error reported.
- Make and CMake projects only. Autotools and Meson are not supported yet.
- The gate judges a patch by the project's tests. It cannot see behaviour the tests don't check, and it
  works per test (a test that fails at a later assertion still counts as failing).
- Tested with an x86_64 QNX 8.0 target in QEMU. aarch64le builds are supported by the SDP settings but not
  yet run.

## Licence

MIT, see `LICENSE`. The patches in `examples/` modify upstream projects and carry each project's own licence.
