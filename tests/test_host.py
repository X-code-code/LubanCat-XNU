from pathlib import Path
import os
import subprocess
import tempfile
import tomllib
import unittest

from tools.check_layout import assess

ROOT = Path(__file__).resolve().parents[1]


class Layout(unittest.TestCase):
    def test_references(self):
        deps = Path(os.environ["CAT_ROOT"]) / "third_party"
        for board, fits in (("orangepi5", False), ("evb10", True)):
            with self.subTest(board=board):
                with (deps / ("UniXNU-" + board) / "board.toml").open("rb") as stream:
                    spec = tomllib.load(stream)["userdata"]
                info = assess(64_000_000_000, 512, spec["first_lba"], spec["last_lba"], spec["lba_bytes"])
                print(board, info)
                self.assertEqual(info["fits_extent_only"], fits)

    def test_boundary_and_gpt(self):
        self.assertTrue(assess(134 * 512, 512, 34, 100, 512)["fits_extent_only"])
        self.assertFalse(assess(133 * 512, 512, 34, 100, 512)["fits_extent_only"])

    def test_bad_inputs(self):
        for args in [(4096, 4096, 34, 100, 512), (513, 512, 34, 100, 512),
                     (512, 512, 101, 100, 512), (512, 512, 1, 100, 512)]:
            with self.assertRaises(ValueError):
                assess(*args)


class BoardInfo(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.fs = Path(work.name)
        self.cmd = ["bash", str(ROOT / "scripts/board/collect-board-info.sh"), "--fixture", work.name]

    def put(self, path, value):
        f = self.fs / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(value)

    def test_inventory(self):
        self.put("sys/firmware/devicetree/base/compatible", b"embedfire,rk3588s-lubancat-4-v1\0rockchip,rk3588\0")
        self.put("sys/firmware/devicetree/base/serial-number", b"PRIVATE")
        self.put("proc/cpuinfo", b"Features : fp asimd\nSerial : PRIVATE\n")
        self.put("sys/block/mmcblk1/device/type", b"MMC\n")
        self.put("sys/block/mmcblk1/size", b"125000000\n")
        self.put("sys/block/mmcblk1/queue/logical_block_size", b"4096\n")
        self.put("sys/block/mmcblk1boot0/size", b"8192\n")
        self.put("sys/bus/usb/devices/1-1/idVendor", b"1234\n")
        self.put("sys/bus/usb/devices/1-1/idProduct", b"abcd\n")
        result = subprocess.check_output(self.cmd, text=True)
        self.assertIn("mmcblk1/bytes=64000000000", result)
        self.assertIn("usb 1-1 1234:abcd", result)
        self.assertNotIn("boot0", result)
        self.assertNotIn("PRIVATE", result)

    def test_wrong_board(self):
        self.put("proc/device-tree/compatible", b"xunlong,orangepi-5\0")
        self.assertEqual(subprocess.run(self.cmd, capture_output=True).returncode, 1)

    def test_vendor_v1_nodes(self):
        dt = "proc/device-tree/"
        self.put(dt + "compatible", b"rockchip,rk3588s-lubancat-4-v1\0rockchip,rk3588\0")
        self.put(dt + "memory/reg", bytes.fromhex("00000001000000000000000100000000"))
        self.put(dt + "gpu@fb000000/status", b"disabled\0")
        self.put(dt + "gpu-panthor@fb000000/status", b"okay\0")
        self.put(dt + "fiq-debugger/rockchip,baudrate", (1500000).to_bytes(4, "big"))
        output = subprocess.check_output(self.cmd, text=True)
        self.assertIn("memory/reg_be=00000001000000000000000100000000", output)
        self.assertIn("gpu@fb000000/status=disabled", output)
        self.assertIn("gpu-panthor@fb000000/status=okay", output)
        self.assertIn("fiq-debugger/rockchip,baudrate_be=0016e360", output)
