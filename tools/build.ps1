# 不装游戏，用引用程序集编译 STS2 模组（Windows PowerShell 5.1 / PowerShell 7 通用）。只输出错误、警告和最终结果。
#
# 用法：tools/build.ps1 <工程目录或 .csproj> [-Sts2Dir <游戏安装目录>] [额外的 dotnet build 参数...]
#
# 注意：形如 -p:Foo=1 的额外参数会被 PowerShell 当成自己的参数名（报 ambiguous），请加引号 '-p:Foo=1'，或写在 -- 之后。
#
# 工程要求：游戏程序集的 HintPath 写成 $(Sts2DataDir)/sts2.dll 这种形式（见 sample/Sample.csproj）。
# 本脚本把 Sts2DataDir 指向引用程序集，RitsuLibDir / BaseLibDir 指向 NuGet 包里的 RitsuLib / BaseLib。
# 多个代理同时编译时，各自设 BUILD_SLOT=<名字>，输出到独立目录，互不抢占 obj/bin。
#
# 机器上装了游戏时：传 -Sts2Dir <游戏安装目录>（或设环境变量 STS2_GAME_DIR），
# 且 <目录>\data_sts2_windows_x86_64\sts2.dll 存在，就改用游戏自带的托管程序集作 Sts2DataDir。
# 真实游戏程序集与玩家运行的版本完全一致；引用程序集只给没有游戏的机器用。
param(
	[Parameter(Mandatory = $true, Position = 0)][string]$Target,
	[string]$Sts2Dir,
	[Parameter(ValueFromRemainingArguments = $true)][string[]]$Extra
)
$ErrorActionPreference = 'Stop'
try {
	. (Join-Path $PSScriptRoot 'env.ps1')
} catch {
	[Console]::Error.WriteLine("$_")
	[Console]::Error.WriteLine('build.ps1: 依赖没有下载齐，没有开始编译')
	exit 3
}

if (Test-Path -LiteralPath $Target -PathType Container) {
	$projFile = Get-ChildItem -LiteralPath $Target -Filter '*.csproj' -File | Select-Object -First 1
	$proj = $null
	if ($projFile) { $proj = $projFile.FullName }
} else {
	$proj = $Target
}
if (-not $proj -or -not (Test-Path -LiteralPath $proj -PathType Leaf)) {
	[Console]::Error.WriteLine("找不到 .csproj：$Target")
	exit 2
}
$proj = (Resolve-Path -LiteralPath $proj).Path

# 选 Sts2DataDir：优先真实游戏的托管程序集，其次引用程序集
$dataDir = $env:STS2_REF_DIR
if (-not $Sts2Dir) { $Sts2Dir = $env:STS2_GAME_DIR }
if ($Sts2Dir) {
	$gameData = Join-Path $Sts2Dir 'data_sts2_windows_x86_64'
	if (Test-Path -LiteralPath (Join-Path $gameData 'sts2.dll')) {
		$dataDir = $gameData
	} else {
		[Console]::Error.WriteLine("build.ps1: 在 $Sts2Dir 下没找到 data_sts2_windows_x86_64\sts2.dll，改用引用程序集")
	}
}

$dnArgs = @('build', $proj, '-c', 'Release', '-nologo',
	"-p:Sts2DataDir=$dataDir", "-p:RitsuLibDir=$($env:RITSULIB_DIR)", "-p:BaseLibDir=$($env:BASELIB_DIR)")
if ($env:BUILD_SLOT) {
	$dnArgs += @('--artifacts-path', (Join-Path $env:STS2_TOOLS_ROOT "artifacts/$($env:BUILD_SLOT)"))
}
if ($Extra) { $dnArgs += $Extra }

# dotnet 的 stderr 合并进输出；Stop 模式下原生命令的 stderr 会被当成异常，所以临时放宽
$ErrorActionPreference = 'Continue'
$lines = & dotnet @dnArgs 2>&1 | ForEach-Object { "$_" }
$rc = $LASTEXITCODE
$ErrorActionPreference = 'Stop'

$root = (Split-Path -Parent $proj).TrimEnd('\', '/')
$rootPrefix = [regex]::Escape($root) + '[\\/]'
$lines | Where-Object { $_ -match 'error |warning ' } |
	ForEach-Object { $_ -replace $rootPrefix, '' } |
	Sort-Object -Unique | Select-Object -First 100 | ForEach-Object { Write-Output $_ }
$lines | Where-Object { $_ -match 'Warning\(s\)|Error\(s\)|Build succeeded|Build FAILED' } | ForEach-Object { Write-Output $_ }
exit $rc
