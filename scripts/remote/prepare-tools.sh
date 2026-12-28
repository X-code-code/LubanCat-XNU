#!/usr/bin/env bash
# Only extract verified packages under the project directory. No package hooks or sudo.
set -euo pipefail
umask 077
root=${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}
sums=$(cd "$(dirname "$0")/../../manifests" && pwd)/ubuntu-noble.sha256
cd "$root/toolchain/packages"
sha256sum -c "$sums"
case ${1:---check} in
    --check) exit 0 ;;
    --extract) ;;
    *) echo 'use --check or --extract' >&2; exit 2 ;;
esac
target=$root/toolchain/local
[[ ! -e $target && ! -L $target ]] || { echo "existing: $target" >&2; exit 1; }
tmp=$(mktemp -d "$root/toolchain/.prepare-XXXXXXXX")
while read -r sum pkg; do
    dpkg-deb -x "$pkg" "$tmp"
done < "$sums"
ln -s aarch64-linux-gnu-gcc-13 "$tmp/usr/bin/aarch64-linux-gnu-gcc"
mv -Tn "$tmp" "$target"
[[ ! -d $tmp ]]
