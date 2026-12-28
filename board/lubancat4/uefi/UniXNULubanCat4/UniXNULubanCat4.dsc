## @file
#
#  UniXNU hosted in LemonFan-maker/edk2-rk3588-lubancat4 firmware, LubanCat-4 (RK3588S).
#
#  不修改第三方上游树：本 DSC 仅定义板级叠加配置，构建脚本在树外暂存区引用
#  edk2-rk3588-lubancat4 的 LubanCat4 平台文件与 RockchipPlatformLib（保留 0.75 V
#  vdd_gpu_s0 与不覆写 eMMC pinconf 的 SdhciEmmcIoMux），并复用 uefi-orangepi5 的
#  UniXNUPlatformLib（EL2 -> EL1 降级）、UniXNUBootWdtDxe 与 UniXNUMemMapDxe。
#
#  SPDX-License-Identifier: BSD-2-Clause-Patent
#
##

[Defines]
  PLATFORM_NAME                  = UniXNULubanCat4
  PLATFORM_VENDOR                = EmbedFire
  PLATFORM_GUID                  = 8b7c4e12-5a39-4d21-9b0e-7f1a3c5d9e42
  PLATFORM_VERSION               = 0.1
  DSC_SPECIFICATION              = 0x00010019
  OUTPUT_DIRECTORY               = Build/$(PLATFORM_NAME)
  VENDOR_DIRECTORY               = Platform/$(PLATFORM_VENDOR)
  PLATFORM_DIRECTORY             = $(PLATFORM_NAME)
  SUPPORTED_ARCHITECTURES        = AARCH64
  BUILD_TARGETS                  = DEBUG|RELEASE
  SKUID_IDENTIFIER               = DEFAULT
  FLASH_DEFINITION               = Silicon/Rockchip/RK3588/RK3588.fdf
  RK_PLATFORM_FVMAIN_MODULES     = UniXNULubanCat4.Modules.fdf.inc

  DEFINE RK_RTC8563_ENABLE = TRUE

!include Silicon/Rockchip/RK3588/RK3588SPlatform.dsc.inc

[LibraryClasses.common]
  RockchipPlatformLib|Platform/EmbedFire/LubanCat4/Library/RockchipPlatformLib/RockchipPlatformLib.inf
  Rk806Lib|Silicon/Rockchip/Library/SpiLib/RK806.inf

  # TF-A 与 U-Boot 均在 EL2 进入固件；DarwinBoot 仅支持从 EL1 移交 XNU。
  ArmPlatformLib|$(PLATFORM_DIRECTORY)/Library/UniXNUPlatformLib/UniXNUPlatformLib.inf

  UniXNULib|UniXNUPkg/Library/UniXNULib/UniXNULib.inf

[BuildOptions]
  *_CLANGDWARF_*_CC_FLAGS = -Wno-error=tautological-constant-out-of-range-compare -Wno-error=sometimes-uninitialized -Wno-error=non-literal-null-conversion -Wno-error=c23-extensions -Wno-error=shift-negative-value

[PcdsFixedAtBuild.common]
  # SMBIOS / 固件标识
  gRockchipTokenSpaceGuid.PcdPlatformName|"LubanCat-4 (UniXNU)"
  gRockchipTokenSpaceGuid.PcdPlatformVendorName|"EmbedFire"
  gRockchipTokenSpaceGuid.PcdFamilyName|"LubanCat"
  gRockchipTokenSpaceGuid.PcdProductUrl|"https://lubancat.embedfire.com/"
  gRockchipTokenSpaceGuid.PcdBoardName|"LubanCat4"
  gRockchipTokenSpaceGuid.PcdBoardVendorName|"EmbedFire"
  gRockchipTokenSpaceGuid.PcdDeviceTreeName|"rk3588s-lubancat-4"

  # 关闭大地址优先加载，避免 RtkUndiDxe 链接在 0x180000000 切碎 4 GiB 以上连续内存段。
  gEfiMdeModulePkgTokenSpaceGuid.PcdImageLargeAddressLoad|FALSE

  # I2C / PMIC / RTC（与 edk2-rk3588-lubancat4 LubanCat4.dsc.inc 一致，移除 0x22 FUSB302）
  gRockchipTokenSpaceGuid.PcdI2cSlaveAddresses|{ 0x42, 0x43, 0x51, 0x11 }
  gRockchipTokenSpaceGuid.PcdI2cSlaveBuses|{ 0x0, 0x0, 0x0, 0x7 }
  gRockchipTokenSpaceGuid.PcdI2cSlaveBusesRuntimeSupport|{ FALSE, FALSE, TRUE, FALSE }
  gRockchipTokenSpaceGuid.PcdRk860xRegulatorAddresses|{ 0x42, 0x43 }
  gRockchipTokenSpaceGuid.PcdRk860xRegulatorBuses|{ 0x0, 0x0 }
  gRockchipTokenSpaceGuid.PcdRk860xRegulatorTags|{ $(SCMI_CLK_CPUB01), $(SCMI_CLK_CPUB23) }
  gPcf8563RealTimeClockLibTokenSpaceGuid.PcdI2cSlaveAddress|0x51
  gRockchipTokenSpaceGuid.PcdRtc8563Bus|0x0

  # Combo PIPE PHY / USB / DP
  gRK3588TokenSpaceGuid.PcdComboPhy0Switchable|TRUE
  gRK3588TokenSpaceGuid.PcdComboPhy2Switchable|TRUE
  gRK3588TokenSpaceGuid.PcdComboPhy0ModeDefault|$(COMBO_PHY_MODE_PCIE)
  gRK3588TokenSpaceGuid.PcdComboPhy2ModeDefault|$(COMBO_PHY_MODE_USB3)
  gRK3588TokenSpaceGuid.PcdUsbDpPhy0Supported|TRUE
  gRockchipTokenSpaceGuid.PcdMassStorageModeSupported|FALSE
  gRK3588TokenSpaceGuid.PcdDp0LaneMux|{ 0x2, 0x3 }

  # GMAC / Fan / I2S / Display
  gRK3588TokenSpaceGuid.PcdGmac1Supported|TRUE
  gRK3588TokenSpaceGuid.PcdGmac1TxDelay|0x1b
  gRK3588TokenSpaceGuid.PcdHasOnBoardFanOutput|TRUE
  gRK3588TokenSpaceGuid.PcdI2S0Supported|TRUE
  gRK3588TokenSpaceGuid.PcdDisplayConnectors|{CODE({
    VOP_OUTPUT_IF_HDMI0,
    VOP_OUTPUT_IF_DP0
  })}

  # UniXNU 引导管理器自身日志级别：DEBUG_INFO
  gUniXNUPkgTokenSpaceGuid.PcdUniXNUDebugLevel|0x00000040

[Components.common]
  Platform/EmbedFire/LubanCat4/AcpiTables/AcpiTables.inf {
    <BuildOptions>
      *_CLANGDWARF_AARCH64_ASLDLINK_FLAGS = -Wl,--sort-section=name
  }

  Platform/EmbedFire/LubanCat4/DeviceTree/Vendor.inf
  Platform/EmbedFire/LubanCat4/DeviceTree/Mainline.inf
  $(VENDOR_DIRECTORY)/Drivers/LogoDxe/LogoDxe.inf

  # 使用 UefiDebugLibStdErr 将日志路由至 ConOut / 串口，与 uefi-orangepi5 一致。
  # Rockchip.dsc.inc 全局绑定 EmbeddedPkg/Library/FdtLib，而 UniXNU 使用 MdePkg/Library/BaseFdtLib，故按模块覆盖。
  UniXNUPkg/Application/UniXNU/UniXNU.inf {
    <LibraryClasses>
      DebugLib|MdePkg/Library/UefiDebugLibStdErr/UefiDebugLibStdErr.inf
      FdtLib|MdePkg/Library/BaseFdtLib/BaseFdtLib.inf
  }
  UniXNUPkg/Driver/UniXNUDxe/UniXNUDxe.inf {
    <LibraryClasses>
      DebugLib|MdePkg/Library/UefiDebugLibStdErr/UefiDebugLibStdErr.inf
      FdtLib|MdePkg/Library/BaseFdtLib/BaseFdtLib.inf
  }
  DarwinBootPkg/Driver/DarwinBoot.inf {
    <LibraryClasses>
      DebugLib|MdePkg/Library/UefiDebugLibStdErr/UefiDebugLibStdErr.inf
      FdtLib|MdePkg/Library/BaseFdtLib/BaseFdtLib.inf
  }

  $(PLATFORM_DIRECTORY)/BootWdt/UniXNUBootWdtDxe.inf {
    <LibraryClasses>
      FdtLib|MdePkg/Library/BaseFdtLib/BaseFdtLib.inf
  }
  $(PLATFORM_DIRECTORY)/MemMap/UniXNUMemMapDxe.inf
