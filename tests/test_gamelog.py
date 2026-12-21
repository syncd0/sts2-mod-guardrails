import io
import json
import os
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent / 'tools'
sys.path.insert(0, str(TOOLS))
import gamelog  # noqa: E402

LOG = (
    'Godot Engine v4.5\n'
    '[STS2 MCP] v0.4.0 server started on http://localhost:15526/\n'
    'loading C:\\Users\\Jane Doe\\AppData\\Roaming\\SlayTheSpire2\\steam\\76561198012345678\\settings.save\n'
    '交易：开始 1001->1002\n'
    'ERROR: bad thing in /home/alice/game\n'
    'plain line\n'
)


class Redact(unittest.TestCase):
    def test_windows_user_with_space_and_steam_id(self):
        out = gamelog.redact(LOG.splitlines()[2])
        self.assertNotIn('Jane', out)
        self.assertNotIn('76561198012345678', out)
        self.assertIn('C:\\Users\\<user>\\AppData', out)
        self.assertIn('<steamid>', out)

    def test_posix_home(self):
        self.assertEqual(gamelog.redact('at /home/alice/x and /Users/bob/y'), 'at /home/<user>/x and /Users/<user>/y')

    def test_short_numbers_untouched(self):
        self.assertEqual(gamelog.redact('player 1001 dealt 765611 damage'), 'player 1001 dealt 765611 damage')

    def test_steam_id_next_to_cjk_or_underscore(self):
        sid = '76561198012345678'
        for text in (f'玩家{sid}加入', f'Steam_{sid}_save', f'id={sid}', f'x{sid}y', sid):
            with self.subTest(text):
                self.assertEqual(gamelog.redact(text), text.replace(sid, '<steamid>'))
        for text in ('9' + sid, sid + '0'):  # 更长的数字不是 Steam ID
            self.assertEqual(gamelog.redact(text), text)

    def test_more_user_paths(self):
        for text, want in {
            "C:\\Users\\O'Brien\\x": 'C:\\Users\\<user>\\x',
            'C:\\\\Users\\\\Jane\\\\x': 'C:\\\\Users\\\\<user>\\\\x',
            'file:///c:/users/Jane%20Doe/x': 'file:///c:/users/<user>/x',
            "open 'C:\\Users\\bob' and D:/x": "open 'C:\\Users\\<user>' and D:/x",
            '\\Users\\Alice\\godot.log': '\\Users\\<user>\\godot.log',
            '/Users/张三/日志': '/Users/<user>/日志',
        }.items():
            with self.subTest(text):
                self.assertEqual(gamelog.redact(text), want)

    def test_home_outside_the_usual_place(self):
        with mock.patch.object(gamelog.os.path, 'expanduser', lambda _: 'D:\\Profiles\\jane'):
            with mock.patch.object(gamelog, '_OWN_HOME', gamelog._own_home()):
                self.assertEqual(gamelog.redact('at D:\\Profiles\\jane\\x, D:/Profiles/jane/y'),
                                 'at D:\\Profiles\\<user>\\x, D:/Profiles/<user>/y')
                self.assertEqual(gamelog.redact('D:\\Profiles\\janet'), 'D:\\Profiles\\janet')


class LogCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log = self.dir / 'godot.log'
        self.log.write_bytes(LOG.encode('utf-8'))

    def append(self, data):
        with self.log.open('ab') as f:
            f.write(data.encode('utf-8') if isinstance(data, str) else data)

    def cli(self, *args, log=None, code=0):
        p = subprocess.run([sys.executable, '-I', str(TOOLS / 'gamelog.py'), '--log', str(log or self.log), *args],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p.returncode, code, p.stderr)
        self.assertNotIn('Traceback', p.stderr)
        return p

    def mark(self):
        return self.cli('mark').stdout.strip()

    def out(self, *args):
        return self.cli(*args).stdout.splitlines()


class Select(LogCase):
    def pick(self, *args, **kw):
        with self.log.open('rb') as f:
            return list(gamelog.select(f, *args, **kw))

    def test_since_line_number_keeps_numbering(self):
        self.assertEqual([n for n, _ in self.pick(4)], [5, 6])
        self.assertEqual([n for n, _ in self.pick(1, 3)], [2, 3])

    def test_grep_any(self):
        self.assertEqual([n for n, _ in self.pick(greps=['交易', '[STS2 MCP]'])], [2, 4])

    def test_errors_only(self):
        picked = self.pick(errors_only=True)
        self.assertEqual([n for n, _ in picked], [5])
        self.assertIn('/home/<user>/', picked[0][1])

    def test_line_number_past_the_end_falls_back_to_start(self):
        err = io.StringIO()
        with redirect_stderr(err):
            picked = self.pick(99)
        self.assertEqual(len(picked), 6)
        self.assertIn('重启', err.getvalue())


class Marks(LogCase):
    def test_since_mark(self):
        m = self.mark()
        self.assertEqual(self.out('since', m), [])
        self.append(b'broken \xff byte\r\nunfinished')
        out = self.out('since', m)
        self.assertEqual(len(out), 2)
        self.assertTrue(out[0].startswith('7: broken') and out[0].endswith('byte'))
        self.assertEqual(out[1], '8: unfinished')

    def test_half_written_line_is_not_lost(self):
        self.log.write_bytes(b'ok\nERR')
        m = self.mark()
        self.append('OR: crash\n')
        self.assertEqual(self.out('errors', '--since', m), ['2: ERROR: crash'])

    def test_cases_sharing_a_keyword_stay_apart(self):
        marks = [self.mark()]
        for n in (1, 2):
            self.append(f'交易：第 {n} 笔\nERROR: case {n}\n')
            marks.append(self.mark())
        for n in (1, 2):
            window = (marks[n - 1], '--until', marks[n])
            self.assertEqual(self.out('since', *window, '--grep', '交易'), [f'{5 + 2 * n}: 交易：第 {n} 笔'])
            self.assertEqual(self.out('errors', '--since', *window), [f'{6 + 2 * n}: ERROR: case {n}'])

    def test_restart(self):
        a = self.mark()
        self.append('case\n')
        b = self.mark()
        backup = self.dir / 'godot2026-01-02T03.04.05.log'
        backup.write_bytes(self.log.read_bytes())
        # 新日志开头相同，而且已经长过原来的位置：只比大小发现不了。
        self.log.write_bytes(LOG.encode('utf-8').replace(b'plain', b'other') + b'new\n' * 50)
        p = self.cli('since', a)
        self.assertIn('重启', p.stderr)
        self.assertEqual(len(p.stdout.splitlines()), 56)
        p = self.cli('since', a, '--until', b, code=1)
        self.assertIn('--until', p.stderr)
        self.assertEqual(self.cli('since', a, '--until', b, log=backup).stdout.strip(), '7: case')

    def test_swapped_marks_and_garbage(self):
        a = self.mark()
        self.append('x\n')
        self.cli('since', self.mark(), '--until', a, code=1)
        self.cli('since', 'garbage', code=2)

    def test_empty_log(self):
        self.log.write_bytes(b'')
        m = self.mark()
        self.append('first\n')
        self.assertEqual(self.out('since', m), ['1: first'])

    def test_memory_does_not_grow_with_the_log(self):
        self.log.write_bytes(b'x' * 63 + b'\n')
        self.log.write_bytes(self.log.read_bytes() * (1 << 17))  # 8 MiB
        with self.log.open('rb') as f:
            tracemalloc.start()
            try:
                m = gamelog.make_mark(f)
                self.append('ERROR: tail\n')
                self.assertEqual(sum(1 for _ in gamelog.select(f, 0)), (1 << 17) + 1)
                self.assertEqual([n for n, _ in gamelog.select(f, m)], [(1 << 17) + 1])
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertLess(peak, 1 << 20)


class Diagnosis(LogCase):
    def diagnosis(self, *args, log=None, code=0, status=None):
        p = self.cli('diagnose', *args, log=log, code=code)
        self.assertEqual(p.stderr, '')
        data = json.loads(p.stdout)
        self.assertEqual(data['schema'], 1)
        self.assertEqual(data['status'], status or {0: 'ok', 1: 'findings', 2: 'invalid_input'}[code])
        return data['result']

    def test_mark_range_groups_nested_exceptions_and_redacts_all_evidence(self):
        start = self.mark()
        trace = (
            '[{}] [ERROR] [SampleMod] System.Reflection.TargetInvocationException: Patch failed\r\n'
            ' ---> System.MissingMethodException: Method not found for 76561198012345678\r\n'
            '   at SampleMod.Patches.Install() in C:\\Users\\Jane Doe\\repo\\Patch.cs:line 42\r\n'
            '   --- End of inner exception stack trace ---\r\n'
            '   at HarmonyLib.PatchProcessor.Patch()\r\n'
        )
        self.append(trace.format('12:00:01') + 'unrelated gameplay\n' + trace.format('12:02:02'))
        end = self.mark()
        self.append('FATAL: late error outside the range\n')
        result = self.diagnosis('--since', start, '--until', end, '--json', code=1)

        self.assertEqual((result['lines_scanned'], result['occurrences']), (11, 2))
        group, = result['groups']
        self.assertEqual(group['channel'], 'SampleMod')
        self.assertEqual(group['exception_types'], ['System.Reflection.TargetInvocationException',
                                                     'System.MissingMethodException'])
        self.assertEqual((group['count'], group['first_log_line'], group['last_log_line']), (2, 7, 13))
        self.assertEqual(group['source'], {'file': 'C:\\Users\\<user>\\repo\\Patch.cs', 'line': 42,
                                          'symbol': 'SampleMod.Patches.Install()', 'log_line': 9})
        self.assertEqual([row['log_line'] for row in group['evidence']], [7, 8, 9, 10, 11])
        self.assertEqual([(hint['id'], hint['confidence']) for hint in group['hints']], [('api_mismatch', 'possible')])
        self.assertNotIn('Jane Doe', str(result))
        self.assertNotIn('76561198012345678', str(result))
        self.assertIn('<steamid>', str(result))

    def test_same_exception_at_different_sites_does_not_merge(self):
        self.log.write_text(
            'System.NullReferenceException: Object reference not set\n'
            '   at Mod.Foo()\n'
            'System.NullReferenceException: Object reference not set\n'
            '   at Mod.Bar()\n'
            'System.NullReferenceException: Object reference not set\n'
            '   at Mod.Foo()\n',
            encoding='utf-8',
        )
        first, second = self.diagnosis(code=1)['groups']
        self.assertEqual((first['frame'], first['count']), ('Mod.Foo()', 2))
        self.assertEqual((second['frame'], second['count']), ('Mod.Bar()', 1))
        self.assertIsNone(first['source'])
        self.assertEqual(first['hints'][0]['id'], 'null_reference')

    def test_plain_godot_and_guardrails_findings_and_unknown_hint(self):
        self.log.write_text(
            'INFO: Warning: Exception settings loaded\n'
            'SCRIPT ERROR: Invalid get index\n'
            '   at: _ready (res://mod/example.gd:22)\n'
            '[警告] 地图资源缺失\n'
            'ERROR: 以下 1 个功能因补丁安装失败被停用\n'
            '  - 测试（缺少补丁：MissingPatch）\n'
            'Failed to load mod Sample\n',
            encoding='utf-8',
        )
        godot, warning, feature, dependency = self.diagnosis('--since', '1', '--until', '7', code=1)['groups']
        self.assertEqual(godot['source'], {'file': 'res://mod/example.gd', 'line': 22,
                                          'symbol': '_ready', 'log_line': 3})
        self.assertEqual(warning['severity'], 'warning')
        self.assertEqual(warning['hints'][0]['confidence'], 'unknown')
        self.assertEqual(feature['hints'][0]['id'], 'feature_disabled')
        self.assertIn('MissingPatch', feature['evidence'][1]['text'])
        self.assertEqual(dependency['hints'][0]['id'], 'dependency_load')

    def test_nothing_scanned_is_not_a_pass(self):
        self.log.write_text('', encoding='utf-8')
        self.assertEqual(self.diagnosis(code=1, status='unobserved')['lines_scanned'], 0)

    def test_groups_ignore_numbers_and_are_bounded(self):
        self.log.write_text(''.join(f'ERROR: entity {i} missing at 0x{i:x}\n' for i in range(500)), encoding='utf-8')
        result = self.diagnosis(code=1)
        self.assertEqual((result['group_total'], result['groups'][0]['count']), (1, 500))
        self.assertTrue(result['groups'][0]['numbers_vary'])
        words = [a + b for a in 'abcdefgh' for b in 'abcdefgh']
        self.log.write_text(''.join(f'WARNING: {w}\n' for w in words) + 'ERROR: CS0246\nERROR: CS0103\n', encoding='utf-8')
        result = self.diagnosis(code=1)
        self.assertEqual((result['group_total'], len(result['groups']), result['occurrences']), (66, 30, 66))
        # 截断时错误优先于警告；错误代码里的数字不归并
        self.assertEqual([g['message'] for g in result['groups'][:2]], ['CS0246', 'CS0103'])

    def test_wrapped_exception_and_bounded_evidence(self):
        self.log.write_text(
            'Unhandled exception.\n'
            'System.FormatException: ' + 'x' * 600 + '\n'
            + '   at Mod.Call()\n' * 20
            + '   at Mod.Caller() in /home/alice/C.cs:line 30\n',
            encoding='utf-8',
        )
        group, = self.diagnosis(code=1)['groups']
        self.assertEqual(group['exception_types'], ['System.FormatException'])
        self.assertTrue(group['evidence_truncated'])
        self.assertEqual(len(group['evidence']), 16)
        self.assertEqual(len(group['evidence'][1]['text']), 500)
        self.assertEqual(group['source'], {'file': '/home/<user>/C.cs', 'line': 30,
                                          'symbol': 'Mod.Caller()', 'log_line': 23})

    def test_no_findings_and_input_errors_have_json_envelopes(self):
        result = self.diagnosis('--since', '5')
        self.assertEqual((result['lines_scanned'], result['occurrences'], result['groups']), (1, 0, []))
        for args in (('--since', 'garbage'), ('--since', '98'), ('--until',), ('--unknown',),
                     ('--since', '4', '--until', '3')):
            with self.subTest(args=args):
                self.assertTrue(self.diagnosis(*args, code=2)['message'])
        result = self.diagnosis(log='/Users/Alice/nope/godot.log', code=2)
        self.assertNotIn('Alice', result['message'])
        self.assertIn(str(Path('/Users/<user>/nope/godot.log')), result['message'])

    def test_rotated_log_is_not_treated_as_the_marked_case(self):
        start = self.mark()
        self.log.write_text('ERROR: separate log\n', encoding='utf-8')
        self.assertIn('--since', self.diagnosis('--since', start, code=2)['message'])
        self.assertIn('--until', self.diagnosis('--until', start, code=2)['message'])


class Failures(LogCase):
    def test_missing_log_hides_the_user_name(self):
        p = self.cli('mark', log='/Users/Alice/nope/godot.log', code=1)
        self.assertIn('找不到日志文件', p.stderr)
        self.assertNotIn('Alice', p.stderr)

    @unittest.skipIf(os.name == 'nt' or not hasattr(os, 'geteuid') or os.geteuid() == 0, '需要文件权限')
    def test_unreadable_log(self):
        self.log.chmod(0)
        self.assertIn('读不了日志文件', self.cli('mark', code=1).stderr)


if __name__ == '__main__':
    unittest.main()
