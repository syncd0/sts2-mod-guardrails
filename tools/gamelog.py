#!/usr/bin/env python3
"""给实机测试者用的游戏日志小工具：按用例截取 godot.log，并去掉 Steam ID 和系统用户名。

STS2MCP 读不到游戏日志，测试者只能自己从 godot.log 里截。整场测试共用一个日志文件，
不分段的话很容易把上一条用例的报错算到下一条头上。用法：

    python3 tools/gamelog.py mark                 # 用例开始前：打印当前行数（记下来）
    python3 tools/gamelog.py since 1234           # 用例结束后：打印第 1234 行之后的内容（已脱敏）
    python3 tools/gamelog.py since 1234 --grep 交易 --grep "[STS2 MCP]"   # 只看含这些字样的行
    python3 tools/gamelog.py errors --since 1234  # 只看错误行（ERROR / Exception / [错误] 等）

Windows 上把 python3 换成 py -3。默认日志位置：
    Windows  %APPDATA%\\SlayTheSpire2\\logs\\godot.log
    Linux    ~/.local/share/SlayTheSpire2/logs/godot.log
    macOS    ~/Library/Application Support/SlayTheSpire2/logs/godot.log（未核实）
位置不同就用 --log 指定。游戏重启会重建 godot.log，此时 mark 的行号作废：从 0 开始截。

脱敏：Windows 用户目录里的用户名换成 <user>，17 位 Steam ID（7656119 开头）换成 <steamid>。
其他个人信息（存档名、IP 等）不保证去掉，分享前请再看一眼。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

DEFAULT_ERROR_PATTERNS = [
    r"\bERROR\b", r"\bError:", r"Exception", r"\[错误\]", r"\bFAIL", r"USER SCRIPT ERROR", r"\bWARN(ING)?\b",
]
_USER_DIR = re.compile(r"(?i)([A-Z]:[\\/]+Users[\\/]+)([^\\/\r\n\"']+)")
_HOME_DIR = re.compile(r"(/(?:home|Users)/)([^/\r\n\"']+)")
_STEAM_ID = re.compile(r"\b7656119\d{10}\b")


def default_log_path() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", "")) / "SlayTheSpire2" / "logs" / "godot.log"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SlayTheSpire2" / "logs" / "godot.log"
    return Path.home() / ".local" / "share" / "SlayTheSpire2" / "logs" / "godot.log"


def redact(line: str) -> str:
    line = _USER_DIR.sub(r"\1<user>", line)
    line = _HOME_DIR.sub(r"\1<user>", line)
    return _STEAM_ID.sub("<steamid>", line)


def read_lines(path: Path) -> list[str]:
    if not path.is_file():
        raise SystemExit(f"找不到日志文件：{path}（用 --log 指定）")
    # 游戏可能还在写，按字节读再宽松解码，坏字节不至于让整个截取失败。
    return path.read_bytes().decode("utf-8", errors="replace").splitlines()


def select(lines: list[str], start: int, greps: list[str], errors_only: bool) -> list[tuple[int, str]]:
    if start > len(lines):
        print(f"[提示] 日志只有 {len(lines)} 行，比起点 {start} 少：游戏大概重启过，改为从头截取。", file=sys.stderr)
        start = 0
    patterns = [re.compile(p) for p in DEFAULT_ERROR_PATTERNS] if errors_only else []
    out = []
    for no, line in enumerate(lines[start:], start=start + 1):
        if greps and not any(g in line for g in greps):
            continue
        if patterns and not any(p.search(line) for p in patterns):
            continue
        out.append((no, redact(line)))
    return out


def main(argv: list[str] | None = None) -> int:
    # 输出被重定向到文件时统一 UTF-8，避免 Windows 代码页乱码；被替换成别的流（测试、IDE）时跳过。
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="按用例截取 STS2 的 godot.log（已脱敏）")
    ap.add_argument("--log", type=Path, default=None, help="日志文件路径，默认按系统推断")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mark", help="打印当前行数，用例开始前记下")
    p_since = sub.add_parser("since", help="打印某行之后的内容")
    p_since.add_argument("line", type=int, help="mark 打印的行数")
    p_since.add_argument("--grep", action="append", default=[], help="只保留含这段文字的行，可重复")
    p_err = sub.add_parser("errors", help="只打印错误和警告行")
    p_err.add_argument("--since", type=int, default=0, help="从哪一行之后开始，默认整个文件")
    args = ap.parse_args(argv)

    path = args.log or default_log_path()
    lines = read_lines(path)
    if args.cmd == "mark":
        print(len(lines))
        return 0
    if args.cmd == "since":
        picked = select(lines, args.line, args.grep, errors_only=False)
    else:
        picked = select(lines, args.since, [], errors_only=True)
    for no, line in picked:
        print(f"{no}: {line}")
    if not picked:
        print("（没有符合条件的行）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
