"""离线启动链产物检查器的正向与反例测试（不依赖构建产物和开发板）。"""
import hashlib
import importlib.util
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('check_boot_artifacts',
                                               ROOT / 'scripts/remote/check_boot_artifacts.py')
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

SCRIPT = b'\n'.join([
    b'echo UniXNU launcher: ${devtype} ${devnum}:${distro_bootpart}',
    b'setenv launcher_addr 0xa000000',
    b'if load ${devtype} ${devnum}:${distro_bootpart} ${launcher_addr} uefi-launcher.img; then',
    b'\tbooti ${launcher_addr} - ${fdtcontroladdr}',
    b'fi',
]) + b'\n'


def make_boot_script(script=SCRIPT, table_end=0xFFFFFFFF, name=b'Catintosh LBC4'):
    data = struct.pack('>II', len(script), table_end) + script
    header = struct.pack('>IIIIIIIBBBB32s', MOD.IH_MAGIC, 0, 0, len(data), 0, 0,
                         zlib.crc32(data) & 0xFFFFFFFF, 5, 22, 6, 0, name.ljust(32, b'\0')[:32])
    header = header[:4] + struct.pack('>I', zlib.crc32(header) & 0xFFFFFFFF) + header[8:]
    return header + data


def make_fv(length=0x2000, block_size=0x1000, num_blocks=2, revision=2, corrupt_checksum=False):
    blob = bytearray(length)
    blob[0x10:0x20] = bytes.fromhex('78e58c8c3d8a1c4f9935896185c32dd3')
    struct.pack_into('<Q', blob, 0x20, length)
    blob[0x28:0x2C] = b'_FVH'
    struct.pack_into('<I', blob, 0x2C, 0x000CFEFF)
    struct.pack_into('<H', blob, 0x30, 0x48)
    blob[0x37] = revision
    struct.pack_into('<IIII', blob, 0x38, num_blocks, block_size, 0, 0)
    words = struct.unpack('<36H', blob[:0x48])
    checksum = (-sum(words)) & 0xFFFF
    if corrupt_checksum:
        checksum ^= 0x5A5A
    struct.pack_into('<H', blob, 0x32, checksum)
    return bytes(blob)


def make_arm64_image(fv, text_offset=0xA000000, flags=0xA, image_size=None):
    blob = bytearray(0x2000 + len(fv) + 16)
    struct.pack_into('<QQQ', blob, 8, text_offset, image_size if image_size is not None else len(blob), flags)
    blob[56:60] = b'ARM\x64'
    blob[0x2000:0x2000 + len(fv)] = fv
    return bytes(blob)


def make_pe(subsystem=11, machine=0xAA64, optional_magic=0x20B):
    blob = bytearray(0x200)
    blob[:2] = b'MZ'
    pe = 0x80
    struct.pack_into('<I', blob, 0x3C, pe)
    blob[pe:pe + 4] = b'PE\0\0'
    struct.pack_into('<H', blob, pe + 4, machine)
    struct.pack_into('<H', blob, pe + 24, optional_magic)
    struct.pack_into('<H', blob, pe + 24 + 68, subsystem)
    return bytes(blob)


def make_tree(directory, *, fv=None, image=None, boot_scr=None, boot_std=None,
              efi_overrides=None, time_sums=True):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    fv = fv if fv is not None else make_fv()
    (directory / 'BL33_AP_UEFI-lubancat4-launcher.Fv').write_bytes(fv)
    (directory / 'uefi-launcher.img').write_bytes(image if image is not None else make_arm64_image(fv))
    (directory / 'boot.scr').write_bytes(boot_scr if boot_scr is not None else make_boot_script(table_end=0xFFFFFFFF))
    (directory / 'boot-std.scr').write_bytes(boot_std if boot_std is not None else make_boot_script(table_end=0))
    overrides = efi_overrides or {}
    for name, subsystem in MOD.REQUIRED_EFI.items():
        data = overrides.get(name, make_pe(subsystem))
        (directory / name).write_bytes(data)
    if time_sums:
        lines = []
        for name in ('BL33_AP_UEFI-lubancat4-launcher.Fv', 'uefi-launcher.img', 'boot.scr', 'boot-std.scr'):
            digest = hashlib.sha256((directory / name).read_bytes()).hexdigest()
            lines.append(f'{digest}  {name}')
        (directory / 'SHA256SUMS.txt').write_text('\n'.join(lines) + '\n')
    return directory


class BootArtifacts(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.dir = Path(work.name)
        self.counter = 0

    def build(self, **kwargs):
        self.counter += 1
        return make_tree(self.dir / f'artifacts-{self.counter}', **kwargs)

    def test_valid_artifacts(self):
        target = self.build()
        (target / 'workspace').mkdir()
        (target / 'workspace' / 'UniXNUDxe.efi').write_bytes(make_pe(11))
        report = MOD.check_artifacts(target)
        self.assertTrue(all(report['checks'].values()))
        self.assertEqual(report['boot_scripts']['boot.scr']['launcher_addr'], '0xa000000')
        self.assertEqual(report['boot_scripts']['boot.scr']['table_end'], '0xffffffff')
        self.assertEqual(report['boot_scripts']['boot-std.scr']['table_end'], '0x0')
        self.assertEqual(report['fv']['blocks'], [(2, 0x1000)])
        self.assertEqual(report['efi_modules_tree']['count'], 1)
        self.assertEqual(report['sha256sums']['verified'], 4)
        self.assertEqual(report['boot_args_layout']['sizeof'], 0x480)

    def test_boot_script_crc_and_address_negatives(self):
        target = self.build()
        original = (target / 'boot.scr').read_bytes()
        bad = bytearray(original)
        bad[-1] ^= 1
        (target / 'boot.scr').write_bytes(bad)
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_boot_script(target / 'boot.scr', 0xFFFFFFFF)
        bad = bytearray(original)
        bad[40] ^= 1  # image name in the legacy header
        (target / 'boot.scr').write_bytes(bad)
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_boot_script(target / 'boot.scr', 0xFFFFFFFF)
        cases = [
            (SCRIPT.replace(b'0xa000000', b'0xa000001'), 0xFFFFFFFF, 0xFFFFFFFF),
            (SCRIPT, 0, 0xFFFFFFFF),  # wrong size-table terminator for boot.scr
            (SCRIPT + b'mmc write 0 0x1000 0 1\n', 0xFFFFFFFF, 0xFFFFFFFF),
            (SCRIPT.replace(b'uefi-launcher.img', b'other.img'), 0xFFFFFFFF, 0xFFFFFFFF),
            (SCRIPT.replace(b'booti ${launcher_addr} - ${fdtcontroladdr}', b'booti ${launcher_addr}'),
             0xFFFFFFFF, 0xFFFFFFFF),
        ]
        for script, table_end, expected_end in cases:
            (target / 'boot.scr').write_bytes(make_boot_script(script, table_end=table_end))
            with self.subTest(script=script[-40:]), self.assertRaises(MOD.ArtifactError):
                MOD.check_boot_script(target / 'boot.scr', expected_end)

    def test_image_and_fv_negatives(self):
        target = self.build()
        fv = (target / 'BL33_AP_UEFI-lubancat4-launcher.Fv').read_bytes()
        for image in (make_arm64_image(fv, text_offset=0xA000001),
                      make_arm64_image(fv, flags=0xB),
                      make_arm64_image(fv, image_size=len(fv) + 0x2000),
                      make_arm64_image(fv)[:-1]):
            (target / 'uefi-launcher.img').write_bytes(image)
            with self.assertRaises(MOD.ArtifactError):
                MOD.check_artifacts(target)
        (target / 'uefi-launcher.img').write_bytes(make_arm64_image(make_fv()))
        changed = bytearray((target / 'BL33_AP_UEFI-lubancat4-launcher.Fv').read_bytes())
        changed[-1] ^= 1
        (target / 'BL33_AP_UEFI-lubancat4-launcher.Fv').write_bytes(bytes(changed))
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)
        target = self.build(fv=make_fv(corrupt_checksum=True), time_sums=False)
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)
        target = self.build(fv=make_fv(revision=1), time_sums=False)
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)
        fv_bad_blocks = bytearray(make_fv())
        struct.pack_into('<I', fv_bad_blocks, 0x38, 3)
        target = self.build(fv=bytes(fv_bad_blocks), time_sums=False)
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)

    def test_pe_and_sums_negatives(self):
        target = self.build(efi_overrides={'DarwinBoot.efi': make_pe(11, machine=0x3E)})
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)
        target = self.build()
        (target / 'UniXNU.efi').unlink()
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)
        target = self.build()
        (target / 'NorFlashDxe.efi').write_bytes(make_pe(11))
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)
        target = self.build()
        sums = (target / 'SHA256SUMS.txt').read_text().replace('  boot.scr', '  boot.scr.bak')
        (target / 'SHA256SUMS.txt').write_text(sums)
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)
        target = self.build()
        (target / 'workspace').mkdir()
        (target / 'workspace' / 'Broken.efi').write_bytes(make_pe(11, machine=0x1234))
        with self.assertRaises(MOD.ArtifactError):
            MOD.check_artifacts(target)

    def test_boot_args_layout(self):
        layout = MOD.BOOT_ARGS_LAYOUT
        self.assertEqual([layout[k] for k in ('Revision', 'Version', 'VirtualBase', 'PhysicalBase',
                                              'MemorySize', 'TopOfKernelData')],
                         [0x00, 0x02, 0x08, 0x10, 0x18, 0x20])
        self.assertEqual(layout['Video'], 0x28)
        self.assertEqual(layout['DeviceTree'], 0x60)
        self.assertEqual(layout['CommandLine'], 0x6C)
        self.assertEqual(layout['BootFlags'], 0x470)
        self.assertEqual(layout['MemorySizeActual'], 0x478)
        self.assertEqual(layout['sizeof'], 0x480)


if __name__ == '__main__':
    unittest.main()
