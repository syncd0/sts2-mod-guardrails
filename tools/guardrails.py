#!/usr/bin/env python3
"""STS2 模组静态护栏检查（不需要游戏，不需要编译）。支持 RitsuLib、BaseLib 和直接用 Harmony 的模组。

用法：
  python3 -I tools/guardrails.py [check] [--config guardrails.json] [--strict] [--json]
  python3 -I tools/guardrails.py snapshot [--config guardrails.json]
  （Windows 上把 python3 换成 py -3 或 python）

check     运行全部规则。有「错误」时退出码为 1；--strict 时「警告」也算失败。
snapshot  记录当前所有模型的 ID 依据和存档字段，写入 ID 清单。
          每次发布后运行一次并提交清单；之后 check 会拦下改名或删除。

配置文件见 templates/guardrails.json（RitsuLib）和 templates/guardrails-baselib.json（BaseLib），所有键都可省略。
"framework" 选预设：ritsulib（默认）、baselib、harmony。规则可以在配置的 rules 里改级别（error / warn / off），
也可以在代码行上（或上一行）写 `// guardrails:allow <规则名> <理由>` 单点放行。
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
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

# 规则名 → (默认级别, 一句话说明)。说明会出现在 --help 和 README 里。
RULES = {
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
    'baselib-saved-field': ('error', '（BaseLib）SavedSpireField 不是静态字段、存档键重复，或名字不是字面量'),
    'id-manifest': ('error', '模型 ID 或存档字段相对 ID 清单被改名或删除：旧存档和联机会坏'),
}


@dataclass
class Finding:
    rule: str
    level: str
    message: str
    file: str = ''
    line: int = 0


@dataclass
class Source:
    path: str          # 相对 source 根目录，用 / 分隔（Windows 上也一样）
    raw: str           # 原文（用于读取 guardrails:allow 注释和字符串内容）
    code: str          # 去掉注释和字符串内容后的文本，字符位置和行号与原文一致
    raw_lines: list[str] = field(default_factory=list)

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


@dataclass
class ClassInfo:
    short: str
    namespace: str
    base: str            # 基类短名（去掉命名空间和泛型参数）
    abstract: bool       # abstract 或 static
    src: Source
    decl: int            # class 关键字之前修饰符的起点
    body_start: int      # {
    body_end: int        # }
    attrs_code: str      # 类声明前的特性块（去掉注释和字符串）
    attrs_raw: str       # 同一段的原文

    @property
    def line(self) -> int:
        return self.src.line_of(self.src.code.index('class', self.decl))


def strip_csharp(text: str) -> str:
    """把注释和字符串/字符字面量的内容换成空格，保留换行和长度，便于用正则查代码而不误伤注释。"""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ''
        if c == '/' and nxt == '/':
            j = text.find('\n', i)
            j = n if j < 0 else j
            out.append(' ' * (j - i)); i = j
        elif c == '/' and nxt == '*':
            j = text.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r'[^\n]', ' ', text[i:j])); i = j
        elif text.startswith('"""', i):
            j = text.find('"""', i + 3)
            j = n if j < 0 else j + 3
            out.append('""' + re.sub(r'[^\n]', ' ', text[i + 2:j - 2]) + '""' if j - i >= 4 else text[i:j]); i = j
        elif c == '"' or (c in '@$' and nxt == '"') or (c in '@$' and nxt in '@$' and text[i + 2:i + 3] == '"'):
            prefix_end = text.index('"', i)
            verbatim = '@' in text[i:prefix_end]
            j = prefix_end + 1
            while j < n:
                if verbatim and text[j] == '"' and text[j + 1:j + 2] == '"':
                    j += 2; continue
                if not verbatim and text[j] == '\\':
                    j += 2; continue
                if text[j] == '"' or (not verbatim and text[j] == '\n'):
                    break
                j += 1
            j = min(j + 1, n)
            out.append(text[i:prefix_end + 1] + re.sub(r'[^\n]', ' ', text[prefix_end + 1:j - 1]) + text[j - 1:j]); i = j
        elif c == "'":
            m = re.match(r"'(\\.[^']*|[^'\\\n])'", text[i:])
            if m:
                out.append("' " + ' ' * (len(m.group(0)) - 3) + "'"); i += len(m.group(0))
            else:
                out.append(c); i += 1
        else:
            out.append(c); i += 1
    return ''.join(out)


def load_config(path: Path | None) -> tuple[dict, Path]:
    base = Path.cwd()
    if path is None and (base / 'guardrails.json').exists():
        path = base / 'guardrails.json'
    user: dict = {}
    if path is not None:
        user = json.loads(path.read_text(encoding='utf-8-sig'))
        base = path.resolve().parent
    framework = user.get('framework', DEFAULT_CONFIG['framework'])
    if framework not in FRAMEWORK_PRESETS:
        raise SystemExit(f'未知的 framework：{framework}（可选 {"、".join(FRAMEWORK_PRESETS)}）')
    preset = FRAMEWORK_PRESETS[framework]
    cfg = dict(DEFAULT_CONFIG)
    cfg.update({k: v for k, v in preset.items() if k != 'rules'})
    cfg.update({k: v for k, v in user.items() if k != 'rules'})
    cfg['rules'] = {**preset['rules'], **user.get('rules', {})}
    cfg['model_roots'] = list(cfg['model_roots']) + list(cfg.get('extra_model_roots', []))
    return cfg, base


def level_of(cfg: dict, rule: str) -> str:
    return cfg['rules'].get(rule, RULES[rule][0])


def collect_sources(root: Path, exclude: list[str]) -> list[Source]:
    sources = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in exclude)
        for f in sorted(files):
            if f.endswith('.cs'):
                p = Path(d) / f
                raw = p.read_text(encoding='utf-8-sig', errors='replace')
                sources.append(Source(p.relative_to(root).as_posix(), raw, strip_csharp(raw), raw.splitlines()))
    return sources


def match_brace(text: str, open_index: int) -> int:
    depth = 0
    for i in range(open_index, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                return i
    return len(text)


def short_type(text: str) -> str:
    """`Foo.Bar<Baz>` → `Bar`。"""
    return re.sub(r'<.*', '', text.strip()).split('.')[-1].strip()


def split_generic_args(text: str, open_index: int) -> list[str] | None:
    """text[open_index] 是 '<'：返回顶层逗号分隔的泛型参数。"""
    depth, start, args = 0, open_index + 1, []
    for i in range(open_index, len(text)):
        ch = text[i]
        if ch in '<([':
            depth += 1
        elif ch in '>)]':
            depth -= 1
            if depth == 0:
                args.append(text[start:i])
                return [a.strip() for a in args]
        elif ch == ',' and depth == 1:
            args.append(text[start:i]); start = i + 1
    return None


def statement_bounds(code: str, pos: int) -> tuple[int, int]:
    start = max(code.rfind(ch, 0, pos) for ch in ';{}') + 1
    end = code.find(';', pos)
    return start, (len(code) if end < 0 else end)


class Checker:
    def __init__(self, cfg: dict, base: Path):
        self.cfg = cfg
        self.base = base
        self.root = (base / cfg['source']).resolve()
        self.findings: list[Finding] = []
        self.notes: list[str] = []
        self.sources = collect_sources(self.root, cfg['exclude'])
        self._classes: list[ClassInfo] | None = None

    def add(self, rule: str, message: str, src: Source | None = None, line: int = 0):
        level = level_of(self.cfg, rule)
        if level == 'off':
            return
        if src is not None and line and src.allowed(rule, line):
            return
        self.findings.append(Finding(rule, level, message, src.path if src else '', line))

    # ---------- 类表 ----------
    @property
    def classes(self) -> list[ClassInfo]:
        if self._classes is None:
            self._classes = []
            for s in self.sources:
                ns_spans = [(m.start(), m.group(1)) for m in re.finditer(r'\bnamespace\s+([\w.]+)', s.code)]
                for m in re.finditer(
                        r'((?:\b(?:public|internal|private|protected|sealed|abstract|static|partial|file|unsafe)\s+)*)'
                        r'\bclass\s+(\w+)\s*(?:<[^>{]*>)?\s*(?::\s*([^{;]+?))?\s*(?:where\b[^{]*)?\{', s.code):
                    ns = ''
                    for pos, name in ns_spans:
                        if pos < m.start():
                            ns = name
                    first = (m.group(3) or '').split(',')[0]
                    attr_start = max(s.code.rfind(ch, 0, m.start()) for ch in ';{}') + 1
                    body_start = m.end() - 1
                    self._classes.append(ClassInfo(
                        short=m.group(2), namespace=ns, base=short_type(first) if first.strip() else '',
                        abstract=bool(re.search(r'\b(?:abstract|static)\b', m.group(1))), src=s, decl=m.start(),
                        body_start=body_start, body_end=match_brace(s.code, body_start),
                        attrs_code=s.code[attr_start:m.start()], attrs_raw=s.raw[attr_start:m.start()]))
        return self._classes

    def ancestors(self, c: ClassInfo) -> list[str]:
        """c 的基类链（短名），一直追到本工程之外的第一个类型为止。"""
        by_name = {x.short: x for x in self.classes}
        chain, seen, cur = [], {c.short}, c.base
        while cur and cur not in seen:
            chain.append(cur)
            seen.add(cur)
            nxt = by_name.get(cur)
            cur = nxt.base if nxt else ''
        return chain

    def reaches(self, c: ClassInfo, roots) -> bool:
        return any(a in roots for a in self.ancestors(c))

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
        return registered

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
        patch_classes = [c for c in self.classes
                         if re.search(r'\b' + re.escape(iface) + r'\b', c.src.code[c.decl:c.body_start])]
        names = {c.short for c in self.classes}
        if patch_classes or registered:
            for c in patch_classes:
                if c.short not in registered:
                    self.add('patch-unregistered', f'{c.short} 实现了 {iface}，但没有登记', c.src, c.line)
            for name, (s, ln) in sorted(registered.items()):
                if name not in names:
                    self.add('patch-dangling', f'登记了 {name}，但找不到这个类', s, ln)
        for s in self.sources:
            for m in re.finditer(r'^\s*\[\s*HarmonyPatch\b', s.code, re.M):
                self.add('legacy-harmony', '旧式 [HarmonyPatch]', s, s.line_of(m.start()))
        return patch_classes

    def check_harmony_patches(self, registered) -> list[ClassInfo]:
        patch_classes = [c for c in self.classes if re.search(r'\[\s*(?:HarmonyLib\.)?HarmonyPatch\b(?!Category)', c.attrs_code)
                         or re.search(r',\s*(?:HarmonyLib\.)?HarmonyPatch\b(?!Category)', c.attrs_code)]
        bulk_all, bulk_uncategorized = [], []
        for s in self.sources:
            for m in re.finditer(r'\.\s*PatchAll\s*\(', s.code):
                bulk_all.append(f'{s.path}:{s.line_of(m.start())}')
            for m in re.finditer(r'\b(?:TryPatchAll|PatchAllUncategorized)\s*\(', s.code):
                bulk_uncategorized.append(f'{s.path}:{s.line_of(m.start())}')
        by_name = {c.short: c for c in self.classes}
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
                self.add('patch-unregistered',
                         f'{c.short} 带分类但没有登记：TryPatchAll 会跳过它，所以它不会被安装', c.src, c.line)
            else:
                self.add('patch-ungated',
                         f'{c.short} 不受功能表管理：装不上只记日志。加分类并用 HookSpec.Harmony(typeof({c.short})) 登记', c.src, c.line)
        patch_names = {c.short for c in patch_classes}
        for name, (s, ln) in sorted(registered.items()):
            if name not in by_name:
                self.add('patch-dangling', f'登记了 {name}，但找不到这个类', s, ln)
            elif name not in patch_names and not re.search(r'\bIPatchMethod\b', by_name[name].src.code[by_name[name].decl:by_name[name].body_start]):
                self.add('patch-dangling', f'登记了 {name}，但它没有 [HarmonyPatch] 特性，没有目标可装', s, ln)
        return patch_classes

    # ---------- 逐行代码规则 ----------
    def check_code(self):
        patterns = [
            ('nondeterministic-random', r'\bnew\s+(?:System\.)?Random\s*\(|\bRandom\.Shared\b|\bSystem\.Random\b',
             '用游戏的 RNG（RunState.Rng / Player.PlayerRng 等），不要用 System.Random'),
            ('melted-relic-lookup', r'\.GetRelic\s*<', '可能命中已融化的副本'),
            ('async-void-hook', r'\basync\s+void\s+(?:Prefix|Postfix|Finalizer|Transpiler)\b', 'Harmony 不会等待 async void'),
            ('empty-catch', r'\bcatch\s*(?:\([^)]*\))?\s*(?:when\s*\([^)]*\)\s*)?\{\s*\}', '空 catch'),
        ]
        for rule, pat, msg in patterns:
            rx = re.compile(pat)
            for s in self.sources:
                for m in rx.finditer(s.code):
                    self.add(rule, msg, s, s.line_of(m.start()))
        # 可变静态字段：所在文件没有 RunScope.Register，也没有 guardrails:global 标记。
        # 只认单行声明；类型里出现「名字(」说明是方法签名（含默认参数的那种），不是字段。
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
    def scan_saved_spire_fields(self) -> list[dict]:
        """所有 SavedSpireField 声明：存档键、是否静态、名字能否确定。"""
        found, seen = [], set()
        for s in self.sources:
            for m in re.finditer(r'\bSavedSpireField\s*<', s.code):
                start, end = statement_bounds(s.code, m.start())
                if (s.path, start) in seen:
                    continue
                stmt = s.code[start:end]
                # 只看带初始化的声明（字段或局部变量），跳过方法参数、泛型约束等。
                if not re.search(r'=|\bnew\b', stmt):
                    continue
                seen.add((s.path, start))
                args = split_generic_args(s.code, m.end() - 1)
                owner = short_type(args[0]) if args else '?'
                prefix = s.code[start:m.start()]
                raw_stmt = s.raw[start:end]
                strings = re.findall(r'@?"((?:[^"\\\n]|\\.)*)"', raw_stmt)
                nameofs = re.findall(r'\bnameof\s*\(\s*([\w.]+)\s*\)', stmt)
                name = strings[-1] if strings else (nameofs[-1].split('.')[-1] if nameofs else None)
                found.append({'key': f'{owner}_{name}' if name is not None else None, 'owner': owner,
                              'static': bool(re.search(r'\bstatic\b', prefix)), 'src': s, 'line': s.line_of(m.start())})
        return found

    def check_baselib(self):
        if level_of(self.cfg, 'baselib-saved-field') != 'off':
            keys: dict[str, str] = {}
            for f in self.scan_saved_spire_fields():
                s, ln = f['src'], f['line']
                if not f['static']:
                    self.add('baselib-saved-field', 'SavedSpireField 必须是静态字段：BaseLib 只在启动时初始化静态的 SavedSpireField', s, ln)
                if f['key'] is None:
                    self.add('baselib-saved-field', 'SavedSpireField 的名字不是字符串字面量或 nameof：无法记录存档键', s, ln)
                elif f['key'] in keys:
                    self.add('baselib-saved-field', f'存档键 {f["key"]} 重复（另一处在 {keys[f["key"]]}）：两个字段会互相覆盖', s, ln)
                else:
                    keys[f['key']] = f'{s.path}:{ln}'
        if level_of(self.cfg, 'baselib-pool-missing') != 'off':
            by_name = {c.short: c for c in self.classes}
            for c in self.classes:
                if c.abstract or not self.reaches(c, BASELIB_POOL_ROOTS):
                    continue
                chain = [c] + [by_name[a] for a in self.ancestors(c) if a in by_name]
                if not any(re.search(r'\bPool(?:Attribute)?\s*\(', x.attrs_code) for x in chain):
                    self.add('baselib-pool-missing', f'{c.short} 及其基类都没有 [Pool(typeof(...))]：BaseLib 注册时会抛异常', c.src, c.line)

    # ---------- 模型与存档字段 ----------
    def model_key(self, c: ClassInfo) -> str:
        if self.cfg['id_scheme'] == 'baselib':
            custom = re.search(r'\bCustomID(?:Attribute)?\s*\(\s*@?"([^"]*)"', c.attrs_raw)
            if custom:
                return custom.group(1)
            if self.reaches(c, BASELIB_CUSTOM_ROOTS):
                root = c.namespace.split('.')[0].upper() if c.namespace else ''
                return f'{root}-{c.short}' if root else c.short
        outers = [x.short for x in self.classes if x.src is c.src and x.body_start < c.body_start and x.body_end > c.body_end]
        return '.'.join(x for x in [c.namespace, *outers, c.short] if x)

    def scan_models(self) -> dict:
        roots = set(self.cfg['model_roots'])
        models = {}
        for c in self.classes:
            if c.abstract or not self.reaches(c, roots):
                continue
            saved = []
            for a in re.finditer(r'\[\s*(?:[\w.]+\.)?SavedProperty\b[^\]]*\]', c.src.code[c.body_start:c.body_end]):
                pos = c.body_start + a.start()
                inner = [x for x in self.classes if x.src is c.src and x.body_start < pos < x.body_end]
                if inner and min(inner, key=lambda x: x.body_end - x.body_start) is not c:
                    continue
                tail = re.sub(r'^\s*(?:\[[^\]]*\]\s*)*', '', c.src.code[c.body_start + a.end():c.body_end])
                decl = re.match(r'[^{;=]*?(\w+)\s*(?:\{|=>|=|;)', tail)
                if decl:
                    saved.append(decl.group(1))
            models[self.model_key(c)] = {'saved': sorted(set(saved))}
        manifest = {'scheme': self.cfg['id_scheme'], 'models': dict(sorted(models.items()))}
        fields = sorted({f['key'] for f in self.scan_saved_spire_fields() if f['key']})
        if fields:
            manifest['saved_fields'] = fields
        return manifest

    def check_id_manifest(self):
        manifest_path = self.base / self.cfg['id_manifest']
        current = self.scan_models()
        if not manifest_path.exists():
            self.notes.append(f'ID 清单 {self.cfg["id_manifest"]} 不存在：发布后运行 snapshot 生成'
                              f'（当前识别到 {len(current["models"])} 个模型）')
            return
        old = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
        old_scheme = old.get('scheme', 'full-name')
        if old_scheme != current['scheme']:
            self.add('id-manifest', f'ID 清单按「{old_scheme}」规则记录，当前配置是「{current["scheme"]}」：'
                                    f'确认 framework 设置无误后重新运行 snapshot')
            return
        models = current['models']
        for name, info in sorted(old.get('models', {}).items()):
            if name not in models:
                short = re.split(r'[.\-]', name)[-1]
                hint = [k for k in models if re.split(r'[.\-]', k)[-1] == short]
                extra = f'（现在是 {hint[0]}？' + ('根命名空间也决定 ModelId' if current['scheme'] == 'baselib' else '命名空间也决定 ModelId') + '）' if hint else ''
                self.add('id-manifest', f'模型 {name} 不见了：被改名、移动或删除{extra}')
                continue
            for prop in info.get('saved', []):
                if prop not in models[name]['saved']:
                    self.add('id-manifest', f'{name} 的 [SavedProperty] {prop} 不见了')
        fields = set(current.get('saved_fields', []))
        for key in old.get('saved_fields', []):
            if key not in fields:
                self.add('id-manifest', f'SavedSpireField 存档键 {key} 不见了：持有者类型或名字被改了，旧存档里的值会丢')
        added = sorted(set(models) - set(old.get('models', {})))
        self.notes.append(f'ID 清单：{len(old.get("models", {}))} 个已记录模型，新增 {len(added)} 个'
                          + ('（发布后重新 snapshot）' if added else ''))

    def run(self):
        self.check_localization()
        self.check_patches()
        self.check_code()
        self.check_baselib()
        self.check_id_manifest()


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


def main(argv: list[str]) -> int:
    # Windows：输出被重定向时默认用系统代码页，中文会乱码或报错；统一用 UTF-8。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure') and not stream.isatty():
            stream.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog='规则：\n' + '\n'.join(f'  {k:<24}{v[0]:<6}{v[1]}' for k, v in RULES.items()))
    ap.add_argument('command', nargs='?', default='check', choices=['check', 'snapshot'])
    ap.add_argument('--config', type=Path)
    ap.add_argument('--strict', action='store_true', help='警告也算失败')
    ap.add_argument('--json', action='store_true', help='以 JSON 输出（供 CI 或测试使用）')
    ap.add_argument('--format', choices=['text', 'msbuild'], default='text',
                    help='msbuild：输出 MSBuild 标准格式「文件(行): error GR-规则: 说明」，VS / Rider 的错误列表能识别并跳转')
    args = ap.parse_args(argv)
    cfg, base = load_config(args.config)
    unknown = set(cfg['rules']) - set(RULES)
    if unknown:
        print('配置里有未知规则：' + '、'.join(sorted(unknown)), file=sys.stderr)
        return 2
    checker = Checker(cfg, base)

    if args.command == 'snapshot':
        manifest = checker.scan_models()
        path = base / cfg['id_manifest']
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        models = manifest['models']
        print(f'已写入 {path.name}（{manifest["scheme"]} 规则）：{len(models)} 个模型，'
              f'{sum(len(m["saved"]) for m in models.values())} 个 [SavedProperty]，'
              f'{len(manifest.get("saved_fields", []))} 个 SavedSpireField')
        return 0

    checker.run()
    errors = [f for f in checker.findings if f.level == 'error' or (args.strict and f.level == 'warn')]
    if args.json:
        print(json.dumps({'findings': [f.__dict__ for f in checker.findings], 'notes': checker.notes,
                          'failed': bool(errors)}, ensure_ascii=False, indent=2))
    elif args.format == 'msbuild':
        for f in sorted(checker.findings, key=lambda f: (f.level != 'error', f.file, f.line)):
            level = 'error' if f.level == 'error' or args.strict else 'warning'
            where = f'{checker.root / f.file}({f.line})' if f.file else 'guardrails'
            print(f'{where}: {level} GR-{f.rule}: {f.message}')
    else:
        print(f'[信息] 框架预设：{cfg["framework"]}')
        for n in checker.notes:
            print('[信息]', n)
        label = {'error': '错误', 'warn': '警告'}
        for f in sorted(checker.findings, key=lambda f: (f.level != 'error', f.rule, f.file, f.line)):
            where = f'{f.file}:{f.line} ' if f.file else ''
            print(f'[{label[f.level]}] {f.rule}  {where}{f.message}')
        counts = {lv: sum(f.level == lv for f in checker.findings) for lv in ('error', 'warn')}
        print(('检查失败' if errors else '检查通过') + f'：{counts["error"]} 个错误，{counts["warn"]} 个警告')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
