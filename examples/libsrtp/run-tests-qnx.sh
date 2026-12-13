#!/bin/sh
# Run libsrtp's own tests on a QNX 8.0 target, as Landfall froze them (without Landfall's timer).
# Usage: sh run-tests-qnx.sh [folder]   the built tree on the target, with src/ and build/ inside it (default: .)
TOP=$(cd "${1:-.}" && pwd); SRC="$TOP/src"; BUILD="$TOP/build"; passed=0; failed=0
check() { if { [ "$3" = 1 ] && [ "$2" -ne 0 ]; } || { [ "$3" = 0 ] && [ "$2" -eq 0 ]; }; then
  passed=$((passed + 1)); echo "pass  $1"; else failed=$((failed + 1)); echo "FAIL  $1 (exit $2)"; fi; }
(cd "$BUILD" && env  "$BUILD/datatypes_driver" "-v") >/dev/null 2>&1; check datatypes_driver $? 0
(cd "$BUILD" && env  "$BUILD/cipher_driver" "-v") >/dev/null 2>&1; check cipher_driver $? 0
(cd "$BUILD" && env  "$BUILD/kernel_driver" "-v") >/dev/null 2>&1; check kernel_driver $? 0
(cd "$BUILD" && env  "$BUILD/rdbx_driver" "-v") >/dev/null 2>&1; check rdbx_driver $? 0
(cd "$BUILD" && env  "$BUILD/replay_driver" "-v") >/dev/null 2>&1; check replay_driver $? 0
(cd "$BUILD" && env  "$BUILD/roc_driver" "-v") >/dev/null 2>&1; check roc_driver $? 0
(cd "$BUILD" && env  "$BUILD/srtp_driver" "-v") >/dev/null 2>&1; check srtp_driver $? 0
(cd "$BUILD" && env  "$BUILD/srtp_driver" "-v" "-n") >/dev/null 2>&1; check srtp_driver_not_in_place_io $? 0
(cd "$BUILD" && env  "$BUILD/test_srtp") >/dev/null 2>&1; check test_srtp $? 0
(cd "$BUILD" && env  "$BUILD/test_srtp_policy") >/dev/null 2>&1; check test_srtp_policy $? 0
(cd "$BUILD" && env  "$BUILD/test_util") >/dev/null 2>&1; check test_util $? 0
(cd "$BUILD" && env  "$BUILD/rcc_test") >/dev/null 2>&1; check rcc_test $? 0
(cd "$BUILD" && env  "$SRC/test/rtpw_test.sh" "-w" "$SRC/test/words.txt") >/dev/null 2>&1; check rtpw_test $? 0
(cd "$BUILD" && env  "$SRC/test/rtpw_test_gcm.sh" "-w" "$SRC/test/words.txt") >/dev/null 2>&1; check rtpw_test_gcm $? 0
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
