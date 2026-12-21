"""护栏检查的自测。运行：python3 -I -m unittest discover -s tests（Windows：py -3 -I -m unittest discover -s tests）"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / 'fixtures'
SCRIPT = HERE.parent / 'tools' / 'guardrails.py'
sys.path.insert(0, str(SCRIPT.parent))
import guardrails  # noqa: E402


def run(config: Path, *extra: str) -> tuple[int, dict]:
    # 显式用 UTF-8：Windows 上子进程输出默认按系统代码页解码。
    p = subprocess.run([sys.executable, '-I', str(SCRIPT), '--config', str(config), '--json', *extra],
                       capture_output=True, text=True, encoding='utf-8')
    if not p.stdout:
        raise AssertionError(p.stderr)
    return p.returncode, json.loads(p.stdout)


def snapshot(config: Path):
    subprocess.run([sys.executable, '-I', str(SCRIPT), 'snapshot', '--config', str(config)],
                   check=True, capture_output=True, encoding='utf-8')


def active_rules(framework: str) -> set:
    off = {r for r, lv in guardrails.FRAMEWORK_PRESETS[framework]['rules'].items() if lv == 'off'}
    return set(guardrails.RULES) - off


def hits(out: dict) -> set:
    return {(f['rule'], f['file'], f['line']) for f in out['findings']}


def edit(path: Path, old: str, new: str):
    text = path.read_text(encoding='utf-8')
    assert old in text, f'{old!r} not in {path}'
    path.write_text(text.replace(old, new), encoding='utf-8')


class BadMod(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, cls.out = run(FIXTURES / 'bad-mod' / 'guardrails.json')
        cls.hits = hits(cls.out)
        cls.rules = {f['rule'] for f in cls.out['findings']}

    def test_fails(self):
        self.assertEqual(self.code, 1)

    def test_every_active_rule_fires(self):
        self.assertEqual(self.rules, active_rules('ritsulib') - {'loc-parse', 'source-parse'})

    def test_code_rules_point_at_lines(self):
        for hit in [('nondeterministic-random', 'Relics.cs', 16), ('melted-relic-lookup', 'Relics.cs', 17),
                    ('empty-catch', 'Relics.cs', 18), ('static-state', 'Relics.cs', 9),
                    ('static-state', 'Relics.cs', 10),
                    ('async-void-hook', 'Patches.cs', 6), ('patch-unregistered', 'Patches.cs', 9),
                    ('legacy-harmony', 'Patches.cs', 13), ('patch-dangling', 'FeatureTable.cs', 4)]:
            self.assertIn(hit, self.hits)

    def test_comments_strings_and_allow_marker_are_ignored(self):
        randoms = [h for h in self.hits if h[0] == 'nondeterministic-random']
        self.assertEqual(randoms, [('nondeterministic-random', 'Relics.cs', 16)])

    def test_id_manifest(self):
        msgs = [f['message'] for f in self.out['findings'] if f['rule'] == 'id-manifest']
        self.assertEqual(len(msgs), 2)
        self.assertTrue(any('OldName' in m for m in msgs))
        self.assertTrue(any('Removed' in m for m in msgs))


class GoodMod(unittest.TestCase):
    def test_passes_strict(self):
        code, out = run(FIXTURES / 'good-mod' / 'guardrails.json', '--strict')
        self.assertEqual(out['findings'], [])
        self.assertEqual(code, 0)


class BaseLibBad(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, cls.out = run(FIXTURES / 'baselib-bad' / 'guardrails.json')
        cls.hits = hits(cls.out)

    def test_fails(self):
        self.assertEqual(self.code, 1)

    def test_findings(self):
        expected = {
            ('baselib-saved-field', 'Relics.cs', 9),     # 不是静态
            ('baselib-saved-field', 'Relics.cs', 10),    # 存档键重复
            ('baselib-pool-missing', 'Relics.cs', 13),
            ('patch-unregistered', 'Patches.cs', 9),     # 带分类但没登记
            ('patch-ungated', 'Patches.cs', 12),
            ('patch-double-install', 'Patches.cs', 15),  # 登记了但没分类，TryPatchAll 还会装
            ('id-manifest', '', 0),
        }
        self.assertEqual(self.hits, expected)

    def test_id_manifest_baselib_scheme(self):
        msgs = sorted(f['message'] for f in self.out['findings'] if f['rule'] == 'id-manifest')
        self.assertEqual(len(msgs), 2)
        self.assertIn('EMBER-Ember', msgs[0] + msgs[1])
        self.assertIn('Player_Ember_Gone', msgs[0] + msgs[1])

    def test_custom_id_and_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / 'mod'
            shutil.copytree(FIXTURES / 'baselib-bad', mod)
            (mod / 'ids.json').unlink()
            # 样例里有重复的存档键：这种源码不能记成基线，先改掉再记。
            with self.assertRaises(subprocess.CalledProcessError):
                snapshot(mod / 'guardrails.json')
            self.assertFalse((mod / 'ids.json').exists())
            edit(mod / 'src' / 'Relics.cs', 'HeatAgain = new(() => 0, "Ember_Heat")', 'HeatAgain = new(() => 0, "Ember_Heat2")')
            snapshot(mod / 'guardrails.json')
            manifest = json.loads((mod / 'ids.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['scheme'], 'baselib')
            self.assertEqual(set(manifest['models']), {'EMBER-Coal', 'EMBER-Ash', 'OLD_SPARK', 'EMBER-Cinder'})
            self.assertEqual(manifest['saved_fields'], ['Player_Ember_Heat', 'Player_Ember_Heat2', 'Player_Ember_Smoke'])


class BaseLibGood(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mod = Path(self.tmp.name) / 'mod'
        shutil.copytree(FIXTURES / 'baselib-good', self.mod)
        self.cfg = self.mod / 'guardrails.json'
        self.lamp = self.mod / 'src' / 'Lamp.cs'

    def tearDown(self):
        self.tmp.cleanup()

    def test_passes_strict(self):
        code, out = run(self.cfg, '--strict')
        self.assertEqual(out['findings'], [])
        self.assertEqual(code, 0)

    def test_snapshot_matches_committed_manifest(self):
        committed = json.loads((self.mod / 'ids.json').read_text(encoding='utf-8'))
        snapshot(self.cfg)
        self.assertEqual(json.loads((self.mod / 'ids.json').read_text(encoding='utf-8')), committed)

    def test_sub_namespace_move_is_safe(self):
        edit(self.lamp, 'namespace Glow.Content.Relics;', 'namespace Glow.Elsewhere;')
        code, out = run(self.cfg)
        self.assertEqual(code, 0, out['findings'])

    def test_root_namespace_change_is_caught(self):
        edit(self.lamp, 'namespace Glow.Content.Relics;', 'namespace Shine.Content.Relics;')
        code, out = run(self.cfg)
        self.assertEqual(code, 1)
        self.assertTrue(any('GLOW-Lamp' in f['message'] and 'SHINE-Lamp' in f['message'] for f in out['findings']))

    def test_saved_field_rename_is_caught(self):
        edit(self.lamp, '"Glow_Fuel"', '"Glow_Oil"')
        code, out = run(self.cfg)
        self.assertEqual(code, 1)
        self.assertTrue(any('Player_Glow_Fuel' in f['message'] for f in out['findings']))

    def test_patch_all_double_installs(self):
        edit(self.lamp, '.TryPatchAll(', '.PatchAll(')
        code, out = run(self.cfg)
        self.assertEqual(code, 1)
        self.assertEqual([f['rule'] for f in out['findings']], ['patch-double-install'])

    def test_scheme_mismatch(self):
        cfg = json.loads(self.cfg.read_text(encoding='utf-8'))
        cfg['framework'] = 'harmony'
        self.cfg.write_text(json.dumps(cfg), encoding='utf-8')
        code, out = run(self.cfg)
        self.assertEqual(code, 1)
        self.assertTrue(any('重新运行 snapshot' in f['message'] for f in out['findings']))


class Snapshot(unittest.TestCase):
    def test_snapshot_then_rename_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / 'mod'
            shutil.copytree(FIXTURES / 'good-mod', mod)
            (mod / 'ids.json').unlink()
            snapshot(mod / 'guardrails.json')
            manifest = json.loads((mod / 'ids.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest, {'scheme': 'full-name', 'models': {'Good.Lamp': {'saved': ['Fuel']}}})
            edit(mod / 'src' / 'Lamp.cs', 'namespace Good;', 'namespace Good.Relics;')
            code, out = run(mod / 'guardrails.json')
            self.assertEqual(code, 1)
            self.assertIn('Good.Relics.Lamp', out['findings'][0]['message'])


class LineEndings(unittest.TestCase):
    def test_crlf_gives_same_findings(self):
        _, lf = run(FIXTURES / 'bad-mod' / 'guardrails.json')
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / 'mod'
            shutil.copytree(FIXTURES / 'bad-mod', mod)
            for p in mod.rglob('*'):
                if p.is_file():
                    data = p.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
                    p.write_bytes(data)
            _, crlf = run(mod / 'guardrails.json')
        self.assertEqual(hits(crlf), hits(lf))


class Stripper(unittest.TestCase):
    def test_keeps_line_numbers_and_blanks_literals(self):
        src = 'a = "x // y";\n/* new Random()\n*/ b = @"q""r"; c = \'"\';\n// tail'
        out, _ = guardrails.lex_csharp(src)
        self.assertEqual(out.count('\n'), src.count('\n'))
        self.assertEqual(len(out), len(src))
        self.assertNotIn('Random', out)
        self.assertNotIn('//', out)
        self.assertIn('b = @"', out)


class BBCode(unittest.TestCase):
    def test_cases(self):
        self.assertIsNone(guardrails.bbcode_problem('[gold]1[/gold] [color=red]x[/color]'))
        self.assertIsNotNone(guardrails.bbcode_problem('[gold]1'))
        self.assertIsNotNone(guardrails.bbcode_problem('[gold]1[/blue]'))


if __name__ == '__main__':
    unittest.main()
