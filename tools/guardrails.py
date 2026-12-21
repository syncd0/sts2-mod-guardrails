#!/usr/bin/env python3
"""STS2 模组静态护栏检查（不需要游戏，不需要编译）。支持 RitsuLib、BaseLib 和直接用 Harmony 的模组。

用法：
  python3 -I tools/guardrails.py [check] [--config guardrails.json] [--against 旧版清单.json] [--strict] [--json]
  python3 -I tools/guardrails.py snapshot [--config guardrails.json] [--allow-removals]
  （Windows 上把 python3 换成 py -3 或 python）

check     运行全部规则。有「错误」时退出码为 1；--strict 时「警告」也算失败。配置无效或找不到源码时退出码为 2。
snapshot  记录当前所有模型的 ID 依据和存档字段，写入 ID 清单。
          每次发布后运行一次并提交清单；之后 check 会拦下改名或删除。
          新清单会丢掉旧清单里的内容时拒绝写入，除非加 --allow-removals。

配置文件见 templates/guardrails.json（RitsuLib）和 templates/guardrails-baselib.json（BaseLib），所有键都可省略。
"framework" 选预设：ritsulib（默认）、baselib、harmony。规则可以在配置的 rules 里改级别（error / warn / off），
也可以在代码行上（或上一行）写 `// guardrails:allow <规则名> <理由>` 单点放行。
"""
from __future__ import annotations

import argparse
import fnmatch
import functools
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

VANILLA_MODEL_ROOTS = ['RelicModel', 'CardModel', 'PowerModel', 'EventModel', 'AncientEventModel',
                       'EnchantmentModel', 'PotionModel', 'OrbModel', 'AfflictionModel', 'MonsterModel',
                       'CharacterModel', 'EncounterModel', 'ActModel', 'ModifierModel',
                       'CardPoolModel', 'RelicPoolModel', 'PotionPoolModel']

# BaseLib 里实现了 ICustomModel 的基类：继承它们的模型，ID 前面会加上「根命名空间大写-」。
BASELIB_CUSTOM_ROOTS = ['CustomCardModel', 'CustomRelicModel', 'CustomPotionModel', 'CustomPowerModel',
                        'CustomTemporaryPowerModel', 'CustomTemporaryPowerModelWrapper', 'CustomOrbModel',
                        'CustomEnchantmentModel', 'CustomEventModel', 'CustomAncientModel', 'CustomEncounterModel',
                        'CustomMonsterModel', 'CustomPetModel', 'CustomActModel', 'CustomCharacterModel',
                        'PlaceholderCharacterModel', 'CustomModifierModel', 'CustomCardPoolModel',
                        'CustomRelicPoolModel', 'CustomPotionPoolModel', 'CustomSingletonModel']
# 必须带 [Pool] 的 BaseLib 基类（没有它，BaseLib 在注册时抛异常）。
BASELIB_POOL_ROOTS = ['CustomCardModel', 'CustomRelicModel', 'CustomPotionModel']

DEFAULT_CONFIG = {
    'framework': 'ritsulib',
    'source': '.',
    'exclude': ['bin', 'obj', '.git', 'node_modules'],
    'localization': 'assets/localization',
    'patch_interface': 'IPatchMethod',
    'patch_registry_files': ['FeatureTable*.cs'],
    'patch_registry_pattern': r'HookSpec\.(?:Of|Dynamic)<\s*([\w.]+)\s*>|HookSpec\.Harmony\(\s*typeof\(\s*([\w.]+)\s*\)\s*\)',
    'patch_register_doc': None,
    'model_roots': VANILLA_MODEL_ROOTS,
    'id_manifest': 'guardrails-ids.json',
    # static-state 规则默认放过的东西：反射结果和贴图之类的全局缓存，以及「只记一次日志」的开关。
    'static_state_ignore_types': r'\b(?:FieldInfo|MethodInfo|PropertyInfo|ConstructorInfo|Type|Texture2D|ImageTexture|'
                                 r'AtlasTexture|Shader|StyleBox\w*|Font|PackedScene|Logger|Harmony)\b',
    'static_state_ignore_names': r'^_?(?:logged|reported|warned)|(?:logged|reported|warned|attempted)$',
    'rules': {},
}

# 框架预设：先套默认值，再套预设，最后套用户配置（rules 按键合并，用户的优先）。
FRAMEWORK_PRESETS = {
    'ritsulib': {
        'patch_style': 'ritsulib', 'id_scheme': 'full-name', 'extra_model_roots': [],
        'rules': {'patch-ungated': 'off', 'patch-double-install': 'off',
                  'baselib-pool-missing': 'off', 'baselib-saved-field': 'off'},
    },
    'harmony': {
        'patch_style': 'harmony', 'id_scheme': 'full-name', 'extra_model_roots': [],
        'rules': {'legacy-harmony': 'off', 'baselib-pool-missing': 'off', 'baselib-saved-field': 'off'},
    },
    'baselib': {
        'patch_style': 'harmony', 'id_scheme': 'baselib', 'extra_model_roots': BASELIB_CUSTOM_ROOTS + ['ConstructedCardModel'],
        'rules': {'legacy-harmony': 'off'},
    },
}

LEVELS = ('error', 'warn', 'off')

# 规则名 → (默认级别, 一句话说明)。说明会出现在 --help 和 README 里。
RULES = {
    'source-parse': ('error', 'C# 文件的括号不配对：扫描结果不可信'),
    'loc-parse': ('error', '本地化 JSON 解析失败或某种语言缺表'),
    'loc-keys': ('error', '各语言同一张表的键不一致'),
    'loc-bbcode': ('error', 'BBCode 标签不配对'),
    'patch-unregistered': ('error', '补丁类没有登记进功能表，不会被安装'),
    'patch-dangling': ('error', '登记了补丁，但找不到这个类（或它不是补丁类）'),
    'patch-undocumented': ('warn', '补丁类没写进补丁登记表（说明为何原生钩子和框架做不到）'),
    'legacy-harmony': ('warn', '（RitsuLib）旧式 [HarmonyPatch] 补丁：绕过了功能表，失败时不会停用功能'),
    'patch-ungated': ('warn', '（Harmony/BaseLib）补丁类不受功能表管理：装不上只记日志'),
    'patch-double-install': ('error', '（Harmony/BaseLib）登记进功能表的补丁还会被 PatchAll/TryPatchAll 再装一次'),
    'nondeterministic-random': ('error', '非确定性随机：联机时主机和客户端会算出不同结果'),
    'melted-relic-lookup': ('warn', 'GetRelic<T>() 可能命中已融化的副本，改用只取未融化遗物的查询'),
    'async-void-hook': ('error', 'async void 补丁方法：Harmony 不会等待它，异常也会丢失'),
    'static-state': ('warn', '可变静态字段没有登记到 RunScope，状态会带进下一局'),
    'empty-catch': ('warn', '空 catch：失败被静默吞掉'),
    'baselib-pool-missing': ('error', '（BaseLib）卡牌/遗物/药水没有 [Pool]：BaseLib 注册时抛异常'),
    'baselib-saved-field': ('error', '（BaseLib）SavedSpireField 不是静态字段、存档键重复，或名字读不出来'),
    'id-manifest': ('error', '模型 ID 重复或读不出来，或者相对 ID 清单被改名、删除：旧存档和联机会坏'),
}


class ConfigError(Exception):
    """配置或环境有问题，检查结果不可信：退出码 2，不输出「通过」。"""


@dataclass
class Finding:
    rule: str
    level: str
    message: str
    file: str = ''
    line: int = 0


# ---------- C# 扫描 ----------
#
# 这里不是完整的 C# 解析器，只认护栏规则需要的结构：注释和字符串、类声明、特性、命名空间、存档字段。
# 原则：认不出来的写法要报错，不能猜一个值，也不能当作不存在。

_STRING_START = re.compile(r'[$@]*"')
_CHAR = re.compile(r"'(?:\\.[^']*|[^'\\\n])'")


class _Lexer:
    """把源码变成两份等长的文本：code 去掉注释和字符串内容，text 只去掉注释。插值 {…} 里的代码两份都保留。"""

    def __init__(self, src: str):
        self.src, self.n = src, len(src)
        self.code, self.text = list(src), list(src)

    def blank(self, a: int, b: int, comment: bool = False):
        for k in range(a, min(b, self.n)):
            if self.src[k] not in '\r\n':
                self.code[k] = ' '
                if comment:
                    self.text[k] = ' '

    def find(self, what: str, i: int) -> int:
        j = self.src.find(what, i)
        return self.n if j < 0 else j

    def run(self, i: int = 0, hole: bool = False) -> int:
        """扫描代码。hole=True 时停在插值表达式的右花括号上并返回它的位置。"""
        src, depth, line_start = self.src, 0, True
        while i < self.n:
            c = src[i]
            if c == '\n':
                line_start = True; i += 1; continue
            if c in ' \t\r':
                i += 1; continue
            if c == '/' and src.startswith('//', i) or c == '#' and line_start and not hole:  # 注释、预处理指令
                j = self.find('\n', i)
                self.blank(i, j, True); i = j; continue
            line_start = False
            if c == '/' and src.startswith('/*', i):
                j = self.find('*/', i + 2) + 2
                self.blank(i, j, True); i = min(j, self.n); continue
            if c in '$@"':
                m = _STRING_START.match(src, i)
                if m:
                    i = self.string(m.group()[:-1], m.end() - 1); continue
            if c == "'":
                m = _CHAR.match(src, i)
                if m:
                    self.blank(i + 1, m.end() - 1); i = m.end(); continue
            if hole:
                if c in '([{':
                    depth += 1
                elif c in ')]}':
                    if depth == 0 and c == '}':
                        return i
                    depth -= 1
                elif c == ':' and depth == 0 and src[i + 1:i + 2] != ':' and src[i - 1] != ':':  # {值:格式}
                    j = self.find('}', i)
                    self.blank(i, j); return j
            i += 1
        return self.n

    def string(self, prefix: str, q: int) -> int:
        """q 是开头的引号。返回字符串之后的位置。"""
        src, dollars, verbatim = self.src, prefix.count('$'), '@' in prefix
        quotes = 1
        while src.startswith('"', q + quotes):
            quotes += 1
        raw = quotes >= 3 and not verbatim
        j = q + (quotes if raw else 1)
        while j < self.n:
            c = src[j]
            if c == '"':
                run = 1
                while src.startswith('"', j + run):
                    run += 1
                if raw:
                    self.blank(j, j + run if run < quotes else j + run - quotes)
                    j += run
                    if run >= quotes:
                        return j
                elif verbatim and run >= 2:
                    self.blank(j, j + 2); j += 2
                else:
                    return j + 1
            elif c == '{' and dollars:
                run = 1
                while src.startswith('{', j + run):
                    run += 1
                self.blank(j, j + run)
                opens = run >= dollars if raw else run % 2 == 1  # 普通插值里 {{ 是转义
                j += run
                if opens:
                    j = self.run(j, hole=True)
                    self.blank(j, j + dollars); j += dollars
            elif c == '\\' and not raw and not verbatim:
                self.blank(j, j + 2); j += 2
            elif c == '\n' and not raw and not verbatim:
                return j  # 没闭合的普通字符串到行尾为止
            else:
                self.blank(j, j + 1); j += 1
        return self.n


def lex_csharp(src: str) -> tuple[str, str]:
    """返回 _Lexer 的 (code, text)。长度和换行位置都与原文一致。"""
    lx = _Lexer(src)
    lx.run()
    return ''.join(lx.code), ''.join(lx.text)


def well_nested(code: str) -> bool:
    """三种括号都正确嵌套。只数花括号不够：圆括号多一个，后面的配对就全错位了。"""
    stack = []
    for m in re.finditer(r'[()\[\]{}]', code):
        ch = m.group()
        if ch in '([{':
            stack.append(')]}'['([{'.index(ch)])
        elif not stack or stack.pop() != ch:
            return False
    return not stack


def _drop_else_branches(src: str) -> str:
    """只留每组 #if 的第一个分支。两个分支各写了一遍同一处代码时，括号会多出来。"""
    out, stack = [], []
    for line in src.splitlines(keepends=True):
        m = re.match(r'\s*#\s*(if|elif|else|endif)\b', line)
        if m:
            if m.group(1) == 'if':
                stack.append(False)
            elif stack and m.group(1) == 'endif':
                stack.pop()
            elif stack:
                stack[-1] = True
        out.append(re.sub(r'[^\r\n]', ' ', line) if any(stack) and not m else line)
    return ''.join(out)


@dataclass
class Source:
    path: str          # 相对 source 根目录，用 / 分隔（Windows 上也一样）
    raw: str           # 原文（用于读取 guardrails:allow 注释）
    code: str = ''     # 去掉注释和字符串内容后的文本，字符位置和行号与原文一致
    text: str = ''     # 只去掉注释，字符串还在，位置同样一致
    balanced: bool = True
    raw_lines: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.raw_lines = self.raw.splitlines()
        self.code, self.text = lex_csharp(self.raw)
        if not well_nested(self.code):
            code, text = lex_csharp(_drop_else_branches(self.raw))
            self.balanced = well_nested(code)
            if self.balanced:
                self.code, self.text = code, text

    def line_of(self, index: int) -> int:
        return self.code.count('\n', 0, index) + 1

    def allowed(self, rule: str, line: int) -> bool:
        marker = re.compile(r'guardrails:allow\s+([\w,\- ]+)')
        for ln in (line, line - 1):
            if 1 <= ln <= len(self.raw_lines):
                m = marker.search(self.raw_lines[ln - 1])
                if m and rule in re.split(r'[\s,]+', m.group(1)):
                    return True
        return False


def match_bracket(code: str, i: int) -> int:
    """code[i] 是 ( [ {：返回配对括号的位置，找不到返回文本长度。"""
    depth = 0
    for k in range(i, len(code)):
        if code[k] in '([{':
            depth += 1
        elif code[k] in ')]}':
            depth -= 1
            if depth == 0:
                return k
    return len(code)


def match_angle(code: str, i: int) -> int:
    """code[i] 是泛型的 <：返回配对的 >。"""
    depth = 0
    for k in range(i, len(code)):
        if code[k] == '<':
            depth += 1
        elif code[k] == '>':
            depth -= 1
            if depth == 0:
                return k
        elif code[k] in ';{':
            break
    return len(code)


def skip_ws(code: str, i: int) -> int:
    while i < len(code) and code[i].isspace():
        i += 1
    return i


def split_top(code: str, a: int, b: int, angles: bool = True) -> list[tuple[int, int]]:
    """按最外层逗号切开 code[a:b]。angles=False 时不把 < > 当括号（表达式里它可能是小于号）。"""
    opens, closes = ('([{<', ')]}>') if angles else ('([{', ')]}')
    depth, start, out = 0, a, []
    for k in range(a, b):
        ch = code[k]
        if ch in opens:
            depth += 1
        elif ch in closes and not (ch == '>' and code[k - 1] == '='):
            depth -= 1
        elif ch == ',' and depth == 0:
            out.append((start, k)); start = k + 1
    if code[start:b].strip():
        out.append((start, b))
    return out


def open_before(code: str, i: int) -> int:
    """i 之前最近的、到 i 为止还没闭合的左括号；没有返回 -1。"""
    depth = 0
    for k in range(i - 1, -1, -1):
        if code[k] in ')]}':
            depth += 1
        elif code[k] in '([{':
            if depth == 0:
                return k
            depth -= 1
    return -1


def attributes_start(code: str, pos: int) -> int:
    """往回吃掉紧挨在 pos 前面的 [特性] 块，返回第一个块的起点（没有就是 pos）。"""
    while True:
        k = pos
        while k > 0 and code[k - 1].isspace():
            k -= 1
        start = open_before(code, k - 1) if k > 0 and code[k - 1] == ']' else -1
        if start < 0:
            return pos
        pos = start


def type_ref(text: str) -> tuple[str, int]:
    """`global::Foo.Bar<Baz>(参数)` → (`Foo.Bar`, 1)：去掉泛型和构造参数的名字，以及泛型参数个数。"""
    text = re.sub(r'^\s*global\s*::\s*', '', text)
    out, i, arity = [], 0, 0
    while i < len(text):
        if text[i] == '<':
            end = match_angle(text, i)
            arity = len(split_top(text, i + 1, end)); i = end + 1; continue
        if text[i] == '(':
            break
        if text[i] == '.':
            arity = 0
        if not text[i].isspace() and text[i] not in '?@':
            out.append(text[i])
        i += 1
    return ''.join(out), arity


def short_type(text: str) -> str:
    """`Foo.Bar<Baz>` → `Bar`。"""
    return type_ref(text)[0].split('.')[-1]


@dataclass
class Decl:
    """源码里的一处类声明。partial 类有多处。"""
    short: str
    arity: int
    bases: list[str]     # 冒号后面的类型，原样文本
    modifiers: str
    src: Source
    pos: int             # 修饰符的起点
    name_pos: int        # class 关键字
    body_start: int      # {（没有类体时是 ;）
    body_end: int        # }
    namespace: str = ''
    outers: tuple = ()

    def __post_init__(self):
        self.attrs = attributes_start(self.src.code, self.pos)

    @property
    def attrs_code(self) -> str:
        return self.src.code[self.attrs:self.pos]


@dataclass
class ClassInfo:
    """一个类：同名的 partial 声明合并在一起。"""
    decls: list[Decl]

    def __post_init__(self):
        main = next((d for d in self.decls if d.bases), self.decls[0])
        self.short, self.arity, self.namespace, self.outers = main.short, main.arity, main.namespace, main.outers
        self.src = main.src
        self.line = main.src.line_of(main.name_pos)
        self.full = '.'.join(x for x in [main.namespace, *main.outers, main.short] if x)
        self.abstract = any(re.search(r'\b(?:abstract|static)\b', d.modifiers) for d in self.decls)
        self.attrs_code = '\n'.join(d.attrs_code for d in self.decls)
        # 基类只可能写在第一位；各处 partial 可能有的写基类、有的只写接口，所以都留着。
        self.base_refs = [(d.src, d.bases[0]) for d in self.decls if d.bases]

    def implements(self, name: str) -> bool:
        return any(short_type(b) == name for d in self.decls for b in d.bases)


_CLASS = re.compile(r'((?:\b(?:public|internal|private|protected|sealed|abstract|static|partial|file|unsafe|new)\s+)*)'
                    r'\bclass\s+@?(\w+)')


def parse_decls(s: Source) -> list[Decl]:
    code, decls = s.code, []
    spaces = []  # (起点, 终点, 名字)
    for m in re.finditer(r'\bnamespace\s+([\w.@\s]+?)\s*([;{])', code):
        name = re.sub(r'[\s@]', '', m.group(1))
        if m.group(2) == '{':
            spaces.append((m.start(), match_bracket(code, m.end() - 1), name))
        else:  # 文件范围命名空间：到文件末尾，或到下一个（不合法但测试样例里有）同类声明为止
            spaces = [(a, m.start() if b == len(code) else b, n) for a, b, n in spaces] + [(m.start(), len(code), name)]
    for m in _CLASS.finditer(code):
        if m.group(2) == 'where':  # where T : class where U : …
            continue
        i, arity = skip_ws(code, m.end()), 0
        if code.startswith('<', i):
            end = match_angle(code, i)
            arity = len(split_top(code, i + 1, end)); i = skip_ws(code, end + 1)
        if code.startswith('(', i):  # 主构造函数
            i = skip_ws(code, match_bracket(code, i) + 1)
        header, stop = i, None
        while i < len(code):  # 找类体，跳过基类构造参数里的括号
            if code[i] in '([':
                i = match_bracket(code, i)
            elif code[i] in '{;':
                stop = i; break
            i += 1
        if stop is None:
            continue
        bases = []
        if code.startswith(':', header):
            where = re.search(r'\bwhere\s+\w+\s*:', code[header:stop])
            end = header + where.start() if where else stop
            bases = [code[a:b].strip() for a, b in split_top(code, header + 1, end)]
        elif code[header:stop].strip() and not re.match(r'where\b', code[header:stop]):
            continue  # `class` 出现在别的地方
        decls.append(Decl(m.group(2), arity, bases, m.group(1), s, m.start(), code.index('class', m.start()),
                          stop, match_bracket(code, stop) if code[stop] == '{' else stop,
                          '.'.join(n for a, b, n in spaces if a < m.start() < b)))
    for d in decls:
        d.outers = tuple(o.short for o in decls if o.body_start < d.pos and d.body_end < o.body_end)
    return decls


def parse_aliases(s: Source) -> tuple[dict, dict]:
    """using 别名 = 类型; 返回 (本文件的, global 的)。"""
    local, shared = {}, {}
    for m in re.finditer(r'^[ \t]*(global\s+)?using\s+(?:unsafe\s+)?(\w+)\s*=\s*([^;=]+);', s.code, re.M):
        (shared if m.group(1) else local)[m.group(2)] = m.group(3).strip()
    return local, shared


def read_string(text: str) -> str | None:
    """整段文本恰好是一个字符串字面量（非插值）时返回内容。"""
    text = text.strip()
    for rx in (r'"((?:[^"\\\n]|\\.)*)"', r'@"((?:[^"]|"")*)"', r'(?s)"{3,}\s*([^"]*?)\s*"{3,}'):
        m = re.fullmatch(rx, text)
        if m:
            return m.group(1)
    return None


def load_config(path: Path | None) -> tuple[dict, Path]:
    base = Path.cwd()
    if path is None and (base / 'guardrails.json').exists():
        path = base / 'guardrails.json'
    user: dict = {}
    if path is not None:
        user = read_json(path, '配置')
        base = path.resolve().parent
    known = set(DEFAULT_CONFIG) | {k for p in FRAMEWORK_PRESETS.values() for k in p}
    unknown = sorted(k for k in user if k not in known and not k.startswith(('$', '_', '//')))
    if unknown:
        raise ConfigError(f'配置里有不认识的键：{"、".join(unknown)}')
    framework = user.get('framework', DEFAULT_CONFIG['framework'])
    if not isinstance(framework, str) or framework not in FRAMEWORK_PRESETS:
        raise ConfigError(f'未知的 framework：{framework}（可选 {"、".join(FRAMEWORK_PRESETS)}）')
    rules = user.get('rules', {})
    if not isinstance(rules, dict):
        raise ConfigError('rules 应该是「规则名: 级别」的对象')
    for rule, level in rules.items():
        if rule not in RULES:
            raise ConfigError(f'配置里有未知规则：{rule}')
        if not isinstance(level, str) or level not in LEVELS:
            raise ConfigError(f'规则 {rule} 的级别无效：{json.dumps(level, ensure_ascii=False)}（只能是 {"、".join(LEVELS)}）')
    preset = FRAMEWORK_PRESETS[framework]
    cfg = dict(DEFAULT_CONFIG)
    cfg.update({k: v for k, v in preset.items() if k != 'rules'})
    cfg.update({k: v for k, v in user.items() if k != 'rules'})
    cfg['rules'] = {**preset['rules'], **rules}
    for key in ('exclude', 'patch_registry_files', 'model_roots', 'extra_model_roots'):
        if not isinstance(cfg[key], list) or not all(isinstance(x, str) for x in cfg[key]):
            raise ConfigError(f'{key} 应该是字符串数组')
    for key in ('localization', 'patch_register_doc'):
        if cfg[key] is not None and not isinstance(cfg[key], str):
            raise ConfigError(f'{key} 应为字符串或 null')
    for key in ('source', 'id_manifest', 'patch_interface'):
        if not isinstance(cfg[key], str) or not cfg[key]:
            raise ConfigError(f'{key} 应该是非空字符串')
    for key in ('patch_registry_pattern', 'static_state_ignore_types', 'static_state_ignore_names'):
        try:
            re.compile(cfg[key])
        except (re.error, TypeError) as e:
            raise ConfigError(f'{key} 不是合法的正则：{e}')
    cfg['model_roots'] = cfg['model_roots'] + cfg['extra_model_roots']
    return cfg, base


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    # 默认 JSON 解码会让最后一个同名键覆盖前面的内容，清单里的存档字段会静默消失。
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'重复的键：{key}')
        result[key] = value
    return result


def read_json(path: Path, what: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_object)
    except (OSError, ValueError, RecursionError) as e:
        raise ConfigError(f'{what} {path.name} 读不了：{e}')
    if not isinstance(data, dict):
        raise ConfigError(f'{what} {path.name} 顶层应该是对象')
    return data


def read_manifest(path: Path) -> dict:
    """check 和 snapshot 共用。旧版可以没有 scheme，但不能把损坏的文件当作空基线。"""
    data = read_json(path, 'ID 清单')

    def check_names(value, field):
        if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
            raise ConfigError(f'ID 清单 {path.name} 的 {field} 应该是非空字符串组成的数组')

    if data.get('scheme', 'full-name') not in ('full-name', 'baselib'):
        raise ConfigError(f'ID 清单 {path.name} 的 scheme 应为 full-name 或 baselib')
    if not isinstance(data.get('models'), dict):
        raise ConfigError(f'ID 清单 {path.name} 缺少 models 对象或类型错误')
    for name, info in data['models'].items():
        if not name.strip() or not isinstance(info, dict):
            raise ConfigError(f'ID 清单 {path.name} 的模型名不能为空，模型内容应为对象：{name!r}')
        check_names(info.get('saved', []), f'{name}.saved')
    check_names(data.get('saved_fields', []), 'saved_fields')
    return data


def level_of(cfg: dict, rule: str) -> str:
    return cfg['rules'].get(rule, RULES[rule][0])


def collect_sources(root: Path, exclude: list[str]) -> list[Source]:
    if not root.is_dir():
        raise ConfigError(f'源码目录不存在：{root}（检查配置里的 source）')

    def fail(e: OSError):
        raise ConfigError(f'源码目录遍历失败：{e}')

    # 护栏仓库本身放在模组目录里时（CI 模板检出到 .guardrails，或者用子模块），它的源码和故障样例不算模组代码。
    tool = Path(__file__).resolve().parent.parent
    skip = tool if root in tool.parents and (tool / 'src' / 'Guardrails' / 'Core').is_dir() else None
    sources = []
    for d, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = sorted(x for x in dirs if x not in exclude and Path(d) / x != skip)
        for f in sorted(files):
            if f.endswith('.cs'):
                p = Path(d) / f
                sources.append(Source(p.relative_to(root).as_posix(), p.read_text(encoding='utf-8-sig', errors='replace')))
    if not sources:
        raise ConfigError(f'{root} 里没有任何 .cs 文件（检查配置里的 source 和 exclude）')
    return sources


@dataclass
class SavedField:
    """一处 SavedSpireField 声明。key 是存档键，读不出来时为 None，why 说明原因。"""
    key: str | None
    static: bool
    src: Source
    line: int
    why: str = ''


# 一个问题：(规则, 说明, 文件, 行号)，与 Checker.add 的参数一致。
Problem = tuple[str, str, Source, int]

# 功能表里调用内置工厂，等于登记了对应的补丁类（登记写在适配目录里，不在模组的功能表文件里）。
BUILTIN_PATCHES = {'RunScopeResetPatch': 'GuardrailsRitsuLib.RunScopeFeature',
                   'RunScopeResetHarmonyPatch': 'GuardrailsHarmony.RunScopeFeature'}


class Checker:
    def __init__(self, cfg: dict, base: Path):
        self.cfg = cfg
        self.base = base
        self.root = (base / cfg['source']).resolve()
        self.findings: list[Finding] = []
        self.notes: list[str] = []
        self.sources = collect_sources(self.root, cfg['exclude'])
        self.decls = {s.path: parse_decls(s) for s in self.sources}
        grouped: dict[tuple, list[Decl]] = {}
        for s in self.sources:
            for d in self.decls[s.path]:
                grouped.setdefault((d.namespace, d.outers, d.short, d.arity), []).append(d)
        self.classes = [ClassInfo(ds) for ds in grouped.values()]
        self.by_short: dict[str, list[ClassInfo]] = {}
        for c in self.classes:
            self.by_short.setdefault(c.short, []).append(c)
        aliases = {s.path: parse_aliases(s) for s in self.sources}
        shared = {k: v for _, g in aliases.values() for k, v in g.items()}
        self.aliases = {path: {**shared, **local} for path, (local, _) in aliases.items()}
        self.consts: dict[str, set[str]] = {}
        for s in self.sources:
            for m in re.finditer(r'\bconst\s+string\s+(\w+)\s*=\s*([^;]*);', s.text):
                self.consts.setdefault(m.group(1), set()).add(read_string(m.group(2)))

    def silenced(self, rule: str, src: Source | None, line: int) -> bool:
        """规则关掉了，或者这一行写了 guardrails:allow。"""
        return level_of(self.cfg, rule) == 'off' or bool(src and line and src.allowed(rule, line))

    def add(self, rule: str, message: str, src: Source | None = None, line: int = 0):
        if not self.silenced(rule, src, line):
            self.findings.append(Finding(rule, level_of(self.cfg, rule), message, src.path if src else '', line))

    # ---------- 类型关系 ----------
    def lineage(self, c: ClassInfo) -> tuple[list[str], list[ClassInfo]]:
        """c 的全部基类：短名（一直追到本工程之外的第一个类型）和其中属于本工程的类。"""
        names, infos, queue, seen = [], [], [c], {id(c)}
        while queue:
            cur = queue.pop(0)
            for src, ref in cur.base_refs:
                name, arity = type_ref(ref)
                for _ in range(5):  # using 别名可以套别名
                    target = self.aliases[src.path].get(name)
                    if target is None:
                        break
                    name, arity = type_ref(target)
                names.append(name.split('.')[-1])
                found = self.resolve(name, arity, cur)
                if found is not None and id(found) not in seen:
                    seen.add(id(found)); infos.append(found); queue.append(found)
        return names, infos

    def resolve(self, name: str, arity: int, user: ClassInfo) -> ClassInfo | None:
        """按名字找本工程里的类：泛型参数个数要对，写了限定名就要对得上，重名时取命名空间最近的。"""
        def shared_prefix(c: ClassInfo) -> int:
            return len(os.path.commonprefix([c.full.split('.')[:-1], user.full.split('.')]))
        found = [c for c in self.by_short.get(name.split('.')[-1], [])
                 if c is not user and c.arity == arity and ('.' + c.full).endswith('.' + name)]
        return max(found, key=shared_prefix, default=None)

    def reaches(self, c: ClassInfo, roots) -> bool:
        return any(a in roots for a in self.lineage(c)[0])

    def owner_decl(self, s: Source, pos: int) -> Decl | None:
        """直接包含 pos 的那处类声明。"""
        inside = [d for d in self.decls[s.path] if d.body_start < pos < d.body_end]
        return min(inside, key=lambda d: d.body_end - d.body_start, default=None)

    def attribute_args(self, d: Decl, name: str) -> tuple[int, int] | None:
        """特性 [name(...)] 圆括号里的范围。注释掉的不算。"""
        m = re.compile(r'\b' + name + r'(?:Attribute)?\s*\(').search(d.src.code, d.attrs, d.pos)
        return (m.end(), match_bracket(d.src.code, m.end() - 1)) if m else None

    def read_name(self, s: Source, a: int, b: int) -> str | None:
        """读一个作为名字用的表达式：字面量、nameof、本工程里的 const string。读不出来返回 None。"""
        literal = read_string(s.text[a:b])
        if literal is not None:
            return literal
        expr = s.code[a:b].strip()
        m = re.fullmatch(r'nameof\s*\(\s*([\w.@]+)(?:<[^()]*>)?\s*\)', expr)
        if m:
            return m.group(1).split('.')[-1].lstrip('@')
        if re.fullmatch(r'[\w.]+', expr):
            values = self.consts.get(expr.split('.')[-1], set())
            if len(values) == 1:
                return next(iter(values))
        return None

    # ---------- 本地化 ----------
    def check_localization(self):
        loc = self.base / self.cfg['localization'] if self.cfg.get('localization') else None
        if loc is None or not loc.is_dir():
            self.notes.append('未找到本地化目录，跳过本地化检查')
            return
        langs = sorted(d.name for d in loc.iterdir() if d.is_dir())
        tables = sorted({f.name for l in langs for f in (loc / l).glob('*.json')})
        for t in tables:
            keys = {}
            for l in langs:
                p = loc / l / t
                if not p.exists():
                    self.add('loc-parse', f'{l}/{t} 缺失'); continue
                try:
                    data = json.loads(p.read_text(encoding='utf-8-sig'))
                except Exception as e:
                    self.add('loc-parse', f'{l}/{t} 解析失败：{e}'); continue
                if not isinstance(data, dict):
                    self.add('loc-parse', f'{l}/{t} 顶层不是对象'); continue
                keys[l] = set(data)
                for k, v in data.items():
                    problem = bbcode_problem(str(v))
                    if problem:
                        self.add('loc-bbcode', f'{l}/{t} 键 {k}：{problem}')
            if len(keys) > 1:
                union = set().union(*keys.values())
                for l, ks in keys.items():
                    for k in sorted(union - ks):
                        self.add('loc-keys', f'{t} 键 {k} 在 {l} 里缺失')
        self.notes.append(f'本地化：{len(tables)} 张表 × {len(langs)} 种语言（{"、".join(langs)}）')

    # ---------- 补丁 ----------
    def registered_patches(self) -> dict[str, tuple[Source, int]]:
        registry_files = [s for s in self.sources
                          if any(fnmatch.fnmatch(os.path.basename(s.path), g) for g in self.cfg['patch_registry_files'])]
        registered: dict[str, tuple[Source, int]] = {}
        for s in registry_files:
            for m in re.finditer(self.cfg['patch_registry_pattern'], s.code):
                name = next((g for g in m.groups() if g), None) if m.groups() else m.group(0)
                if name:
                    registered.setdefault(name.split('.')[-1], (s, s.line_of(m.start())))
            for name, factory in BUILTIN_PATCHES.items():
                m = re.search(r'\b' + factory.replace('.', r'\s*\.\s*') + r'\s*\(', s.code)
                if m and name in self.by_short:  # 适配目录不在扫描范围内时不用管
                    registered.setdefault(name, (s, s.line_of(m.start())))
        return registered

    def add_unregistered(self, c: ClassInfo, registered, message: str):
        """c 没有登记。内置的复位补丁用专门的说明；两个适配目录都复制了、已经用了另一个时不用报。"""
        factory = BUILTIN_PATCHES.get(c.short)
        if factory is None:
            self.add('patch-unregistered', message, c.src, c.line)
        elif not any(name in registered for name in BUILTIN_PATCHES):
            self.add('patch-unregistered', f'{c.short}：功能表里没有调用 {factory}()', c.src, c.line)

    def check_patches(self):
        registered = self.registered_patches()
        if self.cfg['patch_style'] == 'harmony':
            patch_classes = self.check_harmony_patches(registered)
        else:
            patch_classes = self.check_ritsulib_patches(registered)
        doc_path = self.cfg.get('patch_register_doc')
        if doc_path:
            doc = self.base / doc_path
            text = doc.read_text(encoding='utf-8-sig') if doc.exists() else ''
            documented = set(re.findall(r'`(\w+)', text))
            for c in patch_classes:
                if c.short not in documented:
                    self.add('patch-undocumented', f'{c.short} 没有以 `{c.short}` 的形式出现在 {doc_path}', c.src, c.line)
        self.notes.append(f'补丁：{len(patch_classes)} 个补丁类，{len(registered)} 个已登记')

    def check_ritsulib_patches(self, registered) -> list[ClassInfo]:
        iface = self.cfg['patch_interface']
        patch_classes = [c for c in self.classes if c.implements(iface)]
        for c in patch_classes:
            if c.short not in registered:
                self.add_unregistered(c, registered, f'{c.short} 实现了 {iface}，但没有登记')
        for name, (s, ln) in sorted(registered.items()):
            if name not in self.by_short:
                self.add('patch-dangling', f'登记了 {name}，但找不到这个类', s, ln)
        for s in self.sources:
            for m in re.finditer(r'^\s*\[\s*(?:HarmonyLib\s*\.\s*)?HarmonyPatch\b', s.code, re.M):
                if any(d.short in BUILTIN_PATCHES and d.attrs <= m.end() <= d.pos for d in self.decls[s.path]):
                    continue  # 另一个适配目录自带的，没登记就不会安装
                self.add('legacy-harmony', '旧式 [HarmonyPatch]', s, s.line_of(m.start()))
        return patch_classes

    def check_harmony_patches(self, registered) -> list[ClassInfo]:
        patch_classes = [c for c in self.classes if re.search(r'[\[,]\s*(?:HarmonyLib\.)?HarmonyPatch\b', c.attrs_code)]
        bulk_all, bulk_uncategorized = [], []
        for s in self.sources:
            for m in re.finditer(r'(\w*)\s*\.\s*PatchAll\s*\(', s.code):
                # RitsuLib 的 ModPatcher 也有 PatchAll，但它只装自己登记过的补丁。
                if m.group(1) and re.search(r'\bModPatcher\??\s+' + m.group(1) + r'\b|\b' + m.group(1)
                                            + r'\s*=\s*[\w.]*\bCreatePatcher\s*\(', s.code):
                    continue
                bulk_all.append(f'{s.path}:{s.line_of(m.start())}')
            for m in re.finditer(r'\b(?:TryPatchAll|PatchAllUncategorized)\s*\(', s.code):
                bulk_uncategorized.append(f'{s.path}:{s.line_of(m.start())}')
        for c in patch_classes:
            categorized = 'HarmonyPatchCategory' in c.attrs_code
            if c.short in registered:
                if bulk_all:
                    self.add('patch-double-install',
                             f'{c.short} 已登记进功能表，但 {bulk_all[0]} 调用了 PatchAll（不看分类），会再装一次', c.src, c.line)
                elif not categorized and bulk_uncategorized:
                    self.add('patch-double-install',
                             f'{c.short} 已登记进功能表但没有 [HarmonyPatchCategory(GuardrailsHarmony.Category)]，'
                             f'{bulk_uncategorized[0]} 的批量安装还会再装一次', c.src, c.line)
            elif categorized:
                self.add_unregistered(c, registered, f'{c.short} 带分类但没有登记：TryPatchAll 会跳过它，所以它不会被安装')
            else:
                self.add('patch-ungated',
                         f'{c.short} 不受功能表管理：装不上只记日志。加分类并用 HookSpec.Harmony(typeof({c.short})) 登记', c.src, c.line)
        patch_names = {c.short for c in patch_classes}
        for name, (s, ln) in sorted(registered.items()):
            if name not in self.by_short:
                self.add('patch-dangling', f'登记了 {name}，但找不到这个类', s, ln)
            elif name not in patch_names and not any(c.implements(self.cfg['patch_interface']) for c in self.by_short[name]):
                self.add('patch-dangling', f'登记了 {name}，但它没有 [HarmonyPatch] 特性，没有目标可装', s, ln)
        return patch_classes

    # ---------- 逐行代码规则 ----------
    def check_code(self):
        patterns = [
            ('nondeterministic-random', r'\bnew\s+(?:System\.)?Random\s*\(|\bRandom\.Shared\b|\bSystem\.Random\b|\bRandom\??\s+\w+\s*=\s*new\s*\(',
             '用游戏的 RNG（RunState.Rng / Player.PlayerRng 等），不要用 System.Random'),
            ('melted-relic-lookup', r'\.GetRelic\s*<', '可能命中已融化的副本'),
            ('empty-catch', r'\bcatch\s*(?:\([^)]*\))?\s*(?:when\s*\([^)]*\)\s*)?\{\s*\}', '空 catch'),
        ]
        for rule, pat, msg in patterns:
            rx = re.compile(pat)
            for s in self.sources:
                for m in rx.finditer(s.code):
                    self.add(rule, msg, s, s.line_of(m.start()))

    def check_async_void(self):
        """async void 补丁方法：按约定名称，或带 [HarmonyPostfix] 之类的特性。"""
        for s in self.sources:
            for m in re.finditer(r'((?:\b(?:public|private|internal|protected|static|async|unsafe|new|virtual|override|sealed)\s+)+)'
                                 r'void\s+(\w+)\s*[<(]', s.code):
                if not re.search(r'\basync\b', m.group(1)):
                    continue
                attrs = s.code[attributes_start(s.code, m.start()):m.start()]
                if re.fullmatch(r'Prefix|Postfix|Finalizer|Transpiler', m.group(2)) \
                        or re.search(r'\bHarmony(?:Prefix|Postfix|Finalizer|Transpiler)(?:Attribute)?\b', attrs):
                    self.add('async-void-hook', f'{m.group(2)}：Harmony 不会等待 async void', s, s.line_of(m.start(2)))

    def check_static_state(self):
        """可变静态字段：所在文件没有 RunScope.Register，也没有 guardrails:global 标记。

        只认单行声明；类型里出现「名字(」说明是方法签名（含默认参数的那种），不是字段。
        """
        field_rx = re.compile(
            r'^[ \t]*(?:\[[^\]\n]*\][ \t]*)*(?:(?:private|internal|public|protected|volatile)[ \t]+)*static[ \t]+'
            r'(?!readonly\b|class\b|void\b|async\b|extern\b|partial\b|implicit\b|explicit\b|operator\b)'
            r'(?:(?:private|internal|public|protected|volatile)[ \t]+)*'
            r'([\w<>\[\],?.() \t]+?)[ \t]+(\w+)[ \t]*(?:=[^>]|;)', re.M)
        ignore_types = re.compile(self.cfg['static_state_ignore_types'])
        ignore_names = re.compile(self.cfg['static_state_ignore_names'], re.I)
        for s in self.sources:
            if 'RunScope.Register' in s.code:
                continue
            for m in field_rx.finditer(s.code):
                type_text, name = m.group(1), m.group(2)
                if re.search(r'[\w>]\(', type_text) or ignore_types.search(re.sub(r'<.*', '', type_text)) or ignore_names.search(name):
                    continue
                ln = s.line_of(m.start(2))
                if any('guardrails:global' in s.raw_lines[x - 1] for x in (ln, ln - 1) if 1 <= x <= len(s.raw_lines)):
                    continue
                self.add('static-state', f'静态字段 {name}：登记 RunScope.Register，或标注 // guardrails:global <理由>', s, ln)

    # ---------- BaseLib ----------
    @functools.cached_property
    def saved_fields(self) -> list[SavedField]:
        """工程里所有 SavedSpireField 声明。"""
        return [f for s in self.sources for f in self.scan_saved_fields(s)]

    def scan_saved_fields(self, s: Source):
        code = s.code
        handled = set()  # 声明里已经处理过的 new SavedSpireField<…>(…)
        for m in re.finditer(r'\bSavedSpireField\s*<', code):
            if m.start() in handled:
                continue
            close = match_angle(code, m.end() - 1)
            type_args = split_top(code, m.end(), close)
            owner = short_type(code[slice(*type_args[0])]) if type_args else '?'
            prefix = code[max(code.rfind(ch, 0, m.start()) for ch in ';{}') + 1:m.start()]
            static = bool(re.search(r'\bstatic\b', prefix))
            i = skip_ws(code, close + 1)
            if re.search(r'\bnew\s*(?:[\w.]+\.)?$', prefix):  # 不在声明里的 new
                if code.startswith('(', i):
                    yield self.named_saved_field(s, m.start(), owner, static, i)
            elif re.search(r'\busing\b|\bclass\b', prefix):  # 别名或子类：之后的用法这里认不出来
                yield SavedField(None, True, s, s.line_of(m.start()), '不要给 SavedSpireField 起别名或派生子类：检查器认不出它们的存档键')
            else:
                yield from self.declared_saved_fields(s, m.start(), owner, static, i, handled)

    def declared_saved_fields(self, s: Source, pos: int, owner: str, static: bool, i: int, handled: set):
        """`SavedSpireField<…> A = new(…), B = new(…);` 里的每个变量。i 是类型之后的位置。方法、参数和表达式属性不算声明。"""
        code = s.code
        decl = self.owner_decl(s, pos)
        member = decl is not None and open_before(code, pos) == decl.body_start  # 直接写在类体里，不是局部变量或参数
        no_ctor = SavedField(None, static, s, s.line_of(pos), '声明处没有直接写 new(默认值, "名字")：无法记录存档键')
        while v := re.compile(r'\s*\??\s*@?\w+\s*').match(code, i):
            i = v.end()
            if code.startswith('{', i):  # 属性
                i = skip_ws(code, match_bracket(code, i) + 1)
            elif code.startswith('=>', i) or code[i:i + 1] not in ('=', ';', ','):
                return
            if code.startswith('=', i):
                new = re.compile(r'=\s*new\s*(?:(?:[\w.]+\.)?(SavedSpireField)\s*<)?').match(code, i)
                paren = new.end() if new else i
                if new and new.group(1):
                    handled.add(new.start(1))
                    paren = skip_ws(code, match_angle(code, new.end() - 1) + 1)
                if not code.startswith('(', paren):
                    if member:
                        yield no_ctor
                    return
                yield self.named_saved_field(s, v.start(), owner, static, paren)
                i = skip_ws(code, match_bracket(code, paren) + 1)
                if code.startswith('{', i):  # 对象初始化器
                    i = skip_ws(code, match_bracket(code, i) + 1)
            elif member:
                yield no_ctor
            if not member or not code.startswith(',', i):
                return
            i += 1

    def named_saved_field(self, s: Source, pos: int, owner: str, static: bool, paren: int) -> SavedField:
        """按构造函数 SavedSpireField(defaultVal, name) 的参数名或位置读出名字。paren 是左括号。"""
        args = split_top(s.code, paren + 1, match_bracket(s.code, paren), angles=False)
        # 默认值里的泛型逗号可能被多切几刀，但按位置传参时 name 总是最后一个。
        name_arg = args[-1] if len(args) >= 2 else None
        for a, b in args:
            if m := re.match(r'\s*name\s*:(?!:)', s.code[a:b]):
                name_arg = (a + m.end(), b)
        name = self.read_name(s, *name_arg) if name_arg else None
        if name is None:
            return SavedField(None, static, s, s.line_of(pos), '名字不是字符串字面量、nameof 或 const string：无法记录存档键')
        return SavedField(f'{owner}_{name}', static, s, s.line_of(pos))

    def saved_field_problems(self) -> list[Problem]:
        """存档键读不出来，或者重复。"""
        problems, seen = [], {}
        for f in self.saved_fields:
            if f.key is None:
                problems.append(('baselib-saved-field', f'SavedSpireField：{f.why}', f.src, f.line))
            elif f.key in seen:
                problems.append(('baselib-saved-field', f'存档键 {f.key} 重复（另一处在 {seen[f.key]}）：两个字段会互相覆盖', f.src, f.line))
            else:
                seen[f.key] = f'{f.src.path}:{f.line}'
        return problems

    def check_baselib(self):
        for f in self.saved_fields:
            if not f.static:
                self.add('baselib-saved-field', 'SavedSpireField 必须是静态字段：BaseLib 只在启动时初始化静态的 SavedSpireField', f.src, f.line)
        for problem in self.saved_field_problems():
            self.add(*problem)
        if level_of(self.cfg, 'baselib-pool-missing') != 'off':
            for c in self.classes:
                names, infos = self.lineage(c)
                if c.abstract or not any(a in BASELIB_POOL_ROOTS for a in names):
                    continue
                if not any(re.search(r'\bPool(?:Attribute)?\s*\(', x.attrs_code) for x in [c, *infos]):
                    self.add('baselib-pool-missing', f'{c.short} 及其基类都没有 [Pool(typeof(...))]：BaseLib 注册时会抛异常', c.src, c.line)

    # ---------- 模型与存档字段 ----------
    def model_key(self, c: ClassInfo) -> str | None:
        """模型在 ID 清单里的键。[CustomID] 的值读不出来时返回 None。"""
        if self.cfg['id_scheme'] == 'baselib':
            for d in c.decls:
                args = self.attribute_args(d, 'CustomID')
                if args:
                    spans = split_top(d.src.code, *args)
                    named = re.match(r'\s*id\s*:(?!:)', d.src.code[slice(*spans[0])]) if spans else None
                    return self.read_name(d.src, spans[0][0] + (named.end() if named else 0), spans[0][1]) if spans else None
            if self.reaches(c, BASELIB_CUSTOM_ROOTS):
                root = c.namespace.split('.')[0].upper() if c.namespace else ''
                return f'{root}-{c.short}' if root else c.short
        return c.full

    def saved_properties(self, d: Decl) -> tuple[list[str], list[int]]:
        """d 类体里直接声明的 [SavedProperty] 属性名，以及认不出名字的位置。"""
        code, names, unknown = d.src.code, [], []
        for m in re.compile(r'\bSavedProperty(?:Attribute)?\b').finditer(code, d.body_start, d.body_end):
            if self.owner_decl(d.src, m.start()) is not d:
                continue
            k = open_before(code, m.start())
            before = code[d.body_start:k].rstrip()[-1:]
            if code[k] != '[' or before not in '{};]' or code.startswith('.', skip_ws(code, m.end())):
                continue  # 不是特性，是普通代码里提到这个类型
            i = skip_ws(code, match_bracket(code, k) + 1)
            while code.startswith('[', i):
                i = skip_ws(code, match_bracket(code, i) + 1)
            decl = re.compile(r'[^{;=]*?(\w+)\s*(?:\{|=>|=|;)').match(code, i, d.body_end)
            if decl:
                names.append(decl.group(1))
            else:
                unknown.append(m.start())
        return names, unknown

    def scan_models(self) -> tuple[dict, list[Problem]]:
        """返回（清单，问题列表）。有问题时清单不完整，不能写进文件。"""
        roots = set(self.cfg['model_roots'])
        models, owners, problems = {}, {}, []
        for c in self.classes:
            if c.abstract or not self.reaches(c, roots):
                continue
            key = self.model_key(c)
            if key is None:
                problems.append(('id-manifest', f'{c.short} 的 [CustomID] 不是字符串字面量或 const string：读不出 ID', c.src, c.line))
                continue
            if key in owners:
                other = owners[key]
                problems.append(('id-manifest', f'{c.full} 和 {other.full}（{other.src.path}:{other.line}）的模型 ID 都是 {key}：'
                                                '存档和联机分不清它们', c.src, c.line))
                continue
            owners[key] = c
            saved = set()
            for d in c.decls:
                names, unknown = self.saved_properties(d)
                saved.update(names)
                problems += [('id-manifest', f'{c.short} 里有一处 [SavedProperty] 认不出属性名', d.src, d.src.line_of(p))
                             for p in unknown]
            models[key] = {'saved': sorted(saved)}
        manifest = {'scheme': self.cfg['id_scheme'], 'models': dict(sorted(models.items()))}
        fields = sorted({f.key for f in self.saved_fields if f.key})
        if fields:
            manifest['saved_fields'] = fields
        return manifest, problems

    def check_id_manifest(self, against: list[Path]):
        current, problems = self.scan_models()
        for problem in problems:
            self.add(*problem)
        path = self.base / self.cfg['id_manifest']
        # 显式传入的旧版清单必须存在，不能因当前清单尚未生成而跳过。
        seen = set()
        for release in against:
            key = release.resolve()
            if key in seen:
                continue
            seen.add(key)
            old = read_manifest(release)
            losses = manifest_losses(old, current)
            for message in losses:
                self.add('id-manifest', f'[{release}] {message}')
            self.notes.append(f'旧版清单 {release}：{len(old["models"])} 个已记录模型，{len(losses)} 项不兼容')
        if seen and path.resolve() in seen:
            return
        if not path.exists():
            self.notes.append(f'ID 清单 {self.cfg["id_manifest"]} 不存在：发布后运行 snapshot 生成'
                              f'（当前识别到 {len(current["models"])} 个模型）')
            return
        old = read_manifest(path)
        for message in manifest_losses(old, current):
            self.add('id-manifest', message)
        if old.get('scheme', 'full-name') == current['scheme']:
            added = len(set(current['models']) - set(old.get('models', {})))
            self.notes.append(f'ID 清单：{len(old.get("models", {}))} 个已记录模型，新增 {added} 个'
                              + ('（发布后重新 snapshot）' if added else ''))

    def parse_problems(self) -> list[Problem]:
        return [('source-parse', '括号不配对：这个文件的扫描结果不可信', s, 1) for s in self.sources if not s.balanced]

    def snapshot_blockers(self, problems: list[Problem]) -> list[str]:
        """源码里有读不准的地方时，不能把当前结果写成基线。写了 guardrails:allow 的，算作者已经知道。"""
        return [f'{src.path}:{line} {message}'
                for rule, message, src, line in self.parse_problems() + problems + self.saved_field_problems()
                if not self.silenced(rule, src, line)]

    def run(self, against: list[Path] | None = None):
        for problem in self.parse_problems():
            self.add(*problem)
        self.check_localization()
        self.check_patches()
        self.check_code()
        self.check_async_void()
        self.check_static_state()
        self.check_baselib()
        self.check_id_manifest(against or [])


def manifest_losses(old: dict, new: dict) -> list[str]:
    """旧清单里有、现在没有的东西。空列表表示已发布的 ID 和存档字段都还在。"""
    old_scheme = old.get('scheme', 'full-name')
    if old_scheme != new['scheme']:
        return [f'ID 清单按「{old_scheme}」规则记录，当前配置是「{new["scheme"]}」：'
                f'确认 framework 设置无误后重新运行 snapshot --allow-removals']
    out, models = [], new['models']
    for name, info in sorted(old.get('models', {}).items()):
        if name not in models:
            short = re.split(r'[.\-]', name)[-1]
            hint = [k for k in models if re.split(r'[.\-]', k)[-1] == short]
            extra = f'（现在是 {hint[0]}？' + ('根命名空间也决定 ModelId' if new['scheme'] == 'baselib' else '命名空间也决定 ModelId') + '）' if hint else ''
            out.append(f'模型 {name} 不见了：被改名、移动或删除{extra}')
            continue
        out += [f'{name} 的 [SavedProperty] {prop} 不见了' for prop in info.get('saved', []) if prop not in models[name]['saved']]
    fields = set(new.get('saved_fields', []))
    out += [f'SavedSpireField 存档键 {key} 不见了：持有者类型或名字被改了，旧存档里的值会丢'
            for key in old.get('saved_fields', []) if key not in fields]
    return out


def bbcode_problem(value: str) -> str | None:
    stack = []
    for close, tag in re.findall(r'\[(/?)([a-zA-Z_]+)(?:=[^\]]*)?\]', value):
        tag = tag.lower()
        if not close:
            stack.append(tag)
        elif not stack or stack[-1] != tag:
            return f'[/{tag}] 没有对应的开标签'
        else:
            stack.pop()
    return f'[{stack[-1]}] 没有闭合' if stack else None


def write_snapshot(checker: Checker, allow_removals: bool) -> int:
    path = checker.base / checker.cfg['id_manifest']
    manifest, problems = checker.scan_models()
    blockers = checker.snapshot_blockers(problems)
    if blockers:
        print(f'没有写入 {path.name}：源码里有读不准的地方，先修好再记录：', file=sys.stderr)
        print('\n'.join('  ' + b for b in blockers), file=sys.stderr)
        return 1
    losses = manifest_losses(read_manifest(path), manifest) if path.exists() else []
    if losses and not allow_removals:
        print(f'没有写入 {path.name}：会丢掉已记录的内容，旧存档和联机可能会坏：', file=sys.stderr)
        print('\n'.join('  ' + x for x in losses), file=sys.stderr)
        print('确认这些都没有发布过、或者就是要放弃兼容，再加 --allow-removals。', file=sys.stderr)
        return 1
    # 先写到同目录的临时文件再替换：中途失败时旧清单不受影响。
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        os.chmod(tmp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    models = manifest['models']
    print(f'已写入 {path.name}（{manifest["scheme"]} 规则）：{len(models)} 个模型，'
          f'{sum(len(m["saved"]) for m in models.values())} 个 [SavedProperty]，'
          f'{len(manifest.get("saved_fields", []))} 个 SavedSpireField')
    return 0


def main(argv: list[str]) -> int:
    # Windows：输出被重定向时默认用系统代码页，中文会乱码或报错；统一用 UTF-8。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure') and not stream.isatty():
            stream.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog='规则：\n' + '\n'.join(f'  {k:<24}{v[0]:<6}{v[1]}' for k, v in RULES.items()))
    ap.add_argument('command', nargs='?', default='check', choices=['check', 'snapshot'])
    ap.add_argument('--config', type=Path)
    ap.add_argument('--against', action='append', type=Path, default=[], metavar='FILE',
                    help='check：额外对照已发布的 ID 清单，可重复。相对路径按当前工作目录解析')
    ap.add_argument('--strict', action='store_true', help='警告也算失败')
    ap.add_argument('--json', action='store_true', help='以 JSON 输出（供 CI 或测试使用）')
    ap.add_argument('--format', choices=['text', 'msbuild'], default='text',
                    help='msbuild：输出 MSBuild 标准格式「文件(行): error GR-规则: 说明」，VS / Rider 的错误列表能识别并跳转')
    ap.add_argument('--allow-removals', action='store_true',
                    help='snapshot：允许新清单丢掉旧清单里的模型或存档字段（默认拒绝写入）')
    args = ap.parse_args(argv)
    try:
        cfg, base = load_config(args.config)
        if args.against and args.command != 'check':
            raise ConfigError('--against 只能用于 check，不会更新快照')
        if args.against and level_of(cfg, 'id-manifest') == 'off':
            raise ConfigError('--against 需要启用 id-manifest 规则')
        checker = Checker(cfg, base)
        if args.command == 'snapshot':
            return write_snapshot(checker, args.allow_removals)
        checker.run(args.against)
    except (ConfigError, OSError) as e:
        print(f'配置错误：{e}', file=sys.stderr)
        if args.json:
            print(json.dumps({'findings': [], 'notes': [], 'failed': True, 'config_error': str(e)}, ensure_ascii=False, indent=2))
        elif args.format == 'msbuild':
            print(f'guardrails: error GR-config: {e}')
        return 2
    return report(checker, args)


def report(checker: Checker, args) -> int:
    # 严重程度只在这里判定一次，三种输出和退出码共用。
    fails = {'error', 'warn'} if args.strict else {'error'}
    failed = any(f.level in fails for f in checker.findings)
    if args.json:
        print(json.dumps({'findings': [f.__dict__ for f in checker.findings], 'notes': checker.notes,
                          'failed': failed}, ensure_ascii=False, indent=2))
    elif args.format == 'msbuild':
        for f in sorted(checker.findings, key=lambda f: (f.level != 'error', f.file, f.line)):
            level = 'error' if f.level in fails else 'warning'
            where = f'{checker.root / f.file}({f.line})' if f.file else 'guardrails'
            print(f'{where}: {level} GR-{f.rule}: {f.message}')
    else:
        print(f'[信息] 框架预设：{checker.cfg["framework"]}')
        for n in checker.notes:
            print('[信息]', n)
        label = {'error': '错误', 'warn': '警告'}
        for f in sorted(checker.findings, key=lambda f: (f.level != 'error', f.rule, f.file, f.line)):
            where = f'{f.file}:{f.line} ' if f.file else ''
            print(f'[{label[f.level]}] {f.rule}  {where}{f.message}')
        counts = {lv: sum(f.level == lv for f in checker.findings) for lv in ('error', 'warn')}
        print(('检查失败' if failed else '检查通过') + f'：{counts["error"]} 个错误，{counts["warn"]} 个警告')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
