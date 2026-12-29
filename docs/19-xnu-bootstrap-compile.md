# 19 · 独立 XNU 树 Bootstrap 真实编译记录

日期：2026-12-29  
范围：纯主机侧（Ubuntu 编译工作站，无 `sudo`、未连接开发板、未下载 Apple 固件）。  
基线快照：`9092bc0b80e2aba9dddd55ccca58e093861e0097`（本板 `[kernel]` 配置与 `0112b19` 相同，仅注释、启动参数和检查脚本不同）。

## 结论摘要

- 【主机验证】核对 `experiments/r2/deps/libdispatch` 克隆已完成且工作区干净（HEAD `30fe6a7d945340ce69cef121132f049e810089a5`，无遗留克隆进程，未复用半成品目录）；`refer/{libplatform,libdispatch,AvailabilityVersions}` 三个源目录的 HEAD 均匹配 `feeds.toml` 锁定值且工作区干净。
- 【主机验证】在远端 `experiments/r2/tree-lubancat4/` 建立独立编译树：
  - 脚本来自 `third_party/UniXNU/scripts`、`UniXNU-rk3588-common/scripts` 与板级 `scripts/`（顺序与 `unixnu tree` 一致，含 `compatibility.toml` 别名）；
  - `.cache/xnu-work` 检出锁定 `xnu-10063.141.1`（`d8b80295118ef25ac3a784134bcf95cd8e88109f`）并按第 1 轮核对的真实顺序应用 **71 项**补丁（76 项 `git status`：74 修改 + 2 新增）；
  - `refer/{libplatform,libdispatch,AvailabilityVersions}` 从 `experiments/r2/deps` 本地克隆并固定在锁定提交；
  - `prepare-xnu-source.py` 联网从 Apple 旧 tag 恢复 **26 个**缺失头文件（`xnu-10063.121.3` 21 个、`xnu-8796.101.5` 5 个），逐文件 Git blob 哈希校验通过，耗时约 `1m34s`。
- 【主机验证】`installhdrs`、`build-firehose.sh`、`prepare-xnu.py libs` 均实际成功：
  - 生成 fakeroot 内核头文件树（`Kernel.framework/.../Headers/kern/clock.h` 存在，fakeroot 共 `3,331` 个文件/链接）；
  - `libfirehose_kernel.a`：`41,320` B，1 个真实对象，arm64，SHA-256 `f0775606...1316ac`；
  - `libcc_kext.a`：`19,664` B，6 个 profile 对象，SHA-256 `73ee2af8...25c430`；
  - `availability.pl`：`37,578` B，SHA-256 `88f5b097...c5b1c1`。
- 【主机验证】以 `XNU_BOOTSTRAP=1` 运行 `scripts/build-xnu-4k-baseline.sh`，**真实编译出全部 1,010 个 XNU 内核对象**（`887` 个 `.o` + `123` 个 `.cpo`，全部为 `arm64` Mach-O，总 `123,899,400` B），每个对象均有 `.o.json` / `.cpo.json` 编译记录；编译命令均为定制 `toolchain/unixnu-linux/llvm/bin/clang-24`，`0` 个编译器错误。完备对象清单见 [manifests/xnu-bootstrap-objects.tsv](../manifests/xnu-bootstrap-objects.tsv)。
- 【主机验证】`link.filelist` 共 `1,006` 条对象（等于 1,010 个对象减去 4 个单独传给链接器的根目录对象 `lastkernelconstructor.o`、`lastkerneldataconst.o`、`nonlto.o`、`version.o`），无缺失对象、无意外对象；`startup.o.json` 等编译记录已保留（满足 UniXNU 驱动继续构建 archive 的前置条件）。
- 【主机验证】链接停在 `mach.development.bcm2837.unstripped.noctf`，**首个（也是唯一）编译/链接根因**为 `ld` 报 4 个未定义符号；本轮没有用桩、空实现或忽略未解析符号的方式绕过：
  1. `_mockfs_mountroot`、`_mockfs_vfsops`、`_mockfs_vnodeop_opv_desc`（引用自 `vfs_conf.o`）：`CONFIG_XNU_SOURCE_MOCKFS=y` 引入，由尚未构建的 `libmockfs_fixture.a` 提供；在 `XNU_BOOTSTRAP=1` 阶段属预期的“等待 archive builder”链接缺口。
  2. `_native_emmc_root_trusted`（引用自 `bsd_init.o`）：**不是 bootstrap 的预期缺口**。SoC 层补丁 `rk3588-root-trust.patch` 在 `bsd_init.c` 无条件调用该符号，而当前板级配置明确不选择 `Rk3588Emmc`、不构建 `libRk3588Emmc.a`，且 `CONFIG_XNU_EXTRA_LD_ARCHIVES=""` 没有弱定义/链接桩。**即使补齐其余 archive，完整内核链接仍会因该符号失败**，必须在后续决定“审计并接入 `Rk3588Emmc`”或“为该板有条件地禁用该 SoC 补丁行为”，不得伪造桩。
- 【主机验证】无 `sudo` 主机存在两处工具链环境缺口，本轮用不修改源码仓库的方式解决并记录：
  - XNU `makedefs/MakeInc.cmd` 硬编码 `XCRUN=/usr/bin/xcrun`、`HOST_CODESIGN=/usr/bin/codesign`、`PLUTIL=/usr/bin/plutil`，本机 `setup-toolchain.py` 的 `/usr/bin` 垫片未安装；通过 `MAKEFLAGS` 传入 `XCRUN`、`HOST_CODESIGN`、`HOST_OS_VERSION=23.6.0`、`PLUTIL` 覆盖为项目工具链路径后通过。
  - `SETUP/config/doconf` 的 shebang 为 `#!/bin/csh -f`，本机无 `/bin/csh`；仅在实验生成树 `.cache/xnu-work` 中把 shebang 适配为 `#!/usr/bin/env -S tcsh -f` 并把 `toolchain/local-extra/bin` 加入 `PATH`（`tcsh` 来自免 sudo 的 `local-extra` 包）。该改动属于 Linux 主机适配，不是 XNU 功能补丁。
- 【主机验证】`prepare-xnu.py libs` 的 `fetch()` 需要访问 GitHub Git 协议，本机到 `github.com` 的 Git/HTTPS 连接多次超时；改为使用两份精确版本源码预先填充 `.cache/linux`（`llvm-project @ 58c46bae2118...` 提取自已校验的 `incoming/llvm-project-58c46bae21181fb4240cf964461bea738d96d50e.tar.gz`，`280,629,267` B，SHA-256 `ffc45a85...fea2cf3`；`Libc @ 899a3b2d52d9...` 提取自 codeload 精确提交归档 `experiments/r2/cache/Libc-899a3b2d52d95d75e05fb286a5e64975ec3de757.tar.gz`，SHA-256 `45697a91...0492c1a`；目录内仅写入对应提交的 `.git/HEAD` 标记，使脚本按“已在目标提交”跳过联网），随后脚本原样完成 `libcc_kext.a` 编译。

## 核对数据

### 依赖与恢复头文件

| 项目 | 锁定提交 | 实际 HEAD | 状态 |
| --- | --- | --- | --- |
| `xnu` | `d8b80295118ef25ac3a784134bcf95cd8e88109f` | 同左 | 干净，71 项补丁已应用 |
| `libplatform` | `a00a4cc36da2110578bcf3b8eeeeb93dcc7f4e11` | 同左 | 干净 |
| `libdispatch` | `30fe6a7d945340ce69cef121132f049e810089a5` | 同左 | 干净（克隆已完整） |
| `AvailabilityVersions` | `933f9360f1b70dfbda5548386a3d65e0358b4f7d` | 同左 | 干净 |

- `prepare-xnu-source.py` 恢复列表：`xnu-10063.121.3` 的 `iokit/DriverKit` 17 个 `.h` + `iokit/DriverKit/crypto` 4 个 `.h`；`xnu-8796.101.5` 的 `EXTERNAL_HEADERS/TrustCache` 5 个 `.h`。全部通过脚本内置 Git blob 哈希校验。

### 编译产物

| 指标 | 结果 |
| --- | ---: |
| 内核对象总数 | `1,010`（`.o` `887` / `.cpo` `123`） |
| arm64 Mach-O 对象 | `1,010 / 1,010` |
| 编译记录（`.o.json`/`.cpo.json`） | `1,010 / 1,010` |
| 对象总字节 | `123,899,400` B |
| 编译编译器 | `toolchain/unixnu-linux/llvm/bin/clang-24` |
| 编译器错误 | `0` |
| 链接前端对象列表 | `1,006` 条，与对象集合一致（另 4 个根对象单独传入） |
| 构建脚本退出码 | `2`（停在链接） |

对象按顶层目录分布：`bsd 461`、`osfmk 333`、`iokit 97`、`libkern 76`、`security 23`、`pexpert 14`、`libsa 1`、`san 1`、根目录单独链接对象 4。

### 链接失败符号

| 符号 | 引用对象 | 性质 | 预期提供方 |
| --- | --- | --- | --- |
| `_mockfs_mountroot`、`_mockfs_vfsops`、`_mockfs_vnodeop_opv_desc` | `vfs_conf.o` | bootstrap 预期缺口（`XNU_SOURCE_MOCKFS=1`） | `build/mockfs-fixture/libmockfs_fixture.a`（尚未构建） |
| `_native_emmc_root_trusted` | `bsd_init.o` | **真实配置/补丁不一致** | 仅定义于 `third_party/Rk3588Emmc/NativeEmmc.cpp`；当前板级 archive 计划不包含 `Rk3588Emmc`，且 `CONFIG_XNU_EXTRA_LD_ARCHIVES=""` |

### 仍未提供的完整构建输入（本轮按约定未伪造）

- `refer/libpthread`：当前构建树和 `experiments/r2/deps` 均不存在，需获取锁定 `libpthread-519.120.4`（`c0e60fb5...`）才能运行 `build-libpthread-kernel.py`。
- `refer/corecrypto-2023`：当前不存在，需获取锁定 `ONLYA/corecrypto-2023 @ 11fba65b...` 才能运行 `build-corecrypto-14.py` 和 `--namespace`。
- `refer/IOStorageFamily`：当前不存在（本板当前 archive 计划未直接使用；仅在后续启用对应存储/内核配置时需要）。
- 组件归档 `ArmDTPlatform`、`ArmCpu`、`AppleKeyStoreState`、`SoftwareAES` 与 `build-software-aes-bindings.py` 未在本轮 bootstrap 树中构建（bootstrap 树未建立 `drivers/`、`kits/` 组件链接；源码均在 `third_party/`）。

## 复现方法

远端构建树与原始日志已保留在 `experiments/r2/`，可用下列命令重放核对报告（不修改构建树）：

```bash
CAT_ROOT=/home/lzx/workspace/LubanCat-XNU
SNAP="$CAT_ROOT/snapshots/<本提交rev>"
python3 -B "$SNAP/scripts/remote/verify-xnu-bootstrap.py" \
  --tree "$CAT_ROOT/experiments/r2/tree-lubancat4" \
  --log "$CAT_ROOT/experiments/r2/logs/bootstrap-attempt3.log" \
  --out "$CAT_ROOT/experiments/r2/analysis-verify" --build-rc 2 --cat-root "$CAT_ROOT"
```

原始产物位置：

- 构建树：`experiments/r2/tree-lubancat4/`（`519 MiB`，含 `.cache/xnu-work`、`.cache/fakeroot`、`build/`）；
- 依赖：`experiments/r2/deps/{libplatform,libdispatch,AvailabilityVersions}`；
- 补丁序列与日志：`experiments/r2/logs/apply-patches.log`、`prepare-xnu-source.log`、`bootstrap-attempt1.log`（首次缺 `/usr/bin/xcrun`、`codesign`、`flex`/`bison` 失败）、`bootstrap-attempt2.log`（第二次缺 `doconf` 的 `/bin/csh` 失败）、`bootstrap-attempt3.log`（最终编译+链接日志，约 `172 MiB`）；
- 结构化分析：`experiments/r2/analysis-verify-final/{report.json,summary.txt,object-manifest.tsv}`；
- 本机忽略目录中的证据副本不进入 Git。

## 本轮涉及的底层原理

- XNU 的 `installhdrs` 会先编译宿主机工具（`config`、`setsegname`、`kextsymboltool` 等）并安装内核头文件；目标对象编译依赖 `Kernel.framework` 头文件、`libcc_kext.a` 与 `libfirehose_kernel.a` 等由 Apple SDK/Xcode 在 macOS 上提供、Linux 上需自建的输入。
- XNU C++ 源文件先编译为 `.cpo`（C++ object prelink 中间对象），再与 `.o` 一起进入 `link.filelist`；因此判断“XNU 是否真正编译”必须同时统计 `.o` 与 `.cpo`，不能只看 `.o`。
- `XNU_BOOTSTRAP=1` 的设计用途是先留下编译记录（`*.o.json`）和 `link.filelist` 供后续 archive builder 复用，然后在链接阶段因尚未构建的外部归档/组件暂时失败；因此“编译成功 + 链接停在外部分符号”在 bootstrap 语义下是中间里程碑，不等于完整内核链接成功。
- `ld64` 对未定义符号只报告 `对象文件 in 引用对象`，不会自动把未链接的 archive 拉进来；即使 archive 已存在，`-Wl,-force_load` 或正确的链接参数也必须由板级配置显式提供。

## 下一步

> 注：本节记录第 2 轮当时的阻塞点；后续已在 `docs/26` 通过 weak 无驱动拒绝定义 + 补齐 `build-mockfs-fixture.py`/真实源码归档完成 `XNU_BOOTSTRAP=0` 完整链接。

1. 先行决策 `_native_emmc_root_trusted`：若本板继续保持不接入 `Rk3588Emmc`，需为 `rk3588-root-trust.patch` 增加与板级配置一致的条件或由设备层补丁覆盖调用点；否则需完成 `Rk3588Emmc` 的只读审计/绑定并把其 archive 加入 `CONFIG_XNU_EXTRA_LD_ARCHIVES`。
2. 获取 `libpthread-519.120.4`、`corecrypto-2023` 锁定源码，建立组件链接并逐个运行 archive builder；继续禁止用桩/空实现替代缺失真实符号。
3. 在补齐真实 archive 后再运行 `XNU_BOOTSTRAP=0` 的完整 `scripts/build-xnu-4k-baseline.sh`，并核对生成的内核 Mach-O 是否为 arm64 `MH_EXECUTE` 及符号表完整性。
4. 将上述 `MAKEFLAGS`/`doconf` 工具链适配纳入后续可复现构建脚本（第 6 轮），避免依赖 `/usr/bin` 的全局垫片和 `/bin/csh`。
