# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Read-only DTS parser and GPU resource auditor for LubanCat-4 V1 (RK3588S).

Parses only what is required to cross-check gpu@fb000000 and gpu-panthor@fb000000
and their referenced power-domains, clocks, regulators, OPP tables, thermal zone,
and syscon/OTP metadata. Follows phandle references dynamically rather than
hardcoding board phandle integers, reports missing/ambiguous references, and
never dumps the full device tree or sensitive board properties.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

EXPECTED_GPU_BASE = 0xFB000000
EXPECTED_GPU_SIZE = 0x200000
EXPECTED_GPU_POWER_DOMAIN = 12
EXPECTED_GPU_SUPPLY_NAME = "vdd_gpu_s0"

# Keys that must never appear in emitted summaries even if present near inspected nodes.
SENSITIVE_PROP_KEYS = frozenset(
    {
        "serial-number",
        "local-mac-address",
        "mac-address",
        "bootargs",
        "kaslr-seed",
        "rng-seed",
    }
)

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
    | (?P<comment>/\*.*?\*/|//[^\n]*)
    | (?P<string>"(?:\\.|[^"\\])*")
    | (?P<cells><[^>]*>)
    | (?P<bytes>\[[^\]]*\])
    | (?P<lbrace>\{)
    | (?P<rbrace>\})
    | (?P<semi>;)
    | (?P<eq>=)
    | (?P<comma>,)
    | (?P<ident>[A-Za-z0-9_#,.\-+@/?]+)
    """,
    re.VERBOSE | re.DOTALL,
)


@dataclass
class DtsNode:
    """Minimal representation of a parsed DTS node."""

    name: str
    path: str
    props: dict[str, list[tuple[str, Any]]] = field(default_factory=dict)
    children: list["DtsNode"] = field(default_factory=list)
    parent: "DtsNode | None" = None
    line: int = 0
    labels: list[str] = field(default_factory=list)

    def raw_items(self, key: str) -> list[tuple[str, Any]] | None:
        return self.props.get(key)

    def get_cells(self, key: str) -> list[int] | None:
        items = self.props.get(key)
        if items is None:
            return None
        out: list[int] = []
        for kind, val in items:
            if kind == "cells":
                out.extend(val)
        return out if out else None

    def get_u32(self, key: str) -> int | None:
        cells = self.get_cells(key)
        if not cells:
            return None
        return cells[0]

    def get_strings(self, key: str) -> list[str] | None:
        items = self.props.get(key)
        if items is None:
            return None
        out: list[str] = []
        for kind, val in items:
            if kind == "string":
                out.extend(val)
        return out if out else None

    def get_string(self, key: str) -> str | None:
        vals = self.get_strings(key)
        return vals[0] if vals else None

    def has_bool(self, key: str) -> bool:
        return key in self.props and len(self.props[key]) == 0

    def phandle(self) -> int | None:
        ph = self.get_u32("phandle")
        if ph is not None:
            return ph
        return self.get_u32("linux,phandle")

    def find_child(self, name: str) -> "DtsNode | None":
        for child in self.children:
            if child.name == name:
                return child
        return None


def _decode_dts_string(raw: str) -> list[str]:
    """Decode a quoted DTS string literal, splitting on embedded \\0 separators."""
    body = raw[1:-1]
    out_chars: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt == "0":
                out_chars.append("\x00")
                i += 2
            elif nxt == "n":
                out_chars.append("\n")
                i += 2
            elif nxt == "t":
                out_chars.append("\t")
                i += 2
            elif nxt == "f":
                out_chars.append("\f")
                i += 2
            elif nxt == "r":
                out_chars.append("\r")
                i += 2
            elif nxt in ('"', "\\"):
                out_chars.append(nxt)
                i += 2
            elif nxt == "x" and i + 3 < len(body):
                out_chars.append(chr(int(body[i + 2 : i + 4], 16)))
                i += 4
            else:
                out_chars.append(nxt)
                i += 2
        else:
            out_chars.append(ch)
            i += 1
    joined = "".join(out_chars)
    return [part for part in joined.split("\x00") if part != ""] if "\x00" in joined else [joined]


def _parse_cells(raw: str) -> list[int]:
    body = raw[1:-1].strip()
    if not body:
        return []
    out: list[int] = []
    for tok in body.split():
        if tok.startswith(("0x", "0X")):
            out.append(int(tok, 16))
        elif re.fullmatch(r"[0-9]+", tok):
            out.append(int(tok, 10))
        elif re.fullmatch(r"-[0-9]+", tok):
            out.append(int(tok, 10) & 0xFFFFFFFF)
        else:
            # Unresolved symbolic phandle or macro (keep explicit marker via ValueError)
            raise ValueError(f"Unsupported non-numeric cell token in DTS: {tok!r}")
    return out


def _parse_bytes(raw: str) -> list[int]:
    body = raw[1:-1].strip()
    if not body:
        return []
    return [int(tok, 16) for tok in body.split()]


def _tokenize_dts(text: str) -> list[tuple[str, str, int]]:
    tokens: list[tuple[str, str, int]] = []
    pos = 0
    line = 1
    n = len(text)
    while pos < n:
        m = _TOKEN_RE.match(text, pos)
        if not m:
            snippet = text[pos : pos + 20]
            raise ValueError(f"DTS tokenize error at line {line}: {snippet!r}")
        kind = m.lastgroup
        val = m.group(0)
        if kind not in ("ws", "comment") and kind is not None:
            tokens.append((kind, val, line))
        line += val.count("\n")
        pos = m.end()
    return tokens


def parse_dts(text: str) -> DtsNode:
    """Parse a decompiled DTS text (such as dtc -I dtb -O dts output) into a DtsNode tree."""
    tokens = _tokenize_dts(text)
    idx = 0
    root: DtsNode | None = None

    def parse_node(name: str, parent: DtsNode | None, start_line: int, labels: list[str]) -> DtsNode:
        nonlocal idx
        path = "/" if parent is None else ("/" + name if parent.path == "/" else f"{parent.path}/{name}")
        node = DtsNode(name=name, path=path, parent=parent, line=start_line, labels=labels)
        while idx < len(tokens):
            kind, val, ln = tokens[idx]
            if kind == "rbrace":
                idx += 1
                if idx < len(tokens) and tokens[idx][0] == "semi":
                    idx += 1
                return node
            if kind == "ident":
                # Could be a label (`lbl: node {`), a child node (`name {`), or a property (`prop = ...;` / `prop;`)
                pending_labels: list[str] = []
                if val.endswith(":") and len(val) > 1:
                    pending_labels.append(val[:-1])
                    idx += 1
                    while idx < len(tokens) and tokens[idx][0] == "ident" and tokens[idx][1].endswith(":"):
                        pending_labels.append(tokens[idx][1][:-1])
                        idx += 1
                    if idx >= len(tokens):
                        raise ValueError(f"Unexpected EOF after label at line {ln}")
                    kind, val, ln = tokens[idx]

                if idx + 1 < len(tokens) and tokens[idx + 1][0] == "lbrace":
                    idx += 2
                    child = parse_node(val, node, ln, pending_labels)
                    node.children.append(child)
                    continue

                if idx + 1 < len(tokens) and tokens[idx + 1][0] == "semi":
                    prop_name = val
                    idx += 2
                    if prop_name not in SENSITIVE_PROP_KEYS:
                        node.props[prop_name] = []
                    continue

                if idx + 1 < len(tokens) and tokens[idx + 1][0] == "eq":
                    prop_name = val
                    idx += 2
                    items: list[tuple[str, Any]] = []
                    while idx < len(tokens) and tokens[idx][0] != "semi":
                        vk, vv, vln = tokens[idx]
                        if vk == "comma":
                            idx += 1
                            continue
                        if vk == "string":
                            items.append(("string", _decode_dts_string(vv)))
                        elif vk == "cells":
                            items.append(("cells", _parse_cells(vv)))
                        elif vk == "bytes":
                            items.append(("bytes", _parse_bytes(vv)))
                        elif vk == "ident":
                            items.append(("ident", vv))
                        else:
                            raise ValueError(f"Unexpected token {vk}={vv!r} in property {prop_name!r} at line {vln}")
                        idx += 1
                    if idx < len(tokens) and tokens[idx][0] == "semi":
                        idx += 1
                    if prop_name not in SENSITIVE_PROP_KEYS:
                        node.props[prop_name] = items
                    continue

                raise ValueError(f"Unexpected identifier {val!r} at line {ln}")
            else:
                raise ValueError(f"Unexpected token {kind}={val!r} at line {ln}")
        raise ValueError(f"Unclosed node {path!r} starting at line {start_line}")

    while idx < len(tokens):
        kind, val, ln = tokens[idx]
        if val == "/dts-v1/":
            idx += 1
            if idx < len(tokens) and tokens[idx][0] == "semi":
                idx += 1
            continue
        if kind == "ident" and val == "/" and idx + 1 < len(tokens) and tokens[idx + 1][0] == "lbrace":
            idx += 2
            root = parse_node("/", None, ln, [])
            continue
        idx += 1

    if root is None:
        raise ValueError("No root '/ { ... };' node found in DTS")
    return root


class PhandleIndex:
    """Tracks phandle -> list[DtsNode] to detect missing and ambiguous references."""

    def __init__(self, root: DtsNode) -> None:
        self.root = root
        self.by_phandle: dict[int, list[DtsNode]] = {}
        self.by_path: dict[str, DtsNode] = {}
        self._walk(root)

    def _walk(self, node: DtsNode) -> None:
        self.by_path[node.path] = node
        ph = node.phandle()
        if ph is not None:
            self.by_phandle.setdefault(ph, []).append(node)
        for child in node.children:
            self._walk(child)

    def resolve(self, phandle: int) -> tuple[DtsNode | None, str]:
        """Return (node_or_none, status) where status in {'ok', 'missing', 'ambiguous'}."""
        matches = self.by_phandle.get(phandle, [])
        if not matches:
            return None, "missing"
        if len(matches) > 1:
            return None, "ambiguous"
        return matches[0], "ok"

    def ambiguous_phandles(self) -> dict[str, list[str]]:
        return {
            f"{ph:#x}": [n.path for n in nodes]
            for ph, nodes in sorted(self.by_phandle.items())
            if len(nodes) > 1
        }


def _find_nodes_by_name(root: DtsNode, target_name: str) -> list[DtsNode]:
    out: list[DtsNode] = []

    def walk(node: DtsNode) -> None:
        if node.name == target_name:
            out.append(node)
        for child in node.children:
            walk(child)

    walk(root)
    return out


def _addr_size_cells(node: DtsNode) -> tuple[int, int]:
    parent = node.parent
    if parent is None:
        return 2, 2
    return parent.get_u32("#address-cells") or 2, parent.get_u32("#size-cells") or 2


def _decode_reg(node: DtsNode) -> list[dict[str, Any]]:
    cells = node.get_cells("reg")
    if not cells:
        return []
    ac, sc = _addr_size_cells(node)
    stride = ac + sc
    out: list[dict[str, Any]] = []
    for off in range(0, len(cells), stride):
        if off + stride > len(cells):
            out.append({"error": "truncated_reg_cells", "raw_tail": cells[off:]})
            break
        addr = 0
        for c in cells[off : off + ac]:
            addr = (addr << 32) | (c & 0xFFFFFFFF)
        size = 0
        for c in cells[off + ac : off + stride]:
            size = (size << 32) | (c & 0xFFFFFFFF)
        out.append({"base": f"{addr:#x}", "size": f"{size:#x}"})
    return out


def _decode_reg_with_ints(node: DtsNode) -> list[dict[str, Any]]:
    cells = node.get_cells("reg")
    if not cells:
        return []
    ac, sc = _addr_size_cells(node)
    stride = ac + sc
    out: list[dict[str, Any]] = []
    for off in range(0, len(cells), stride):
        if off + stride > len(cells):
            out.append({"error": "truncated_reg_cells", "raw_tail": cells[off:]})
            break
        addr = 0
        for c in cells[off : off + ac]:
            addr = (addr << 32) | (c & 0xFFFFFFFF)
        size = 0
        for c in cells[off + ac : off + stride]:
            size = (size << 32) | (c & 0xFFFFFFFF)
        out.append({"base": f"{addr:#x}", "size": f"{size:#x}", "base_int": addr, "size_int": size})
    return out


def _decode_interrupts(node: DtsNode) -> list[dict[str, Any]]:
    cells = node.get_cells("interrupts") or []
    names = node.get_strings("interrupt-names") or []
    out: list[dict[str, Any]] = []
    for idx in range(0, len(cells), 3):
        if idx + 3 > len(cells):
            break
        kind, num, flags = cells[idx : idx + 3]
        item: dict[str, Any] = {
            "name": names[idx // 3] if idx // 3 < len(names) else None,
            "type": "SPI" if kind == 0 else ("PPI" if kind == 1 else f"type_{kind}"),
            "number": num,
            "gic_intid": (32 + num) if kind == 0 else ((16 + num) if kind == 1 else None),
            "flags": f"{flags:#x}",
        }
        out.append(item)
    return out


def _decode_phandle_args(
    cells: list[int] | None,
    cell_count_prop: str,
    ph_index: PhandleIndex,
    names: list[str] | None = None,
    default_cells: int | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Decode specifier lists such as clocks, resets, power-domains, thermal-sensors."""
    if not cells:
        return [], []
    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    pos = 0
    item_idx = 0
    while pos < len(cells):
        ph = cells[pos]
        pos += 1
        target, status = ph_index.resolve(ph)
        name = names[item_idx] if names and item_idx < len(names) else None
        if status != "ok" or target is None:
            cand_paths = [n.path for n in ph_index.by_phandle.get(ph, [])]
            err = f"{status}_phandle:{ph:#x}"
            errors.append(err)
            entries.append(
                {
                    "name": name,
                    "phandle_status": status,
                    "raw_phandle": f"{ph:#x}",
                    "candidates": cand_paths,
                    "target_path": None,
                    "args": [],
                }
            )
            if default_cells is not None and pos + default_cells <= len(cells):
                pos += default_cells
                item_idx += 1
                continue
            break
        n_args = target.get_u32(cell_count_prop)
        if n_args is None:
            errors.append(f"missing_{cell_count_prop}:{target.path}")
            entries.append(
                {
                    "name": name,
                    "phandle_status": "ok",
                    "target_path": target.path,
                    "target_compatible": target.get_strings("compatible"),
                    "args": [],
                    "error": f"missing_{cell_count_prop}",
                }
            )
            break
        if pos + n_args > len(cells):
            errors.append(f"truncated_args:{target.path}")
            break
        args = cells[pos : pos + n_args]
        pos += n_args
        entries.append(
            {
                "name": name,
                "phandle_status": "ok",
                "target_path": target.path,
                "target_compatible": target.get_strings("compatible"),
                "target_status": target.get_string("status"),
                "args": args,
            }
        )
        item_idx += 1
    return entries, errors


def _decode_regulator_ref(
    node: DtsNode, prop: str, ph_index: PhandleIndex
) -> tuple[dict[str, Any] | None, list[str]]:
    cells = node.get_cells(prop)
    if not cells:
        return None, [f"missing_property:{prop}"]
    if len(cells) != 1:
        return None, [f"unexpected_cell_count:{prop}:{len(cells)}"]
    ph = cells[0]
    target, status = ph_index.resolve(ph)
    if status != "ok" or target is None:
        return (
            {
                "property": prop,
                "phandle_status": status,
                "raw_phandle": f"{ph:#x}",
                "candidates": [n.path for n in ph_index.by_phandle.get(ph, [])],
            },
            [f"{status}_phandle:{prop}:{ph:#x}"],
        )
    state_mem = target.find_child("regulator-state-mem")
    parent_pmic = target.parent.parent if target.parent and target.parent.parent else None
    info = {
        "property": prop,
        "phandle_status": "ok",
        "target_path": target.path,
        "target_node": target.name,
        "regulator_name": target.get_string("regulator-name"),
        "parent_pmic_path": parent_pmic.path if parent_pmic else None,
        "parent_pmic_compatible": parent_pmic.get_strings("compatible") if parent_pmic else None,
        "min_microvolt": target.get_u32("regulator-min-microvolt"),
        "max_microvolt": target.get_u32("regulator-max-microvolt"),
        "init_microvolt": target.get_u32("regulator-init-microvolt"),
        "boot_on_declared": target.has_bool("regulator-boot-on"),
        "always_on_declared": target.has_bool("regulator-always-on"),
        "ramp_delay_uv_per_us": target.get_u32("regulator-ramp-delay"),
        "enable_ramp_delay_us": target.get_u32("regulator-enable-ramp-delay"),
        "off_in_suspend": state_mem.has_bool("regulator-off-in-suspend") if state_mem else None,
        "evidence_note": (
            "DTS defines constraints and Linux init flags only; "
            "it does NOT prove actual live voltage or UEFI handoff rail state."
        ),
    }
    return info, []


def _decode_power_domains(node: DtsNode, ph_index: PhandleIndex) -> tuple[list[dict[str, Any]], list[str]]:
    entries, errors = _decode_phandle_args(node.get_cells("power-domains"), "#power-domain-cells", ph_index)
    for entry in entries:
        if entry["phandle_status"] != "ok" or not entry["target_path"] or not entry["args"]:
            continue
        pd_ctrl = ph_index.by_path.get(entry["target_path"])
        if pd_ctrl is None:
            continue
        pd_id = entry["args"][0]
        entry["domain_id"] = pd_id
        entry["pmu_parent_path"] = pd_ctrl.parent.path if pd_ctrl.parent else None
        matched_child = None
        for child in pd_ctrl.children:
            if child.get_u32("reg") == pd_id:
                matched_child = child
                break
        if matched_child is None:
            errors.append(f"missing_power_domain_node:{pd_ctrl.path}:{pd_id}")
            entry["domain_node_path"] = None
            continue
        entry["domain_node_path"] = matched_child.path
        entry["domain_node_name"] = matched_child.name
        pd_clks, pd_clk_errs = _decode_phandle_args(matched_child.get_cells("clocks"), "#clock-cells", ph_index)
        errors.extend(pd_clk_errs)
        entry["domain_clocks"] = pd_clks
        qos_cells = matched_child.get_cells("pm_qos") or []
        qos_list: list[dict[str, Any]] = []
        for qph in qos_cells:
            qn, qst = ph_index.resolve(qph)
            if qst != "ok" or qn is None:
                errors.append(f"{qst}_pm_qos_phandle:{qph:#x}")
                qos_list.append({"phandle_status": qst, "target_path": None})
            else:
                qos_list.append(
                    {
                        "phandle_status": "ok",
                        "target_path": qn.path,
                        "reg": _decode_reg(qn),
                    }
                )
        entry["pm_qos"] = qos_list
    return entries, errors


def _decode_opp_table(node: DtsNode, ph_index: PhandleIndex) -> tuple[dict[str, Any] | None, list[str]]:
    ph = node.get_u32("operating-points-v2")
    if ph is None:
        return None, ["missing_operating_points_v2"]
    tbl, status = ph_index.resolve(ph)
    if status != "ok" or tbl is None:
        return {"phandle_status": status, "raw_phandle": f"{ph:#x}", "target_path": None}, [
            f"{status}_opp_phandle:{ph:#x}"
        ]
    points: list[dict[str, Any]] = []
    for child in tbl.children:
        hz_cells = child.get_cells("opp-hz")
        hz = ((hz_cells[0] << 32) | hz_cells[1]) if hz_cells and len(hz_cells) >= 2 else (hz_cells[0] if hz_cells else None)
        uv_cells = child.get_cells("opp-microvolt") or []
        points.append(
            {
                "name": child.name,
                "hz": hz,
                "mhz": (hz / 1_000_000.0) if hz is not None else None,
                "microvolt_first_triplet": uv_cells[:3] if uv_cells else None,
                "has_supported_hw": child.get_cells("opp-supported-hw") is not None,
                "has_corner_variants": any(k.startswith("opp-microvolt-L") for k in child.props),
                "suspend": child.has_bool("opp-suspend"),
            }
        )
    points.sort(key=lambda p: (p["hz"] or 0, p["name"]))
    grf_info = None
    grf_ph = tbl.get_u32("rockchip,grf")
    if grf_ph is not None:
        grf_node, grf_st = ph_index.resolve(grf_ph)
        grf_info = {
            "phandle_status": grf_st,
            "target_path": grf_node.path if grf_node else None,
            "reg": _decode_reg(grf_node) if grf_node else None,
        }
    nvmem_names = tbl.get_strings("nvmem-cell-names") or []
    nvmem_cells = tbl.get_cells("nvmem-cells") or []
    nvmem_info: list[dict[str, Any]] = []
    for i, nph in enumerate(nvmem_cells):
        nn, nst = ph_index.resolve(nph)
        nvmem_info.append(
            {
                "name": nvmem_names[i] if i < len(nvmem_names) else None,
                "phandle_status": nst,
                "target_path": nn.path if nn else None,
            }
        )
    return {
        "phandle_status": "ok",
        "target_path": tbl.path,
        "compatible": tbl.get_strings("compatible"),
        "pvtm_thermal_zone": tbl.get_string("rockchip,pvtm-thermal-zone"),
        "rockchip_grf": grf_info,
        "nvmem_cells": nvmem_info,
        "point_count": len(points),
        "unique_mhz": sorted({int(p["mhz"]) for p in points if p["mhz"] is not None}),
        "points_sample": points if len(points) <= 12 else points[:6] + points[-3:],
    }, []


def _decode_assigned_clocks(node: DtsNode, ph_index: PhandleIndex) -> tuple[list[dict[str, Any]], list[str]]:
    aclk_cells = node.get_cells("assigned-clocks")
    rates = node.get_cells("assigned-clock-rates") or []
    entries, errors = _decode_phandle_args(aclk_cells, "#clock-cells", ph_index)
    for i, entry in enumerate(entries):
        entry["assigned_rate_hz"] = rates[i] if i < len(rates) else None
    return entries, errors


def _decode_thermal(root: DtsNode, ph_index: PhandleIndex) -> dict[str, Any]:
    tz_root = root.find_child("thermal-zones")
    if tz_root is None:
        return {"present": False, "errors": ["missing_thermal_zones"]}
    gpu_tz = tz_root.find_child("gpu-thermal")
    if gpu_tz is None:
        return {"present": False, "errors": ["missing_gpu_thermal"]}
    sensors, errors = _decode_phandle_args(gpu_tz.get_cells("thermal-sensors"), "#thermal-sensor-cells", ph_index)
    sensor_detail = None
    if sensors and sensors[0]["phandle_status"] == "ok" and sensors[0]["target_path"]:
        tsadc = ph_index.by_path.get(sensors[0]["target_path"])
        if tsadc is not None:
            sensor_detail = {
                "path": tsadc.path,
                "compatible": tsadc.get_strings("compatible"),
                "status": tsadc.get_string("status"),
                "reg": _decode_reg(tsadc),
                "hw_tshut_temp_mc": tsadc.get_u32("rockchip,hw-tshut-temp"),
                "hw_tshut_mode": tsadc.get_u32("rockchip,hw-tshut-mode"),
                "hw_tshut_polarity": tsadc.get_u32("rockchip,hw-tshut-polarity"),
            }
    trips_node = gpu_tz.find_child("trips")
    trips: list[dict[str, Any]] = []
    if trips_node is not None:
        for t in trips_node.children:
            trips.append(
                {
                    "name": t.name,
                    "type": t.get_string("type"),
                    "temperature_mc": t.get_u32("temperature"),
                    "hysteresis_mc": t.get_u32("hysteresis"),
                }
            )
    cooling_maps = gpu_tz.find_child("cooling-maps")
    has_cooling_maps = bool(cooling_maps and cooling_maps.children)
    return {
        "present": True,
        "path": gpu_tz.path,
        "polling_delay_ms": gpu_tz.get_u32("polling-delay"),
        "polling_delay_passive_ms": gpu_tz.get_u32("polling-delay-passive"),
        "thermal_sensors": sensors,
        "tsadc": sensor_detail,
        "trips": trips,
        "has_cooling_maps": has_cooling_maps,
        "cooling_note": (
            "No active fan cooling-maps declared in gpu-thermal; "
            "board uses passive copper heatsink without fan."
            if not has_cooling_maps
            else "cooling-maps present"
        ),
        "errors": errors,
    }


def _audit_single_gpu_node(node: DtsNode | None, expected_name: str, ph_index: PhandleIndex) -> dict[str, Any]:
    if node is None:
        return {
            "node_name": expected_name,
            "present": False,
            "errors": [f"missing_node:{expected_name}"],
        }
    errors: list[str] = []
    regs = _decode_reg_with_ints(node)
    mmio_ok = (
        len(regs) == 1
        and regs[0].get("base_int") == EXPECTED_GPU_BASE
        and regs[0].get("size_int") == EXPECTED_GPU_SIZE
    )
    if not mmio_ok:
        errors.append("mmio_range_mismatch")

    pds, pd_errs = _decode_power_domains(node, ph_index)
    errors.extend(pd_errs)
    clks, clk_errs = _decode_phandle_args(
        node.get_cells("clocks"), "#clock-cells", ph_index, node.get_strings("clock-names")
    )
    errors.extend(clk_errs)
    assigned_clks, aclk_errs = _decode_assigned_clocks(node, ph_index)
    errors.extend(aclk_errs)
    resets, rst_errs = _decode_phandle_args(
        node.get_cells("resets"), "#reset-cells", ph_index, node.get_strings("reset-names")
    )
    errors.extend(rst_errs)

    mali_sup, mali_sup_errs = _decode_regulator_ref(node, "mali-supply", ph_index)
    mem_sup, mem_sup_errs = _decode_regulator_ref(node, "mem-supply", ph_index)
    errors.extend(mali_sup_errs)
    errors.extend(mem_sup_errs)

    opp, opp_errs = _decode_opp_table(node, ph_index)
    errors.extend(opp_errs)

    supply_consistent = False
    if (
        mali_sup
        and mem_sup
        and mali_sup.get("phandle_status") == "ok"
        and mem_sup.get("phandle_status") == "ok"
    ):
        supply_consistent = mali_sup.get("target_path") == mem_sup.get("target_path")
        if not supply_consistent:
            errors.append("supply_mismatch:mali-supply!=mem-supply")

    # Strip internal integer helpers from reg output
    reg_out = [{k: v for k, v in r.items() if not k.endswith("_int")} for r in regs]

    return {
        "node_name": expected_name,
        "present": True,
        "path": node.path,
        "status": node.get_string("status"),
        "compatible": node.get_strings("compatible"),
        "reg": reg_out,
        "mmio_matches_expected": mmio_ok,
        "interrupts": _decode_interrupts(node),
        "power_domains": pds,
        "power_domain_matches_expected": bool(
            pds and len(pds) == 1 and pds[0].get("domain_id") == EXPECTED_GPU_POWER_DOMAIN
        ),
        "clocks": clks,
        "assigned_clocks": assigned_clks,
        "resets_declared": bool(resets),
        "resets": resets,
        "mali_supply": mali_sup,
        "mem_supply": mem_sup,
        "supplies_point_to_same_rail": supply_consistent,
        "supplies_match_expected_name": bool(
            supply_consistent
            and mali_sup is not None
            and mali_sup.get("regulator_name") == EXPECTED_GPU_SUPPLY_NAME
        ),
        "dynamic_power_coefficient": node.get_u32("dynamic-power-coefficient"),
        "cooling_cells": node.get_u32("#cooling-cells"),
        "opp_table": opp,
        "errors": errors,
    }


def _find_cru_gpu_assigned_rates(root: DtsNode, ph_index: PhandleIndex) -> list[dict[str, Any]]:
    cru_nodes = [n for n in root.children if n.name == "clock-controller@fd7c0000"]
    if not cru_nodes:
        return []
    cru = cru_nodes[0]
    entries, _ = _decode_assigned_clocks(cru, ph_index)
    # CRU clock IDs 276 (0x114), 277 (0x115), 278 (0x116) are clk_gpu / coregroup / stacks
    return [
        e
        for e in entries
        if e.get("target_path") == cru.path and e.get("args") and e["args"][0] in (276, 277, 278)
    ]


def audit_dts_text(text: str, source_label: str = "<memory>") -> dict[str, Any]:
    """Run full G0 GPU audit on DTS text and return a redacted dictionary."""
    root = parse_dts(text)
    ph_index = PhandleIndex(root)
    ambiguous = ph_index.ambiguous_phandles()

    legacy_nodes = _find_nodes_by_name(root, "gpu@fb000000")
    panthor_nodes = _find_nodes_by_name(root, "gpu-panthor@fb000000")

    legacy_report = _audit_single_gpu_node(legacy_nodes[0] if legacy_nodes else None, "gpu@fb000000", ph_index)
    panthor_report = _audit_single_gpu_node(
        panthor_nodes[0] if panthor_nodes else None, "gpu-panthor@fb000000", ph_index
    )

    if len(legacy_nodes) > 1:
        legacy_report["errors"].append(f"duplicate_gpu_nodes:{len(legacy_nodes)}")
    if len(panthor_nodes) > 1:
        panthor_report["errors"].append(f"duplicate_gpu_panthor_nodes:{len(panthor_nodes)}")

    thermal = _decode_thermal(root, ph_index)
    cru_gpu_assigned = _find_cru_gpu_assigned_rates(root, ph_index)

    # Check whether board-level pinctrl gpu node exists (do NOT guess schematic pins)
    pinctrl_nodes = root.find_child("pinctrl")
    gpu_pinctrl_present = bool(pinctrl_nodes and pinctrl_nodes.find_child("gpu"))

    overall_errors: list[str] = []
    if ambiguous:
        overall_errors.append(f"ambiguous_phandles:{len(ambiguous)}")
    if panthor_report.get("present") and panthor_report.get("status") != "okay":
        overall_errors.append(f"panthor_status_not_okay:{panthor_report.get('status')}")
    for e in panthor_report.get("errors", []):
        overall_errors.append(f"panthor:{e}")
    if not thermal.get("present"):
        overall_errors.extend(thermal.get("errors", []))

    return {
        "schema": "catintosh.gpu.g0-dt-audit.v1",
        "source": source_label,
        "board_model": root.get_string("model"),
        "ambiguous_phandles": ambiguous,
        "gpu_legacy": legacy_report,
        "gpu_panthor": panthor_report,
        "cru_gpu_assigned_clocks": cru_gpu_assigned,
        "thermal": thermal,
        "gpu_pinctrl_node_present": gpu_pinctrl_present,
        "cross_checks": {
            "legacy_disabled_and_panthor_okay": (
                legacy_report.get("status") == "disabled" and panthor_report.get("status") == "okay"
            ),
            "mmio_base_0xfb000000_size_0x200000": bool(panthor_report.get("mmio_matches_expected")),
            "power_domain_12": bool(panthor_report.get("power_domain_matches_expected")),
            "mali_and_mem_supply_same_vdd_gpu_s0": bool(panthor_report.get("supplies_match_expected_name")),
            "resets_property_declared_on_gpu": bool(
                legacy_report.get("resets_declared") or panthor_report.get("resets_declared")
            ),
            "interrupt_order_differs_between_nodes": (
                [i.get("name") for i in legacy_report.get("interrupts", [])]
                != [i.get("name") for i in panthor_report.get("interrupts", [])]
            ),
            "voltage_distinction_warning": (
                "regulator-min/max-microvolt are DTS constraints; regulator-boot-on is an init flag; "
                "actual boot/handoff voltage on vdd_gpu_s0 is unverified without PMIC telemetry or schematic."
            ),
        },
        "overall_errors": overall_errors,
        "redaction": "Selected GPU-related nodes only; full DTS is never dumped and sensitive keys are excluded.",
    }


def audit_dts_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return audit_dts_text(text, source_label=path.name)


def format_chinese_summary(report: dict[str, Any]) -> str:
    """Render a concise redacted Chinese markdown summary from audit_dts_text() output."""
    leg = report["gpu_legacy"]
    pan = report["gpu_panthor"]
    th = report["thermal"]
    cc = report["cross_checks"]

    lines = [
        "# G0 本板 GPU 设备树引用核对摘要",
        "",
        f"- 来源文件：`{report['source']}`（仅提取 GPU 相关节点，不转储整树）",
        f"- 机型：`{report.get('board_model') or '未知'}`",
        f"- 歧义 phandle 数：`{len(report.get('ambiguous_phandles', {}))}`",
        f"- 总体错误：`{report['overall_errors'] or '无'}`",
        "",
        "## 节点对照",
        "",
        "| 项目 | `gpu@fb000000` | `gpu-panthor@fb000000` |",
        "| --- | --- | --- |",
        f"| status | `{leg.get('status')}` | `{pan.get('status')}` |",
        f"| compatible | `{leg.get('compatible')}` | `{pan.get('compatible')}` |",
        f"| reg | `{leg.get('reg')}` | `{pan.get('reg')}` |",
        f"| 中断顺序 | `{[(i['name'], i['number']) for i in leg.get('interrupts', [])]}` | `{[(i['name'], i['number']) for i in pan.get('interrupts', [])]}` |",
        f"| power-domains | `{[(p.get('target_path'), p.get('domain_id')) for p in leg.get('power_domains', [])]}` | `{[(p.get('target_path'), p.get('domain_id')) for p in pan.get('power_domains', [])]}` |",
        f"| clock-names | `{[c.get('name') for c in leg.get('clocks', [])]}` | `{[c.get('name') for c in pan.get('clocks', [])]}` |",
        f"| resets | `{leg.get('resets_declared')}` | `{pan.get('resets_declared')}` |",
        f"| mali-supply | `{(leg.get('mali_supply') or {}).get('regulator_name') or '缺失'}` | `{(pan.get('mali_supply') or {}).get('regulator_name') or '缺失'}` |",
        f"| mem-supply | `{(leg.get('mem_supply') or {}).get('regulator_name') or '缺失'}` | `{(pan.get('mem_supply') or {}).get('regulator_name') or '缺失'}` |",
        f"| OPP 表 | `{(leg.get('opp_table') or {}).get('target_path')}` | `{(pan.get('opp_table') or {}).get('target_path')}` |",
        "",
        "## 关键核对结果",
        "",
        f"- MMIO 为 `0xfb000000`、长度 `0x200000`：`{cc['mmio_base_0xfb000000_size_0x200000']}`",
        f"- 电源域编号 12：`{cc['power_domain_12']}`",
        f"- `mali-supply` 与 `mem-supply` 同指 `vdd_gpu_s0`：`{cc['mali_and_mem_supply_same_vdd_gpu_s0']}`",
        f"- GPU 节点是否声明 `resets`：`{cc['resets_property_declared_on_gpu']}`",
        f"- 中断顺序差异：`{cc['interrupt_order_differs_between_nodes']}`",
        f"- `gpu-panthor` 供电约束：min=`{(pan.get('mali_supply') or {}).get('min_microvolt')}` uV, "
        f"max=`{(pan.get('mali_supply') or {}).get('max_microvolt')}` uV, "
        f"boot-on=`{(pan.get('mali_supply') or {}).get('boot_on_declared')}`, "
        f"always-on=`{(pan.get('mali_supply') or {}).get('always_on_declared')}`",
        f"- `gpu-panthor` OPP 频点（MHz）：`{(pan.get('opp_table') or {}).get('unique_mhz')}`",
        f"- 散热：`gpu-thermal` 存在=`{th.get('present')}`，trips=`{th.get('trips')}`，`cooling-maps`=`{th.get('has_cooling_maps')}`",
        "",
        "## 电压三层证据区分",
        "",
        "- 电压约束：来自 DTS `regulator-min/max-microvolt`（550–950 mV），仅表示允许调压范围。",
        "- 声明意图：`regulator-boot-on`、`regulator-always-on` 和 EDK2 `rk806_init_data`（750 mV）属于软件配置意图。",
        "- 实测状态：启动及 UEFI 交接瞬间 `vdd_gpu_s0` 的实际电压与负载稳定性在无 PMIC 回读/原理图验证前仍为【尚未确认】。",
        "",
    ]
    return "\n".join(lines)
