#!/usr/bin/env python3
"""实机测试开测前的环境预检：确认测的是刚编译的那一版，STS2MCP 连得上，模组真的加载了。

实机测试最常见的失败不是模组有 bug，而是测错了版本：新 DLL 没复制进 mods，或者游戏启动之后才复制，
游戏里跑的还是旧代码。测试者报「修复没生效」，开发者再去追一个不存在的 bug。这个脚本在开测前把这些拦下来。

    python3 tools/sts2_preflight.py \\
        --built bin/Release/MyMod.dll --deployed "<游戏>/mods/MyMod/MyMod.dll" \\
        --expect-log "MyMod 初始化完成"

Windows 上把 python3 换成 py -3。检查项：

1. STS2MCP：访问 http://127.0.0.1:<端口>/（默认 15526，--port 改），取版本号。
2. 部署：每对 --built / --deployed（按出现顺序配对，可重复）SHA-256 必须相同；
   能拿到日志创建时间的系统上，还检查 DLL 是否在游戏启动之后才被替换（那样游戏里还是旧代码）。
3. 日志：godot.log 存在；有 STS2MCP 的启动行；每个 --expect-log 文字都出现过（例如模组和框架的初始化行）；
   列出模组加载失败的迹象（ReflectionTypeLoadException 等）。

有 FAIL 时退出码为 1，此时不要开测，先修环境。--json 输出给 agent 读。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gamelog  # noqa: E402

LOAD_FAILURE_PATTERNS = [
    r"ReflectionTypeLoadException", r"FileNotFoundException", r"TypeLoadException",
    r"MissingMethodException", r"Failed to load mod", r"Error loading mod",
]
MCP_STARTED = re.compile(r"\[STS2 MCP\] v(\S+) server started on (\S+)")


@dataclass
class Item:
    status: str  # PASS / WARN / FAIL
    check: str
    detail: str


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def creation_time(path: Path) -> float | None:
    """日志文件的创建时间（游戏启动时重建 godot.log）。Linux 上拿不到，返回 None。"""
    st = path.stat()
    if hasattr(st, "st_birthtime"):
        return st.st_birthtime
    if os.name == "nt":
        return st.st_ctime
    return None


def check_mcp(port: int, timeout: float) -> Item:
    url = f"http://127.0.0.1:{port}/"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, ValueError) as ex:
        return Item("FAIL", "STS2MCP", f"连不上 {url}（{ex}）：游戏没启动、STS2MCP 没启用，或端口不是 {port}"
                                       "（见模组目录下的 STS2_MCP.conf）")
    msg = str(body.get("message", ""))
    if body.get("status") != "ok":
        return Item("FAIL", "STS2MCP", f"{url} 返回异常：{body}")
    m = re.search(r"v(\S+)", msg)
    return Item("PASS", "STS2MCP", f"{url} 正常，版本 {m.group(1) if m else '未知'}")


def check_deploy(built: list[Path], deployed: list[Path], log_created: float | None) -> list[Item]:
    items = []
    if len(built) != len(deployed):
        return [Item("FAIL", "部署", f"--built 有 {len(built)} 个，--deployed 有 {len(deployed)} 个，要一一对应")]
    for b, d in zip(built, deployed):
        name = d.name
        if not b.is_file():
            items.append(Item("FAIL", f"部署 {name}", f"编译产物不存在：{b}（先编译）"))
            continue
        if not d.is_file():
            items.append(Item("FAIL", f"部署 {name}", f"游戏 mods 里没有：{d}（先复制进去）"))
            continue
        if sha256(b) != sha256(d):
            items.append(Item("FAIL", f"部署 {name}", "和刚编译的不是同一个文件：游戏里测的会是旧版本，重新复制后重启游戏"))
            continue
        if log_created is not None and d.stat().st_mtime > log_created + 1:
            items.append(Item("FAIL", f"部署 {name}", "DLL 在游戏启动之后才被替换：游戏里还是旧代码，重启游戏"))
            continue
        items.append(Item("PASS", f"部署 {name}", "与编译产物一致"))
    return items


def check_log(path: Path, expect: list[str]) -> list[Item]:
    if not path.is_file():
        return [Item("FAIL", "日志", f"找不到 {path}（用 --log 指定）")]
    lines = gamelog.read_lines(path)
    items = [Item("PASS", "日志", f"{gamelog.redact(str(path))}，{len(lines)} 行")]
    started = [MCP_STARTED.search(l) for l in lines]
    started = [m for m in started if m]
    if started:
        items.append(Item("PASS", "日志：STS2MCP 启动行", f"v{started[-1].group(1)} {started[-1].group(2)}"))
    else:
        items.append(Item("WARN", "日志：STS2MCP 启动行", "没找到 `[STS2 MCP] v... server started`：STS2MCP 可能没加载或加载失败"))
    for text in expect:
        hit = next((i for i, l in enumerate(lines, 1) if text in l), None)
        if hit:
            items.append(Item("PASS", f"日志：{text}", f"第 {hit} 行"))
        else:
            items.append(Item("FAIL", f"日志：{text}", "没出现：模组或依赖框架可能没加载，或者日志文字改了"))
    failures = [(i, l) for i, l in enumerate(lines, 1) if any(re.search(p, l) for p in LOAD_FAILURE_PATTERNS)]
    if failures:
        shown = "；".join(f"{i}: {gamelog.redact(l.strip())[:160]}" for i, l in failures[:5])
        items.append(Item("WARN", "日志：加载失败迹象", f"{len(failures)} 行，例如 {shown}"))
    return items


def run(args: argparse.Namespace) -> list[Item]:
    log = args.log or gamelog.default_log_path()
    items = [check_mcp(args.port, args.timeout)]
    log_created = creation_time(log) if log.is_file() else None
    items += check_deploy(args.built, args.deployed, log_created)
    items += check_log(log, args.expect_log)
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

    items = run(args)
    failed = any(i.status == "FAIL" for i in items)
    if args.json:
        print(json.dumps({"ok": not failed, "items": [asdict(i) for i in items]}, ensure_ascii=False, indent=2))
    else:
        for i in items:
            print(f"[{i.status}] {i.check}：{i.detail}")
        print("预检未通过：先修环境，不要开测。" if failed else "预检通过，可以开测。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
