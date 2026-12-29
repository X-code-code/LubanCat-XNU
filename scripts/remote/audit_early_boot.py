#!/usr/bin/env python3
"""审计 LubanCat-4 首次 source 内核串口启动参数、__start 到首个故障点的源码顺序。

只读取补丁树源码与内核 Mach-O 字符串，不执行内核、不连接开发板。
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_xnu_source_kernel as vsk  # noqa: E402

RECOMMENDED_ARGS = [
    '-v', 'serial=3', 'debug=0x10014e', '-enable_kprintf_spam',
    'cpus=1', 'sheng-smp=0', 'startup_debug=1',
]
SERIAL_BITS_DEFAULT = {
    'SERIALMODE_OUTPUT': 0x01, 'SERIALMODE_INPUT': 0x02, 'SERIALMODE_SYNCDRAIN': 0x04,
    'SERIALMODE_BASE_TTY': 0x08, 'SERIALMODE_NO_IOLOG': 0x10, 'SERIALMODE_DKLOG': 0x20,
    'SERIALMODE_ON_DEMAND': 0x40,
}
DEBUG_BITS_DEFAULT = {
    'DB_HALT': 0x1, 'DB_NMI': 0x4, 'DB_KPRT': 0x8, 'DB_KDB': 0x10, 'DB_ARP': 0x40,
    'DB_KDP_BP_DIS': 0x80, 'DB_KDP_GETC_ENA': 0x200, 'DB_KERN_DUMP_ON_PANIC': 0x400,
    'DB_KERN_DUMP_ON_NMI': 0x800, 'DB_DBG_POST_CORE': 0x1000, 'DB_PANICLOG_DUMP': 0x2000,
    'DB_REBOOT_POST_CORE': 0x4000, 'DB_NMI_BTN_ENA': 0x8000, 'DB_DISABLE_LOCAL_CORE': 0x20000,
    'DB_DISABLE_GZIP_CORE': 0x40000, 'DB_DISABLE_CROSS_PANIC': 0x80000,
    'DB_REBOOT_ALWAYS': 0x100000, 'DB_DISABLE_STACKSHOT_TO_DISK': 0x200000,
    'DB_DEBUG_IP_INIT': 0x400000, 'DB_SOC_HALT_ENABLE': 0x800000,
}
OBSOLETE_DEBUG_BITS = {0x2: 'DB_PRT (obsolete)', 0x100: 'DB_LOG_PI_SCRN (obsolete)', 0x10000: 'DB_PRT_KDEBUG (removed)'}
EXPECTED_KERNEL_STRINGS = [
    'kprintf initialized', 'Serial mode specified: %08X',
    'corecrypto_kext_start (tracing disabled)', 'corecrypto_kext_start completed successfully',
    'FIPS Kernel POST Failed', 'image4 interface not available',
    'amfi interface not available', 'kernel_bootstrap: %s',
    'source corecrypto initialization failed', 'source corecrypto verification requires complete default POST',
]


def parse_source_defines(xnu_work):
    serial_path = xnu_work / 'osfmk/console/serial_protos.h'
    debug_path = xnu_work / 'osfmk/kern/debug.h'
    serial_bits = dict(SERIAL_BITS_DEFAULT)
    debug_bits = dict(DEBUG_BITS_DEFAULT)
    if serial_path.is_file():
        text = serial_path.read_text()
        found = {name: int(value, 0) for name, value in
                 re.findall(r'^[ \t]*#define\s+(SERIALMODE_\w+)\s+(0x[0-9A-Fa-f]+)',
                            text, re.MULTILINE)}
        serial_bits.update(found)
    if debug_path.is_file():
        text = debug_path.read_text()
        found = {name: int(value, 0) for name, value in
                 re.findall(r'^[ \t]*#define\s+(DB_\w+)\s+(0x[0-9A-Fa-f]+)',
                            text, re.MULTILINE)}
        debug_bits.update(found)
    return serial_bits, debug_bits


def parse_arg_value(args, name):
    for arg in args:
        if arg.startswith(name + '='):
            return arg.split('=', 1)[1]
    return None


def decode_boot_args(args, serial_bits, debug_bits):
    report = {'args': list(args), 'parsed': {}, 'notes': []}
    parsed = report['parsed']

    dash_v = '-v' in args
    parsed['-v'] = {
        'present': dash_v,
        'resolved_in_this_audit': False,
        'effect': '未在 XNU 10063 核心源码中找到 PE_parse_boot_argn("-v") 或等价 verbose 解析；不作为 XNU 串口输出开关',
    }

    serial_raw = parse_arg_value(args, 'serial')
    serial_value = int(serial_raw, 0) if serial_raw is not None else None
    serial_names = []
    if serial_value is not None:
        for name, bit in sorted(serial_bits.items(), key=lambda item: item[1]):
            if serial_value & bit:
                serial_names.append(name)
    parsed['serial'] = {
        'present': serial_raw is not None, 'raw': serial_raw, 'value': serial_value,
        'bits_set': serial_names,
        'output_enabled': bool(serial_value is not None and serial_value & serial_bits.get('SERIALMODE_OUTPUT', 1)),
        'input_enabled': bool(serial_value is not None and serial_value & serial_bits.get('SERIALMODE_INPUT', 2)),
        'sync_drain': bool(serial_value is not None and serial_value & serial_bits.get('SERIALMODE_SYNCDRAIN', 4)),
        'on_demand_without_input': bool(
            serial_value is not None
            and serial_value & serial_bits.get('SERIALMODE_ON_DEMAND', 0x40)
            and not serial_value & serial_bits.get('SERIALMODE_INPUT', 2)),
    }
    if serial_value == 3:
        report['notes'].append('serial=3 = SERIALMODE_OUTPUT|SERIALMODE_INPUT；仍需 ADT uart16550 节点与 ml_io_map 成功。')

    debug_raw = parse_arg_value(args, 'debug')
    debug_value = int(debug_raw, 0) if debug_raw is not None else None
    debug_names, unknown_bits = [], []
    if debug_value is not None:
        for name, bit in sorted(debug_bits.items(), key=lambda item: item[1]):
            if debug_value & bit:
                debug_names.append(name)
        accounted = 0
        for bit in debug_bits.values():
            accounted |= bit
        remaining = debug_value & ~accounted
        for bit in range(0, 64):
            if remaining & (1 << bit):
                unknown_bits.append({'bit': hex(1 << bit),
                                     'name': OBSOLETE_DEBUG_BITS.get(1 << bit, 'unknown')})
    parsed['debug'] = {
        'present': debug_raw is not None, 'raw': debug_raw, 'value': debug_value,
        'bits_set': debug_names, 'unknown_or_obsolete_bits': unknown_bits,
        'db_kprt': bool(debug_value is not None and debug_value & debug_bits.get('DB_KPRT', 8)),
        'db_halt': bool(debug_value is not None and debug_value & debug_bits.get('DB_HALT', 1)),
        'db_nmi': bool(debug_value is not None and debug_value & debug_bits.get('DB_NMI', 4)),
        'db_reboot_always': bool(debug_value is not None and
                                 debug_value & debug_bits.get('DB_REBOOT_ALWAYS', 0x100000)),
    }

    spam = '-enable_kprintf_spam' in args
    parsed['-enable_kprintf_spam'] = {
        'present': spam,
        'effect': 'DEVELOPMENT 构建中仅在 PE_init_kprintf_config 中清除 disable_kprintf_output；还需要 debug 的 DB_KPRT 位清除 disable_serial_output。',
    }
    parsed['cpus'] = {
        'present': parse_arg_value(args, 'cpus') is not None,
        'raw': parse_arg_value(args, 'cpus'),
        'value': int(parse_arg_value(args, 'cpus'), 0) if parse_arg_value(args, 'cpus') else None,
        'cpumask_present': parse_arg_value(args, 'cpumask') is not None,
    }
    if parsed['cpus']['present'] and parsed['cpus']['cpumask_present']:
        report['notes'].append('cpus 与 cpumask 不能同时使用，arm_init 会 panic。')
    parsed['sheng-smp'] = {
        'present': parse_arg_value(args, 'sheng-smp') is not None,
        'raw': parse_arg_value(args, 'sheng-smp'),
        'value': int(parse_arg_value(args, 'sheng-smp'), 0) if parse_arg_value(args, 'sheng-smp') else None,
        'effect': 'ArmCpu 驱动次核启动开关；等于 0 时不启动从核，与 cpus=1 一致。',
    }
    parsed['startup_debug'] = {
        'present': parse_arg_value(args, 'startup_debug') is not None,
        'raw': parse_arg_value(args, 'startup_debug'),
        'value': int(parse_arg_value(args, 'startup_debug'), 0) if parse_arg_value(args, 'startup_debug') else None,
        'verbose': bool(parse_arg_value(args, 'startup_debug') and
                        int(parse_arg_value(args, 'startup_debug'), 0) & 1),
    }
    parsed['XNU_BOOT_PROGRESS'] = {
        'present': parse_arg_value(args, 'XNU_BOOT_PROGRESS') is not None,
        'note': '编译期开关而非 boot-arg；依赖 UFS/owner-root 审计，本板不启用。',
    }
    report['send_to_uart_possible'] = bool(
        parsed['debug']['db_kprt'] and spam and parsed['serial']['output_enabled'])
    report['recommended_ok'] = bool(
        report['send_to_uart_possible'] and parsed['serial']['input_enabled']
        and not parsed['serial']['on_demand_without_input']
        and not parsed['debug']['db_halt'])
    return report


def line_number(text, needle, start=0):
    position = text.find(needle, start)
    return text[:position].count('\n') + 1 if position >= 0 else None


def audit_source(xnu_work):
    result = {'checks': {}}
    checks = result['checks']
    arm_init = (xnu_work / 'osfmk/arm/arm_init.c').read_text()
    pe_kprintf = (xnu_work / 'pexpert/arm/pe_kprintf.c').read_text()
    pe_serial = (xnu_work / 'pexpert/arm/pe_serial.c').read_text()
    startup = (xnu_work / 'osfmk/kern/startup.c').read_text()
    prng = (xnu_work / 'osfmk/prng/prng_random.c').read_text()

    markers = [
        ('arm_vm_init enter', 'boot_progress_stage("arm_vm_init enter");'),
        ('arm_vm_init', 'arm_vm_init(xmaxmem, args);'),
        ('serial_init', 'const unsigned int serial_exists = serial_init();'),
        ('startup_kprintf_phase', 'kernel_startup_initialize_upto(STARTUP_SUB_KPRINTF);'),
        ('kprintf_initialized', 'kprintf("kprintf initialized\\n");'),
        ('serialmode_parse', 'PE_parse_boot_argn("serial", &serialmode, sizeof(serialmode))'),
        ('serialmode_print', 'kprintf("Serial mode specified: %08X\\n", serialmode);'),
    ]
    positions = {name: arm_init.find(text) for name, text in markers}
    result['arm_init_sequence'] = {
        name: {'line': line_number(arm_init, text), 'present': positions[name] >= 0}
        for name, text in markers
    }
    ordered = all(positions[name] >= 0 for name, _ in markers) and list(positions.values()) == sorted(positions.values())
    checks['arm_init_serial_sequence_ordered'] = ordered

    checks['kprintf_config_startup_tunable_last'] = bool(
        'STARTUP(TUNABLES, STARTUP_RANK_LAST, PE_init_kprintf_config)' in pe_kprintf)
    checks['db_kprt_clears_disable_serial_output'] = bool(
        'if (debug_boot_arg & DB_KPRT)' in pe_kprintf
        and 'disable_serial_output = false;' in pe_kprintf)
    checks['development_kprintf_spam_clears_output'] = bool(
        '#elif DEVELOPMENT' in pe_kprintf
        and 'PE_parse_boot_argn("-enable_kprintf_spam"' in pe_kprintf
        and 'disable_kprintf_output = false;' in pe_kprintf)
    checks['kprintf_startup_selects_serial'] = bool(
        'STARTUP(KPRINTF, STARTUP_RANK_FIRST, PE_init_kprintf)' in pe_kprintf
        and 'if (serial_init())' in pe_kprintf and 'PE_kputc = serial_putc_crlf;' in pe_kprintf)
    result['pe_kprintf_lines'] = {
        'config_startup_line': line_number(pe_kprintf, 'STARTUP(TUNABLES, STARTUP_RANK_LAST, PE_init_kprintf_config)'),
        'kprintf_startup_line': line_number(pe_kprintf, 'STARTUP(KPRINTF, STARTUP_RANK_FIRST, PE_init_kprintf)'),
    }

    checks['uart16550_registration_present'] = bool(
        'SecureDTFindEntry("name", "uart16550"' in pe_serial
        and 'u16550_base_vaddr = ml_io_map(soc_base + *reg_prop' in pe_serial)
    result['uart16550'] = {
        'node_name': 'uart16550',
        'reg_default_shift': 2,
        'reg_default_width': 4,
        'init_masks_ier_without_reprogramming_line': 'u16550_write(U16550_IER, 0);' in pe_serial
        and 'U16550_LCR' not in pe_serial,
        'tx_spin_reads': 20000,
        'registration_line': line_number(pe_serial, 'SecureDTFindEntry("name", "uart16550"'),
    }
    checks['uart16550_does_not_reprogram_baud_line'] = result['uart16550']['init_masks_ier_without_reprogramming_line']

    checks['startup_bootstrap_sorts_entries'] = bool(
        'kernel_startup_bootstrap(void)' in startup and 'qsort(startup_entries' in startup)
    checks['startup_debug_verbose_tunable_present'] = bool(
        'TUNABLE(startup_debug_t, startup_debug, "startup_debug", 0)' in startup)
    checks['kernel_bootstrap_log_requires_verbose'] = bool(
        '(startup_debug & STARTUP_DEBUG_VERBOSE)' in startup and 'kernel_bootstrap: %s' in startup)
    checks['source_corecrypto_early_boot_first'] = bool(
        'STARTUP(EARLY_BOOT, STARTUP_RANK_FIRST, source_corecrypto14_bootstrap)' in prng)
    checks['bootstrap_runs_source_corecrypto_at_early_boot'] = bool(
        'kernel_startup_initialize_upto(STARTUP_SUB_EARLY_BOOT);' in startup)
    early_pos = startup.find('kernel_startup_initialize_upto(STARTUP_SUB_EARLY_BOOT);')
    trust_pos = startup.find('trust_cache_runtime_init();', early_pos if early_pos >= 0 else 0)
    if trust_pos < 0:
        trust_pos = startup.find('trust_cache_runtime_init();')
    checks['trust_cache_after_early_boot'] = bool(early_pos >= 0 and trust_pos > early_pos)
    result['kernel_bootstrap_order'] = {
        'early_boot_line': line_number(startup, 'kernel_startup_initialize_upto(STARTUP_SUB_EARLY_BOOT);'),
        'trust_cache_init_line': line_number(startup, 'trust_cache_runtime_init();'),
        'source_corecrypto_startup_line': line_number(prng, 'STARTUP(EARLY_BOOT, STARTUP_RANK_FIRST, source_corecrypto14_bootstrap)'),
    }
    checks['arm_init_later_platform_and_machine_startup'] = bool(
        arm_init.find('PE_init_platform(TRUE, &BootCpuData);') > arm_init.find('arm_vm_init(xmaxmem, args);')
        and arm_init.find('machine_startup(args);') > 0
        and 'SecureDTGetProperty(chosen, "dram-base"' in arm_init
        and 'SecureDTGetProperty(chosen, "dram-size"' in arm_init)

    # -v has no XNU core parser in this tree.
    v_parser_hits = []
    for relative in ('osfmk', 'bsd', 'pexpert', 'libkern', 'iokit', 'security'):
        directory = xnu_work / relative
        if not directory.is_dir():
            continue
        for path in directory.rglob('*'):
            if path.suffix not in ('.c', '.cpp', '.h', '.s') or not path.is_file():
                continue
            text = path.read_text(errors='replace')
            if '"-v"' in text and 'PE_parse_boot_argn' in text:
                for line_number_, line in enumerate(text.splitlines(), 1):
                    if '"-v"' in line and 'PE_parse_boot_argn' in line:
                        v_parser_hits.append({'file': str(path.relative_to(xnu_work)),
                                              'line': line_number_, 'text': line.strip()[:160]})
    result['minus_v_xnu_parser_hits'] = v_parser_hits
    checks['minus_v_no_xnu_parser'] = not v_parser_hits
    return result


def audit_kernel(kernel_path):
    data = kernel_path.read_bytes()
    macho = vsk.parse_macho(data)
    symbols = vsk.macho_symbols(data, macho)
    defined = {name: entry for name, entry in symbols.items()
               if (entry['type'] & vsk.N_TYPE) == vsk.N_SECT}
    strings = {text: (text.encode() in data) for text in EXPECTED_KERNEL_STRINGS}
    result = {
        'path': str(kernel_path), 'sha256': vsk.sha256_file(kernel_path), 'bytes': len(data),
        'entry_pc': hex(macho['entry_pc']) if macho['entry_pc'] is not None else None,
        'start_symbol': hex(defined['__start']['value']) if '__start' in defined else None,
        'start_first_cpu_present': '_start_first_cpu' in defined,
        'strings': strings,
        'checks': {
            'entry_pc_is_start': bool(
                macho['entry_pc'] is not None and '__start' in defined
                and macho['entry_pc'] == defined['__start']['value']),
            'start_first_cpu_linked': '_start_first_cpu' in defined,
            'early_serial_strings_present': all(strings[text] for text in (
                'kprintf initialized', 'Serial mode specified: %08X')),
            'corecrypto_and_trustcache_strings_present': all(strings[text] for text in (
                'corecrypto_kext_start (tracing disabled)',
                'corecrypto_kext_start completed successfully', 'FIPS Kernel POST Failed',
                'image4 interface not available', 'amfi interface not available')),
        },
    }
    return result


def build_report(tree, xnu_work=None, kernel=None, args=None):
    tree = tree.resolve() if tree else None
    xnu_work = Path(xnu_work).resolve() if xnu_work else (tree / '.cache/xnu-work' if tree else None)
    kernel = Path(kernel).resolve() if kernel else (tree / vsk.SEALED_REL if tree else None)
    args = list(args or RECOMMENDED_ARGS)
    report = {'args': args, 'checks': {}, 'runtime_executed': False, 'board_touched': False}
    checks = report['checks']

    if xnu_work and xnu_work.is_dir():
        serial_bits, debug_bits = parse_source_defines(xnu_work)
        report['source_audit'] = audit_source(xnu_work)
        checks.update(report['source_audit']['checks'])
    else:
        serial_bits, debug_bits = SERIAL_BITS_DEFAULT, DEBUG_BITS_DEFAULT
        report['source_audit'] = {'present': False}

    report['boot_args'] = decode_boot_args(args, serial_bits, debug_bits)
    checks['boot_args_enable_uart_kprintf'] = report['boot_args']['send_to_uart_possible']
    checks['recommended_args_consistent'] = report['boot_args']['recommended_ok']

    if kernel and kernel.is_file():
        report['kernel_audit'] = audit_kernel(kernel)
        checks.update(report['kernel_audit']['checks'])
    else:
        report['kernel_audit'] = {'present': False}

    report['startup_stages'] = [
        {'stage': 'entry', 'location': '__start -> start_first_cpu (osfmk/arm64/start.s)',
         'observable': False, 'risk': 'boot_args 指针/字段无效或页表池耗尽时静默停住或异常循环'},
        {'stage': 'early_mm', 'location': 'common_start -> arm_init (osfmk/arm64/start.s, osfmk/arm/arm_init.c)',
         'observable': False, 'risk': 'MMU/页表/异常向量问题在串口初始化前发生时为静默'},
        {'stage': 'platform_topology', 'location': 'PE_init_platform(FALSE,args), ml_parse_cpu_topology, cpu_bootstrap, kernel_startup_bootstrap',
         'observable': False, 'risk': 'ADT、boot CPU MPIDR、TUNABLES/TIMEOUTS/LOCKS 初始化失败可在串口前 panic'},
        {'stage': 'vm_and_serial', 'location': 'arm_vm_init -> serial_init -> kernel_startup_initialize_upto(KPRINTF)',
         'observable': False, 'risk': 'arm_vm_init 失败或 uart16550 节点/映射缺失时无串口输出'},
        {'stage': 'first_uart_line', 'location': 'arm_init: kprintf("kprintf initialized\\n")',
         'observable': True, 'expected': 'kprintf initialized'},
        {'stage': 'serial_mode_line', 'location': 'arm_init: Serial mode specified: %08X',
         'observable': True, 'expected': 'Serial mode specified: 00000003'},
        {'stage': 'kernel_bootstrap', 'location': 'machine_startup -> kernel_bootstrap -> kernel_bootstrap_thread',
         'observable': True, 'expected': 'startup_debug=1 的 kernel_bootstrap 阶段日志'},
        {'stage': 'source_corecrypto_post', 'location': 'kernel_startup_initialize_upto(EARLY_BOOT) -> source_corecrypto14_bootstrap -> corecrypto_kext_start -> fipspost_post',
         'observable': True, 'expected': 'corecrypto_kext_start (tracing disabled) / completed successfully；失败则 FIPS Kernel POST Failed'},
        {'stage': 'trust_cache_init', 'location': 'kernel_bootstrap_thread: trust_cache_runtime_init()',
         'observable': True, 'expected': '当前无 Image4/AMFI 注册者，预期 panic: image4 interface not available'},
    ]
    report['first_known_post_post_blocker'] = 'trust_cache_runtime_init(): image4 interface not available (see docs/30)'
    report['all_checks_pass'] = all(checks.values())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path)
    parser.add_argument('--xnu-work', type=Path)
    parser.add_argument('--kernel', type=Path)
    parser.add_argument('--arg', action='append', dest='args',
                        help='覆盖推荐 boot-arg（可重复；不指定则使用第 9 轮推荐参数）')
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    if args.tree is None and (args.xnu_work is None or args.kernel is None):
        parser.error('需要 --tree 或同时提供 --xnu-work 与 --kernel')
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f'output directory not empty: {out}')
    out.mkdir(parents=True, exist_ok=True)
    report = build_report(args.tree, args.xnu_work, args.kernel, args.args)
    (out / 'early-boot.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    for name, ok in report['checks'].items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    parsed = report['boot_args']['parsed']
    print(f"debug bits: {parsed['debug']['bits_set']} obsolete/unknown={parsed['debug']['unknown_or_obsolete_bits']}")
    print(f"serial bits: {parsed['serial']['bits_set']}")
    print(f"send_to_uart_possible: {report['boot_args']['send_to_uart_possible']}")
    print(f"first_uart_line: {report['startup_stages'][4]['expected']}")
    print(f"first_known_post_post_blocker: {report['first_known_post_post_blocker']}")
    print(f"all_checks_pass: {report['all_checks_pass']}")
    return 0 if report['all_checks_pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
