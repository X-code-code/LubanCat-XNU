# 12 XNU Linux 工具链评估与无 sudo 搭建

本文分析 `UniXNU/scripts/linux/setup-toolchain.py` 与 `prepare-xnu.py` 在无 `sudo`、受 cgroup 限制的 Ubuntu 24.04 主机（`<REMOTE_HOST>`）上的适配方案，并记录本项目实际已在用户目录前缀 `$CAT_ROOT/toolchain/unixnu-linux` 中完成构建与验证的组件及剩余阻塞。

## 1. 上游 `setup-toolchain.py` 阻碍分析

- 【源码确认】`third_party/UniXNU/scripts/linux/setup-toolchain.py` 存在三处与本项目环境冲突的硬编码：
  1. `if os.geteuid(): parser.error('installation requires root')` 强制要求 root 权限并执行包管理器命令；
  2. 将 `xcrun`、`plutil`、`codesign` 三个垫片写入 `/usr/bin/`；
  3. 依赖系统安装的 `llvm-dev`、`libclang-dev`、`libbsd-dev`、`uuid-dev`、`tcsh`、`unifdef`、`mtools`。
- 【源码确认】`scripts/linux/clang` 等垫片默认回落到 `/opt/unixnu-linux/llvm/bin/clang`，需通过环境变量 `CROSS_CLANG` 与 `XNU_TOOLCHAIN_BIN` 显式指向项目独立前缀。
- 【源码确认】`prepare-xnu.py` 在 XNU 补丁应用后处理三项 Linux 兼容问题：
  1. 剔除 `bsd/kern/makesyscalls.sh` 中 Debian `mawk` 会保留的 `\(sy_call_t *\)` 转义；
  2. 放开 `corecrypto/arm64_isa_compatibility.h` 对 `__apple_build_version__` 的限制，使上游 Clang 使用现代 `v0.4s` 向量指令语法；
  3. 修复 `SETUP/kextsymboltool/kextsymboltool.c` 中对 `/dev/null` 调用 `lseek()` 返回 0 被误判为磁盘满的问题；
  4. `libs` 模式从 `llvm-project` 与 `Libc-1592.100.35` 提取源码编出 `libcc_kext.a`。

## 2. 免 sudo 项目内依赖清单（`manifests/ubuntu-noble-extra.sha256`）

通过 `apt-get download` 从清华镜像源（实测 5–6 MB/s）下载至 `toolchain/packages-extra/`，用 `dpkg-deb -x` 解包到 `toolchain/local-extra/`（未修改系统目录及原 `toolchain/local/`）：

- 【主机验证】已安装并记录 SHA-256 的 14 个补充 `.deb` 包：
  - `uuid-dev`、`libbsd-dev`、`libmd-dev`、`libffi-dev`
  - `python3-pyelftools`（EDK2 使用）
  - `tcsh`、`unifdef`、`mtools`、`gperf`、`libtool`、`libtool-bin`
  - `llvm-18`、`llvm-18-dev`、`libclang-18-dev`（合计解包后约 612 MB，用于 `iig-port` 与 `llvm-config`）
- 【主机验证】修复的悬空软链接：在 `toolchain/local-extra/usr/lib/x86_64-linux-gnu/` 下将 `libuuid.so` 指向系统 `/usr/lib/x86_64-linux-gnu/libuuid.so.1.3.0`，将 `libmd.so` 指向 `/usr/lib/x86_64-linux-gnu/libmd.so.0.1.0`，并将 `libclang.so` 指向 `/usr/lib/x86_64-linux-gnu/libclang-18.so.18`。
- 【主机验证】通过 C 链接运行探针：`#include <bsd/unistd.h>`、`uuid/uuid.h`、`openssl/ssl.h`、`zlib.h`（带 `-I$EXTRA/usr/include/x86_64-linux-gnu`）。

## 3. `$CAT_ROOT/toolchain/unixnu-linux` 实际构建状态

| 组件 | 锁定版本 / commit | 安装位置（前缀下） | 状态与验证 |
| --- | --- | --- | --- |
| `lzfse` | `e634ca58b4821d9f3d560cdc6df5dec02ffc93fd` | `bin/lzfse`、`lib/liblzfse.a` | 【主机验证】无 sudo 编译成功，通过编解码往返校验 |
| `iig-port`（加 Darwin 补丁） | `ea6d147d668ca15d490da638012243fcd705f30d` | `XcodeDefault.xctoolchain/usr/bin/iig` | 【主机验证】输出 `DriverKit-440` |
| `swift-corelibs-libdispatch` | `swift-6.4.0-RELEASE` | `CommandLineTools/usr/libdispatch/lib/` | 【主机验证】生成 `libdispatch.so`（398K）与 `libBlocksRuntime.so`（17K） |
| `cctools-port`（`ld64`, `libtool`, `lipo`, `nm`, `libmacho.a`, `libstuff.a`） | `1030.6.3-ld64-956.6`（`26128ebf91d8`） | `CommandLineTools/usr/{bin,lib}` + `SDKs/MacOSX.sdk/usr/include/` | 【主机验证】`ld64-956.6` 已成功静态链接 `arm64-apple-ios17.0` 最小 Mach-O（`lipo`/`nm` 校验 `__mh_execute_header` 与 `__start`） |
| `bootstrap_cmds`（`mig`, `migcom`） | `bootstrap_cmds-138` | `CommandLineTools/usr/{bin/mig,libexec/migcom}` | 【主机验证】输出 `bootstrap_cmds-138` |
| `xnu-host-cc` 与 `UniXNU` 垫片 | `UniXNU/scripts/linux/` | `CommandLineTools/usr/bin/` 与 `bin/{xcrun,plutil,codesign}` | 【主机验证】链接 `libmacho`/`libstuff`/`libuuid`/`libbsd` 探针通过；`xcrun -find {ld,libtool,lipo,nm,mig,iig,clang}` 全部解析至用户前缀 |
| 定制 `clang`（含 `__builtin_xnu_type_*`） | `llvm-project` @ `58c46bae2118` + `llvm-xnu-builtin-type.patch` | `llvm/bin/clang-24`（`165 MB`） | 【主机验证】无 sudo 编译成功（`24.0.0git`，`15m31s`，`-j6`、`-DLLVM_PARALLEL_LINK_JOBS=1`），SHA-256 `2e30548b...`；通过 `__builtin_xnu_type_{summary,signature,compatible}` 探测及 `arm64-apple-ios17.0` 编译 + `ld64-956.6` 静态链接验证 |
| `Rust` + `rust-src` | `1.98.0` | 未安装 | 【尚未确认】仅 `MaliMetal` GPU 桥接库需要，暂不安装 |

## 4. 定制 Clang（LLVM）编译记录与受限步骤

- **必要性**：【源码确认】`setup-toolchain.py` 明确指出 XNU 10063.141.1 的 `kalloc_type` 签名依赖 `__builtin_xnu_type_summary` / `__builtin_xnu_type_signature` / `__builtin_xnu_types_compatible` / `xnu_usage_semantics()`，无回退分支，普通发行版 `clang-18` 无法编译完整 XNU 内核。
- **获取与校验**：【主机验证】远端直连 `codeload.github.com` 实测仅 `45–83 KB/s`，改为经开发机拉取锁定源码包 `llvm-project @ 58c46bae21181fb4240cf964461bea738d96d50e`（`280,629,267` B，SHA-256 `ffc45a85bb69ea5dfb91034f87a0d1f99a971e181d24cf6cff88bdab4fea2cf3`，`tar -tzf` 校验通过）并上传至远端 `incoming/` 后构建。
- **构建参数与实测结果**：【主机验证】使用 [scripts/remote/build-xnu-llvm.sh](../scripts/remote/build-xnu-llvm.sh)，以宿主 `clang 18.1.3` + `lld` 编译（`-DLLVM_ENABLE_PROJECTS=clang -DLLVM_TARGETS_TO_BUILD=AArch64 -DCMAKE_BUILD_TYPE=Release -DLLVM_ENABLE_ASSERTIONS=ON -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_EXAMPLES=OFF -DLLVM_INCLUDE_BENCHMARKS=OFF -DCLANG_ENABLE_STATIC_ANALYZER=OFF -DCLANG_ENABLE_ARCMT=OFF -DLLVM_ENABLE_LLD=ON -DLLVM_PARALLEL_LINK_JOBS=1 -j6`），耗时 `15m31s`，`[3135/3136]` 零报错完成，安装至 `toolchain/unixnu-linux/llvm/`（仅 `165 MB`），随后自动清理中间构建树。
- **内建函数与端到端冒烟验证**：【主机验证】`clang-24`（SHA-256 `2e30548b485b3112f1be37eb1094b4c7b31db9d16e9c4a91e36d4050ff8bf942`）在 `-target arm64-apple-ios17.0` 下同时通过 `__builtin_xnu_type_summary`、`__builtin_xnu_type_signature`、`__builtin_xnu_types_compatible` 探测，并已与 `ld64-956.6` 联调静态链接出合法 `arm64` Mach-O（`lipo`/`nm` 验证 `__mh_execute_header` 与 `__start`）。
- **项目空间余量**：【主机验证】完成 EDK2 启动器与定制 Clang 后，远端项目总占用 `4,044,868,847` B（约 `3.77 GiB` / 预算 `100 GB`）。
- **仅靠开源组件仍受限的步骤**：
  - 【官方文档记录】`--skip-setup` 与 `seed-data-grow` 依赖 macOS `hdiutil`；
  - `XnuPrelink` 与完整 `iPadOS 17.7.11` 根文件系统需要 IPSW / kernelcache（本阶段禁止下载大型 Apple 固件）；
  - `macos-27.3-26C5035r` 另需 Mac、Xcode、macOS SDK 与相应权限。Data seed 的 210 GiB 是示例逻辑容量，见 [docs/06](06-macos-feasibility.md)。

## 5. 可复现检查命令

```bash
bash scripts/remote/check-xnu-linux-toolchain.sh
```
