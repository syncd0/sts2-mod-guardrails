#!/usr/bin/env python3
"""Deploy explicit build artifacts into an opted-in, isolated STS2 test root."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = 1
STATE_DIR = '.sts2-test-deploy'
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
DEVICE = re.compile(r'CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]', re.I)
DIGEST = re.compile(r'[0-9a-f]{64}')
TRANSACTION = re.compile(r'[0-9a-f]{32}')


class Findings(Exception):
    """The observed state prevents the requested operation."""


class Invalid(Exception):
    """The request or stored metadata cannot be interpreted safely."""


def portable_name(name):
    if not NAME.fullmatch(name) or name.endswith('.') or DEVICE.fullmatch(name.split('.')[0]):
        raise Invalid(f'Invalid portable mod or artifact name: {name!r}')
    return name


def inspect(path, *, required=True):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if required:
            raise Invalid(f'Path does not exist: {path}') from None
        return None
    reparse = getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if stat.S_ISLNK(info.st_mode) or reparse:
        raise Findings(f'Links and reparse points are refused: {path}')
    return info


def directory(path, *, required=True, device=None):
    info = inspect(path, required=required)
    if info is not None:
        if not stat.S_ISDIR(info.st_mode):
            raise Findings(f'Expected a directory: {path}')
        if device is not None and info.st_dev != device:
            raise Findings(f'Mounted directories are refused: {path}')
    return info


def regular_file(path):
    info = inspect(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Findings(f'Expected a regular, unlinked file: {path}')


def checked_path(path, *, is_dir):
    if '..' in path.parts:
        raise Invalid(f'Parent traversal is refused: {path}')
    absolute = path.absolute()
    if os.name == 'nt' and not re.fullmatch(r'[A-Za-z]:', absolute.drive):
        raise Invalid(f'Expected a local drive path: {path}')
    for parent in reversed(absolute.parents):
        directory(parent)
    if is_dir:
        directory(absolute)
    else:
        regular_file(absolute)
    return absolute


def child(parent, name):
    # Treat names that would alias on case-insensitive filesystems consistently.
    for entry in parent.iterdir():
        if entry.name.casefold() == name.casefold() and entry.name != name:
            raise Findings(f'Case mismatch in {parent}: expected {name!r}, found {entry.name!r}')
    return parent / name


def sha256(path):
    regular_file(path)
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def hashes_at(path, device):
    if directory(path, required=False, device=device) is None:
        return {}
    entries = sorted(path.iterdir())
    if not entries:
        raise Findings(f'Unexpected empty directory: {path}')
    return {entry.name: sha256(entry) for entry in entries}


def expect_hashes(path, expected, device):
    actual = hashes_at(path, device)
    if actual == expected:
        return
    missing = sorted(expected.keys() - actual.keys())
    unexpected = sorted(actual.keys() - expected.keys())
    changed = sorted(name for name in actual.keys() & expected.keys() if actual[name] != expected[name])
    raise Findings(f'Drift at {path}: missing={missing}, unexpected={unexpected}, changed={changed}')


def unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise Invalid(f'Duplicate metadata key: {name}')
        result[name] = value
    return result


def read_json(path):
    regular_file(path)
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object)


def write_json(path, data):
    temp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        with temp.open('x', encoding='utf-8') as output:
            json.dump(data, output, sort_keys=True)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def valid_hashes(value):
    if not isinstance(value, dict):
        return False
    if len({name.casefold() for name in value}) != len(value):
        return False
    return all(portable_name(name) and isinstance(digest, str) and DIGEST.fullmatch(digest)
               for name, digest in value.items())


def is_transaction(value):
    return isinstance(value, str) and TRANSACTION.fullmatch(value)


def valid_state(state):
    if not isinstance(state, dict) or state.keys() != {'schema', 'current', 'history'}:
        return False
    if type(state['schema']) is not int or state['schema'] != SCHEMA or not valid_hashes(state['current']):
        return False
    if not isinstance(state['history'], list) or bool(state['current']) != bool(state['history']):
        return False
    return all(isinstance(item, dict) and item.keys() == {'id', 'hashes'}
               and is_transaction(item['id']) and valid_hashes(item['hashes'])
               for item in state['history'])


def get_state(record):
    if inspect(record, required=False) is None:
        return {'schema': SCHEMA, 'current': {}, 'history': []}
    state = read_json(record)
    if not valid_state(state):
        raise Invalid(f'Invalid deployment record: {record}')
    return state


def mods_parts(value):
    parts = value.replace('\\', '/').split('/')
    if not value or not all(NAME.fullmatch(part) for part in parts):
        raise Invalid(f'Expected a path inside the test root, such as mods: {value!r}')
    return [portable_name(part) for part in parts]


def mods_path(root, parts, device):
    path = root
    for part in parts:
        path = child(path, part)
        directory(path, device=device)
    return path


def root_marker(root):
    info = directory(root)
    return {'schema': SCHEMA, 'root': os.path.normcase(str(root)),
            'device': info.st_dev, 'inode': info.st_ino}


def init(root, confirm, mods_dir):
    if not confirm:
        raise Invalid('Initialization requires --confirm-isolated-test-root.')
    if root == Path(root.anchor) or any(root.iterdir()):
        raise Invalid('Initialize an existing empty directory reserved for the test copy.')
    parts = mods_parts(mods_dir)
    sidecar = root / STATE_DIR
    sidecar.mkdir()
    created = []
    try:
        path = root
        for part in parts:
            path = path / part
            path.mkdir()
            created.append(path)
        with (sidecar / 'lock').open('xb') as stream:
            stream.write(b'\0')
        write_json(sidecar / 'marker.json', {**root_marker(root), 'mods': '/'.join(parts)})
    except (OSError, KeyboardInterrupt):
        (sidecar / 'lock').unlink(missing_ok=True)
        sidecar.rmdir()
        for path in reversed(created):
            path.rmdir()
        raise
    return {'action': 'initialized', 'root': str(root), 'mods': str(path)}


@contextmanager
def locked(lock):
    regular_file(lock)
    with lock.open('r+b') as stream:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            raise Findings('Another operation holds the test deployment lock.') from None
        yield


def source_files(raw_paths, root):
    files = {}
    seen = set()
    for raw in raw_paths:
        source = checked_path(raw, is_dir=False)
        name = portable_name(source.name)
        if any(parent.samefile(root) for parent in source.parents):
            raise Invalid(f'Build artifacts must live outside the test root: {source}')
        if name.casefold() in seen:
            raise Invalid(f'Duplicate artifact file name: {name}')
        files[name] = source
        seen.add(name.casefold())
    return files


def copy_checked(files, destination, expected, device):
    destination.mkdir()
    for name, source in files.items():
        regular_file(source)
        with source.open('rb') as src, (destination / name).open('xb') as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
    expect_hashes(destination, expected, device)


def move(source, destination):
    if inspect(destination, required=False) is not None:
        raise Findings(f'Refusing to overwrite an existing path: {destination}')
    source.rename(destination)


def recover(folder, target, device):
    pending = folder / 'pending.json'
    journal = read_json(pending)
    if (not isinstance(journal, dict) or journal.keys() != {'id', 'before', 'after'}
            or not is_transaction(journal['id'])
            or not valid_state(journal['before']) or not valid_state(journal['after'])):
        raise Invalid(f'Invalid recovery journal: {pending}')
    before, after = journal['before'], journal['after']
    current = get_state(folder / 'state.json')
    workspace = folder / journal['id']
    directory(workspace, device=device)
    old, new = workspace / 'before', workspace / 'after'
    saved, staged = hashes_at(old, device), hashes_at(new, device)
    if (saved and saved != before['current']) or (staged and staged != after['current']):
        raise Findings('Transaction files have drifted. Keep the journal and both copies for inspection.')
    if current == after:
        expect_hashes(target, after['current'], device)
        if saved != before['current'] or staged:
            raise Findings('Committed transaction backups or staging do not match the journal.')
        result = 'committed'
    elif current == before:
        actual = hashes_at(target, device)
        if saved or not before['current']:
            if actual:
                if actual != after['current'] or staged:
                    raise Findings('Unexpected live files during recovery.')
                move(target, new)
            if saved:
                move(old, target)
        expect_hashes(target, before['current'], device)
        result = 'restored'
    else:
        raise Findings('Deployment record does not match the recovery journal.')
    pending.unlink()
    return result


def transact(folder, target, before, after, files, transaction, device):
    workspace = folder / transaction
    workspace.mkdir()
    new, old = workspace / 'after', workspace / 'before'
    if files:
        copy_checked(files, new, after['current'], device)
    record = folder / 'state.json'
    pending = folder / 'pending.json'
    write_json(pending, {'id': transaction, 'before': before, 'after': after})
    try:
        expect_hashes(target, before['current'], device)
        if before['current']:
            move(target, old)
            expect_hashes(old, before['current'], device)
        if files:
            move(new, target)
        expect_hashes(target, after['current'], device)
        write_json(record, after)
        pending.unlink()
    except (OSError, Invalid, Findings, KeyboardInterrupt) as error:
        try:
            status = recover(folder, target, device)
        except (OSError, Invalid, Findings, KeyboardInterrupt) as recovery_error:
            raise Invalid(f'Operation interrupted: {error}. Recovery stopped: {recovery_error}. '
                          'Keep the journal and run recover after resolving the conflict.') from error
        if status != 'committed':
            raise Invalid(f'Operation interrupted and the prior deployment was restored: {error}') from error


def operate(args, root, sidecar, parts):
    device = directory(root).st_dev
    mods = mods_path(root, parts, device)
    target = child(mods, args.mod)
    folder = child(sidecar, args.mod)
    folder_exists = directory(folder, required=False, device=device) is not None
    pending = folder / 'pending.json'
    if inspect(pending, required=False) is not None:
        if args.command == 'recover':
            return {'action': recover(folder, target, device), 'mod': args.mod}
        raise Findings('An interrupted operation needs recover before continuing.')
    if args.command == 'recover':
        return {'action': 'no_recovery_needed', 'mod': args.mod}

    before = get_state(folder / 'state.json')
    expect_hashes(target, before['current'], device)
    result = {'mod': args.mod}
    if args.command == 'verify':
        if not before['current']:
            raise Findings(f'No managed deployment to verify for {args.mod}.')
        return {**result, 'action': 'verified', 'files': before['current']}

    history = before['history']
    transaction = uuid.uuid4().hex
    if args.command == 'deploy':
        files = source_files(args.artifact, root)
        expected = {name: sha256(source) for name, source in files.items()}
        if expected == before['current']:
            return {**result, 'action': 'unchanged', 'files': expected, 'dry_run': args.dry_run}
        after_history = [*history, {'id': transaction, 'hashes': before['current']}]
    else:
        if not history:
            raise Findings(f'No managed deployment to roll back for {args.mod}.')
        backup = history[-1]
        expected = backup['hashes']
        previous = folder / backup['id']
        directory(previous, device=device)
        expect_hashes(previous / 'before', expected, device)
        files = {name: previous / 'before' / name for name in expected}
        after_history = history[:-1]

    if not args.dry_run:
        if not folder_exists:
            folder.mkdir()
        after = {'schema': SCHEMA, 'current': expected, 'history': after_history}
        transact(folder, target, before, after, files, transaction, device)
    return {**result, 'action': args.command, 'dry_run': args.dry_run, 'files': expected,
            'prior_files': before['current']}


def run(args):
    root = checked_path(args.test_root, is_dir=True)
    if args.command == 'init':
        return init(root, args.confirm_isolated_test_root, args.mods_dir)
    portable_name(args.mod)
    sidecar = child(root, STATE_DIR)
    directory(sidecar, device=directory(root).st_dev)
    marker = read_json(sidecar / 'marker.json')
    mods = marker.pop('mods', None) if isinstance(marker, dict) else None
    if marker != root_marker(root) or not isinstance(mods, str):
        raise Invalid(f'Test-root marker is invalid or belongs to another directory: {root}')
    with locked(sidecar / 'lock'):
        return operate(args, root, sidecar, mods_parts(mods))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid(message)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    json_output = '--json' in argv
    argv = [arg for arg in argv if arg != '--json']
    parser = Parser(description=__doc__, epilog='Use --json for a machine-readable result.')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('init', 'deploy', 'verify', 'rollback', 'recover'):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument('--test-root', type=Path, required=True)
        if name == 'init':
            command.add_argument('--confirm-isolated-test-root', action='store_true')
            command.add_argument('--mods-dir', default='mods', help='Relative mods path, recorded for later commands. '
                                 'On macOS use SlayTheSpire2.app/Contents/MacOS/mods')
        else:
            command.add_argument('--mod', required=True)
        if name == 'deploy':
            command.add_argument('--artifact', type=Path, required=True, action='append')
        if name in ('deploy', 'rollback'):
            command.add_argument('--dry-run', action='store_true')

    try:
        result, status, code = run(parser.parse_args(argv)), 'ok', 0
    except Findings as error:
        result, status, code = {'message': str(error)}, 'findings', 1
    except (Invalid, OSError, ValueError, KeyboardInterrupt) as error:
        result, status, code = {'message': str(error) or type(error).__name__}, 'error', 2

    if json_output:
        print(json.dumps({'schema': SCHEMA, 'status': status, 'result': result}))
    elif code:
        print(f'[{status}] {result["message"]}', file=sys.stderr)
    else:
        print(json.dumps(result, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
