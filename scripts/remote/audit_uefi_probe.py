#!/usr/bin/env python3
"""审计 UEFI 只读探针源码，并在主机侧模拟其串口输出（不执行固件/硬件）。

审计规则：
  - 仅允许 `mrs` 内联汇编读取系统寄存器，禁止 `msr`/内存/缓存/TLB 写操作；
  - 禁止 ExitBootServices、文件系统、块设备、启动服务、重置/加载镜像等 UEFI 调用；
  - 禁止解引用写或全局可变状态；
  - EL2 寄存器（HCR_EL2/SCTLR_EL2/TCR_EL2）只能在 CurrentEL == EL2 条件分支内输出；
  - 输出只使用 console_out->output。
模拟输出仅用于测试串口日志解析器，明确标记 synthetic/hardware_executed=false。
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE = ROOT / 'src/uefi_probe.c'

REGISTERS = [
    'MPIDR_EL1', 'MIDR_EL1', 'REVIDR_EL1', 'ID_AA64PFR0_EL1', 'ID_AA64PFR1_EL1',
    'ID_AA64ISAR0_EL1', 'ID_AA64ISAR1_EL1', 'ID_AA64ISAR2_EL1', 'ID_AA64MMFR0_EL1',
    'ID_AA64MMFR1_EL1', 'ID_AA64MMFR2_EL1', 'ID_AA64DFR0_EL1', 'CTR_EL0', 'CLIDR_EL1', 'DCZID_EL0',
    'CNTFRQ_EL0', 'SCTLR_EL1', 'TCR_EL1',
]
EL2_REGISTERS = ['HCR_EL2', 'SCTLR_EL2', 'TCR_EL2']
FORBIDDEN_SYMBOLS = [
    'ExitBootServices', 'gBS', 'gRT', 'SimpleFileSystem', 'BlockIo', 'LoadedImage',
    'ReadFile', 'WriteFile', 'SetVariable', 'ResetSystem', 'LoadImage', 'StartImage',
    'EFI_FILE', 'fopen', 'fwrite', 'fread', 'open(', 'write(', 'memcpy', 'memset',
]
FORBIDDEN_ASM = re.compile(
    r'\b(msr|str|strb|strh|ldr|ldp|stp|stxr|ldxr|dc|ic|tlbi|dsb|isb|svc|hvc|smc|wfi|wfe|eret)\b')
WRITE_DEREF = re.compile(r'(?:^|[;{}])\s*\(\s*\*[^)]*\)\s*=(?!=)|(?:^|[;{}])\s*\*\s*[^;\n=]+=(?!=)', re.M)
STATIC_VAR = re.compile(r'\bstatic\s+[A-Za-z_][\w\s\*]*\s+[A-Za-z_]\w*\s*(?:=|;)')


class ProbeAuditError(ValueError):
    pass


def strip_comments(source):
    source = re.sub(r'/\*.*?\*/', '', source, flags=re.S)
    source = re.sub(r'//[^\n]*', '', source)
    return source


def audit_probe(source_text):
    code = strip_comments(source_text)
    errors = []
    asm_instructions = re.findall(r'__asm__\s+volatile\s*\(\s*"([^"]*)"', code)
    mrs = [ins for ins in asm_instructions if ins.strip().startswith('mrs ')]
    if not asm_instructions:
        errors.append('no inline asm found')
    if len(mrs) != len(asm_instructions):
        bad = [ins for ins in asm_instructions if ins not in mrs]
        errors.append(f'non-mrs inline asm: {bad}')
    for ins in asm_instructions:
        if FORBIDDEN_ASM.search(ins):
            errors.append(f'forbidden asm mnemonic: {ins}')
        if 'mrs' in ins and not ins.strip().startswith('mrs '):
            errors.append(f'mrs not at asm start: {ins}')
    for symbol in FORBIDDEN_SYMBOLS:
        if symbol in code:
            errors.append(f'forbidden UEFI/system symbol: {symbol}')
    if WRITE_DEREF.search(code):
        errors.append('dereference write found')
    if STATIC_VAR.search(code):
        errors.append('static mutable state found')
    if not re.search(r'if\s*\(\s*!\s*table\s*\|\|\s*!\s*table->console_out\s*\|\|\s*!\s*table->console_out->output\s*\)', code):
        errors.append('missing console_out null validation')
    if 'return (1ULL << 63) | 2;' not in code:
        errors.append('missing EFI_INVALID_PARAMETER return')
    if 'out->output(out, label)' not in code or 'out->output(out, text)' not in code:
        errors.append('print_hex output path unexpected')
    # EL2 conditional block boundary
    marker = 'if (((current_el >> 2) & 3ULL) == 2ULL) {'
    if marker not in code:
        errors.append('missing EL2 conditional guard')
        el2_block = ''
    else:
        start = code.index(marker)
        depth = 0
        end = None
        for index in range(code.index('{', start), len(code)):
            if code[index] == '{':
                depth += 1
            elif code[index] == '}':
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        el2_block = code[start:end] if end else ''
    for reg in EL2_REGISTERS:
        if f'REPORT({reg})' not in el2_block:
            errors.append(f'{reg} not in EL2-only block')
        outside = code.replace(el2_block, '')
        if f'REPORT({reg})' in outside:
            errors.append(f'{reg} reported outside EL2 guard')
    for reg in REGISTERS:
        if f'REPORT({reg})' not in code and f'REPORT_ENC("{reg}"' not in code:
            errors.append(f'missing register {reg}')
    if 'REPORT_ENC("ID_AA64ISAR2_EL1", "S3_0_C0_C6_2")' not in code:
        errors.append('missing encoded ID_AA64ISAR2_EL1 read')
    if 'mrs %0, CurrentEL' not in code:
        errors.append('missing CurrentEL read')
    return {
        'source': str(DEFAULT_SOURCE),
        'checks': {
            'only_mrs_inline_asm': len(mrs) == len(asm_instructions) and len(mrs) > 0,
            'no_forbidden_symbols': not any(s in code for s in FORBIDDEN_SYMBOLS),
            'no_pointer_write': not WRITE_DEREF.search(code),
            'no_mutable_global_state': not STATIC_VAR.search(code),
            'console_out_null_checked': 'missing console_out null validation' not in errors,
            'efi_invalid_parameter_return': 'missing EFI_INVALID_PARAMETER return' not in errors,
            'el2_registers_guarded': all(f'REPORT({r})' in el2_block for r in EL2_REGISTERS),
        },
        'mrs_count': len(mrs),
        'asm_count': len(asm_instructions),
        'registers_reported': ['CurrentEL', *REGISTERS, *EL2_REGISTERS],
        'el2_registers': EL2_REGISTERS,
        'errors': errors,
        'read_only_audit_passed': not errors,
    }


def simulate_output(source_text, current_el=4, values=None):
    audit = audit_probe(source_text)
    if not audit['read_only_audit_passed']:
        raise ProbeAuditError('probe audit failed: ' + '; '.join(audit['errors']))
    values = dict(values or {})
    # Deterministic synthetic values for host-side parser tests, not hardware observations.
    for index, reg in enumerate(['CurrentEL', *REGISTERS], start=1):
        values.setdefault(reg, (0x1000 + index) if reg == 'CurrentEL' else 0x1000000000000000 | index)
    values['CurrentEL'] = current_el
    for index, reg in enumerate(EL2_REGISTERS, start=1):
        values.setdefault(reg, 0x2000000000000000 | index)
    lines = ['CatintoshProbe: BSP read-only CPU ID dump\r\n']
    records = []
    line = f"Catintosh CurrentEL 0x{current_el:016x}"
    lines.append(line + '\r\n')
    records.append({'line': 2, 'register': 'CurrentEL', 'value': current_el})
    number = 3
    for reg in REGISTERS:
        value = values[reg]
        lines.append(f'Catintosh {reg} 0x{value:016x}\r\n')
        records.append({'line': number, 'register': reg, 'value': value})
        number += 1
    el2_included = ((current_el >> 2) & 3) == 2
    if el2_included:
        for reg in EL2_REGISTERS:
            value = values[reg]
            lines.append(f'Catintosh {reg} 0x{value:016x}\r\n')
            records.append({'line': number, 'register': reg, 'value': value})
            number += 1
    return {
        'audit': audit,
        'simulation': {
            'hardware_executed': False, 'firmware_executed': False, 'synthetic_values': True,
            'current_el': current_el, 'el1_handoff': current_el == 4,
            'el2_lines_included': el2_included, 'lines': lines, 'records': records,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', default=str(DEFAULT_SOURCE))
    parser.add_argument('--simulate', action='store_true', help='输出主机模拟串口日志')
    parser.add_argument('--current-el', type=lambda x: int(x, 0), default=4)
    parser.add_argument('--json-out')
    args = parser.parse_args()
    text = Path(args.source).read_text()
    if args.simulate:
        try:
            report = simulate_output(text, args.current_el)
        except ProbeAuditError as error:
            print(f'FAIL probe simulation: {error}', file=sys.stderr)
            return 1
    else:
        report = {'audit': audit_probe(text)}
        if not report['audit']['read_only_audit_passed']:
            print('FAIL probe audit: ' + '; '.join(report['audit']['errors']), file=sys.stderr)
            return 1
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    audit = report['audit']
    print(f"PASS read-only UEFI probe audit: {audit['mrs_count']} mrs asm sites, "
          f"{len(audit['registers_reported'])} registers, EL2 guarded={audit['checks']['el2_registers_guarded']}")
    if args.simulate:
        sim = report['simulation']
        print(f"  host simulation: CurrentEL={sim['current_el']:#x} EL2_lines={sim['el2_lines_included']} "
              f"hardware_executed={sim['hardware_executed']} lines={len(sim['lines'])}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
