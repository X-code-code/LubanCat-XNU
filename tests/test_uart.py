"""串口交接的合成输入。无须连接开发板或引入第三方仓库。"""
from pathlib import Path
import runpy
import struct
import unittest


ROOT = Path(__file__).resolve().parents[1]
checks = runpy.run_path(str(ROOT / "board/lubancat4/scripts/check-board.py"))


def node(name, props, children=()):
    fields = {"name": name.encode() + b"\0", **props}
    data = bytearray(struct.pack("<II", len(fields), len(children)))
    for key, value in fields.items():
        data.extend(struct.pack("<32sI", key.encode(), len(value)))
        data.extend(value)
        data.extend(bytes(-len(value) % 4))
    return bytes(data) + b"".join(children)


def fixture(*, offset=0xB50000, span=0x1000000, endian="<", extra=None):
    reg = struct.pack(endian + "QQ", offset, 0x100)
    uart = node("uart16550", {"reg": reg, **(extra or {})})
    ranges = struct.pack("<QQQ", 0, 0xFE000000, span)
    arm = node("arm-io", {"ranges": ranges}, [uart])
    return node("device-tree", {}, [node("chosen", {}), arm])


class UartHandoff(unittest.TestCase):
    def test_development_args(self):
        args = ["serial=3", "debug=0x10014e", "-enable_kprintf_spam"]
        checks["check_console_args"](args)
        for bad in (args[:-1], ["serial=2", *args[1:]], [args[0], "debug=0x100146", args[2]],
                    [*args, "serial=0"]):
            with self.subTest(args=bad), self.assertRaises(ValueError):
                checks["check_console_args"](bad)

    def test_adt_optional_fields(self):
        checks["check_uart_adt"](fixture())
        checks["check_uart_adt"](fixture(extra={"reg-shift": struct.pack("<I", 2),
                                                "reg-io-width": struct.pack("<I", 4)}))

    def test_adt_rejects_wrong_mapping(self):
        for bad in (fixture(offset=0xFEB50000), fixture(offset=0xB50100),
                    fixture(span=0xB500FF), fixture(endian=">"),
                    fixture(extra={"reg-shift": struct.pack("<I", 0)}),
                    fixture(extra={"reg-io-width": struct.pack("<I", 1)}),
                    fixture()[:-1], fixture() + b"\0"):
            with self.subTest(data=bad[-20:]), self.assertRaises(ValueError):
                checks["check_uart_adt"](bad)
