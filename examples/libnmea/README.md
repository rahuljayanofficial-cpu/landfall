# libnmea for QNX 8.0

Ported by Landfall from https://github.com/jacketizer/libnmea.git at commit `91fd4338a8f648de9b174d7aac954fedce8852aa`. The upstream licence (copied here as `UPSTREAM-*`) applies to the upstream code and to these patches.

- Status: **ported** (3 of 3 tests pass on the target)
- Toolchain: QNX SDP 8.0 (qnx800), qcc -Vgcc_ntox86_64, gcc 12.2.0
- Target: QNX noname 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64

## Tests on the QNX target

The test list was frozen from `make check` before any change (3 tests, sha256 `b6781b76e36095fd`) and checked again after every patch.

| Test | Result |
|---|---|
| utests | pass |
| utests-parse | pass |
| utests-nmea | pass |

Passed 3, failed 0, crashed 0, hung 0, could not start 0, lost 0.

## Patches kept

- `R001` link-libc-dl: QNX SDP 8.0 ships no libdl; dlopen() is defined in its libc.so, so -ldl is dropped from the build files. Files: Makefile.
- `R004` xopen-source-value: QNX SDP 8.0's <sys/platform.h> accepts _XOPEN_SOURCE only as 500, 600, 700, so a define without a value gets 700 (the highest it accepts). Files: src/parsers/parse.h.
- `T03` candidate 03-minutes-exact.patch: utests-parse now passes; no test that passed before fails. Files: src/parsers/parse.c. Tests before: 2 passed, 1 failed, 0 crashed, 0 hung, 0 could not start, 0 lost; after: 3 passed, 0 failed, 0 crashed, 0 hung, 0 could not start, 0 lost.

## Patches rejected by the gate

Each was tried on top of the kept patches and reverted. The patch files are in `rejected/`.

- `T01` candidate 01-test-tolerance.patch: it changes the project's own tests (tests/unit-tests/test_parse.c); a patch may not change what the tests check.
- `T02` candidate 02-strtod-everywhere.patch: regression: utests (pass before, fail after).
  - utests stopped at tests/unit-tests/test_lib.c:112 `mu_assert("should return 0 when sentence is valid", 0 == res);` (the same message is printed at :127).

## Build it yourself

With the QNX SDP 8.0 environment loaded (qnxsdp-env), from this folder:

```sh
PORT=$PWD
git clone https://github.com/jacketizer/libnmea.git ../libnmea-qnx && cd ../libnmea-qnx && git checkout 91fd4338a8f6
git am $PORT/patches/*.patch
sh $PORT/build-qnx.sh      # the commands Landfall ran
```

To run the tests, copy the built tree to the target and run `sh run-tests-qnx.sh <that folder>` there.

`run-tests-qnx.sh` runs exactly the commands in `frozen-tests.json`, with their environment and folder.
