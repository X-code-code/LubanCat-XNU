"""默认检查入口、错误传播、资源校验与构建脚本安全边界的回归测试。"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAT_ROOT = Path(os.environ.get('CAT_ROOT', str(Path.home() / 'workspace/LubanCat-XNU')))


def run(cmd, env=None, cwd=ROOT):
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True)


class MakefileChecks(unittest.TestCase):
    def test_default_check_has_required_steps(self):
        text = (ROOT / 'Makefile').read_text()
        for step in (
            'scripts/remote/check-resources.sh', 'scripts/remote/check-env.sh',
            'scripts/remote/prepare-tools.sh --check', 'scripts/remote/check-vendor.sh',
            'scripts/remote/fetch-upstream.sh --check', 'bash -n',
            'python3 -B -m unittest discover -s tests -v',
            'python3 -B scripts/remote/check-profile.py',
            'python3 -B board/lubancat4/scripts/check-board.py',
            'scripts/remote/test-storage.sh', 'scripts/remote/test-arm64.sh',
            "PASS Catintosh host checks",
        ):
            with self.subTest(step=step):
                self.assertIn(step, text)
        self.assertIn('CAT_ROOT ?=', text)
        self.assertIn('OUT ?=', text)
        self.assertIn('LD_LIBRARY_PATH', text)
        self.assertIn('mkdir -p "$$OUT"', text)
        order = [text.index(step) for step in (
            'check-resources.sh', 'check-board.py', 'test-storage.sh', 'test-arm64.sh')]
        self.assertEqual(order, sorted(order))

    def test_make_failure_propagates(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, CAT_ROOT=str(CAT_ROOT), OUT=tmp, CAT_EXPECTED_UID='999999')
            result = run(['make', 'check'], env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unexpected uid', result.stderr)

    def test_check_board_propagates_failure(self):
        env = dict(os.environ, CAT_ROOT='/nonexistent-cat-root', PYTHONDONTWRITEBYTECODE='1')
        result = run([sys.executable, '-B', str(ROOT / 'board/lubancat4/scripts/check-board.py')], env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PASS board/lubancat4 TOML invariants', result.stdout)


class ResourceChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cgroup = Path(f'/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice')
        cls.have_cgroup = cls.cgroup.is_dir()

    def check_env(self, **overrides):
        env = dict(os.environ, CAT_ROOT=str(CAT_ROOT))
        env.pop('CAT_PROJECT_BYTES_LIMIT', None)
        for key in ('CAT_EXPECTED_HOST', 'CAT_EXPECTED_USER', 'CAT_EXPECTED_UID', 'CAT_EXPECTED_GID',
                    'CAT_EXPECTED_GROUP', 'CAT_EXPECTED_HOME', 'CAT_CGROUP_CPUSET', 'CAT_CGROUP_CPU_MAX',
                    'CAT_CGROUP_CPU_WEIGHT', 'CAT_CGROUP_IO_WEIGHT', 'CAT_CGROUP_MEM_HIGH',
                    'CAT_CGROUP_MEM_MAX', 'CAT_CGROUP_SWAP_MAX'):
            env.pop(key, None)
        env.update({key: str(value) for key, value in overrides.items()})
        return run(['bash', 'scripts/remote/check-resources.sh'], env=env)

    def test_identity_mismatches_fail(self):
        for key, value in (('CAT_EXPECTED_HOST', 'not-this-host'),
                           ('CAT_EXPECTED_USER', 'not-this-user'),
                           ('CAT_EXPECTED_UID', '999999'),
                           ('CAT_EXPECTED_GID', '999999'),
                           ('CAT_EXPECTED_GROUP', 'not-this-group'),
                           ('CAT_EXPECTED_HOME', '/nonexistent-home')):
            with self.subTest(key=key):
                result = self.check_env(**{key: value})
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue('unexpected' in result.stderr, result.stderr)

    @unittest.skipUnless(Path(f'/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice').is_dir(),
                         'requires systemd user cgroup slice')
    def test_resource_values_and_budget(self):
        valid = self.check_env()
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertIn('PASS resource checks', valid.stdout)
        mismatch = self.check_env(CAT_CGROUP_CPU_MAX='1 1')
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn('unexpected cpu.max', mismatch.stderr)
        for bad in ('abc', '0', '-1', '1;id'):
            with self.subTest(limit=bad):
                result = self.check_env(CAT_PROJECT_BYTES_LIMIT=bad)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('positive decimal byte count', result.stderr)
        exceeded = self.check_env(CAT_PROJECT_BYTES_LIMIT='1')
        self.assertNotEqual(exceeded.returncode, 0)
        self.assertIn('exceeds disk budget', exceeded.stderr)


class BoardLinkInputs(unittest.TestCase):
    def test_link_stubs_and_nomockfs_archive_plan(self):
        import tomllib
        board = tomllib.loads((ROOT / 'board/lubancat4/board.toml').read_text())
        archives = board['kernel']['archives']
        self.assertEqual(archives[:2], ['build-link-stubs.py', 'build-libpthread-kernel.py'])
        self.assertNotIn('build-mockfs-fixture.py', archives)
        config = (ROOT / 'board/lubancat4/configs/lubancat4_defconfig').read_text()
        self.assertIn('CONFIG_XNU_SOURCE_MOCKFS=n', config)
        self.assertIn('libLinkStubs.a', config)
        self.assertIn('{tree}/build/link-stubs/libLinkStubs.a', config)
        source = (ROOT / 'board/lubancat4/package/LinkStubs.c').read_text()
        self.assertIn('__attribute__((weak))', source)
        self.assertIn('int native_emmc_root_trusted(int32_t dev)', source)
        self.assertIn('return 0;', source)
        self.assertIn('无驱动拒绝', source)
        self.assertTrue((ROOT / 'board/lubancat4/scripts/build-link-stubs.py').is_file())
        self.assertEqual(board['board']['example'], True)
        self.assertEqual(board['payload']['dram_size'], '0x0')
        self.assertNotIn('userdata', board)


class BuildScriptGuards(unittest.TestCase):
    def test_llvm_work_must_stay_under_build(self):
        env = dict(os.environ, CAT_ROOT=str(CAT_ROOT))
        for work in ('/tmp/opencode/outside-work', f'{CAT_ROOT}/build', f'{CAT_ROOT}/build/../escape'):
            with self.subTest(work=work):
                env['LLVM_WORK'] = work
                result = run(['bash', 'scripts/remote/build-xnu-llvm.sh', '--help'], env=env)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('LLVM_WORK must be a non-symlink path under', result.stderr)
        env.pop('LLVM_WORK', None)
        result = run(['bash', 'scripts/remote/build-xnu-llvm.sh', '--help'], env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('build-xnu-llvm.sh', result.stdout)

    def test_shell_scripts_syntax(self):
        scripts = list((ROOT / 'scripts/remote').glob('*.sh')) + list((ROOT / 'scripts/board').glob('*.sh'))
        result = run(['bash', '-n', *map(str, scripts)])
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
