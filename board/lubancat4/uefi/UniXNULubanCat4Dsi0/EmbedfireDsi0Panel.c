/** @file
 *
 *  Embedfire LubanCat-4 V1 7-inch MIPI DSI0 panel driver (EBF410173V1RQ / H7001B40-V4).
 *
 *  全部时序、初始化序列、GPIO 与 PWM2 背光参数来自运行中开发板
 *  /proc/device-tree 只读导出（output/dsi0-baseline-20261229/dsi0-dt-dump.json），
 *  并与野火官方 rk3588s-lubancat-4-v1.dts / ebf410173.dtsi 核对一致：
 *    - DSI0: 0xfde20000, DCPHY0: 0xfeda0000, 4-lane RGB888, flags = 0xA03
 *    - timing0: 1024x600 @ 60.0000 Hz, pclk = 51,668,640 Hz (OscFreq = 51669 kHz)
 *      hfp=160, hsync=10, hbp=160, vfp=12, vsync=1, vbp=23, active-low
 *    - power: GPIO1_PD2 (active high, prepare-delay-ms = 6)
 *    - reset: GPIO1_PA1 (active low, LubanCat-4 V1; 非 V1 为 GPIO0_PB7)
 *    - backlight-dsi0: PWM2 (0xfd8b0020 = PWM_CONTROLLER0, PWM_CHANNEL2),
 *      pwm2m0 = GPIO0_PC4 func 3, 25000 ns (40 kHz), default 200/255
 *
 *  SPDX-License-Identifier: BSD-2-Clause-Patent
 *
 **/

#include <Uefi.h>
#include <Protocol/RockchipDsiPanel.h>
#include <Library/DebugLib.h>
#include <Library/GpioLib.h>
#include <Library/PWMLib.h>
#include <Library/TimerLib.h>
#include <Library/UefiBootServicesTableLib.h>

/*
 * simple-panel-dsi panel-init-sequence (43 bytes, 9 DCS commands).
 * Format: [data_type, delay_ms, payload_len, payload...]
 */
STATIC UINT8  mEmbedfireDsi0InitSequence[] = {
  0x15, 0x00, 0x02, 0x80, 0xAC,
  0x15, 0x00, 0x02, 0x81, 0xB8,
  0x15, 0x00, 0x02, 0x82, 0x09,
  0x15, 0x00, 0x02, 0x83, 0x78,
  0x15, 0x00, 0x02, 0x84, 0x7F,
  0x15, 0x00, 0x02, 0x85, 0xBB,
  0x15, 0x00, 0x02, 0x86, 0x70,
  0x05, 0xC8, 0x01, 0x11,
  0x05, 0xC8, 0x01, 0x29,
};

STATIC_ASSERT (
  sizeof (mEmbedfireDsi0InitSequence) == 43,
  "Embedfire EBF410173 panel-init-sequence must be 43 bytes"
  );

STATIC
EFI_STATUS
EFIAPI
EmbedfireDsi0BacklightEnable (
  VOID
  )
{
  /*
   * backlight-dsi0: pwms = <&pwm2 0 25000 0>
   * RK3588 pwm@fd8b0020 == RK3588_PWM0_BASE (0xfd8b0000) + ch2 * 0x10.
   * CLK_PMU1PWM / PCLK_PMU1PWM are already switched to xin24m and ungated
   * by PwmFanIoSetup() before AttachEmbedfireDsi0Panel() runs.
   * rk3588-base-pinctrl.dtsi: pwm2m0_pins = <0 RK_PC4 3 &pcfg_pull_none>.
   */
  PWM_DATA  BacklightPwm = {
    .ControllerID = PWM_CONTROLLER0,
    .ChannelID    = PWM_CHANNEL2,
    .PeriodNs     = 25000,   /* 40 kHz */
    .DutyNs       = 19607,   /* default-brightness-level = 200 / 255 */
    .Polarity     = FALSE,
  };

  GpioPinSetFunction (0, GPIO_PIN_PC4, 3);
  GpioPinSetPull (0, GPIO_PIN_PC4, GPIO_PIN_PULL_NONE);

  RkPwmSetConfig (&BacklightPwm);
  RkPwmEnable (&BacklightPwm);

  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
EmbedfireDsi0PanelPrepare (
  IN ROCKCHIP_DSI_PANEL_PROTOCOL  *This
  )
{
  DEBUG ((DEBUG_INFO, "[DSI0] Preparing Embedfire EBF410173V1RQ (1024x600@60Hz)\n"));

  /* mipi-dsi0-power-regulator: GPIO1_PD2, enable-active-high */
  GpioPinSetFunction (1, GPIO_PIN_PD2, 0);
  GpioPinSetPull (1, GPIO_PIN_PD2, GPIO_PIN_PULL_NONE);
  GpioPinWrite (1, GPIO_PIN_PD2, TRUE);
  GpioPinSetDirection (1, GPIO_PIN_PD2, GPIO_PIN_OUTPUT);
  MicroSecondDelay (6 * 1000);   /* prepare-delay-ms = 6 */

  /* dsi0 reset-gpios (LubanCat-4 V1): GPIO1_PA1, active low */
  GpioPinSetFunction (1, GPIO_PIN_PA1, 0);
  GpioPinSetPull (1, GPIO_PIN_PA1, GPIO_PIN_PULL_UP);
  GpioPinWrite (1, GPIO_PIN_PA1, FALSE);
  GpioPinSetDirection (1, GPIO_PIN_PA1, GPIO_PIN_OUTPUT);
  MicroSecondDelay (10 * 1000);
  GpioPinWrite (1, GPIO_PIN_PA1, TRUE);
  MicroSecondDelay (20 * 1000);  /* init-delay-ms = 20 */

  /* Enable backlight-dsi0 PWM2 (40 kHz, 200/255) */
  EmbedfireDsi0BacklightEnable ();

  DEBUG ((DEBUG_INFO, "[DSI0] Panel power/reset/backlight enabled\n"));
  return EFI_SUCCESS;
}

STATIC ROCKCHIP_DSI_PANEL_PROTOCOL  mEmbedfireDsi0Panel = {
  .DsiId            = 0,
  /* Let DwMipiDsi2Lib derive ~344,460 Kbps/lane from OscFreq=51669, 24bpp, 4 lanes, burst 10/9 */
  .DsiLaneRate      = 0,
  .DsiLanes         = 4,
  /*
   * Live board dsi,flags = 0xA03:
   *   MIPI_DSI_MODE_VIDEO (0x001) | MIPI_DSI_MODE_VIDEO_BURST (0x002) |
   *   BIT(9) [no-EoT in edk2-rockchip naming] (0x200) | MIPI_DSI_MODE_LPM (0x800).
   */
  .DsiFlags         = MIPI_DSI_MODE_VIDEO |
                      MIPI_DSI_MODE_VIDEO_BURST |
                      MIPI_DSI_MODE_EOT_PACKET |
                      MIPI_DSI_MODE_LPM,
  .DsiFormat        = MIPI_DSI_FMT_RGB888,
  .DscEnable        = FALSE,
  .CPhyEnable       = FALSE,
  .ScramblingEnable = FALSE,
  .SliceWidth       = 0,
  .SliceHeight      = 0,
  .VersionMajor     = 0,
  .VersionMinor     = 0,

  .InitSequence       = mEmbedfireDsi0InitSequence,
  .InitSequenceLength = ARRAY_SIZE (mEmbedfireDsi0InitSequence),

  .NativeMode         = {
    .OscFreq     = 51669,   /* 51,668,640 Hz rounded to kHz -> 60.0004 Hz */
    .HActive     = 1024,
    .HFrontPorch = 160,
    .HSync       = 10,
    .HBackPorch  = 160,
    .HSyncActive = 0,
    .VActive     = 600,
    .VFrontPorch = 12,
    .VSync       = 1,
    .VBackPorch  = 23,
    .VSyncActive = 0,
  },

  .Prepare            = EmbedfireDsi0PanelPrepare,
};

EFI_STATUS
EFIAPI
AttachEmbedfireDsi0Panel (
  VOID
  )
{
  EFI_HANDLE  Handle = NULL;
  EFI_STATUS  Status;

  Status = gBS->InstallMultipleProtocolInterfaces (
                  &Handle,
                  &gRockchipDsiPanelProtocolGuid,
                  &mEmbedfireDsi0Panel,
                  NULL
                  );
  DEBUG ((DEBUG_INFO, "[DSI0] Install gRockchipDsiPanelProtocolGuid: %r\n", Status));
  return Status;
}
