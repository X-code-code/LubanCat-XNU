# 变更记录

## 2026-12-28

- 完成纯软件接管与远端环境、cgroup v2 隔离及 18 个上游仓库 / 4 个野火 DTS 核验。
- 新增 `LemonFan-maker/edk2-rk3588-lubancat4` 深度研究文档（`docs/10-lubancat-edk2-research.md`）。
- 新增无 `sudo` 补充包清单 `manifests/ubuntu-noble-extra.sha256`（14 个 `.deb`）与 EDK2 构建脚本 `scripts/remote/build-edk2-lubancat4.sh`；完成 `LubanCat4` `DEBUG` UEFI 固件交叉编译及 FV/FIT/339 个 PE32+ AArch64 模块结构校验（`docs/11-edk2-build.md`）。
- 新增 `scripts/remote/check-xnu-linux-toolchain.sh` 与 `scripts/remote/build-xnu-linux-tools.sh`；无 `sudo` 编译并冒烟验证除定制 Clang 外的全部 UniXNU Linux 工具链（`lzfse`、`iig-port`、`libdispatch`、`cctools-port/ld64-956.6`、`mig`、`xnu-host-cc` 及垫片），记录 `docs/12-xnu-linux-toolchain.md`。
- 建立符合 `UniXNU` schema v2 的 `board/lubancat4/` 草稿板级目录（保留 `console.dts`），通过 TOML 不变量、DTS 拓扑编译及 `UniXNU` 离线解析（71 项补丁），记录 `docs/13-lubancat-board-port.md`。
- 补齐 `docs/01`–`docs/09` 中文技术研究文档并更新 `README.md`、`ROADMAP.md`、`PROJECT_STATUS.md`。
- 初始化 Catintosh 主工作区、安全约定和阶段路线。
