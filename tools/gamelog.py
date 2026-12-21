#!/usr/bin/env python3
"""给实机测试者用的游戏日志小工具：按用例截取 godot.log，并去掉 Steam ID 和系统用户名。

STS2MCP 读不到游戏日志，测试者只能自己从 godot.log 里截。整场测试共用一个日志文件，
不分段的话很容易把上一条用例的报错算到下一条头上。每条用例开始和结束各记一个标记：

    python3 tools/gamelog.py mark                       # 用例开始前：打印标记 A
    python3 tools/gamelog.py mark                       # 用例结束后：打印标记 B
    python3 tools/gamelog.py since A --until B          # 只看这条用例期间的内容（已脱敏）
    python3 tools/gamelog.py since A --until B --grep 交易 --grep "[STS2 MCP]"   # 只看含这些字样的行
    python3 tools/gamelog.py errors --since A --until B # 只看错误行（ERROR / Exception / [错误] 等）

不写 --until 就截到文件末尾。标记形如 5120:84:9f3a1c2b7d40（字节位置:行数:校验值），原样传回即可；
也可以直接写行号（0 表示从头）。写到一半的行不算在标记之前，补完后会出现在下一段里。

Windows 上把 python3 换成 py -3。默认日志位置：
    Windows  %APPDATA%\\SlayTheSpire2\\logs\\godot.log
    Linux    ~/.local/share/SlayTheSpire2/logs/godot.log
    macOS    ~/Library/Application Support/SlayTheSpire2/logs/godot.log（未核实）
位置不同就用 --log 指定。游戏重启会清空 godot.log 重写：起点标记对不上时从头截取并提示；
终点标记对不上时报错，因为那段日志已经不在这个文件里。Godot 会把旧日志另存为同目录的
godot<日期时间>.log，用 --log 指向它，原来的标记仍然有效。

脱敏：用户目录里的用户名换成 <user>，17 位 Steam ID（7656119 开头）换成 <steamid>，报错信息里的路径也一样。
其他个人信息（存档名、IP 等）不保证去掉，分享前请再看一眼。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

DEFAULT_ERROR_PATTERNS = [
    r"\bERROR\b", r"\bError:", r"Exception", r"\[错误\]", r"\bFAIL", r"USER SCRIPT ERROR", r"\bWARN(ING)?\b",
]
# 用户名里可以有空格和撇号（O'Brien），但撇号后面是空格时多半是引号结束了。
_NAME = r"[^\\/\r\n\"']+(?:'[^\\/\r\n\"'\s]+)*"
_USER_DIR = re.compile(r"([\\/]+(?:(?i:Users)|home)[\\/]+)" + _NAME)
# 不能用 \b：汉字和下划线与数字之间不算单词边界，「玩家7656…」「Steam_7656…」会漏掉。
_STEAM_ID = re.compile(r"(?<!\d)7656119\d{10}(?!\d)")
_CHUNK = 1 << 16
_PROBE = 512  # 校验值取文件开头和标记前各这么多字节


def _own_home() -> re.Pattern | None:
    """用户目录不在 C:\\Users 或 /home 下时（例如挪到 D 盘），按当前用户的实际目录去匹配。"""
    parts = [p for p in re.split(r"[\\/]+", os.path.expanduser("~")) if p]
    if len(parts) < 2:
        return None
    return re.compile(r"(" + r"[\\/]+".join(map(re.escape, parts[:-1])) + r"[\\/]+)" + re.escape(parts[-1]) + r"(?![\w.-])",
                      re.I if os.name == "nt" else 0)


_OWN_HOME = _own_home()


def default_log_path() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", "")) / "SlayTheSpire2" / "logs" / "godot.log"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SlayTheSpire2" / "logs" / "godot.log"
    return Path.home() / ".local" / "share" / "SlayTheSpire2" / "logs" / "godot.log"


def redact(line: str) -> str:
    line = _USER_DIR.sub(r"\1<user>", line)
    if _OWN_HOME:
        line = _OWN_HOME.sub(r"\1<user>", line)
    return _STEAM_ID.sub("<steamid>", line)


def fail(message: str):
    raise SystemExit(redact(message))


@dataclass(frozen=True)
class Mark:
    offset: int      # 最后一个完整行之后的字节位置
    line: int        # 这个位置之前的行数
    check: str       # 文件开头和标记前内容的校验值：对不上说明日志已经换了

    def __str__(self) -> str:
        return f"{self.offset}:{self.line}:{self.check}"


def parse_mark(text: str) -> Mark | int:
    m = re.fullmatch(r"(\d+):(\d+):([0-9a-f]{12})", text)
    if m:
        return Mark(int(m.group(1)), int(m.group(2)), m.group(3))
    if text.isdecimal():
        return int(text)
    raise argparse.ArgumentTypeError(f"{text!r} 不是 mark 打印的标记，也不是行号")


def _checksum(f, offset: int) -> str:
    f.seek(0)
    h = hashlib.sha256(f.read(min(_PROBE, offset)))
    f.seek(max(0, offset - _PROBE))
    h.update(f.read(min(_PROBE, offset)))
    return h.hexdigest()[:12]


def make_mark(f) -> Mark:
    """逐块数行，不把整个文件读进内存。"""
    f.seek(0)
    pos = offset = lines = 0
    while chunk := f.read(_CHUNK):
        last = chunk.rfind(b"\n")
        if last >= 0:
            lines += chunk.count(b"\n")
            offset = pos + last + 1
        pos += len(chunk)
    return Mark(offset, lines, _checksum(f, offset))


def valid(f, mark: Mark) -> bool:
    f.seek(0, os.SEEK_END)
    return f.tell() >= mark.offset and _checksum(f, mark.offset) == mark.check


def _seek_line(f, line: int) -> bool:
    f.seek(0)
    for _ in range(line):
        if not f.readline():
            return False
    return True


def read_from(f, start: Mark | int = 0, until: Mark | int | None = None) -> Iterator[tuple[int, str]]:
    """逐行给出 (行号, 原文)。游戏可能还在写，坏字节宽松解码，不至于让整个截取失败。"""
    if isinstance(until, Mark) and not valid(f, until):
        fail("--until 标记和这个日志对不上：游戏重启过，那段日志已经不在这里。"
             "到同目录找 godot<日期时间>.log，用 --log 指定后再截。")
    if isinstance(start, Mark):
        ok, no = valid(f, start), start.line
        if ok:
            f.seek(start.offset)
    else:
        ok, no = _seek_line(f, start), start
    if not ok:
        print("[提示] 起点和这个日志对不上：游戏大概重启过，改为从头截取。", file=sys.stderr)
        f.seek(0)
        no = 0
    if isinstance(until, Mark) and until.offset < f.tell() or isinstance(until, int) and until < no:
        fail("--until 在起点之前：两个标记是不是写反了？")
    while True:
        if isinstance(until, Mark) and f.tell() >= until.offset or isinstance(until, int) and no >= until:
            return
        raw = f.readline()
        if not raw:
            return
        no += 1
        yield no, raw.decode("utf-8", errors="replace").rstrip("\r\n")


def select(f, start: Mark | int = 0, until: Mark | int | None = None, greps: list[str] = (),
           errors_only: bool = False) -> Iterator[tuple[int, str]]:
    patterns = [re.compile(p) for p in DEFAULT_ERROR_PATTERNS] if errors_only else []
    for no, line in read_from(f, start, until):
        if greps and not any(g in line for g in greps):
            continue
        if patterns and not any(p.search(line) for p in patterns):
            continue
        yield no, redact(line)


def open_log(path: Path):
    if not path.is_file():
        fail(f"找不到日志文件：{path}（用 --log 指定）")
    try:
        return path.open("rb")
    except OSError as ex:
        fail(f"读不了日志文件：{ex}")


def main(argv: list[str] | None = None) -> int:
    # 输出被重定向到文件时统一 UTF-8，避免 Windows 代码页乱码；被替换成别的流（测试、IDE）时跳过。
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="按用例截取 STS2 的 godot.log（已脱敏）")
    ap.add_argument("--log", type=Path, default=None, help="日志文件路径，默认按系统推断")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mark", help="打印当前位置的标记，用例开始前和结束后各记一次")
    p_since = sub.add_parser("since", help="打印某个标记之后的内容")
    p_since.add_argument("since", type=parse_mark, metavar="标记", help="mark 打印的标记，或行号")
    p_since.add_argument("--grep", action="append", default=[], help="只保留含这段文字的行，可重复")
    p_err = sub.add_parser("errors", help="只打印错误和警告行")
    p_err.add_argument("--since", type=parse_mark, default=0, metavar="标记", help="从哪个标记之后开始，默认整个文件")
    for p in (p_since, p_err):
        p.add_argument("--until", type=parse_mark, default=None, metavar="标记", help="截到哪个标记为止，默认到文件末尾")
    args = ap.parse_args(argv)

    with open_log(args.log or default_log_path()) as f:
        if args.cmd == "mark":
            print(make_mark(f))
            return 0
        count = 0
        for no, line in select(f, args.since, args.until, getattr(args, "grep", []), args.cmd == "errors"):
            print(f"{no}: {line}")
            count += 1
    if not count:
        print("（没有符合条件的行）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
