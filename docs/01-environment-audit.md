# 01 环境审计与资源基线

本文记录 Catintosh 项目截至 2026-12-28 的本地工作区、远程构建主机、资源隔离配置、项目内工具链及上游依赖审计结果。所有数据均标注证据等级与核对来源。

## 1. Windows 本地主工作区

- 【主机验证】主工作区路径为 `<LOCAL_ROOT>`，唯一主分支为 `main`，工作区干净。
- 【主机验证】远端 Git origin 配置为 `https://github.com/X-code-code/LubanCat-XNU.git`（推送前已完成内网地址、主机名、账号与绝对路径脱敏）。
- 【主机验证】本机环境为 Windows PowerShell 5.1；检视 `PATH` 与常见安装目录未发现 PowerShell 7（`pwsh.exe`）。因此现有 `scripts/local/*.ps1`（头部声明 `#requires -Version 7.0`）在当前默认 PowerShell 5.1 会话中无法直接执行，需使用 OpenSSH 客户端（`ssh <SSH_ALIAS>` / `scp`）或安装 PowerShell 7 后再调用现有脚本。
- 【主机验证】本机 OpenSSH 免密登录已可用：配置的 SSH 别名 `<SSH_ALIAS>` 使用 Ed25519 公钥认证，无需交互密码，未改动 SSH 配置。

## 2. 远程 Ubuntu 工作站身份与资源隔离

以下数据通过 `ssh <SSH_ALIAS>` 执行 `scripts/remote/check-resources.sh` 及系统查询实测获取（2026-12-28）。

- 【主机验证】主机 `<REMOTE_HOST>`，专用账号 `<REMOTE_USER>`（UID `<UID>`，主组 `<GROUP>`/GID `<GID>`），内核 `Linux 7.0.0-31-generic x86_64`，发行版 `Ubuntu 24.04.5 LTS (Noble Numbat)`。
- 【主机验证】Cgroup v2 会话位于 `/user.slice/user-<UID>.slice/session-*.scope`，实测限制如下：

| Cgroup / 资源项 | 实测值 | 约定要求 | 状态 |
| --- | --- | --- | --- |
| `cpuset.cpus.effective` | `24-31` | CPU 24–31 | 一致 |
| `Cpus_allowed_list` | `24-31` | CPU 24–31 | 一致 |
| `cpu.max` | `800000 100000` | 800%（8 核配额） | 一致 |
| `cpu.weight` | `50` | 50 | 一致 |
| `io.weight` | `default 50` | 50 | 一致 |
| `memory.high` | `12884901888`（12 GiB） | 12 GiB | 一致 |
| `memory.max` | `17179869184`（16 GiB） | 16 GiB | 一致 |
| `memory.swap.max` | `2147483648`（2 GiB） | 2 GiB | 一致 |
| 磁盘预算与剩余 | 项目 `2,898,714,661` B（约 2.70 GiB，含 EDK2 源码/构建与项目内工具链），根分区 `/dev/nvme0n1p2` 可用 `466G` / `915G` | 项目 <= 100 GB | 合规 |

- 【主机验证】非交互 SSH 默认不加载用户预设环境变量，所有构建脚本必须显式设置：
  `CUDA_VISIBLE_DEVICES=""`、`MAKEFLAGS=-j6`、`CMAKE_BUILD_PARALLEL_LEVEL=6`、`OMP_NUM_THREADS=4`、`OPENBLAS_NUM_THREADS=4`、`MKL_NUM_THREADS=4`、`WORKSPACE="$HOME/workspace"`，并将项目内 `toolchain/local/usr/lib/llvm-18/bin` 与 `toolchain/local/usr/bin` 置于 `PATH` 前部，以及将 `toolchain/local/usr/lib/x86_64-linux-gnu` 置于 `LD_LIBRARY_PATH`（`fdtget` 等工具依赖项目内 `libfdt.so.1`）。
- 【主机验证】未申请或使用 `sudo`、未调用 GPU、未修改全局系统配置。

## 3. 工具链与宿主依赖审计

### 3.1 系统与项目内已就绪工具

来源：`check.log`（运行编号 `3b3f90f2df2040778f21b07d2337e14c`）及 2026-12-28 实时探测。

- 【主机验证】系统已安装：`git 2.43.0`、`GNU Make 4.3`、`gcc/g++ 13.3.0`、`cmake 3.28.3`、`python3 3.12.3`（含 `venv`、`tomllib`、`ssl`、`sqlite3`、`ctypes`、`zlib`、`lzma`）、`curl`、`tar`、`xz`、`zstd`、`flex`、`bison`、`m4`、`autoconf`、`automake`、`pkg-config`、`uuidgen`、`patch`。
- 【主机验证】项目内 `toolchain/local/` 已解包并按 `manifests/ubuntu-noble.sha256` 校验 12 个 Ubuntu 24.04 `.deb` 包：
  - `acpica-tools`（`iasl 20230628`）
  - `binutils-aarch64-linux-gnu 2.42`
  - `gcc-13-aarch64-linux-gnu 13.3.0` / `cpp-13-aarch64-linux-gnu` / `libgcc-13-dev-arm64-cross`
  - `clang-18` / `lld-18` / `libclang-common-18-dev`（`18.1.3`）
  - `device-tree-compiler 1.7.0`（`dtc`、`fdtget`）与 `libfdt1`
  - `nasm 2.16.01`
  - `ninja-build 1.11.1`
- 【主机验证】运行时动态库已存在于系统：`libuuid.so.1`、`libbsd.so.0`、`libffi.so.8`、`libclang-18.so.18`、`libclang-cpp.so.18.1`、`libz.so.1`、`libssl.so.3`、`libcrypto.so.3`、`libncurses.so.6`。

### 3.2 缺失项与项目内免 sudo 补齐情况

| 依赖项 | 缺失原因 | 用途 | 处置状态 |
| --- | --- | --- | --- |
| `uuid-dev`（`uuid/uuid.h`、`libuuid.so`） | 系统仅有运行库 `libuuid.so.1` | EDK2 BaseTools、cctools-port | 【主机验证】已通过 `apt-get download` 下载至 `toolchain/packages-extra/` 并解包到 `toolchain/local-extra/` |
| `python3-pyelftools` | 系统未安装 | EDK2 `extractbl31.py` 等 ELF 工具（注意 `lbc-4` CI 声明安装） | 【主机验证】已下载并解包到 `toolchain/local-extra/`，导入版本 `0.30` |
| `pip` / `ensurepip` | 系统未安装 `python3-pip`/`python3-venv` 完整包 | Python 虚拟环境 | 【主机验证】仍缺失；可用 `apt-get download` + `dpkg-deb -x` 替代 |
| `libbsd-dev` / `libmd-dev` | 系统仅有 `libbsd.so.0` | `UniXNU` XNU `SETUP` 宿主工具与 `libclang` 探针 | 【主机验证】已解包至 `toolchain/local-extra/`，通过 C 链接运行探针 |
| `llvm-18` / `llvm-18-dev` / `libclang-18-dev` | 系统仅有运行库 | 编译 `iig-port` 与 `llvm-config` | 【主机验证】已从清华源下载并解包至 `toolchain/local-extra/`（约 612 MB） |
| `tcsh` / `unifdef` / `mtools` / `gperf` / `libtool` / `libffi-dev` | 系统未安装 | XNU 构建与 FAT 负载卷 | 【主机验证】已解包至 `toolchain/local-extra/` 并记录于 `manifests/ubuntu-noble-extra.sha256` |
| `rustc` / `cargo` | 系统未安装 | `MaliMetal` GPU 桥接库（Rust 1.98.0 + `rust-src`） | 【主机验证】确认缺失；仅后续 GPU 阶段需要 |
| `lzfse`、`iig-port`、`libdispatch`、`cctools-port`、`mig`、垫片 | 非发行版软件包 | XNU Linux 工具链 | 【主机验证】已在无 `sudo` 前缀 `toolchain/unixnu-linux/` 构建并冒烟通过 |
| 定制 `clang`（含 `__builtin_xnu_type_*`） | 需从 `llvm-project` 打补丁编译 | XNU `kalloc_type` 签名编译 | 【当前受阻】受直连 GitHub 速率制约暂未拉取源码，详见 [12-xnu-linux-toolchain.md](12-xnu-linux-toolchain.md) |

## 4. 上游依赖与中断任务核查

- 【主机验证】`manifests/upstream.tsv` 锁定的 18 个 Git 仓库与 `manifests/lubancat-dts.tsv` 锁定的 4 个野火官方设备树文件（commit `d841bee35630aca69cdc4d71089c82761bfeb023`）在 2026-12-28 全部通过 `--check` 校验，工作区干净。
- 【主机验证】上次暂停的 `third_party/xnu-ipados` 检出完整无锁文件（`.git/*.lock` 为空），HEAD 固定在 `d8b80295118ef25ac3a784134bcf95cd8e88109f`，`git status -s` 为 0 行，`sparse-checkout list` 为：
  `/README*`、`/osfmk/arm64/`、`/osfmk/mach/arm/`、`/pexpert/arm/`、`/pexpert/arm64/`、`/config/`。
  未对 `xnu-ipados` 执行重置或删除操作。
- 【主机验证】新克隆 `third_party/edk2-rk3588-lubancat4`（HEAD `189a9d32a2e29d39d939eaa5d3ebc01200ca7453`，`--depth=50 --no-recurse-submodules`），专项研究见 [10-lubancat-edk2-research.md](10-lubancat-edk2-research.md)。
- 【主机验证】在 `<REMOTE_HOST>` 主机直接访问 `github.com` 存在带宽波动或慢速限制（实测 `codeload.github.com` 约 `30–83 KB/s`），清华镜像源下载 Ubuntu `.deb` 达 `5–6 MB/s`；EDK2 `DEBUG` 固件已通过并行快照下载完成编译，详见 [11-edk2-build.md](11-edk2-build.md)。

## 5. 上次验证基线

- 【主机验证】构建编号 `3b3f90f2df2040778f21b07d2337e14c`（源码提交 `265f896a0244f4a1c532d96deeb787cb97a1f186`）日志 `output/265f896a0244f4a1c532d96deeb787cb97a1f186/3b3f90f2df2040778f21b07d2337e14c/check.log` 确认：
  - Python 自动化测试 5 项通过；
  - `Rk3588Emmc` 主机模型测试 2 项通过；
  - `Rk3588Nvme` 主机模型测试 3 项通过；
  - `UniXNU` Orange Pi 5 配置解析通过（`arm64` / `4096` / `ipados-17.7.11-21H461` / 78 项补丁）；
  - `console.dtb` 编译与 `fdtget` 校验通过（不可启动）；
  - AArch64 ELF 目标文件、PE32+ ARM64 EFI 探针（`CatintoshProbe.efi`）、ARM64 Mach-O 目标文件格式检查通过（均未实机执行）。
- 【尚未确认】无任何针对目标开发板 LubanCat-4 的实机启动、串口或硬件读取结果。
