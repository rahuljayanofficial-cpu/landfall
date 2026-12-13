#!/bin/sh
# Run libnmea's own tests on a QNX 8.0 target, as Landfall froze them (without Landfall's timer).
# Usage: sh run-tests-qnx.sh [folder]   the built tree on the target (default: .)
TOP=$(cd "${1:-.}" && pwd); SRC="$TOP/src"; BUILD="$TOP/build"; passed=0; failed=0
check() { if { [ "$3" = 1 ] && [ "$2" -ne 0 ]; } || { [ "$3" = 0 ] && [ "$2" -eq 0 ]; }; then
  passed=$((passed + 1)); echo "pass  $1"; else failed=$((failed + 1)); echo "FAIL  $1 (exit $2)"; fi; }
(cd "$TOP" && env LIBRARY_PATH=build C_INCLUDE_PATH=build LD_LIBRARY_PATH=build NMEA_PARSER_PATH=build/nmea/ sh -c ./utests) >/dev/null 2>&1; check utests $? 0
(cd "$TOP" && env LIBRARY_PATH=build C_INCLUDE_PATH=build LD_LIBRARY_PATH=build NMEA_PARSER_PATH=build/nmea/ sh -c ./utests-parse) >/dev/null 2>&1; check utests-parse $? 0
(cd "$TOP" && env LIBRARY_PATH=build C_INCLUDE_PATH=build LD_LIBRARY_PATH=build NMEA_PARSER_PATH=build/nmea/ sh -c ./utests-nmea) >/dev/null 2>&1; check utests-nmea $? 0
echo "$passed passed, $failed failed"
[ "$failed" -eq 0 ]
