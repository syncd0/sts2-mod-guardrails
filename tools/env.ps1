# 在 Windows（也兼容 macOS / Linux 的 PowerShell 7）上不装游戏也能编译 STS2 模组的工具链。
# 与 tools/env.sh 行为一致、环境变量同名，两边的缓存目录可以互相复用。
# 用法：. tools/env.ps1   （注意前面的点和空格，必须 dot-source；缺什么下载什么，已有的直接复用；必需的东西没下载成功时抛异常）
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

param(
	[switch]$SkipRefLib,
	[string]$GameDataDir,
	[switch]$CheckOnly,
	[ValidateSet('All', 'RitsuLib', 'BaseLib', 'Harmony')][string]$ModFramework = 'All'
)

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
# 换成绝对路径：下面的 .NET 接口不认 PowerShell 的当前目录
$ToolsRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ToolsRoot)
$refVersion = Get-EnvOr 'STS2_REFLIB_VERSION' '0.115.0'
$ritsuVersion = Get-EnvOr 'RITSULIB_VERSION' '0.6.18'
$baseVersion = if (Test-Path Env:BASELIB_VERSION) { $env:BASELIB_VERSION } else { '3.4.10' }
if ($ModFramework -eq 'BaseLib' -and -not $baseVersion) {
	throw '选择 BaseLib 时 BASELIB_VERSION 不能为空'
}

# 预检、下载、缓存复用必须采用同一套依赖清单。
$packages = @()
$gameFiles = @('sts2.dll', '0Harmony.dll', 'GodotSharp.dll')
if (-not $GameDataDir -and -not $SkipRefLib) {
	$packages += @{
		Id = 'lamali.StS2.RefLib'; Version = $refVersion; Variable = 'STS2_REF_DIR'
		Required = @($gameFiles | ForEach-Object { "ref/net9.0/$_" })
	}
}
if ($ModFramework -in 'All', 'RitsuLib') {
	$packages += @{
		Id = 'STS2.RitsuLib'; Version = $ritsuVersion; Variable = 'RITSULIB_DIR'
		Required = @('lib/net9.0/STS2-RitsuLib.dll', 'lib/net9.0/STS2-RitsuLib.Runtime.dll', 'lib/net9.0/STS2-RitsuLib.Shared.dll')
	}
}
if ($baseVersion -and $ModFramework -in 'All', 'BaseLib') {
	$packages += @{
		Id = 'Alchyr.Sts2.BaseLib'; Version = $baseVersion; Variable = 'BASELIB_DIR'
		Required = @('lib/net9.0/BaseLib.dll')
	}
}
foreach ($package in $packages) {
	$package.Dir = Join-Path $ToolsRoot "pkgs/$($package.Id.ToLowerInvariant())_$($package.Version)"
}

# 下载都先落到各自的临时目录，检查齐全后再改名到位。几个进程同时跑、或者中途被杀，
# 别人看到的正式目录要么不存在，要么是完整的。同时跑时可能各下载一份，后到的直接用先到的。
$script:Sts2Failed = @()

# 目录里这些文件（或子目录）都在，文件不为空
function Sts2-Ready([string]$Dir, [string[]]$Files) {
	if (-not (Test-Path -LiteralPath $Dir -PathType Container)) { return $false }
	foreach ($f in $Files) {
		$item = Get-Item -LiteralPath (Join-Path $Dir $f) -ErrorAction SilentlyContinue
		if (-not $item) { return $false }
		if ($f -eq 'sdk') {
			if (-not $item.PSIsContainer) { return $false }
		} elseif ($item.PSIsContainer -or $item.Length -eq 0) { return $false }
	}
	return $true
}

# 建一个临时目录，顺便清掉一天前残留的
function Sts2-Tmp([string]$Parent) {
	New-Item -ItemType Directory -Force -Path $Parent | Out-Null
	Get-ChildItem -LiteralPath $Parent -Directory -Force -Filter '.tmp.*' |
		Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-1) } |
		ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
	$t = Join-Path $Parent ('.tmp.' + [guid]::NewGuid().ToString('N').Substring(0, 8))
	New-Item -ItemType Directory -Path $t | Out-Null
	return $t
}

# 解压到一个还不存在的目录。不用 Expand-Archive：5.1 可能加载到给新版 .NET 写的同名模块，调用时报参数个数不对。
function Sts2-Unzip([string]$Zip, [string]$Dir) {
	Add-Type -AssemblyName System.IO.Compression.FileSystem
	[IO.Compression.ZipFile]::ExtractToDirectory($Zip, $Dir)
}

# 把准备好的目录改名到位。别的进程抢先了就用它的。
function Sts2-Publish([string]$Tmp, [string]$From, [string]$Dir, [string[]]$Files) {
	if (-not (Sts2-Ready $From $Files)) { throw "包里缺少 $($Files -join '、')" }
	for ($i = 0; $i -lt 10; $i++) {
		if (Sts2-Ready $Dir $Files) { return }
		try {
			# 以前留下的半成品先挪开。Directory.Move 在目标已存在时抛异常，不会像 Move-Item 那样嵌进去。
			if (Test-Path -LiteralPath $Dir) { [IO.Directory]::Move($Dir, (Join-Path $Tmp "broken$i")) }
			[IO.Directory]::Move($From, $Dir)
			return
		} catch {
			Start-Sleep -Milliseconds 200   # 杀毒软件可能还占着刚解压的文件
		}
	}
	throw "没能把下载好的文件放到 $Dir"
}

# 选 dotnet：优先系统自带的 9.x SDK
$script:UseSystemDotnet = $false
$sysDotnet = Get-Command dotnet -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($sysDotnet) {
	$sdks = & $sysDotnet.Source --list-sdks 2>$null
	if ($sdks -match '^9\.') { $script:UseSystemDotnet = $true }
}
$DotnetRoot = Join-Path $ToolsRoot 'dotnet'
$DotnetExeName = $(if ($script:IsWin) { 'dotnet.exe' } else { 'dotnet' })

# 在任何下载、缓存清理、环境变量写入之前返回。只查询 SDK，不运行工程。
if ($CheckOnly) {
	$missing = @()
	if (-not $script:UseSystemDotnet) {
		$cached = Join-Path $DotnetRoot $DotnetExeName
		$sdks = @()
		if (Test-Path -LiteralPath $cached -PathType Leaf) {
			try { $sdks = & $cached --list-sdks 2>$null } catch { $sdks = @() }
		}
	}
	if ($sdks -match '^9\.') {
		Write-Output '[OK] .NET 9 SDK'
	} else {
		$missing += '.NET 9 SDK'
	}
	if ($GameDataDir) {
		$packages += @{ Id = '本机游戏'; Version = ''; Dir = $GameDataDir; Required = $gameFiles }
	}
	foreach ($package in $packages) {
		$label = "$($package.Id) $($package.Version)".Trim()
		$absent = @($package.Required | Where-Object { -not (Sts2-Ready $package.Dir @($_)) })
		if ($absent.Count) {
			$missing += "$label / $($absent -join '、')"
		} else {
			Write-Output "[OK] $label ($($package.Required -join ', '))"
		}
	}
	if ($missing.Count) {
		throw "缺失或不完整：$($missing -join '；')。请核对本机游戏目录，或去掉 -CheckOnly 以下载 SDK 和依赖包。"
	}
	return
}

$env:STS2_TOOLS_ROOT = $ToolsRoot
$env:STS2_REFLIB_VERSION = $refVersion
$env:RITSULIB_VERSION = $ritsuVersion
$env:BASELIB_VERSION = $baseVersion
$env:DOTNET_CHANNEL = Get-EnvOr 'DOTNET_CHANNEL' '9.0'

# 老版 Windows PowerShell 默认可能不启用 TLS 1.2，下载前补上；关掉进度条（5.1 下载大文件会慢十倍）
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
$ProgressPreference = 'SilentlyContinue'

$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:DOTNET_NOLOGO = '1'
$env:DOTNET_CLI_UI_LANGUAGE = 'en'
$env:DOTNET_CLI_HOME = Join-Path $ToolsRoot 'dotnethome'
$env:NUGET_PACKAGES = Join-Path $ToolsRoot 'nuget'

if (-not $script:UseSystemDotnet) {
	$sdkFiles = @($DotnetExeName, 'sdk')
	if (-not (Sts2-Ready $DotnetRoot $sdkFiles)) {
		$tmp = $null
		try {
			$tmp = Sts2-Tmp $ToolsRoot
			$new = Join-Path $tmp 'sdk-new'
			if ($script:IsWin) {
				$inst = Join-Path $tmp 'dotnet-install.ps1'
				Invoke-WebRequest -UseBasicParsing -Uri 'https://dot.net/v1/dotnet-install.ps1' -OutFile $inst
				& $inst -Channel $env:DOTNET_CHANNEL -InstallDir $new -NoPath | Out-Null
			} else {
				$inst = Join-Path $tmp 'dotnet-install.sh'
				Invoke-WebRequest -UseBasicParsing -Uri 'https://dot.net/v1/dotnet-install.sh' -OutFile $inst
				& bash $inst --channel $env:DOTNET_CHANNEL --install-dir $new --no-path | Out-Null
				if ($LASTEXITCODE -ne 0) { throw "dotnet-install.sh 退出码 $LASTEXITCODE" }
			}
			Sts2-Publish $tmp $new $DotnetRoot $sdkFiles
		} catch {
			[Console]::Error.WriteLine("env.ps1: .NET SDK 下载失败：$_")
			$script:Sts2Failed += '.NET SDK'
		} finally {
			if ($tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
		}
	}
	$env:DOTNET_ROOT = $DotnetRoot
	$env:PATH = $DotnetRoot + $script:PathSep + $env:PATH
}

# 下载并解开一个 NuGet 包到 $STS2_TOOLS_ROOT\pkgs\<小写id>_<version>（与 env.sh 同名）。
# 必需文件用来确认包是对的，也用来识别旧版脚本留下的半成品。
function Sts2-FetchPkg([string]$Id, [string]$Version, [string]$Dir, [string[]]$Required) {
	$lid = $Id.ToLowerInvariant()
	if (Sts2-Ready $Dir $Required) { return }
	$tmp = $null
	try {
		$tmp = Sts2-Tmp (Join-Path $ToolsRoot 'pkgs')
		$zip = Join-Path $tmp 'pkg.zip'
		Invoke-WebRequest -UseBasicParsing -Uri "https://api.nuget.org/v3-flatcontainer/$lid/$Version/$lid.$Version.nupkg" -OutFile $zip
		$out = Join-Path $tmp 'out'
		Sts2-Unzip $zip $out
		Sts2-Publish $tmp $out $Dir $Required
	} catch {
		[Console]::Error.WriteLine("env.ps1: 下载 $Id $Version 失败：$_")
		$script:Sts2Failed += "$Id $Version"
	} finally {
		if ($tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
	}
}

# 默认保持两套框架。显式选择时不下载无关依赖，也不沿用上一次构建的路径。
$env:STS2_REF_DIR = $null
$env:RITSULIB_DIR = $null
$env:BASELIB_DIR = $null
foreach ($package in $packages) {
	Sts2-FetchPkg $package.Id $package.Version $package.Dir $package.Required
	$folder = Split-Path -Parent (Join-Path $package.Dir $package.Required[0])
	Set-Item -LiteralPath "Env:$($package.Variable)" -Value $folder
}

# 可选：下载 GitHub 源码 zip 包作只读参考。用法：Sts2-FetchSrc <目录名> <zip 地址>。失败只提示，不影响编译。
function Sts2-FetchSrc([string]$Name, [string]$Url) {
	$d = Join-Path $ToolsRoot "src/$Name"
	if (Sts2-Ready $d @('README.md')) { return $true }
	$tmp = $null
	try {
		$tmp = Sts2-Tmp (Join-Path $ToolsRoot 'src')
		$zip = Join-Path $tmp 'src.zip'
		Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $zip
		$out = Join-Path $tmp 'out'
		Sts2-Unzip $zip $out
		# GitHub 的包外层多一层目录，等价于 tar --strip-components=1
		$inner = Get-ChildItem -LiteralPath $out | Select-Object -First 1
		Sts2-Publish $tmp $inner.FullName $d @('README.md')
		return $true
	} catch {
		[Console]::Error.WriteLine("env.ps1: 下载源码 $Name 失败：$_")
		return $false
	} finally {
		if ($tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
	}
}

if ($env:STS2_FETCH_SOURCES -eq '1') {
	# RitsuLib 源码：带注释和中英文指南，查 API 用法最快。
	if ($env:RITSULIB_DIR -and (Sts2-FetchSrc "STS2-RitsuLib_v$($env:RITSULIB_VERSION)" "https://github.com/BAKAOLC/STS2-RitsuLib/archive/refs/tags/v$($env:RITSULIB_VERSION).zip")) {
		$env:RITSULIB_SRC_DIR = Join-Path $ToolsRoot "src/STS2-RitsuLib_v$($env:RITSULIB_VERSION)"
	}
	# BaseLib 源码：Wiki 之外查 API 行为最直接的地方。
	if ($env:BASELIB_DIR) {
		if (Sts2-FetchSrc "BaseLib-StS2_v$($env:BASELIB_VERSION)" "https://github.com/Alchyr/BaseLib-StS2/archive/refs/tags/v$($env:BASELIB_VERSION).zip") {
			$env:BASELIB_SRC_DIR = Join-Path $ToolsRoot "src/BaseLib-StS2_v$($env:BASELIB_VERSION)"
		}
	}
	# sts2-sim：社区照原版移植的单人模拟器。只读旁证：联机、动作队列、存档细节查不到，
	# 不能单凭它改与游戏行为相关的代码，仍以实机结果为准。
	if (Sts2-FetchSrc "sts2-sim_v$($env:STS2_REFLIB_VERSION).0" "https://github.com/iRyougi/sts2-sim/archive/refs/tags/v$($env:STS2_REFLIB_VERSION).0.zip") {
		$env:STS2_SIM_DIR = Join-Path $ToolsRoot "src/sts2-sim_v$($env:STS2_REFLIB_VERSION).0"
	}
}

if ($script:Sts2Failed.Count -gt 0) {
	throw "env.ps1: 没有下载齐：$($script:Sts2Failed -join '、')（检查网络后重试）"
}
