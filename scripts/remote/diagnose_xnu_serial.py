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
            bootstrap_steps.append({'line': lineno, 'step': m_bs.group(1).strip()})
        m_cpu = CPU_ONLINE_RE.search(line)
        if m_cpu:
            online_cpus.append({'line': lineno, 'cpu': int(m_cpu.group(1))})
        if USERSPACE_RE.search(line):
            userspace_hits.append({'line': lineno, 'text': line[:220]})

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
    if any('Waiting for root' in h['text'] or 'cannot mount root' in h['text'].lower() for h in stages['root_mount']):
        matched_faults.append('F10_NO_ROOT_DEVICE')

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
