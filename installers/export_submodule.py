"""Export a reviewed SHA-256 Git commit as a standalone SHA-1 snapshot bundle."""

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


class ExportError(Exception):
    pass


def git_env():
    # Do not inherit repository overrides, config injection, or trace destinations.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL='', GIT_NO_LAZY_FETCH='1', GIT_NO_REPLACE_OBJECTS='1',
               GIT_AUTHOR_NAME='SEAP Snapshot', GIT_AUTHOR_EMAIL='snapshot@seap.invalid',
               GIT_COMMITTER_NAME='SEAP Snapshot', GIT_COMMITTER_EMAIL='snapshot@seap.invalid',
               GIT_AUTHOR_DATE='2000-01-01T00:00:00Z', GIT_COMMITTER_DATE='2000-01-01T00:00:00Z')
    return env


def git(directory, *args, env, data=None):
    result = subprocess.run(['git', '--no-lazy-fetch', '-C', str(directory), *args],
                            env=env, input=data, capture_output=True)
    if result.returncode:
        detail = result.stderr.decode(errors='replace').strip()
        raise ExportError(f'git {args[0]} failed: {detail or result.returncode}')
    return result.stdout


def copy_tree(source, target, root_tree, env):
    # Rebuild trees with Git plumbing, not archive/checkout: no attribute filters,
    # line-ending conversions, symlink dereferences, or worktree/index contents.
    converted = {}

    def copy(kind, oid):
        key = (kind, oid)
        if key in converted:
            return converted[key]
        if kind == b'blob':
            body = git(source, 'cat-file', 'blob', oid.decode('ascii'), env=env)
            new_oid = git(target, 'hash-object', '-w', '--stdin', env=env, data=body)
        else:
            entries = []
            listing = git(source, 'ls-tree', '-z', oid.decode('ascii'), env=env)
            for entry in listing.split(b'\0')[:-1]:
                metadata, name = entry.split(b'\t', 1)
                mode, child_kind, child_oid = metadata.split()
                if mode == b'160000':
                    raise ExportError(f'nested submodule (gitlink) is not supported: {name!r}')
                if (mode, child_kind) not in ((b'040000', b'tree'), (b'100644', b'blob'),
                                              (b'100755', b'blob'), (b'120000', b'blob')):
                    raise ExportError(f'unsupported Git tree entry: {entry!r}')
                entries.append(b' '.join((mode, child_kind, copy(child_kind, child_oid)))
                               + b'\t' + name + b'\0')
            new_oid = git(target, 'mktree', '-z', env=env, data=b''.join(entries))
        converted[key] = new_oid.strip()
        return converted[key]

    return copy(b'tree', root_tree).decode('ascii')


def export_snapshot(source_arg, commit, output_arg):
    if not re.fullmatch(r'[0-9a-f]{64}', commit):
        raise ExportError('--commit must be a full lowercase SHA-256 commit ID (64 hex digits)')
    source = source_arg.resolve(strict=True)
    env = git_env()
    if git(source, 'rev-parse', '--show-object-format', env=env).strip() != b'sha256':
        raise ExportError('--source must be a SHA-256 Git checkout')
    top = git(source, 'rev-parse', '--show-toplevel', env=env).rstrip(b'\n')
    if Path(top.decode('utf-8')).resolve() != source:
        raise ExportError('--source must be the root of the SHA-256 checkout')
    output = output_arg.parent.resolve(strict=True) / output_arg.name
    protected = [source]
    for flag in ('--git-dir', '--git-common-dir'):
        raw = git(source, 'rev-parse', '--path-format=absolute', flag, env=env).rstrip(b'\n')
        protected.append(Path(raw.decode('utf-8')).resolve())
    if any(output.is_relative_to(path) for path in protected):
        raise ExportError('--output must be outside the source checkout and its Git directories')
    if os.path.lexists(output):
        raise ExportError(f'--output already exists: {output}')
    if git(source, 'cat-file', '-t', commit, env=env).strip() != b'commit':
        raise ExportError('--commit must name a commit object directly')
    tree = git(source, 'rev-parse', '--verify', f'{commit}^{{tree}}', env=env).strip()

    with tempfile.TemporaryDirectory(prefix='.seap-export-', dir=output.parent) as tmp:
        target = Path(tmp)
        git(target, 'init', '--bare', '--template=', '--object-format=sha1',
            '--initial-branch=main', env=env)
        snapshot_tree = copy_tree(source, target, tree, env)
        snapshot = git(target, 'commit-tree', snapshot_tree, '-m',
                       f'SEAP distribution snapshot\n\nSource-SHA256: {commit}\n',
                       env=env).strip().decode('ascii')
        git(target, 'update-ref', 'refs/heads/main', snapshot, env=env)
        bundle = target / 'snapshot.bundle'
        git(target, 'bundle', 'create', '--version=2', str(bundle), 'HEAD', 'refs/heads/main', env=env)
        # Install the completed file atomically without clobbering a racing writer.
        os.link(bundle, output)

    return {'source_sha256': commit, 'snapshot_sha1': snapshot, 'bundle': str(output)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path, help='root of the local SHA-256 checkout')
    parser.add_argument('--commit', required=True, help='full reviewed SHA-256 commit ID')
    parser.add_argument('--output', required=True, type=Path, help='new bundle path outside the source')
    args = parser.parse_args()
    try:
        receipt = export_snapshot(args.source, args.commit, args.output)
    except (ExportError, OSError, ValueError, RecursionError) as exc:
        parser.exit(2, f'export_submodule: {exc}\n')
    print(json.dumps(receipt))


if __name__ == '__main__':
    main()
