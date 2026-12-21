# 在 macOS / Linux 上不装游戏也能编译 STS2 模组的工具链（RitsuLib 和 BaseLib 模组都适用）。
# 用法：source tools/env.sh   （缺什么下载什么，已有的直接复用；有必需的东西没下载成功时返回非 0）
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

# 下载都先落到各自的临时目录，检查齐全后再改名到位。几个进程同时跑、或者中途被杀，
# 别人看到的正式目录要么不存在，要么是完整的。同时跑时可能各下载一份，后到的直接用先到的。
_sts2_failed=

sts2_ready() { # 目录 必需项...：目录里这些文件（或子目录）都在，文件不为空
	local d="$1" f; shift
	[ -d "$d" ] || return 1
	for f in "$@"; do
		if [ "$f" = sdk ]; then
			[ -d "$d/$f" ] || return 1
		else
			[ -f "$d/$f" ] && [ -s "$d/$f" ] || return 1
		fi
	done
}

sts2_tmp() { # 上级目录：建一个临时目录，顺便清掉一天前残留的
	mkdir -p "$1" || return 1
	find "$1" -maxdepth 1 -name '.tmp.*' -mtime +0 -exec rm -rf {} + 2>/dev/null
	mktemp -d "$1/.tmp.XXXXXX"
}

sts2_publish() { # 临时目录 其中准备好的子目录名 正式目录 必需文件...
	local tmp="$1" name="$2" d="$3"; shift 3
	if sts2_ready "$tmp/$name" "$@" && ! sts2_ready "$d" "$@"; then
		[ ! -e "$d" ] || mv "$d" "$tmp/broken"  # 以前留下的半成品
		mv "$tmp/$name" "$d" && rm -rf "${d:?}/$name"  # 别的进程刚好抢先时，mv 会把它放进 $d 里面，删掉
	fi
	rm -rf "$tmp"
	sts2_ready "$d" "$@"
}

if ! sts2_ready "$DOTNET_ROOT" dotnet sdk; then
	_sts2_tmp="$(sts2_tmp "$STS2_TOOLS_ROOT")" \
		&& curl -fsSL -o "$_sts2_tmp/dotnet-install.sh" https://dot.net/v1/dotnet-install.sh \
		&& bash "$_sts2_tmp/dotnet-install.sh" --channel "$DOTNET_CHANNEL" --install-dir "$_sts2_tmp/sdk-new" --no-path >/dev/null \
		&& sts2_publish "$_sts2_tmp" sdk-new "$DOTNET_ROOT" dotnet sdk \
		|| { [ -z "$_sts2_tmp" ] || rm -rf "$_sts2_tmp"; echo "env.sh: .NET SDK 下载失败" >&2; _sts2_failed=1; }
	unset _sts2_tmp
fi

# 下载并解开一个 NuGet 包到 $STS2_TOOLS_ROOT/pkgs/<id>_<version>。必需文件用来确认包是对的，也用来识别旧版脚本留下的半成品。
sts2_fetch_pkg() { # id version 必需文件...
	local id; id="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
	local d="$STS2_TOOLS_ROOT/pkgs/${id}_$2" name="${id}_$2" tmp
	sts2_ready "$d" "${@:3}" && return 0
	tmp="$(sts2_tmp "$STS2_TOOLS_ROOT/pkgs")" \
		&& curl -fsSL -o "$tmp/pkg.zip" "https://api.nuget.org/v3-flatcontainer/$id/$2/$id.$2.nupkg" \
		&& unzip -q -o "$tmp/pkg.zip" -d "$tmp/$name" \
		&& sts2_publish "$tmp" "$name" "$d" "${@:3}" \
		|| { [ -z "$tmp" ] || rm -rf "$tmp"; echo "env.sh: 下载 $1 $2 失败" >&2; _sts2_failed=1; return 1; }
}

sts2_fetch_pkg lamali.StS2.RefLib "$STS2_REFLIB_VERSION" \
	ref/net9.0/sts2.dll ref/net9.0/0Harmony.dll ref/net9.0/GodotSharp.dll
sts2_fetch_pkg STS2.RitsuLib "$RITSULIB_VERSION" \
	lib/net9.0/STS2-RitsuLib.dll lib/net9.0/STS2-RitsuLib.Runtime.dll lib/net9.0/STS2-RitsuLib.Shared.dll
export STS2_REF_DIR="$STS2_TOOLS_ROOT/pkgs/lamali.sts2.reflib_$STS2_REFLIB_VERSION/ref/net9.0"
export RITSULIB_DIR="$STS2_TOOLS_ROOT/pkgs/sts2.ritsulib_$RITSULIB_VERSION/lib/net9.0"
# BaseLib（Alchyr.Sts2.BaseLib）：另一个常用框架。只在编译 BaseLib 模组时需要，设 BASELIB_VERSION= 可跳过。
if [ -n "$BASELIB_VERSION" ]; then
	sts2_fetch_pkg Alchyr.Sts2.BaseLib "$BASELIB_VERSION" lib/net9.0/BaseLib.dll
	export BASELIB_DIR="$STS2_TOOLS_ROOT/pkgs/alchyr.sts2.baselib_$BASELIB_VERSION/lib/net9.0"
fi

# 可选：下载 GitHub 源码 tar 包作只读参考。用法：sts2_fetch_src <目录名> <tar.gz 地址>。失败只提示，不影响编译。
sts2_fetch_src() {
	local d="$STS2_TOOLS_ROOT/src/$1" tmp
	sts2_ready "$d" README.md && return 0
	tmp="$(sts2_tmp "$STS2_TOOLS_ROOT/src")" \
		&& curl -fsSL -o "$tmp/src.tar.gz" "$2" \
		&& mkdir "$tmp/$1" \
		&& tar -xzf "$tmp/src.tar.gz" -C "$tmp/$1" --strip-components=1 \
		&& sts2_publish "$tmp" "$1" "$d" README.md \
		|| { [ -z "$tmp" ] || rm -rf "$tmp"; echo "env.sh: 下载源码 $1 失败" >&2; return 1; }
}

if [ "${STS2_FETCH_SOURCES:-0}" = 1 ]; then
	# RitsuLib 源码：带注释和中英文指南，查 API 用法最快。
	sts2_fetch_src "STS2-RitsuLib_v$RITSULIB_VERSION" \
		"https://github.com/BAKAOLC/STS2-RitsuLib/archive/refs/tags/v$RITSULIB_VERSION.tar.gz" \
		&& export RITSULIB_SRC_DIR="$STS2_TOOLS_ROOT/src/STS2-RitsuLib_v$RITSULIB_VERSION"
	# BaseLib 源码：Wiki 之外查 API 行为最直接的地方。
	[ -n "$BASELIB_VERSION" ] && sts2_fetch_src "BaseLib-StS2_v$BASELIB_VERSION" \
		"https://github.com/Alchyr/BaseLib-StS2/archive/refs/tags/v$BASELIB_VERSION.tar.gz" \
		&& export BASELIB_SRC_DIR="$STS2_TOOLS_ROOT/src/BaseLib-StS2_v$BASELIB_VERSION"
	# sts2-sim：社区照原版移植的单人模拟器。只读旁证：联机、动作队列、存档细节查不到，
	# 不能单凭它改与游戏行为相关的代码，仍以实机结果为准。
	sts2_fetch_src "sts2-sim_v$STS2_REFLIB_VERSION.0" \
		"https://github.com/iRyougi/sts2-sim/archive/refs/tags/v$STS2_REFLIB_VERSION.0.tar.gz" \
		&& export STS2_SIM_DIR="$STS2_TOOLS_ROOT/src/sts2-sim_v$STS2_REFLIB_VERSION.0"
fi

[ -z "$_sts2_failed" ]  # 必须是最后一行：source 的返回值
