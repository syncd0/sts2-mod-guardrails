"""Black-box tests for the agent interface, including isolated Python mode."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
BUILD = str(uuid.uuid4())


class AgentTests(unittest.TestCase):
    def run_cli(self, *args, code=0):
        proc = subprocess.run([sys.executable, '-I', 'tools/agent.py', *args], cwd=ROOT,
                              env={**os.environ, 'BASELIB_DIR': ''}, capture_output=True)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        data = json.loads(proc.stdout)
        self.assertEqual(data['schema'], 1)
        return data

    def test_framework_scope(self):
        result = self.run_cli('context', '--config', 'sample-baselib/guardrails.json')['result']
        self.assertEqual(result['framework'], 'baselib')
        self.assertEqual(result['api']['missing_files']['BASELIB_DIR'], ['BaseLib.dll'])
        self.assertIn('sample-baselib/SampleBaseLibMod.cs', result['sources'])
        self.assertNotIn('sample/SampleMod.cs', result['sources'])
        self.assertNotIn('tools/api/Program.cs', result['sources'])
        self.assertEqual(result['manifest']['model_count'], 1)

    def test_check_matches_existing_json(self):
        cfg = 'tests/fixtures/bad-mod/guardrails.json'
        actual = self.run_cli('check', '--strict', '--config', cfg, code=1)['result']
        proc = subprocess.run([sys.executable, '-I', 'tools/guardrails.py', 'check',
                               '--strict', '--json', '--config', cfg], cwd=ROOT, capture_output=True)
        self.assertEqual(proc.returncode, 1)
        self.assertGreater(actual['counts']['error'], 0)
        for d in actual['diagnostics']:
            self.assertTrue(d.pop('guidance'))
        self.assertEqual(actual['diagnostics'], json.loads(proc.stdout)['findings'])

    def test_invalid_input_is_json(self):
        for args in [('context', '--config', 'does-not-exist'), ('check', '--against', 'missing'),
                     ('observe', '--mod', 'sample'), ('unknown',)]:
            self.assertEqual(self.run_cli(*args, code=2)['status'], 'invalid_input')

    def observe(self, lines, *extra, code=0):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / '游戏.log'
            log.write_text('\n'.join(lines), encoding='utf-8')
            return self.run_cli('observe', '--log', log, '--mod', 'A', *extra, code=code)

    def events(self, *kinds, mod='A'):
        session = uuid.uuid4().hex
        return ['INFO [guardrails-event] ' + json.dumps(dict(
            v=1, mod=mod, session=session, seq=i, build=BUILD, kind=k, name='Asm', ok=ok, count=1))
            for i, (k, ok) in enumerate([('start', True), *kinds], 1)]

    def test_latest_session_only(self):
        lines = self.events(('patch', False)) + self.events(('installed', True), ('reset', True))
        lines += self.events(('installed', False), mod='B')
        result = self.observe(lines, '--require-reset', '--build', BUILD)['result']
        self.assertEqual(result['resets'], 1)
        self.assertFalse(result['issues'])
        self.assertEqual(self.observe(lines + ['[guardrails-build] Asm ' + BUILD], code=1)['status'],
                         'unobserved')

    def test_no_false_passes(self):
        self.assertEqual(self.observe([], code=1)['status'], 'unobserved')
        self.assertEqual(self.observe(self.events(), code=1)['status'], 'findings')
        lines = self.events(('installed', True))
        self.observe(lines, '--require-reset', code=1)
        self.observe(lines, '--build', str(uuid.uuid4()), code=1)
        self.observe(lines + [lines[-1]], code=2)
        self.observe(lines + ['[guardrails-event] {'], code=2)
        failed = self.events(('patch', False), ('feature', False), ('installed', True), ('reset', False))
        result = self.observe(failed, code=1)['result']
        self.assertEqual(len(result['issues']), 3)
        self.assertEqual(result['reset_failures'], 1)
