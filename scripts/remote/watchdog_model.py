#!/usr/bin/env python3
"""RK3588 DW watchdog 交接触发时序模型与独立受限喂狗方案的主机侧验证。

模型仅基于源码常量与实机文档记录的计数频率，不访问硬件、不修改内核；
所有“独立 keeper”结果均标记为尚未在板上执行。
"""
import argparse
import json
import math
import re
import sys
from pathlib import Path

WDT_BASE = 0xFEAF0000
WDT_CR = 0x00
WDT_TORR = 0x04
WDT_CCVR = 0x08
WDT_CRR = 0x0C
WDT_STAT = 0x10
WDT_CR_ARM = 0x09
WDT_TORR_MAX = 0x0F
WDT_KICK = 0x76
WDT_COUNTS = 0x7FFFFFFF
DEFAULT_RATE_HZ = 24_000_700  # docs/27 实机 UniXNUBootWdt 测量日志
NOMINAL_RATE_HZ = 24_000_000
UEFI_KICK_PERIOD_S = 5.0
NATIVEEMMC_FEED_MS = 5000


def window_seconds(rate_hz, counts=WDT_COUNTS):
    if rate_hz <= 0:
        raise ValueError('rate must be positive')
    return counts / rate_hz


def uefi_driver_window_integer(rate_hz, counts=WDT_COUNTS):
    """UniXNUBootWdt MeasureWindow 的整数除法显示值。"""
    return counts // rate_hz


class DesignWareWatchdog:
    """最小 DW WDT 倒计时状态：kick 只写 CRR=0x76 并把计数重置为 0x7FFFFFFF。"""

    def __init__(self, rate_hz=DEFAULT_RATE_HZ, counts=WDT_COUNTS, now=0.0):
        self.rate_hz = float(rate_hz)
        self.counts = int(counts)
        self.now = float(now)
        self.enabled = False
        self.torr = 0
        self.cr = 0
        self.ccvr = 0.0
        self.deadline = None
        self.expired = False
        self.reset_time = None
        self.kicks = []
        self.ignored_kicks = 0

    def arm(self, torr=WDT_TORR_MAX):
        if self.enabled:
            raise ValueError('watchdog cannot be re-armed or disarmed without reset')
        self.torr = torr
        self.cr = WDT_CR_ARM
        self.enabled = True
        # 硬件：先写 CRR=0x76 再写 CR=0x9 才生效；这里按 launcher 的顺序执行。
        self.ccvr = float(self.counts)
        self.deadline = self.now + self.ccvr / self.rate_hz
        return self

    def kick(self):
        if not self.enabled:
            self.ignored_kicks += 1
            return False
        self.ccvr = float(self.counts)
        self.deadline = self.now + self.ccvr / self.rate_hz
        self.kicks.append(self.now)
        return True

    def advance_to(self, when):
        if when < self.now:
            raise ValueError('time cannot move backwards')
        if self.enabled and not self.expired:
            elapsed = when - self.now
            self.ccvr = max(0.0, self.ccvr - elapsed * self.rate_hz)
            if when >= self.deadline - 1e-12:
                self.expired = True
                self.reset_time = self.deadline
                self.ccvr = 0.0
        self.now = when
        return self.expired

    def advance(self, delta):
        return self.advance_to(self.now + max(0.0, delta))


def _uefi_feed_until_ebs(wdt, at_ebs, period_s=UEFI_KICK_PERIOD_S):
    """launcher 武装后，UniXNUBootWdtDxe 从 t=0 起每 5 s 喂一次，到 EBS 时再喂最后一次。"""
    wdt.advance_to(0.0)
    wdt.kick()
    kick_time = period_s
    while kick_time < at_ebs - 1e-12:
        if wdt.advance_to(kick_time):
            raise AssertionError('UEFI watchdog expires while its driver is feeding')
        wdt.kick()
        kick_time += period_s
    if wdt.advance_to(at_ebs):
        raise AssertionError('UEFI watchdog expires before ExitBootServices')
    wdt.kick()
    return at_ebs


def simulate_no_keeper_after_ebs(rate_hz=DEFAULT_RATE_HZ, at_ebs=100.0):
    """launcher 预置 CR=0x9、TORR=0xF；UEFI 喂到 ExitBootServices 后不再喂。"""
    wdt = DesignWareWatchdog(rate_hz, now=0.0).arm()
    _uefi_feed_until_ebs(wdt, at_ebs)
    reset = wdt.deadline
    wdt.advance_to(reset + 1.0)
    return {
        'scenario': 'uefi_kicks_until_exit_boot_services_no_kernel_keeper',
        'rate_hz': rate_hz,
        'window_seconds': window_seconds(rate_hz),
        'uefi_display_window_seconds': uefi_driver_window_integer(rate_hz),
        'ebs_time': at_ebs,
        'last_kick_time': at_ebs,
        'reset_time': reset,
        'seconds_after_ebs': reset - at_ebs,
        'expired': wdt.expired,
    }


def simulate_bounded_keeper(rate_hz=DEFAULT_RATE_HZ, start_delay_s=0.5,
                            period_s=5.0, duration_s=300.0, at_ebs=100.0):
    """独立 keeper 的受限时长模型：EBS 后 delay 首次喂狗，每 period 一次，持续 duration 秒。"""
    if period_s <= 0 or duration_s < 0 or start_delay_s < 0:
        raise ValueError('invalid keeper parameters')
    wdt = DesignWareWatchdog(rate_hz, now=0.0).arm()
    _uefi_feed_until_ebs(wdt, at_ebs)
    window = window_seconds(rate_hz)
    ebs_deadline = at_ebs + window
    first_kick = at_ebs + start_delay_s
    keeper_started = True
    expired_before_first = False
    if first_kick >= ebs_deadline:
        visual = wdt.advance_to(ebs_deadline + 1e-9)
        expired_before_first = visual
        return {
            'scenario': 'bounded_keeper', 'parameters': {
                'start_delay_s': start_delay_s, 'period_s': period_s, 'duration_s': duration_s,
                'rate_hz': rate_hz, 'at_ebs': at_ebs},
            'window_seconds': window,
            'keeper_started': False,
            'expired_before_first_kick': expired_before_first,
            'reset_time': wdt.reset_time,
            'seconds_after_ebs': (wdt.reset_time - at_ebs) if wdt.reset_time else None,
            'kicks_sent': 0,
            'expired_during_feed_window': True,
            'expired_after_stop': False,
            'safe_during_feed': False,
        }
    stop_time = first_kick + duration_s
    kick_time = first_kick
    max_gap = 0.0
    kicks = 0
    expired_during = False
    previous_kick = at_ebs
    while kick_time < stop_time - 1e-12:
        if wdt.advance_to(kick_time):
            expired_during = True
            break
        gap = kick_time - previous_kick
        max_gap = max(max_gap, gap)
        if gap >= window:
            expired_during = True
            break
        wdt.kick()
        kicks += 1
        previous_kick = kick_time
        kick_time += period_s
    last_kick = previous_kick
    if not expired_during:
        wdt.advance_to(wdt.deadline + 1e-9)
    reset_time = wdt.reset_time
    return {
        'scenario': 'bounded_keeper',
        'parameters': {
            'start_delay_s': start_delay_s, 'period_s': period_s, 'duration_s': duration_s,
            'rate_hz': rate_hz, 'at_ebs': at_ebs},
        'window_seconds': window,
        'keeper_started': True,
        'expired_before_first_kick': expired_before_first,
        'first_kick_time': previous_kick if kicks == 1 else (at_ebs + start_delay_s),
        'last_kick_time': last_kick,
        'kicks_sent': kicks,
        'max_kick_gap_seconds': max_gap,
        'stop_time': stop_time,
        'expired_during_feed_window': expired_during,
        'reset_time': reset_time,
        'seconds_after_ebs': (reset_time - at_ebs) if reset_time else None,
        'seconds_after_last_kick': (reset_time - last_kick) if reset_time else None,
        'expired_after_stop': bool(reset_time is not None and not expired_during),
        'safe_during_feed': bool(not expired_during and kicks >= 2),
        'bounded_reset_after_stop': bool(
            not expired_during and reset_time is not None
            and last_kick + window - 1e-6 <= reset_time <= last_kick + window + 1e-6),
    }


def audit_source_files(launcher=None, driver=None, native_emmc=None,
                       xnu_work=None, linkarchives=None):
    result = {'checks': {}}
    checks = result['checks']
    if launcher and Path(launcher).is_file():
        text = Path(launcher).read_text()
        result['launcher'] = {
            'path': str(launcher),
            'wdt_base': '0xfeaf' in text.lower(),
            'torr_0xf': '0xf' in text and '#0x04' in text,
            'crr_0x76': '#0x76' in text and '#0x0c' in text,
            'cr_0x9': '#0x9' in text and '#0x00' in text,
        }
        checks['launcher_arms_dw_wdt'] = all(result['launcher'][key] for key in (
            'wdt_base', 'torr_0xf', 'crr_0x76', 'cr_0x9'))
    if driver and Path(driver).is_file():
        text = Path(driver).read_text()
        result['uefi_driver'] = {
            'path': str(driver),
            'wdt_base': '#define WDT_BASE      0xFEAF0000ULL' in text or '0xFEAF0000' in text,
            'cr_arm_0x09': 'WDT_CR_ARM    0x09' in text,
            'torr_max_0x0f': 'WDT_TORR_MAX  0x0F' in text,
            'kick_0x76': 'WDT_KICK      0x76' in text,
            'counts_0x7fffffff': 'WDT_COUNTS    0x7FFFFFFFULL' in text,
            'kick_period_5s': 'KICK_PERIOD_100NS  (5ULL * 10 * 1000 * 1000)' in text,
            'sample_us_10000': 'SAMPLE_US          10000' in text,
            'ebs_cancels_timer_and_kicks': (
                'gBS->SetTimer (mKickEvent, TimerCancel, 0)' in text
                and 'Kick ();' in text and 'ExitBootServicesNotify' in text),
            'measures_counter_rate': 'MeasureWindow' in text and 'WDT_COUNTS / Rate' in text,
            'bounded_until_ebs_only': 'kicked every 5 s until ExitBootServices' in text,
        }
        checks['uefi_driver_matches_model'] = all(
            result['uefi_driver'][key] for key in (
                'wdt_base', 'cr_arm_0x09', 'torr_max_0x0f', 'kick_0x76',
                'counts_0x7fffffff', 'kick_period_5s', 'sample_us_10000',
                'ebs_cancels_timer_and_kicks', 'measures_counter_rate', 'bounded_until_ebs_only'))
    if native_emmc and Path(native_emmc).is_file():
        text = Path(native_emmc).read_text()
        result['native_emmc'] = {
            'path': str(native_emmc),
            'wdt_phys': 'kWdtPhys = 0xFEAF0000ull' in text,
            'feed_ms_5000': 'kWdtFeedMs = 5000' in text,
            'writes_only_crr_0x76': ('regs[kWdtCrr / 4] = kWdtRestart' in text
                                      and 'kWdtRestart = 0x76' in text),
            'reads_cr_torr_ccvr_stat_only': all(
                name in text for name in ('regs[kWdtCr / 4]', 'regs[kWdtTorr / 4]',
                                          'regs[kWdtCcvr / 4]', 'regs[kWdtStat / 4]')),
            'bounded_duration_loop': 'nowUs() < end' in text and '* 1000000ull' in text,
            'started_from_nativeemmc_start': 'bootArg("wdt-kick", 0)' in text
            and 'kernel_thread_start(wdtKicker' in text and 'bool NativeEmmc::start' in text,
            'depends_on_nativeemmc_service': 'bool NativeEmmc::start' in text,
        }
        checks['native_emmc_kicker_bounded_and_mapped'] = all(
            result['native_emmc'][key] for key in (
                'wdt_phys', 'feed_ms_5000', 'writes_only_crr_0x76',
                'reads_cr_torr_ccvr_stat_only', 'bounded_duration_loop',
                'started_from_nativeemmc_start'))
    if xnu_work and Path(xnu_work).is_dir():
        xnu_work = Path(xnu_work)
        hits = []
        for relative in ('osfmk', 'bsd', 'pexpert', 'libkern', 'iokit'):
            directory = xnu_work / relative
            if not directory.is_dir():
                continue
            for path in directory.rglob('*'):
                if path.suffix not in ('.c', '.cpp', '.h', '.s') or not path.is_file():
                    continue
                text = path.read_text(errors='replace')
                if 'FEAF0000' in text.upper() or '0xfeaf0000' in text.lower():
                    hits.append(str(path.relative_to(xnu_work)))
        result['xnu_work'] = {
            'path': str(xnu_work),
            'dw_wdt_register_hits': hits,
            'arm_init_wdt_bootarg_lines': [
                line.strip() for line in (xnu_work / 'osfmk/arm/arm_init.c').read_text().splitlines()
                if 'wdt_boot_arg' in line or 'wdt_disabled' in line][:6],
            'debug_c_wdt_node_reference': '/arm-io/wdt' in (
                xnu_work / 'osfmk/kern/debug.c').read_text(),
        }
        checks['xnu_has_no_dw_wdt_driver'] = not hits
    if linkarchives and Path(linkarchives).is_file():
        text = Path(linkarchives).read_text()
        result['linkarchives'] = {
            'path': str(linkarchives),
            'rk3588emmc_linked': 'Rk3588Emmc' in text or 'rk3588emmc' in text.lower(),
            'nativeemmc_symbols_linked': 'NativeEmmc' in text,
        }
        checks['source_kernel_does_not_link_native_emmc'] = not result['linkarchives']['rk3588emmc_linked']
    return result


def build_model_report(rate_hz=DEFAULT_RATE_HZ, source_audit=None):
    window = window_seconds(rate_hz)
    report = {
        'model_only_not_hardware_executed': True,
        'constants': {
            'wdt_phys': hex(WDT_BASE), 'registers': {
                'CR': hex(WDT_CR), 'TORR': hex(WDT_TORR), 'CCVR': hex(WDT_CCVR),
                'CRR': hex(WDT_CRR), 'STAT': hex(WDT_STAT)},
            'cr_arm': hex(WDT_CR_ARM), 'torr': hex(WDT_TORR_MAX), 'kick': hex(WDT_KICK),
            'counts': hex(WDT_COUNTS), 'uefi_kick_period_s': UEFI_KICK_PERIOD_S,
            'native_emmc_feed_ms': NATIVEEMMC_FEED_MS,
        },
        'rate_hz': rate_hz,
        'window_seconds': window,
        'uefi_display_window_seconds': uefi_driver_window_integer(rate_hz),
        'nominal_24mhz_window_seconds': window_seconds(NOMINAL_RATE_HZ),
        'uefi_no_keeper_after_ebs': simulate_no_keeper_after_ebs(rate_hz),
        'bounded_keeper_300s': simulate_bounded_keeper(rate_hz, 0.5, 5.0, 300.0),
        'bounded_keeper_late_start': simulate_bounded_keeper(rate_hz, window + 1.0, 5.0, 300.0),
        'bounded_keeper_missed_period': simulate_bounded_keeper(rate_hz, 0.5, window + 1.0, 400.0),
    }
    report['proposed_independent_keeper'] = {
        'status': 'proposed only; not compiled, linked or executed in round 9',
        'requirements': [
            '不依赖 Rk3588Emmc、eMMC 或任何 IOKit 存储服务',
            '只写 CRR=0x76；不尝试清除 CR.EN/解除已武装的看门狗',
            '首个 kick 必须早于 ExitBootServices 最后一次 kick + 约 89.48 s；优先在 VM 映射可用后尽早执行',
            '周期 5 s；持续时间由显式启动参数给定（N 秒）并硬性上限；默认关闭或显式开启',
            '到期停止喂狗，让真实挂死仍由硬件复位；日志记录首次/末次喂狗与 CCVR 变化',
            '不得吞掉 panic/reset 或伪造看门狗健康成功',
        ],
        'proposed_timing': {
            'first_kick_deadline_after_ebs_s': window,
            'recommended_first_kick_max_delay_s': 30.0,
            'recommended_period_s': 5.0,
            'max_gap_margin_s': window - 5.0,
            'bounded_duration_example_s': 300.0,
        },
        'host_model_checks': {
            'no_keeper_resets_about_89_48s_after_ebs': math.isclose(
                report['uefi_no_keeper_after_ebs']['seconds_after_ebs'], window, rel_tol=0, abs_tol=1e-6),
            'bounded_keeper_safe_during_feed': report['bounded_keeper_300s']['safe_during_feed'],
            'bounded_keeper_resets_after_stop': report['bounded_keeper_300s']['bounded_reset_after_stop'],
            'late_keeper_fails_before_first_kick': (
                report['bounded_keeper_late_start']['expired_before_first_kick']
                and not report['bounded_keeper_late_start']['safe_during_feed']),
            'missed_period_causes_expiry': (
                report['bounded_keeper_missed_period']['expired_during_feed_window']),
        },
    }
    report['checks'] = dict(report['proposed_independent_keeper']['host_model_checks'])
    if source_audit is not None:
        report['source_audit'] = source_audit
        report['checks'].update({
            'source_audit_' + name: value for name, value in source_audit.get('checks', {}).items()
        })
    report['all_checks_pass'] = all(report['checks'].values())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rate', type=float, default=DEFAULT_RATE_HZ,
                        help='CCVR 计数频率 Hz（默认 docs/27 实机日志约 24000700）')
    parser.add_argument('--launcher')
    parser.add_argument('--driver')
    parser.add_argument('--native-emmc')
    parser.add_argument('--xnu-work', type=Path)
    parser.add_argument('--linkarchives', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f'output directory not empty: {out}')
    out.mkdir(parents=True, exist_ok=True)
    source_audit = audit_source_files(args.launcher, args.driver, args.native_emmc,
                                      args.xnu_work, args.linkarchives)
    report = build_model_report(args.rate, source_audit)
    (out / 'watchdog-model.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    for name, ok in report['checks'].items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    print(f"rate={args.rate} Hz window={report['window_seconds']:.6f} s "
          f"uefi_integer={report['uefi_display_window_seconds']} s")
    print(f"no keeper reset after EBS: {report['uefi_no_keeper_after_ebs']['seconds_after_ebs']:.6f} s")
    print(f"bounded keeper 300 s: kicks={report['bounded_keeper_300s']['kicks_sent']} "
          f"safe_during_feed={report['bounded_keeper_300s']['safe_during_feed']} "
          f"reset_after_stop={report['bounded_keeper_300s']['bounded_reset_after_stop']}")
    print(f"all_checks_pass: {report['all_checks_pass']}")
    return 0 if report['all_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
