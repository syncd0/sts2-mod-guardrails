#!/usr/bin/env bash
# 不装游戏，用引用程序集编译 STS2 模组。只输出错误、警告和最终结果。
#
# 用法：tools/build.sh <工程目录或 .csproj> [额外的 dotnet build 参数...]
#
# 工程要求：游戏程序集的 HintPath 写成 $(Sts2DataDir)/sts2.dll 这种形式（见 sample/Sample.csproj）。
# 本脚本把 Sts2DataDir 指向引用程序集，RitsuLibDir / BaseLibDir 指向 NuGet 包里的 RitsuLib / BaseLib。
# 多个代理同时编译时，各自设 BUILD_SLOT=<名字>，输出到独立目录，互不抢占 obj/bin。
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=env.sh
source "$HERE/env.sh" || { echo "build.sh: 依赖没有下载齐，没有开始编译（检查网络后重试）" >&2; exit 3; }

TARGET="${1:?用法：tools/build.sh <工程目录或 .csproj>}"; shift
if [ -d "$TARGET" ]; then
	PROJ="$(find "$TARGET" -maxdepth 1 -name '*.csproj' | head -1)"
else
	PROJ="$TARGET"
fi
[ -f "$PROJ" ] || { echo "找不到 .csproj：$TARGET" >&2; exit 2; }

EXTRA=()
if [ -n "${BUILD_SLOT:-}" ]; then EXTRA+=(--artifacts-path "$STS2_TOOLS_ROOT/artifacts/$BUILD_SLOT"); fi

OUT="$(dotnet build "$PROJ" -c Release -nologo \
	"-p:Sts2DataDir=$STS2_REF_DIR" "-p:RitsuLibDir=$RITSULIB_DIR" "-p:BaseLibDir=${BASELIB_DIR:-}" \
	${EXTRA[@]+"${EXTRA[@]}"} "$@" 2>&1)"; RC=$?
ROOT="$(cd "$(dirname "$PROJ")" && pwd)"
echo "$OUT" | grep -E "error |warning " | sed "s#$ROOT/##" | sort -u | head -100
echo "$OUT" | grep -E "Warning\(s\)|Error\(s\)|Build succeeded|Build FAILED"
exit $RC
