"""Local, scoped exclusions for the interactive project installer."""
import os
import subprocess
from pathlib import Path
from typing import NamedTuple

from .config import ROOT, plain


class ExclusionPlan(NamedTuple):
    path: Path
    old: bytes
    missing: tuple[str, ...]
    base: bytes
    git_id: tuple[int, int]


def _private_directory(path):
    info = plain(path).stat()
    if not path.is_dir() or not info.st_ino:
        raise ValueError('Expected a private Git directory')
    return info.st_dev, info.st_ino


def exclusions(root, *, pending=None):
    if not (root / '.git').exists():
        if pending is not None:
            raise ValueError('Original private Git directory missing; local excludes still pending')
        return None
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    def git(*args):
        result = subprocess.run(['git', '-C', root, *args], capture_output=True, env=env)
        if result.returncode:
            raise ValueError('Cannot resolve project Git metadata; use --no-local-ignore')
        return result.stdout.decode('utf-8').strip()

    if Path(git('rev-parse', '--show-toplevel')).resolve() != root:
        raise ValueError('Unexpected Git root')
    common = plain(Path(git('rev-parse', '--path-format=absolute', '--git-common-dir')))
    if common != root / '.git':
        if pending is not None:
            raise ValueError('Git directory is no longer private; local excludes still pending')
        print('Shared or external Git directory: skipping local excludes.')
        return None
    git_id = _private_directory(common)
    if pending is not None and tuple(pending) != git_id:
        raise ValueError('Original private Git directory changed; local excludes still pending')
    path = plain(plain(common / 'info') / 'exclude')
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError('Expected a private Git exclude file')
    old = path.read_bytes() if path.exists() else b''
    # Undo only the exact legacy rules inside the installer-owned block.
    legacy = {b'/.seap/', b'/AGENTS.md.ToMerge', b'/docs/task-compass.md.ToMerge'}
    kept = []
    inside = False
    for line in old.splitlines(keepends=True):
        rule = line.rstrip(b'\r\n')
        if inside and rule in legacy:
            continue
        inside = rule == b'# SEAP local files'
        kept.append(line)
    base = b''.join(kept)
    patterns = ['/.seap/**', '!/.seap/**/', '!/.seap/**/*.ToMerge']
    link = root / 'Seap'
    if link.is_dir() and link.resolve() == ROOT and link.resolve() != link:
        patterns.append('/Seap')
    missing = [s for s in patterns if s.encode() not in base.splitlines()]
    if missing or base != old:
        return ExclusionPlan(path, old, tuple(missing), base, git_id)


def append_exclusions(plan):
    import tempfile
    path, old, patterns, base, git_id = plan

    def check():
        if _private_directory(path.parent.parent) != git_id:
            raise ValueError('Original private Git directory changed; local excludes still pending')
        plain(path.parent)
        if ((plain(path).exists() and (not path.is_file() or path.stat().st_nlink != 1))
                or (path.read_bytes() if path.exists() else b'') != old):
            raise ValueError('Git exclusions changed; retry installation')

    check()
    path.parent.mkdir(exist_ok=True)
    if patterns:
        if base and not base.endswith(b'\n'):
            base += b'\n'
        base += ('# SEAP local files\n' + '\n'.join(patterns) + '\n').encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_bytes(base)
        check()
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
