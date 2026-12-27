"""Local transaction coordinator for already verified installer inputs.

Adapters own source verification, selection and receipt semantics. They must
exclude secrets and stop external writers during apply/recovery. The lock
serializes cooperating engines, not editors or hostile filesystem mutations.
"""
import base64
import json
import os
import re
import stat
import tempfile
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from .update import Preview, Status, materialize, preview


class UpdateError(ValueError):
    """The update cannot proceed safely; leave live files and evidence alone."""


@dataclass(frozen=True)
class Plan:
    seal: str
    entries: Mapping[str, Preview]


@dataclass(frozen=True)
class Result:
    status: str
    session: str | None = None
    resolutions: Mapping[str, Path] | None = None


STATE = '.seap/state/update'
BASES = STATE + '/bases.json'
PENDING = STATE + '/pending.json'
JOURNAL = STATE + '/journal.json'
LOCK = STATE + '/lock'
_TOKEN = re.compile('[0-9a-f]{32}')
_MARKER = re.compile(rb'(?m)^[ \t]*(?:<{7,}|={7,}|>{7,}|\|{7,})(?:[ \t]|\r?$)')
_RESERVED = re.compile(r'(?i)(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?')


def _parts(name):
    if not isinstance(name, str):
        raise UpdateError('Expected a portable relative path')
    parts = name.split('/')
    if any(not re.fullmatch(r'[a-zA-Z0-9_. -]+', p) or p.endswith(('.', ' '))
           or p.startswith(' ') or _RESERVED.fullmatch(p) for p in parts):
        raise UpdateError(f'Unsafe relative path: {name!r}')
    return parts


def _paths(names):
    prefixes = {}
    leaves = set()
    for name in names:
        parts = _parts(name)
        for i in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:i])
            key = prefix.lower()
            if prefixes.setdefault(key, prefix) != prefix:
                raise UpdateError(f'Path alias: {name}')
        key = name.lower()
        if key in leaves:
            raise UpdateError(f'Duplicate path: {name}')
        leaves.add(key)
    if any('/'.join(key.split('/')[:i]) in leaves for key in leaves
           for i in range(1, len(key.split('/')))):
        raise UpdateError('A file and a directory overlap')


def _hash(data):
    return None if data is None else sha256(data).hexdigest()


def _pack(data):
    return None if data is None else [base64.b64encode(data).decode('ascii'), _hash(data)]


def _unpack(value):
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2 or not isinstance(value[0], str):
        raise UpdateError('Invalid stored bytes')
    try:
        data = base64.b64decode(value[0], validate=True)
    except ValueError as exc:
        raise UpdateError('Invalid stored bytes') from exc
    if _pack(data) != value:
        raise UpdateError('Stored bytes failed their checksum')
    return data


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode('ascii') + b'\n'


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise UpdateError('Duplicate state key')
        result[key] = value
    return result


def _decode(data, keys):
    try:
        value = json.loads(data, object_pairs_hook=_unique)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise UpdateError('Invalid update state') from exc
    if (not isinstance(value, dict) or set(value) != set(keys.split()) | {'checksum'}
            or type(value['v']) is not int or value['v'] != 1):
        raise UpdateError('Unsupported update state schema')
    checksum = value.pop('checksum')
    if checksum != _hash(_json(value)):
        raise UpdateError('Update state failed its checksum')
    return value


def _plain(path, *, directory):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    right_type = stat.S_ISDIR if directory else stat.S_ISREG
    if (not right_type(info.st_mode) or (not directory and info.st_nlink != 1)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (directory and os.path.ismount(path))):
        raise UpdateError(f'Unsafe filesystem entry: {path}')
    return info


def _id(info):
    return None if info is None else [info.st_dev, info.st_ino]


def _file_id(value):
    return (isinstance(value, list) and len(value) == 2
            and all(type(part) is int and part >= 0 for part in value) and value[1] != 0)


def _version(value, *, present=False):
    if not present and value == [None, None, None]:
        return True
    return (isinstance(value, list) and len(value) == 3 and _file_id(value[0])
            and isinstance(value[1], str) and re.fullmatch('[0-9a-f]{64}', value[1])
            and type(value[2]) is int and 0 <= value[2] <= 0o7777)


class UpdateSession:
    """One installation root and stable adapter selection per state directory.

    `incoming` maps allowlisted paths to verified UTF-8 bytes or None (removed).
    Omitted allowlisted paths are observed for drift but not updated. `revision`
    identifies the verified distribution. `legacy=(exact_receipt, old_sources)`
    is optional migration evidence supplied by the adapter, never inferred from
    local bytes or removal ownership. An explicit None there proves prior
    absence. `delete_owned` maps paths to exact SHA-256 of removable bytes;
    nothing in the base ledger grants removal or changes adapter ownership.
    `initial` authorizes creation at explicitly selected absent paths only
    when no receipt exists. `refresh` enables an explicit receipt-only update
    (including migration) even when no tracked text changes.
    """

    def __init__(self, root, selection, revision, incoming, *, allowlist, receipt,
                 legacy=None, delete_owned=None, initial=(), refresh=False, state_dir=STATE):
        root = Path(root)
        if not root.is_absolute() or '..' in root.parts or root == root.parent:
            raise UpdateError('Use an absolute, non-root target directory')
        self.root = root
        self.selection = selection
        self.revision = revision
        if any(not isinstance(s, str) or not s for s in (selection, revision)):
            raise UpdateError('Selection and revision are required')
        allowed = tuple(allowlist)
        _parts(state_dir)
        self.state_dir = state_dir
        _paths((*allowed, receipt, state_dir + '/reserved'))
        if any(name.lower().startswith(prefix.lower() + '/') for name in (*allowed, receipt)
               for prefix in {STATE, state_dir}):
            raise UpdateError('Reserved update state path')
        self.allowed = frozenset(allowed)
        self.receipt = receipt
        self.incoming = self._sources(incoming)
        self.initial = frozenset(initial)
        if not self.initial <= self.incoming.keys() or any(self.incoming[n] is None for n in self.initial):
            raise UpdateError('Invalid initial creation paths')
        self.refresh = refresh
        self.owned = dict(delete_owned or {})
        if not self.owned.keys() <= self.allowed or any(
                not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value)
                for value in self.owned.values()):
            raise UpdateError('Invalid removal evidence')
        self.legacy = None
        if legacy is not None:
            old_receipt, old_sources = legacy
            if not isinstance(old_receipt, bytes):
                raise UpdateError('Migration requires a verified previous receipt')
            self.legacy = (old_receipt, self._sources(old_sources))
        self.target = self._target()

    def _target(self):
        for part in reversed(self.root.parents):
            if part != part.parent and _plain(part, directory=True) is None:
                raise UpdateError('Missing target ancestor')
        identity = _id(_plain(self.root, directory=True))
        if not _file_id(identity) or str(self.root.resolve(strict=True)) != str(self.root):
            raise UpdateError('Missing or aliased target root')
        return [str(self.root), identity]

    def _sources(self, files):
        files = dict(files)
        if not files.keys() <= self.allowed:
            raise UpdateError('Source path outside allowlist')
        for data in files.values():
            if data is not None and (not isinstance(data, bytes)
                                     or preview(None, None, data).status == Status.UNSUPPORTED_TEXT):
                raise UpdateError('Sources must be UTF-8 text without NUL')
        return files

    def _locate(self, name, *, directory=False):
        if self._target() != self.target:
            raise UpdateError('Target drift')
        parts = _parts(self._physical(name))
        path = self.root
        parents = []
        for i, part in enumerate(parts):
            if os.name != 'nt' and any(p.name != part and p.name.casefold() == part.casefold()
                                       for p in path.iterdir()):
                raise UpdateError(f'Aliased path: {name}')
            path /= part
            info = _plain(path, directory=directory or i < len(parts) - 1)
            if info is None:
                return path.joinpath(*parts[i + 1:]), None, parents
            if path.resolve(strict=True).name != part or info.st_dev != self.target[1][0]:
                raise UpdateError(f'Aliased path or filesystem boundary: {name}')
            if i < len(parts) - 1:
                parents.append(_id(info))
        return path, info, parents

    def _physical(self, name):
        # Journal rows use stable logical names for engine-owned metadata.
        if name == STATE or name.startswith(STATE + '/'):
            return self.state_dir + name[len(STATE):]
        return name

    def _read(self, name):
        path, info, parents = self._locate(name)
        if info is None:
            return None, [parents, None, None, None]
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if _id(opened) != _id(info) or opened.st_nlink != 1:
                raise UpdateError(f'File drift: {name}')
            data = stream.read()
        _, after, current_parents = self._locate(name)
        if (parents != current_parents or _id(after) != _id(info)
                or (after.st_mtime_ns, after.st_size, after.st_mode)
                != (info.st_mtime_ns, info.st_size, info.st_mode)):
            raise UpdateError(f'File drift: {name}')
        return data, [parents, _id(info), _hash(data), stat.S_IMODE(info.st_mode)]

    def _data(self, name):
        return self._read(name)[0]

    def _mkdir(self, name):
        parts = _parts(name)
        for i in range(1, len(parts) + 1):
            path, info, _ = self._locate('/'.join(parts[:i]), directory=True)
            if info is None:
                try:
                    path.mkdir(mode=0o700)
                except FileExistsError:
                    pass
                self._locate('/'.join(parts[:i]), directory=True)

    @contextmanager
    def _lock(self):
        self._mkdir(self.state_dir)
        path, info, _ = self._locate(LOCK)
        flags = os.O_RDWR | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        if info is None:
            try:
                fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                path, info, _ = self._locate(LOCK)
                if info is None:
                    raise UpdateError('Lock disappeared') from None
                fd = os.open(path, flags)
        else:
            fd = os.open(path, flags)
        with os.fdopen(fd, 'r+b') as lock:
            _, live, _ = self._locate(LOCK)
            if _id(live) != _id(os.fstat(fd)):
                raise UpdateError('Lock drift')
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise UpdateError('Another update is active') from exc
            yield

    def _bound(self, value):
        if value['target'] != self.target or value['selection'] != self.selection:
            raise UpdateError('State belongs to another target or selection')
        return value

    def _ledger(self, raw, old_receipt):
        if raw is None:
            return {}
        value = self._bound(_decode(raw, 'v target selection receipt receipt_hash bases'))
        if (value['receipt'] != self.receipt or value['receipt_hash'] != _hash(old_receipt)
                or old_receipt is None or not isinstance(value['bases'], dict)):
            raise UpdateError('Base state does not match the receipt')
        return self._sources({name: _unpack(item) for name, item in value['bases'].items()})

    def inputs(self):
        """Read only the adapter allowlist and receipt through the path checks."""
        return {name: self._data(name) for name in sorted(self.allowed | {self.receipt})}

    def interrupted(self):
        return self._locate(JOURNAL)[1] is not None

    @contextmanager
    def exclusive(self):
        """Serialize other adapter mutations, such as removal, with this engine."""
        with self._lock():
            if self.interrupted() or self._read_pending() is not None:
                raise UpdateError('Finish or recover the pending update first')
            yield

    def forget_bases(self):
        """Retire a validated ledger during uninstall, under exclusive()."""
        raw = self._data(BASES)
        if raw is not None:
            self._ledger(raw, self._data(self.receipt))
            self._locate(BASES)[0].unlink()

    def verify_bases(self, *, required=False):
        """Validate the current ledger against the installation receipt."""
        raw = self._data(BASES)
        if raw is None and required:
            raise UpdateError('Missing upstream base ledger; restore it with the matching receipt')
        self._ledger(raw, self._data(self.receipt))

    def _snapshot(self):
        if self._data(JOURNAL) is not None:
            raise UpdateError('Interrupted update: recover first')
        reads = {name: self._read(name) for name in sorted(self.allowed | {self.receipt, BASES})}
        receipt = reads[self.receipt][0]
        bases = self._ledger(reads[BASES][0], receipt)
        if self.initial:
            if receipt is not None or any(reads[name][0] is not None for name in self.initial):
                raise UpdateError('Initial creation drift or existing receipt')
            bases.update(dict.fromkeys(self.initial))
        if self.legacy is not None and self.legacy[0] == receipt:
            for name, data in self.legacy[1].items():
                bases.setdefault(name, data)
        entries = {}
        for name, incoming in self.incoming.items():
            local = reads[name][0]
            entry = preview(bases.get(name), local, incoming)
            if name in bases and bases[name] is None and local is None and incoming is not None:
                entry = Preview(Status.FAST_FORWARD, incoming, entry.diff)
            if incoming is None and local is not None and self.owned.get(name) != _hash(local):
                if entry.status != Status.UNSUPPORTED_TEXT:
                    entry = Preview(Status.KEEP_LOCAL, local, entry.diff)
            entries[name] = entry
        # Bind logical bytes/presence and parents. Rollback can restore exact
        # bytes into a new inode; only individual writes bind the file inode.
        seal = _hash(_json([self.target, self.selection, self.revision, self.receipt,
                           self.refresh, sorted(self.initial),
                           {name: (None if data is None and (name == BASES or self.initial or self.refresh and receipt is None)
                                   else [snap[0], *snap[2:]])
                            for name, (data, snap) in reads.items()},
                           {name: _hash(data) for name, data in bases.items()},
                           {name: _hash(data) for name, data in self.incoming.items()}, self.owned]))
        return Plan(seal, MappingProxyType(entries)), reads, bases

    def preview(self, *, expected_inputs=None):
        """Inspect changes without creating locks, state, files or Git scratch."""
        self._read_pending()
        self._locate(LOCK)
        plan, reads, _ = self._snapshot()
        if expected_inputs is not None and expected_inputs != {
                name: data for name, (data, _) in reads.items() if name != BASES}:
            raise UpdateError('Preview inputs changed; inspect again')
        return plan

    def _inspect(self, seal):
        plan, reads, bases = self._snapshot()
        if plan.seal != seal:
            raise UpdateError('Preview drift: inspect again')
        return plan, reads, bases

    def _materialize(self, plan, reads, bases):
        files = {name: reads[name][0] for name in sorted(self.allowed)}
        conflicts = {}
        accepted = self._ledger(reads[BASES][0], reads[self.receipt][0])
        for name, entry in plan.entries.items():
            if entry.status == Status.UNSUPPORTED_TEXT:
                raise UpdateError(f'Unsupported local text: {name}')
            data = entry.content
            if entry.status == Status.NEEDS_MERGE:
                result = materialize(bases[name], files[name], self.incoming[name])
                if result.status == Status.NEEDS_MERGE:
                    # A text resolution may keep/edit the file, never delete it.
                    local = files[name]
                    conflicts[name] = (b'<<<<<<< LOCAL\n' + local + (b'' if local.endswith(b'\n') else b'\n')
                                       + b'=======\n>>>>>>> INCOMING (removed)\n')
                elif result.status == Status.CONFLICT:
                    conflicts[name] = result.conflict
                else:
                    data = result.content
            if name not in conflicts:
                files[name] = data
            # A retained file is not an accepted upstream deletion.
            if name in bases and (self.incoming[name] is not None or (name not in conflicts and data is None)):
                accepted[name] = self.incoming[name]
        return files, conflicts, accepted

    def _make_record(self, **fields):
        record = dict(v=1, target=self.target, selection=self.selection, **fields)
        return _json(dict(record, checksum=_hash(_json(record))))

    def _read_pending(self):
        raw = self._data(PENDING)
        if raw is None:
            return None
        value = self._bound(_decode(raw, 'v target selection receipt id folder seal names'))
        if (not isinstance(value['id'], str) or not _TOKEN.fullmatch(value['id'])
                or value['receipt'] != self.receipt or not _file_id(value['folder'])
                or not isinstance(value['seal'], str) or not re.fullmatch('[0-9a-f]{64}', value['seal'])
                or not isinstance(value['names'], list) or not value['names']
                or any(not isinstance(n, str) or n not in self.allowed for n in value['names'])
                or value['names'] != sorted(set(value['names']))):
            raise UpdateError('Invalid pending session')
        return value

    def _result_names(self, pending):
        return {name: f"{STATE}/{pending['id']}/{i}.result" for i, name in enumerate(pending['names'])}

    def pending(self):
        """Look up editable conflict paths after a restart, without writing."""
        if self._data(JOURNAL) is not None:
            raise UpdateError('Interrupted update: recover first')
        pending = self._read_pending()
        if pending is None:
            return None
        state, paths, _ = self._own(pending['id'])
        return self._conflict_result(state['id'], paths)

    def _publish(self, name, data):
        path, info, _ = self._locate(name)
        if info is not None:
            raise UpdateError(f'Unexpected existing state: {name}')
        temp = self._stage(path.parent, data)
        try:
            if self._locate(name)[1] is not None:
                raise UpdateError(f'Unexpected existing state: {name}')
            os.rename(temp, path) if os.name == 'nt' else os.replace(temp, path)
            self._sync(path.parent)
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def _sync(directory):
        if os.name != 'nt':
            fd = os.open(directory, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    @staticmethod
    def _stage(directory, data, mode=None):
        fd, name = tempfile.mkstemp(prefix='.write-', dir=directory)
        path = Path(name)
        try:
            with os.fdopen(fd, 'wb') as out:
                if mode is not None:
                    os.chmod(path, mode)
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        except BaseException:
            path.unlink()
            raise
        return path

    def _conflict(self, seal, conflicts):
        token = uuid.uuid4().hex
        names = sorted(conflicts)
        folder = self.root / self.state_dir / token
        folder.mkdir(mode=0o700)
        paths = self._result_names({'id': token, 'names': names})
        for name, path in paths.items():
            self._publish(path, conflicts[name])
        self._publish(PENDING, self._make_record(id=token, receipt=self.receipt,
                                                folder=_id(folder.lstat()), seal=seal, names=names))
        return self._conflict_result(token, paths)

    def _conflict_result(self, token, paths):
        return Result('conflict', token, MappingProxyType({n: self.root / self._physical(p) for n, p in paths.items()}))

    def _own(self, token):
        pending = self._read_pending()
        if pending is None or pending['id'] != token:
            raise UpdateError('Not this pending session')
        paths = self._result_names(pending)
        folder, info, _ = self._locate(f'{STATE}/{token}', directory=True)
        if _id(info) != pending['folder'] or {p.name for p in folder.iterdir()} - {Path(p).name for p in paths.values()}:
            raise UpdateError('Unexpected pending session files')
        for path in paths.values():
            self._locate(path)
        return pending, paths, folder

    def _close(self, token):
        _, paths, folder = self._own(token)
        # Retire the session before housekeeping: a crash cannot make an
        # already applied session actionable again.
        self._locate(PENDING)[0].unlink()
        self._sync(self.root / self.state_dir)
        try:
            for path in paths.values():
                self._locate(path)[0].unlink(missing_ok=True)
            folder.rmdir()
        except OSError:
            pass  # token retired; never sweep unrelated paths

    def abort(self, token):
        """Discard only the named conflict session, never live files."""
        if self._read_pending() is None:
            raise UpdateError('No pending session')
        with self._lock():
            if self._data(JOURNAL) is not None:
                raise UpdateError('Interrupted update: recover first')
            self._close(token)

    def apply(self, plan, prepare_receipt):
        """Recheck a preview, then apply or return editable conflict paths.

        `prepare_receipt(candidate)` is a read-only adapter callback. It
        validates the complete allowlisted final view (None means absent) and
        returns the exact next receipt bytes, or raises to veto the update.
        The callback must not perform delivery, cleanup or host actions.
        """
        if self._read_pending() is not None:
            raise UpdateError('Continue or abort the pending session')
        self._locate(LOCK)
        checked, reads, bases = self._inspect(plan.seal)
        # A provable no-op neither creates a lock nor calls adapter code.
        if not self.refresh and all(entry.status in (Status.NO_OP, Status.KEEP_LOCAL) for entry in checked.entries.values()):
            _, _, accepted = self._materialize(checked, reads, bases)
            if accepted == self._ledger(reads[BASES][0], reads[self.receipt][0]):
                return Result('noop')
        with self._lock():
            if self._read_pending() is not None:
                raise UpdateError('Continue or abort the pending session')
            checked, reads, bases = self._inspect(plan.seal)
            files, conflicts, accepted = self._materialize(checked, reads, bases)
            if conflicts:
                self._inspect(plan.seal)
                return self._conflict(plan.seal, conflicts)
            return self._finish(plan.seal, reads, files, accepted, prepare_receipt)

    def continue_update(self, token, prepare_receipt):
        """Validate edited conflict results and apply the original plan."""
        if self._read_pending() is None:
            raise UpdateError('No pending session')
        with self._lock():
            pending, paths, _ = self._own(token)
            seal = pending['seal']
            plan, reads, bases = self._inspect(seal)
            files, conflicts, accepted = self._materialize(plan, reads, bases)
            if paths.keys() != conflicts.keys():
                raise UpdateError('Pending conflict set changed')
            edits = {name: self._read(path) for name, path in paths.items()}
            for name, (data, _) in edits.items():
                if (data is None or _MARKER.search(data)
                        or preview(None, None, data).status == Status.UNSUPPORTED_TEXT):
                    raise UpdateError(f'Unresolved or invalid text: {name}')
                files[name] = data

            def recheck():
                if self._own(token)[0] != pending or any(self._read(paths[n]) != edit for n, edit in edits.items()):
                    raise UpdateError('Resolution drift')

            return self._finish(seal, reads, files, accepted, prepare_receipt, recheck, token)

    def _finish(self, seal, reads, files, accepted, prepare_receipt, recheck=lambda: None, token=None):
        changed = {n: b for n, b in files.items() if b != reads[n][0]}
        old_receipt = reads[self.receipt][0]
        old_ledger = reads[BASES][0]
        if not self.refresh and token is None and not changed and accepted == self._ledger(old_ledger, old_receipt):
            return Result('noop')
        receipt = prepare_receipt(MappingProxyType(files))
        if not isinstance(receipt, bytes):
            raise UpdateError('Adapter must return receipt bytes')
        self._inspect(seal)
        recheck()
        if accepted or old_ledger is not None or self.refresh:
            ledger = self._make_record(receipt=self.receipt, receipt_hash=_hash(receipt),
                                       bases={n: _pack(b) for n, b in accepted.items()})
            if ledger != old_ledger:
                changed[BASES] = ledger
        if not changed and receipt == old_receipt:
            if token is not None:
                self._close(token)
            return Result('noop')
        # Even identical receipt bytes need a new inode as the commit point.
        changed[self.receipt] = receipt
        if old_receipt is None and self.refresh:
            # Initial provisioning is explicit, never an update repair. Empty
            # parent directories can remain after an interrupted first install.
            for name in sorted(self.initial):
                if '/' in name:
                    self._mkdir(name.rsplit('/', 1)[0])
            for name in changed:
                if reads[name][0] is None:
                    current = self._read(name)
                    if current[0] is not None:
                        raise UpdateError(f'Initial creation drift: {name}')
                    reads[name] = current
        self._commit(reads, changed, token)
        return Result('applied')

    def _commit(self, reads, changed, pending_id):
        token = uuid.uuid4().hex
        folder = self.root / self.state_dir / token
        # Only existing live directories are supported; no unjournaled live
        # mkdir. Fresh-install directory creation stays with the adapter.
        for name in changed:
            path, _, parents = self._locate(name)
            if len(parents) != len(_parts(self._physical(name))) - 1:
                raise UpdateError(f'Missing destination directory: {path.parent}')
        folder.mkdir(mode=0o700)
        rows = []
        for i, (name, after) in enumerate(changed.items()):
            before, snap = reads[name]
            new = self._save_stage(folder, f'{i}.new', after, snap[3])
            old = self._save_stage(folder, f'{i}.old', before, snap[3]) if new else None
            rows.append([name, snap, new, old])
        self._sync(folder)
        self._publish(JOURNAL, self._make_record(id=token, receipt=self.receipt, rows=rows, pending=pending_id))
        try:
            for i, (name, snap, _, _) in enumerate(rows):
                if self._read(name)[1] != snap:
                    raise UpdateError(f'Write drift: {name}')
                self._install(folder, i, name, changed[name])
            self._recover()
        except Exception:
            if self._recover().status == 'applied':
                return
            raise

    def _save_stage(self, folder, name, data, mode):
        if data is None:
            return None
        staged = folder / name
        self._stage(folder, data, mode).rename(staged)
        info = staged.lstat()
        if not _file_id(_id(info)):
            raise UpdateError('Cannot identify staged file')
        return [_id(info), _hash(data), stat.S_IMODE(info.st_mode)]

    def _install(self, folder, i, name, data):
        path = self._locate(name)[0]
        if data is None:
            path.replace(folder / f'{i}.removed')
        else:
            (folder / f'{i}.new').replace(path)
        self._sync(path.parent)
        self._sync(folder)

    def _retire(self, folder, expected):
        self._locate(JOURNAL)[0].unlink()
        self._sync(self.root / self.state_dir)
        # The journal is already retired. Failure to clean known stage files
        # must not misreport the transaction as failed or touch unknown files.
        try:
            for name in expected:
                (folder / name).unlink(missing_ok=True)
            folder.rmdir()
        except OSError:
            pass

    def recover(self):
        """Recover an interrupted write before preview; refuse unknown drift."""
        if self._data(JOURNAL) is None:
            return Result('noop')
        with self._lock():
            return self._recover()

    def _recover(self):
        raw = self._data(JOURNAL)
        if raw is None:
            return Result('noop')
        state = self._bound(_decode(raw, 'v target selection id receipt rows pending'))
        token, rows, pending_id = state['id'], state['rows'], state['pending']
        if (not isinstance(token, str) or not _TOKEN.fullmatch(token) or state['receipt'] != self.receipt
                or (pending_id is not None and (not isinstance(pending_id, str)
                                                or not _TOKEN.fullmatch(pending_id) or pending_id == token))
                or not isinstance(rows, list) or not rows):
            raise UpdateError('Invalid transaction journal')
        folder, info, _ = self._locate(f'{STATE}/{token}', directory=True)
        if info is None:
            raise UpdateError('Missing transaction backups')
        statuses = []
        seen = set()
        expected = set()
        committed = False

        def stage(name, reference):
            expected.add(name)
            observed = self._read(f'{STATE}/{token}/{name}')[1][1:]
            if observed[0] is None:
                return False
            if observed != reference:
                raise UpdateError('Transaction backup drift')
            return True

        for i, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != 4:
                raise UpdateError('Invalid transaction journal row')
            name, before, new, old = row
            if (not isinstance(name, str) or name in seen or name not in self.allowed | {BASES, self.receipt}
                    or ((name == self.receipt) != (i == len(rows) - 1))
                    or not isinstance(before, list) or len(before) != 4
                    or not isinstance(before[0], list) or len(before[0]) != len(_parts(self._physical(name))) - 1
                    or not all(_file_id(item) for item in before[0])
                    or not _version(before[1:]) or (new is not None and not _version(new, present=True))
                    or (new is None and (before[1] is None or name in {BASES, self.receipt}))
                    or (old is not None and not _version(old, present=True))
                    or (old is not None) != (before[1] is not None and new is not None)
                    or (old is not None and old[1:] != before[2:])
                    or (new is not None and new[1] == before[2] and name != self.receipt)):
                raise UpdateError('Invalid transaction journal row')
            seen.add(name)
            _, live = self._read(name)
            if live[0] != before[0]:
                raise UpdateError(f'Recovery parent drift: {name}; backups retained')
            new_staged = stage(f'{i}.new', new) if new else False
            backup_name = f'{i}.old' if new else f'{i}.removed'
            backup_staged = stage(backup_name, old if new else before[1:]) if old or not new else False
            if live == before and (backup_staged == bool(old)):
                status = 'before'
            elif live[1:] == (new or [None, None, None]) and not new_staged and backup_staged == (before[1] is not None):
                status = 'after'
            elif old is not None and live[1:] == old and not backup_staged and not new_staged:
                status = 'restored'
            else:
                raise UpdateError(f'Recovery drift: {name}; backups retained')
            committed |= name == self.receipt and status == 'after'
            statuses.append((status, name, live, backup_name if backup_staged else None))
        if {entry.name for entry in folder.iterdir()} - expected:
            raise UpdateError('Unexpected transaction files')
        if committed and any(s[0] != 'after' for s in statuses):
            raise UpdateError('Incomplete committed update; backups retained')
        pending = self._read_pending()
        if ((pending is not None and pending['id'] != pending_id)
                or (pending is None and pending_id is not None and not committed)):
            raise UpdateError('Pending session drift; backups retained')
        if committed and pending is not None:
            self._close(pending_id)
        if not committed:
            for status, name, live, backup_name in reversed(statuses):
                if status != 'after':
                    continue
                path = self._locate(name)[0]
                if self._read(name)[1] != live:
                    raise UpdateError(f'Rollback drift: {name}; backups retained')
                if backup_name is None:
                    path.unlink()
                else:
                    (folder / backup_name).replace(path)
                self._sync(path.parent)
                self._sync(folder)
        self._retire(folder, expected)
        return Result('applied' if committed else 'rolled_back')
