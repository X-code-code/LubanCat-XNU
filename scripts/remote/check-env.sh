#!/usr/bin/env bash
set -eu
id
uname -smr
for v in MAKEFLAGS CMAKE_BUILD_PARALLEL_LEVEL OMP_NUM_THREADS OPENBLAS_NUM_THREADS MKL_NUM_THREADS CUDA_VISIBLE_DEVICES WORKSPACE; do
    printf '%s=%s\n' "$v" "${!v-<unset>}"
done
for tool in git make gcc g++ clang ld.lld ld64.lld lld-link python3 cmake ninja nasm aarch64-linux-gnu-gcc cargo xcrun; do
    if command -v "$tool" >/dev/null; then
        "$tool" --version 2>&1 | head -1
    else
        echo "$tool missing"
    fi
done
if command -v iasl >/dev/null; then iasl -v | head -3; else echo 'iasl missing'; fi
if command -v dtc >/dev/null; then dtc -v; else echo 'dtc missing'; fi
