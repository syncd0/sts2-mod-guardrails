#!/usr/bin/env python3
"""STS2 模组静态护栏检查（不需要游戏，不需要编译）。

用法：
  python3 -I tools/guardrails.py [check] [--config guardrails.json] [--strict] [--json]
  python3 -I tools/guardrails.py snapshot [--config guardrails.json]

check     运行全部规则。有「错误」时退出码为 1；--strict 时「警告」也算失败。
snapshot  记录当前所有模型类（决定 ModelId）和 [SavedProperty] 成员，写入 ID 清单。
          每次发布后运行一次并提交清单；之后 check 会拦下改名或删除。

配置文件见 templates/guardrails.json，所有键都可省略。规则可以在配置里改级别（error / warn / off），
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

DEFAULT_CONFIG = {
    'source': '.',
    'exclude': ['bin', 'obj', '.git', 'node_modules'],
    'localization': 'assets/localization',
    'patch_interface': 'IPatchMethod',
    'patch_registry_files': ['FeatureTable*.cs'],
    'patch_registry_pattern': r'HookSpec\.(?:Of|Dynamic)<\s*([\w.]+)\s*>',
    'patch_register_doc': None,
    'model_roots': ['RelicModel', 'CardModel', 'PowerModel', 'EventModel', 'AncientEventModel',
                    'EnchantmentModel', 'PotionModel', 'OrbModel', 'AfflictionModel', 'MonsterModel'],
    'id_manifest': 'guardrails-ids.json',
    # static-state 规则默认放过的东西：反射结果和贴图之类的全局缓存，以及「只记一次日志」的开关。
    'static_state_ignore_types': r'\b(?:FieldInfo|MethodInfo|PropertyInfo|ConstructorInfo|Type|Texture2D|ImageTexture|'
                                 r'AtlasTexture|Shader|StyleBox\w*|Font|PackedScene|Logger|Harmony)\b',
    'static_state_ignore_names': r'^_?(?:logged|reported|warned)|(?:logged|reported|warned|attempted)$',
    'rules': {},
}

# 规则名 → (默认级别, 一句话说明)。说明会出现在 --help 和 README 里。
RULES = {
    'loc-parse': ('error', '本地化 JSON 解析失败或某种语言缺表'),
    'loc-keys': ('error', '各语言同一张表的键不一致'),
    'loc-bbcode': ('error', 'BBCode 标签不配对'),
    'patch-unregistered': ('error', '补丁类没有登记，不会被安装'),
    'patch-dangling': ('error', '登记了补丁，但找不到这个类'),
    'patch-undocumented': ('warn', '补丁类没写进补丁登记表（说明为何原生钩子和 RitsuLib 做不到）'),
    'legacy-harmony': ('warn', '旧式 [HarmonyPatch] 补丁：绕过了功能表，失败时不会停用功能'),
    'nondeterministic-random': ('error', '非确定性随机：联机时主机和客户端会算出不同结果'),
    'melted-relic-lookup': ('warn', 'GetRelic<T>() 可能命中已融化的副本，改用只取未融化遗物的查询'),
    'async-void-hook': ('error', 'async void 补丁方法：Harmony 不会等待它，异常也会丢失'),
    'static-state': ('warn', '可变静态字段没有登记到 RunScope，状态会带进下一局'),
    'empty-catch': ('warn', '空 catch：失败被静默吞掉'),
    'id-manifest': ('error', '模型类或 [SavedProperty] 相对 ID 清单被改名或删除：旧存档和联机会坏'),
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
    path: str          # 相对 source 根目录
    raw: str           # 原文（用于读取 guardrails:allow 注释）
    code: str          # 去掉注释和字符串内容后的文本，行号与原文一致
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


def strip_csharp(text: str) -> str:
    """把注释和字符串/字符字面量的内容换成空格，保留换行，便于用正则查代码而不误伤注释。"""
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
    cfg = dict(DEFAULT_CONFIG)
    base = Path.cwd()
    if path is None and (base / 'guardrails.json').exists():
        path = base / 'guardrails.json'
    if path is not None:
        cfg.update(json.loads(path.read_text(encoding='utf-8-sig')))
        base = path.resolve().parent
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
                sources.append(Source(str(p.relative_to(root)), raw, strip_csharp(raw), raw.splitlines()))
    return sources


class Checker:
    def __init__(self, cfg: dict, base: Path):
        self.cfg = cfg
        self.base = base
        self.root = (base / cfg['source']).resolve()
        self.findings: list[Finding] = []
        self.notes: list[str] = []
        self.sources = collect_sources(self.root, cfg['exclude'])

    def add(self, rule: str, message: str, src: Source | None = None, line: int = 0):
        level = level_of(self.cfg, rule)
        if level == 'off':
            return
        if src is not None and line and src.allowed(rule, line):
            return
        self.findings.append(Finding(rule, level, message, src.path if src else '', line))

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
    def check_patches(self):
        iface = re.escape(self.cfg['patch_interface'])
        patch_classes: dict[str, tuple[Source, int]] = {}
        for s in self.sources:
            for m in re.finditer(r'\bclass\s+(\w+)[^{;]*?:\s*[^{;]*\b' + iface + r'\b', s.code):
                patch_classes[m.group(1)] = (s, s.line_of(m.start()))
        registry_files = [s for s in self.sources
                          if any(fnmatch.fnmatch(os.path.basename(s.path), g) for g in self.cfg['patch_registry_files'])]
        registered: dict[str, tuple[Source, int]] = {}
        for s in registry_files:
            for m in re.finditer(self.cfg['patch_registry_pattern'], s.code):
                registered.setdefault(m.group(1).split('.')[-1], (s, s.line_of(m.start())))
        all_classes = {m.group(1) for s in self.sources for m in re.finditer(r'\bclass\s+(\w+)', s.code)}
        if patch_classes or registered:
            for c, (s, ln) in sorted(patch_classes.items()):
                if c not in registered:
                    self.add('patch-unregistered', f'{c} 实现了 {self.cfg["patch_interface"]}，但没有登记', s, ln)
            for c, (s, ln) in sorted(registered.items()):
                if c not in all_classes:
                    self.add('patch-dangling', f'登记了 {c}，但找不到这个类', s, ln)
        doc_path = self.cfg.get('patch_register_doc')
        if doc_path:
            doc = self.base / doc_path
            text = doc.read_text(encoding='utf-8-sig') if doc.exists() else ''
            documented = set(re.findall(r'`(\w+)', text))
            for c, (s, ln) in sorted(patch_classes.items()):
                if c not in documented:
                    self.add('patch-undocumented', f'{c} 没有以 `{c}` 的形式出现在 {doc_path}', s, ln)
        for s in self.sources:
            for m in re.finditer(r'^\s*\[\s*HarmonyPatch\b', s.code, re.M):
                self.add('legacy-harmony', '旧式 [HarmonyPatch]', s, s.line_of(m.start()))
        self.notes.append(f'补丁：{len(patch_classes)} 个补丁类，{len(registered)} 个已登记')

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

    # ---------- 模型与存档字段 ----------
    def scan_models(self) -> dict[str, dict]:
        """返回 {完整类名: {"saved": [...]}}，只含非抽象、继承链（在本工程内）到达 model_roots 的类。"""
        classes = []   # (fullname, short, base_short, abstract, src, body_start, body_end)
        bases: dict[str, str] = {}
        for s in self.sources:
            ns_spans = [(m.start(), m.group(1)) for m in re.finditer(r'\bnamespace\s+([\w.]+)', s.code)]
            for m in re.finditer(
                    r'((?:\b(?:public|internal|private|protected|sealed|abstract|static|partial|file|unsafe)\s+)*)'
                    r'\bclass\s+(\w+)\s*(?:<[^>{]*>)?\s*(?::\s*([^{;]+?))?\s*(?:where\b[^{]*)?\{', s.code):
                mods, short, base_list = m.group(1), m.group(2), m.group(3) or ''
                ns = ''
                for pos, name in ns_spans:
                    if pos < m.start():
                        ns = name
                first = base_list.split(',')[0].strip()
                base_short = re.sub(r'<.*', '', first).split('.')[-1] if first else ''
                start = m.end() - 1
                end = match_brace(s.code, start)
                classes.append((short, ns, base_short, 'abstract' in mods or 'static' in mods, s, start, end))
                bases.setdefault(short, base_short)
        roots = set(self.cfg['model_roots'])

        def is_model(name: str, seen=()) -> bool:
            if name in roots:
                return True
            if name in seen or name not in bases:
                return False
            return is_model(bases[name], seen + (name,))

        # 嵌套类：外层类名也算进完整名。
        result = {}
        for short, ns, base_short, abstract, s, start, end in classes:
            if abstract or not is_model(base_short):
                continue
            outers = [c[0] for c in classes if c[4] is s and c[5] < start and c[6] > end]
            full = '.'.join(x for x in [ns, *outers, short] if x)
            saved = []
            for a in re.finditer(r'\[\s*(?:[\w.]+\.)?SavedProperty\b[^\]]*\]', s.code[start:end]):
                pos = start + a.start()
                inner = [c for c in classes if c[4] is s and c[5] < pos < c[6]]
                if inner and min(inner, key=lambda c: c[6] - c[5])[0] != short:
                    continue
                tail = s.code[start + a.end():end]
                tail = re.sub(r'^\s*(?:\[[^\]]*\]\s*)*', '', tail)
                decl = re.match(r'[^{;=]*?(\w+)\s*(?:\{|=>|=|;)', tail)
                if decl:
                    saved.append(decl.group(1))
            result[full] = {'saved': sorted(set(saved))}
        return result

    def check_id_manifest(self):
        manifest_path = self.base / self.cfg['id_manifest']
        current = self.scan_models()
        if not manifest_path.exists():
            self.notes.append(f'ID 清单 {self.cfg["id_manifest"]} 不存在：发布后运行 snapshot 生成（当前识别到 {len(current)} 个模型类）')
            return
        old = json.loads(manifest_path.read_text(encoding='utf-8-sig')).get('models', {})
        for name, info in sorted(old.items()):
            if name not in current:
                short = name.split('.')[-1]
                hint = [c for c in current if c.split('.')[-1] == short]
                extra = f'（现在叫 {hint[0]}？命名空间也决定 ModelId）' if hint else ''
                self.add('id-manifest', f'模型类 {name} 不见了：被改名、移动或删除{extra}')
                continue
            for prop in info.get('saved', []):
                if prop not in current[name]['saved']:
                    self.add('id-manifest', f'{name} 的 [SavedProperty] {prop} 不见了')
        added = sorted(set(current) - set(old))
        self.notes.append(f'ID 清单：{len(old)} 个已记录模型，新增 {len(added)} 个'
                          + ('（发布后重新 snapshot）' if added else ''))

    def run(self):
        self.check_localization()
        self.check_patches()
        self.check_code()
        self.check_id_manifest()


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
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog='规则：\n' + '\n'.join(f'  {k:<24}{v[0]:<6}{v[1]}' for k, v in RULES.items()))
    ap.add_argument('command', nargs='?', default='check', choices=['check', 'snapshot'])
    ap.add_argument('--config', type=Path)
    ap.add_argument('--strict', action='store_true', help='警告也算失败')
    ap.add_argument('--json', action='store_true', help='以 JSON 输出（供 CI 或测试使用）')
    args = ap.parse_args(argv)
    cfg, base = load_config(args.config)
    unknown = set(cfg['rules']) - set(RULES)
    if unknown:
        print('配置里有未知规则：' + '、'.join(sorted(unknown)), file=sys.stderr)
        return 2
    checker = Checker(cfg, base)

    if args.command == 'snapshot':
        models = checker.scan_models()
        path = base / cfg['id_manifest']
        path.write_text(json.dumps({'models': models}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'已写入 {path.name}：{len(models)} 个模型类，{sum(len(m["saved"]) for m in models.values())} 个 [SavedProperty]')
        return 0

    checker.run()
    errors = [f for f in checker.findings if f.level == 'error' or (args.strict and f.level == 'warn')]
    if args.json:
        print(json.dumps({'findings': [f.__dict__ for f in checker.findings], 'notes': checker.notes,
                          'failed': bool(errors)}, ensure_ascii=False, indent=2))
    else:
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
