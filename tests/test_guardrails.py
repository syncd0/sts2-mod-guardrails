"""护栏检查的自测。运行：python3 -I -m unittest discover -s tests"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / 'tools' / 'guardrails.py'
sys.path.insert(0, str(SCRIPT.parent))
import guardrails  # noqa: E402


def run(config: Path, *extra: str) -> tuple[int, dict]:
    p = subprocess.run([sys.executable, '-I', str(SCRIPT), '--config', str(config), '--json', *extra],
                       capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout)


class BadMod(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, cls.out = run(HERE / 'fixtures' / 'bad-mod' / 'guardrails.json')
        cls.hits = {(f['rule'], f['file'], f['line']) for f in cls.out['findings']}
        cls.rules = {f['rule'] for f in cls.out['findings']}

    def test_fails(self):
        self.assertEqual(self.code, 1)

    def test_every_rule_fires(self):
        self.assertEqual(self.rules, set(guardrails.RULES) - {'loc-parse'})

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
        code, out = run(HERE / 'fixtures' / 'good-mod' / 'guardrails.json', '--strict')
        self.assertEqual(out['findings'], [])
        self.assertEqual(code, 0)


class Snapshot(unittest.TestCase):
    def test_snapshot_then_rename_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / 'mod'
            shutil.copytree(HERE / 'fixtures' / 'good-mod', mod)
            (mod / 'ids.json').unlink()
            subprocess.run([sys.executable, '-I', str(SCRIPT), 'snapshot', '--config', str(mod / 'guardrails.json')],
                           check=True, capture_output=True)
            models = json.loads((mod / 'ids.json').read_text())['models']
            self.assertEqual(models, {'Good.Lamp': {'saved': ['Fuel']}})
            lamp = mod / 'src' / 'Lamp.cs'
            lamp.write_text(lamp.read_text().replace('namespace Good;', 'namespace Good.Relics;'))
            code, out = run(mod / 'guardrails.json')
            self.assertEqual(code, 1)
            self.assertIn('Good.Relics.Lamp', out['findings'][0]['message'])


class Stripper(unittest.TestCase):
    def test_keeps_line_numbers_and_blanks_literals(self):
        src = 'a = "x // y";\n/* new Random()\n*/ b = @"q""r"; c = \'"\';\n// tail'
        out = guardrails.strip_csharp(src)
        self.assertEqual(out.count('\n'), src.count('\n'))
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
