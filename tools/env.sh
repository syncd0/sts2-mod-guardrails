# 在 macOS / Linux 上不装游戏也能编译 STS2 模组的工具链（RitsuLib 和 BaseLib 模组都适用）。
# 用法：source tools/env.sh   （缺什么下载什么，已有的直接复用）
#
# 放在哪里：默认 ~/.cache/sts2-mod-tools，可用 STS2_TOOLS_ROOT 改。
# 版本：游戏引用程序集和 RitsuLib 的版本都能用环境变量覆盖，升级游戏时只改这里。
#
# 引用程序集（lamali.StS2.RefLib）只有类型签名、没有方法体：能编译，但不能拿来推断游戏行为。
# 要看原版实现，见下面可选的 sts2-sim 源码（社区移植，只读旁证），或在有游戏的机器上反编译。

STS2_TOOLS_ROOT="${STS2_TOOLS_ROOT:-$HOME/.cache/sts2-mod-tools}"
STS2_REFLIB_VERSION="${STS2_REFLIB_VERSION:-0.115.0}"
RITSULIB_VERSION="${RITSULIB_VERSION:-0.6.18}"
BASELIB_VERSION="${BASELIB_VERSION-3.4.10}"  # 不带冒号：设成空串表示跳过，未设置才用默认版本
DOTNET_CHANNEL="${DOTNET_CHANNEL:-9.0}"

export DOTNET_ROOT="$STS2_TOOLS_ROOT/dotnet"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_CLI_UI_LANGUAGE=en
export DOTNET_CLI_HOME="$STS2_TOOLS_ROOT/dotnethome" NUGET_PACKAGES="$STS2_TOOLS_ROOT/nuget"
export PATH="$DOTNET_ROOT:$PATH"

if [ ! -x "$DOTNET_ROOT/dotnet" ]; then
	mkdir -p "$STS2_TOOLS_ROOT/tmp" \
		&& curl -fsSL -o "$STS2_TOOLS_ROOT/tmp/dotnet-install.sh" https://dot.net/v1/dotnet-install.sh \
		&& bash "$STS2_TOOLS_ROOT/tmp/dotnet-install.sh" --channel "$DOTNET_CHANNEL" --install-dir "$DOTNET_ROOT" --no-path >/dev/null \
		|| echo "env.sh: .NET SDK 下载失败" >&2
fi

# 下载并解开一个 NuGet 包到 $STS2_TOOLS_ROOT/pkgs/<id>_<version>。失败时删掉半成品，下次重试。
sts2_fetch_pkg() { # id version
	local id; id="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
	local d="$STS2_TOOLS_ROOT/pkgs/${id}_$2"
	[ -d "$d" ] && return 0
	mkdir -p "$d" \
		&& curl -fsSL -o "$d.nupkg" "https://api.nuget.org/v3-flatcontainer/$id/$2/$id.$2.nupkg" \
		&& (cd "$d" && unzip -q -o "$d.nupkg") \
		|| { rm -rf "$d"; echo "env.sh: 下载 $1 $2 失败" >&2; return 1; }
	rm -f "$d.nupkg"
}

sts2_fetch_pkg lamali.StS2.RefLib "$STS2_REFLIB_VERSION"
sts2_fetch_pkg STS2.RitsuLib "$RITSULIB_VERSION"
export STS2_REF_DIR="$STS2_TOOLS_ROOT/pkgs/lamali.sts2.reflib_$STS2_REFLIB_VERSION/ref/net9.0"
export RITSULIB_DIR="$STS2_TOOLS_ROOT/pkgs/sts2.ritsulib_$RITSULIB_VERSION/lib/net9.0"
# BaseLib（Alchyr.Sts2.BaseLib）：另一个常用框架。只在编译 BaseLib 模组时需要，设 BASELIB_VERSION= 可跳过。
if [ -n "$BASELIB_VERSION" ]; then
	sts2_fetch_pkg Alchyr.Sts2.BaseLib "$BASELIB_VERSION"
	export BASELIB_DIR="$STS2_TOOLS_ROOT/pkgs/alchyr.sts2.baselib_$BASELIB_VERSION/lib/net9.0"
fi

# 可选：下载 GitHub 源码 tar 包作只读参考。用法：sts2_fetch_src <目录名> <tar.gz 地址>
sts2_fetch_src() {
	local d="$STS2_TOOLS_ROOT/src/$1"
	[ -d "$d" ] && return 0
	mkdir -p "$d" \
		&& curl -fsSL -o "$d.tar.gz" "$2" \
		&& tar -xzf "$d.tar.gz" -C "$d" --strip-components=1 \
		|| { rm -rf "$d"; echo "env.sh: 下载源码 $1 失败" >&2; }
	rm -f "$d.tar.gz"
}

if [ "${STS2_FETCH_SOURCES:-0}" = 1 ]; then
	# RitsuLib 源码：带注释和中英文指南，查 API 用法最快。
	sts2_fetch_src "STS2-RitsuLib_v$RITSULIB_VERSION" \
		"https://github.com/BAKAOLC/STS2-RitsuLib/archive/refs/tags/v$RITSULIB_VERSION.tar.gz"
	export RITSULIB_SRC_DIR="$STS2_TOOLS_ROOT/src/STS2-RitsuLib_v$RITSULIB_VERSION"
	# BaseLib 源码：Wiki 之外查 API 行为最直接的地方。
	[ -n "$BASELIB_VERSION" ] && sts2_fetch_src "BaseLib-StS2_v$BASELIB_VERSION" \
		"https://github.com/Alchyr/BaseLib-StS2/archive/refs/tags/v$BASELIB_VERSION.tar.gz" \
		&& export BASELIB_SRC_DIR="$STS2_TOOLS_ROOT/src/BaseLib-StS2_v$BASELIB_VERSION"
	# sts2-sim：社区照原版移植的单人模拟器。只读旁证：联机、动作队列、存档细节查不到，
	# 不能单凭它改与游戏行为相关的代码，仍以实机结果为准。
	sts2_fetch_src "sts2-sim_v$STS2_REFLIB_VERSION.0" \
		"https://github.com/iRyougi/sts2-sim/archive/refs/tags/v$STS2_REFLIB_VERSION.0.tar.gz"
	export STS2_SIM_DIR="$STS2_TOOLS_ROOT/src/sts2-sim_v$STS2_REFLIB_VERSION.0"
fi
