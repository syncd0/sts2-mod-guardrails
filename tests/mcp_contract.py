"""Exercise actual stdio discovery and calls with the optional MCP SDK."""
import importlib.util
import json
import time
import tomllib
from contextlib import asynccontextmanager
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / 'tools/mcp/server.py'


@asynccontextmanager
async def connect(config, *options):
    params = StdioServerParameters(command=sys.executable, env=dict(os.environ),
                                   args=['-I', str(SERVER), '--config', str(ROOT / config), *map(str, options)])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


class Contract(unittest.IsolatedAsyncioTestCase):
    async def call(self, session, name, expected='ok', **arguments):
        response = await session.call_tool(name, arguments)
        self.assertFalse(response.isError, response.content)
        data = response.structuredContent
        self.assertEqual(data['schema'], 1)
        self.assertEqual(data['status'], expected, str(data)[:1800])
        return data['result']

    def test_client_registration(self):
        for client, decode, key in [('claude', json.loads, 'mcpServers'), ('codex', tomllib.loads, 'mcp_servers')]:
            raw = subprocess.check_output([sys.executable, '-I', SERVER, '--config', ROOT / 'guardrails.json',
                                           '--print-config', client, '--log', 'private.log'],
                                          env={**os.environ, 'UNRELATED_TOKEN': 'never-include-this'})
            entry = decode(raw.decode('utf-8'))[key]['sts2-guardrails']
            self.assertEqual(entry['args'], ['-I', str(SERVER), '--config', str(ROOT / 'guardrails.json')])
            self.assertNotIn('UNRELATED_TOKEN', entry['env'])

    async def test_default_permissions_and_real_symbols(self):
        async with connect('guardrails.json') as session:
            tools = (await session.list_tools()).tools
            self.assertEqual({t.name for t in tools}, {'get_recipe', 'get_project_context', 'check_mod', 'search_game_api',
                             'inspect_type', 'find_overrides', 'find_references'})
            await self.call(session, 'get_recipe', topic='workflow')
            self.assertTrue(all(t.annotations.readOnlyHint for t in tools))
            self.assertTrue((await session.call_tool('deploy_test_mod', {'dry_run': False})).isError)
            self.assertEqual((await self.call(session, 'get_project_context'))['framework'], 'ritsulib')
            self.assertEqual((await self.call(session, 'check_mod', strict=True))['counts']['error'], 0)
            self.assertGreater((await self.call(session, 'search_game_api', query='RelicModel'))['total'], 0)
            await self.call(session, 'search_game_api', 'not_found', query='NonexistentTypeForTest')
            result = await self.call(session, 'inspect_type', type_name='ModContentRegistry', member='RegisterRelic')
            self.assertEqual(result['total'], 4)
            result = await self.call(session, 'find_references', type_name='RunScope', member='ResetAll')
            self.assertEqual(result['analysis']['total'], 1)
            await self.call(session, 'find_references', 'not_found', type_name='--config=other.json')

        async with connect('sample-baselib/guardrails.json') as session:
            result = await self.call(session, 'find_overrides', type_name='CustomRelicModel', member='AfterCombat')
            self.assertGreater(result['total'], 0)

    async def test_log_and_deployment(self):
        with TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            root = base / '隔离 test'
            root.mkdir()
            log = base / 'godot.log'
            log.write_text('INFO: start\n', encoding='utf-8')
            dll = base / 'Demo.dll'
            dll.write_bytes(b'one')
            subprocess.run([sys.executable, '-I', ROOT / 'tools/deploy.py', 'init', '--test-root', root,
                            '--confirm-isolated-test-root'], check=True, capture_output=True)
            scope = ('--log', log, '--mod', 'Demo', '--test-root', root, '--artifact', dll)
            async with connect('guardrails.json', *scope) as session:
                names = {t.name for t in (await session.list_tools()).tools}
                self.assertIn('verify_deployment', names)
                self.assertNotIn('rollback_deployment', names)
                self.assertNotIn('deploy_test_mod', names)
                mark = (await self.call(session, 'mark_game_log'))['mark']
                with log.open('a', encoding='utf-8') as stream:
                    stream.write('ERROR: System.MissingMethodException: example\n')
                result = await self.call(session, 'diagnose_game_log', 'findings', since=mark)
                self.assertEqual(result['occurrences'], 1)
                await self.call(session, 'diagnose_game_log', 'invalid_input', since='bad')
                await self.call(session, 'get_runtime_state', 'unobserved')
            async with connect('guardrails.json', *scope, '--allow-deploy') as session:
                live = root / 'mods/Demo/Demo.dll'
                self.assertTrue((await self.call(session, 'deploy_test_mod'))['dry_run'])
                self.assertFalse(live.exists())
                await self.call(session, 'deploy_test_mod', dry_run=False)
                await self.call(session, 'verify_deployment')
                dll.write_bytes(b'two')
                await self.call(session, 'deploy_test_mod', dry_run=False)
                self.assertTrue((await self.call(session, 'rollback_deployment'))['dry_run'])
                self.assertEqual(live.read_bytes(), b'two')
                await self.call(session, 'rollback_deployment', dry_run=False)
                self.assertEqual(live.read_bytes(), b'one')
                await self.call(session, 'recover_deployment')
                live.write_bytes(b'changed')
                await self.call(session, 'verify_deployment', 'findings')

    def test_timeout_stops_the_whole_process_tree(self):
        spec = importlib.util.spec_from_file_location('server', SERVER)
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        with TemporaryDirectory() as folder:
            flag = Path(folder) / 'alive'
            # 孙进程握着输出管道；只杀直接子进程的话，它会继续写文件，Windows 上还会一直等管道关闭
            child = f'import time\nfor _ in range(200):\n open({str(flag)!r}, "a").write("x"); time.sleep(0.1)'
            parent = f'import subprocess, sys; subprocess.run([sys.executable, "-c", {child!r}])'
            start = time.monotonic()
            result = server.run([sys.executable, '-c', parent], folder, timeout=3)
            self.assertLess(time.monotonic() - start, 15)
            self.assertEqual(result['status'], 'tool_error')
            time.sleep(0.5)
            size = flag.stat().st_size
            self.assertGreater(size, 0)
            time.sleep(1)
            self.assertEqual(flag.stat().st_size, size)

    async def test_trusted_build_and_console_tests(self):
        async with connect('guardrails.json', '--build-project', ROOT / 'sample/Sample.csproj',
                           '--test-project', ROOT / 'tests/csharp/GuardrailsTests.csproj') as session:
            self.assertEqual((await self.call(session, 'build_mod'))['exit_code'], 0)
            self.assertEqual((await self.call(session, 'run_regression_tests'))['exit_code'], 0)


if __name__ == '__main__':
    unittest.main()
