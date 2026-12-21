# 不装游戏，用引用程序集编译 STS2 模组（Windows PowerShell 5.1 / PowerShell 7 通用）。只输出错误、警告和最终结果。
#
# 用法：tools/build.ps1 <工程目录或 .csproj> [-CheckOnly] [-Sts2Dir <游戏安装目录>] [-Framework All|RitsuLib|BaseLib|Harmony] [额外的 dotnet build 参数...]
#
# 注意：形如 -p:Foo=1 的额外参数会被 PowerShell 当成自己的参数名（报 ambiguous），请加引号 '-p:Foo=1'，或写在 -- 之后。
#
# 工程要求：游戏程序集的 HintPath 写成 $(Sts2DataDir)/sts2.dll 这种形式（见 sample/Sample.csproj）。
# 本脚本把 Sts2DataDir 指向引用程序集，RitsuLibDir / BaseLibDir 指向 NuGet 包里的 RitsuLib / BaseLib。
# 多个代理同时编译时，各自设 BUILD_SLOT=<名字>，输出到独立目录，互不抢占 obj/bin。
#
# 机器上装了游戏时：传 -Sts2Dir <游戏安装目录>（或设环境变量 STS2_GAME_DIR），
# 且 <目录>\data_sts2_windows_x86_64\sts2.dll 存在，就改用游戏自带的托管程序集作 Sts2DataDir。
# 显式指定的路径无效会停止编译；不传路径时也支持 STS2_GAME_DATA_DIR 直接指定程序集目录。
param(
	[Parameter(Mandatory = $true, Position = 0)][string]$Target,
	[string]$Sts2Dir,
	[switch]$CheckOnly,
	[ValidateSet('All', 'RitsuLib', 'BaseLib', 'Harmony')][string]$Framework = 'All',
	[Parameter(ValueFromRemainingArguments = $true)][string[]]$Extra
)
$ErrorActionPreference = 'Stop'

# 输入无效时不要先下载 SDK 和依赖，也不要任意挑中另一个工程。
$proj = $Target
if (Test-Path -LiteralPath $Target -PathType Container) {
	$projects = @(Get-ChildItem -LiteralPath $Target -Filter '*.csproj' -File)
	if ($projects.Count -ne 1) {
		[Console]::Error.WriteLine("build.ps1: $Target 下有 $($projects.Count) 个 .csproj，请指定一个工程文件")
		exit 2
	}
	$proj = $projects[0].FullName
}
if ([IO.Path]::GetExtension($proj) -ne '.csproj' -or -not (Test-Path -LiteralPath $proj -PathType Leaf)) {
	[Console]::Error.WriteLine("找不到 .csproj：$Target")
	exit 2
}
$proj = (Get-Item -LiteralPath $proj).FullName

# MSBuild 按工程文件所在目录解析相对 HintPath，先按调用者的位置转为绝对路径。
$explicitDir = $PSBoundParameters.ContainsKey('Sts2Dir')
$dataDir = $null
if ($explicitDir -or $env:STS2_GAME_DIR) {
	if (-not $explicitDir) { $Sts2Dir = $env:STS2_GAME_DIR }
	if ($Sts2Dir) { $dataDir = [IO.Path]::Combine($Sts2Dir, 'data_sts2_windows_x86_64') }
} elseif ($env:STS2_GAME_DATA_DIR) {
	$dataDir = $env:STS2_GAME_DATA_DIR
}
if ($dataDir -or $explicitDir) {
	$dll = $null
	if ($dataDir) {
		$dll = Get-Item -LiteralPath ([IO.Path]::Combine($dataDir, 'sts2.dll')) -ErrorAction SilentlyContinue
	}
	if ($dll -and -not $dll.PSIsContainer -and $dll.Length -gt 0) {
		$dataDir = $dll.DirectoryName
	} elseif ($explicitDir) {
		[Console]::Error.WriteLine("build.ps1: -Sts2Dir 未找到有效的 sts2.dll：$dataDir")
		exit 2
	} else {
		[Console]::Error.WriteLine("build.ps1: 在 $dataDir 下没找到有效的 sts2.dll，改用引用程序集")
		$dataDir = $null
	}
}

try {
	if ($CheckOnly) {
		Write-Output "[OK] $([IO.Path]::GetFileName($proj)) / $Framework"
		& (Join-Path $PSScriptRoot 'env.ps1') -CheckOnly -GameDataDir $dataDir -ModFramework $Framework
		exit 0
	}
	. (Join-Path $PSScriptRoot 'env.ps1') -GameDataDir $dataDir -ModFramework $Framework
} catch {
	[Console]::Error.WriteLine("$_")
	if (-not $CheckOnly) { [Console]::Error.WriteLine('build.ps1: 依赖没有下载齐，没有开始编译') }
	exit 3
}
if (-not $dataDir) { $dataDir = $env:STS2_REF_DIR }

$dnArgs = @('build', $proj, '-c', 'Release', '-nologo',
	"-p:Sts2DataDir=$dataDir", "-p:RitsuLibDir=$($env:RITSULIB_DIR)", "-p:BaseLibDir=$($env:BASELIB_DIR)")
if ($env:BUILD_SLOT) {
	$dnArgs += @('--artifacts-path', (Join-Path $env:STS2_TOOLS_ROOT "artifacts/$($env:BUILD_SLOT)"))
}
if ($Extra) { $dnArgs += $Extra }

$dotnet = Get-Command dotnet -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $dotnet) {
	[Console]::Error.WriteLine('build.ps1: 找不到 dotnet，请安装 .NET 9 SDK 或检查工具缓存')
	exit 3
}
# dotnet 的 stderr 合并进输出；Stop 模式下原生命令的 stderr 会被当成异常，所以临时放宽
$ErrorActionPreference = 'Continue'
$lines = @(& $dotnet.Source @dnArgs 2>&1 | ForEach-Object { "$_" })
$rc = $LASTEXITCODE
$ErrorActionPreference = 'Stop'

$root = (Split-Path -Parent $proj).TrimEnd('\', '/')
$rootPrefix = [regex]::Escape($root) + '[\\/]'
# SDK 选择和命令行解析失败可能只有 stderr，不能把失败原因过滤掉。
if ($rc -ne 0 -and -not ($lines -match 'error ')) {
	$lines | Select-Object -Last 30
	exit $rc
}
$lines | Where-Object { $_ -match 'error |warning ' } |
	ForEach-Object { $_ -replace $rootPrefix, '' } |
	Sort-Object -Unique | Select-Object -First 100 | ForEach-Object { Write-Output $_ }
$lines | Where-Object { $_ -match 'Warning\(s\)|Error\(s\)|Build succeeded|Build FAILED' } | ForEach-Object { Write-Output $_ }
exit $rc
