# 18 · XNU 完整工作树与 71 项补丁逐项重放验证

日期：2026-12-29  
范围：纯主机侧（Windows 主工作区 + Ubuntu 编译工作站），未连接、未重启、未烧录开发板。

## 结论摘要

- 【主机验证】锁定 XNU 版本 `d8b80295118ef25ac3a784134bcf95cd8e88109f`（`xnu-10063.141.1`）在独立新目录中从本地 bundle 恢复出完整跟踪树：`5,178` 个索引条目、`5,178` 个实际文件、`73,743,277` 字节，树 ID `4a516c20160a996d0fc79a9d039c4c41450032b1`，起始 `git status` 干净，`git fsck --full --strict` 退出码 `0`，逐文件 Git blob 校验 `0` 个不一致。
- 【主机验证】UniXNU 真实解析器（`unixnu defconfig` + `unixnu status --json`）复算结果：
  - LubanCat-4（本板草稿）：**71 项**，层分布 `arch=56`、`soc=12`、`os=3`、`device=0`；
  - Orange Pi 5（参考板）：**78 项**，层分布 `arch=56`、`soc=12`、`os=3`、`device=7`。
- 【主机验证】LubanCat-4 71 项补丁在完整干净树上按真实顺序逐项重放：**实际成功 71/71**，首个失败点：**无**，未运行：**0**，模糊匹配（fuzz）：**0**，偏移命中的 hunk：**50**（23 个补丁，最大绝对偏移 800 行），无 `.rej`/`.orig`、无未声明的意外文件、无不相关路径变更。
- 【主机验证】独立第二次从干净树重放 71 项得到相同最终内容：完整工作树哈希 `268f41a179d62de35779adf64a33f65955e03a6de3f1639a6292857566b83802` 一致，`git diff --binary` 摘要 `67b9f2a98ebbf90094e16452612eddce206e6a9ddbac88aabfdb34c6aecbfc74` 一致，`git status --porcelain` 一致。这里只证明“补丁应用后的内容相同”，**不代表完整内核构建已可复现**（见第 2 轮）。
- 【主机验证】Orange Pi 5 参考系列前 71 项的路径、层与 SHA-256 与本板 71 项逐项一致；其后追加 7 个设备层补丁（不是替换），参考系列 78/78 也能在独立树中应用成功。7 个追加补丁并非彼此独立：其中多个共同修改 `bsd/kern/kern_exec.c` 等文件，顺序仍由参考板 series 固定。

## 源码树状态核查

| 项目 | 结果 |
| --- | --- |
| 上游仓库 / 修订 | `apple-oss-distributions/xnu`，`d8b80295118ef25ac3a784134bcf95cd8e88109f`（`xnu-10063.141.1`） |
| 现有 `third_party/xnu-ipados` | 保持原样未修改；浅克隆边界为 `d8b8029...`，`partialclonefilter=blob:none`，稀疏检出，`5,178` 个索引条目 |
| 本地 bundle | `incoming/xnu-d8b80295118ef25ac3a784134bcf95cd8e88109f.bundle`，`18,117,880` B，SHA-256 `56ba2e52bb1144b3b211e07a944f6144102f77bbe0f3641283aefededb2657d1` |
| 新工作树 | 远端 `experiments/r1/verify-script-test2/xnu-full`，`101 MiB`（含 `.git` `19 MiB`），未复用或改写旧稀疏树 |
| 起始树状态 | HEAD `d8b8029...`；tree `4a516c20160a996d0fc79a9d039c4c41450032b1`；`5178` 文件；`73,743,277` B；`git status` 干净；`git fsck --full --strict` rc=0；逐文件 blob 校验 0 不一致 |
| 历史完整性 | bundle 不携带父提交 `2c2f96dc...`，新树按浅克隆边界记录该限制；**树与全部 blob 完整**，但远端 git 历史不是全量历史 |

说明：`third_party/xnu-ipados` 仍为原稀疏/部分克隆状态，不用于补丁验证的写操作；本轮所有重放均在独立新目录中进行。

## 真实解析器与补丁顺序

入口：`scripts/remote/verify-xnu-patches.py`。脚本不修改原始 `third_party` 仓库，在 `--out` 的新目录下分别暂存 UniXNU、SoC 仓库、板级仓库与所选组件，然后调用 UniXNU 自身的 `defconfig` 与 `status --json` 取得 `patch_order`；脚本另用独立 series 解析器复核两者逐项一致后才应用补丁。

层计数由实际 series 顺序统计，不是数行或猜文件名：

| 层 / 来源 series | LubanCat-4 | Orange Pi 5 |
| --- | ---: | ---: |
| `arch:patches/xnu/series` | 56 | 56 |
| `soc:patches/xnu/series`（含该 series 引用的 2 个 `arch:` 补丁） | 12 | 12 |
| `os:patches/xnu/series`（`zzz-boot-progress` + 2 个 XnuPrelink 补丁） | 3 | 3 |
| `device:patches/xnu/series` | 0（空注释文件） | 7 |
| 合计 | **71** | **78** |

逐项顺序、来源层、文件、SHA-256、修改范围、退出码、偏移、模糊匹配和耗时见：
- 本板清单：[manifests/xnu-patches-lubancat4.tsv](../manifests/xnu-patches-lubancat4.tsv)
- 参考板清单：[manifests/xnu-patches-orangepi5-reference.tsv](../manifests/xnu-patches-orangepi5-reference.tsv)

## 逐项应用结果

- 应用工具与 UniXNU 实际准备步骤一致：`git apply`（严格上下文，不做 fuzz）；每项先 `git apply --check --verbose`，再 `git apply --verbose`。
- 退出码全部为 `0`；71/71 成功；首个失败点无；失败后应停止并标记未运行的逻辑已实现并保留，但本轮没有触发，未运行数 `0`。
- 修改范围统计：共 76 个唯一被修改/新增文件（109 次文件内 patch 命中，多补丁重叠文件如 `bsd/kern/bsd_init.c`、`bsd/kern/kern_exec.c`、`osfmk/arm64/start.s` 等）；最终 `74` 个修改 + `2` 个新增（`bsd/kern/source_pthread_bootstrap.c`、`osfmk/kern/boot_progress.h`），新增文件均来自补丁声明；补丁总增量 `+3211 / -95` 行（含新文件）。
- 应用后检查：`git status --porcelain` 共 76 项（无删除）；`*.rej` / `*.orig` 扫描为 0；未跟踪文件集合等于补丁声明的新文件集合，意外文件为 0；最终变更路径集合与所有补丁触碰路径集合完全一致，不相关路径变更为 0。
- 耗时：单次 71 项 check+apply 约 `0.26 s`（不含首次 bundle 解包与解析器暂存；逐项耗时记录在清单 `seconds` 列）。

### 偏移命中（无 fuzz）

以下 23 个补丁的 50 个 hunk 通过偏移匹配成功；`git apply` 未放宽上下文，fuzz 全为 0。最大的偏移出现在最后几个 OS 层补丁，属于前面多轮补丁造成行号漂移，不是静默丢补丁：

| 顺序 | 补丁 | 偏移 hunk（文件#hunk:偏移） |
| ---: | --- | --- |
| 9 | mockfs-intermediate-lookup | mockfs_vnops.c#1:-5 |
| 11 | mockfs-statfs | mockfs_vfsops.c#1:-59, #2:-59 |
| 13 | mockfs-typed-allocation | mockfs_fsnode.c#1:+1, #2:+7 |
| 23 | native-text-fixup | ubc_subr.c#1:+25 |
| 26 | native-union-lower-directory | vfs_lookup.c#1:+11 |
| 32 | non-apple-pmap-field | pmap.h#1:+5 |
| 34 | offline-component-load-probes | bsd_init.c#2:+6 |
| 35 | offline-legacy-start | bsd_init.c#1:-59 |
| 36 | offline-native-gpu-broker | bsd_init.c#1:-1 |
| 39 | offline-owner-root-binding-audit | bsd_init.c#1:+65, #2:+65 |
| 40 | offline-owner-root-crypto-probe | bsd_init.c#1:+70 |
| 41 | offline-owner-systemos-mount | kern_exec.c#3..7:+5 |
| 42 | offline-owner-z-air-init | kern_exec.c#1:+9 |
| 44 | pgz-aligned-validation | zalloc.c#1:+3 |
| 51 | zzwb-native-sandbox-grant-set-properties | IOUserClient.cpp#1:-12, #2:-12 |
| 53 | zzy-native-gpu-addon-mount | kern_exec.c#1:+3, #2:+5 |
| 54 | zzy-staged-system-apps | kern_exec.c#1:+5, #2:+5 |
| 55 | zzyb-native-cryptex-os-view | kern_exec.c#1:-1, #2:-1 |
| 58 | sheng-platform-power | bsd_init.c#1:+85 |
| 66 | rk3588-root-trust | bsd_init.c#1:-6 |
| 67 | rk3588-cpu-idle | processor.c#1:+2 |
| 68 | rk3588-wc-batch-flush | pmap.c#1..3:+12 |
| 69 | zzz-boot-progress | bsd_init.c#2..6: +2/+2/+2/+2/+16；kern_exec.c#3..6:+793/+793/+800/+800；sleh.c#2..4:-1/+2/+2；kern_exit.c#2..4:-5/-4/-1 |

## 两次独立重放比较

| 比较项 | 重放 A | 重放 B | 是否一致 |
| --- | --- | --- | --- |
| 成功数 | 71/71 | 71/71 | 是 |
| 完整工作树哈希（含未跟踪新增文件，按路径/模式/内容） | `268f41a1...7566b83802` | 同左 | **是** |
| `git diff --binary` SHA-256 | `67b9f2a9...c6aecbfc74` | 同左 | **是** |
| `git status --porcelain` | 76 项（74 M + 2 ??） | 同左 | **是** |

## 与 Orange Pi 5 参考系列的差异

- 前 71 项完全相同：路径、层、SHA-256 逐项一致。
- 参考板在第 71 项之后追加 7 个设备层补丁；没有移除或重排本板的 71 项：

| 参考顺序 | 设备层补丁 | SHA-256 前 12 位 | 大小 (B) | 触碰文件 | +/- |
| ---: | --- | --- | ---: | --- | --- |
| 72 | `orangepi5-nvme-personality.patch` | `c56ff19b2f19` | 1,147 | `iokit/KernelConfigTables.cpp` | +14 / -0 |
| 73 | `evb10-exit-trace.patch` | `8c98cad5b668` | 402 | `bsd/kern/kern_exit.c` | +7 / -0 |
| 74 | `evb10-mmap-grant.patch` | `cf1f53fabfa5` | 521 | `bsd/kern/kern_mman.c` | +9 / -0 |
| 75 | `evb10-thread-sample.patch` | `40f83704f0f1` | 34,134 | `osfmk/kern/bsd_kern.c` | +798 / -0 |
| 76 | `evb10-userland-mounts.patch` | `d2ee39ad48d5` | 102,419 | `bsd/kern/kern_exec.c` | +2342 / -0 |
| 77 | `evb10-vc-mirror.patch` | `c4e7d7d98f32` | 1,770 | `osfmk/console/serial_console.c`、`pexpert/arm/pe_init.c` | +23 / -1 |
| 78 | `opi5-launchd-test.patch` | `fd73381e8243` | 3,986 | `bsd/kern/kern_exec.c` | +25 / -1 |

- 这 7 个文件虽数量为 7，但它们共同触及 7 个文件（其中 `kern_exec.c` 被 2 个补丁先后修改），不能把它们当作 7 个互不相干、可任意重排的独立补丁。
- 参考板 78 项在独立树上同样 78/78 应用成功（偏移 52 个 hunk，fuzz 0）；这是参考板结果，**不能替代 LubanCat-4 的实机或构建结论**。

## 复现方法

在 Ubuntu 工作站上对当前快照执行（输出目录必须不存在或为空）：

```bash
CAT_ROOT=/home/lzx/workspace/LubanCat-XNU
SNAP=/home/lzx/workspace/LubanCat-XNU/snapshots/<本提交rev>
python3 "$SNAP/scripts/remote/verify-xnu-patches.py" \
  --cat-root "$CAT_ROOT" \
  --board-dir "$SNAP/board/lubancat4" \
  --out /home/lzx/workspace/LubanCat-XNU/experiments/r1/<新运行目录> \
  --replay-reference
```

产物位于 `--out`：`report.json`（完整记录）、`summary.txt`、`patches-lubancat4.tsv`、`patches-orangepi5.tsv`、`xnu-full/`、`replay-lubancat4-a/`、`replay-lubancat4-b/`、`replay-orangepi5/`。本轮完整原始报告保存在本机忽略目录 `output/r1-verify-20261229/`，未提交大日志与大产物。

## 首个未解决项与下一步

- 首个未解决问题：**无补丁应用层面阻碍**（71/71 成功）。下一层阻碍在真实编译：需要把干净树推进到 UniXNU 的真实 XNU 构建入口，并核实定制 Clang 24 是否实际被调用（第 2 轮）。
- UniXNU 准备步骤中的 `scripts/prepare-xnu-source.py` 需要联网从 Apple 旧 tag 恢复 `iokit/DriverKit` 头文件，本轮未执行；它属于构建输入准备，不影响补丁本身的应用结论，第 2 轮再核查其缓存与可达性。
- 本轮只证明了“补丁可应用、内容可重复”；尚未证明“对象可生成、内核可链接、载荷可打包、虚拟机可运行、实机可启动”。

## 本轮涉及的底层原理

`git apply` 与 GNU patch 不同：它默认不做模糊匹配（fuzz），但允许 hunk 在目标文件中发生行号偏移（offset），只要原始上下文行能精确匹配。因此“偏移 800 行仍成功”说明补丁引用的上下文在目标文件里确实存在且未被改坏，只是前面补丁插入/删除了大量行导致位置移动；它既不是静默跳过，也不等于补丁语义正确。补丁序列的最终内容可重复，也必须再由真实编译器与对象/链接检查确认语义可构建。
