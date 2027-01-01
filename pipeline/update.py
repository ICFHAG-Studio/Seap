"""Plan and materialize text updates without accessing the destination."""
import difflib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Status(StrEnum):
    NO_OP = 'NO_OP'
    KEEP_LOCAL = 'KEEP_LOCAL'
    FAST_FORWARD = 'FAST_FORWARD'
    NEEDS_MERGE = 'NEEDS_MERGE'
    UNSUPPORTED_TEXT = 'UNSUPPORTED_TEXT'
    MERGED = 'MERGED'
    CONFLICT = 'CONFLICT'


@dataclass(frozen=True)
class Preview:
    status: Status
    content: bytes | None
    diff: str


@dataclass(frozen=True)
class Materialized:
    status: Status
    content: bytes | None
    conflict: bytes | None = None


class MergeError(RuntimeError):
    """Git could not produce a clean merge or a conflict document."""


def _text(data: bytes | None) -> str | None:
    if data is None:
        return None
    if b'\0' in data:
        raise ValueError('NUL in text')
    return data.decode('utf-8').replace('\r\n', '\n')


def _lines(text: str | None) -> list[str]:
    if text is None:
        return []
    *complete, tail = text.split('\n')
    return [line + '\n' for line in complete] + ([tail] if tail else [])


def _diff(local: str | None, incoming: str | None) -> str:
    before = '/dev/null' if local is None else 'LOCAL'
    after = '/dev/null' if incoming is None else 'INCOMING'
    lines = difflib.unified_diff(_lines(local), _lines(incoming), before, after)
    diff = ''.join(line if line.endswith('\n') else line + '\n\\ No newline at end of file\n'
                   for line in lines)
    # An empty creation/deletion has no hunks but still differs in presence.
    return diff or f'--- {before}\n+++ {after}\n'


def preview(base: bytes | None, local: bytes | None, incoming: bytes | None) -> Preview:
    """Compare UTF-8 snapshots in memory; only pass a base verified by the caller.

    None is an unknown base or an absent local/incoming file, never empty text.
    Diff is local-to-incoming for review (not a patch to apply), ignoring CRLF/LF
    differences. Invalid UTF-8 and NUL-bearing inputs are unsupported.
    """
    try:
        old, ours, theirs = map(_text, (base, local, incoming))
    except ValueError:
        return Preview(Status.UNSUPPORTED_TEXT, local, '')
    if ours == theirs:
        return Preview(Status.NO_OP, local, '')
    diff = _diff(ours, theirs)
    if old is None or ours is None or theirs == old:
        return Preview(Status.KEEP_LOCAL, local, diff)
    if ours == old:
        return Preview(Status.FAST_FORWARD, incoming, diff)
    return Preview(Status.NEEDS_MERGE, None, diff)


def materialize(base: bytes | None, local: bytes | None, incoming: bytes | None) -> Materialized:
    """Return candidate bytes or a separate Git conflict document; never apply.

    Only FAST_FORWARD or MERGED select new content (None on FAST_FORWARD
    means delete). A delete/edit remains NEEDS_MERGE, without Git or content.
    Fast-forward returns incoming verbatim. Git compares LF-normalized inputs;
    its output uses CRLF for consistently CRLF local text and LF otherwise.
    """
    plan = preview(base, local, incoming)
    if plan.status != Status.NEEDS_MERGE or incoming is None:
        return Materialized(plan.status, plan.content)
    assert base is not None and local is not None
    try:
        with tempfile.TemporaryDirectory(prefix='seap-merge-') as scratch:
            root = Path(scratch).resolve()
            for name, data in zip(('local', 'base', 'incoming'), (local, base, incoming)):
                (root / name).write_bytes(data.replace(b'\r\n', b'\n'))
            # A hook can export repository and index paths. Do not inherit them
            # or discover a repository above the scratch directory.
            env = {key: value for key, value in os.environ.items() if not key.upper().startswith('GIT_')}
            env['GIT_CEILING_DIRECTORIES'] = str(root.parent)
            run = subprocess.run(
                ['git', 'merge-file', '-p', '-L', 'LOCAL', '-L', 'BASE', '-L', 'INCOMING',
                 'local', 'base', 'incoming'],
                cwd=root, env=env, shell=False, capture_output=True,
            )
    except OSError as exc:
        raise MergeError(f'Cannot run git merge-file: {exc}') from exc

    output = run.stdout
    if b'\r\n' in local and b'\n' not in local.replace(b'\r\n', b''):
        output = output.replace(b'\n', b'\r\n')
    if run.returncode == 0:
        return Materialized(Status.MERGED, output)
    # Git returns the conflict count (capped at 127), not a Boolean.
    if (1 <= run.returncode <= 127 and not run.stderr
            and b'<<<<<<< LOCAL' in run.stdout.split(b'\n')
            and b'>>>>>>> INCOMING' in run.stdout.split(b'\n')):
        return Materialized(Status.CONFLICT, None, output)
    detail = run.stderr.decode('utf-8', errors='replace').strip()
    raise MergeError(f'git merge-file exited {run.returncode}' + (f': {detail}' if detail else ''))
