#!/usr/bin/env bash
set -euo pipefail
uid=$(id -u)
[[ -z ${CAT_EXPECTED_HOST:-} || $(hostname -s) == "$CAT_EXPECTED_HOST" ]]
[[ -z ${CAT_EXPECTED_USER:-} || $(id -un) == "$CAT_EXPECTED_USER" ]]
[[ -z ${CAT_EXPECTED_UID:-} || $uid == "$CAT_EXPECTED_UID" ]]
[[ -z ${CAT_EXPECTED_GID:-} || $(id -g) == "$CAT_EXPECTED_GID" ]]
[[ -z ${CAT_EXPECTED_GROUP:-} || $(id -gn) == "$CAT_EXPECTED_GROUP" ]]
[[ -z ${CAT_EXPECTED_HOME:-} || $HOME == "$CAT_EXPECTED_HOME" ]]
base="/sys/fs/cgroup/user.slice/user-${uid}.slice"
grep -q "^0::/user.slice/user-${uid}.slice/" /proc/self/cgroup
check() {
    local key=$1 expected=${2:-} actual
    actual=$(cat "$base/$key")
    printf '%s = %s\n' "$key" "$actual"
    if [[ -n $expected && $actual != "$expected" ]]; then
        echo "unexpected $key (expected $expected)" >&2
        exit 1
    fi
}
check cpuset.cpus.effective "${CAT_CGROUP_CPUSET:-}"
check cpu.max "${CAT_CGROUP_CPU_MAX:-}"
check cpu.weight "${CAT_CGROUP_CPU_WEIGHT:-}"
check io.weight "${CAT_CGROUP_IO_WEIGHT:-}"
check memory.high "${CAT_CGROUP_MEM_HIGH:-}"
check memory.max "${CAT_CGROUP_MEM_MAX:-}"
check memory.swap.max "${CAT_CGROUP_SWAP_MAX:-}"
grep '^Cpus_allowed_list:' /proc/self/status
project="${CAT_ROOT:-$HOME/workspace/LubanCat-XNU}"
limit="${CAT_PROJECT_BYTES_LIMIT:-100000000000}"
bytes=$(du -sb "$project" | cut -f1)
echo "project bytes (apparent): $bytes"
(( bytes < limit ))
df -h "$project"
