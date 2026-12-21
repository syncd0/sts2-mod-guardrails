#!/usr/bin/env python3
"""Machine-readable Mod context, diagnostics and runtime observations."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

# python -I omits the script directory. Only import from this tool installation.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guardrails as gr
from observe import observe


MAX_DIAGNOSTICS = 100
# What the SDK adds for <ImplicitUsings>enable</ImplicitUsings>.
IMPLICIT_USINGS = ['System', 'System.Collections.Generic', 'System.IO', 'System.Linq', 'System.Net.Http',
                   'System.Threading', 'System.Threading.Tasks']


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def global_usings(checker):
    """Namespaces the project files import everywhere. Read as text, without evaluating MSBuild."""
    found = []
    files = [*checker.root.glob('*.csproj'), *checker.root.glob('*/*.csproj'), checker.root / 'Directory.Build.props']
    for path in sorted(files):
        if not path.is_file() or set(path.relative_to(checker.root).parts) & set(checker.cfg['exclude']):
            continue
        text = re.sub(r'<!--.*?-->', '', path.read_text(encoding='utf-8-sig', errors='replace'), flags=re.S)
        if re.search(r'<ImplicitUsings>\s*(?:enable|true)\s*<', text, re.I):
            found += IMPLICIT_USINGS
        for item in re.findall(r'<Using\s[^>]*>', text):
            name = re.search(r'\bInclude\s*=\s*"([\w.]+)"', item)
            if name and not re.search(r'\b(?:Static|Alias)\s*=', item):
                found.append(name[1])
    return list(dict.fromkeys(found))


def context(checker):
    cfg = checker.cfg
    manifest = checker.base / cfg['id_manifest']
    saved = gr.read_manifest(manifest) if manifest.exists() else None
    framework = cfg['framework']
    required = {'STS2_REF_DIR': ['sts2.dll', '0Harmony.dll', 'GodotSharp.dll']}
    if framework == 'baselib':
        required['BASELIB_DIR'] = ['BaseLib.dll']
    elif framework == 'ritsulib':
        required['RITSULIB_DIR'] = ['STS2-RitsuLib' + suffix + '.dll' for suffix in ('', '.Shared', '.Runtime')]
    missing = {}
    for var, files in required.items():
        root = os.environ.get(var)
        absent = [name for name in files if not root or not (Path(root) / name).is_file()
                  or not (Path(root) / name).stat().st_size]
        if absent:
            missing[var] = absent
    return {
        'framework': framework, 'config_dir': str(checker.base), 'source_root': str(checker.root),
        'sources': [s.path for s in checker.sources], 'global_usings': global_usings(checker), 'exclude': cfg['exclude'],
        'manifest': {'path': str(manifest), 'exists': saved is not None,
                     'model_count': len(saved['models']) if saved else None},
        'disabled_rules': [rule for rule in gr.RULES if gr.level_of(cfg, rule) == 'off'],
        'api': {'scope': 'game' if framework == 'harmony' else framework,
                'dotnet_on_path': bool(shutil.which('dotnet')),
                'tool_built': (HERE / 'api/bin/Release/net9.0/Guardrails.Api.dll').is_file(),
                'missing_files': missing},
    }


def check(checker, args):
    if args.against and gr.level_of(checker.cfg, 'id-manifest') == 'off':
        raise gr.ConfigError('--against 需要启用 id-manifest 规则')
    checker.run(args.against)
    counts = {level: sum(f.level == level for f in checker.findings) for level in ('error', 'warn')}
    failed = bool(counts['error'] or (args.strict and counts['warn']))
    shown = checker.findings
    if len(shown) > MAX_DIAGNOSTICS:  # Keep errors when there is no room for everything.
        shown = sorted(shown, key=lambda f: f.level != 'error')[:MAX_DIAGNOSTICS]
    return ('findings' if failed else 'ok', {
        'framework': checker.cfg['framework'], 'source_root': str(checker.root),
        'strict': args.strict, 'counts': counts, 'notes': checker.notes,
        'guidance': {rule: gr.RULES[rule][1] for rule in sorted({f.rule for f in shown})},
        'diagnostics': [dict(vars(f)) for f in shown], 'truncated': len(shown) < len(checker.findings),
    }, int(failed))


def impact(checker, args):
    scope = checker.cfg['framework']
    dll = HERE / 'api/bin/Release/net9.0/Guardrails.Api.dll'
    if not dll.is_file():
        raise ValueError('Build tools/api in Release mode before running impact')
    command = ['dotnet', str(dll), 'game' if scope == 'harmony' else scope, 'impact', args.type]
    if args.member:
        command.append(args.member)
    # Keep the source list off the command line, especially on Windows.
    sources = [str(checker.root / src.path) for src in checker.sources] + args.source
    command.extend(['--sources-json', '-'])
    for option in ('reference', 'define'):
        for value in getattr(args, option):
            command.extend(['--' + option, value])
    for name in global_usings(checker):
        command.extend(['--using', name])
    proc = subprocess.run(command, input=json.dumps(sources), capture_output=True, encoding='utf-8', errors='replace')
    try:
        data = json.loads(proc.stdout)
        if data['schema'] != 1 or proc.returncode not in (0, 1, 2):
            raise ValueError()
        # context already lists the sources. Repeating hundreds of paths here buries the answer.
        inputs = [item for item in data['inputs'] if 'source' not in item]
        return data['status'], {'inputs': inputs, 'source_count': len(data['inputs']) - len(inputs),
                                'analysis': data['result']}, proc.returncode
    except (ValueError, KeyError, TypeError):
        raise ValueError('API query failed: ' + proc.stderr[:1000]) from None


def run():
    parser = Parser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    subs.add_parser('context').add_argument('--config', type=Path)
    checks = subs.add_parser('check')
    checks.add_argument('--config', type=Path)
    checks.add_argument('--strict', action='store_true')
    checks.add_argument('--against', type=Path, action='append', default=[])
    analysis = subs.add_parser('impact')
    analysis.add_argument('--config', type=Path)
    analysis.add_argument('type')
    analysis.add_argument('member', nargs='?')
    for option in ('reference', 'define', 'source'):
        analysis.add_argument('--' + option, action='append', default=[])
    runtime = subs.add_parser('observe')
    runtime.add_argument('--log', type=Path, required=True)
    runtime.add_argument('--mod', required=True)
    runtime.add_argument('--build', help='Expected assembly MVID')
    runtime.add_argument('--require-reset', action='store_true')
    args = parser.parse_args()
    if args.command == 'observe':
        return observe(args)
    checker = gr.Checker(*gr.load_config(args.config))
    if args.command == 'context':
        return 'ok', context(checker), 0
    if args.command == 'impact':
        return impact(checker, args)
    return check(checker, args)


if __name__ == '__main__':
    try:
        status, result, code = run()
    except (OSError, ValueError, gr.ConfigError, RecursionError) as exc:
        status, result, code = 'invalid_input', {'error': str(exc)}, 2
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    print(json.dumps({'schema': 1, 'status': status, 'result': result}, ensure_ascii=False))
    sys.exit(code)
