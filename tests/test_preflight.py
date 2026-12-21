import http.client
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import time
import unittest
import urllib.error
import uuid
from contextlib import redirect_stdout
from datetime import datetime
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


MVID = uuid.UUID('0f8fad5b-d9cb-469f-a165-70867728950e')


def fake_dll(mvid: uuid.UUID, body=b'') -> bytes:
    """只有元数据根和 #~ / #GUID 两个流头，够读 MVID。前面放一段假签名。"""
    version = b'v4.0.30319\0\0'
    head = b'BSJB' + struct.pack('<HHII', 1, 1, 0, len(version)) + version + struct.pack('<HH', 0, 2)
    size = len(head) + 12 + 16
    head += struct.pack('<II', size + 16, 4) + b'#~\0\0' + struct.pack('<II', size, 16) + b'#GUID\0\0\0'
    return b'MZ..BSJB junk....' + head + mvid.bytes_le + b'\0' * 4 + body


def reply(body, status='ok'):
    data = body if isinstance(body, bytes) else json.dumps({'message': body, 'status': status}).encode()
    return lambda *_a: data


mcp_ok = reply('Hello from STS2 MCP v0.4.0')


def mcp_down(*_a):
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
            p.write_bytes(fake_dll(MVID))
        self.log_build(MVID)

    def tearDown(self):
        self.tmp.cleanup()

    def log_build(self, mvid, name='MyMod'):
        with self.log.open('a', encoding='utf-8') as f:
            f.write(f'[INFO] [MyMod] [guardrails-build] {name} {mvid}\n')

    def no_build_line(self):
        self.log.write_text(LOG, encoding='utf-8')

    def run_pf(self, *extra, fetch=mcp_ok):
        argv = ['--log', str(self.log), '--built', str(self.built), '--deployed', str(self.deployed),
                '--expect-log', 'MyMod 初始化完成', '--json', *extra]
        out = io.StringIO()
        with mock.patch.object(pf, 'fetch', fetch), redirect_stdout(out):
            code = pf.main(argv)
        result = json.loads(out.getvalue())
        return code, {i['check']: i for i in result['items']}

    def test_all_good(self):
        code, items = self.run_pf()
        self.assertEqual(code, 0, items)
        self.assertIn('0.4.0', items['STS2MCP']['detail'])
        self.assertEqual({i['status'] for i in items.values()}, {'PASS'})
        self.assertIn('运行版本 MyMod.dll', items)

    def test_mcp_unreachable(self):
        code, items = self.run_pf(fetch=mcp_down)
        self.assertEqual(code, 1)
        self.assertEqual(items['STS2MCP']['status'], 'FAIL')

    def test_stale_deploy(self):
        self.deployed.write_bytes(fake_dll(uuid.uuid4()))
        code, items = self.run_pf()
        self.assertEqual(code, 1)
        self.assertIn('旧版本', items['部署 MyMod.dll']['detail'])

    def test_other_build_is_running(self):
        """启动后用 copy2 覆盖 DLL：磁盘一致、修改时间很旧，但游戏里还是旧代码。"""
        self.no_build_line()
        self.log_build(uuid.uuid4())
        os.utime(self.built, (1, 1))
        shutil.copy2(self.built, self.deployed)
        code, items = self.run_pf()
        self.assertEqual(code, 1)
        self.assertEqual(items['部署 MyMod.dll']['status'], 'PASS')
        self.assertIn('另一版', items['运行版本 MyMod.dll']['detail'])

    def test_no_runtime_evidence_is_unverified(self):
        self.no_build_line()
        self.log_build(uuid.uuid4(), 'OtherMod')
        code, items = self.run_pf()
        self.assertEqual(code, 0)
        self.assertEqual(items['运行版本 MyMod.dll']['status'], 'WARN')
        self.assertIn('未验证', items['运行版本 MyMod.dll']['detail'])

    def test_redeploy_after_first_launch_is_not_a_failure(self):
        """Godot 重启时原地清空日志，创建时间一直是第一次启动那天，不能拿来和 DLL 比。"""
        self.no_build_line()
        now = time.time()
        os.utime(self.deployed, (now + 5, now + 5))
        self.assertEqual(self.run_pf()[0], 0)

    def test_replaced_after_game_start(self):
        self.no_build_line()
        for stamp in ('2020-01-01T00.00.00', '2026-01-02T03.04.05', 'junk'):
            (self.log.parent / f'godot{stamp}.log').write_text('old', encoding='utf-8')
        start = datetime(2026, 1, 2, 3, 4, 5).timestamp()
        for delta, code, status in ((60, 1, 'FAIL'), (-60, 0, 'WARN')):
            os.utime(self.deployed, (start + delta, start + delta))
            got, items = self.run_pf()
            self.assertEqual((got, items['运行版本 MyMod.dll']['status']), (code, status))

    def test_build_id_of_non_assemblies(self):
        for data in (b'', b'dll', b'BSJB', b'BSJB' + b'\xff' * 40, fake_dll(MVID)[:60]):
            self.built.write_bytes(data)
            self.assertIsNone(pf.build_id(self.built))

    def test_mcp_does_not_match_the_log(self):
        for extra, fetch in ((['--port', '15527'], mcp_ok), ([], reply('Hello from STS2 MCP v9.9.9'))):
            with self.subTest(extra):
                code, items = self.run_pf(*extra, fetch=fetch)
                self.assertEqual(code, 1)
                self.assertIn('对不上', items['STS2MCP']['detail'])

    def test_last_start_line_counts(self):
        with self.log.open('a', encoding='utf-8') as f:
            f.write('[STS2 MCP] v0.4.1 server started on http://localhost:15527/\n')
        self.assertEqual(self.run_pf()[0], 1)
        self.assertEqual(self.run_pf('--port', '15527', fetch=reply('Hello from STS2 MCP v0.4.1'))[0], 0)

    def test_bad_mcp_responses(self):
        def truncated(*_a):
            raise http.client.IncompleteRead(b'{"sta')
        for fetch in (reply(b'[]'), reply(b'null'), reply(b'"ok"'), reply(b'{"status": "ok"}'), reply(b'{"status": "o'),
                      reply(b'<html>'), reply(b'\xff\xfe'), reply('Hello from another app'), reply('STS2 MCP v0.4.0', 'error'),
                      reply(b'{"status": "ok", "message": ["STS2"]}'), reply(b' ' * (pf.MAX_BODY + 1)), truncated):
            code, items = self.run_pf(fetch=fetch)
            self.assertEqual(code, 1)
            self.assertEqual(items['STS2MCP']['status'], 'FAIL')

    def test_mcp_without_log_line_is_unverified(self):
        self.log.write_text('MyMod 初始化完成\n', encoding='utf-8')
        code, items = self.run_pf()
        self.assertEqual((code, items['STS2MCP']['status']), (0, 'WARN'))

    def test_failure_details_hide_user_names(self):
        for text in (True, False):
            out = io.StringIO()
            with mock.patch.object(pf, 'fetch', mcp_ok), redirect_stdout(out):
                code = pf.main(['--log', '/Users/Alice/godot.log', '--built', 'C:\\Users\\Alice\\a.dll', '--deployed', '/home/Alice/a.dll',
                                '--built', str(self.built), '--deployed', '/home/Alice/b.dll'] + ['--json'] * text)
            self.assertEqual(code, 1)
            self.assertIn('user', out.getvalue())
            self.assertNotIn('Alice', out.getvalue())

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
        with mock.patch.object(pf, 'fetch', mcp_ok), redirect_stdout(out):
            code = pf.main(['--log', str(self.log), '--built', str(self.built), '--json'])
        self.assertEqual(code, 1)
        self.assertIn('一一对应', out.getvalue())


if __name__ == '__main__':
    unittest.main()
