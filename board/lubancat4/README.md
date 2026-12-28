# LubanCat-4 板级适配雏形（Catintosh）

本目录遵循 `UniXNU` `schema_version = 2` 设备仓库结构，同时保留现有 `console.dts` 供仓库顶层 `make check`（`test-arm64.sh`）回归使用。

- **当前状态**：草稿（`example = true`），**零实机验证**。
- **未确认的硬件参数**：
  - `memory@0` 与 `payload.dram_size` 为 `0x0`（未知占位，待 UEFI `MEMMAP:` 实机输出）
  - `[userdata]` LBA 范围未填写（待实机确认真实 eMMC 字节容量与逻辑扇区大小）
  - 硬件修订版（`LubanCat-4` vs `LubanCat-4 V1`）未确认
  - `vop@fdd90000` / `hdmi@fde80000` / `mmc@fe2c0000` / `gpu@fb000000` 均保持 `disabled`

## 离线检查

```bash
python3 -B board/lubancat4/scripts/check-board.py
```

详细设计与源码依据见 [docs/13-lubancat-board-port.md](../../docs/13-lubancat-board-port.md)。
