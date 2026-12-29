#!/usr/bin/env python3
"""离线验证 board/lubancat4 配置、设备树拓扑与 UniXNU 解析兼容性。"""
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib

BOARD_DIR = Path(__file__).resolve().parents[1]


def check_console_args(args):
    # DEVELOPMENT 的 kprintf 与普通串口控制台分别受 DB_KPRT 和 SERIALMODE_OUTPUT 控制。
    for name, bit in (("debug", 0x8), ("serial", 0x1)):
        values = [arg.split("=", 1)[1] for arg in args if arg.startswith(name + "=")]
        if len(values) != 1 or (int(values[0], 0) & bit) == 0:
            raise ValueError(f"expected one {name}= value with bit {bit:#x} set")
    if args.count("-enable_kprintf_spam") != 1:
        raise ValueError("DEVELOPMENT needs -enable_kprintf_spam for early kprintf")


def read_adt(blob):
    """独立回读 UniXNU 生成的二进制 ADT。"""
    nodes = {}

    def read_node(pos, parent):
        count, children = struct.unpack_from("<II", blob, pos)
        pos += 8
        props = {}
        for _ in range(count):
            raw, size = struct.unpack_from("<32sI", blob, pos)
            pos += 36
            key = raw.rstrip(b"\0").decode()
            if key in props or pos + size > len(blob):
                raise ValueError(f"invalid ADT property {key}")
            props[key] = blob[pos:pos + size]
            pos += (size + 3) & ~3
        path = parent + "/" + props["name"].rstrip(b"\0").decode()
        if path in nodes:
            raise ValueError(f"duplicate ADT node {path}")
        nodes[path] = props
        for _ in range(children):
            pos = read_node(pos, path)
        return pos

    if read_node(0, "") != len(blob):
        raise ValueError("inconsistent ADT length")
    return nodes


def check_uart_adt(blob):
    """按 XNU 看到的字节序和默认值复算 UART2。"""
    nodes = read_adt(blob)
    arm = "/device-tree/arm-io"
    child, base, span = struct.unpack("<QQQ", nodes[arm]["ranges"])
    uart = nodes[arm + "/uart16550"]
    offset, size = struct.unpack("<QQ", uart["reg"])
    if child or not base or offset + size > span or (base + offset, size) != (0xFEB50000, 0x100):
        raise ValueError("UART2 address or arm-io window mismatch")
    # 补丁 59 的 pe_serial.c 在 ADT 不带这两个可选字段时使用 2 和 4。
    for prop, expected in (("reg-shift", 2), ("reg-io-width", 4)):
        if prop in uart and uart[prop] != struct.pack("<I", expected):
            raise ValueError(f"unexpected UART2 {prop}")
    print(f"PASS ADT UART2 {base:#x} + {offset:#x} = {base + offset:#x}, size={size:#x}")


def check_toml():
    with (BOARD_DIR / "board.toml").open("rb") as f:
        board = tomllib.load(f)
    assert board["schema_version"] == 2, "schema_version must be 2"
    assert board["board"]["example"] is True, "unverified draft must keep example = true"
    assert board["board"]["name"] == "lubancat4"
    assert board["board"]["soc"] == "RK3588"
    assert board["board"]["os_profile"] == "ipados-17.7.11-21H461"
    assert "userdata" not in board, "must not overlap the installed Ubuntu partitions"
    assert board["payload"]["dram_size"] == "0x0", "must keep dram_size unknown (0x0) until MEMMAP read"
    check_console_args(board["payload"]["kernel_args"])
    with (BOARD_DIR / "feeds.toml").open("rb") as f:
        feeds = tomllib.load(f)
    assert feeds["source"][0]["name"] == "rk3588"
    with (BOARD_DIR / "porting.toml").open("rb") as f:
        porting = tomllib.load(f)
    assert porting["board"]["hardware_verified"] is False
    print("PASS board/lubancat4 TOML invariants")
    return board, feeds


def check_dts(deps: Path, out: Path, board: dict):
    dtb = out / "lubancat4.dtb"
    inc = deps / "UniXNU-rk3588-common" / "dts"
    subprocess.run(
        ["dtc", "-I", "dts", "-O", "dtb", "-i", str(inc), "-o", str(dtb), str(BOARD_DIR / "dts/lubancat4.dts")],
        check=True,
    )

    def fdtget(*args):
        return subprocess.check_output(["fdtget", str(dtb), *args], text=True).strip()

    assert fdtget("/soc/serial@feb50000", "status") == "okay"
    assert fdtget("/soc/serial@feb50000", "unixnu,adt-name") == "uart16550"
    assert fdtget("-t", "u", "/soc/serial@feb50000", "reg-shift") == "2"
    assert fdtget("-t", "u", "/soc/serial@feb50000", "reg-io-width") == "4"
    assert fdtget("/soc/interrupt-controller@fe600000", "compatible") == "arm,gic-v3"
    assert fdtget("/soc/interrupt-controller@fe600000", "unixnu,adt-name") == "intc"
    assert fdtget("/psci", "compatible") == "arm,psci-1.0"
    assert fdtget("/psci", "method") == "smc"
    assert fdtget("/soc/mmc@fe2e0000", "status") == "okay"
    assert fdtget("/soc/mmc@fe2e0000", "unixnu,adt-name") == "emmc"
    assert fdtget("/soc/gpu@fb000000", "status") == "disabled"
    assert fdtget("/soc/mmc@fe2c0000", "status") == "disabled"
    assert fdtget("/soc/vop@fdd90000", "status") == "disabled"
    assert fdtget("/soc/hdmi@fde80000", "status") == "disabled"
    assert fdtget("-t", "x", "/memory@0", "reg") == "0 0 0 0"
    cpus = subprocess.check_output(["fdtget", "-l", str(dtb), "/cpus"], text=True).split()
    assert cpus[:4] == ["cpu@400", "cpu@500", "cpu@600", "cpu@700"], f"unexpected big core order: {cpus}"
    assert cpus[4:8] == ["cpu@0", "cpu@100", "cpu@200", "cpu@300"], f"unexpected little core order: {cpus}"
    print("PASS board/lubancat4 DTS compile & topology checks (non-bootable draft)")
    # 直接调用锁定版本的编码器。零长度 DRAM 保持原样，ADT 不落盘，不构造启动载荷。
    sys.path.insert(0, str(deps / "UniXNU/scripts"))
    try:
        from unixnu.devicetree import generate
        check_uart_adt(generate(dtb, board))
    finally:
        sys.path.pop(0)


def stage(src: Path, dst: Path):
    shutil.copytree(
        src, dst, dirs_exist_ok=True, symlinks=True,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "out", ".env", "local.toml"),
    )


def check_unixnu_resolve(deps: Path, out: Path, board: dict, feeds: dict):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file")
    main = out / "UniXNU"
    dev = out / "UniXNU-lubancat4"
    stage(deps / "UniXNU", main)
    stage(BOARD_DIR, dev)
    stage(deps / "UniXNU-rk3588-common", out / "UniXNU-rk3588-common")
    shutil.copyfile(dev / "local.toml.example", dev / "local.toml")
    rev = subprocess.check_output(["git", "-C", deps / "UniXNU-rk3588-common", "rev-parse", "HEAD"], text=True).strip()
    assert feeds["source"][0]["commit"] == rev, f"feeds commit mismatch: {rev}"
    # 对照组件目录 gitlink，不修改原 UniXNU 仓库
    for name in board["components"]["include"]:
        kind = "kits" if name == "XnuPrelink" else "drivers"
        stage(deps / name, main / kind / name)
    cli = [sys.executable, str(main / "unixnu")]
    res = subprocess.run(cli + ["defconfig", "lubancat4_defconfig", "-D", str(dev)], cwd=main, env=env, text=True, capture_output=True)
    if res.returncode != 0:
        print("UniXNU defconfig stderr:", res.stderr.strip())
        print("UniXNU defconfig stdout:", res.stdout.strip())
        raise SystemExit(res.returncode)
    status_out = subprocess.check_output(cli + ["status", "--json"], cwd=main, env=env, text=True)
    state = json.loads(status_out)
    assert state["name"] == "lubancat4"
    assert state["configured"] is True
    assert state["board"]["arch"] == {"name": "arm64", "page_size": 4096}
    assert state["board"]["os"]["name"] == "ipados-17.7.11-21H461"
    assert state["board"]["os"]["xnu_revision"] == "d8b80295118ef25ac3a784134bcf95cd8e88109f"
    assert len(state["patch_order"]) == 71, "review patch manifest on series change"
    summary = {
        "board": state["name"],
        "example": state.get("example"),
        "configured": state["configured"],
        "arch": state["board"]["arch"],
        "os": state["board"]["os"]["name"],
        "xnu": state["board"]["os"]["xnu_revision"],
        "patch_count": len(state["patch_order"]),
    }
    print("PASS UniXNU lubancat4 resolve:", json.dumps(summary, ensure_ascii=False))
    if os.environ.get("OUT"):
        (Path(os.environ["OUT"]) / "lubancat4-profile.json").write_text(json.dumps(summary, indent=2) + "\n")


def main():
    board, feeds = check_toml()
    cat_root = os.environ.get("CAT_ROOT")
    if not cat_root:
        print("SKIP DTS/UniXNU resolve (CAT_ROOT not set)")
        return
    deps = Path(cat_root) / "third_party"
    with tempfile.TemporaryDirectory(prefix="lbc4-check-") as tmp:
        out = Path(tmp)
        check_dts(deps, out, board)
        check_unixnu_resolve(deps, out, board, feeds)


if __name__ == "__main__":
    main()
