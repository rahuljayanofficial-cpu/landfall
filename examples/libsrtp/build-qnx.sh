#!/bin/sh
# Rebuild libsrtp for QNX 8.0 (gcc_ntox86_64) from the top of the patched tree, with the SDP environment
# loaded (qnxsdp-env). The same build Landfall ran, without this machine's paths.
set -e
PORT=${PORT:-$(cd "$(dirname "$0")" && pwd)}
cmake -S . -B build -G 'Unix Makefiles' -DCMAKE_TOOLCHAIN_FILE="$PORT/qnx-toolchain.cmake" -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 2
