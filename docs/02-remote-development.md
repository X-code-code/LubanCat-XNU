# 02 远程开发与单向同步流程

本文说明 Catintosh 如何在 Windows 主工作区与共享 Ubuntu 工作站 `<REMOTE_HOST>` 之间安全、可追溯地协作，避免双向同步覆盖或污染宿主环境。

## 1. 工作区职责划分

| 位置 | 路径 | 职责 |
| --- | --- | --- |
| Windows 主工作区 | `<LOCAL_ROOT>`（`main`） | 唯一源码真相源、文档维护、补丁审核、Git 提交、产物校验归档 |
| 远端构建根目录 | `<REMOTE_ROOT>` | 逐提交只读快照（`snapshots/<commit>`）、第三方源码缓存（`third_party/`）、独立工具链（`toolchain/`）、构建输出（`build/`、`output/`） |
| 远端研究目录 | `<REMOTE_ROOT>/research/` | 厂商 DTS 校验副本（`lubancat-dts/`）与历史调研抓取文件 |

- 【源码确认】`scripts/local/connection.ps1` 从被 `.gitignore` 排除的 `scripts/local/connection.local.ps1` 或环境变量读取连接参数（参考 `scripts/local/connection.local.ps1.example`）；配置期望身份参数后会强制核对远端主机名、用户、UID、GID 与 `$HOME`，且本地必须在干净的 `main` 分支上才允许同步与远端构建。

## 2. SSH 与免密传输

- 【主机验证】本机 OpenSSH 已配置 Ed25519 公钥认证，通过本地配置中的 SSH 别名 `<SSH_ALIAS>` 访问远端。
- 【主机验证】`scripts/local/connection.ps1` 使用 `-o StrictHostKeyChecking=yes -o ConnectTimeout=10`，禁止退回弱校验。
- 【主机验证】在 Windows PowerShell 5.1 中执行多行 Bash 脚本时，需将字符串 CRLF 转换为 LF 并通过 `tr -d '\r' | bash -s` 喂给远端 Bash，避免 `\r` 污染 shell 命令或标识符；双引号内不要直接写 Bash `$(...)`，应使用单引号 here-string（`@'...'@`）。

## 3. Git Bundle 单向源码同步

现有入口位于 `scripts/local/`（注意需 PowerShell 7；PowerShell 5.1 下可等价执行对应命令）：

1. 生成包：`git bundle create build/<nonce>.bundle HEAD`
2. 校验和上传：`scp` 上传至远端 `incoming/<nonce>.bundle`
3. 远端验签并解包：校验 SHA-256，克隆至临时目录，检出目标提交为分离 HEAD（`--detach`），移除 `origin`，原子 `mv -Tn` 放入 `snapshots/<40-hex-commit>`
4. 清理本地临时 bundle

**设计原因**：使用 Git bundle 而非 `rsync` 或双向 SFTP 镜像，可保证远端只接收已提交的历史对象，不会误覆盖本地未提交更改，同时每份构建产物（`output/<commit>/<run-id>/`）都能精确回溯到唯一提交哈希。

## 4. 远端实验改动回收机制

若在远端做了实验性修改（例如调整补丁或构建脚本），不得直接修改 `snapshots/<commit>`：

1. 在独立工作树或临时副本中修改并导出标准 `git diff` 补丁（`.patch`）。
2. 用 `scp` 拉回 Windows 主工作区，核对 SHA-256 与内容。
3. 在本机审阅、应用并提交至 `main`，再走单向 bundle 同步并重跑检查。

## 5. 资源控制与环境注入约定

每次远端编译/测试脚本开头显式导出：

```bash
export CAT_ROOT="$HOME/workspace/LubanCat-XNU"
export CUDA_VISIBLE_DEVICES=""
export MAKEFLAGS="-j6"
export CMAKE_BUILD_PARALLEL_LEVEL=6
export OMP_NUM_THREADS=4
export OPENBLAS_NUM_THREADS=4
export MKL_NUM_THREADS=4
export WORKSPACE="$HOME/workspace"
export PATH="$CAT_ROOT/toolchain/local/usr/lib/llvm-18/bin:$CAT_ROOT/toolchain/local/usr/bin:$HOME/.local/bin:$PATH"
export LD_LIBRARY_PATH="$CAT_ROOT/toolchain/local/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
```

- 默认并发 `-j6`（硬上限 `-j8`），符合 `cpuset 24-31` 与 `cpu.max 800%`。
- 禁止依赖 `~/.bashrc`、`~/.profile` 等交互式启动文件。
- 禁止使用 `sudo`、`rm -rf` 误删已有项目数据或修改系统目录。
- 所有新增第三方源码放 `third_party/`，临时包与免 sudo 解包库放 `toolchain/packages-extra/` 与 `toolchain/local-extra/`，避免污染已按 `manifests/ubuntu-noble.sha256` 校验的 `toolchain/local/`。

## 6. 产物回收与校验

远端构建结束后，在 `output/<commit>/<run-id>/` 内生成 `check.sha256`；本地拉回后逐文件比对 SHA-256。严禁将二进制镜像（`.img`、`.fd`、`.efi`、`.dtb`）、日志（`.log`）、大型源码或密钥提交进 Git（已在 `.gitignore` 中排除）。

## 7. 已知工程改进项

- 【主机验证】`scripts/local/*.ps1` 当前均带 `#requires -Version 7.0`，而当前 Windows 环境仅安装了 PowerShell 5.1。后续需决定是在本机安装 PowerShell 7，还是评估脚本兼容 5.1（注意 `scripts/local/sync-source.ps1`、`remote-build.ps1`、`download-artifacts.ps1` 本身未明显使用 PS7 独占语法，`serial-monitor.ps1` 亦同，但改动前须回归验证）。
- 【主机验证】`scripts/remote/remote-build.ps1` 中 `sha256sum` 当前硬编码打包 `check.log CatintoshProbe.efi console.dtb profile.json`；后续纳入 `edk2` 与 `board/lubancat4` 检查产物后需同步扩展校验列表。
