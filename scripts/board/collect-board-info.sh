#!/usr/bin/env bash
# Read only. Output goes to stdout. Never dump the entire DT, kernel command line,
# environment, machine-id, raw device nodes, MAC addresses, CID, serials or UUIDs.
set -euo pipefail
export LC_ALL=C
root=
if [[ $# == 2 && $1 == --fixture && -d $2 ]]; then
    root=$(realpath "$2")
    [[ $root != / ]] || exit 2
    echo 'FIXTURE DATA'
elif (( $# )); then
    echo 'usage: collect-board-info.sh [--fixture DIR]' >&2; exit 2
fi
dt="$root/sys/firmware/devicetree/base"
[[ -d $dt ]] || dt="$root/proc/device-tree"
[[ -r $dt/compatible ]] || { echo 'No readable live device tree' >&2; exit 1; }
compat=$(tr '\000' '\n' < "$dt/compatible")
if ! grep -Eiq 'lubancat-?4(-v1)?$' <<< "$compat"; then
    echo 'Unrecognized LubanCat-4 compatible. Check board model first.' >&2
    exit 1
fi
show() {
    if [[ -r $2 ]]; then
        printf '%s=' "$1"
        tr '\000\n' '  ' < "$2"
        printf '\n'
    fi
}
shopt -s nullglob
show model "$dt/model"
show compatible "$dt/compatible"
show console "$dt/chosen/stdout-path"
if [[ -z $root ]]; then
    uname -rm
    echo "linux_page_bytes=$(getconf PAGESIZE)"
    if command -v lsblk >/dev/null; then
        lsblk -b -o NAME,TYPE,SIZE,LOG-SEC,PHY-SEC,RO,TRAN,FSTYPE
    fi
fi
if [[ -r $root/proc/meminfo ]]; then awk '/^MemTotal:/{print}' "$root/proc/meminfo"; fi
if [[ -r $root/proc/cpuinfo ]]; then
    awk '/^(processor|Features|CPU implementer|CPU part|CPU revision)[[:space:]]*:/{print}' "$root/proc/cpuinfo"
fi
for cpu in "$root"/sys/devices/system/cpu/cpu[0-9]*; do
    for reg in midr_el1 id_aa64isar1_el1 id_aa64isar2_el1 id_aa64mmfr0_el1 id_aa64pfr1_el1; do
        show "${cpu##*/}/$reg" "$cpu/regs/identification/$reg"
    done
done
for d in "$root"/sys/block/mmcblk*; do
    name=${d##*/}
    [[ $name =~ ^mmcblk[0-9]+$ ]] || continue
    for key in device/type device/name queue/logical_block_size queue/physical_block_size ro removable; do
        show "$name/$key" "$d/$key"
    done
    # Linux sysfs block/size is always in 512-byte units.
    if [[ -r $d/size ]]; then
        sectors=$(<"$d/size")
        [[ $sectors =~ ^[0-9]+$ ]] || exit 1
        printf '%s/bytes=%d\n' "$name" "$((10#$sectors * 512))"
    fi
done
# The vendor V1 tree uses /memory without a unit address. The legacy GPU
# node and the active Panthor node may coexist at the same physical base.
for node in "$dt"/{mmc@*,serial@*,fiq-debugger,interrupt-controller@*,hdmi@*,dsi@*,usb@*,gpu@*,gpu-panthor@*,vop@*,memory,memory@*,firmware/optee,reserved-memory/*}; do
    [[ -d $node ]] || continue
    show "${node##*/}/compatible" "$node/compatible"
    show "${node##*/}/status" "$node/status"
    if [[ ${node##*/} == fiq-debugger ]]; then
        for key in rockchip,serial-id rockchip,baudrate; do
            if [[ -r $node/$key ]]; then
                printf 'fiq-debugger/%s_be=' "$key"
                od -An -v -tx1 "$node/$key" | tr -d ' \n'
                echo
            fi
        done
    fi
    if [[ -r $node/reg ]]; then
        printf '%s/reg_be=' "${node##*/}"
        od -An -v -tx1 "$node/reg" | tr -d ' \n'
        echo
    fi
done
for path in "$root"/sys/bus/usb/devices/*; do
    [[ -r $path/idVendor && -r $path/idProduct ]] || continue
    printf 'usb %s %s:%s\n' "${path##*/}" "$(<"$path/idVendor")" "$(<"$path/idProduct")"
done
for net in "$root"/sys/class/net/*; do
    if [[ -L $net/device/driver ]]; then
        printf 'network_driver=%s\n' "$(basename "$(readlink "$net/device/driver")")"
    fi
done
for panel in "$root"/sys/class/drm/card*-*; do
    show "${panel##*/}/status" "$panel/status"
    show "${panel##*/}/modes" "$panel/modes"
done
