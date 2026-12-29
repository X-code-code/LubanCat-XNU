# 23 · 可复现主机检查、自动化回归与资源/错误传播校验

日期：2026-12-29  
范围：纯主机侧默认 `make check`、资源校验、错误传播与构建脚本清理边界；未连接开发板。

## 1. 默认 `make check` 的自包含化

此前 `make check` 依赖调用者预先导出 `CAT_ROOT`、`OUT`、`PATH`（含 `toolchain/local/usr/bin`）和 `LD_LIBRARY_PATH`（`fdtget` 需要项目内 `libfdt.so.1`），且 `prepare-tools.sh`/`check-profile.py`/`test-storage.sh` 需要已存在的 `OUT` 目录；否则默认检查会在 `check-board.py` 的 `fdtget` 或 `OUT:?` 处中断。本轮修改 `Makefile`：

- `CAT_ROOT ?= $(HOME)/workspace/LubanCat-XNU`、`OUT ?= $(CURDIR)/build/check` 并 `export`；
- 自动把 `$(CAT_ROOT)/toolchain/local/usr/lib/llvm-18/bin`、`toolchain/local/usr/bin`、`toolchain/local-extra/usr/bin` 放到 `PATH` 前部，把 `toolchain/local/usr/lib/x86_64-linux-gnu` 与 `toolchain/local-extra/usr/lib/x86_64-linux-gnu` 放到 `LD_LIBRARY_PATH`；
- 检查开始先 `mkdir -p "$$OUT"`；
- 保留并核对所有检查步骤顺序：`check-resources.sh` → `check-env.sh` → `prepare-tools.sh --check` → `check-vendor.sh` → `fetch-upstream.sh --check` → shell 语法检查 → `python3 -B -m unittest discover -s tests -v` → `check-profile.py` → **`board/lubancat4/scripts/check-board.py`** → `test-storage.sh` → `test-arm64.sh` → `PASS Catintosh host checks`。

【主机验证】在干净环境中执行（显式清除 `CAT_ROOT`/`OUT`/`LD_LIBRARY_PATH`/`MAKEFLAGS`）：

```bash
env -u CAT_ROOT -u OUT -u LD_LIBRARY_PATH -u MAKEFLAGS make check
```

返回码 `0`，输出确认：

- `PASS resource checks`，cgroup 值读取为 `cpu.max = 800000 100000`、`cpu.weight = 50`、`io.weight = default 50` 等；
- 18 个上游仓库和 4 个 DTS 校验 `OK`；
- 第 6 轮提交时为 `Ran 36 tests ... OK`；加入第 7/8 轮测试后的最终全量回归为 `Ran 51 tests in 1.040s ... OK`（新增完整链接输入校验测试后）；
- Orange Pi 5 参考配置解析 `PASS`（78 项补丁）；
- `board/lubancat4`：`PASS board/lubancat4 TOML invariants`、DTS 拓扑与 ADT UART2 校验 `PASS`、`PASS UniXNU lubancat4 resolve`（`arm64`/4096/`ipados-17.7.11-21H461`/71 项补丁）；
- `PASS emmc/test-emmc-host`、`PASS emmc/test-root-manifest`、`PASS nvme/test-nvme-host`、`PASS nvme/test-root-manifest`、`PASS nvme/test-pcie-windows`；
- `PASS console DTB`、`PASS AArch64 ELF object`、`PASS ARM64 UEFI PE32+ and Mach-O object headers`；
- `PASS Catintosh host checks`。

完整日志保存在远端 `experiments/r2/logs/make-check-clean.log`（未进入 Git）。

## 2. `check-board.py` 默认检查与错误传播

- 【主机验证】`tests/test_automation.py::MakefileChecks.test_default_check_has_required_steps` 逐项断言 `Makefile` 包含 `board/lubancat4/scripts/check-board.py`、`unittest`、`check-profile.py`、`test-storage.sh`、`test-arm64.sh` 且顺序正确；同时断言 `CAT_ROOT ?=`、`OUT ?=`、`LD_LIBRARY_PATH` 和 `mkdir -p "$$OUT"` 存在。
- 【主机验证】错误传播测试：
  - `MakefileChecks.test_make_failure_propagates` 以错误 `CAT_EXPECTED_UID=999999` 运行 `make check`，断言首个资源检查失败后 make 返回非零且 stderr 包含 `unexpected uid`；
  - `MakefileChecks.test_check_board_propagates_failure` 以不存在 `CAT_ROOT=/nonexistent-cat-root` 运行 `board/lubancat4/scripts/check-board.py`，断言先输出 TOML 不变量 `PASS` 后因 DTS/依赖缺失返回非零（不会把子步骤失败吞掉）；
  - `BuildScriptGuards.test_shell_scripts_syntax` 对所有 `scripts/remote/*.sh` 与 `scripts/board/*.sh` 执行 `bash -n`，语法错误会被 Makefile 的循环 `|| exit 1` 捕获。
- 【主机验证】`scripts/remote/check-resources.sh` 原有 `[[ ... ]]` 链对不匹配的说明不足，且 `CAT_PROJECT_BYTES_LIMIT` 未校验数字；本轮加固：
  - 身份字段（host/user/uid/gid/group/HOME）不匹配时给出实际/期望值并非零退出；
  - 从 `/proc/self/cgroup` 验证实际路径位于 `/user.slice/user-<uid>.slice/`，不可读 cgroup 文件明确报错；
  - `CAT_PROJECT_BYTES_LIMIT` 必须是正整数十进制字节数（拒绝 `abc`、`0`、`-1`、算术注入形式的 `1;id`），超预算返回非零并输出实际/上限；
  - 成功时输出 `PASS resource checks`。
  - 反例测试 `tests/test_automation.py::ResourceChecks` 覆盖 6 类身份不匹配、cgroup 值不匹配、4 类非法上限、超预算；正向验证资源值并确认 `PASS resource checks`。

## 3. 构建脚本清理边界与可复现构建记录

- 【主机验证】`scripts/remote/build-xnu-llvm.sh` 此前直接 `rm -rf "$WORK"`，而 `LLVM_WORK` 可通过环境变量覆盖；本轮在任何解压/清理之前用 `realpath -m` 约束 `LLVM_WORK` 必须位于 `$(CAT_ROOT)/build/` 之下、不等于 `build` 本身且不是符号链接，否则退出码 `2` 并拒绝执行；`tests/test_automation.py::BuildScriptGuards.test_llvm_work_must_stay_under_build` 覆盖 `/tmp`、`$CAT_ROOT/build`、`$CAT_ROOT/build/../escape` 与正常 `--help`。
- 【主机验证】第 2 轮的真实 XNU bootstrap 编译环境已在 `docs/19` 记录：定制 `clang-24`、`MAKEFLAGS` 覆盖 `XCRUN/HOST_CODESIGN/HOST_OS_VERSION/PLUTIL`、实验树 `doconf` 的 `tcsh` shebang 适配、`.cache/linux` 精确源码预填充，以及 `scripts/remote/verify-xnu-bootstrap.py` 的 1,010 对象/1,010 编译记录核对；这些是主机环境适配，不改写 `third_party/UniXNU` 源码。
- 【尚未确认】完整 `XNU_BOOTSTRAP=0` 内核链接仍受第 2 轮记录的 `_native_emmc_root_trusted` 配置/补丁不一致及 `libpthread`/`corecrypto-2023` 真实源码缺失阻塞；本轮未伪造任何输入或桩。

## 4. 复现命令

```bash
# 默认检查（不需要预先设置 CAT_ROOT/OUT/LD_LIBRARY_PATH/MAKEFLAGS）
make check

# 只跑自动化测试
CAT_ROOT=/home/lzx/workspace/LubanCat-XNU python3 -B -m unittest discover -s tests -v

# 单独验证资源脚本错误传播
CAT_EXPECTED_UID=999999 bash scripts/remote/check-resources.sh; echo "rc=$?"
CAT_PROJECT_BYTES_LIMIT='1;id' bash scripts/remote/check-resources.sh; echo "rc=$?"
```
