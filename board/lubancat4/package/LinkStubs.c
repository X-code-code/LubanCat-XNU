// SPDX-License-Identifier: BSD-2-Clause-Patent
// 无 eMMC 驱动时，SoC 公共补丁 rk3588-root-trust.patch 引用的 root-trust 钩子定义。
//
// SoC 系列补丁无条件给 bsd_init.c 增加 native_emmc_root_trusted(dev_t) 调用；该符号在
// UniXNU-evb10 由 package/Rk3588Emmc 提供。本板当前不构建 Rk3588Emmc（见 board.toml
// archives 与 package/README.md），没有 eMMC 驱动就绝不担保 root。
//
// 这里的定义是 WEAK 的“无驱动拒绝”语义：
//   - 返回 0，bsd_init 保持 require_rootauth = TRUE，未密封的 root 仍按原逻辑被拒绝；
//   - 不是伪造 root 已验证，也不改变任何校验/签名逻辑；
//   - 将来若 CONFIG_XNU_EXTRA_LD_ARCHIVES force-load 了真实 libRk3588Emmc.a，其强定义
//     native_emmc_root_trusted 会覆盖本弱定义，无需修改内核源码。
//
// 参考先例：UniXNU-opi5plus/package/LinkStubs.c（同为无 eMMC 模块的 RK3588 板）。
#include <stdint.h>

#define STUB __attribute__((weak))

// Darwin 64 位内核 ABI 的 dev_t 是 int32_t；不依赖 SDK 头文件。
int native_emmc_root_trusted(int32_t dev);
STUB int native_emmc_root_trusted(int32_t dev)
{
  (void)dev;
  return 0;
}
