# libnmea for QNX 8.0

Ported by Landfall from https://github.com/jacketizer/libnmea.git at commit `91fd4338a8f648de9b174d7aac954fedce8852aa`. The upstream licence applies to the upstream code and to these patches.

- Status: **partly ported**
- Toolchain: QNX SDP 8.0 (qnx800), qcc -Vgcc_ntox86_64, gcc 12.2.0
- Target: QNX noname 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64

## Tests on the QNX target

The test list was frozen from `make check` before any change (3 tests, sha256 `b6781b76e36095fd`).

| Test | Result |
|---|---|
| utests | pass |
| utests-parse | fail: `× pos->minutes should be 11.12` |
| utests-nmea | pass |

Passed 2, failed 1, crashed 0, hung 0, could not start 0, lost 0.

## Patches

- `R001` link-libc-dl (kept): QNX SDP 8.0 ships no libdl; dlopen() is defined in its libc.so, so -ldl is dropped from the build files. Files: Makefile.
- `R004` xopen-source-value (kept): QNX SDP 8.0's <sys/platform.h> accepts _XOPEN_SOURCE only as 500, 600, 700, so a define without a value gets 700 (the highest it accepts). Files: src/parsers/parse.h.

## Build it yourself

With the QNX SDP 8.0 environment loaded (qnxsdp-env):

```sh
git clone https://github.com/jacketizer/libnmea.git libnmea && cd libnmea && git checkout 91fd4338a8f6
git am ../patches/*.patch
sh ../build-qnx.sh      # the exact commands Landfall ran: the library, then its test programs
```

Then copy the tree to the target and run the commands listed in `frozen-tests.json` from its top folder,
with the environment given there.
