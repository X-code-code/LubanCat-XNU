"""Offline Linux integration test of configured windows using synthetic disk blocks only."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace
from unittest.mock import patch

from emmc_gpt_model import parse_root_manifest


def check(ok, message):
    if not ok:
        raise ValueError(message)


def main():
    if sys.platform != 'linux':
        raise SystemExit('Linux host test only')
    deps = Path(os.environ['CAT_ROOT']).resolve() / 'third_party'
    unixnu = deps / 'UniXNU'
    sys.path.insert(0, str(unixnu / 'scripts'))
    from unixnu import userdata

    profile = unixnu / 'profiles/os/macos-27.3-26C5035r/profile.toml'
    spec = tomllib.loads(profile.read_text(encoding='utf-8'))
    check(spec['os']['arch'] == 'arm64e', 'recheck target architecture')
    windows = spec['userdata']['windows']
    check([w['name'] for w in windows] == ['OS', 'SystemOS', 'App'], 'profile changed')
    source = Path(__file__).resolve().parents[2] / 'tests/emmc_root_plan.cpp'
    out = Path(os.environ['OUT']).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix='macos-windows-') as tmp:
        base = Path(tmp)
        probe = base / 'probe'
        subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-I', deps / 'Rk3588Emmc', source, '-lcrypto', '-o', probe], check=True)
        # Only the IPSW lookup and disk decoder are substituted. No firmware or device I/O.
        class Fixtures:
            remote = False

            def __init__(self, ctx):
                self.files = {}
                for i, w in enumerate(windows):
                    if w['name'] != ctx.omit:
                        path = base / (w['name'] + '.fixture')
                        path.write_bytes(bytes([i + 1]) * 4096)
                        self.files[w['component']] = path

            def member(self, key):
                if key not in self.files:
                    raise userdata.Error('missing fixture ' + key)
                return self.files[key]

            disk_image = member

        def blocks(path, size):
            yield path.read_bytes()

        board = {'userdata': dict(first_lba=0, last_lba=8191, lba_bytes=512, windows=windows)}
        with patch.multiple(userdata, Ipsw=Fixtures, image_size=lambda p: p.stat().st_size,
                            disk_blocks=blocks, log=lambda msg: None):
            for omit, expected in [('none', ['SystemOS', 'App', 'OS']),
                                   ('App', ['SystemOS', 'OS']),
                                   ('SystemOS', ['App', 'OS']), ('OS', None)]:
                ctx = SimpleNamespace(work=base / omit, board=board, args=SimpleNamespace(), omit=omit)
                try:
                    image = userdata.build(ctx)
                except userdata.Error as exc:
                    if omit != 'OS' or str(exc) != 'missing fixture OS':
                        raise
                    print('PASS missing required OS rejected')
                    continue
                check(expected is not None, 'required OS missing but image generated')
                raw = image.read_bytes()
                manifest = parse_root_manifest(raw[:4096], len(raw))
                for entry in manifest['windows']:
                    pos = entry['offset']
                    data = raw[pos:pos + entry['size']]
                    check(data == (base / (entry['name'] + '.fixture')).read_bytes(), 'window data')
                    check(hashlib.sha256(data).hexdigest() == entry['sha256'], 'window hash')
                order = subprocess.check_output([probe, image], text=True).splitlines()
                check(order == expected, f'unexpected order {order}')
                print('PASS synthetic publish order', *order, 'and bounds/digest rejection')
    print('Format checks only. No macOS binary, APFS mount or hardware boot tested.')


if __name__ == '__main__':
    main()
