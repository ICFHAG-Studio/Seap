"""Read-only Git identity and scope checks. Never stage or clean files."""
import subprocess


from .flow import path_key, pin
from .config import distribution, settings


def stamp(root, plan):
    return pin(dict(plan=plan, toolkit=distribution(), settings=settings(root / '.seap')))


def git(root, *args):
    run = subprocess.run(['git', '--no-optional-locks', '-C', str(root), *args], capture_output=True)
    if run.returncode:
        raise ValueError('Cannot resolve Git ' + args[0])
    return run.stdout.decode('utf-8').rstrip('\n')


def check(root, plan):
    head = git(root, 'rev-parse', 'HEAD', 'HEAD^{tree}').splitlines()
    if head != [plan['commit'], plan['tree']]:
        raise ValueError('Stale candidate; repeat review and QA')
    if git(root, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=none'):
        raise ValueError('Dirty candidate; inspect staged, unstaged and untracked work')
    if git(root, 'rev-parse', 'HEAD') != plan['commit']:
        raise ValueError('Candidate moved during inspection')


def audit(project, base, keys):
    if not base or git(project, 'rev-parse', '--show-prefix'):
        raise ValueError('Audit requires a Git root and a recorded base')
    changed = set()
    for command in [('diff', '--name-only', '--no-renames', '-z', base, '--'),
                    ('diff', '--cached', '--name-only', '--no-renames', '-z', base, '--'),
                    ('ls-files', '--others', '--exclude-standard', '-z')]:
        changed.update(filter(None, git(project, *command).split('\0')))
    outside = [p for p in changed if not any(path_key(p).startswith(k) for k in keys)]
    return dict(actual=sorted(changed), unexpected=sorted(outside))
