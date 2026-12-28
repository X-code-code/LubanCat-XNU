#!/usr/bin/env python3
"""离线验证 board/lubancat4 配置、设备树拓扑与 UniXNU 解析兼容性。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

BOARD_DIR = Path(__file__).resolve().parents[1]
ROOT = BOARD_DIR.parents[1]


def check_toml():
    with (BOARD_DIR / "board.toml").open("rb") as f:
        board = tomllib.load(f)
    assert board["schema_version"] == 2, "schema_version must be 2"
    assert board["board"]["example"] is True, "unverified draft must keep example = true"
    assert board["board"]["name"] == "lubancat4"
    assert board["board"]["soc"] == "RK3588"
    assert board["board"]["os_profile"] == "ipados-17.7.11-21H461"
    assert "userdata" not in board, "must not invent userdata LBAs before hardware read"
    assert board["payload"]["dram_size"] == "0x0", "must keep dram_size unknown (0x0) until MEMMAP read"
    with (BOARD_DIR / "feeds.toml").open("rb") as f:
        feeds = tomllib.load(f)
    assert feeds["source"][0]["name"] == "rk3588"
    with (BOARD_DIR / "porting.toml").open("rb") as f:
        porting = tomllib.load(f)
    assert porting["board"]["hardware_verified"] is False
    print("PASS board/lubancat4 TOML invariants")
    return board, feeds


def check_dts(deps: Path, out: Path):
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
        check_dts(deps, out)
        check_unixnu_resolve(deps, out, board, feeds)


if __name__ == "__main__":
    main()
