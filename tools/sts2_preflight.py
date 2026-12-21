#!/usr/bin/env python3
"""实机测试开测前的环境预检：确认测的是刚编译的那一版，STS2MCP 连得上，模组真的加载了。

实机测试最常见的失败不是模组有 bug，而是测错了版本：新 DLL 没复制进 mods，或者游戏启动之后才复制，
游戏里跑的还是旧代码。测试者报「修复没生效」，开发者再去追一个不存在的 bug。这个脚本在开测前把这些拦下来。

    python3 tools/sts2_preflight.py \\
        --built bin/Release/MyMod.dll --deployed "<游戏>/mods/MyMod/MyMod.dll" \\
        --expect-log "MyMod 初始化完成"

Windows 上把 python3 换成 py -3。检查项：

1. STS2MCP：访问 http://127.0.0.1:<端口>/（默认 15526，--port 改），端口和版本要与日志里的启动行一致。
2. 部署：每对 --built / --deployed（按出现顺序配对，可重复）SHA-256 必须相同。这只说明磁盘上的文件对。
3. 运行版本：游戏进程里到底是哪一版。Guardrails.Init 会在日志里写一行
   `[guardrails-build] <程序集名> <构建标识>`，与编译产物里的标识比对。日志里没有这一行时，
   只能看 DLL 是否在游戏启动之后才被替换；看不出来就报 WARN「未验证」。
4. 日志：godot.log 存在；有 STS2MCP 的启动行；每个 --expect-log 文字都出现过（例如模组和框架的初始化行）；
   列出模组加载失败的迹象（ReflectionTypeLoadException 等）。

有 FAIL 时退出码为 1，此时不要开测，先修环境。只有 WARN 时退出码为 0，但要先人工确认。--json 输出给 agent 读。
输出里的用户名和 Steam ID 已去掉，可以直接贴进回报。
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
import struct
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gamelog  # noqa: E402

LOAD_FAILURE = re.compile(r"ReflectionTypeLoadException|FileNotFoundException|TypeLoadException|"
                          r"MissingMethodException|Failed to load mod|Error loading mod")
MCP_STARTED = re.compile(r"\[STS2 MCP\] v(\S+) server started on (\S+)")
MCP_HELLO = re.compile(r"\bSTS2 ?MCP v(\S+)", re.I)
BUILD_LINE = re.compile(r"\[guardrails-build\] (.+?) ([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})")
MAX_BODY = 1 << 16


@dataclass
class Item:
    status: str  # PASS / WARN / FAIL
    check: str
    detail: str

    def __post_init__(self):
        # 所有输出都经过这里，路径和异常信息不会漏掉脱敏。
        self.check, self.detail = gamelog.redact(self.check), gamelog.redact(self.detail)


@dataclass
class LogFacts:
    """扫一遍日志得到的全部信息。只留结论，不缓存日志内容。"""
    lines: int = 0
    mcp: tuple[str, str] | None = None                              # 最后一条启动行的（版本，地址）
    expected: dict[str, int] = field(default_factory=dict)          # 期望文字 → 首次出现的行号
    builds: dict[str, str] = field(default_factory=dict)            # 程序集名 → 构建标识（最后一次）
    failures: int = 0
    failure_samples: list[str] = field(default_factory=list)


def scan_log(f, expect: list[str]) -> LogFacts:
    facts = LogFacts()
    for no, line in gamelog.read_from(f):
        facts.lines = no
        if m := MCP_STARTED.search(line):
            facts.mcp = (m.group(1), m.group(2))
        if m := BUILD_LINE.search(line):
            facts.builds[m.group(1)] = m.group(2).lower()
        for text in expect:
            if text not in facts.expected and text in line:
                facts.expected[text] = no
        if LOAD_FAILURE.search(line):
            facts.failures += 1
            if len(facts.failure_samples) < 5:
                facts.failure_samples.append(f"{no}: {gamelog.redact(line.strip())[:160]}")
    return facts


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_id(path: Path) -> str | None:
    """.NET 程序集的 MVID：编译内容不同它就不同，即运行时的 ModuleVersionId。读不出来返回 None。"""
    data = path.read_bytes()
    at = data.find(b"BSJB")  # 元数据根的签名（ECMA-335 II.24.2.1）
    while at >= 0:
        try:
            major, minor, _, length = struct.unpack_from("<HHII", data, at + 4)
            streams = {}
            if (major, minor) == (1, 1) and length <= 256:
                count = struct.unpack_from("<H", data, at + 16 + length + 2)[0]
                pos = at + 16 + length + 4
                for _ in range(count):  # 每个流头：偏移、大小、以 0 结尾并补齐到 4 字节的名字
                    offset = struct.unpack_from("<I", data, pos)[0]
                    end = data.index(b"\0", pos + 8)
                    streams[data[pos + 8:end]] = at + offset
                    pos += 8 + (end - pos - 8) // 4 * 4 + 4
            if b"#GUID" in streams:
                guid = data[streams[b"#GUID"]:streams[b"#GUID"] + 16]
                return str(uuid.UUID(bytes_le=guid)) if len(guid) == 16 else None
        except (struct.error, ValueError):
            pass
        at = data.find(b"BSJB", at + 4)
    return None


def last_start(log: Path) -> datetime | None:
    """游戏最近一次启动的时间，从 Godot 的旧日志备份名（godot<日期>T<时.分.秒>.log）得出。

    不能用 godot.log 的创建时间：重启时 Godot 先把它复制成备份，再原地清空重写，创建时间一直是第一次启动那天。
    """
    times = []
    for p in log.parent.glob(f"{log.stem}*{log.suffix}"):
        try:
            times.append(datetime.strptime(p.name[len(log.stem):len(p.name) - len(log.suffix)], "%Y-%m-%dT%H.%M.%S"))
        except ValueError:
            continue
    return max(times, default=None)


def fetch(url: str, timeout: float) -> bytes:
    # 不走系统代理：有人设了 http_proxy 时，访问本机也会被转发出去。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as resp:
        return resp.read(MAX_BODY + 1)


def check_mcp(port: int, timeout: float, log: LogFacts | None) -> Item:
    url = f"http://127.0.0.1:{port}/"
    try:
        raw = fetch(url, timeout)
    except (urllib.error.URLError, http.client.HTTPException, OSError) as ex:
        return Item("FAIL", "STS2MCP", f"连不上 {url}（{ex or type(ex).__name__}）：游戏没启动、STS2MCP 没启用，或端口不是 {port}"
                                       "（见模组目录下的 STS2_MCP.conf）")
    if len(raw) > MAX_BODY:
        return Item("FAIL", "STS2MCP", f"{url} 的响应超过 {MAX_BODY} 字节：这不是 STS2MCP 的首页")
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return Item("FAIL", "STS2MCP", f"{url} 返回的不是 JSON（可能是别的程序占了端口）：{raw[:120]!r}")
    if not isinstance(body, dict) or body.get("status") != "ok":
        return Item("FAIL", "STS2MCP", f"{url} 返回异常：{str(body)[:200]}")
    hello = MCP_HELLO.search(str(body.get("message", "")))
    if not hello:
        return Item("FAIL", "STS2MCP", f"{url} 的响应里没有 STS2MCP 版本，可能是别的程序：{str(body)[:200]}")
    version = hello.group(1)
    if log is None or log.mcp is None:
        return Item("WARN", "STS2MCP", f"{url} 正常，版本 {version}；日志里没有启动行，无法确认它就是这个日志对应的游戏")
    logged_version, address = log.mcp
    logged_port = re.search(r":(\d+)/?$", address)
    if version != logged_version or not logged_port or int(logged_port.group(1)) != port:
        return Item("FAIL", "STS2MCP", f"{url}（版本 {version}）和日志里的启动行（版本 {logged_version}，{address}）对不上："
                                       "连到了另一个游戏，或者 --log / --port 指错了")
    return Item("PASS", "STS2MCP", f"{url} 正常，版本 {version}，与日志一致")


def check_deploy(built: list[Path], deployed: list[Path], log: LogFacts | None, started: datetime | None) -> list[Item]:
    if len(built) != len(deployed):
        return [Item("FAIL", "部署", f"--built 有 {len(built)} 个，--deployed 有 {len(deployed)} 个，要一一对应")]
    items = []
    for b, d in zip(built, deployed):
        name = d.name
        if not b.is_file():
            items.append(Item("FAIL", f"部署 {name}", f"编译产物不存在：{b}（先编译）"))
        elif not d.is_file():
            items.append(Item("FAIL", f"部署 {name}", f"游戏 mods 里没有：{d}（先复制进去）"))
        elif sha256(b) != sha256(d):
            items.append(Item("FAIL", f"部署 {name}", "和刚编译的不是同一个文件：游戏里测的会是旧版本，重新复制后重启游戏"))
        else:
            items.append(Item("PASS", f"部署 {name}", "磁盘上的文件与编译产物一致"))
            items.append(check_running(b, d, log, started))
    return items


def check_running(built: Path, deployed: Path, log: LogFacts | None, started: datetime | None) -> Item:
    check, expected = f"运行版本 {deployed.name}", build_id(built)
    builds = log.builds if log else {}
    if expected and expected in builds.values():
        return Item("PASS", check, f"游戏加载的就是这次编译的版本（{expected}）")
    running = builds.get(built.stem)
    if expected and running:
        return Item("FAIL", check, f"游戏里跑的是另一版（日志 {running}，编译产物 {expected}）：重启游戏")
    modified = datetime.fromtimestamp(deployed.stat().st_mtime)
    if started and (modified - started).total_seconds() > 2:
        return Item("FAIL", check, f"DLL 在游戏启动之后才被替换（启动 {started:%m-%d %H:%M:%S}，DLL {modified:%m-%d %H:%M:%S}）："
                                   "游戏里还是旧代码，重启游戏")
    return Item("WARN", check, "未验证：日志里没有这个 DLL 的 [guardrails-build] 行，磁盘上的文件一致不代表游戏加载的是它。"
                               "确认复制之后重启过游戏")


def check_log(path: Path, log: LogFacts | None, error: str, expect: list[str]) -> list[Item]:
    if log is None:
        return [Item("FAIL", "日志", error)]
    items = [Item("PASS", "日志", f"{path}，{log.lines} 行")]
    if log.mcp:
        items.append(Item("PASS", "日志：STS2MCP 启动行", f"v{log.mcp[0]} {log.mcp[1]}"))
    else:
        items.append(Item("WARN", "日志：STS2MCP 启动行", "没找到 `[STS2 MCP] v... server started`：STS2MCP 可能没加载或加载失败"))
    for text in expect:
        if text in log.expected:
            items.append(Item("PASS", f"日志：{text}", f"第 {log.expected[text]} 行"))
        else:
            items.append(Item("FAIL", f"日志：{text}", "没出现：模组或依赖框架可能没加载，或者日志文字改了"))
    if log.failures:
        items.append(Item("WARN", "日志：加载失败迹象", f"{log.failures} 行，例如 {'；'.join(log.failure_samples)}"))
    return items


def run(args: argparse.Namespace) -> list[Item]:
    path = args.log or gamelog.default_log_path()
    log, error = None, f"找不到 {path}（用 --log 指定）"
    if path.is_file():
        try:
            with path.open("rb") as f:
                log = scan_log(f, args.expect_log)
        except OSError as ex:
            error = f"读不了日志：{ex}"
    items = [check_mcp(args.port, args.timeout, log)]
    items += check_deploy(args.built, args.deployed, log, last_start(path) if log else None)
    items += check_log(path, log, error, args.expect_log)
    return items


def main(argv: list[str] | None = None) -> int:
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="实机测试开测前的环境预检")
    ap.add_argument("--port", type=int, default=15526, help="STS2MCP 端口，默认 15526")
    ap.add_argument("--timeout", type=float, default=3.0, help="连接 STS2MCP 的超时秒数")
    ap.add_argument("--built", type=Path, action="append", default=[], help="刚编译出的 DLL，可重复")
    ap.add_argument("--deployed", type=Path, action="append", default=[], help="游戏 mods 里对应的 DLL，可重复，与 --built 按顺序配对")
    ap.add_argument("--expect-log", action="append", default=[], help="日志里必须出现的文字（如模组初始化行），可重复")
    ap.add_argument("--log", type=Path, default=None, help="godot.log 路径，默认按系统推断")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    try:
        items = run(args)
    except OSError as ex:  # 文件被占用、没有权限等
        items = [Item("FAIL", "预检", f"没能跑完：{ex}")]
    failed = any(i.status == "FAIL" for i in items)
    warned = [i.check for i in items if i.status == "WARN"]
    if args.json:
        print(json.dumps({"ok": not failed, "warnings": len(warned), "items": [asdict(i) for i in items]},
                         ensure_ascii=False, indent=2))
    else:
        for i in items:
            print(f"[{i.status}] {i.check}：{i.detail}")
        if failed:
            print("预检未通过：先修环境，不要开测。")
        elif warned:
            print(f"没有失败项，但有 {len(warned)} 项要先人工确认：{'、'.join(warned)}")
        else:
            print("预检通过，可以开测。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
