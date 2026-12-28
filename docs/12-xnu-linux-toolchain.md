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
| 定制 `clang`（含 `__builtin_xnu_type_*`） | `llvm-project` @ `58c46bae2118` + `llvm-xnu-builtin-type.patch` | 应位于 `llvm/bin/clang` | 【当前受阻】尚未编译，见第 4 节资源与网络评估 |
| `Rust` + `rust-src` | `1.98.0` | 未安装 | 【尚未确认】仅 `MaliMetal` GPU 桥接库需要，暂不安装 |

## 4. 定制 Clang（LLVM）编译资源与可行性评估

- **必要性**：【源码确认】`setup-toolchain.py` 明确指出 XNU 10063.141.1 的 `kalloc_type` 签名依赖 `__builtin_xnu_type_summary` / `__builtin_xnu_type_signature` / `__builtin_xnu_types_compatible` / `xnu_usage_semantics()`，无回退分支，普通发行版 `clang-18` 无法编译完整 XNU 内核。
- **网络瓶颈评估**：【主机验证】`<REMOTE_HOST>` 主机直连 `codeload.github.com` 实测单流速率约 `45–83 KB/s`。完整 `llvm-project` 快照体积通常在 150–250 MB 量级，单流下载耗时约 30–90 分钟。
- **磁盘评估**：【技术推测】仅开启 `-DLLVM_ENABLE_PROJECTS=clang -DLLVM_TARGETS_TO_BUILD=AArch64 -DCMAKE_BUILD_TYPE=Release -DCLANG_ENABLE_STATIC_ANALYZER=OFF -DCLANG_ENABLE_ARCMT=OFF` 时，源码与构建中间目录约需 6–12 GB，安装后 `llvm/` 约 0.5–1 GB，编译后删除构建树可回收中间空间；当前项目仅占用 < 2 GB（预算 100 GB），完全可容纳。
- **内存与并发评估**：【技术推测】在 cgroup 限制 `memory.high=12 GiB` / `memory.max=16 GiB`、`cpu.max=800%` 下，必须使用 `-j6` 并严格设置 `-DLLVM_PARALLEL_LINK_JOBS=1`（防止多个 C++ 链接器同时吃爆 16 GiB），可安全完成编译。
- **仅靠开源组件仍受限的步骤**：
  - 【官方文档记录】`--skip-setup` 与 `seed-data-grow` 依赖 macOS `hdiutil`；
  - `XnuPrelink` 与完整 `iPadOS 17.7.11` 根文件系统需要 IPSW / kernelcache（本阶段禁止下载大型 Apple 固件）；
  - `macos-27.3-26C5035r` 另需 macOS Xcode SDK、210 GiB Data seed 与 `sudo`。

## 5. 可复现检查命令

```bash
bash scripts/remote/check-xnu-linux-toolchain.sh
```
