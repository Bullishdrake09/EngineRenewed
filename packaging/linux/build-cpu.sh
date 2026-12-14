#!/usr/bin/env bash
# Run from the project tree under Linux x86_64. This builds the model reader
# and two CPU/OpenCL implementations. No model is needed for compilation.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $(uname -m) == x86_64 ]] || { echo "An x86-64 processor is required." >&2; exit 1; }
CXX=${CXX:-g++}
mkdir -p work/linuxcpu cpu/bin
build() {
    local output=$1
    shift
    "$CXX" -O3 -std=c++17 -fopenmp -ffp-contract=off "$@" -c cpu/main.cpp -o "work/linuxcpu/$output.o"
    "$CXX" "work/linuxcpu/$output.o" -static-libstdc++ -static-libgcc \
        -Wl,-Bstatic -lgomp -Wl,-Bdynamic -ldl -pthread -s -o "work/linuxcpu/$output"
    install -m 755 "work/linuxcpu/$output" "cpu/bin/$output"
}
build renewed
build renewed-fast -mavx2 -mfma -mf16c
sha256sum cpu/main.cpp cpu/*.hpp cpu/*.inc cpu/bin/renewed cpu/bin/renewed-fast > work/linuxcpu/build.sha256
echo "Linux build complete."