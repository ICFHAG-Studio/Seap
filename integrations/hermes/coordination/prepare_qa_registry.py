"""Operator CLI: prepare an absent local SEAP registry for evidence-only QA."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile

from pipeline import flow, landing, resource_queue
from pipeline.config import SETTINGS_FILES, settings
from pipeline.providers import resolve


_STATE = '.seap/state'
_LOCAL = _STATE + '/claims.db'
_SHARED = 'seap-resources.db'
_NO_FILTER = {'unspecified', 'unset'}
_ATTRS = ('filter', 'text', 'eol', 'working-tree-encoding', 'ident', 'crlf')
_LFS_PREFIX = b'version https://git-lfs.github.com/spec/v1'
_POINTER = re.compile(r'version https://git-lfs\.github\.com/spec/v1\n'
                      r'oid sha256:([0-9a-f]{64})\nsize (0|[1-9][0-9]{0,18})\n')


def _attributes(root, paths, *options):
    raw = ('\0'.join(paths) + '\0').encode('utf-8')
    # Named queries print 'unspecified' even for a missing attribute. --all
    # omits missing attributes, so require every reported filter to be LFS.
    # An explicit -filter is ambiguous with filter=unset; refuse both.
    listed = landing.git(root, 'check-attr', *options, '--stdin', '-z', '--all', input_=raw)[1].split('\0')
    landing.require(listed[-1] == '' and len(listed) % 3 == 1, 'Unknown Git attribute listing')
    explicit = {name for name, attr in zip(listed[0:-1:3], listed[1:-1:3]) if attr == 'filter'}
    fields = landing.git(root, 'check-attr', *options, '--stdin', '-z', *_ATTRS, input_=raw)[1].split('\0')
    expected = [(path, attr) for path in paths for attr in _ATTRS]
    landing.require(fields[-1] == '' and list(zip(fields[0:-1:3], fields[1:-1:3])) == expected
                    and len(fields) == 3 * len(expected) + 1, 'Unknown Git attributes')
    values = iter(fields[2:-1:3])
    return {path: dict(zip(_ATTRS, (next(values) for _ in _ATTRS)), filter_present=path in explicit)
            for path in paths}


def _lfs_pointers(root, blobs, fmt):
    if not blobs:
        return {}
    landing.require(all(0 < size <= 1024 for size in blobs.values()), 'Unknown pinned Git LFS pointer')
    ids = sorted(blobs)
    raw = ('\n'.join(ids) + '\n').encode('ascii')
    data = landing.git(root, 'cat-file', '--batch', input_=raw)[1]
    pointers, pos = {}, 0
    for oid in ids:
        size = blobs[oid]
        header = f'{oid} blob {size}\n'
        landing.require(data.startswith(header, pos), 'Pinned Git LFS pointer changed')
        start = pos + len(header)
        pos = start + size + 1
        body = data[start:pos - 1]
        match = _POINTER.fullmatch(body)
        landing.require(match and data[pos - 1:pos] == '\n' and int(match[2]) < 2**63,
                        'Unknown pinned Git LFS pointer')
        blob = _blob_hasher(fmt, size)
        blob.update(body.encode('ascii'))
        landing.require(blob.hexdigest() == oid, 'Pinned Git LFS pointer blob does not match tree')
        pointers[oid] = match[1], int(match[2])
    landing.require(pos == len(data), 'Unexpected data from pinned Git LFS pointers')
    return pointers


def _blob_hasher(fmt, size):
    return hashlib.new(fmt, f'blob {size}\0'.encode('ascii'), usedforsecurity=False)


def _check_file(path, mode, oid, fmt, pointer, eol, info):
    key = landing.version(info)
    if os.name != 'nt':
        landing.require(bool(info.st_mode & 0o100) == (mode == '100755'), f'Dirty worktree mode: {path}')
    with path.open('rb') as stream:
        landing.require(landing.same_handle(stream, info), f'Checkout file replaced: {path}')
        # Refuse a pointer in place of payload, including when an external
        # attributes override masks the filter name in both Git queries.
        landing.require(stream.read(len(_LFS_PREFIX)) != _LFS_PREFIX, f'Unmaterialized or ambiguous Git LFS pointer: {path}')
        stream.seek(0)
        if pointer is not None:
            digest, size = pointer
            landing.require(info.st_size == size, f'Git LFS payload size mismatch: {path}')
            observed = landing.hash_stream(stream)
            landing.require((observed['sha256'], observed['size']) == (digest, size), f'Git LFS payload SHA-256 mismatch: {path}')
        else:
            raw = _blob_hasher(fmt, info.st_size)
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                raw.update(chunk)
            if raw.hexdigest() != oid:
                # Git's read-only EOL classification proves CRLF checkout text;
                # verify the converted content ourselves, without any driver.
                landing.require(eol is not None, f'Dirty worktree: {path}')
                stream.seek(0)
                clean = _blob_hasher(fmt, eol)
                count, tail = 0, b''
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    chunk = tail + chunk
                    tail = chunk[-1:] if chunk.endswith(b'\r') else b''
                    if tail:
                        chunk = chunk[:-1]
                    chunk = chunk.replace(b'\r\n', b'\n')
                    count += len(chunk)
                    clean.update(chunk)
                landing.require(not tail and count == eol and clean.hexdigest() == oid, f'Dirty worktree: {path}')
        landing.require(landing.same_handle(stream, info), f'Checkout file changed: {path}')
    landing.require(landing.version(path.lstat()) == key, f'Checkout file changed: {path}')


def _tracked_checkout(root, tree, private):
    """Prove tree/index/worktree equivalence without a filter-capable Git command."""
    index = private / 'index'
    before = landing.snapshot(index)
    fmt = landing.text(root, 'rev-parse', '--show-object-format')
    width = {'sha1': 40, 'sha256': 64}.get(fmt)
    landing.require(width is not None and len(tree) == width, 'Unknown Git object format')
    entries, observed = {}, {}
    for line in filter(None, landing.git(root, 'ls-tree', '-r', '-l', '-z', tree)[1].split('\0')):
        head, name = line.split('\t', 1)
        mode, kind, oid, size = head.split()
        landing.components(name)
        landing.require(mode in ('100644', '100755') and kind == 'blob' and flow.valid_id(oid, width)
                        and size.isascii() and size.isdecimal() and name not in entries,
                        'Unsupported tree state (links, submodules or unknown blobs)')
        entries[name] = mode, oid, int(size)
    landing.topology(entries)
    index_paths = set()
    for line in filter(None, landing.git(root, 'ls-files', '-v', '--stage', '-z')[1].split('\0')):
        head, name = line.split('\t', 1)
        tag, mode, oid, stage = head.split()
        landing.require(tag == 'H' and stage == '0' and name not in index_paths and name in entries
                        and (mode, oid) == entries[name][:2], 'Index differs from pinned tree or has unsupported flags')
        index_paths.add(name)
    landing.require(index_paths == entries.keys() and not landing.git(
        root, 'diff-index', '--cached', '--raw', '--no-ext-diff', '--no-textconv', '--ita-invisible-in-index', tree, '--')[1],
        'Index differs from pinned tree or has unsupported flags')

    paths = sorted(entries)
    # Inspect all tracked paths before Git reads their bytes/attributes. An
    # ignored untracked .gitattributes must not change the checkout's rules.
    dirs = {root}
    for name in paths:
        path = root / name
        observed[name] = landing.inspect(path, 'file')
        dirs.update(dir_ for dir_ in path.parents if dir_.is_relative_to(root))
    for folder in dirs:
        path = folder / '.gitattributes'
        if landing.inspect(path, 'file', missing=True) is not None:
            landing.require(path.relative_to(root).as_posix() in entries, f'Untracked Git attributes: {path}')
    attrs = _attributes(root, paths)
    landing.require(attrs == _attributes(root, paths, '--source=' + tree), 'Checkout attributes differ from pinned tree')
    for name, value in attrs.items():
        expected_filter = 'lfs' if value['filter_present'] else 'unspecified'
        landing.require(value['filter'] == expected_filter, f'Unsupported Git checkout filter: {name}')
        landing.require(all(value[key] in _NO_FILTER for key in ('working-tree-encoding', 'ident', 'crlf'))
                        and value['text'] in _NO_FILTER | {'set', 'auto'} and value['eol'] in _NO_FILTER | {'lf', 'crlf'},
                        f'Unknown Git checkout conversion: {name}')
        landing.require(Path(name).name != '.gitattributes' or value['filter'] in _NO_FILTER,
                        f'Git attributes file cannot be LFS: {name}')
    pointers = _lfs_pointers(root, {entries[name][1]: entries[name][2]
                                   for name in paths if attrs[name]['filter'] == 'lfs'}, fmt)

    # `ls-files --eol` classifies bytes; it does not run checkout filters. For
    # unfiltered paths, exact bytes or provable Git CRLF normalization must match.
    eol = {}
    autocrlf = landing.git(root, 'config', '--type=bool-or-str', '--get', 'core.autocrlf', allowed=(0, 1))
    landing.require(autocrlf in ((1, ''), (0, 'true\n'), (0, 'false\n'), (0, 'input\n')),
                    'Unknown Git core.autocrlf setting')
    auto = autocrlf in ((0, 'true\n'), (0, 'input\n'))
    classified = set()
    for line in filter(None, landing.git(root, 'ls-files', '--eol', '-z')[1].split('\0')):
        head, name = line.split('\t', 1)
        landing.require(name in attrs and name not in classified, 'Unknown Git EOL inventory')
        classified.add(name)
        value = attrs[name]
        if (value['filter'] in _NO_FILTER and value['text'] != 'unset'
                and (value['text'] in ('set', 'auto') or value['eol'] in ('lf', 'crlf') or auto)
                and head.split()[:2] == ['i/lf', 'w/crlf']):
            eol[name] = entries[name][2]
    landing.require(classified == entries.keys(), 'Incomplete Git EOL inventory')
    for name in paths:
        mode, oid, _ = entries[name]
        pointer = pointers[oid] if attrs[name]['filter'] == 'lfs' else None
        _check_file(root / name, mode, oid, fmt, pointer, eol.get(name), observed[name])
    landing.require(not landing.git(root, 'ls-files', '--others', '--exclude-standard', '-z')[1], f'Dirty worktree: {root}')
    landing.require(_attributes(root, paths) == attrs, 'Checkout attributes changed during verification')
    landing.require(all(landing.version(landing.inspect(root / name, 'file')) == landing.version(info)
                        for name, info in observed.items()), 'Tracked checkout changed during verification')
    landing.require(landing.snapshot(index) == before, 'Git index changed during QA checkout verification')
    return entries.keys(), before


def _checkout(root, commit, tree):
    landing.inspect(root / '.git', 'file')
    require = landing.require
    text = landing.text
    require(Path(text(root, 'rev-parse', '--show-toplevel')) == root, 'Expected the exact linked worktree root')
    private = Path(text(root, 'rev-parse', '--absolute-git-dir'))
    common = Path(text(root, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    landing.inspect(common, 'dir')
    landing.inspect(common / 'config', 'file')
    landing.inspect(private / 'commondir', 'file')
    require(private.parent == common / 'worktrees' and landing.disjoint(root, common),
            'Expected separate, registered linked worktree administration')
    registration = landing.linked_registration(root, private)
    common_id = landing.identity(landing.inspect(common, 'dir'))
    common_pointer = landing.snapshot(private / 'commondir')
    records = landing.entries(root)
    row = next((record for record in records[1:] if Path(record['worktree']) == root), {})
    require((row.keys() == {'worktree', 'HEAD', 'branch'} and row['branch'].startswith('refs/heads/')
             or row.keys() == {'worktree', 'HEAD', 'detached'}) and row['HEAD'] == commit,
            'Wrong, locked, prunable or unregistered QA worktree')
    landing.quiet_git(root, private, common)
    require(text(root, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines() == [commit, tree],
            'Assigned QA commit or tree differs')
    landing.inspect(root / _STATE, 'dir', missing=True)
    names, index = _tracked_checkout(root, tree, private)
    require(not any(name.casefold() in ('.seap', _STATE) or name.casefold().startswith(_STATE + '/') for name in names),
            'Git tracks a protected SEAP state path')
    landing.require_ignored(root, {_STATE + '/', _LOCAL}, 'The local SEAP state directory and DB must be Git-ignored')
    config = root / '.seap'
    for name in SETTINGS_FILES:
        landing.inspect(config / name, 'file')
    for name in ('providers.toml', '.gitignore'):
        landing.inspect(config / name, 'file', missing=True)
    cfg = settings(config)
    provider, _ = resolve(root, 'hermes')
    require(provider['providers']['workspace'] == 'seap', 'SEAP workspace provider is not selected')
    require(text(root, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines() == [commit, tree]
            and landing.snapshot(private / 'index') == index, 'QA pair or Git index changed during verification')
    return common, (common_id, common_pointer, registration, index, cfg, provider)


def _absent_state(local, *, stage=None):
    info = landing.inspect(local.parent, 'dir', missing=True)
    if info is None:
        return None
    landing.no_sidecars(local)
    landing.require(landing.inspect(local, 'file', missing=True) is None, 'Local registry already exists; untouched')
    landing.require(set(local.parent.iterdir()) == ({stage} if stage is not None else set()),
                    'Unknown contents in local SEAP state; leave it untouched')
    return landing.identity(info)


def _shared_sidecars(shared):
    prefixes = tuple(shared.name.casefold() + mark for mark in ('-', '.'))
    landing.require(not any(p.name.casefold().startswith(prefixes) for p in shared.parent.iterdir()),
                    'Shared registry sidecar or recovery artifact present')


def _check_shared(conn):
    flow.validate_registry_schema(conn, 'main', flow.SHARED_SCHEMA)
    tables = dict(flow.SHARED_SCHEMA)
    queue = resource_queue.enabled(conn, 'main')
    expected = {('index', f'sqlite_autoindex_{name}_1', name, None) for name in tables}
    if queue:
        tables.update(resource_queue.QUEUE_SCHEMA)
        expected.update({('table', 'sqlite_sequence', 'sqlite_sequence', 'CREATE TABLE sqlite_sequence(name,seq)'),
                         ('index', 'sqlite_autoindex_seap_queue_requests_1', 'seap_queue_requests', None),
                         ('index', 'sqlite_autoindex_seap_queue_events_1', 'seap_queue_events', None),
                         ('index', 'sqlite_autoindex_seap_queue_releases_1', 'seap_queue_releases', None),
                         ('index', 'seap_queue_fifo', 'seap_queue_requests',
                          'CREATE INDEX seap_queue_fifo ON seap_queue_requests (resource, state, generation)')})
    expected.update(('table', name, name, f'CREATE TABLE {name} ({ddl})') for name, (ddl, _) in tables.items())
    landing.require(set(conn.execute('SELECT type,name,tbl_name,sql FROM sqlite_schema')) == expected
                    and conn.execute('PRAGMA application_id').fetchone() == (0,)
                    and conn.execute('PRAGMA user_version').fetchone() == (0,)
                    and conn.execute('PRAGMA integrity_check').fetchall() == [('ok',)],
                    'Damaged or unknown shared SEAP registry')
    landing.require(not any(conn.execute(f'SELECT 1 FROM {name} LIMIT 1').fetchone() for name in flow.SHARED_SCHEMA),
                    'Active shared claim or resource slot')
    if queue:
        landing.require(not conn.execute('''SELECT 1 FROM seap_queue_requests q WHERE q.state='pending'
                        OR (q.state='claimed' AND NOT EXISTS (SELECT 1 FROM seap_queue_releases r
                            WHERE r.run=q.run AND r.owner=q.owner AND r.checkout=q.checkout)) LIMIT 1''').fetchone(),
                        'Pending or unreconciled shared resource ticket')
        landing.require(not conn.execute('''SELECT 1 FROM seap_queue_events e
                        LEFT JOIN seap_queue_requests q USING (generation) WHERE q.generation IS NULL LIMIT 1''').fetchone()
                        and not conn.execute('''SELECT 1 FROM seap_queue_releases r
                        WHERE NOT EXISTS (SELECT 1 FROM seap_queue_requests q WHERE q.state='claimed'
                            AND r.run=q.run AND r.owner=q.owner AND r.checkout=q.checkout) LIMIT 1''').fetchone(),
                        'Inconsistent shared resource queue history')


def _prepare_stage(stage):
    with closing(sqlite3.connect(stage.as_uri() + '?mode=rw', uri=True, timeout=0)) as conn, conn:
        resource_queue.require_durable(conn, 'main')
        conn.execute('BEGIN IMMEDIATE')
        flow.prepare_registry(conn, 'main', stage, flow.LOCAL_SCHEMA)
    with landing.registry(stage, required=True) as conn:
        landing.empty_claims(conn, archive=True)


def prepare(root, commit, tree, *, apply=False):
    """Create schema only, using an exclusive publication of a verified private DB."""
    landing.require(any(flow.valid_id(commit, n) and flow.valid_id(tree, n) for n in (40, 64)),
                    'Expected full assigned Git commit and tree IDs')
    initial = _checkout(root, commit, tree)
    local = root / _LOCAL
    state = _absent_state(local)
    shared = initial[0] / _SHARED
    _shared_sidecars(shared)
    version = landing.version(landing.inspect(shared, 'file'))
    published = False
    try:
        with landing.registry(shared, required=True) as conn:
            _check_shared(conn)
            if apply:
                landing.require(_checkout(root, commit, tree) == initial and _absent_state(local) == state,
                                'QA checkout or state changed before creation')
                if state is None:
                    local.parent.mkdir(mode=0o700)
                    state = _absent_state(local)
                    landing.sync_dir(local.parent.parent)
                fd, name = tempfile.mkstemp(prefix='.qa-registry-', dir=local.parent)
                stage = Path(name)
                try:
                    stage_id = landing.identity(os.fstat(fd))
                finally:
                    os.close(fd)
                try:
                    landing.require(landing.identity(landing.inspect(stage, 'file')) == stage_id,
                                    'Private staging file changed')
                    _prepare_stage(stage)
                    staged = landing.snapshot(stage)
                    landing.require(_checkout(root, commit, tree) == initial and _absent_state(local, stage=stage) == state
                                    and landing.version(landing.inspect(shared, 'file')) == version
                                    and staged['identity'] == stage_id and landing.snapshot(stage) == staged,
                                    'QA checkout, state or shared registry changed before publication')
                    _shared_sidecars(shared)
                    # Atomic create-if-absent on this filesystem. Never open the
                    # final name in write mode or fall back to replacement.
                    os.link(stage, local, follow_symlinks=False)
                    published = True
                finally:
                    # Do not remove an unknown file if a staging path was replaced.
                    info = landing.metadata(stage)
                    if info is not None and landing.identity(info) == stage_id:
                        stage.unlink()
                landing.sync_dir(local.parent)
                with landing.registry(local, required=True) as ready:
                    landing.empty_claims(ready, archive=True)
                final = landing.snapshot(local)
                landing.require(final['identity'] == stage_id and landing.payload(final) == landing.payload(staged),
                                'Published registry was replaced or changed')
                _shared_sidecars(shared)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        if published:
            raise ValueError('Local DB was published but final verification failed; leave it in place for inspection') from exc
        raise
    return dict(status='CREATED' if apply else 'WOULD_CREATE', project=str(root), local=str(local), shared=str(shared),
                commit=commit, tree=tree)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--project', required=True, help='Canonical absolute assigned QA worktree root')
    parser.add_argument('--commit', required=True, help='Full assigned checkout commit')
    parser.add_argument('--tree', required=True, help='Full assigned checkout tree')
    parser.add_argument('--apply', action='store_true', help='Publish the new local DB; default is read-only preview')
    args = parser.parse_args()
    try:
        result = prepare(landing.absolute(args.project), args.commit, args.tree, apply=args.apply)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status='BLOCKED', reason=str(exc))))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
