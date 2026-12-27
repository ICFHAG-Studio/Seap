"""Local, scoped exclusions for the interactive project installer."""
import os
import subprocess
from pathlib import Path

from .config import ROOT, plain


def exclusions(root):
    if not (root / '.git').exists():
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
        print('Shared or external Git directory: skipping local excludes.')
        return None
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
        return path, old, missing, base


def append_exclusions(plan):
    import tempfile
    path, old, patterns, base = plan
    path.parent.mkdir(exist_ok=True)
    if patterns:
        if base and not base.endswith(b'\n'):
            base += b'\n'
        base += ('# SEAP local files\n' + '\n'.join(patterns) + '\n').encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_bytes(base)
        if (path.read_bytes() if path.exists() else b'') != old:
            raise ValueError('Git exclusions changed; retry installation')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
