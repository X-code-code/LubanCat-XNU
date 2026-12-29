#!/usr/bin/env bash
# 只读核对当前账号、cgroup v2 资源限制与项目磁盘预算；任何不匹配都必须以非零退出码传播。
set -euo pipefail
uid=$(id -u)
host=$(hostname -s)
user=$(id -un)
gid=$(id -g)
group=$(id -gn)

[[ -z ${CAT_EXPECTED_HOST:-} || $host == "$CAT_EXPECTED_HOST" ]] || { echo "unexpected host: actual '$host' expected '$CAT_EXPECTED_HOST'" >&2; exit 1; }
[[ -z ${CAT_EXPECTED_USER:-} || $user == "$CAT_EXPECTED_USER" ]] || { echo "unexpected user: actual '$user' expected '$CAT_EXPECTED_USER'" >&2; exit 1; }
[[ -z ${CAT_EXPECTED_UID:-} || $uid == "$CAT_EXPECTED_UID" ]] || { echo "unexpected uid: actual '$uid' expected '$CAT_EXPECTED_UID'" >&2; exit 1; }
[[ -z ${CAT_EXPECTED_GID:-} || $gid == "$CAT_EXPECTED_GID" ]] || { echo "unexpected gid: actual '$gid' expected '$CAT_EXPECTED_GID'" >&2; exit 1; }
[[ -z ${CAT_EXPECTED_GROUP:-} || $group == "$CAT_EXPECTED_GROUP" ]] || { echo "unexpected group: actual '$group' expected '$CAT_EXPECTED_GROUP'" >&2; exit 1; }
[[ -z ${CAT_EXPECTED_HOME:-} || $HOME == "$CAT_EXPECTED_HOME" ]] || { echo "unexpected HOME: actual '$HOME' expected '$CAT_EXPECTED_HOME'" >&2; exit 1; }
printf 'host = %s\nuser = %s (%s:%s/%s)\n' "$host" "$user" "$uid" "$gid" "$group"

cgroup_path=$(awk -F: '$1 == 0 { print $3 }' /proc/self/cgroup)
if [[ ! $cgroup_path =~ ^/user\.slice/user-${uid}\.slice(/|$) ]]; then
    echo "unexpected cgroup path for uid $uid: '$cgroup_path'" >&2
    exit 1
fi
base="/sys/fs/cgroup/user.slice/user-${uid}.slice"
[[ -d $base ]] || { echo "missing cgroup directory: $base" >&2; exit 1; }
check() {
    local key=$1 expected=${2:-} actual
    [[ -r $base/$key ]] || { echo "unreadable cgroup file: $base/$key" >&2; exit 1; }
    actual=$(<"$base/$key")
    printf '%s = %s\n' "$key" "$actual"
    if [[ -n $expected && $actual != "$expected" ]]; then
        echo "unexpected $key: actual '$actual' expected '$expected'" >&2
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
if [[ ! $limit =~ ^[0-9]+$ ]] || (( 10#$limit <= 0 )); then
    echo "CAT_PROJECT_BYTES_LIMIT must be a positive decimal byte count: '$limit'" >&2
    exit 2
fi
[[ -d $project ]] || { echo "missing project directory: $project" >&2; exit 1; }
bytes=$(du -sb "$project" | cut -f1)
if [[ ! $bytes =~ ^[0-9]+$ ]]; then
    echo "cannot determine project size for: $project" >&2
    exit 1
fi
echo "project bytes (apparent): $bytes"
echo "project bytes limit: $limit"
if (( 10#$bytes >= 10#$limit )); then
    echo "project exceeds disk budget: $bytes >= $limit" >&2
    exit 1
fi
df -h "$project"
echo 'PASS resource checks'
