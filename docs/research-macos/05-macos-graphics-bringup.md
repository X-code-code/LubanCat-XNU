# 05 macOS 图形桌面链路与无 GPU / Mali-G610 评估

日期：2026-12-29
参考项目：`UniXNU`、`GopFramebuffer @ 526b52c1`、`Ken-u/Mali @ 7167b67c`、`Ken-u/MaliMetal @ ed4d5496`、`macOS-DroidVM`、`macOS-ForSheng`、`Asahi Linux`

## 1. 完整显示与桌面合成链路

```mermaid
flowchart LR
    UEFI["GOP Framebuffer（0xEE480000 1024x600 32bpp，已验证）"] --> IOMFB["IOMobileFramebufferLegacy（Apple Silicon 主路径）"]
    IOFB["IOFramebuffer（传统 Intel 路径，已边缘化）"] -.-> CD
    IOMFB --> IOS["IOSurface（共享显存缓冲，已加载）"]
    IOS --> CG["CoreGraphics / QuartzCore"]
    CG --> CD["CoreDisplay"]
    CD --> SL["SkyLight / WindowServer（合成器）"]
    METAL["Metal.framework + /Library/GPUBundles"] --> SL
    MALI["Mali-G610 MC4（Panthor/CSF + PanVK + Metal 插件）"] -. "iOS 17 已跑通；macOS 需重写/重签" .-> METAL
    SL --> LOGIN["loginwindow"]
    LOGIN --> DOCK["Dock / Finder"]
```

- **【官方文档记录 + 源码确认】**在 Apple Silicon `macOS` 上，`WindowServer` 主路径使用 **`IOMobileFramebuffer` / `IOMobileFramebufferLegacy`**（而非旧版 Intel 的 `IOFramebuffer`）。`UniXNU` 的 `macos-27.3` 配置虽包含 `IOGraphicsFamily`（兼容依赖），但实际显示服务由 `GopFramebuffer` 的 `NativeLegacyDisplay`（继承 `IOMobileFramebufferLegacy`）承担。

## 2. 当前 `IOMobileFramebufferLegacy stage 10` 可复用度（【实机验证 + 源码确认】）

- **已在本板 Run #11/#12 实机跑通的部分**：
  - `NativeGOPFramebuffer` 挂载到 `/arm-io/gop-display`（`device_type = "display-subsystem"`），映射 `0xEE480000+0x258000`（`1024×600` `32bpp`）；
  - `IOSurface` 匹配 `IOCoreSurfaceRoot`（`kext 0 found 1`）；
  - `restored_external[6]` 打开 2 个 `IOMobileFramebufferUserClient` 实例并执行 5 次调用。
- **直接迁往 macOS `WindowServer` 尚缺的接口**（来源：`third_party/GopFramebuffer/NativeLegacyDisplay.cpp` 与 `Run #11` 日志）：
  1. 本板 Run #11 已暴露 `sel 12`（`IOMobileFramebufferRequestPowerChange` 返回 `e00002c7`）与 `sel 28`（`IOMobileFramebufferGetDotPitch` 返回 `e00002f0`）；
  2. `colorRemapMode = 0`（非零会禁用 Metal GPU cloning 并要求 `AppleM2Scaler`，`NativeLegacyDisplay.cpp:5915–5917`）；
  3. `getDigitalModeBlock(block=65)`（44 字节块，`5924–5933`）；
  4. `legacy-hw-color = 1`（返回 `kIOReturnUnsupported` 会导致 macOS `WindowServer` 每 `~18 ms` 刷 `"IOMFB was not able to set accessibility matrix."` 并空转，`5936–5941`）；
  5. 有效热插拔状态 + 定时/色域元素 + `IOMFBUUID`/`displayUUID`（缺 `displayUUID` 时 `WSHIDDisplayEventListener` 丢弃触摸设备，`5723, 5746, 5873–5874`）；
  6. 首个 swap 时设置 `kern.progressmeterenable = 0` 并停用控制台镜像，避免内核进度条覆盖合成器达 24 分钟（`5342–5346`）；
  7. `TimeSync` 以太网/Wi-Fi 时钟标识（`WindowServer` 等待该时钟，`UniXNU/docs/zh/porting/macos.md:264`）。
- **结论**：`stage 10` 的 GOP 映射框架与 `IOSurface` 绑定逻辑可复用，但**不能**原封不动喂给 macOS `WindowServer`；且 `libNativeLegacyDisplay.late.a` 内部 193 处地址绑定死 `iPadOS 21H461`，面向 macOS 必须重新审计与绑定。

## 3. macOS 软件渲染路径与无 GPU 启动边界

- **【官方文档记录】Apple Silicon 上的 `macOS 13/14/15` 不存在通用纯 CPU 软件渲染器（类似 Linux `llvmpipe` 或 Windows `WARP`）供 `WindowServer` 正常渲染桌面**：`Safe Mode` 也仅禁用部分加速扩展，仍依赖底层 GPU/显示驱动路径；即便无头（headless）Mac mini 亦需集成 GPU 管理虚拟显示帧缓冲。
- **【源码确认】没有 GPU 加速时最多可验证到哪一步？**
  - 在**无 GPU 加速**的纯 GOP 路径下，理论可验证：`DarwinBoot` → `XNU` → `kprintf` / `video_console` 文本输出 → `launchd` → 纯命令行 Darwin / SSH / 恢复环境控制台（本板 Run #8–#12 已实机跑通 `iPadOS` 恢复环境 `launchd` + `restored_external`）。
  - 在 `UniXNU` `macOS-ForSheng` 记录中（`UniXNU/docs/zh/devices/sheng-macos.md`），即便配对 `arm64e` 内核与恢复用户态并进入原始 `launchd`，`WindowServer` 仍因 HID/显示初始化问题反复退出，图形 Recovery 尚未完成。
- **【技术推测】先建立纯命令行 Darwin 验证目标完全可行且务实**：以无图形、无 `WindowServer` 的 `arm64` 开源 Darwin CLI（或 `iPadOS` 精简用户态）验证 POSIX、文件系统、网络、SMP 与驱动稳定性，能规避 GPU/Metal 耦合风险。

## 4. `Mali-G610` 接入 macOS 的工作量评估（【源码确认】）

审阅 `Ken-u/MaliMetal @ ed4d549635fe993e3a24c85a63727399521c3ef6`：

| 层次 | 现有状态（`iPadOS 17.7.11`） | 迁移到 macOS 所需工作 |
| --- | --- | --- |
| 内核驱动 `Ken-u/Mali`（`7167b67c`） | 面向 RK3588 `Mali-G610` Valhall/CSF（需 `mali_csffw.bin`）；EVB10 实测锁屏合成 ~50 fps | 须核实 LubanCat-4 V1 GPU PMIC 供电轨；按 `XNU_TARGET_OS_OSX` 与新 `kernelcache` 重编 `IOUserClient` ABI |
| Mesa / PanVK | `mesa-build/build-mesa-ios.sh` 编译 `libvulkan_panfrost.dylib` **for iOS**（依赖 `iPhoneOS 16.5 SDK`） | 须改用 `MacOSX SDK` 与对应架构交叉编译（含 Darwin `mach`/DMA/syncobj 适配） |
| Metal 前端插件 `NativeBridgeMetalFrontend.mm` | 第 4062 行注明 `"macOS and tvOS sets are not this platform."`；但第 619/1425/2992/4287/4551 行已含部分 macOS 26/27 兼容分支 | 补齐 macOS `_MTLDevice` 类布局、GPU family 属性、`AGX`/插件目录 `/Library/GPUBundles` 及沙盒映射补丁（`macos-gpu-bundles*.patch`） |
| 架构与签名阻断 | `arm64`（非 PAC） | **若目标为 Apple 官方 macOS，`WindowServer` 为 `arm64e` 进程，插件必须为 `arm64e` 且宿主须具 `FEAT_PAuth`**【当前受阻】 |

## 5. 公开项目可迁移性与参考价值对比

| 项目 | 本板可迁移内容 | 仅具参考价值的部分 |
| --- | --- | --- |
| `UniXNU` / `UniXNU-rk3588-common` | 启动链、4K 页表补丁、8 核 `ArmCpu`、DW WDT、`Rk3588Emmc`、`Rk3588Xhci`（HID） | `macos-27.3-26C5035r`（`arm64e` 硬阻断，仅作宏与依赖清单参考） |
| `Ken-u/Mali` / `MaliMetal` | `iPadOS 17.7.11`（`arm64`）上的 Valhall/CSF + PanVK + Metal 路径 | macOS 插件分支（受 `arm64e` 与 `MacOSX SDK` 限制） |
| `DarwinBoot`（`e27fa7b0`） | 完整复用（已实机验证 GOP/TrustCache/RAMDisk/ADT 交接） | `PackedRAMDisk` 仅待未来扩展（目前 `Rk3588Emmc` 不读取） |
| `macOS-DroidVM` | 显示属性、timing/color 元素、`hot-plug`、`legacy-hw-color` 等 `IOMFB` 语义（已吸收进 `GopFramebuffer`） | 依赖 Android Hypervisor / Gunyah 与 `arm64e` 宿主 |
| `Asahi Linux` | Apple Silicon `DCP` / `AGX` 逆向工程方法学、Mesa 驱动结构与硬件文档习惯 | 驱动目标为 **Apple 私有 M 系列芯片运行 Linux**，不可移植到 RK3588S 运行 macOS |

## 6. 参考链接

- `Ken-u/Mali`：<https://github.com/Ken-u/Mali>
- `Ken-u/MaliMetal`：<https://github.com/Ken-u/MaliMetal>
- `Droid-VM/macOS-DroidVM`：<https://github.com/Droid-VM/macOS-DroidVM>
- `Jelly10086/macOS-ForSheng`：<https://github.com/Jelly10086/macOS-ForSheng>
- `Asahi Linux`：<https://asahilinux.org/>
