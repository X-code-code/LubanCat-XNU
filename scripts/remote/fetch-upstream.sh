#!/usr/bin/env bash
# 不更新现有仓库，不递归拉子模块。--check 不访问网络。
set -euo pipefail
umask 077
export GIT_TERMINAL_PROMPT=0
src=$(cd "$(dirname "$0")/../.." && pwd)
dest="${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}/third_party"
case ${1:---check} in
    --fetch) mkdir -p "$dest" ;;
    --check) ;;
    *) echo 'use --fetch or --check' >&2; exit 2 ;;
esac
while IFS=$'\t' read -r name repo sha; do
    [[ -z $name || $name == \#* ]] && continue
    [[ $name =~ ^[A-Za-z0-9_-]+$ && $repo =~ ^[A-Za-z0-9_-]+/[A-Za-z0-9_-]+$ && $sha =~ ^[0-9a-f]{40}$ ]]
    dir=$dest/$name
    url=https://github.com/$repo.git
    if [[ ! -e $dir && ${1:-} == --fetch ]]; then
        tmp=$(mktemp -d "$dest/.incoming-XXXXXXXX")
        git init -q "$tmp"
        git -C "$tmp" remote add origin "$url"
        git -C "$tmp" fetch --depth=1 --no-tags origin "$sha"
        git -C "$tmp" checkout -q --detach "$sha"
        mv -Tn "$tmp" "$dir"
    fi
    if [[ ! -d $dir/.git || $(git -C "$dir" remote get-url origin) != "$url" ||
          $(git -C "$dir" rev-parse HEAD) != "$sha" ]]; then
        echo "missing or mismatched: $name" >&2
        exit 1
    fi
    state=$(git -C "$dir" status --porcelain --untracked-files=all)
    [[ -z $state ]] || { echo "dirty: $name" >&2; exit 1; }
    printf '%s %s OK\n' "$name" "$sha"
done < "$src/manifests/upstream.tsv"
