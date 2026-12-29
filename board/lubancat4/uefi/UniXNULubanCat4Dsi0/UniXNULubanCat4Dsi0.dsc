## @file
#
#  UniXNU + MIPI DSI0 (Embedfire EBF410173V1RQ / H7001B40-V4, 1024x600@60Hz)
#  hosted in LemonFan-maker/edk2-rk3588-lubancat4 firmware, LubanCat-4 V1.
#
#  隔离副本：不修改 UniXNULubanCat4.dsc 或 third_party/；仅在构建脚本暂存区注入
#  EmbedfireDsi0Panel.c（真实实机 /proc/device-tree 参数），产出独立 uefi-launcher-dsi0.img。
#
#  SPDX-License-Identifier: BSD-2-Clause-Patent
#
##

[Defines]
  PLATFORM_NAME                  = UniXNULubanCat4Dsi0
  PLATFORM_VENDOR                = EmbedFire
  PLATFORM_GUID                  = 5c2e9f14-71a8-4b63-9d0c-3e8a6f42b719
  PLATFORM_VERSION               = 0.1
  DSC_SPECIFICATION              = 0x00010019
  OUTPUT_DIRECTORY               = Build/$(PLATFORM_NAME)
  VENDOR_DIRECTORY               = Platform/$(PLATFORM_VENDOR)
  PLATFORM_DIRECTORY             = $(PLATFORM_NAME)
  SUPPORTED_ARCHITECTURES        = AARCH64
  BUILD_TARGETS                  = DEBUG|RELEASE
  SKUID_IDENTIFIER               = DEFAULT
  FLASH_DEFINITION               = Silicon/Rockchip/RK3588/RK3588.fdf
  RK_PLATFORM_FVMAIN_MODULES     = UniXNULubanCat4Dsi0.Modules.fdf.inc

  DEFINE RK_RTC8563_ENABLE = TRUE

!include Silicon/Rockchip/RK3588/RK3588SPlatform.dsc.inc

[LibraryClasses.common]
  RockchipPlatformLib|$(PLATFORM_DIRECTORY)/Library/RockchipPlatformLib/RockchipPlatformLib.inf
  Rk806Lib|Silicon/Rockchip/Library/SpiLib/RK806.inf

  # TF-A 与 U-Boot 均在 EL2 进入固件；DarwinBoot 仅支持从 EL1 移交 XNU。
  ArmPlatformLib|$(PLATFORM_DIRECTORY)/Library/UniXNUPlatformLib/UniXNUPlatformLib.inf

  UniXNULib|UniXNUPkg/Library/UniXNULib/UniXNULib.inf

[BuildOptions]
  *_CLANGDWARF_*_CC_FLAGS = -Wno-error=tautological-constant-out-of-range-compare -Wno-error=sometimes-uninitialized -Wno-error=non-literal-null-conversion -Wno-error=c23-extensions -Wno-error=shift-negative-value

[PcdsFixedAtBuild.common]
  # SMBIOS / 固件标识
  gRockchipTokenSpaceGuid.PcdPlatformName|"LubanCat-4 V1 DSI0 (UniXNU)"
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

  # GMAC / Fan / I2S / Display（将 MIPI0 置首，保留 HDMI0/DP0 以便后续外接）
  gRK3588TokenSpaceGuid.PcdGmac1Supported|TRUE
  gRK3588TokenSpaceGuid.PcdGmac1TxDelay|0x1b
  gRK3588TokenSpaceGuid.PcdHasOnBoardFanOutput|TRUE
  gRK3588TokenSpaceGuid.PcdI2S0Supported|TRUE
  gRK3588TokenSpaceGuid.PcdDisplayRotationDefault|0
  gRK3588TokenSpaceGuid.PcdDisplayConnectors|{CODE({
    VOP_OUTPUT_IF_MIPI0,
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
