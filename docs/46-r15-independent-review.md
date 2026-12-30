# r15 独立验收记录

2026-12-30，Windows 本机与编译工作站，未连接开发板，未合入实验驱动。

**禁止部署原 r15 内核及其载荷。** 原件 SHA-256 为 `7f665cbeb6e88a1ecfb30c217652d62ece8eae8a736d6e504707484433acc804`。实机基线仍为 Run #12，整盘备份仍未完成。

## 工作站

【主机验证】`experiments/r15-offline` 的 58 项校验清单通过。DBRDISK1 只读模型重新编译后通过 14,332 个断言。只读探针和外设参数审计脚本复跑通过，输出重定向至隔离目录。前者依据源码字符串和参数检查路径，不能证明控制器的实际行为。后者没有实测屏幕、触摸、USB 或温控。

【源码确认】`scripts/build_emmc.py` 对审计表中标为 `___cxa_pure_virtual` 的项，只核对是否有子类提供实现，未核对各槽位的方法身份。原交付使用重建版 `IOBlockStorageDevice.h`。即使虚表长 190 项、子类覆盖数正确、链接成功，14 个纯虚方法也可能顺序错误。

### 独立对照

1. 依据 EVB10 `scripts/data/evb10-storage-interface-audit.json` 锁定的 [Apple IOStorageFamily e45fbe30](https://github.com/apple-oss-distributions/IOStorageFamily/tree/e45fbe30a7879e0b16e26dddb78538f1b00e0bff) 获取公开头文件。`IOBlockStorageDevice.h` 的 SHA-256 为 `afe6609327355c84a70f764c55291d41931e47dedbfb49dc9a2b3601902cdd9c`。使用现有 UniXNU Linux `TargetConditionals.h`。未通过 Xcode SDK 构建。
2. 复用原编译记录和原 `NativeEmmc.cpp`，将存储头目录指向上游原件，检查依赖文件排除旧存储头。用原链接输入做对照，明确 XNU source version `10063.141.1` 后，得到与原始未剥离内核逐字节相同的对照结果 `8b18e981…67b0`。
3. 将 eMMC 库换为公开头文件重编结果，重新链接并预链接。以公开头编译对象的虚表重定位符号为期望值，从两个最终 Mach-O 的段内读取 190 个实际指针，再用符号地址和原有外部绑定逐项比较。

| 样本 | 匹配数 | 槽 168 | 槽 184 |
| --- | ---: | --- | --- |
| 原 r15 | 176/190 | `doAsyncReadWrite` | `reportWriteProtection` |
| 隔离修正版 | 190/190 | `doEjectMedia` | `doAsyncReadWrite` |

【主机验证】槽号从 0 开始，不计虚表前两个 ABI 字段。失配为 168–170、172–181、184。探针模式预期不发布块设备，未观测到误调用或真实盘损坏。若后续发布存储设备，错误派发可能导致调用目标和参数不匹配。

### 修正版边界

【主机验证】`experiments/r15-acceptance-a50fefc0/corrected-v2/kernel-r15p.macho` 共 51,269,632 B，SHA-256 为 `d701eac91333749c7d5f74ac5375eb25b328df7aa9b2a96d7ba883a482015285`。9 项预链接检查通过，原存储段与审计摘要匹配。复用原诊断配置、ADT、TrustCache 和恢复 RAM 盘，在独立主机测试目录验证 DarwinBoot C 解析器和 4 份旧日志中的 15 组 MEMMAP。原包和原 58 项校验清单保持不变。

复核时在该验收目录运行 `sha256sum -c SHA256SUMS` 和 `python3 -B check_final_slots.py`。脚本针对上述两个固定样本做正反例比较。`actual_io_qualified`、`abi_qualified`、`loadable`、`runtime_qualified` 仍为 false。集成前应将上游头文件来源校验和纯虚方法逐槽比对纳入正式构建流程。无实机启动和读写结论。

## 本机 macOS 专题

【主机验证】`01cff13` 的 8 项只读分析工具测试复跑通过。`tools/macos_research/xnu_config_diff.py` 的版本表包含预设结论，不能当作对各版本系统文件的测量。

【尚未确认】研究报告没有提供覆盖所有 macOS 版本的内核、kext、dyld 缓存、launchd 和 WindowServer 逐件样本清单。也缺乏足以排除所有软件显示路径的证据。当前可确认的范围是仓库锁定的 `macos-27.3-26C5035r` 原生配置需要本板缺少的 PAC。其他版本按具体构建号另行取证。上述存储修正不解决 CPU 要求。
