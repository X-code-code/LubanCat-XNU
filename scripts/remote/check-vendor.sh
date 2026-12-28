#!/usr/bin/env bash
set -euo pipefail
dir=${CAT_ROOT:?}/research/lubancat-dts
while IFS=$'\t' read -r name blob; do
    [[ -z $name || $name = \#* ]] && continue
    [[ $(git hash-object "$dir/$name") == "$blob" ]] || { echo "DTS mismatch: $name" >&2; exit 1; }
    echo "PASS vendor DTS $name"
done < manifests/lubancat-dts.tsv
