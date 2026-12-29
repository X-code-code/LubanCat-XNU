#!/usr/bin/env python3
"""将 Apple 签名的 legacy v1 RestoreTrustCache（IM4P rtsc，22 B/项）无损封装为 v2（24 B/项）追加至官方 TrustCache bundle。

约束：
- 模块 0/1 必须保持与输入官方 bundle 逐字节一致；
- 仅转换容器布局（在每条 20 B CDHash + hash_type + flags 后补 constraint_category=0, reserved=0）；
- 严禁伪造、修改或排序覆盖任意哈希；仅允许原本严格升序且 hash_type in 1..4 的真实条目。
"""
import argparse
import hashlib
import json
import pathlib
import struct
import sys


def _read_der_len(buf: bytes, pos: int) -> tuple[int, int]:
    if pos >= len(buf):
        raise ValueError("truncated DER length")
    first = buf[pos]
    pos += 1
    if first & 0x80:
        count = first & 0x7F
        if count == 0 or pos + count > len(buf):
            raise ValueError("invalid DER indefinite/truncated length")
        length = int.from_bytes(buf[pos:pos + count], "big")
        return length, pos + count
    return first, pos


def unwrap_im4p_rtsc(raw: bytes) -> bytes:
    """剥离 IM4P (rtsc) 外层 DER，返回原始 TrustCache payload。"""
    if len(raw) < 4 or raw[0] != 0x30:
        raise ValueError("RestoreTrustCache is not a DER SEQUENCE (IM4P)")
    seq_len, pos = _read_der_len(raw, 1)
    if pos + seq_len != len(raw):
        raise ValueError("IM4P DER SEQUENCE length mismatch")
    fields: list[tuple[int, bytes]] = []
    while pos < len(raw):
        tag = raw[pos]
        pos += 1
        flen, pos = _read_der_len(raw, pos)
        if pos + flen > len(raw):
            raise ValueError("truncated IM4P field")
        fields.append((tag, raw[pos:pos + flen]))
        pos += flen
    if len(fields) < 4 or fields[0][1] != b"IM4P" or fields[1][1] != b"rtsc" or fields[3][0] != 0x04:
        raise ValueError("expected IM4P type 'rtsc' with OCTET STRING payload at index 3")
    return fields[3][1]


def convert_v1_to_v2_module(payload: bytes) -> tuple[bytes, dict]:
    """将 legacy v1（24 B 头 + N * 22 B）无损转换为 v2（24 B 头 + N * 24 B）。"""
    if len(payload) < 24:
        raise ValueError("v1 trustcache payload shorter than 24-byte header")
    version = struct.unpack_from("<I", payload, 0)[0]
    uuid_bytes = payload[4:20]
    entry_count = struct.unpack_from("<I", payload, 20)[0]
    if version != 1:
        raise ValueError(f"expected legacy trustcache version 1, got {version}")
    expected_len = 24 + entry_count * 22
    if len(payload) != expected_len:
        raise ValueError(f"v1 payload size mismatch: got {len(payload)}, expected {expected_len}")
    if entry_count == 0:
        raise ValueError("refusing empty v1 trustcache module")

    out_entries: list[bytes] = []
    prev_hash: bytes | None = None
    for idx in range(entry_count):
        base = 24 + idx * 22
        cdhash = payload[base:base + 20]
        hash_type = payload[base + 20]
        flags = payload[base + 21]
        if hash_type < 1 or hash_type > 4:
            raise ValueError(f"entry {idx}: invalid hash_type {hash_type}")
        if prev_hash is not None and cdhash <= prev_hash:
            raise ValueError(f"entry {idx}: CDHash not strictly ascending")
        prev_hash = cdhash
        out_entries.append(cdhash + bytes((hash_type, flags, 0, 0)))

    mod_v2 = struct.pack("<I16sI", 2, uuid_bytes, entry_count) + b"".join(out_entries)
    if len(mod_v2) != 24 + entry_count * 24:
        raise AssertionError("internal v2 length mismatch")
    info = {
        "source_version": version,
        "source_uuid": uuid_bytes.hex(),
        "source_entries": entry_count,
        "source_payload_sha256": hashlib.sha256(payload).hexdigest(),
        "module_v2_sha256": hashlib.sha256(mod_v2).hexdigest(),
    }
    return mod_v2, info


def parse_bundle(bundle: bytes) -> list[bytes]:
    if len(bundle) < 8:
        raise ValueError("trustcache bundle too small")
    count = struct.unpack_from("<I", bundle, 0)[0]
    if count == 0 or count > 127 or 4 + count * 4 > len(bundle):
        raise ValueError(f"invalid module count {count}")
    starts = list(struct.unpack_from(f"<{count}I", bundle, 4))
    ends = starts[1:] + [len(bundle)]
    modules: list[bytes] = []
    for idx, (s, e) in enumerate(zip(starts, ends)):
        if s < 4 + count * 4 or (s & 3) or e < s or e > len(bundle) or e - s < 24:
            raise ValueError(f"invalid module {idx} bounds [{s}, {e})")
        mod = bundle[s:e]
        ver, ecnt = struct.unpack_from("<I", mod, 0)[0], struct.unpack_from("<I", mod, 20)[0]
        if ver != 2 or len(mod) != 24 + ecnt * 24:
            raise ValueError(f"module {idx} is not valid v2")
        modules.append(mod)
    return modules


def build_bundle(modules: list[bytes]) -> bytes:
    header_len = 4 + 4 * len(modules)
    cursor = header_len
    offsets: list[int] = []
    for mod in modules:
        if cursor & 3:
            raise ValueError("unaligned module offset")
        offsets.append(cursor)
        cursor += len(mod)
    return struct.pack(f"<{1 + len(modules)}I", len(modules), *offsets) + b"".join(modules)


def append_restore_trustcache(bundle_bytes: bytes, rtsc_im4p_bytes: bytes) -> tuple[bytes, dict]:
    modules = parse_bundle(bundle_bytes)
    payload = unwrap_im4p_rtsc(rtsc_im4p_bytes)
    mod_v2, conv_info = convert_v1_to_v2_module(payload)
    out_modules = modules + [mod_v2]
    out_bundle = build_bundle(out_modules)
    # 独立回读验证原模块逐字节不变。
    re_mods = parse_bundle(out_bundle)
    if re_mods[:-1] != modules or re_mods[-1] != mod_v2:
        raise AssertionError("round-trip module preservation check failed")
    meta = {
        "schema": "catintosh-trustcache-append-restore/1",
        "source_bundle_sha256": hashlib.sha256(bundle_bytes).hexdigest(),
        "source_rtsc_im4p_sha256": hashlib.sha256(rtsc_im4p_bytes).hexdigest(),
        "conversion": "lossless v1(22B)->v2(24B) container (constraint_category=0, reserved=0); zero forged hashes",
        "module_count": len(out_modules),
        "entries": [struct.unpack_from("<I", m, 20)[0] for m in out_modules],
        "modules_sha256": [hashlib.sha256(m).hexdigest() for m in out_modules],
        "bundle_bytes": len(out_bundle),
        "bundle_sha256": hashlib.sha256(out_bundle).hexdigest(),
        **conv_info,
    }
    return out_bundle, meta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=pathlib.Path, required=True, help="Official v2 trustcache bundle")
    parser.add_argument("--restore-im4p", type=pathlib.Path, required=True, help="Apple IM4P rtsc file")
    parser.add_argument("--out", type=pathlib.Path, required=True, help="Output v2 trustcache bundle")
    parser.add_argument("--json-out", type=pathlib.Path, help="Optional metadata JSON path")
    args = parser.parse_args()

    out_bundle, meta = append_restore_trustcache(
        args.bundle.read_bytes(), args.restore_im4p.read_bytes()
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(out_bundle)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"OK {args.out} ({len(out_bundle)} B) entries={meta['entries']} sha256={meta['bundle_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
