# libsrtp for QNX 8.0

Ported by Landfall from https://github.com/cisco/libsrtp at commit `a7bb7405c45d9749631bc68a113582f9db75ad92`. The upstream licence (copied here as `UPSTREAM-*`) applies to the upstream code and to these patches.

- Status: **partly ported** (12 of 14 tests pass on the target)
- Toolchain: QNX SDP 8.0 (qnx800), qcc -Vgcc_ntox86_64, gcc 12.2.0
- Target: QNX noname 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64

## Tests on the QNX target

The test list was frozen from `ctest --show-only=json-v1` before any change (14 tests, sha256 `310eeead98b7b5b9`) and checked again after every patch.

| Test | Result |
|---|---|
| datatypes_driver | pass |
| cipher_driver | pass |
| kernel_driver | pass |
| rdbx_driver | pass |
| replay_driver | pass |
| roc_driver | pass |
| srtp_driver | pass |
| srtp_driver_not_in_place_io | pass |
| test_srtp | pass |
| test_srtp_policy | pass |
| test_util | pass |
| rcc_test | pass |
| rtpw_test | fail |
| rtpw_test_gcm | fail |

Passed 12, failed 2, crashed 0, hung 0, could not start 0, lost 0.

## Patches kept

- `R005` link-libsocket: QNX SDP 8.0 defines getifaddrs() in libsocket.so, not in its libc.so, so on QNX every target links socket (link_libraries after project(), inside if(CMAKE_SYSTEM_NAME STREQUAL "QNX")). Files: CMakeLists.txt.

## Still blocking

- rtpw_test (fail): the test runs the command `ps`, which the target does not have: `/tmp/landfall/libsrtp/src/test/rtpw_test.sh[239]: ps: cannot execute - No such file or directory`
- rtpw_test_gcm (fail): the test runs the command `ps`, which the target does not have: `/tmp/landfall/libsrtp/src/test/rtpw_test_gcm.sh[263]: ps: cannot execute - No such file or directory`

## Build it yourself

With the QNX SDP 8.0 environment loaded (qnxsdp-env), from this folder:

```sh
PORT=$PWD
git clone https://github.com/cisco/libsrtp ../libsrtp-qnx && cd ../libsrtp-qnx && git checkout a7bb7405c45d
git am $PORT/patches/*.patch
sh $PORT/build-qnx.sh      # the commands Landfall ran
```

`qnx-toolchain.cmake` is the toolchain file the build uses. To run the tests, copy the source tree as `src/`
and the build tree as `build/` into one folder on the target, then run `sh run-tests-qnx.sh <that folder>`.

`run-tests-qnx.sh` runs exactly the commands in `frozen-tests.json`, with their environment and folder.
