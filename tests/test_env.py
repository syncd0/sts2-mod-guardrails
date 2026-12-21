"""env.sh / env.ps1 的下载逻辑：并发、中断、半成品缓存、下载失败。用假的下载命令，不联网。"""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / 'tools'
PACKAGES = {
    'lamali.sts2.reflib': 'ref/net9.0/sts2.dll',
    'sts2.ritsulib': 'lib/net9.0/STS2-RitsuLib.dll',
    'alchyr.sts2.baselib': 'lib/net9.0/BaseLib.dll',
}

# 假 curl：等一会儿再从 $FAKE_NUGET 里拿对应的包；$FAKE_FAIL 匹配到的包下载失败。
CURL = '''#!/bin/bash
while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift;; http*) url="$1";; esac; shift; done
echo x >> "$FAKE_NUGET/count"
sleep "${FAKE_DELAY:-0}"
id="$(basename "$(dirname "$(dirname "$url")")")"
[ "$id" = "$FAKE_FAIL" ] && exit 22
cp "$FAKE_NUGET/$id.zip" "$out"
'''
IWR = '''
function global:Invoke-WebRequest([switch]$UseBasicParsing, [string]$Uri, [string]$OutFile) {
	Add-Content -LiteralPath (Join-Path $env:FAKE_NUGET "count.$PID") 'x'
	Start-Sleep -Milliseconds ([int](1000 * [double]$env:FAKE_DELAY))
	$id = ($Uri -split '/')[-3]
	if ($id -eq $env:FAKE_FAIL) { throw 'fake failure' }
	Copy-Item -LiteralPath (Join-Path $env:FAKE_NUGET "$id.zip") -Destination $OutFile
}
'''


class FetchCase:
    """两种脚本共用同一组用例。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.root = self.dir / 'tools root'  # 带空格
        self.nuget = self.dir / 'nuget'
        self.nuget.mkdir()
        for pkg, dll in PACKAGES.items():
            with zipfile.ZipFile(self.nuget / f'{pkg}.zip', 'w') as z:
                z.writestr('readme.txt', pkg)
                z.writestr(dll, 'new')
        for name in ('dotnet', 'dotnet.exe'):  # 假 SDK，不触发 SDK 下载
            exe = self.root / 'dotnet' / name
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_text('#!/bin/sh\n')
            exe.chmod(0o755)
        (self.root / 'dotnet' / 'sdk' / '9.0.100').mkdir(parents=True)
        self.env = {**os.environ, 'STS2_TOOLS_ROOT': str(self.root), 'FAKE_NUGET': str(self.nuget), 'FAKE_DELAY': '0',
                    'FAKE_FAIL': '', 'STS2_REFLIB_VERSION': '1', 'RITSULIB_VERSION': '1', 'BASELIB_VERSION': '1',
                    'STS2_FETCH_SOURCES': '0'}

    def start(self, **env):
        return subprocess.Popen(self.command(), env={**self.env, **env}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=os.name != 'nt')

    def finish(self, p):
        out, err = p.communicate(timeout=60)
        return p.returncode, out.decode('utf-8', 'replace') + err.decode('utf-8', 'replace')

    def dll(self, pkg):
        return self.root / 'pkgs' / f'{pkg}_1' / PACKAGES[pkg]

    def assertReady(self):
        for pkg in PACKAGES:
            self.assertEqual(self.dll(pkg).read_text(), 'new')
            self.assertEqual((self.root / 'pkgs' / f'{pkg}_1' / 'readme.txt').read_text(), pkg)
        self.assertEqual(sorted(p.name for p in (self.root / 'pkgs').iterdir()), sorted(f'{p}_1' for p in PACKAGES))
        for pkg in PACKAGES:  # 没有把第二份嵌进第一份里
            self.assertEqual(len(list((self.root / 'pkgs' / f'{pkg}_1').iterdir())), 2)

    def test_first_run_then_reuse(self):
        code, out = self.finish(self.start())
        self.assertEqual((code, out.count('READY')), (0, 1), out)
        self.assertReady()
        code, out = self.finish(self.start(FAKE_FAIL='lamali.sts2.reflib', FAKE_NUGET=str(self.dir / 'gone')))
        self.assertEqual(code, 0, out)  # 已有的直接用，不再下载

    def test_parallel_runs_never_see_a_partial_package(self):
        runs = []
        for _ in range(3):
            runs.append(self.start(FAKE_DELAY='0.4'))
            time.sleep(0.25)
        for p in runs:
            code, out = self.finish(p)  # 子进程自己检查：env 结束时 sts2.dll 必须已经在
            self.assertEqual((code, out.count('READY')), (0, 1), out)
        self.assertReady()

    def test_broken_cache_is_rebuilt(self):
        for pkg, content in (('lamali.sts2.reflib', None), ('sts2.ritsulib', '')):
            d = self.dll(pkg)
            d.parent.mkdir(parents=True)
            if content is not None:
                d.write_text(content)
        code, out = self.finish(self.start())
        self.assertEqual(code, 0, out)
        self.assertReady()

    def test_killed_download_is_not_reused(self):
        p = self.start(FAKE_DELAY='20')
        deadline = time.time() + 30
        while not list(self.nuget.glob('count*')) and time.time() < deadline:
            time.sleep(0.05)
        self.kill(p)
        p.communicate()
        self.assertFalse(self.dll('lamali.sts2.reflib').parent.exists())
        for left in (self.root / 'pkgs').iterdir():  # 残留的临时目录，过一天会被清掉
            self.assertTrue(left.name.startswith('.tmp.'))
            os.utime(left, (1, 1))
        code, out = self.finish(self.start())
        self.assertEqual(code, 0, out)
        self.assertReady()

    def test_failure_is_reported(self):
        for pkg in PACKAGES:
            shutil.rmtree(self.root / 'pkgs', ignore_errors=True)
            code, out = self.finish(self.start(FAKE_FAIL=pkg))
            self.assertNotEqual(code, 0, out)
            self.assertIn('失败', out)
            self.assertNotIn('READY', out)
            self.assertFalse((self.root / 'pkgs' / f'{pkg}_1').exists())

    def test_package_without_the_dll_is_rejected(self):
        with zipfile.ZipFile(self.nuget / 'sts2.ritsulib.zip', 'w') as z:
            z.writestr('readme.txt', 'x')
        code, out = self.finish(self.start())
        self.assertNotEqual(code, 0, out)
        self.assertFalse((self.root / 'pkgs' / 'sts2.ritsulib_1').exists())


@unittest.skipIf(os.name == 'nt' or not shutil.which('unzip'), '需要 bash 和 unzip')
class Bash(FetchCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        fake = self.dir / 'bin' / 'curl'
        fake.parent.mkdir()
        fake.write_text(CURL)
        fake.chmod(0o755)
        self.env['PATH'] = f'{fake.parent}{os.pathsep}{self.env["PATH"]}'

    def command(self):
        return ['bash', '-c', f'source "{TOOLS / "env.sh"}" || exit 3; '
                              '[ -s "$STS2_REF_DIR/sts2.dll" ] && [ -s "$RITSULIB_DIR/STS2-RitsuLib.dll" ] '
                              '&& [ -s "$BASELIB_DIR/BaseLib.dll" ] && echo READY']

    def kill(self, p):
        os.killpg(p.pid, 9)

    def test_build_stops_when_a_download_fails(self):
        p = subprocess.run(['bash', str(TOOLS / 'build.sh'), str(TOOLS.parent / 'sample')], env={**self.env, 'FAKE_FAIL': 'sts2.ritsulib'},
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertIn('没有开始编译', p.stderr)


class ScriptEncoding(unittest.TestCase):
    def test_powershell_scripts_have_a_bom(self):
        """没有 BOM 时，Windows PowerShell 5.1 按系统代码页读脚本，中文会吃掉后面的引号，整个脚本解析失败。"""
        for name in ('env.ps1', 'build.ps1'):
            self.assertTrue((TOOLS / name).read_bytes().startswith(b'\xef\xbb\xbf'), name)


POWERSHELL = os.environ.get('STS2_TEST_PWSH') or shutil.which('pwsh') or shutil.which('powershell')


@unittest.skipIf(not POWERSHELL, '没有 PowerShell')
class PowerShell(FetchCase, unittest.TestCase):
    def command(self):
        script = self.dir / 'run.ps1'
        script.write_text(IWR + f'''
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath '{self.dir}'
try {{ . '{TOOLS / "env.ps1"}' }} catch {{ [Console]::Error.WriteLine("$_"); exit 3 }}
foreach ($f in "$env:STS2_REF_DIR/sts2.dll", "$env:RITSULIB_DIR/STS2-RitsuLib.dll", "$env:BASELIB_DIR/BaseLib.dll") {{
	if (-not (Test-Path -LiteralPath $f) -or (Get-Item -LiteralPath $f).Length -eq 0) {{ exit 4 }}
}}
'READY'
''', encoding='utf-8-sig')  # 5.1 没有 BOM 会按系统代码页读
        return [POWERSHELL, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script)]

    def kill(self, p):
        p.kill()

    def test_relative_root_follows_the_current_location(self):
        code, out = self.finish(self.start(STS2_TOOLS_ROOT=self.root.name))
        self.assertEqual((code, out.count('READY')), (0, 1), out)
        self.assertReady()


if __name__ == '__main__':
    unittest.main()
