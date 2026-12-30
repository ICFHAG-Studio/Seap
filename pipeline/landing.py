"""Preview or apply one externally authorized fast-forward and worktree retirement.

This is a manual, cooperative protocol. The operator independently obtains the
SHA-256 of the approved request and holds the named reservation through the
last readback. Requests, reports, executable checks and Git configuration must
be trusted. Proof references are not authentication or process discovery.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
from contextlib import closing, contextmanager
from pathlib import Path

from . import candidate, coordination, flow, resource_queue
from .config import ROOT, settings
from .providers import resolve
from .ue_identity import descriptor_name, read_descriptor


class Refused(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Refused(message)


def fields(obj, names):
    require(isinstance(obj, dict) and obj.keys() == set(names.split()),
            'Expected fields: ' + names)
    return obj


def label(value):
    return isinstance(value, str) and bool(value.strip()) and not any(ord(c) < 32 for c in value)


# Restrict destructive path names to a portable, unambiguous subset. Do not
# case-normalize input into a different file or treat a redirected path as real.
_DEVICE = re.compile(r'(?i)(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)')


def components(name):
    require(label(name) and not re.search(r'[\\:*?"<>|\x7f]', name), 'Ambiguous path')
    parts = name.split('/')
    require(all(p and p[0] != ' ' and not p.endswith(('.', ' ')) and '~' not in p
                and p.casefold() != '.git' and not _DEVICE.match(p) for p in parts),
            f'Ambiguous path: {name}')
    return parts


def metadata(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT, f'Redirected path: {path}')
    return info


def inspect(path, kind, *, missing=False):
    """Check every component without following a link; require canonical spelling."""
    require(path.is_absolute() and '..' not in path.parts, f'Expected absolute canonical path: {path}')
    for item in (*reversed(path.parents), path):
        info = metadata(item)
        if info is None and missing:
            require(all(child.name.casefold() != item.name.casefold() for child in item.parent.iterdir()),
                    f'Path alias: {item}')
            return None
        require(info is not None, f'Missing path: {item}')
        if item != path or kind == 'dir':
            require(stat.S_ISDIR(info.st_mode), f'Not a directory: {item}')
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f'Not a private regular file: {item}')
    require(path.resolve(strict=True).parts == path.parts, f'Path alias: {path}')
    return info


def identity(info):
    require(info.st_ino, 'Filesystem does not report stable file identities')
    # Before Python 3.12, Windows exposes creation time through st_ctime_ns.
    birth = getattr(info, 'st_birthtime_ns', info.st_ctime_ns if os.name == 'nt' else None)
    return [info.st_dev, info.st_ino, birth]


def version(info):
    return identity(info) + [info.st_ctime_ns, info.st_mtime_ns, info.st_size]


def same_handle(stream, info):
    actual = os.fstat(stream.fileno())
    # Windows may return different timestamp precision from enumeration and
    # open handles. Compare handle identity/size and check path timestamps separately.
    if os.name == 'nt':
        return (actual.st_dev, actual.st_ino, actual.st_size) == (info.st_dev, info.st_ino, info.st_size)
    return version(actual) == version(info)


def hash_stream(stream):
    digest = hashlib.sha256()
    size = 0
    while block := stream.read(1024 * 1024):
        size += len(block)
        digest.update(block)
    return dict(size=size, sha256=digest.hexdigest())


def snapshot(path, *, linked=False):
    # Hardlinks are legal only in the journal-owned publication window.
    if linked:
        inspect(path.parent, 'dir')
        info = metadata(path)
        require(info and stat.S_ISREG(info.st_mode) and 1 <= info.st_nlink <= 2
                and path.resolve(strict=True).parts == path.parts, f'Invalid publication file: {path}')
    else:
        info = inspect(path, 'file')
    with path.open('rb') as stream:
        key = version(info)
        require(same_handle(stream, info), f'File replaced: {path}')
        digest = hash_stream(stream)
        require(same_handle(stream, info), f'File changed: {path}')
    require(version(path.lstat()) == key and digest['size'] == info.st_size, f'File changed: {path}')
    return dict(**digest, identity=identity(info), version=key)


def sync_dir(path):
    # Windows does not expose a portable directory fsync through Python. File
    # contents are flushed on both platforms; recovery revalidates names.
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def git(root, *args, allowed=(0,), input_=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1')
    run = subprocess.run(['git', '--no-optional-locks', '-c', 'core.fsmonitor=false',
                          '-c', 'core.untrackedCache=false', '-c', 'core.ignoreStat=false',
                          '-c', 'core.trustctime=true', '-c', 'core.checkStat=default',
                          '-c', 'core.hooksPath=/dev/null', '-c', 'maintenance.auto=false',
                          '-c', 'gc.auto=0', '-C', str(root), *args],
                         env=env, input=input_, capture_output=True, timeout=120)
    require(run.returncode in allowed, f'Git {args[0]} failed (exit {run.returncode})')
    return run.returncode, run.stdout.decode('utf-8')


def text(root, *args):
    return git(root, *args)[1].removesuffix('\n')


def entries(root):
    output = git(root, 'worktree', 'list', '--porcelain', '-z')[1]
    records = []
    for block in output.removesuffix('\0\0').split('\0\0'):
        fields_ = [entry.partition(' ') for entry in block.split('\0')]
        record = {key: value for key, _, value in fields_}
        require(len(fields_) == len(record) and 'worktree' in record, 'Ambiguous Git registration')
        records.append(record)
    roots = [Path(row['worktree']) for row in records]
    require(all(root.is_absolute() for root in roots) and len(set(roots)) == len(roots),
            'Ambiguous worktree roots')
    return records


def linked_registration(root, git_dir):
    """Return the identifier for the *current allocation*, not its folder name.

    Collect under the same exclusive handoff as approval. Fail on path reuse;
    this observation is not itself a consumer release or reservation.
    """
    root, git_dir = Path(root), Path(git_dir)
    marker, backlink = root / '.git', git_dir / 'gitdir'
    state = dict(root=str(root), root_id=identity(inspect(root, 'dir')), git_dir=str(git_dir),
                 git_dir_id=identity(inspect(git_dir, 'dir')),
                 pointer=snapshot(marker), backlink=snapshot(backlink))
    require(Path(marker.read_text(encoding='utf-8').strip().removeprefix('gitdir: ')) == git_dir
            and Path(backlink.read_text(encoding='utf-8').strip()) == marker,
            'Expected absolute, reciprocal worktree Git registration')
    return flow.pin(state)


def registration(root, git_dir, *, primary=False):
    """Observation for an approval handoff; never create a registration."""
    if primary:
        return flow.pin(dict(root_id=identity(inspect(root, 'dir')),
                             git_dir_id=identity(inspect(git_dir, 'dir')), root=root.as_posix()))
    return linked_registration(root, git_dir)


_GIT_BUSY = ('index.lock', 'HEAD.lock', 'packed-refs.lock', 'config.lock', 'config.worktree.lock',
             'MERGE_HEAD', 'MERGE_MSG', 'MERGE_MODE', 'AUTO_MERGE', 'MERGE_AUTOSTASH',
             'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'REBASE_HEAD', 'rebase-merge', 'rebase-apply',
             'sequencer', 'BISECT_START', 'BISECT_LOG', 'BISECT_HEAD', 'gc.pid', 'shallow.lock',
             'maintenance.lock', 'ORIG_HEAD.lock', 'FETCH_HEAD.lock')


def quiet_git(root, private, common):
    for directory in {private, common}:
        for name in ('HEAD', 'ORIG_HEAD', 'index', 'config', 'config.worktree', 'packed-refs', 'logs/HEAD'):
            inspect(directory / name, 'file', missing=True)
        for name in _GIT_BUSY:
            require(metadata(directory / name) is None, f'Git operation or lock in progress: {name}')
        # A lock can be on a branch instead of HEAD. Use Git paths for worktree
        # refs; the common refs (including stash) can be packed.
        for name in ('refs', 'reftable'):
            refs = directory / name
            if not inspect(refs, 'dir', missing=True):
                continue
            for base, folders, files in os.walk(refs, onerror=_raise):
                for name in folders:
                    inspect(Path(base) / name, 'dir')
                for name in files:
                    require(not name.endswith('.lock'), f'Git ref lock in progress: {name}')
                    inspect(Path(base) / name, 'file')
    require(metadata(common / 'info/grafts') is None and not text(root, 'replace', '-l')
            and text(root, 'rev-parse', '--is-shallow-repository') == 'false',
            'Unsupported replaced, grafted or shallow history')
    rc, _ = git(root, 'config', '--name-only', '--get-regexp',
                r'^(core\.(worktree|sparsecheckout)|extensions\.partialclone|remote\..*\.promisor)',
                allowed=(0, 1))
    require(rc == 1, 'Unsupported checkout override, sparse or partial clone')


def preserve_source_history(root, private):
    # Git removes the private administration directory, not only the checkout.
    # Standard Git bookkeeping is expected; an unknown private file is not.
    known = {'HEAD', 'ORIG_HEAD', 'FETCH_HEAD', 'COMMIT_EDITMSG', 'commondir', 'gitdir', 'index', 'logs/HEAD',
             'logs/', 'refs/', 'refs/heads/', 'refs/tags/'}
    extra = filesystem_files(private) - known
    require(not extra, f'Unknown private Git worktree data: {sorted(extra)!r}')
    require(not text(root, 'for-each-ref', '--format=%(refname)', 'refs/bisect', 'refs/worktree', 'refs/rewritten'),
            'Source contains private Git refs that would be lost on removal')
    # Removing a worktree also removes its private HEAD reflog. Named shared
    # refs can preserve those commits; a reflog alone cannot.
    oids = set(text(root, 'reflog', 'show', '--format=%H', 'HEAD').splitlines())
    _, orig = git(root, 'rev-parse', '--verify', '--quiet', 'ORIG_HEAD', allowed=(0, 1))
    if orig.strip():
        oids.add(orig.strip())
    if oids:
        raw = ('\n'.join(sorted(oids)) + '\n').encode('ascii')
        require(not git(root, 'rev-list', '--max-count=1', '--stdin', '--not', '--branches', '--tags',
                        '--remotes', input_=raw)[1], 'Source has private reflog commits without a durable ref')


def _raise(exc):
    raise exc


def tracked(root):
    result = set()
    for line in filter(None, git(root, 'ls-files', '-v', '--stage', '-z')[1].split('\0')):
        flags, name = line.split('\t', 1)
        tag, mode, _, stage = flags.split()
        require(tag == 'H' and stage == '0' and mode in ('100644', '100755'),
                'Unsupported index state (hidden flags, conflicts, links or submodules)')
        components(name)
        require(name not in result, f'Duplicate index path: {name}')
        result.add(name)
    topology(result)
    no_filters(root, result)
    require(not git(root, 'status', '--porcelain=v1', '-z', '--untracked-files=all',
                    '--ignore-submodules=none')[1], f'Dirty worktree: {root}')
    return result


def no_filters(root, paths, *, tree=None):
    if not paths:
        return
    location = ['--source=' + tree] if tree else []
    raw = '\0'.join(sorted(paths)).encode('utf-8') + b'\0'
    attributes = git(root, 'check-attr', '--stdin', '-z', *location, 'filter', input_=raw)[1].split('\0')
    require(len(attributes) == 3 * len(paths) + 1
            and all(value in ('unspecified', 'unset') for value in attributes[2:-1:3]),
            'External Git checkout filters apply to tracked paths')


def require_ignored(root, names, message):
    raw = ('\0'.join(sorted(names)) + '\0').encode('utf-8')
    output = git(root, 'check-ignore', '--no-index', '--stdin', '-z', allowed=(0, 1), input_=raw)[1]
    require(set(output.split('\0')) - {''} == set(names), message)


def filesystem_files(root, *, git_marker=False):
    """Include ignored empty directories, not just entries Git chooses to show."""
    seen = set()
    leaves = set()
    for base, folders, files in os.walk(root, onerror=_raise):
        if git_marker and Path(base) == root:
            require('.git' in files, 'Missing linked worktree marker')
            files.remove('.git')
        for name in folders + files:
            path = Path(base) / name
            rel = path.relative_to(root).as_posix()
            components(rel)
            require(rel.casefold() not in seen, f'Colliding paths: {rel}')
            seen.add(rel.casefold())
            inspect(path, 'dir' if name in folders else 'file')
            if name in files:
                leaves.add(rel)
        if not folders and not files and Path(base) != root:
            leaves.add(Path(base).relative_to(root).as_posix() + '/')
    return leaves


def no_sidecars(path):
    require(not any(metadata(path.with_name(path.name + suffix)) is not None
                    for suffix in ('-wal', '-shm', '-journal')),
            f'Busy SQLite state or sidecars: {path}')


@contextmanager
def registry(path, *, private=False, required=False):
    info = inspect(path, 'file', missing=True)
    if inspect(path.parent, 'dir', missing=True):
        no_sidecars(path)
    if info is None and not required:
        yield None
        return
    require(info is not None, f'Missing SQLite registry: {path}')
    with path.open('rb') as stream:
        header = stream.read(20)
        require(same_handle(stream, info)
                and header[:16] == b'SQLite format 3\x00' and header[18:20] == b'\x01\x01',
                f'Expected rollback-format SQLite registry: {path}')
    # Only the retiring private DB gets a SQLite exclusive lock probe. No SQL
    # writes are issued. Never open live registries in write mode.
    uri = path.as_uri() + ('?mode=rw' if private else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, timeout=0)) as con:
        con.execute('PRAGMA trusted_schema=OFF')
        con.execute('BEGIN EXCLUSIVE' if private else 'BEGIN')
        require(con.execute('PRAGMA journal_mode').fetchone()[0] in ('delete', 'truncate', 'persist'),
                f'Expected rollback-format SQLite registry: {path}')
        yield con
        require(version(inspect(path, 'file')) == version(info), f'Registry changed: {path}')
        no_sidecars(path)


def empty_claims(con, *, archive=False):
    flow.validate_registry_schema(con, 'main', flow.LOCAL_SCHEMA)
    require(not con.execute('SELECT 1 FROM claims LIMIT 1').fetchone(), 'Active local claims')
    if archive:
        expected = [('index', 'sqlite_autoindex_claims_1', 'claims', None),
                    ('table', 'claims', 'claims', 'CREATE TABLE claims (' + flow.LOCAL_SCHEMA['claims'][0] + ')')]
        actual = con.execute('SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name').fetchall()
        require(actual == expected and con.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
                and con.execute('PRAGMA application_id').fetchone() == (0,)
                and con.execute('PRAGMA user_version').fetchone() == (0,),
                'Private receipt does not have the known empty claims schema')


def other_blockers(common, target, wait_stores):
    with registry(common / 'seap-resources.db') as con:
        if con is not None:
            flow.validate_registry_schema(con, 'main', flow.SHARED_SCHEMA)
            for table in flow.SHARED_SCHEMA:
                require(not con.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone(),
                        'Active repository claims or resource slots')
            if resource_queue.enabled(con, 'main'):
                require(not con.execute("SELECT 1 FROM seap_queue_requests WHERE state='pending' LIMIT 1").fetchone(),
                        'Pending resource tickets')
    # The primary live receipt, when also on target, is inspected read-only;
    # it is never copied, written, or used as a migration destination.
    with registry(target / '.seap/state/claims.db') as con:
        if con is not None:
            empty_claims(con)
    for path in wait_stores:
        with registry(path, required=True) as con:
            require(con.execute('PRAGMA application_id').fetchone() == (coordination._APP_ID,)
                    and con.execute('PRAGMA user_version').fetchone() == (1,), 'Unknown wait registry schema')
            require(not con.execute(f'SELECT 1 FROM waits WHERE {coordination.WAIT_BLOCKER} LIMIT 1').fetchone(),
                    'Pending waits or uncertain resume intent')


def absolute(value):
    require(label(value), 'Expected an absolute path')
    path = Path(value)
    require(path.is_absolute() and path.as_posix() == value and '..' not in path.parts,
            f'Expected an absolute path in canonical slash notation: {value}')
    require(not re.search(r'[\\:*?"<>|~\x7f]', '/'.join(path.parts[1:]))
            and all(p[0] != ' ' and not p.endswith(('.', ' ')) and not _DEVICE.match(p)
                    for p in path.parts[1:]), f'Ambiguous absolute path: {value}')
    return path


def disjoint(a, b):
    return not a.is_relative_to(b) and not b.is_relative_to(a)


def read_small(path, limit=256 * 1024):
    info = inspect(path, 'file')
    require(info.st_size <= limit, f'Input too large: {path}')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
        require(same_handle(stream, info), f'Input changed: {path}')
    require(len(raw) == info.st_size and version(path.lstat()) == version(info), f'Input changed: {path}')
    return raw


def request_data(data):
    fields(data, 'schema authority storage primary primary_registration source target plan evidence approved_pin '
                 'wait_stores transcripts checks disk')
    require(type(data['schema']) is int and data['schema'] == 1, 'Expected landing request schema 1')
    authority = fields(data['authority'], 'owner authorization target_reservation consumer_release '
                                          'coordination_release preservation_review')
    require(all(label(v) for v in authority.values()), 'Missing independently approved authority or release proof')
    source = fields(data['source'], 'root branch registration')
    target = fields(data['target'], 'root branch commit tree registration')
    for endpoint in (source, target):
        absolute(endpoint['root'])
        require(label(endpoint['branch']) and endpoint['branch'].startswith('refs/heads/'),
                'Expected exact refs/heads/ branch names')
        require(flow.valid_id(endpoint['registration'], 64), 'Expected bound worktree registration SHA-256')
    require(flow.valid_id(data['approved_pin'], 64), 'Expected independent verification pin')
    flow.scenarios(data['plan'])
    n = len(data['plan']['commit'])
    require(all(flow.valid_id(target[k], n) for k in ('commit', 'tree'))
            and target['commit'] != data['plan']['commit'], 'Expected an exact pre-landing target pair')
    require(source['branch'] != target['branch'], 'Source and target branches must be distinct')
    absolute(data['storage'])
    absolute(data['primary'])
    require(flow.valid_id(data['primary_registration'], 64), 'Expected bound primary registration SHA-256')
    stores = data['wait_stores']
    require(isinstance(stores, list) and len(stores) <= 32, 'Expected explicit list of wait stores (or [])')
    require(len(set(map(absolute, stores))) == len(stores), 'Repeated wait store')
    disk = fields(data['disk'], 'target_bytes reserved_bytes')
    require(all(type(v) is int and v >= 0 for v in disk.values()) and disk['target_bytes'] > 0,
            'Expected a positive approved target cost and nonnegative reserved bytes')
    transcripts = data['transcripts']
    require(isinstance(transcripts, dict) and len(transcripts) <= 64, 'Expected at most 64 approved transcripts')
    for name, digest in transcripts.items():
        parts = components(name)
        require(parts[0].casefold() not in ('manifest.json', '.landing-copy')
                and all(not re.match(r'(?i)(\.env(?:\.|$)|.*\.(?:db|sqlite3?|pem|key|pfx|p12)$|'
                                     r'id_(?:rsa|ed25519)|credentials(?:\.|$)|secrets?(?:\.|$))', p)
                        for p in parts), f'Reserved or sensitive transcript path: {name}')
        fields(digest, 'size sha256')
        require(type(digest['size']) is int and digest['size'] >= 0 and flow.valid_id(digest['sha256'], 64),
                f'Expected approved size and SHA-256 for {name}')
    # Detect aliases and file/parent collisions before making any directories.
    topology([*transcripts, '.seap/state/claims.db'])
    checks = data['checks']
    require(isinstance(checks, list) and 0 < len(checks) <= 32, 'Expected 1–32 approved post-landing checks')
    for check in checks:
        fields(check, 'id argv sha256 timeout_seconds')
        require(label(check['id']) and isinstance(check['argv'], list) and check['argv']
                and all(isinstance(arg, str) and '\0' not in arg for arg in check['argv']),
                'Expected a check ID and explicit argument vector')
        exe = absolute(check['argv'][0])
        require((os.name != 'nt' or exe.suffix.lower() == '.exe') and flow.valid_id(check['sha256'], 64)
                and type(check['timeout_seconds']) is int and 0 < check['timeout_seconds'] <= 3600,
                'Expected native executable, approved SHA-256 and bounded timeout')
    require(len({c['id'] for c in checks}) == len(checks), 'Repeated approved check ID')
    return data


def topology(paths):
    spellings, files, dirs = {}, set(), set()
    for path in paths:
        parts = path.split('/')
        for i in range(1, len(parts) + 1):
            name = '/'.join(parts[:i])
            require(spellings.setdefault(name.casefold(), name) == name, f'Path spelling collision: {name}')
            (files if i == len(parts) else dirs).add(name)
    require(not files & dirs, 'File and directory paths collide')
    return dirs


@contextmanager
def reservation(path, expected, apply):
    info = inspect(path, 'file')
    key = version(info)
    with path.open('r+b' if apply else 'rb') as stream:
        if apply:
            # One pre-provisioned lock per project, shared by its authorized
            # landing controllers. Process exit releases it even after a crash.
            try:
                if os.name == 'nt':
                    import msvcrt
                    stream.seek(1024 * 1024)  # Lock outside readable JSON bytes.
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise Refused('Another landing holds the project reservation') from exc

        def recheck():
            require(version(inspect(path, 'file')) == key and same_handle(stream, info)
                    and flow.decode_json(read_small(path).decode('utf-8')) == expected,
                    'Project reservation or release proof changed')

        recheck()
        yield recheck


class Journal:
    """One append-only report: durable snapshots; ignore only a torn final line."""
    def __init__(self, path, binding):
        self.path, self.binding = path, binding
        self.state, self.key, self.end, self.size = None, None, 0, 0
        if not inspect(path, 'file', missing=True):
            return
        self.key = identity(path.lstat())
        raw = read_small(path, 32 * 1024 * 1024)
        self.size = len(raw)
        complete = raw.rfind(b'\n') + 1
        require(complete, 'Unowned or incomplete initial landing report; retain worktree')
        for i, line in enumerate(raw[:complete].splitlines()):
            record = flow.decode_json(line.decode('utf-8'))
            fields(record, 'sequence binding state checksum')
            digest = record.pop('checksum')
            recorded = record['binding']
            require(flow.pin(record) == digest and record['sequence'] == i and isinstance(recorded, dict),
                    'Landing report is damaged')
            distribution = recorded.get('controller_distribution')
            require(flow.valid_id(distribution, 64),
                    'Landing report has missing or invalid controller distribution provenance')
            require(distribution == binding['controller_distribution'], 'Landing report controller distribution mismatch')
            require(recorded == binding, 'Landing report belongs to a different intent')
            require(isinstance(record['state'], dict) and {'status', 'copies', 'dirs', 'checks_passed', 'retire',
                    'source_files', 'source_git_dir', 'merge_observed'} <= record['state'].keys(),
                    'Landing report is missing the durable intent')
            self.state = record['state']
        self.sequence, self.end = i + 1, complete

    def save(self, state):
        inspect(self.path.parent, 'dir')
        if self.key is None:
            stream = os.fdopen(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                                       | getattr(os, 'O_BINARY', 0), 0o600), 'wb')
            self.sequence = 0
        else:
            require(identity(inspect(self.path, 'file')) == self.key, 'Landing report was replaced')
            stream = self.path.open('r+b')
        with stream:
            info = os.fstat(stream.fileno())
            key = identity(info)
            require((self.key is None or key == self.key) and info.st_size == self.size,
                    'Landing report changed outside reservation')
            raw = dict(sequence=self.sequence, binding=self.binding, state=state)
            encoded = (json.dumps(dict(**raw, checksum=flow.pin(raw)), ensure_ascii=True,
                                  sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')
            require(self.end + len(encoded) <= 32 * 1024 * 1024, 'Landing report exceeded its size limit')
            stream.seek(self.end)
            stream.write(encoded)
            stream.truncate()
            stream.flush()
            os.fsync(stream.fileno())
        sync_dir(self.path.parent)
        self.sequence += 1
        self.end += len(encoded)
        self.size, self.key, self.state = self.end, key, state


def write_exclusive(path):
    inspect(path.parent, 'dir')
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                             | getattr(os, 'O_BINARY', 0), 0o600), 'wb')


def payload(snapshot_):
    return {key: snapshot_[key] for key in ('size', 'sha256')}


class Landing:
    def __init__(self, project, request, approved_request, harness, apply):
        self.apply, self.harness = apply, harness
        self.request = absolute(request.as_posix() if isinstance(request, Path) else request)
        raw = read_small(self.request)
        require(flow.valid_id(approved_request, 64) and hashlib.sha256(raw).hexdigest() == approved_request,
                'Request does not match independently approved SHA-256')
        self.data = data = request_data(flow.decode_json(raw.decode('utf-8-sig')))
        self.approval = approved_request
        self.source = absolute(data['source']['root'])
        self.target = absolute(data['target']['root'])
        self.primary = absolute(data['primary'])
        self.storage = absolute(data['storage'])
        self.wait_stores = list(map(absolute, data['wait_stores']))
        self.plan = data['plan']
        self.alloc = data['source']['registration']
        require(absolute(project.as_posix() if isinstance(project, Path) else project).parts == self.target.parts,
                '--project must be the exact approved target root')
        self.common = self.primary / '.git'
        self.state_dir = self.primary / '.seap/state'
        self.archive = self.state_dir / 'archive' / self.alloc
        self.database = self.state_dir / f'claims.{self.alloc}.db'
        self.stage = self.archive / '.landing-copy'
        self.report = self.storage / f'land-{self.alloc}.jsonl'
        self.source_db = self.source / '.seap/state/claims.db'
        self.artifacts = {'receipt': (self.source_db, self.database, None)}
        self.artifacts.update({f'transcript:{name}': (self.source.joinpath(*name.split('/')),
                                                     self.archive.joinpath(*name.split('/')), expected)
                               for name, expected in sorted(data['transcripts'].items())})
        self.artifacts['manifest'] = (None, self.archive / 'manifest.json', None)
        self.journal = None

    def registration_table(self):
        for root in (self.target, self.primary, self.storage, ROOT):
            inspect(root, 'dir')
        inspect(self.common, 'dir')
        inspect(self.common / 'config', 'file')
        require(registration(self.primary, self.common, primary=True) == self.data['primary_registration'],
                'Primary worktree allocation changed')
        require(disjoint(self.target, self.source) and disjoint(self.primary, self.source), 'Overlapping checkout roots')
        table = entries(self.primary)
        require(Path(table[0]['worktree']) == self.primary, 'Approved archive root is not the primary worktree')
        for row in table:
            root = Path(row['worktree'])
            require(all(disjoint(root, p) for p in (ROOT, self.storage, self.request, *self.wait_stores)),
                    'Controller, request, storage and wait stores must be external to project worktrees')
            require(not Path.cwd().resolve().is_relative_to(root), 'Run landing from outside project worktrees')
            if root not in (self.source, self.target, self.primary):
                require(disjoint(root, self.source) and disjoint(root, self.target)
                        and disjoint(root, self.primary), 'Overlapping registered worktrees')
        require(disjoint(self.storage, ROOT), 'Report storage must be outside the controller checkout')
        return {Path(row['worktree']): row for row in table}

    def git_location(self, root):
        inspect(root, 'dir')
        inspect(root / '.git', 'dir' if root == self.primary else 'file')
        require(Path(text(root, 'rev-parse', '--show-toplevel')) == root
                and Path(text(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')) == self.common,
                f'Not the exact project worktree: {root}')
        private = Path(text(root, 'rev-parse', '--absolute-git-dir'))
        inspect(private, 'dir')
        if root == self.primary:
            require(private == self.common, 'Invalid primary Git directory')
        else:
            require(private.parent == self.common / 'worktrees', 'Expected a private registered Git directory')
        return private

    def endpoint(self, root, table, approved):
        row = table.get(root, {})
        require(row.keys() == {'worktree', 'HEAD', 'branch'} and row['branch'] == approved['branch'],
                f'Wrong, locked, prunable or detached worktree: {root}')
        private = self.git_location(root)
        quiet_git(root, private, self.common)
        branch = text(root, 'symbolic-ref', 'HEAD')
        commit, tree = text(root, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines()
        require(branch == approved['branch'] and row['HEAD'] == commit, f'Git worktree identity changed: {root}')
        return private, [commit, tree]

    def target_state(self, table, expected):
        private, pair = self.endpoint(self.target, table, self.data['target'])
        require(pair in expected, 'Target commit or tree changed')
        require(self.data['target']['registration'] == self.target_identity(private), 'Target worktree allocation changed')
        files = tracked(self.target)
        self.protected(files)
        for name in files:
            inspect(self.target / name, 'file')
        return pair

    def target_identity(self, private):
        return registration(self.target, private, primary=private == self.common)

    def protected(self, paths):
        for file in paths:
            key = file.casefold()
            require(key not in ('.seap', '.seap/state') and not key.startswith('.seap/state/'),
                    f'Git tracks a protected state path: {file}')

    def source_state(self, table):
        private, pair = self.endpoint(self.source, table, self.data['source'])
        require(pair == self.landed and linked_registration(self.source, private) == self.alloc,
                'Source pair or worktree allocation changed')
        preserve_source_history(self.source, private)
        files = tracked(self.source)
        self.protected(files)
        local = {src.relative_to(self.source).as_posix() for src, _, _ in self.artifacts.values() if src}
        require(not files & local and filesystem_files(self.source, git_marker=True) == files | local,
                'Unknown ignored, untracked or missing source paths (including empty directories)')
        require_ignored(self.source, local, 'Approved source files must actually be ignored')
        observed = {}
        with registry(self.source_db, private=self.apply, required=True) as con:
            empty_claims(con, archive=True)
            for name, (src, _, approved) in self.artifacts.items():
                if src is not None:
                    observed[name] = snapshot(src)
                    require(approved is None or payload(observed[name]) == approved, f'Altered transcript: {name}')
        if self.journal.state is not None:
            require(observed == self.journal.state['source_files'], 'Source evidence changed since durable intent')
        return observed

    def evidence(self):
        cfg = self.config(self.source)
        snapshot_, _ = resolve(self.source, self.harness)
        require(snapshot_['providers']['verification'] == 'seap', 'SEAP verification provider is not available')
        size = len(self.plan['tasks'])
        require(size <= cfg['build']['max_batch_tasks'] and (size == 1 or cfg['features']['build_batching']),
                'Group does not satisfy candidate project policy')
        descriptors = {name: meta.split(' ', 1)[0] for meta, name in self.tree_entries()
                       if descriptor_name(name)}
        if 'ue' in self.plan:
            name = self.plan['ue']['descriptor']
            require(descriptors.get(name) in ('100644', '100755'), 'UE plan requires a tracked regular descriptor')
            require(read_descriptor(self.source, name)[1] == self.plan['ue'], 'UE descriptor differs from approved plan')
        else:
            require(not descriptors, 'Candidate requires explicit UE descriptor identity in the plan')
        # Validate the pin with the same distribution bound into the journal.
        toolkit = candidate.distribution(expected=self.journal.binding['controller_distribution'])
        pin = flow.pin(dict(plan=self.plan, toolkit=toolkit, settings=cfg, providers=snapshot_))
        require(pin == self.data['approved_pin'],
                'Verification pin does not match candidate, policy or controller distribution')
        status, message = flow.assess(self.plan, self.data['evidence'], expected=self.data['approved_pin'])
        require(status == 'PASS', f'Verification {status}: {message}')

    @staticmethod
    def config(root):
        for name in ('seap.toml', 'features.toml'):
            inspect(root / '.seap' / name, 'file')
        inspect(root / '.seap/providers.toml', 'file', missing=True)
        return settings(root / '.seap')

    @property
    def base(self):
        return [self.data['target'][k] for k in ('commit', 'tree')]

    @property
    def landed(self):
        return [self.plan['commit'], self.plan['tree']]

    def check_executable(self, check):
        exe = absolute(check['argv'][0])
        require(not exe.is_relative_to(self.source) and not exe.is_relative_to(self.storage),
                'Check executable cannot come from the retiring source or report storage')
        require(snapshot(exe)['sha256'] == check['sha256'], f'Check executable changed: {check["id"]}')

    def tree_entries(self):
        lines = text(self.target, 'ls-tree', '-r', '-z', self.landed[1]).split('\0')
        return [line.split('\t', 1) for line in lines if line]

    def destination_names(self):
        names = [dst.relative_to(self.primary).as_posix() for _, dst, _ in self.artifacts.values()]
        names.extend([self.stage.relative_to(self.primary).as_posix()] + [
            self.temp(name).relative_to(self.primary).as_posix() for name in self.artifacts])
        require_ignored(self.primary, names, 'Archive destinations must actually be ignored')
        # --no-index above checks the rules, not whether a file is tracked.
        paths = git(self.primary, 'ls-files', '-z')[1].split('\0')
        self.protected(filter(None, paths))

    def temp(self, name):
        return self.stage / (str(tuple(self.artifacts).index(name)) + '.part')

    def destinations(self):
        self.destination_names()
        inspect(self.state_dir, 'dir', missing=True)
        inspect(self.archive.parent, 'dir', missing=True)
        for suffix in ('-wal', '-shm', '-journal'):
            path = self.database.with_name(self.database.name + suffix)
            require(inspect(path, 'file', missing=True) is None, f'Unexpected archive sidecar: {path}')
        state = self.journal.state or {}
        dirs = state.get('dirs', {})
        for rel, key in dirs.items():
            directory = self.primary / rel
            if directory == self.stage and state.get('stage_cleanup') and metadata(directory) is None:
                continue
            require(identity(inspect(directory, 'dir')) == key, 'Archive directory was replaced')
        files = state.get('copies', {})
        for name, (_, dst, _) in self.artifacts.items():
            temp = self.temp(name)
            for parent in (dst.parent, temp.parent):
                inspect(parent, 'dir', missing=True)
            for path in (dst, temp):
                if path.parent.is_dir():
                    require(all(child.name == path.name for child in path.parent.iterdir()
                                if child.name.casefold() == path.name.casefold()), f'Archive path alias: {path}')
            info = metadata(dst)
            temp_info = metadata(temp)
            copy = files.get(name, {})
            ready = copy.get('digest')
            published = copy.get('published', False)
            if info is not None:
                require(ready and identity(info) == copy['identity'] and (published or temp_info is not None),
                        f'Unowned or occupied destination: {dst}')
            if temp_info is not None:
                require(copy and identity(temp_info) == copy['identity'], f'Unowned copy staging file: {temp}')
                require(stat.S_ISREG(temp_info.st_mode) and temp_info.st_nlink == (2 if info else 1),
                        f'Invalid staging file link count: {temp}')
                if ready:
                    require(payload(snapshot(temp, linked=True)) == ready, f'Staged archive bytes changed: {temp}')
            if info is not None:
                observed = snapshot(dst, linked=True)
                require(info.st_nlink == (2 if temp_info else 1) and payload(observed) == ready,
                        f'Archive copy changed: {dst}')
                if temp_info is None:
                    # After dropping the second name require the recorded final
                    # file version, not just a reusable inode number and bytes.
                    require(observed['version'] == copy.get('final_version'),
                            f'Unproved archive cleanup or replaced archive: {dst}')
            else:
                require(not published, f'Published destination disappeared: {dst}')
                require(not copy or temp_info is not None, f'Owned staging file disappeared: {temp}')
        if metadata(self.archive) is not None:
            require(self.archive.relative_to(self.primary).as_posix() in dirs, 'Archive directory is occupied')
            expected_files = {p.relative_to(self.archive).as_posix()
                              for name, (_, dst, _) in self.artifacts.items() for p in (dst, self.temp(name))
                              if p.is_relative_to(self.archive) and metadata(p) is not None}
            expected_dirs = {p.relative_to(self.archive).as_posix() for rel in dirs if
                             (p := self.primary / rel) != self.archive and p.is_relative_to(self.archive)
                             and metadata(p) is not None}
            actual_files, actual_dirs = set(), set()
            for base, folders, leaves in os.walk(self.archive, onerror=_raise):
                for name in folders:
                    path = Path(base) / name
                    inspect(path, 'dir')
                    actual_dirs.add(path.relative_to(self.archive).as_posix())
                actual_files.update((Path(base) / name).relative_to(self.archive).as_posix() for name in leaves)
            require(actual_files == expected_files and actual_dirs == expected_dirs, 'Unknown archive contents')

    def disk(self, observed, *, before_merge):
        floors = [self.config(root)['workspace']['min_free_gib'] for root in {self.primary, self.target, self.source}]
        floor = max(floors) * 1024**3 + self.data['disk']['reserved_bytes']
        by_device = {}
        for root, amount in [(self.storage, 32 * 1024**2),
                             (self.target, self.data['disk']['target_bytes'] if before_merge else 0),
                             (self.primary, sum(item['size'] for item in observed.values()) + 1024**2)]:
            dev = inspect(root, 'dir').st_dev
            probes, cost = by_device.setdefault(dev, ([], 0))
            probes.append(root)
            by_device[dev] = probes, cost + amount
        for probes, cost in by_device.values():
            require(min(shutil.disk_usage(root).free for root in probes) >= floor + cost,
                    'Disk floor would be crossed on a landing volume')

    def before_merge(self):
        git(self.target, 'merge-base', '--is-ancestor', self.base[0], self.landed[0])
        # Git handles ignored overwrite refusal too. Check file/directory and
        # case aliases before merge so even a partial checkout cannot replace
        # an ignored obstruction. Never inspect unrelated ignored contents.
        old = tracked(self.target)
        incoming = [name for _, name in self.tree_entries()]
        no_filters(self.target, incoming, tree=self.landed[1])
        expected_dirs = topology(old)
        folded = {name.casefold(): name for name in old | expected_dirs}
        changed = git(self.target, 'diff-tree', '-r', '--no-commit-id', '--no-renames', '--diff-filter=AMT',
                      '--name-only', '-z', self.base[0], self.landed[0])[1].split('\0')
        for name in filter(None, changed):
            parts = components(name)
            parent = self.target
            for i, part in enumerate(parts):
                rel = '/'.join(parts[:i + 1])
                matching = [child.name for child in parent.iterdir() if child.name.casefold() == part.casefold()]
                require(not matching or matching == [part], f'Target path alias: {rel}')
                path = parent / part
                info = metadata(path)
                if info is None:
                    break
                require(folded.get(rel.casefold()) == rel, f'Ignored target obstruction: {rel}')
                if i == len(parts) - 1:
                    # Do not allow file/dir transitions at populated paths;
                    # ignored children could otherwise be lost.
                    inspect(path, 'file')
                elif not stat.S_ISDIR(info.st_mode):
                    raise Refused(f'Target file/directory collision: {rel}')
                parent = path

    def blockers(self):
        self.reserved()
        other_blockers(self.common, self.target, self.wait_stores)

    def preflight(self, *, require_landed=False):
        self.blockers()
        table = self.registration_table()
        expected = [self.landed] if require_landed else [self.base]
        if not require_landed and self.journal.state is not None:
            expected.append(self.landed)
        pair = self.target_state(table, expected)
        source_files = self.source_state(table)
        self.evidence()
        self.destinations()
        self.disk(source_files, before_merge=pair == self.base)
        self.reserved()
        return pair, source_files

    def save(self, **updates):
        self.journal.save(dict(self.journal.state or {}, **updates))

    def create_dirs(self, parent):
        if parent == self.primary:
            return
        self.create_dirs(parent.parent)
        rel = parent.relative_to(self.primary).as_posix()
        dirs = self.journal.state['dirs']
        if rel in dirs:
            require(identity(inspect(parent, 'dir')) == dirs[rel], f'Archive directory replaced: {parent}')
        elif parent in (self.state_dir.parent, self.state_dir, self.archive.parent):
            if not inspect(parent, 'dir', missing=True):
                parent.mkdir(mode=0o700)
                sync_dir(parent.parent)
        else:
            parent.mkdir(mode=0o700)  # Exclusive: never adopt an existing operation directory.
            sync_dir(parent.parent)
            self.save(dirs=dict(dirs, **{rel: identity(inspect(parent, 'dir'))}))

    def manifest(self):
        manifest = dict(schema=1, approved_request=self.approval, owner=self.data['authority']['owner'],
                        worktree_id=self.alloc, source=self.data['source'], commit=self.landed[0], tree=self.landed[1],
                        files=[dict(source=src.relative_to(self.source).as_posix(),
                                    archive=dst.relative_to(self.primary).as_posix(),
                                    **payload(self.journal.state['source_files'][name]))
                               for name, (src, dst, _) in self.artifacts.items() if src is not None])
        return (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode('utf-8')

    def save_copy(self, name, **updates):
        copies = self.journal.state['copies']
        self.save(copies=dict(copies, **{name: dict(copies.get(name, {}), **updates)}))

    def publish(self, name, src, dst):
        self.reserved()
        copy = self.journal.state['copies'].get(name, {})
        if copy.get('published'):
            return
        self.create_dirs(self.stage)
        self.create_dirs(dst.parent)
        temp = self.temp(name)
        if not copy:
            with write_exclusive(temp) as stream:
                os.fsync(stream.fileno())
                sync_dir(self.stage)
                self.save_copy(name, identity=identity(os.fstat(stream.fileno())))
            copy = self.journal.state['copies'][name]
        if not copy.get('digest'):
            require(metadata(dst) is None, f'Occupied archive destination: {dst}')
            info = inspect(temp, 'file')
            require(identity(info) == copy['identity'], f'Staging file replaced: {temp}')
            with temp.open('r+b') as stream:
                require(same_handle(stream, info) and os.fstat(stream.fileno()).st_nlink == 1,
                        'Staging file replaced or aliased')
                stream.truncate(0)  # Only the proven private staging inode, never its final name.
                if src is None:
                    raw = self.manifest()
                    approved = dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                    stream.write(raw)
                else:
                    bound = self.journal.state['source_files'][name]
                    approved = payload(bound)
                    info = inspect(src, 'file')
                    key = version(info)
                    with src.open('rb') as source:
                        require(key == bound['version'] and same_handle(source, info),
                                f'Source copy input replaced: {src}')
                        shutil.copyfileobj(source, stream, length=1024**2)
                        require(same_handle(source, info) and version(src.lstat()) == key,
                                f'Source copy input changed: {src}')
                stream.flush()
                os.fsync(stream.fileno())
            observed = snapshot(temp)
            require(observed['identity'] == copy['identity'] and payload(observed) == approved,
                    f'Copied bytes do not match approved source: {name}')
            self.save_copy(name, digest=approved)
            copy = self.journal.state['copies'][name]
        # Pool the temporary and final names on the primary filesystem. An
        # exclusive hard link is publication, not a move or overwrite. A
        # crash before readback leaves an inode-backed ownership proof.
        self.destinations()
        if metadata(dst) is None:
            os.link(temp, dst, follow_symlinks=False)
        sync_dir(dst.parent)
        self.destinations()
        self.save_copy(name, published=True)

    def finish_archives(self):
        for name, (src, dst, _) in self.artifacts.items():
            if name == 'receipt':
                with registry(src, private=True, required=True) as con:
                    empty_claims(con, archive=True)
                    self.publish(name, src, dst)
            else:
                self.publish(name, src, dst)
        self.destinations()
        self.save(stage_cleanup=True)
        for name, (_, dst, _) in self.artifacts.items():
            self.destinations()
            path = self.temp(name)
            if metadata(path) is not None:
                info = metadata(dst)
                with dst.open('rb') as stream:
                    require(same_handle(stream, info), 'Archive file replaced before staging cleanup')
                    path.unlink()
                    sync_dir(self.stage)
                    final = snapshot(dst)
                    require(same_handle(stream, dst.lstat()) and final['identity'] == identity(info)
                            and payload(final) == self.journal.state['copies'][name]['digest'],
                            'Archive file replaced during staging cleanup')
                    self.save_copy(name, final_version=final['version'])
        if metadata(self.stage) is not None:
            sync_dir(self.stage)
            self.stage.rmdir()
            sync_dir(self.archive)
        self.destinations()

    def run_checks(self):
        for check in self.data['checks']:
            if check['id'] in self.journal.state['checks_passed']:
                continue
            self.preflight(require_landed=True)
            self.check_executable(check)
            self.save(check_started=check['id'], status='CHECKING', reason=None)
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
            result = subprocess.run(check['argv'], cwd=self.target, shell=False, env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=check['timeout_seconds'])
            if result.returncode:
                self.save(check_failed=dict(id=check['id'], exit_code=result.returncode), check_started=None)
            require(result.returncode == 0, f'Approved check {check["id"]} failed (exit {result.returncode})')
            self.preflight(require_landed=True)
            self.save(checks_passed=[*self.journal.state['checks_passed'], check['id']], check_started=None)

    def complete(self, table):
        require(self.source not in table and metadata(self.source) is None
                and metadata(absolute(self.journal.state['source_git_dir'])) is None,
                'Source registration or path remains; do not force')
        self.target_state(table, [self.landed])
        require(text(self.target, 'rev-parse', '--verify', self.data['source']['branch']) == self.landed[0],
                'Source branch was not preserved at the approved commit')
        self.destinations()
        require(all(self.journal.state['copies'].get(name, {}).get('published') for name in self.artifacts),
                'Archive publication was not recorded')
        require(self.journal.state['checks_passed'] == [c['id'] for c in self.data['checks']],
                'Completed check receipts are missing')
        self.blockers()
        if self.apply and self.journal.state['status'] != 'LANDED':
            self.save(status='LANDED', reason=None, source_removed=True)
        return self.result('LANDED' if self.apply else 'PREVIEW', 'Source already retired; archives verified')

    def result(self, status, reason):
        state = self.journal.state if self.journal and self.journal.state else {}
        return dict(status=status, reason=reason, report=self.report.as_posix(), worktree_id=self.alloc,
                    approved_request=self.approval, approved_pin=self.data['approved_pin'],
                    target=dict(self.data['target'], candidate_commit=self.landed[0], candidate_tree=self.landed[1]),
                    checks=[c['id'] for c in self.data['checks']], checks_passed=state.get('checks_passed', []),
                    destinations=[dst.as_posix() for _, dst, _ in self.artifacts.values()],
                    source=self.source.as_posix(), source_removed=state.get('source_removed', False),
                    merge_observed=state.get('merge_observed', False), retirement_started=state.get('retire', False))

    def run(self):
        self.registration_table()
        self.git_location(self.primary)
        binding = dict(approved_request=self.approval, primary_identity=self.data['primary_registration'],
                       harness=self.harness,
                       source=self.data['source'], target=self.data['target'], authority=self.data['authority'],
                       candidate=dict(commit=self.landed[0], tree=self.landed[1], approved_pin=self.data['approved_pin']))
        lock = self.storage / 'landing-reservation.json'
        require(len({lock, self.request, self.report, *self.wait_stores}) == 3 + len(self.wait_stores),
                'Request, reservation, report and wait stores must be distinct')
        expected = dict(approved_request=self.approval, **self.data['authority'])
        with reservation(lock, expected, self.apply) as self.reserved:
            observed = candidate.distribution()
            require(flow.valid_id(observed, 64), 'Cannot establish controller distribution provenance')
            binding['controller_distribution'] = observed
            # Reject incompatible journals before recovery or any BLOCKED journal update.
            self.journal = Journal(self.report, binding)
            try:
                return self.operation()
            except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
                if self.apply and self.journal.state is not None:
                    try:
                        self.reserved()
                        self.save(status='BLOCKED', reason=str(exc))
                    except (OSError, ValueError) as report_error:
                        return self.result('BLOCKED', f'{exc}; report update refused: {report_error}')
                return self.result('BLOCKED', str(exc))

    def operation(self):
        state = self.journal.state
        table = self.registration_table()
        if state and state['retire'] and self.source not in table and metadata(self.source) is None:
            return self.complete(table)
        require(not state or not state.get('source_removed'), 'Retired source path or registration was reused')
        pair, observed = self.preflight()
        if pair == self.landed:
            require(state.get('merge_started'), 'Matching target has no recorded merge attempt for this intent')
        if state and state.get('merge_started'):
            require(pair == self.landed, 'Prior merge did not leave the verified target pair; will not replay merge')
        require(not state or not state.get('check_started'),
                'Prior check result or child-process exit is uncertain; retain source for operator reconciliation')
        require(not state or not state.get('check_failed'), 'An approved post-landing check previously failed')
        for check in self.data['checks']:
            # Executables may be in the verified target (only available after ff).
            if not absolute(check['argv'][0]).is_relative_to(self.target) or pair == self.landed:
                self.check_executable(check)
        if pair == self.base:
            self.before_merge()
        if not self.apply:
            return self.result('PREVIEW', 'Read-only checks passed; no merge, checks, copy or retirement executed')
        if state is None:
            self.save(status='INTENT', reason=None, source_files=observed, checks_passed=[],
                      source_git_dir=self.git_location(self.source).as_posix(), checks=self.data['checks'],
                      verification=dict(status='PASS', approved_pin=self.data['approved_pin'],
                                        report_sha256=flow.pin(self.data['evidence'])),
                      copies={}, dirs={}, merge_observed=False, retire=False, source_removed=False)
        if pair == self.base:
            require(self.preflight()[0] == self.base, 'Target moved after durable intent')
            self.before_merge()
            self.target_state(self.registration_table(), [self.base])
            self.save(merge_started=True, status='MERGING')
            self.reserved()
            git(self.target, 'merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', self.landed[0])
        # Observe the *checkout*, not just merge's exit code. An interrupted
        # merge reaching this exact clean pair resumes here, without replay.
        self.preflight(require_landed=True)
        self.save(status='MERGED', merge_observed=True, reason=None)
        self.run_checks()
        self.preflight(require_landed=True)
        self.finish_archives()
        self.save(status='RETIRING', retire=True)
        self.preflight(require_landed=True)
        self.blockers()
        table = self.registration_table()
        self.target_state(table, [self.landed])
        self.source_state(table)
        self.reserved()
        git(self.target, 'worktree', 'remove', '--', str(self.source))
        return self.complete(self.registration_table())


def land(project, request, approved_request, *, harness=None, apply=False):
    """Run or preview the same approved intent; never allocate another checkout."""
    try:
        return Landing(project, request, approved_request, harness, apply).run()
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        return dict(status='BLOCKED', reason=str(exc))
