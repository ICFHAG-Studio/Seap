"""Strict plan and evidence primitives for the interactive runner."""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import stat
import time


class Refused(ValueError):
    """A prerequisite or observation did not match the approved contract."""


@dataclass(frozen=True)
class Dialog:
    title: str
    message: str
    button: str
    button_id: int


@dataclass(frozen=True)
class Target:
    pid: int
    thread: int
    hwnd: int
    button: int
    owner: int
    focus: int
    message: int


@dataclass(frozen=True)
class Plan:
    argv: tuple[str, ...]
    exe_sha256: str
    cwd: Path
    run_dir: Path
    desktop: str
    timeout: float
    dialog: Dialog
    result: int
    save: Path
    digest: str

    def command(self):
        user = self.run_dir / 'UserDir'
        log = self.run_dir / 'project.log'
        replacements = {'-UserDir={user_dir}': f'-UserDir={user}', '-abslog={log}': f'-abslog={log}'}
        return [replacements.get(arg, arg) for arg in self.argv]


class Clock:
    def __init__(self, timeout):
        self.end = time.monotonic() + timeout

    def remaining(self):
        left = self.end - time.monotonic()
        if left <= 0:
            raise Refused('scenario deadline exceeded')
        return left

    def pause(self):
        time.sleep(min(0.025, self.remaining()))


def is_digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def checked_path(path, *, directory=False, absent=False):
    """Refuse redirection on any component, including Windows junctions."""
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            if absent and part == path:
                return
            raise Refused(f'missing path: {part}') from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise Refused(f'redirected path: {part}')
        if part == path and absent:
            raise Refused(f'path must not exist: {path}')
        if directory or part != path:
            if not stat.S_ISDIR(info.st_mode):
                raise Refused(f'expected directory: {part}')
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Refused(f'expected single-link regular file: {part}')


def hash_file(path, clock):
    checked_path(path)
    digest = sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            clock.remaining()
            digest.update(chunk)
    clock.remaining()
    return digest.hexdigest()


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Refused(f'duplicate plan key: {key}')
        result[key] = value
    return result


def _keys(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise Refused(f'expected exactly these keys: {keys}')


def _text(value, maximum=4096):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or any(ord(char) < 32 or 0xd800 <= ord(char) <= 0xdfff for char in value)):
        raise Refused('expected nonempty bounded text without control characters')
    return value


def _absolute(value):
    path = Path(_text(value))
    if not path.is_absolute() or '..' in path.parts or (path.drive and len(path.drive) != 2):
        raise Refused(f'expected absolute local path without traversal: {value}')
    if any(not _safe_component(part) for part in path.parts[1:]):
        raise Refused(f'unsafe path component: {value}')
    return path


def _safe_component(part):
    # Reject Win32 aliases, ADS and device names even in a POSIX preview.
    device = part.split('.', 1)[0].rstrip(' ').upper()
    return (part not in ('.', '..') and not part.endswith((' ', '.'))
            and not any(char in part for char in '<>:"|?*\\/')
            and device not in ('CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$')
            and not re.fullmatch(r'(?:COM|LPT)[1-9¹²³]', device))


def parse(raw):
    if len(raw) > 65536:
        raise Refused('plan exceeds 64 KiB')
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs)
    _keys(data, 'schema argv exe_sha256 cwd run_dir desktop timeout_seconds dialog result save')
    if type(data['schema']) is not int or data['schema'] != 1:
        raise Refused('unsupported plan schema')
    args = data['argv']
    if not isinstance(args, list) or not 3 <= len(args) <= 128:
        raise Refused('argv must be a nonempty argument vector with isolation switches')
    for arg in args:
        _text(arg)
    exe = _absolute(args[0])
    if exe.suffix.lower() in ('.bat', '.cmd', '.com', '.ps1'):
        raise Refused('launch an executable directly, not a shell script')
    args[0] = str(exe)
    for flag, placeholder in (('userdir', '-UserDir={user_dir}'), ('abslog', '-abslog={log}')):
        candidates = [arg for arg in args[1:] if re.match(rf'^[-/]+{flag}(?:[=:\s]|$)', arg, re.I)]
        if candidates != [placeholder]:
            raise Refused(f'require exactly one {placeholder} argument')
    if any('"' in arg or ('{' in arg or '}' in arg) and arg not in
           ('-UserDir={user_dir}', '-abslog={log}') for arg in args[1:]):
        raise Refused('argv must use literal arguments, without embedded quotes or other templates')
    if not is_digest(data['exe_sha256']):
        raise Refused('exe_sha256 must be a lowercase SHA-256 digest')
    desktop = _text(data['desktop'], 64)
    if not re.fullmatch(r'[A-Za-z0-9_-]+', desktop) or desktop.casefold() in ('default', 'winlogon', 'disconnect', 'screen-saver'):
        raise Refused('require a named isolated desktop, not a system desktop')
    timeout = data['timeout_seconds']
    if type(timeout) not in (int, float) or not 0.1 <= timeout <= 600 or not math.isfinite(timeout):
        raise Refused('timeout_seconds must be between 0.1 and 600')
    dialog = data['dialog']
    _keys(dialog, 'title message button button_id')
    for field in ('title', 'message', 'button'):
        _text(dialog[field], 1024)
    for value in (dialog['button_id'], data['result']):
        if type(value) is not int or not 1 <= value <= 32767:
            raise Refused('button_id and result must be positive integers at most 32767')
    save = _text(data['save'])
    if any(not part or not _safe_component(part) for part in save.split('/')):
        raise Refused('save must be a safe relative path inside UserDir')
    return Plan(tuple(args), data['exe_sha256'], _absolute(data['cwd']), _absolute(data['run_dir']),
                desktop, timeout, Dialog(**dialog), data['result'], Path(save), sha256(raw).hexdigest())
