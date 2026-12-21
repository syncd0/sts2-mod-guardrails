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
COMPANIONS = {
    'lamali.sts2.reflib': ['0Harmony.dll', 'GodotSharp.dll'],
    'sts2.ritsulib': ['STS2-RitsuLib.Runtime.dll', 'STS2-RitsuLib.Shared.dll'],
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


class FakeDownloads:
    """生成离线测试包和独立缓存。"""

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
                for sibling in COMPANIONS.get(pkg, []):
                    z.writestr(Path(dll).with_name(sibling).as_posix(), 'new')
        for name in ('dotnet', 'dotnet.exe'):  # 假 SDK，不触发 SDK 下载
            exe = self.root / 'dotnet' / name
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_text('#!/bin/sh\n')
            exe.chmod(0o755)
        (self.root / 'dotnet' / 'sdk' / '9.0.100').mkdir(parents=True)
        self.env = {**os.environ, 'STS2_TOOLS_ROOT': str(self.root), 'FAKE_NUGET': str(self.nuget), 'FAKE_DELAY': '0',
                    'FAKE_FAIL': '', 'STS2_REFLIB_VERSION': '1', 'RITSULIB_VERSION': '1', 'BASELIB_VERSION': '1',
                    'STS2_FETCH_SOURCES': '0'}


class FetchCase(FakeDownloads):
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
            for sibling in COMPANIONS.get(pkg, []):
                self.assertEqual(self.dll(pkg).with_name(sibling).read_text(), 'new')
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

    def test_missing_or_empty_companion_triggers_repair(self):
        code, out = self.finish(self.start())
        self.assertEqual(code, 0, out)
        self.dll('lamali.sts2.reflib').with_name('0Harmony.dll').unlink()
        self.dll('sts2.ritsulib').with_name('STS2-RitsuLib.Shared.dll').write_bytes(b'')
        code, out = self.finish(self.start(FAKE_FAIL='alchyr.sts2.baselib'))
        self.assertEqual(code, 0, out)
        self.assertReady()

    def test_primary_dll_alone_is_not_a_complete_download(self):
        with zipfile.ZipFile(self.nuget / 'sts2.ritsulib.zip', 'w') as z:
            z.writestr(PACKAGES['sts2.ritsulib'], 'new')
        code, out = self.finish(self.start())
        self.assertNotEqual(code, 0, out)
        self.assertFalse(self.dll('sts2.ritsulib').exists())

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
Set-Location -LiteralPath $PSScriptRoot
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
        self.root = self.root.rename(self.dir / '工具 缓存')
        code, out = self.finish(self.start(STS2_TOOLS_ROOT=self.root.name))
        self.assertEqual((code, out.count('READY')), (0, 1), out)
        self.assertReady()


@unittest.skipIf(not POWERSHELL or not shutil.which('dotnet'), '需要 PowerShell 和 .NET SDK')
class PowerShellBuild(FakeDownloads, unittest.TestCase):
    """真实运行 build.ps1 和 MSBuild，下载替身只读本地 ZIP，无需游戏和网络。"""

    def setUp(self):
        if not any(s.startswith(b'9.') for s in subprocess.check_output(['dotnet', '--list-sdks']).splitlines()):
            self.skipTest('需要 .NET 9 SDK')
        super().setUp()
        for key in ('STS2_GAME_DIR', 'STS2_GAME_DATA_DIR', 'BUILD_SLOT'):
            self.env.pop(key, None)
        self.env['BUILD_SCRIPT'] = str(TOOLS / 'build.ps1')
        self.env['STS2_TOOLS_ROOT'] = str(self.dir / '工具 缓存')
        self.project = self.dir / '模组 Project'
        self.project.mkdir()
        self.data = self.dir / '本地 Game' / 'data_sts2_windows_x86_64'
        self.data.mkdir(parents=True)
        for filename in ('sts2.dll', 'GodotSharp.dll', '0Harmony.dll'):
            (self.data / filename).write_bytes(b'game')
        (self.project / 'Test.csproj').write_text('''<Project DefaultTargets="Build">
  <Target Name="Restore" />
  <Target Name="Build">
    <WriteLinesToFile File="received.txt" Overwrite="true"
      Lines="data=$(Sts2DataDir);ritsu=$(RitsuLibDir);base=$(BaseLibDir);extra=$(Probe)" />
  </Target>
</Project>''', encoding='utf-8')

    def build(self, args, expected=0, check_only=False, **env):
        if check_only:
            args += ' -CheckOnly'
        script = self.dir / 'build-test.ps1'
        script.write_text(IWR + '''
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& $env:BUILD_SCRIPT ''' + args + '''
exit $LASTEXITCODE
''', encoding='utf-8-sig')
        result = subprocess.run([POWERSHELL, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                 '-File', str(script)], env={**self.env, **env}, timeout=60,
                                capture_output=True, text=True, encoding='utf-8', errors='replace')
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        if check_only:
            self.assertFalse((self.project / 'received.txt').exists())
            return result.stdout + result.stderr
        if expected == 0:
            lines = (self.project / 'received.txt').read_text(encoding='utf-8-sig').splitlines()
            return dict(line.split('=', 1) for line in lines)

    def assertNoDownloads(self):
        self.assertFalse(list(self.nuget.glob('count*')))

    def assertLocalData(self, value):
        # Windows 的 TEMP 可能含 8.3 短名，Get-Item 会把它展开为长名。
        path = Path(value)
        self.assertTrue(path.is_absolute(), value)
        self.assertTrue(path.samefile(self.data), (path, self.data))

    def test_local_harmony_uses_absolute_path_and_no_packages(self):
        props = self.build("'模组 Project' -Sts2Dir '本地 Game' -Framework Harmony '-p:Probe=ok'",
                           STS2_GAME_DIR='missing', RITSULIB_DIR='stale', BASELIB_DIR='stale')
        self.assertLocalData(props['data'])
        self.assertEqual((props['ritsu'], props['base'], props['extra']), ('', '', 'ok'))
        self.assertNoDownloads()

    def test_data_directory_skips_reflib_and_unused_framework(self):
        props = self.build("'模组 Project/Test.csproj' -Framework BaseLib", STS2_GAME_DATA_DIR=str(self.data),
                           FAKE_FAIL='lamali.sts2.reflib')
        self.assertLocalData(props['data'])
        self.assertEqual(props['ritsu'], '')
        self.assertTrue((Path(props['base']) / 'BaseLib.dll').is_file())

    def test_ritsulib_build_does_not_require_baselib(self):
        props = self.build("'模组 Project' -Framework RitsuLib", FAKE_FAIL='alchyr.sts2.baselib')
        self.assertEqual(props['base'], '')
        self.assertTrue((Path(props['data']) / 'sts2.dll').is_file())
        self.assertTrue((Path(props['ritsu']) / 'STS2-RitsuLib.dll').is_file())

    def test_invalid_explicit_game_and_ambiguous_project_stop_before_download(self):
        self.build("'模组 Project' -Sts2Dir '不存在'", expected=2)
        (self.project / 'Other.csproj').touch()
        self.build("'模组 Project'", expected=2)
        self.build("'missing.csproj'", expected=2)
        self.assertNoDownloads()

    def test_required_download_failure_stops_before_msbuild(self):
        self.build("'模组 Project' -Framework RitsuLib", expected=3, FAKE_FAIL='sts2.ritsulib')
        self.assertFalse((self.project / 'received.txt').exists())

    def test_check_only_reports_all_missing_files_without_creating_cache(self):
        out = self.build("'模组 Project' -Framework RitsuLib", expected=3, check_only=True, STS2_FETCH_SOURCES='1')
        for name in ('0Harmony.dll', 'GodotSharp.dll', 'STS2-RitsuLib.Runtime.dll', 'STS2-RitsuLib.Shared.dll'):
            self.assertIn(name, out)
        self.assertNotIn('BaseLib.dll', out)
        self.assertNoDownloads()
        self.assertFalse(Path(self.env['STS2_TOOLS_ROOT']).exists())

    def test_check_only_local_harmony_needs_no_nuget_packages(self):
        out = self.build("'模组 Project' -Sts2Dir '本地 Game' -Framework Harmony", check_only=True)
        self.assertIn('sts2.dll', out)
        self.assertNoDownloads()

    def test_check_only_never_repairs_or_replaces_local_game_files(self):
        (self.data / '0Harmony.dll').unlink()
        out = self.build("'模组 Project' -Sts2Dir '本地 Game' -Framework Harmony", expected=3, check_only=True)
        self.assertIn('0Harmony.dll', out)
        self.assertFalse((self.data / '0Harmony.dll').exists())
        self.assertNoDownloads()

    def test_check_only_detects_broken_warm_cache_without_repairing_it(self):
        args = "'模组 Project' -Framework RitsuLib"
        props = self.build(args)
        (self.project / 'received.txt').unlink()
        before = {p: p.read_bytes() for p in self.nuget.glob('count*')}
        self.build(args, check_only=True)
        dep = Path(props['ritsu']) / 'STS2-RitsuLib.Runtime.dll'
        dep.unlink()
        out = self.build(args, expected=3, check_only=True)
        self.assertIn(dep.name, out)
        self.assertFalse(dep.exists())
        self.assertEqual(before, {p: p.read_bytes() for p in self.nuget.glob('count*')})


if __name__ == '__main__':
    unittest.main()
