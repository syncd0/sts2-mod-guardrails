"""回归：2026-12-21 审核发现的检查器问题（01、05–09、12–16）。每个用例都是最小的临时模组。"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / 'tools' / 'guardrails.py'
sys.path.insert(0, str(SCRIPT.parent))
import guardrails  # noqa: E402


class ModCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.mod = Path(self._tmp.name)

    def make(self, files: dict, framework='ritsulib', **cfg):
        for name, text in files.items():
            p = self.mod / 'src' / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding='utf-8')
        self.config(framework=framework, source='src', localization=None, id_manifest='ids.json', **cfg)

    def config(self, **cfg):
        (self.mod / 'guardrails.json').write_text(json.dumps(cfg), encoding='utf-8')

    def cli(self, *args):
        p = subprocess.run([sys.executable, '-I', str(SCRIPT), *args, '--config', str(self.mod / 'guardrails.json')],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertNotIn('Traceback', p.stderr)
        return p

    def check(self, *args):
        p = self.cli('check', '--strict', '--json', *args)
        return p.returncode, json.loads(p.stdout)

    def rules(self, *args):
        return sorted({f['rule'] for f in self.check(*args)[1]['findings']})

    def snapshot(self, *args, ok=True):
        p = self.cli('snapshot', *args)
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        return p

    @property
    def ids(self):
        return json.loads((self.mod / 'ids.json').read_text(encoding='utf-8'))

    def edit(self, name, old, new):
        p = self.mod / 'src' / name
        text = p.read_text(encoding='utf-8')
        self.assertIn(old, text)
        p.write_text(text.replace(old, new), encoding='utf-8')

    def assertCaught(self, *needles):
        code, out = self.check()
        self.assertEqual(code, 1)
        text = '\n'.join(f['message'] for f in out['findings'] if f['rule'] == 'id-manifest')
        for n in needles:
            self.assertIn(n, text)


LAMP = 'namespace M;\npublic class Lamp : RelicModel { [SavedProperty] public int Fuel { get; set; } }\n'


class SnapshotKeepsBaseline(ModCase):  # 01
    def setUp(self):
        super().setUp()
        self.make({'a.cs': LAMP})
        self.snapshot()
        self.before = (self.mod / 'ids.json').read_bytes()

    def assertUntouched(self):
        self.assertEqual((self.mod / 'ids.json').read_bytes(), self.before)
        self.assertEqual([p.name for p in self.mod.glob('ids.json*')], ['ids.json'])

    def test_missing_source_directory(self):
        self.config(source='typo', localization=None, id_manifest='ids.json')
        self.assertEqual(self.cli('snapshot').returncode, 2)
        self.assertEqual(self.cli('check').returncode, 2)
        self.assertUntouched()

    def test_source_without_any_cs_file(self):
        (self.mod / 'empty').mkdir()
        self.config(source='empty', localization=None, id_manifest='ids.json')
        self.assertEqual(self.cli('snapshot').returncode, 2)
        self.assertEqual(self.cli('check').returncode, 2)
        self.assertUntouched()

    def test_removal_needs_explicit_flag(self):
        self.edit('a.cs', 'Fuel', 'Oil')
        p = self.snapshot(ok=False)
        self.assertIn('Fuel', p.stdout + p.stderr)
        self.assertUntouched()
        self.snapshot('--allow-removals')
        self.assertEqual(self.ids['models'], {'M.Lamp': {'saved': ['Oil']}})

    def test_additions_need_no_flag(self):
        self.edit('a.cs', 'namespace M;', 'namespace M;\npublic class Torch : RelicModel { }')
        self.snapshot()
        self.assertEqual(set(self.ids['models']), {'M.Lamp', 'M.Torch'})


class ReleaseManifests(ModCase):
    def setUp(self):
        super().setUp()
        self.make({'a.cs': LAMP})
        self.snapshot()
        self.local = self.mod / 'ids.json'
        self.old = self.mod / '发布 v1.json'
        shutil.copyfile(self.local, self.old)

    def test_removal_after_refresh_is_still_caught(self):
        self.edit('a.cs', 'Fuel', 'Oil')
        self.snapshot('--allow-removals')
        self.assertEqual(self.check()[0], 0)
        before = [p.read_bytes() for p in (self.old, self.local)]
        code, result = self.check('--against', self.old, '--against', self.old)
        self.assertEqual(code, 1)
        self.assertEqual(len(result['findings']), 1)
        issue = result['findings'][0]
        self.assertEqual(issue['rule'], 'id-manifest')
        self.assertIn(self.old.name, issue['message'])
        self.assertIn('Fuel', issue['message'])
        self.assertEqual(before, [p.read_bytes() for p in (self.old, self.local)])

    def test_all_releases_and_current_are_checked(self):
        extra = self.mod / 'v2.json'
        extra.write_text('{"models":{"M.Lost":{}}}', encoding='utf-8-sig')  # 旧版无 scheme
        self.local.write_text('{"models":{},"saved_fields":["Player_Test"]}', encoding='utf-8')
        self.edit('a.cs', 'Fuel', 'Oil')
        code, result = self.check('--against', self.old, '--against', extra)
        self.assertEqual(code, 1)
        messages = '\n'.join(f['message'] for f in result['findings'])
        for token in ('Fuel', 'M.Lost', 'Player_Test', self.old.name, extra.name):
            self.assertIn(token, messages)

    def test_missing_default_does_not_skip_requested_release(self):
        self.local.unlink()
        self.assertEqual(self.check('--against', self.old)[0], 0)
        self.edit('a.cs', 'Fuel', 'Oil')
        p = self.cli('check', '--format', 'msbuild', '--against', self.old)
        self.assertEqual(p.returncode, 1)
        self.assertIn('error GR-id-manifest', p.stdout)
        self.assertIn('Fuel', p.stdout)

    def test_missing_release_or_disabled_rule_is_a_configuration_error(self):
        code, result = self.check('--against', self.mod / 'missing.json')
        self.assertEqual(code, 2)
        self.assertIn('missing.json', result['config_error'])
        self.config(source='src', rules={'id-manifest': 'off'})
        self.assertEqual(self.check('--against', self.old)[0], 2)

    def test_snapshot_cannot_target_a_release(self):
        before = self.local.read_bytes()
        self.edit('a.cs', 'Fuel', 'Oil')
        p = self.cli('snapshot', '--allow-removals', '--against', self.old)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self.local.read_bytes(), before)
        self.assertEqual(self.old.read_bytes(), before)

    def test_invalid_manifests_never_overwritten(self):
        for raw in ('{}', '{"models":[]}', '{"models":{"M.Lamp":null}}',
                    '{"models":{"M.Lamp":{"saved":"Fuel"}}}', '{"models":{},"saved_fields":[[]]}',
                    '{"models":{"Lamp":{"saved":["Fuel"]},"Lamp":{}}}', '{"models":{},"scheme":42}'):
            with self.subTest(raw=raw):
                self.local.write_bytes(raw.encode())
                code, result = self.check()
                self.assertEqual(code, 2)
                self.assertIn('ids.json', result['config_error'])
                self.assertEqual(self.cli('snapshot', '--allow-removals').returncode, 2)
                self.assertEqual(self.local.read_bytes(), raw.encode())


class SavedSpireFieldKeys(ModCase):  # 05
    def key(self, decl):
        self.make({'a.cs': f'namespace M;\npublic static class F {{\n\tconst string Key = "FromConst";\n\t{decl}\n}}\n'}, 'baselib')
        self.snapshot()
        return self.ids.get('saved_fields')

    def test_string_default_value(self):
        self.assertEqual(self.key('static readonly SavedSpireField<Player, string> Fuel = new(() => "empty", nameof(Fuel));'), ['Player_Fuel'])
        self.edit('a.cs', 'Fuel', 'Oil')
        self.assertCaught('Player_Fuel')

    def test_forms(self):
        for decl, want in {
            'static readonly SavedSpireField<Player, int> A = new(() => 0, "real" /* was "old" */); // "older"': 'real',
            'static readonly SavedSpireField<Player, int> A = new SavedSpireField<Player, int>(p => 1, name: "named");': 'named',
            'static readonly SavedSpireField<Player, int> A = new(name: "first", defaultVal: () => 0);': 'first',
            'static SavedSpireField<Player, int> A { get; } = new(() => 0, "prop");': 'prop',
            'static readonly SavedSpireField<Player, D> A = new(() => new Dictionary<int, int>(), "generic");': 'generic',
            'static readonly SavedSpireField<Player, int> A = new(() => 0, Key);': 'FromConst',
            'static readonly SavedSpireField<Player, int> A = new(() => { return 0; }, @"verbatim");': 'verbatim',
        }.items():
            with self.subTest(want):
                (self.mod / 'ids.json').unlink(missing_ok=True)
                self.assertEqual(self.key(decl), ['Player_' + want])

    def test_two_declarators(self):
        self.assertEqual(self.key('static readonly SavedSpireField<Player, int> A = new(() => 0, "a"), B = new(() => 0, "b");'),
                         ['Player_a', 'Player_b'])

    def test_unreadable_names_are_errors(self):
        for decl in ('static readonly SavedSpireField<Player, int> A = new(() => 0, "a" + Suffix);',
                     'static readonly SavedSpireField<Player, int> A = Make("a");',
                     'static readonly SavedSpireField<Player, int> A;'):
            with self.subTest(decl):
                self.make({'a.cs': f'namespace M;\npublic static class F {{ {decl} }}\n'}, 'baselib')
                self.assertEqual(self.rules(), ['baselib-saved-field'])
                self.snapshot(ok=False)
                self.assertFalse((self.mod / 'ids.json').exists())

    def test_allow_marker_lets_snapshot_through(self):
        """check 放行了的地方，snapshot 也要放行，否则永远记不了基线。"""
        self.make({'a.cs': 'namespace M;\npublic static class F {\n'
                           'static readonly SavedSpireField<Player, int> A = new(() => 0, "a" + S); // guardrails:allow baselib-saved-field 已知\n'
                           'static readonly SavedSpireField<Player, int> B = new(() => 0, "b");\n}\n'}, 'baselib')
        self.assertEqual(self.rules(), [])
        self.snapshot()
        self.assertEqual(self.ids['saved_fields'], ['Player_b'])

    def test_locals_and_nullable_fields(self):
        self.make({'a.cs': 'namespace M;\npublic static class F {\n'
                           'static readonly SavedSpireField<Player, int>? A = new(() => 0, "a");\n'
                           'static void Use() { SavedSpireField<Player, int> f = A; SavedSpireField<Player, int> g; }\n}\n'}, 'baselib')
        self.assertEqual(self.rules(), [])
        self.snapshot()
        self.assertEqual(self.ids['saved_fields'], ['Player_a'])

    def test_real_duplicate_behind_different_defaults(self):
        self.make({'a.cs': 'namespace M;\npublic static class F {\n'
                           'static readonly SavedSpireField<Player, string> A = new(() => "x", "same");\n'
                           'static readonly SavedSpireField<Player, string> B = new(() => "y", "same");\n}\n'}, 'baselib')
        self.assertEqual(self.rules(), ['baselib-saved-field'])

    def test_parameters_and_return_types_are_not_declarations(self):
        self.make({'a.cs': 'namespace M;\npublic static class F {\n'
                           'static int Read(SavedSpireField<Player, int> field, int d = 0) => 0;\n'
                           'static SavedSpireField<Player, int> Find() => null;\n}\n'}, 'baselib')
        self.assertEqual(self.rules(), [])


class ModelDeclarations(ModCase):
    def test_partial_files_either_order(self):  # 06
        base = 'namespace M;\npublic partial class Lamp : RelicModel { }\n'
        body = 'namespace M;\npartial class Lamp : IGlow { [SavedProperty] public int Fuel { get; set; } }\n'
        for first, second in ((base, body), (body, base)):
            with self.subTest(first[:40]):
                (self.mod / 'ids.json').unlink(missing_ok=True)
                self.make({'a.cs': first, 'b.cs': second})
                self.snapshot()
                self.assertEqual(self.ids['models'], {'M.Lamp': {'saved': ['Fuel']}})
                for f in ('a.cs', 'b.cs'):
                    p = self.mod / 'src' / f
                    p.write_text(p.read_text(encoding='utf-8').replace('Fuel', 'Oil'), encoding='utf-8')
                self.assertCaught('Fuel')

    def test_saved_property_attribute_forms(self):
        self.make({'a.cs': 'namespace M;\npublic class Lamp : RelicModel {\n'
                           '[Obsolete, SavedProperty] public int A { get; set; }\n'
                           '[SavedProperty(new[] { 1 })] [Other] public List<int> B { get; set; } = new();\n'
                           'int[] x = { SavedProperty.Default };\n}\n'})
        self.snapshot()
        self.assertEqual(self.ids['models']['M.Lamp']['saved'], ['A', 'B'])

    def test_primary_constructor(self):  # 07
        self.make({'a.cs': 'namespace M;\npublic class Lamp(int a = 1, string b = "{") : RelicModel(a) { }\n'})
        self.snapshot()
        self.edit('a.cs', 'class Lamp', 'class Torch')
        self.assertCaught('M.Lamp')

    def test_nested_namespaces(self):  # 07
        self.make({'a.cs': 'namespace M { namespace Stuff { public class Lamp : RelicModel { } }\n'
                           ' public class Torch : RelicModel { } }\n'
                           'public class Bare : RelicModel { }\n'})
        self.snapshot()
        self.assertEqual(set(self.ids['models']), {'M.Stuff.Lamp', 'M.Torch', 'Bare'})
        self.edit('a.cs', 'namespace M ', 'namespace Z ')
        self.assertCaught('M.Stuff.Lamp', 'M.Torch')

    def test_alias_and_bodyless_class(self):
        self.make({'a.cs': 'using Base = Game.Models.RelicModel;\nnamespace M;\npublic class Lamp : Base;\n'
                           'public class Torch : global::Game.RelicModel;\n'})
        self.snapshot()
        self.assertEqual(set(self.ids['models']), {'M.Lamp', 'M.Torch'})

    def test_same_short_name_in_two_namespaces(self):
        self.make({'a.cs': 'namespace M.A;\npublic class Lamp : RelicModel { }\n',
                   'b.cs': 'namespace M.B;\npublic class Lamp { }\npublic class Child : Lamp { }\n'})
        self.snapshot()
        self.assertEqual(set(self.ids['models']), {'M.A.Lamp'})

    def test_commented_custom_id(self):  # 08
        self.make({'a.cs': 'namespace M;\n// [CustomID("ORIGINAL")]\n/* 例：[CustomID("DOC")] */\n[Pool(typeof(P))]\npublic class Lamp : CustomRelicModel { }\n'}, 'baselib')
        self.snapshot()
        self.assertEqual(set(self.ids['models']), {'M-Lamp'})
        self.edit('a.cs', 'Lamp', 'Torch')
        self.assertCaught('M-Lamp')

    def test_removing_custom_id_is_caught(self):  # 08
        self.make({'a.cs': 'namespace M;\n[Pool(typeof(P))]\n[CustomID("ORIGINAL")]\npublic class Lamp : CustomRelicModel { }\n'}, 'baselib')
        self.snapshot()
        self.edit('a.cs', '[CustomID("ORIGINAL")]', '// [CustomID("ORIGINAL")]')
        self.assertCaught('ORIGINAL')

    def test_unreadable_custom_id(self):
        self.make({'a.cs': 'namespace M;\n[Pool(typeof(P)), CustomID(Ids.Lamp)]\npublic class Lamp : CustomRelicModel { }\n'}, 'baselib')
        self.assertEqual(self.rules(), ['id-manifest'])
        self.snapshot(ok=False)
        self.edit('a.cs', 'namespace M;', 'namespace M;\nstatic class Ids { public const string Lamp = "FIXED"; }')
        self.snapshot()
        self.assertEqual(set(self.ids['models']), {'FIXED'})

    def test_duplicate_ids(self):  # 09
        a = '[Pool(typeof(P))]\n[CustomID("SAME")]\npublic class A : CustomRelicModel { [SavedProperty] public int Fuel { get; set; } }\n'
        b = '[Pool(typeof(P))]\n[CustomID("SAME")]\npublic class B : CustomRelicModel { }\n'
        for text in (a + b, b + a):
            self.make({'a.cs': 'namespace M;\n' + text}, 'baselib')
            code, out = self.check()
            self.assertEqual(code, 1)
            self.assertEqual([f['rule'] for f in out['findings']], ['id-manifest'])
            self.assertEqual(out['findings'][0]['line'], 7)
            self.assertIn('a.cs:4', out['findings'][0]['message'])  # 两处位置都要给出
            self.snapshot(ok=False)
            self.assertFalse((self.mod / 'ids.json').exists())

    def test_baselib_same_name_under_one_root(self):  # 09
        self.make({'a.cs': 'namespace M.A;\n[Pool(typeof(P))]\npublic class Lamp : CustomRelicModel { }\n',
                   'b.cs': 'namespace M.B;\n[Pool(typeof(P))]\npublic class Lamp : CustomRelicModel { }\n'}, 'baselib')
        self.assertEqual(self.rules(), ['id-manifest'])

    def test_unbalanced_file_is_an_error(self):
        self.make({'a.cs': 'namespace M;\npublic class Lamp : RelicModel { void F() { }\n'})
        self.assertEqual(self.rules(), ['source-parse'])
        self.snapshot(ok=False)

    def test_conditional_branches_with_uneven_parentheses(self):
        """花括号数量对得上、圆括号对不上时，也不能把后面的类读成没有命名空间。"""
        self.make({'a.cs': 'namespace M\n{\n\tclass P { int A() => F(1,\n#if NEW\n\t\t2);\n#else\n\t\t3);\n#endif\n\t}\n'
                           '\tpublic class Lamp : RelicModel { }\n}\n'})
        self.assertEqual(self.rules(), [])
        self.snapshot()
        self.assertEqual(set(self.ids['models']), {'M.Lamp'})

    def test_mismatched_parentheses_are_an_error(self):
        for body in ('int A() => F(1;', 'int A() => 1);', 'int[] A = [1);'):
            with self.subTest(body):
                self.make({'a.cs': f'namespace M;\npublic class Lamp : RelicModel {{ {body} }}\n'})
                self.assertEqual(self.rules(), ['source-parse'])

    def test_conditional_branches_do_not_unbalance(self):
        self.make({'a.cs': 'namespace M;\n#if A\npublic class Lamp : RelicModel {\n#else\n'
                           'public class Lamp : RelicModel, IOther {\n#endif\n}\n#region it\'s "odd\n#endregion\n'})
        self.assertEqual(self.rules(), [])


class CiLayout(ModCase):  # 12、13
    TEMPLATES = {'ritsulib': ('guardrails.json', 'RitsuLib', 'GuardrailsRitsuLib'),
                 'baselib': ('guardrails-baselib.json', 'Harmony', 'GuardrailsHarmony')}

    def layout(self, framework, *adapters, call=True):
        template, _, factory = self.TEMPLATES[framework]
        ignore = shutil.ignore_patterns('.git', 'bin', 'obj', '__pycache__')
        shutil.copytree(REPO, self.mod / '.guardrails', ignore=ignore, dirs_exist_ok=True)
        for part in ('Core', *adapters):
            shutil.copytree(REPO / 'src' / 'Guardrails' / part, self.mod / 'Guardrails' / part, dirs_exist_ok=True)
        shutil.copy(REPO / 'templates' / template, self.mod / 'guardrails.json')
        (self.mod / 'docs').mkdir(exist_ok=True)
        shutil.copy(REPO / 'templates' / 'patch-register.md', self.mod / 'docs')
        body = f'yield return {factory}.RunScopeFeature();' if call else 'yield break; // GuardrailsRitsuLib.RunScopeFeature()\n'
        (self.mod / 'FeatureTable.cs').write_text(
            f'static class FeatureTable {{ static IEnumerable<Feature> All() {{ {body} }} }}\n', encoding='utf-8')

    def tool_check(self):
        p = subprocess.run([sys.executable, '-I', '.guardrails/tools/guardrails.py', 'check', '--strict', '--json', '--config', 'guardrails.json'],
                           cwd=self.mod, capture_output=True, text=True, encoding='utf-8')
        return p.returncode, json.loads(p.stdout)

    def test_documented_setup_is_clean(self):
        for framework, (_, adapter, _) in self.TEMPLATES.items():
            with self.subTest(framework):
                shutil.rmtree(self.mod / 'Guardrails', ignore_errors=True)
                self.layout(framework, adapter)
                code, out = self.tool_check()
                self.assertEqual(out['findings'], [])
                self.assertEqual(code, 0)

    def test_both_adapters_may_be_copied(self):
        for framework in self.TEMPLATES:
            with self.subTest(framework):
                self.layout(framework, 'RitsuLib', 'Harmony')
                self.assertEqual(self.tool_check()[1]['findings'], [])

    def test_forgetting_the_factory_call_is_caught(self):
        for framework, (_, adapter, factory) in self.TEMPLATES.items():
            with self.subTest(framework):
                shutil.rmtree(self.mod / 'Guardrails', ignore_errors=True)
                self.layout(framework, adapter, call=False)
                code, out = self.tool_check()
                self.assertEqual(code, 1)
                self.assertEqual([f['rule'] for f in out['findings']], ['patch-unregistered'])
                self.assertIn(f'{factory}.RunScopeFeature()', out['findings'][0]['message'])

    def test_checkout_is_skipped_even_if_not_excluded(self):
        self.layout('ritsulib', 'RitsuLib')
        cfg = json.loads((self.mod / 'guardrails.json').read_text(encoding='utf-8'))
        cfg['exclude'] = ['bin', 'obj']
        self.config(**cfg)
        self.assertEqual(self.tool_check()[1]['findings'], [])


class CodeRules(ModCase):
    def test_async_void_by_attribute(self):  # 14
        for attr, name, hit in (('[HarmonyPostfix]', 'After', True), ('[HarmonyLib.HarmonyPrefix]', 'Before', True),
                                ('[Obsolete,\n\tHarmonyFinalizer]\n\t[Other(new[] { 1 })]', 'Last', True),
                                ('', 'Postfix', True), ('', 'After', False), ('[Button]', 'OnClick', False)):
            with self.subTest(attr + name):
                self.make({'a.cs': f'class P {{\n\t{attr}\n\tprivate static async void {name}() {{ }}\n}}\n'})
                self.assertEqual(self.rules(), ['async-void-hook'] if hit else [])
        self.make({'a.cs': 'class P { [HarmonyPostfix] static void After() { } static async Task Postfix() { } }\n'})
        self.assertEqual(self.rules(), [])
        self.make({'a.cs': 'class P { [HarmonyPostfix] async static void After() { } }\n'})
        self.assertEqual(self.rules(), ['async-void-hook'])

    def test_random_in_interpolation_holes(self):  # 15
        for expr, hit in (('$"{System.Random.Shared.Next()}"', True), ('$@"a ""q"" {new Random().Next():D2}"', True),
                          ('@$"{Random.Shared}"', True), ('$"""a "b" {Random.Shared.Next()} c"""', True),
                          ('$$"""{x {{Random.Shared.Next()}} }"""', True), ('$"{(a ? $"{Random.Shared}" : "")}"', True),
                          ('$"{{Random.Shared}} new Random()"', False), ('$"{x:Random.Shared}"', False),
                          ('$$"""{Random.Shared}"""', False), ('"{Random.Shared}"', False), ('$"{x /* new Random() */}"', False)):
            with self.subTest(expr):
                self.make({'a.cs': f'class T {{ object R() => {expr}; }}\n'})
                self.assertEqual(self.rules(), ['nondeterministic-random'] if hit else [])

    def test_target_typed_random(self):
        self.make({'a.cs': 'class T { private readonly Random _r = new(); }\n'})
        self.assertEqual(self.rules(), ['nondeterministic-random'])


class ConfigErrors(ModCase):  # 16
    CODE = {'a.cs': 'class T { int R() => System.Random.Shared.Next(); }\n'}

    def assertConfigError(self, needle):
        for args in (['--json'], ['--format', 'msbuild'], []):
            with self.subTest(args):
                p = self.cli('check', '--strict', *args)
                self.assertEqual(p.returncode, 2)
                self.assertIn(needle, p.stderr)
                if args == ['--json']:
                    self.assertTrue(json.loads(p.stdout)['failed'])
                if 'msbuild' in args:
                    self.assertIn('error GR-config', p.stdout)

    def test_invalid_levels(self):
        for level in ('warning', 'ERROR', True, None, 1):
            with self.subTest(level):
                self.make(self.CODE, rules={'nondeterministic-random': level})
                self.assertConfigError('nondeterministic-random')

    def test_other_mistakes(self):
        for cfg, needle in (({'rules': {'no-such-rule': 'off'}}, 'no-such-rule'), ({'framework': 'forge'}, 'forge'),
                            ({'rules': []}, 'rules'), ({'sorce': 'x'}, 'sorce'), ({'exclude': 'bin'}, 'exclude')):
            with self.subTest(needle):
                self.make(self.CODE)
                self.config(**{'source': 'src', 'localization': None, **cfg})
                self.assertConfigError(needle)

    def test_broken_files(self):
        self.make(self.CODE)
        (self.mod / 'guardrails.json').write_text('{ "source": ', encoding='utf-8')
        self.assertConfigError('guardrails.json')
        (self.mod / 'guardrails.json').unlink()
        self.assertConfigError('guardrails.json')

    def test_formats_agree(self):
        self.make(self.CODE, rules={'nondeterministic-random': 'warn'})
        for strict, want in (([], 0), (['--strict'], 1)):
            codes = {self.cli('check', *strict, *fmt).returncode for fmt in (['--json'], ['--format', 'msbuild'], [])}
            self.assertEqual(codes, {want})


class Lexer(unittest.TestCase):
    def test_positions_are_preserved(self):
        for src in ('a $"x{b}y" c\r\n// d\n', '$$"""\n {{a}} "q" {b}\n"""', "'\\'' '\"' \"\\\"\"", '@"a""b" $@"{c}""d"', '$"{a', '"open\nx'):
            code, text = guardrails.lex_csharp(src)
            self.assertEqual((len(code), len(text)), (len(src), len(src)))
            self.assertEqual(code.count('\n'), src.count('\n'))


if __name__ == '__main__':
    unittest.main()
