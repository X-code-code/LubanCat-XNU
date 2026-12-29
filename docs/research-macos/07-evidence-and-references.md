# 07 证据索引、源码位置与参考链接

日期：2026-12-29

## 1. 本地与工作站源码证据索引

| 仓库 / 资产 | 锁定 Commit / 标识 | 关键路径与行号 | 支撑结论 |
| --- | --- | --- | --- |
| `apple-oss-distributions/xnu` | `d8b80295118ef25ac3a784134bcf95cd8e88109f`（`xnu-10063.141.1`） | `makedefs/MakeInc.def:72,75,89` | `macosx`/`driverkit` 定义 `-DXNU_TARGET_OS_OSX`；`iphoneos` 定义 `-DXNU_TARGET_OS_IOS`【源码确认】 |
| `apple-oss-distributions/xnu` | 同上 | `bsd/kern/bsd_init.c:406–410,1056–1078,1221–1226` | `mountroot_post_hook` 与 `require_rootauth` 分支差异【源码确认】 |
| `apple-oss-distributions/xnu` | 同上 | `bsd/kern/syscalls.master:653` | 仅 1 处 `#if CONFIG_EMBEDDED` 分支【源码确认】 |
| `apple-oss-distributions/xnu` | 同上 | `bsd/kern/kern_exec.c:1452–1499,6103–6105,6357,6392–6404` | `ptrauth_calls && XNU_TARGET_OS_OSX` 与按进程强制 4K 页【源码确认】 |
| `apple-oss-distributions/xnu` | 同上 | `osfmk/vm/vm_shared_region.c:158–165,4014–4034` | `shared_region_completed_slide` 与 `post_sys_powersource`【源码确认】 |
| `apple-oss-distributions/xnu` | 同上 | `iokit/Kernel/IOUserClient.cpp:188–192,4306–4328` | `PORT_HASH_SIZE`（4096 vs 256）与 `get/setAuthorizationID`【源码确认】 |
| `apple-oss-distributions/xnu` | 同上 | `iokit/Kernel/IOPlatformExpert.cpp:69–73` | `APPLE_VENDOR_VARIABLE_GUID`【源码确认】 |
| `apple-oss-distributions/xnu` | 同上 | `iokit/DriverKit/`（37 文件）、`IOUserServer`（13 文件/170 命中） | 内置 DriverKit 用户态驱动支持【源码确认】 |
| `UniXNU/UniXNU` | `32f40716dffe7b051b6412dc8330e80bb00a63ca` | `profiles/os/macos-27.3-26C5035r/profile.toml` | `26C5035r` 基于 `xnu-12377.121.6` + `XNU_TARGET_OS_OSX` + `arm64e` + 3 卷 Cryptex【源码确认】 |
| `UniXNU/UniXNU` | 同上 | `profiles/os/macos-27.3-26C5035r/patches/xnu-12377/macos-machine-config.patch` | 完整列出 `sysv`/`firmlinks`/`config_arm_pfz`/`audit`/`csr` 增量【源码确认】 |
| `UniXNU/UniXNU` | 同上 | `docs/zh/porting/macos.md:263–265,282` | `TimeSync`、`displayUUID`、`SoftwareAES`、`gpu-addon`【源码确认】 |
| `UniXNU/UniXNU` | 同上 | `docs/zh/devices/sheng-macos.md` | `macOS 26.5` `launchd` 运行但 `WindowServer` 反复退出【源码确认】 |
| `UniXNU/GopFramebuffer` | `526b52c107b3ed530683c0ae14dde0e400f4d24b` | `NativeLegacyDisplay.cpp:5342–5346,5723,5746,5873–5874,5912–5942` | `progressmeterenable`、`colorRemapMode=0`、`block 65`、`legacy-hw-color=1`、`displayUUID`【源码确认】 |
| `Ken-u/Rk3588Emmc` | `f871660b68ce0f9ae92b5d2e82db958f468522aa` | `NativeEmmc.cpp:756–810` | `ApplePMGRNub`（`0x740`/`0x88`）与 `AMFI: No PMGR?`【源码确认】 |
| `Ken-u/Mali` | `7167b67ccb20d6c8a29260c0bb1ee30d487617f5` | `README.md` | Valhall/CSF 10.8 + `mali_csffw.bin`【源码确认】 |
| `Ken-u/MaliMetal` | `ed4d549635fe993e3a24c85a63727399521c3ef6` | `README.md:18,20,38`、`metal-plugin/frontend/NativeBridgeMetalFrontend.mm:619,1425,2992,4062,4287,4551` | 当前面向 iOS 16.5 SDK；含部分 macOS 26/27 前端钩子【源码确认】 |
| `UniXNU/DarwinBoot` | `e27fa7b0708023282b7bc9850e2b913efe96b51c` | `README.md` / 主机测试 | 本板已实机验证 GOP/TrustCache/RAMDisk/ADT 交接【实机验证】 |
| 本地 `r13b` 内核样本 | UUID `A282AA05-532E-3F87-AB29-10BE121CFF5D` | `tools/macos_research/cli.py inspect-macho` | `arm64`（无 PAC）、`10063.141.1.0.0`、`iOS 17.0`【主机验证】 |

## 2. 公开外部 URL 清单

- Apple Open Source `xnu`（`rel/xnu-10063`）：<https://github.com/apple-oss-distributions/xnu/tree/rel/xnu-10063>
- Apple Developer DriverKit `IOUserServer`：<https://developer.apple.com/documentation/driverkit/iouserserver>
- Apple Platform Security — Signed System Volume：<https://support.apple.com/guide/security/signed-system-volume-security-secd698747c9/web>
- UniXNU 主仓库：<https://github.com/UniXNU/UniXNU>
- UniXNU macOS 配置文档：<https://unixnu.com/zh/porting/macos>
- UniXNU `arm64e` 文档：<https://unixnu.com/zh/porting/arm64e>
- UniXNU 页表文档：<https://unixnu.com/zh/porting/page-tables>
- `Ken-u/UniXNU-rk3588-common`：<https://github.com/Ken-u/UniXNU-rk3588-common>
- `Ken-u/UniXNU-evb10`：<https://github.com/Ken-u/UniXNU-evb10>
- `Ken-u/UniXNU-orangepi5`：<https://github.com/Ken-u/UniXNU-orangepi5>
- `Ken-u/Mali`：<https://github.com/Ken-u/Mali>
- `Ken-u/MaliMetal`：<https://github.com/Ken-u/MaliMetal>
- `Droid-VM/macOS-DroidVM`：<https://github.com/Droid-VM/macOS-DroidVM>
- `Jelly10086/macOS-ForSheng`：<https://github.com/Jelly10086/macOS-ForSheng>
- Asahi Linux：<https://asahilinux.org/>
- PureDarwin：<https://www.puredarwin.org/>
- Eclectic Light（APFS / SSV / firmlinks / Cryptex 剖析）：<https://eclecticlight.co/>

## 3. 本轮离线工具与测试证据

- 工具包：[tools/macos_research/](../../tools/macos_research/cli.py)（纯标准库只读实现，不修改二进制/签名）
  - [macho_audit.py](../../tools/macos_research/macho_audit.py)：Mach-O 32/64、FAT32/FAT64、`arm64`/`arm64e`（`caps`）、`LC_BUILD_VERSION`、`LC_VERSION_MIN_*`、dylib 依赖、只读目录统计
  - [xnu_config_diff.py](../../tools/macos_research/xnu_config_diff.py)：`XNU_TARGET_OS_OSX`/`IOS`/`ptrauth_calls`/`IOUserServer` 扫描、`MASTER.*` 差异、兼容性报告生成
  - [cli.py](../../tools/macos_research/cli.py)：统一命令行入口
- 单元测试：[tests/test_macos_research.py](../../tests/test_macos_research.py)（`Ran 8 tests in 0.055s — OK`）【主机验证】
