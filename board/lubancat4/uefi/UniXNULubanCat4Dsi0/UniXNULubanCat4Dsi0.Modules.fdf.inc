## @file
#
#  Main firmware volume module list for UniXNU LubanCat-4 V1 DSI0 build.
#
#  SPDX-License-Identifier: BSD-2-Clause-Patent
#
##

  INF RuleOverride = ACPITABLE Platform/EmbedFire/LubanCat4/AcpiTables/AcpiTables.inf
  INF RuleOverride = DTB Platform/EmbedFire/LubanCat4/DeviceTree/Vendor.inf
  INF RuleOverride = DTB Platform/EmbedFire/LubanCat4/DeviceTree/Mainline.inf
  INF $(VENDOR_DIRECTORY)/Drivers/LogoDxe/LogoDxe.inf

  INF UniXNUPkg/Application/UniXNU/UniXNU.inf
  INF UniXNUPkg/Driver/UniXNUDxe/UniXNUDxe.inf
  INF DarwinBootPkg/Driver/DarwinBoot.inf

  INF $(PLATFORM_DIRECTORY)/BootWdt/UniXNUBootWdtDxe.inf
  INF $(PLATFORM_DIRECTORY)/MemMap/UniXNUMemMapDxe.inf
