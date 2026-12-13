#!/bin/sh
# Rebuild libnmea for QNX 8.0 (gcc_ntox86_64) from the top of the patched tree, with the SDP environment
# loaded (qnxsdp-env). The same build Landfall ran, without this machine's paths.
set -e
make 'CC=qcc -Vgcc_ntox86_64' 'CXX=q++ -Vgcc_ntox86_64_cxx' AR=ntox86_64-ar RANLIB=ntox86_64-ranlib OBJCOPY=ntox86_64-objcopy STRIP=ntox86_64-strip
qcc -Vgcc_ntox86_64 -Ibuild -Lbuild tests/unit-tests/test_lib.c -lnmea -o utests
qcc -Vgcc_ntox86_64 -Ibuild -Lbuild src/parsers/parse.c tests/unit-tests/test_parse.c -o utests-parse
qcc -Vgcc_ntox86_64 -Ibuild -Lbuild src/nmea/parser.c tests/unit-tests/test_nmea_helpers.c -o utests-nmea
