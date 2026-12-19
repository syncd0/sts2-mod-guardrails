import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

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


class Select(unittest.TestCase):
    lines = LOG.splitlines()

    def test_since_keeps_numbering(self):
        picked = gamelog.select(self.lines, 4, [], errors_only=False)
        self.assertEqual([n for n, _ in picked], [5, 6])

    def test_grep_any(self):
        picked = gamelog.select(self.lines, 0, ['交易', '[STS2 MCP]'], errors_only=False)
        self.assertEqual([n for n, _ in picked], [2, 4])

    def test_errors_only(self):
        picked = gamelog.select(self.lines, 0, [], errors_only=True)
        self.assertEqual([n for n, _ in picked], [5])
        self.assertIn('/home/<user>/', picked[0][1])

    def test_restart_falls_back_to_start(self):
        err = io.StringIO()
        with redirect_stderr(err):
            picked = gamelog.select(self.lines, 99, [], errors_only=False)
        self.assertEqual(len(picked), len(self.lines))
        self.assertIn('重启', err.getvalue())


class Cli(unittest.TestCase):
    def test_mark_and_since(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / 'godot.log'
            log.write_bytes(LOG.encode('utf-8') + b'broken \xff byte\n')
            run = lambda *a: subprocess.run([sys.executable, '-I', str(TOOLS / 'gamelog.py'), '--log', str(log), *a],
                                            capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(run('mark').stdout.strip(), '7')
            out = run('since', '5').stdout
            self.assertIn('6: plain line', out)
            self.assertIn('7: broken', out)

    def test_missing_log(self):
        with self.assertRaises(SystemExit) as cm, redirect_stdout(io.StringIO()):
            gamelog.main(['--log', '/nonexistent/godot.log', 'mark'])
        self.assertIn('找不到日志文件', str(cm.exception))


if __name__ == '__main__':
    unittest.main()
