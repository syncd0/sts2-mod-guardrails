# 在 Windows（也兼容 macOS / Linux 的 PowerShell 7）上不装游戏也能编译 STS2 模组的工具链。
# 与 tools/env.sh 行为一致、环境变量同名，两边的缓存目录可以互相复用。
# 用法：. tools/env.ps1   （注意前面的点和空格，必须 dot-source；缺什么下载什么，已有的直接复用）
# 兼容 Windows PowerShell 5.1 与 PowerShell 7，所以不用 ??、三元运算符、&&。
#
# 放在哪里：Windows 默认 $env:LOCALAPPDATA\sts2-mod-tools，其他系统 ~/.cache/sts2-mod-tools，可用 STS2_TOOLS_ROOT 改。
# 版本：STS2_REFLIB_VERSION / RITSULIB_VERSION / BASELIB_VERSION（设成空串跳过 BaseLib）/ DOTNET_CHANNEL 都能用环境变量覆盖。
# 其他开关：BUILD_SLOT（见 build.ps1）、STS2_FETCH_SOURCES=1（下载只读参考源码）。
#
# .NET SDK 的选择顺序：
#   1) PATH 里已有系统 dotnet 且带 9.x SDK（Windows 开发者通常装过 Visual Studio / .NET SDK）→ 直接用它，不再下载；
#   2) $STS2_TOOLS_ROOT\dotnet 里已有 → 用它；
#   3) 都没有 → 用 dotnet-install.ps1 下载到 $STS2_TOOLS_ROOT\dotnet。
#
# 引用程序集（lamali.StS2.RefLib）只有类型签名、没有方法体：能编译，但不能拿来推断游戏行为。

$script:IsWin = ($env:OS -eq 'Windows_NT')
$script:PathSep = [System.IO.Path]::PathSeparator

function Get-EnvOr([string]$name, [string]$default) {
	$v = [Environment]::GetEnvironmentVariable($name)
	if ($null -eq $v -or $v -eq '') { return $default }
	return $v
}

if ($env:STS2_TOOLS_ROOT) {
	$ToolsRoot = $env:STS2_TOOLS_ROOT
} elseif ($script:IsWin) {
	$ToolsRoot = Join-Path $env:LOCALAPPDATA 'sts2-mod-tools'
} else {
	$ToolsRoot = Join-Path $HOME '.cache/sts2-mod-tools'
}
$env:STS2_TOOLS_ROOT = $ToolsRoot
$env:STS2_REFLIB_VERSION = Get-EnvOr 'STS2_REFLIB_VERSION' '0.115.0'
$env:RITSULIB_VERSION = Get-EnvOr 'RITSULIB_VERSION' '0.6.18'
# BASELIB_VERSION：未设置 → 默认版本；显式设成空串 → 跳过 BaseLib（注：env.sh 用 :- ，空串也回落默认，这里按文档约定让空串真正跳过）
if (-not (Test-Path Env:BASELIB_VERSION)) { $env:BASELIB_VERSION = '3.4.10' }
$env:DOTNET_CHANNEL = Get-EnvOr 'DOTNET_CHANNEL' '9.0'

# 老版 Windows PowerShell 默认可能不启用 TLS 1.2，下载前补上；关掉进度条（5.1 下载大文件会慢十倍）
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
$ProgressPreference = 'SilentlyContinue'

$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_NOLOGO = '1'
$env:DOTNET_CLI_UI_LANGUAGE = 'en'
$env:DOTNET_CLI_HOME = Join-Path $ToolsRoot 'dotnethome'
$env:NUGET_PACKAGES = Join-Path $ToolsRoot 'nuget'

# 选 dotnet：优先系统自带的 9.x SDK
$script:UseSystemDotnet = $false
$sysDotnet = Get-Command dotnet -ErrorAction SilentlyContinue
if ($sysDotnet) {
	$sdks = & $sysDotnet.Source --list-sdks 2>$null
	if ($sdks -match '^9\.') { $script:UseSystemDotnet = $true }
}
$DotnetRoot = Join-Path $ToolsRoot 'dotnet'
$DotnetExe = Join-Path $DotnetRoot $(if ($script:IsWin) { 'dotnet.exe' } else { 'dotnet' })

if (-not $script:UseSystemDotnet) {
	if (-not (Test-Path -LiteralPath $DotnetExe)) {
		try {
			$tmp = Join-Path $ToolsRoot 'tmp'
			New-Item -ItemType Directory -Force -Path $tmp | Out-Null
			if ($script:IsWin) {
				$inst = Join-Path $tmp 'dotnet-install.ps1'
				Invoke-WebRequest -UseBasicParsing -Uri 'https://dot.net/v1/dotnet-install.ps1' -OutFile $inst
				& $inst -Channel $env:DOTNET_CHANNEL -InstallDir $DotnetRoot -NoPath | Out-Null
			} else {
				$inst = Join-Path $tmp 'dotnet-install.sh'
				Invoke-WebRequest -UseBasicParsing -Uri 'https://dot.net/v1/dotnet-install.sh' -OutFile $inst
				& bash $inst --channel $env:DOTNET_CHANNEL --install-dir $DotnetRoot --no-path | Out-Null
			}
		} catch {
			[Console]::Error.WriteLine('env.ps1: .NET SDK 下载失败')
		}
	}
	$env:DOTNET_ROOT = $DotnetRoot
	$env:PATH = $DotnetRoot + $script:PathSep + $env:PATH
}

# 下载并解开一个 NuGet 包到 $STS2_TOOLS_ROOT\pkgs\<小写id>_<version>（与 env.sh 同名）。失败时删掉半成品，下次重试。
function Sts2-FetchPkg([string]$Id, [string]$Version) {
	$lid = $Id.ToLowerInvariant()
	$d = Join-Path $ToolsRoot "pkgs/${lid}_$Version"
	if (Test-Path -LiteralPath $d) { return $true }
	$nupkg = "$d.nupkg"
	$zip = "$d.zip"   # 5.1 的 Expand-Archive 只认 .zip 扩展名，所以复制一份
	try {
		New-Item -ItemType Directory -Force -Path $d | Out-Null
		Invoke-WebRequest -UseBasicParsing -Uri "https://api.nuget.org/v3-flatcontainer/$lid/$Version/$lid.$Version.nupkg" -OutFile $nupkg
		Copy-Item -LiteralPath $nupkg -Destination $zip -Force
		Expand-Archive -LiteralPath $zip -DestinationPath $d -Force
		return $true
	} catch {
		Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue
		[Console]::Error.WriteLine("env.ps1: 下载 $Id $Version 失败")
		return $false
	} finally {
		Remove-Item -LiteralPath $nupkg, $zip -Force -ErrorAction SilentlyContinue
	}
}

[void](Sts2-FetchPkg 'lamali.StS2.RefLib' $env:STS2_REFLIB_VERSION)
[void](Sts2-FetchPkg 'STS2.RitsuLib' $env:RITSULIB_VERSION)
$env:STS2_REF_DIR = Join-Path $ToolsRoot "pkgs/lamali.sts2.reflib_$($env:STS2_REFLIB_VERSION)/ref/net9.0"
$env:RITSULIB_DIR = Join-Path $ToolsRoot "pkgs/sts2.ritsulib_$($env:RITSULIB_VERSION)/lib/net9.0"
# BaseLib（Alchyr.Sts2.BaseLib）：只在编译 BaseLib 模组时需要，设 BASELIB_VERSION= 可跳过。
$env:BASELIB_DIR = ''
if ($env:BASELIB_VERSION) {
	[void](Sts2-FetchPkg 'Alchyr.Sts2.BaseLib' $env:BASELIB_VERSION)
	$env:BASELIB_DIR = Join-Path $ToolsRoot "pkgs/alchyr.sts2.baselib_$($env:BASELIB_VERSION)/lib/net9.0"
}

# 可选：下载 GitHub 源码 zip 包作只读参考。用法：Sts2-FetchSrc <目录名> <zip 地址>
function Sts2-FetchSrc([string]$Name, [string]$Url) {
	$d = Join-Path $ToolsRoot "src/$Name"
	if (Test-Path -LiteralPath $d) { return $true }
	$zip = "$d.zip"
	$tmpx = "$d.extract"
	try {
		New-Item -ItemType Directory -Force -Path $tmpx | Out-Null
		Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $zip
		Expand-Archive -LiteralPath $zip -DestinationPath $tmpx -Force
		# GitHub 的包外层多一层目录，等价于 tar --strip-components=1
		$inner = Get-ChildItem -LiteralPath $tmpx | Select-Object -First 1
		Move-Item -LiteralPath $inner.FullName -Destination $d
		return $true
	} catch {
		Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue
		[Console]::Error.WriteLine("env.ps1: 下载源码 $Name 失败")
		return $false
	} finally {
		Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
		Remove-Item -LiteralPath $tmpx -Recurse -Force -ErrorAction SilentlyContinue
	}
}

if ($env:STS2_FETCH_SOURCES -eq '1') {
	# RitsuLib 源码：带注释和中英文指南，查 API 用法最快。
	[void](Sts2-FetchSrc "STS2-RitsuLib_v$($env:RITSULIB_VERSION)" "https://github.com/BAKAOLC/STS2-RitsuLib/archive/refs/tags/v$($env:RITSULIB_VERSION).zip")
	$env:RITSULIB_SRC_DIR = Join-Path $ToolsRoot "src/STS2-RitsuLib_v$($env:RITSULIB_VERSION)"
	# BaseLib 源码：Wiki 之外查 API 行为最直接的地方。
	if ($env:BASELIB_VERSION) {
		if (Sts2-FetchSrc "BaseLib-StS2_v$($env:BASELIB_VERSION)" "https://github.com/Alchyr/BaseLib-StS2/archive/refs/tags/v$($env:BASELIB_VERSION).zip") {
			$env:BASELIB_SRC_DIR = Join-Path $ToolsRoot "src/BaseLib-StS2_v$($env:BASELIB_VERSION)"
		}
	}
	# sts2-sim：社区照原版移植的单人模拟器。只读旁证：联机、动作队列、存档细节查不到，
	# 不能单凭它改与游戏行为相关的代码，仍以实机结果为准。
	[void](Sts2-FetchSrc "sts2-sim_v$($env:STS2_REFLIB_VERSION).0" "https://github.com/iRyougi/sts2-sim/archive/refs/tags/v$($env:STS2_REFLIB_VERSION).0.zip")
	$env:STS2_SIM_DIR = Join-Path $ToolsRoot "src/sts2-sim_v$($env:STS2_REFLIB_VERSION).0"
}
