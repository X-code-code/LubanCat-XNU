"""Resolve upstream's Orange Pi 5 configuration in a disposable tree, offline."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

deps = Path(os.environ["CAT_ROOT"]) / "third_party"
out = Path(os.environ["OUT"])
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_TERMINAL_PROMPT="0",
           GIT_ALLOW_PROTOCOL="file")


def stage(name, destination):
    shutil.copytree(deps / name, destination, dirs_exist_ok=True, symlinks=True,
                    ignore=shutil.ignore_patterns(".git", "__pycache__", "out", ".env", "local.toml"))


def revision(name):
    return subprocess.check_output(["git", "-C", deps / name, "rev-parse", "HEAD"], text=True).strip()


with tempfile.TemporaryDirectory(prefix="resolve-", dir=out) as tmp:
    base = Path(tmp)
    main = base / "UniXNU"
    device = base / "UniXNU-orangepi5"
    stage(main.name, main)
    stage(device.name, device)
    stage("UniXNU-rk3588-common", base / "UniXNU-rk3588-common")
    shutil.copyfile(device / "local.toml.example", device / "local.toml")
    with (device / "feeds.toml").open("rb") as f:
        if tomllib.load(f)["source"][0]["commit"] != revision("UniXNU-rk3588-common"):
            raise SystemExit("SoC feed mismatch")
    with (device / "board.toml").open("rb") as f:
        components = tomllib.load(f)["components"]["include"]
    for name in components + ["Mali"]:
        parent = device if name == "Mali" else main
        kind = "package" if name == "Mali" else ("kits" if name == "XnuPrelink" else "drivers")
        path = f"{kind}/{name}"
        expected = subprocess.check_output(["git", "-C", deps / parent.name, "rev-parse",
                                            f"HEAD:{path}"], text=True).strip()
        if expected != revision(name):
            raise SystemExit(f"gitlink mismatch: {path}")
        stage(name, parent / path)
    cli = [sys.executable, str(main / "unixnu")]
    subprocess.run(cli + ["defconfig", "orangepi5_defconfig", "-D", device],
                   cwd=main, env=env, check=True)
    state = json.loads(subprocess.check_output(cli + ["status", "--json"], cwd=main, env=env))
    profile = state["board"]
    result = dict(board=state["name"], configured=state["configured"], arch=profile["arch"],
                  os=profile["os"]["name"], xnu=profile["os"]["xnu_revision"],
                  components=components, patch_count=len(state["patch_order"]))
    if (not result["configured"] or result["board"] != "orangepi5"
            or result["arch"] != {"name": "arm64", "page_size": 4096}
            or result["os"] != "ipados-17.7.11-21H461"
            or result["xnu"] != revision("xnu-ipados") or result["patch_count"] != 78):
        raise SystemExit(f"unexpected reference profile: {result}")
    (out / "profile.json").write_text(json.dumps(result, indent=2) + "\n")
    print("PASS UniXNU profile", result)
