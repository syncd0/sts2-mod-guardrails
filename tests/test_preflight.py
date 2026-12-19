import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent / 'tools'
sys.path.insert(0, str(TOOLS))
import sts2_preflight as pf  # noqa: E402

LOG = (
    'Godot Engine v4.5\n'
    '[STS2 MCP] v0.4.0 server started on http://localhost:15526/\n'
    'MyMod 初始化完成\n'
)


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def mcp_ok(*_a, **_k):
    return FakeResp(json.dumps({'message': 'Hello from STS2 MCP v0.4.0', 'status': 'ok'}).encode())


def mcp_down(*_a, **_k):
    raise urllib.error.URLError('connection refused')


class Preflight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.log = d / 'godot.log'
        self.log.write_text(LOG, encoding='utf-8')
        self.built = d / 'bin' / 'MyMod.dll'
        self.deployed = d / 'mods' / 'MyMod.dll'
        for p in (self.built, self.deployed):
            p.parent.mkdir()
            p.write_bytes(b'dll-v2')
        old = time.time() - 3600  # 部署时间早于游戏启动（日志创建）
        os.utime(self.deployed, (old, old))

    def tearDown(self):
        self.tmp.cleanup()

    def run_pf(self, *extra, urlopen=mcp_ok):
        argv = ['--log', str(self.log), '--built', str(self.built), '--deployed', str(self.deployed),
                '--expect-log', 'MyMod 初始化完成', '--json', *extra]
        out = io.StringIO()
        with mock.patch.object(pf.urllib.request, 'urlopen', urlopen), redirect_stdout(out):
            code = pf.main(argv)
        result = json.loads(out.getvalue())
        return code, {i['check']: i for i in result['items']}

    def test_all_good(self):
        code, items = self.run_pf()
        self.assertEqual(code, 0, items)
        self.assertIn('0.4.0', items['STS2MCP']['detail'])
        self.assertEqual(items['部署 MyMod.dll']['status'], 'PASS')
        self.assertEqual(items['日志：STS2MCP 启动行']['status'], 'PASS')

    def test_mcp_unreachable(self):
        code, items = self.run_pf(urlopen=mcp_down)
        self.assertEqual(code, 1)
        self.assertEqual(items['STS2MCP']['status'], 'FAIL')

    def test_stale_deploy(self):
        self.deployed.write_bytes(b'dll-v1')
        code, items = self.run_pf()
        self.assertEqual(code, 1)
        self.assertIn('旧版本', items['部署 MyMod.dll']['detail'])

    @unittest.skipIf(pf.creation_time(Path(__file__)) is None, '此系统拿不到文件创建时间')
    def test_replaced_after_game_start(self):
        future = time.time() + 3600
        os.utime(self.deployed, (future, future))
        code, items = self.run_pf()
        self.assertEqual(code, 1)
        self.assertIn('游戏启动之后', items['部署 MyMod.dll']['detail'])

    def test_missing_init_line_and_load_failure(self):
        self.log.write_text('Godot Engine v4.5\nSystem.Reflection.ReflectionTypeLoadException: oops in C:\\Users\\Jane\\x\n',
                            encoding='utf-8')
        code, items = self.run_pf()
        self.assertEqual(code, 1)
        self.assertEqual(items['日志：MyMod 初始化完成']['status'], 'FAIL')
        self.assertEqual(items['日志：STS2MCP 启动行']['status'], 'WARN')
        warn = items['日志：加载失败迹象']['detail']
        self.assertIn('ReflectionTypeLoadException', warn)
        self.assertNotIn('Jane', warn)

    def test_unpaired_arguments(self):
        out = io.StringIO()
        with mock.patch.object(pf.urllib.request, 'urlopen', mcp_ok), redirect_stdout(out):
            code = pf.main(['--log', str(self.log), '--built', str(self.built), '--json'])
        self.assertEqual(code, 1)
        self.assertIn('一一对应', out.getvalue())


if __name__ == '__main__':
    unittest.main()
