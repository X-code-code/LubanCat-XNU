#!/usr/bin/env bash
set -euo pipefail
deps="${CAT_ROOT:?}/third_party"
mkdir -p "${OUT:?}/models"
for pair in Rk3588Emmc:emmc UniXNU-orangepi5/package/Rk3588Nvme:nvme; do
    dir=$deps/${pair%:*}
    prefix=${pair#*:}
    tests=("test-$prefix-host" test-root-manifest)
    if [[ $prefix == nvme ]]; then tests+=(test-pcie-windows); fi
    for test in "${tests[@]}"; do
        binary="$OUT/models/$prefix-$test"
        g++ -std=c++17 -Wall -Wextra -Werror -O1 -I "$dir" "$dir/tests/$test.cpp" -o "$binary"
        "$binary"
        echo "PASS $prefix/$test"
    done
done
