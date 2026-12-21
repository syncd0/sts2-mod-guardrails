"""Read opt-in events from the most recent initialization of one mod."""
from __future__ import annotations

import json
import re
import uuid

from gamelog import redact

MARKER = '[guardrails-event] '


def names_mod(text, mod):
    match = re.search(r'"mod"\s*:\s*("(?:[^"\\]|\\.)*")', text)
    try:
        return bool(match) and json.loads(match[1]) == mod
    except ValueError:
        return False


def observe(args):
    expected = str(uuid.UUID(args.build)) if args.build else None
    session = None
    last_build = {}
    unreadable = 0
    with args.log.open(encoding='utf-8-sig', errors='replace') as stream:
        for line, raw in enumerate(stream, 1):
            if '[guardrails-build] ' in raw:
                match = re.search(r'\[guardrails-build\] (.+?) ([\da-fA-F-]{36})', raw)
                if match:
                    last_build[match[1]] = line
            if MARKER not in raw:
                continue
            text = raw.partition(MARKER)[2]
            try:
                # Loggers may append color codes after the object.
                event, _ = json.JSONDecoder().raw_decode(text)
            except ValueError:
                event = None
            if not isinstance(event, dict) or not isinstance(event.get('mod'), str):
                if not raw.endswith('\n'):
                    break  # The game is still writing the last line.
                # Another mod's broken output must not hide this mod's events. A lost event of
                # this mod also shows up as a gap in the sequence numbers.
                if names_mod(text, args.mod):
                    raise ValueError(f'Malformed event at line {line}')
                unreadable += 1
                continue
            if event['mod'] != args.mod:
                continue
            kind = event.get('kind')
            if (event.get('v') != 1 or kind not in ('start', 'patch', 'feature', 'installed', 'reset')
                    or not isinstance(event.get('name'), str) or type(event.get('ok')) is not bool
                    or type(event.get('count')) is not int or event['count'] < 0
                    or type(event.get('seq')) is not int
                    or not all(isinstance(event.get(k), str) for k in ('session', 'build'))):
                raise ValueError(f'Invalid event at line {line}')
            build = str(uuid.UUID(event['build']))
            if kind == 'start':
                session = str(uuid.UUID(event['session']))
                assembly = event['name']
                result = dict(session=session, build=build, start_line=line, installed=None,
                              patches=[], features=[], resets=0, reset_failures=0, issues=[])
                seq = 0
            if session is None:
                continue
            seq += 1
            if (str(uuid.UUID(event['session'])) != session or build != result['build']
                    or seq != event['seq']):
                raise ValueError(f'Inconsistent event stream at line {line}')
            if not event['ok']:
                result['issues'].append(dict(kind=kind, line=line))
            if kind in ('feature', 'patch'):
                result['patches' if kind == 'patch' else 'features'].append(
                    dict(name=redact(event['name']), ok=event['ok'], line=line))
            elif kind == 'installed':
                result['installed'] = dict(ok=event['ok'], patch_count=event['count'], line=line)
            elif kind == 'reset':
                result['resets'] += 1
                result['reset_failures'] += int(not event['ok'])
    if session is None:
        return 'unobserved', {'mod': args.mod, 'unreadable_lines': unreadable}, 1
    result['unreadable_lines'] = unreadable
    if last_build.get(assembly, 0) > result['start_line']:
        return 'unobserved', {'mod': args.mod, 'reason': 'newer_initialization'}, 1
    if expected and result['build'] != expected:
        result['issues'].append(dict(kind='build_mismatch', expected=expected))
    if result['installed'] is None:
        result['issues'].append(dict(kind='installation_not_observed'))
    if args.require_reset and not result['resets']:
        result['issues'].append(dict(kind='reset_not_observed'))
    return ('findings', result, 1) if result['issues'] else ('ok', result, 0)
