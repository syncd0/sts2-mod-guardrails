#!/usr/bin/env python3
"""给实机测试者用的游戏日志小工具：按用例截取 godot.log，并去掉 Steam ID 和系统用户名。

STS2MCP 读不到游戏日志，测试者只能自己从 godot.log 里截。整场测试共用一个日志文件，
不分段的话很容易把上一条用例的报错算到下一条头上。每条用例开始和结束各记一个标记：

    python3 tools/gamelog.py mark                       # 用例开始前：打印标记 A
    python3 tools/gamelog.py mark                       # 用例结束后：打印标记 B
    python3 tools/gamelog.py since A --until B          # 只看这条用例期间的内容（已脱敏）
    python3 tools/gamelog.py since A --until B --grep 交易 --grep "[STS2 MCP]"   # 只看含这些字样的行
    python3 tools/gamelog.py errors --since A --until B # 只看错误行（ERROR / Exception / [错误] 等）
    python3 tools/gamelog.py diagnose --since A --until B # 把异常、堆栈和排查建议输出为 JSON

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
import json
import os
import re
import sys
from dataclasses import dataclass, field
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
_TIMESTAMP = re.compile(r"^(?:\d{4}-\d\d-\d\d[ T])?\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:\d\d)?(?=\s|$)")
_TAG = re.compile(r"^\[([^\]]+)\]\s*")
_LEVELS = {
    "ERROR": "error", "SCRIPT ERROR": "error", "USER SCRIPT ERROR": "error", "错误": "error",
    "CRITICAL": "error", "FATAL": "error", "FAIL": "error", "FAILED": "error",
    "WARNING": "warning", "WARN": "warning", "警告": "warning",
    "INFO": "info", "DEBUG": "info", "TRACE": "info",
}
_LEVEL_PREFIX = re.compile(
    r"^(" + "|".join(_LEVELS) + r")(?:\s*[:：]\s*|\s+|$)", re.IGNORECASE,
)
_UNHANDLED = re.compile(r"^unhandled exception\b[.:]?\s*", re.IGNORECASE)
_EXCEPTION = re.compile(r"(?<![\w.])(?:[\w+`]+\.)*\w*Exception(?=\s*(?::|：|$))")
_INNER = re.compile(r"^\s*(?:--->|Caused by:|InnerException:|<C# Error>)\s*(?:\(Inner Exception #\d+\)\s*)?")
_STACK_NOTE = re.compile(r"^\s*(?:--- End of |<---|GDScript backtrace\b|<(?:C#|C\+\+) Source>|<Stack Trace>|-\s+)")
_DOTNET_FRAME = re.compile(r"^\s*at\s+(?P<symbol>.+?)(?:\s+in\s+(?P<file>.+):(?:line\s+)?(?P<line>\d{1,9}))?\s*$")
_GODOT_FRAME = re.compile(r"^\s*(?:at:\s*|\[\d+\]\s*)(?P<symbol>.+?)\s*\((?P<file>.+):(?P<line>\d{1,9})\)\s*$")
_FRAME_ADDRESS = re.compile(r"\s+\[0x[\da-f]+\]$", re.IGNORECASE)
_MAX_EVIDENCE_LINES = 16
_MAX_EVIDENCE_CHARS = 500
_MAX_GROUPS = 30
# 归并时当作相同的部分：GUID、十六进制、独立的数字。CS0246 这类代码里的数字要保留。
_VARYING = re.compile(r"\b[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\b|\b0x[\da-f]+\b|(?<![\w.])\d+(?:\.\d+)*(?![A-Za-z_])", re.IGNORECASE)

_HINTS = (
    ("dependency_load", r"\b(?:ReflectionTypeLoadException|FileNotFoundException|FileLoadException|"
     r"DllNotFoundException|BadImageFormatException)\b|\b(?:Failed to load mod|Error loading mod)\b",
     "检查异常点名的程序集或文件。如果异常发生在模组加载时，查看 LoaderExceptions 或完整加载日志，并核对实际部署的版本和目录。"),
    ("api_mismatch", r"\b(?:TypeLoadException|MissingMethodException|MissingFieldException)\b",
     "核对实际运行的游戏和框架版本，再在对应版本的 DLL 上查询缺失的类型或成员及其签名。"),
    ("patch_target", r"\b(?:HarmonyException|undefined target method|no target method)\b|"
     r"补丁\s+.*(?:未能安装|安装异常|安装失败|没有任何目标)",
     "检查日志中的补丁类和目标方法，以及当前游戏版本的参数、重载和补丁类别。查看同一用例里的回滚和功能停用记录。"),
    ("patch_rollback", r"补丁\s+.*回滚失败",
     "确认有没有残留补丁。先保存这段日志，再重启游戏并在干净进程中验证补丁安装。"),
    ("feature_disabled", r"功能.*(?:停用|缺少补丁)",
     "核对功能表里该功能的必需补丁和更早的安装日志，定位缺失的补丁或初始化异常。"),
    ("legacy_id", r"\bID 自检失败|旧存档.*(?:读不出来|不兼容)",
     "对比异常中的旧 ID 和实际 ID，核对已发布的 ID 清单、注册顺序和旧 ID 映射。"),
    ("null_reference", r"\bNullReferenceException\b",
     "查看堆栈指向的方法及其首个可确认的模组调用点，记录当时的对象状态和触发步骤。"),
)
_HINTS = tuple((key, re.compile(pattern, re.IGNORECASE), step) for key, pattern, step in _HINTS)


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


def read_from(f, start: Mark | int = 0, until: Mark | int | None = None, *,
              strict_start: bool = False) -> Iterator[tuple[int, str]]:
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
        if strict_start:
            fail("--since 和这个日志对不上：检查行号，或用 --log 指定生成标记的原日志。")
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


@dataclass
class LogEvent:
    log_line: int
    severity: str
    channel: str | None
    message: str
    exceptions: list[str] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    evidence_truncated: bool = False
    frame: str | None = None
    source: dict | None = None

    def capture(self, no: int, line: str) -> None:
        if len(self.evidence) == _MAX_EVIDENCE_LINES:
            self.evidence_truncated = True
            return
        self.evidence_truncated |= len(line) > _MAX_EVIDENCE_CHARS
        self.evidence.append({"log_line": no, "text": line[:_MAX_EVIDENCE_CHARS]})

    def add_exceptions(self, text: str) -> None:
        for match in _EXCEPTION.finditer(_UNHANDLED.sub("", text, count=1)):
            name = match.group()
            if name not in self.exceptions:
                self.exceptions.append(name)

    def add_continuation(self, no: int, line: str) -> bool:
        frame = _DOTNET_FRAME.fullmatch(line) or _GODOT_FRAME.fullmatch(line)
        inner = _INNER.match(line)
        # 某些日志先输出错误说明，再把异常类型写到下一行。
        wrapped_exception = (self.severity == "error" and len(self.evidence) == 1 and not self.exceptions
                             and (self.message.endswith((":", "：")) or _UNHANDLED.fullmatch(self.message))
                             and _EXCEPTION.match(line.lstrip()))
        if not (frame or inner or wrapped_exception or _STACK_NOTE.match(line)):
            return False
        if frame:
            symbol = _FRAME_ADDRESS.sub("", frame["symbol"])
            if self.frame is None:
                self.frame = symbol
            if self.source is None and frame["line"] and int(frame["line"]) > 0:
                self.source = {"file": frame["file"], "line": int(frame["line"]),
                               "symbol": symbol, "log_line": no}
        if inner:
            self.add_exceptions(line[inner.end():])
        if wrapped_exception:
            self.add_exceptions(line.lstrip())
        self.capture(no, line)
        return True


def _start_event(no: int, line: str) -> LogEvent | None:
    message = _TIMESTAMP.sub("", line.lstrip(), count=1).lstrip()
    channels = []
    severity = None
    while message:
        tag = _TAG.match(message)
        if tag:
            name = tag[1]
            level = _LEVELS.get(name.upper())
            if level:
                severity = severity or level
            elif not _TIMESTAMP.fullmatch(name):
                channels.append(name)
            message = message[tag.end():].lstrip(":： ")
            continue
        prefix = _LEVEL_PREFIX.match(message)
        if prefix and severity is None:
            severity = _LEVELS[prefix[1].upper()]
            message = message[prefix.end():]
            continue
        break
    if not severity and (_UNHANDLED.match(message) or _EXCEPTION.match(message)):
        severity = "error"
    if severity not in ("error", "warning"):
        return None
    event = LogEvent(no, severity, " / ".join(channels) or None, message.strip())
    event.add_exceptions(event.message)
    event.capture(no, line)
    return event


def _groups_for(lines: Iterator[tuple[int, str]]) -> tuple[int, list[dict]]:
    groups = {}
    event = None
    scanned = 0

    def record(event: LogEvent) -> None:
        source = event.source
        location = (source["file"], source["line"]) if source else None
        key = (event.severity, event.channel, _VARYING.sub("#", event.message), tuple(event.exceptions),
               event.frame, location)
        message = event.message[:_MAX_EVIDENCE_CHARS]
        if key not in groups:
            groups[key] = {
                "severity": event.severity, "channel": event.channel,
                "message": message, "numbers_vary": False, "exception_types": event.exceptions,
                "count": 0, "first_log_line": event.log_line, "last_log_line": event.log_line,
                "frame": event.frame, "source": source, "evidence": event.evidence,
                "evidence_truncated": event.evidence_truncated,
            }
        groups[key]["count"] += 1
        groups[key]["numbers_vary"] |= message != groups[key]["message"]
        groups[key]["last_log_line"] = event.log_line

    for no, raw in lines:
        scanned += 1
        line = redact(raw)
        if event and event.add_continuation(no, line):
            continue
        if event:
            record(event)
        event = _start_event(no, line)
    if event:
        record(event)

    for group in groups.values():
        text = " ".join((group["evidence"][0]["text"], *group["exception_types"]))
        hints = [{"id": name, "confidence": "possible", "next_step": step}
                 for name, pattern, step in _HINTS if pattern.search(text)]
        group["hints"] = hints or [{
            "id": "review_context", "confidence": "unknown",
            "next_step": "对照标记范围内的前后日志、游戏和模组版本及测试步骤。根据堆栈或补充日志确认原因。",
        }]
    return scanned, list(groups.values())


def _diagnosis_reply(status: str, result: dict, code: int) -> int:
    print(json.dumps({"schema": 1, "status": status, "result": result}, ensure_ascii=False))
    return code


def _invalid_diagnosis(message: str) -> int:
    return _diagnosis_reply("invalid_input", {"message": redact(message)}, 2)


class LogParser(argparse.ArgumentParser):
    diagnostic_errors = False

    def error(self, message: str) -> None:
        if self.diagnostic_errors:
            self.exit(_invalid_diagnosis(message))
        super().error(message)


def _diagnose(path: Path, start: Mark | int, until: Mark | int | None) -> int:
    try:
        with open_log(path) as f:
            scanned, groups = _groups_for(read_from(f, start, until, strict_start=True))
    except (OSError, SystemExit) as ex:
        return _invalid_diagnosis(str(ex))
    result = {
        "log": redact(str(path)),
        "since": str(start) if isinstance(start, Mark) else start,
        "until": str(until) if isinstance(until, Mark) else until,
        "lines_scanned": scanned,
        "occurrences": sum(group["count"] for group in groups),
        "group_total": len(groups),
        # 放不下时先保留错误，同级按出现顺序
        "groups": groups if len(groups) <= _MAX_GROUPS
        else sorted(groups, key=lambda group: group["severity"] != "error")[:_MAX_GROUPS],
    }
    if groups:
        return _diagnosis_reply("findings", result, 1)
    # 一行都没扫到，说明不了没有错误
    return _diagnosis_reply("ok", result, 0) if scanned else _diagnosis_reply("unobserved", result, 1)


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
    ap = LogParser(description="按用例截取 STS2 的 godot.log（已脱敏）")
    ap.add_argument("--log", type=Path, default=None, help="日志文件路径，默认按系统推断")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mark", help="打印当前位置的标记，用例开始前和结束后各记一次")
    p_since = sub.add_parser("since", help="打印某个标记之后的内容")
    p_since.add_argument("since", type=parse_mark, metavar="标记", help="mark 打印的标记，或行号")
    p_since.add_argument("--grep", action="append", default=[], help="只保留含这段文字的行，可重复")
    p_err = sub.add_parser("errors", help="只打印错误和警告行")
    p_diagnose = sub.add_parser("diagnose", help="把错误、堆栈和排查建议输出为 JSON")
    p_diagnose.diagnostic_errors = True
    p_diagnose.add_argument("--json", action="store_true", default=True, help="输出 JSON（默认）")
    for p in (p_err, p_diagnose):
        p.add_argument("--since", type=parse_mark, default=0, metavar="标记", help="从哪个标记之后开始，默认整个文件")
    for p in (p_since, p_err, p_diagnose):
        p.add_argument("--until", type=parse_mark, default=None, metavar="标记", help="截到哪个标记为止，默认到文件末尾")
    args, extra = ap.parse_known_args(argv)
    if extra:
        parser = p_diagnose if args.cmd == "diagnose" else ap
        parser.error("unrecognized arguments: " + " ".join(extra))

    path = args.log or default_log_path()
    if args.cmd == "diagnose":
        return _diagnose(path, args.since, args.until)
    with open_log(path) as f:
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
