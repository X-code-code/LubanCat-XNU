#!/usr/bin/env python3
"""面向 LubanCat-4 首次原生 XNU 启动的分阶段串口日志诊断工具（纯离线）。

复用 parse_serial_log.py 的基础归一化与解析，不修改原文件，不连接 COM 口或开发板。
识别 14 个启动阶段与 5 个严格区分的里程碑：
  1. entered_darwinboot（已进入 DarwinBoot::Boot，区别于仅 DXE 驱动安装）
  2. attempted_handoff（加载器已尝试交接至内核）
  3. observed_native_xnu_execution（已观察到 XNU 原生执行证据，禁止由 DARWINBOOT 推断）
  4. entered_xnu_kernel_bootstrap（已进入 kernel_bootstrap）
  5. reached_xnu_userspace（已观察到用户空间 launchd 启动）
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent


def load_base_parser():
    spec = importlib.util.spec_from_file_location('parse_serial_log_base', HERE / 'parse_serial_log.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STAGE_NAMES = (
    'uboot_boot',
    'uefi_init',
    'unixnu_menu',
    'darwinboot_validate',
    'darwinboot_memalloc',
    'exit_boot_services',
    'handoff_to_kernel',
    'xnu_first_kprintf',
    'xnu_darwin_version',
    'xnu_kernel_bootstrap',
    'panic_or_exception',
    'watchdog_reset',
    'secondary_cpu_online',
    'root_mount',
)

STAGE_PATTERNS = {
    'uboot_boot': (
        re.compile(r'U-Boot SPL\b'),
        re.compile(r'NOTICE:\s+BL31:'),
        re.compile(r'U-Boot 2017\.09\b'),
        re.compile(r"Hit key to stop autoboot"),
        re.compile(r'Adding bank:\s+0x[0-9a-fA-F]+'),
    ),
    'uefi_init': (
        re.compile(r'^LAUNCHER:\s+'),
        re.compile(r'^UEFI firmware\s+\(version\b'),
        re.compile(r'^Loading DxeCore at\b'),
        re.compile(r'ArmGicV3Dxe\.efi'),
        re.compile(r'^UniXNUBootWdt:\s+already armed'),
    ),
    'unixnu_menu': (
        re.compile(r'^UNIXNU:\s+UniXNU\b'),
        re.compile(r'^UNIXNU:\s+config:'),
        re.compile(r'^UNIXNU:\s+menu:\s+shown\b'),
        re.compile(r'^UNIXNU:\s+boot:\s+entry\b'),
        re.compile(r'^UNIXNU:\s+xnu:\s+handing off\b'),
    ),
    'darwinboot_validate': (
        re.compile(r'^DARWINBOOT:\s+loader v2 installed\b'),
        re.compile(r'^DARWINBOOT:\s+ARM64 va=0x'),
        re.compile(r'^DARWINBOOT:\s+video base=0x'),
        re.compile(r'^DARWINBOOT:\s+command line:'),
        re.compile(r'^DARWINBOOT:\s+boot refused:'),
        re.compile(r'^DARWINBOOT:\s+unsupported inputs'),
        re.compile(r'^DARWINBOOT:\s+ramdisk layout rejected'),
        re.compile(r'^DARWINBOOT:\s+boot args rejected'),
    ),
    'darwinboot_memalloc': (
        re.compile(r'^DARWINBOOT:\s+window auto\b'),
        re.compile(r'^DARWINBOOT:\s+window head='),
        re.compile(r'^DARWINBOOT:\s+excluded 0x'),
        re.compile(r'^DARWINBOOT:\s+outside 0x'),
        re.compile(r'^NO WINDOW\b'),
        re.compile(r'^DARWINBOOT:\s+used \d+ window \d+'),
    ),
    'exit_boot_services': (
        re.compile(r'^DARWINBOOT:\s+inputs validated; exiting boot services'),
        re.compile(r'^UniXNUBootWdt:\s+ExitBootServices:'),
        re.compile(r'^(?:DARWINBOOT:\s+)?EBS FAIL\('),
    ),
    'handoff_to_kernel': (
        re.compile(r'^DARWINBOOT:\s+hand-off to the kernel'),
        re.compile(r'^Exiting boot services\.\s+A green square'),
    ),
    'xnu_first_kprintf': (
        re.compile(r'kprintf initialized'),
        re.compile(r'Serial mode specified:\s*([0-9a-fA-F]{8})'),
    ),
    'xnu_darwin_version': (
        re.compile(r'Darwin Kernel Version\s+\d+\.\d+\.\d+'),
    ),
    'xnu_kernel_bootstrap': (
        re.compile(r'kernel_bootstrap:\s*(.+)$'),
    ),
    'panic_or_exception': (
        re.compile(r'^(?:kernel\s+panic\b|panic\s*\(|\*\*\* Panic Report \*\*\*)', re.I),
        re.compile(r'^Debugger message:\s*panic', re.I),
        re.compile(r'Synchronous Exception|Data Abort|Instruction Abort|SError', re.I),
        re.compile(r'\b(?:ESR_EL1|ESR)\s*[:=]\s*0x?([0-9a-fA-F]+)', re.I),
        re.compile(r'\b(?:FAR_EL1|FAR)\s*[:=]\s*0x?([0-9a-fA-F]+)', re.I),
        re.compile(r'\b(?:ELR_EL1|ELR)\s*[:=]\s*0x?([0-9a-fA-F]+)', re.I),
    ),
    'secondary_cpu_online': (
        re.compile(r'arm_cpu_init\(\):\s*cpu\s+(\d+)\s+online'),
    ),
    'root_mount': (
        re.compile(r'^BSD root:'),
        re.compile(r'^rootauth:'),
        re.compile(r'Got boot device\b'),
        re.compile(r'Waiting for root device|Still waiting for root device'),
        re.compile(r'cannot mount root|mountroot', re.I),
    ),
}

DARWINBOOT_BOOT_ENTRY_RE = re.compile(
    r'^DARWINBOOT:\s+(?:ARM64 va=0x|window auto\b|window head=|video base=0x|'
    r'command line:|inputs validated; exiting boot services|hand-off to the kernel|'
    r'boot refused:|unsupported inputs|ramdisk layout rejected|boot args rejected|'
    r'used \d+ window \d+)'
)
UNIXNU_XNU_CALL_RE = re.compile(r'^UNIXNU:\s+xnu:\s+handing off\b')
HANDOFF_ATTEMPT_RE = re.compile(
    r'^DARWINBOOT:\s+(?:hand-off to the kernel|inputs validated; exiting boot services)'
)
USERSPACE_RE = re.compile(
    r'(?:Executing\s+/sbin/launchd|com\.apple\.xpc\.launchd|launchd\[\d+\]:|Darwin Bootstrap.*started)',
    re.I,
)
REBOOT_START_RE = re.compile(r'^\s*(?:DDR [0-9a-fA-F]+|U-Boot SPL 2017\.09\b|NOTICE:\s+BL31:)')
LINUX_REBOOT_RE = re.compile(r'reboot:\s+Restarting system')
LINUX_WDT_RE = re.compile(r'watchdog:\s+watchdog0:\s+watchdog did not stop!')
ESR_RE = re.compile(r'\b(?:ESR_EL1|ESR)\s*[:=]\s*(?:0x)?([0-9a-fA-F]{1,16})', re.I)
FAR_RE = re.compile(r'\b(?:FAR_EL1|FAR)\s*[:=]\s*(?:0x)?([0-9a-fA-F]{1,16})', re.I)
ELR_RE = re.compile(r'\b(?:ELR_EL1|ELR)\s*[:=]\s*(?:0x)?([0-9a-fA-F]{1,16})', re.I)
CALLER_RE = re.compile(r'caller\s+(0x[0-9a-fA-F]+)')
CPU_ONLINE_RE = re.compile(r'arm_cpu_init\(\):\s*cpu\s+(\d+)\s+online')
SERIAL_MODE_RE = re.compile(r'Serial mode specified:\s*([0-9a-fA-F]{8})')
BOOTSTRAP_RE = re.compile(r'kernel_bootstrap:\s*(.+)$')
WDT_LAST_KICK_RE = re.compile(r'UniXNUBootWdt:\s+ExitBootServices:.*in about\s+(\d+)\s*s')

POST_TRUSTCACHE_STEPS = (
    'trust_cache_init',
    'OSKextRemoveKextBootstrap',
    'machine_lockdown',
    'PE_lockdown_iokit',
)
POST_LOCKDOWN_ROOT_RE = re.compile(
    r'^(?:BSD root:|Got boot device\b|Waiting for root device|Still waiting for root device|cannot mount root\b|mountroot\b)',
    re.I,
)
KERNEL_DO_POST_DONE_RE = re.compile(r'\bkernel_do_post - done\b')
KERNEL_DO_POST_FAIL_RE = re.compile(r'\bkernel_do_post: Tests failed with result = (0x[0-9a-fA-F]+)')
TRUSTCACHE_PATTERNS = (
    ('img4_interface_missing', re.compile(r'image4 interface not available\b')),
    ('amfi_interface_missing', re.compile(r'amfi interface not available\b')),
    ('amfi_interface_stale', re.compile(r'amfi interface is stale:\s*(\d+)')),
    ('static_interface_unsupported', re.compile(
        r'unable to (?:load static trust cache|get static trust cache capabilities|'
        r'check for loaded trust cache):\s*interface not supported'
    )),
    ('static_missing_zero_length', re.compile(r'no external trust caches found \(segment length is zero\)')),
    ('static_memory_map_missing', re.compile(r'unable to find chosen/memory-map in the device tree:\s*(-?\d+)')),
    ('static_attempting', re.compile(r'attempting to load (\d+) external trust cache modules?')),
    ('static_module_loaded', re.compile(r'loaded external trust cache module:\s*(\d+)')),
    ('static_module_skipped', re.compile(r'skipping engineering trust cache module:\s*(\d+)')),
    ('static_completed', re.compile(r'completed loading external trust cache modules')),
    ('static_load_failed', re.compile(
        r'(?:failed to load static trust cache module:\s*(\d+)'
        r'|unable to load trust cache module:\s*(\d+)'
        r'|unable to load trust cache\b'
        r'|unable to load legacy trust cache\b'
        r'|legacy trust caches are not supported on this platform'
        r'|trust cache UUID check failed\b'
        r'|trust cache segment is zero length but trust caches are available\b'
        r"|trust cache segment isn't zero but no trust caches available\b"
        r'|trust cache segment length smaller than required\b'
        r'|trust cache module (?:start overflows|begins after segment ends)\b'
        r'|Unexpected /chosen/memory-map/TrustCache property size\b'
        r'|unexpected size for TrustCache property\b'
        r'|Unexpected location of TrustCache region\b)'
    )),
)
PE_ARM_MISSING_INTC_RE = re.compile(r'pe_arm_map_interrupt_controller:\s*failed to find the interrupt-controller\.?')
PE_ARM_MISSING_TIMER_RE = re.compile(r'pe_arm_map_interrupt_controller:\s*failed to find the timer\.?')
PE_ARM_MISSING_DEBUG_RE = re.compile(r'pe_arm_init_debug:\s*failed to find cpu-debug-interface')
PE_ARM_FOUND_INTC_RE = re.compile(r'pe_arm_map_interrupt_controller:\s*found interrupt-controller\b')
FIPSPOST_TICK_RE = re.compile(r'FIPSPOST_KEXT\s+\[(\d+)\]')
ARMCPU_IRQ_ERROR_RE = re.compile(
    r'ArmCpu:\s+(?:unexpected architectural IRQ\b|IRQ drain exceeds\b|GICv3 system register interface unavailable\b)'
)
TIMER_IRQ_PROBE_RE = re.compile(
    r'^\s*CAT_TIMER_IRQ\s+cpu=(\d+)\s+intid=(\d+)\s+count=(\d+)(?=\s|$)'
)
DSI0_UEFI_RE = re.compile(r'\[DSI0\]|final DSI-Link bandwidth|\bMIPI0\b|\b1024x600\b|DetectDisplays:')
GOP_VIDEO_RE = re.compile(r'^DARWINBOOT:\s+video\s+base=(0x[0-9a-fA-F]+)(.*)$')
XNU_DISPLAY_RE = re.compile(r'GopFramebuffer|NativeLegacyDisplay|IOMobileFramebuffer|IOSurfaceRoot|evb10-shot')
BSD_ROOT_RE = re.compile(r'^BSD root:\s*(.+)$')
RAMDISK_LOG_RE = re.compile(r'RAMDisk|PackedRAMDisk|\bmd0\b|root-matching')
LAUNCHD_RE = re.compile(r'Executing\s+/sbin/launchd|com\.apple\.xpc\.launchd|launchd\[\d+\]:', re.I)
GUI_COMPOSITOR_RE = re.compile(r'\b(?:backboardd|WindowServer|IOMobileFramebuffer)\b')
SPRINGBOARD_RE = re.compile(r'\bSpringBoard\b')
TOUCH_INPUT_RE = re.compile(r'Goodix|GT911|Evb10Touch|NativeHidInput|IOHIDDigitizer', re.I)
USB_HID_RE = re.compile(r'Rk3588Xhci|IOUSBHost|opi5-usb|usb.*(?:keyboard|mouse|hid)', re.I)

FAULT_TABLE = [
    {
        'id': 'F01_NO_UBOOT_FDT',
        'stage': 'uboot_boot',
        'match': 'No valid FDT or empty fdtcontroladdr',
        'cause': 'U-Boot 2017.09 未导出 fdtcontroladdr，手动脚本缺少或传入无效 fdt_blob',
        'action': '执行 bdinfo 读取当次 fdt_blob，设置临时变量 cat_fdt_addr（禁止 saveenv）后重试',
    },
    {
        'id': 'F02_UNIXNU_CONFIG_NOT_LOADED',
        'stage': 'unixnu_menu',
        'match': 'config: none found 或 unixnu.toml parse error',
        'cause': '卷上缺失 \\EFI\\UniXNU\\unixnu.toml，或包含 Toml.c 不支持语法',
        'action': '核对文件路径与 SHA256SUMS，确认无多行字符串/浮点/非 ASCII 并仅存一份 unixnu.toml',
    },
    {
        'id': 'F03_DARWINBOOT_REFUSED',
        'stage': 'darwinboot_validate',
        'match': 'DARWINBOOT: boot refused / unsupported inputs',
        'cause': '内核格式/入口/EL 级别不符、ADT 缺失或包含未匹配附件占位符',
        'action': '回查 predeploy-report.json 与 CurrentEL==1，核对无多余 dtb/initrd/sidecar 占位',
    },
    {
        'id': 'F04_NO_MEMORY_WINDOW',
        'stage': 'darwinboot_memalloc',
        'match': 'NO WINDOW 或 Out of Resources',
        'cause': '实时 UEFI MEMMAP 中无满足 32 MiB 偏移对齐的连续 2 GiB 空闲段',
        'action': '保存完整 MEMMAP 日志并运行 memmap_model.py 对比实际可用段与内核段基址',
    },
    {
        'id': 'F05_EBS_FAILURE',
        'stage': 'exit_boot_services',
        'match': 'EBS FAIL(...)',
        'cause': 'ExitBootServices 期间内存图变化或重试耗尽',
        'action': '记录 status/attempt/map/cap，避免菜单插件或额外驱动在交接前分配内存',
    },
    {
        'id': 'F06_SILENCE_AFTER_HANDOFF',
        'stage': 'handoff_to_kernel',
        'match': '止步于 hand-off to the kernel 后无 XNU 输出',
        'cause': 'MMU/Cache 切换后入口崩死、UART2 参数未生效、或 prelinked/source 依赖异常',
        'action': '核对 entry words、serial=3/debug=0x10014e/-enable_kprintf_spam 与 source 内核日志',
    },
    {
        'id': 'F07_WATCHDOG_RESET',
        'stage': 'watchdog_reset',
        'match': '见交接和最后一次喂狗，随后出现新 DDR/SPL/BL31，未见 panic、异常或主动重启提示',
        'cause': '疑似交接后看门狗超时，日志中的复位窗口并非实测耗时',
        'action': '核对真实时间间隔及复位原因寄存器，单凭重启横幅无法确认看门狗超时',
    },
    {
        'id': 'F08_EARLY_PANIC',
        'stage': 'panic_or_exception',
        'match': 'panic / Synchronous Exception / ESR / FAR / ELR',
        'cause': '如 trust_cache_runtime_init 缺 Image4/AMFI、加密提供者未初始化或非法访存',
        'action': '保留完整 panic/ESR/FAR/ELR，使用未剥离符号版定位调用点与异常类 EC',
    },
    {
        'id': 'F09_SECONDARY_CPU_FAIL',
        'stage': 'secondary_cpu_online',
        'match': '单核通过后多核无从核上线日志',
        'cause': 'PSCI/MPIDR 映射、EL2->EL1 降级或 SGI/timer 路径异常',
        'action': '本轮诊断固定 cpus=1 sheng-smp=0，暂不放开从核；后续分步验证 PSCI 与 GICv3',
    },
    {
        'id': 'F10_NO_ROOT_DEVICE',
        'stage': 'root_mount',
        'match': 'Waiting for root device / cannot mount root',
        'cause': '诊断载荷预期无存储驱动和无 RAMDisk，不要求进入根文件系统',
        'action': '若已到达此阶段，说明单核早期启动已远超本轮验收目标；另行规划 RAM 根盘或 eMMC',
    },
]


def diagnose_serial_text(text: str, source: str = '<text>') -> dict:
    base = load_base_parser()
    base_report = base.parse_serial_text(text, source=source)
    lines = base.normalize_lines(text)

    stages = {name: [] for name in STAGE_NAMES}
    exceptions = []
    bootstrap_steps = []
    online_cpus = []
    serial_modes = []
    userspace_hits = []
    wdt_last_kick_line = None
    wdt_window_s = None
    handoff_line = None
    xnu_exec_lines = []
    unixnu_xnu_call = False
    darwinboot_driver_installed = False
    darwinboot_boot_entered = False
    handoff_attempted = False
    ebs_failed = bool(base_report['darwinboot']['ebs_fail'])
    boot_refused = bool(base_report['darwinboot']['boot_refused'])
    mach_reboot_line = None
    post_handoff_resets = []
    wdt_reset_events = []
    trustcache_events = []
    runtime_init_result = 'not_observed'
    amfi_interface_version = None
    attempted_module_count = None
    loaded_modules = []
    skipped_modules = []
    failed_modules = []
    static_missing_zero = False
    static_memory_map_missing = False
    static_interface_unsupported = False
    static_completed = False
    checkpoint_enter = {step: None for step in POST_TRUSTCACHE_STEPS}
    kernel_do_post_done_line = None
    kernel_do_post_failed_line = None
    post_lockdown_evidence = []
    pe_arm_missing_intc_lines = []
    pe_arm_missing_timer_lines = []
    pe_arm_missing_debug_lines = []
    pe_arm_found_intc_lines = []
    clock_init_line = None
    fipspost_ticks = []
    armcpu_irq_errors = []
    timer_irq_probes = []
    panic_lines = []
    dsi0_uefi_lines = []
    gop_video_lines = []
    xnu_display_lines = []
    bsd_root_lines = []
    ramdisk_lines = []
    launchd_lines = []
    gui_compositor_lines = []
    springboard_lines = []
    touch_input_lines = []
    usb_hid_lines = []

    for lineno, line in enumerate(lines, 1):
        if not line:
            continue
        if LINUX_REBOOT_RE.search(line):
            handoff_line = wdt_last_kick_line = mach_reboot_line = None
        if LINUX_WDT_RE.search(line):
            stages['watchdog_reset'].append({'line': lineno, 'kind': 'linux_wdt_warning', 'text': line[:200]})
        if UNIXNU_XNU_CALL_RE.match(line):
            unixnu_xnu_call = True
        if 'DARWINBOOT: loader v2 installed' in line:
            darwinboot_driver_installed = True
        if DARWINBOOT_BOOT_ENTRY_RE.match(line):
            darwinboot_boot_entered = True
        if HANDOFF_ATTEMPT_RE.match(line):
            handoff_attempted = True
            handoff_line = lineno
            mach_reboot_line = None
        if handoff_line and line.strip() == 'MACH Reboot':
            mach_reboot_line = lineno

        m_wdt = WDT_LAST_KICK_RE.search(line)
        if m_wdt:
            wdt_last_kick_line = lineno
            wdt_window_s = int(m_wdt.group(1))

        # DDR/SPL/BL31 属于同一次复位。单独记录现象，避免将 panic 后的重启归因于看门狗。
        if handoff_line and REBOOT_START_RE.match(line):
            panic_hits = stages['panic_or_exception']
            saw_exception = bool(panic_hits and panic_hits[-1]['line'] > handoff_line)
            post_handoff_resets.append({
                'line': lineno, 'text': line[:200], 'handoff_line': handoff_line,
                'mach_reboot_line': mach_reboot_line, 'saw_exception': saw_exception,
                'wdt_last_kick_line': wdt_last_kick_line,
            })
            if wdt_last_kick_line and not mach_reboot_line and not saw_exception:
                evt = {'line': lineno, 'kind': 'suspected_post_handoff_wdt_reset', 'text': line[:200]}
                stages['watchdog_reset'].append(evt)
                wdt_reset_events.append(evt)
            handoff_line = wdt_last_kick_line = mach_reboot_line = None

        for stage_name, patterns in STAGE_PATTERNS.items():
            for pat in patterns:
                if pat.search(line):
                    stages[stage_name].append({'line': lineno, 'text': line[:220]})
                    if stage_name in ('xnu_first_kprintf', 'xnu_darwin_version', 'xnu_kernel_bootstrap', 'secondary_cpu_online'):
                        xnu_exec_lines.append(lineno)
                    break

        m_ser = SERIAL_MODE_RE.search(line)
        if m_ser:
            serial_modes.append({'line': lineno, 'mode': m_ser.group(1).upper()})
        m_bs = BOOTSTRAP_RE.search(line)
        if m_bs:
            step = m_bs.group(1).strip()
            bootstrap_steps.append({'line': lineno, 'step': step})
            if step in checkpoint_enter and checkpoint_enter[step] is None:
                checkpoint_enter[step] = lineno
            if step == 'clock_init' and clock_init_line is None:
                clock_init_line = lineno
        if KERNEL_DO_POST_DONE_RE.search(line) and kernel_do_post_done_line is None:
            kernel_do_post_done_line = lineno
        if KERNEL_DO_POST_FAIL_RE.search(line) and kernel_do_post_failed_line is None:
            kernel_do_post_failed_line = lineno
        if POST_LOCKDOWN_ROOT_RE.search(line):
            post_lockdown_evidence.append({'line': lineno, 'kind': 'root_mount', 'text': line[:220]})
        m_cpu = CPU_ONLINE_RE.search(line)
        if m_cpu:
            online_cpus.append({'line': lineno, 'cpu': int(m_cpu.group(1))})
        if USERSPACE_RE.search(line):
            userspace_hits.append({'line': lineno, 'text': line[:220]})
            post_lockdown_evidence.append({'line': lineno, 'kind': 'userspace', 'text': line[:220]})

        for kind, rx in TRUSTCACHE_PATTERNS:
            m_tc = rx.search(line)
            if not m_tc:
                continue
            trustcache_events.append({'line': lineno, 'kind': kind, 'text': line[:220]})
            if kind in ('img4_interface_missing', 'amfi_interface_missing'):
                if runtime_init_result == 'not_observed':
                    runtime_init_result = kind
            elif kind == 'amfi_interface_stale':
                if runtime_init_result == 'not_observed':
                    runtime_init_result = kind
                amfi_interface_version = int(m_tc.group(1))
            elif kind == 'static_interface_unsupported':
                static_interface_unsupported = True
            elif kind == 'static_missing_zero_length':
                static_missing_zero = True
            elif kind == 'static_memory_map_missing':
                static_memory_map_missing = True
            elif kind == 'static_attempting':
                attempted_module_count = int(m_tc.group(1))
            elif kind == 'static_module_loaded':
                loaded_modules.append(int(m_tc.group(1)))
            elif kind == 'static_module_skipped':
                skipped_modules.append(int(m_tc.group(1)))
            elif kind == 'static_completed':
                static_completed = True
            elif kind == 'static_load_failed':
                failed_modules.append({'line': lineno, 'text': line[:220]})
            break

        if PE_ARM_MISSING_INTC_RE.search(line):
            pe_arm_missing_intc_lines.append(lineno)
        if PE_ARM_MISSING_TIMER_RE.search(line):
            pe_arm_missing_timer_lines.append(lineno)
        if PE_ARM_MISSING_DEBUG_RE.search(line):
            pe_arm_missing_debug_lines.append(lineno)
        if PE_ARM_FOUND_INTC_RE.search(line):
            pe_arm_found_intc_lines.append(lineno)
        m_tick = FIPSPOST_TICK_RE.search(line)
        if m_tick:
            fipspost_ticks.append(int(m_tick.group(1)))
        if ARMCPU_IRQ_ERROR_RE.search(line):
            armcpu_irq_errors.append({'line': lineno, 'text': line[:220]})
        m_irq = TIMER_IRQ_PROBE_RE.search(line)
        if m_irq:
            timer_irq_probes.append({
                'line': lineno,
                'cpu': int(m_irq.group(1)),
                'intid': int(m_irq.group(2)),
                'count': int(m_irq.group(3)),
                'text': line[:220],
            })

        if stages['panic_or_exception'] and stages['panic_or_exception'][-1]['line'] == lineno:
            panic_lines.append(lineno)

        if DSI0_UEFI_RE.search(line):
            dsi0_uefi_lines.append({'line': lineno, 'text': line[:220]})
        m_vid = GOP_VIDEO_RE.match(line)
        if m_vid:
            gop_video_lines.append({'line': lineno, 'base': m_vid.group(1), 'text': line[:220]})
        if XNU_DISPLAY_RE.search(line):
            xnu_display_lines.append({'line': lineno, 'text': line[:220]})
        if BSD_ROOT_RE.match(line):
            bsd_root_lines.append({'line': lineno, 'text': line[:220]})
        if RAMDISK_LOG_RE.search(line):
            ramdisk_lines.append({'line': lineno, 'text': line[:220]})
        if LAUNCHD_RE.search(line):
            launchd_lines.append({'line': lineno, 'text': line[:220]})
        if GUI_COMPOSITOR_RE.search(line):
            gui_compositor_lines.append({'line': lineno, 'text': line[:220]})
        if SPRINGBOARD_RE.search(line):
            springboard_lines.append({'line': lineno, 'text': line[:220]})
        if TOUCH_INPUT_RE.search(line):
            touch_input_lines.append({'line': lineno, 'text': line[:220]})
        if USB_HID_RE.search(line):
            usb_hid_lines.append({'line': lineno, 'text': line[:220]})

        if any(tok in line for tok in ('ESR', 'FAR', 'ELR', 'panic', 'Panic', 'Synchronous Exception', 'Data Abort', 'Instruction Abort')):
            rec = {'line': lineno, 'text': line[:220]}
            for key, rx in (('esr', ESR_RE), ('far', FAR_RE), ('elr', ELR_RE), ('caller', CALLER_RE)):
                m = rx.search(line)
                if m:
                    rec[key] = m.group(1) if m.group(1).startswith('0x') else f'0x{m.group(1)}'
            if len(rec) > 2 or 'panic' in line.lower() or 'exception' in line.lower():
                exceptions.append(rec)

    milestones = {
        'darwinboot_driver_installed': darwinboot_driver_installed,
        'unixnu_called_xnu_loader': unixnu_xnu_call,
        'entered_darwinboot': darwinboot_boot_entered or unixnu_xnu_call,
        'attempted_handoff': handoff_attempted and not ebs_failed and not boot_refused,
        'observed_native_xnu_execution': bool(xnu_exec_lines),
        'entered_xnu_kernel_bootstrap': bool(bootstrap_steps),
        'reached_xnu_userspace': bool(userspace_hits),
    }

    if milestones['reached_xnu_userspace']:
        highest = 'XNU userspace'
    elif milestones['entered_xnu_kernel_bootstrap']:
        highest = 'XNU kernel_bootstrap'
    elif milestones['observed_native_xnu_execution']:
        highest = 'XNU native execution'
    elif milestones['attempted_handoff']:
        highest = 'DarwinBoot handoff attempted (no XNU execution observed)'
    elif milestones['entered_darwinboot']:
        highest = 'DarwinBoot entered (no handoff attempted)'
    elif stages['unixnu_menu']:
        highest = 'UniXNU menu'
    elif stages['uefi_init']:
        highest = 'UEFI init'
    elif stages['uboot_boot']:
        highest = 'U-Boot'
    else:
        highest = 'unknown'

    matched_faults = []
    if any(
        'config: none found' in h['text']
        or 'config: unixnu.toml' in h['text']
        or 'config: no boot entry found' in h['text']
        for h in stages['unixnu_menu']
    ):
        matched_faults.append('F02_UNIXNU_CONFIG_NOT_LOADED')
    if boot_refused or any('unsupported inputs' in h['text'] for h in stages['darwinboot_validate']):
        matched_faults.append('F03_DARWINBOOT_REFUSED')
    if any('NO WINDOW' in h['text'] for h in stages['darwinboot_memalloc']):
        matched_faults.append('F04_NO_MEMORY_WINDOW')
    if ebs_failed:
        matched_faults.append('F05_EBS_FAILURE')
    if milestones['attempted_handoff'] and not milestones['observed_native_xnu_execution']:
        matched_faults.append('F06_SILENCE_AFTER_HANDOFF')
    if wdt_reset_events:
        matched_faults.append('F07_WATCHDOG_RESET')
    if stages['panic_or_exception']:
        matched_faults.append('F08_EARLY_PANIC')
    if any('waiting for root' in h['text'].lower() or 'cannot mount root' in h['text'].lower() for h in stages['root_mount']):
        matched_faults.append('F10_NO_ROOT_DEVICE')

    def has_intervening_panic(start_line: int, end_line: int) -> bool:
        return any(start_line < pl < end_line for pl in panic_lines)

    checkpoints = {}
    highest_post_tc = 'not_reached'
    for idx, step in enumerate(POST_TRUSTCACHE_STEPS):
        enter_line = checkpoint_enter[step]
        entered = enter_line is not None
        pass_evidence = None
        if entered:
            candidates = []
            for later_step in POST_TRUSTCACHE_STEPS[idx + 1:]:
                later_line = checkpoint_enter[later_step]
                if later_line is not None and later_line > enter_line:
                    candidates.append({'line': later_line, 'kind': 'next_bootstrap_step', 'text': f'kernel_bootstrap: {later_step}'})
            if step == 'PE_lockdown_iokit':
                for ev in post_lockdown_evidence:
                    if ev['line'] > enter_line:
                        candidates.append(ev)
            candidates.sort(key=lambda item: item['line'])
            for cand in candidates:
                if not has_intervening_panic(enter_line, cand['line']):
                    pass_evidence = cand
                    break
        passed = pass_evidence is not None
        checkpoints[step] = {
            'entered': entered,
            'enter_line': enter_line,
            'passed': passed,
            'pass_evidence': pass_evidence,
        }
        if entered:
            highest_post_tc = f'{step}_entered'
        if passed:
            highest_post_tc = f'{step}_passed'

    if runtime_init_result == 'not_observed' and (
        checkpoints['trust_cache_init']['passed']
        or static_missing_zero
        or static_memory_map_missing
        or static_interface_unsupported
        or failed_modules
        or loaded_modules
        or skipped_modules
        or static_completed
        or attempted_module_count is not None
    ):
        runtime_init_result = 'passed_or_skipped_to_next_step'

    if failed_modules:
        static_cache_status = 'load_failed'
    elif static_interface_unsupported:
        static_cache_status = 'interface_unsupported'
    elif static_memory_map_missing:
        static_cache_status = 'memory_map_missing'
    elif static_missing_zero:
        static_cache_status = 'missing_zero_length'
    elif loaded_modules:
        static_cache_status = 'loaded'
    elif skipped_modules:
        static_cache_status = 'skipped_only'
    elif static_completed:
        static_cache_status = 'completed_without_loaded_module'
    elif checkpoints['trust_cache_init']['passed']:
        static_cache_status = 'indeterminate_passed_trust_cache_init'
    else:
        static_cache_status = 'not_observed'

    trustcache_diag = {
        'runtime_init_result': runtime_init_result,
        'amfi_interface_version': amfi_interface_version,
        'static_cache_status': static_cache_status,
        'attempted_module_count': attempted_module_count,
        'loaded_modules': loaded_modules,
        'skipped_modules': skipped_modules,
        'failed_modules': failed_modules,
        'events': trustcache_events,
    }
    post_trustcache_diag = {
        'steps': checkpoints,
        'highest_state': highest_post_tc,
        'kernel_do_post_done_line': kernel_do_post_done_line,
        'kernel_do_post_failed_line': kernel_do_post_failed_line,
        'note': 'kernel_bootstrap: <step> 仅证明进入该步骤；passed=True 需要无间隔 panic 的后续阶段证据。',
    }
    # ArmCpu::interrupt 的虚拟定时器分支只接收 PPI 27。重复打印同一次不能证明重装。
    timer_counts = [h['count'] for h in timer_irq_probes if h['intid'] == 27]
    first_timer_irq_observed = any(n >= 1 for n in timer_counts)
    recurring_timer_irq_observed = any(n >= 2 for n in timer_counts)
    interrupt_and_timer_diag = {
        'pe_arm_found_interrupt_controller_lines': pe_arm_found_intc_lines,
        'pe_arm_missing_interrupt_controller_lines': pe_arm_missing_intc_lines,
        'pe_arm_missing_timer_lines': pe_arm_missing_timer_lines,
        'pe_arm_missing_cpu_debug_lines': pe_arm_missing_debug_lines,
        'clock_init_seen': clock_init_line is not None,
        'clock_init_line': clock_init_line,
        'clock_init_proves_timer_irq': False,
        'fipspost_tick_samples': fipspost_ticks,
        'counter_advance_proves_timer_irq': False,
        'armcpu_irq_errors': armcpu_irq_errors,
        'timer_irq_probe_hits': timer_irq_probes,
        'first_timer_irq_observed': first_timer_irq_observed,
        'recurring_timer_irq_observed': recurring_timer_irq_observed,
    }

    stage_summary = {name: {'seen': bool(hits), 'count': len(hits), 'first_line': hits[0]['line'] if hits else None}
                     for name, hits in stages.items()}

    return {
        'schema': 'catintosh-xnu-serial-diag-v1',
        'source': source,
        'offline_only': True,
        'highest_stage': highest,
        'milestones': milestones,
        'stages': stage_summary,
        'details': {
            'serial_modes': serial_modes,
            'bootstrap_steps': bootstrap_steps,
            'online_cpus': online_cpus,
            'exceptions': exceptions,
            'trustcache': trustcache_diag,
            'post_trustcache_checkpoints': post_trustcache_diag,
            'interrupt_and_timer': interrupt_and_timer_diag,
            'display_and_gop': {
                'dsi0_uefi_lines': dsi0_uefi_lines,
                'gop_video_lines': gop_video_lines,
                'xnu_display_lines': xnu_display_lines,
                'dsi0_panel_prepared': any('EBF410173V1RQ' in h['text'] or 'Panel power/reset/backlight enabled' in h['text'] for h in dsi0_uefi_lines),
                'dsi_link_configured': any('final DSI-Link bandwidth' in h['text'] for h in dsi0_uefi_lines),
                'gop_nonzero_base': any(int(h['base'], 16) != 0 for h in gop_video_lines),
            },
            'root_and_userspace': {
                'bsd_root_lines': bsd_root_lines,
                'ramdisk_lines': ramdisk_lines,
                'launchd_lines': launchd_lines,
                'gui_compositor_lines': gui_compositor_lines,
                'springboard_lines': springboard_lines,
                'bsd_root_seen': bool(bsd_root_lines),
                'launchd_seen': bool(launchd_lines),
                'gui_compositor_seen': bool(gui_compositor_lines),
                'springboard_seen': bool(springboard_lines),
            },
            'input_devices': {
                'touch_lines': touch_input_lines,
                'usb_hid_lines': usb_hid_lines,
                'touch_seen': bool(touch_input_lines),
                'usb_hid_seen': bool(usb_hid_lines),
            },
            'wdt_window_seconds': wdt_window_s,
            'wdt_reset_events': wdt_reset_events,
            'post_handoff_resets': post_handoff_resets,
            'userspace_hits': userspace_hits,
            'darwinboot': base_report['darwinboot'],
            'memmap_block_count': base_report['memmap']['block_count'],
            'probe_register_count': base_report['summary']['probe_register_count'],
        },
        'matched_fault_ids': matched_faults,
        'fault_table': FAULT_TABLE,
    }


def diagnose_serial_file(path: Path) -> dict:
    return diagnose_serial_text(path.read_text(encoding='utf-8', errors='replace'), source=str(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', type=Path, required=True)
    parser.add_argument('--json-out', type=Path)
    args = parser.parse_args()
    try:
        report = diagnose_serial_file(args.log)
    except OSError as error:
        print(f'FAIL serial diagnose: {error}', file=sys.stderr)
        return 1
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    m = report['milestones']
    print(
        f"DIAG {args.log.name}: highest={report['highest_stage']!r} "
        f"db={m['entered_darwinboot']} handoff={m['attempted_handoff']} "
        f"xnu_exec={m['observed_native_xnu_execution']} "
        f"bootstrap={m['entered_xnu_kernel_bootstrap']} "
        f"userspace={m['reached_xnu_userspace']} "
        f"faults={report['matched_fault_ids']}"
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
