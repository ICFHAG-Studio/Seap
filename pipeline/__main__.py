"""Project helpers; no automatic Git changes, model calls or background workers."""
import argparse
import json
import re
import shutil
import sqlite3
import subprocess
from string import Template
from pathlib import Path

from .compass import parse
from .flow import release, reserve, assess, load, scenarios, valid_id, workspace
from .config import ROOT, plain, settings


def init(project, apply):
    from .project import BASE_FILES
    pending = {}
    for dest, src in BASE_FILES.items():
        target = project / dest
        plain(target.parent)
        plain(target)
        if target.parent.exists() and not target.parent.is_dir():
            raise ValueError(f'Not a directory: {target.parent}')
        if target.exists() and not target.is_file():
            raise ValueError(f'Not a file: {target}')
        if not target.exists():
            pending[dest] = (ROOT / src).read_bytes()
    for dest in BASE_FILES:
        print('create' if dest in pending else 'keep', dest)
    if not apply:
        return
    created = []
    try:
        for dest, payload in pending.items():
            target = project / dest
            target.parent.mkdir(exist_ok=True)
            with target.open('xb') as stream:
                created.append(target)
                stream.write(payload)
    except OSError:
        for target in reversed(created):
            target.unlink(missing_ok=True)
        raise


def execute(args):
    project = args.project.resolve(strict=True)
    if not project.is_dir():
        raise ValueError(f'Not a directory: {project}')
    config = plain(project / '.seap')
    if args.action == 'init':
        init(project, args.apply)
        return 0
    from .config import DEFAULTS
    preview = args.action == 'actor' or (args.action in ('workspace', 'ue-build') and not config.exists())
    cfg = settings(DEFAULTS if preview else config)
    limits = cfg['workspace']
    if args.action == 'batch':
        members = set(args.tasks)
        ready = set(args.ready)
        if len(members) > cfg['build']['max_batch_tasks'] or len(ready) != len(args.ready):
            raise ValueError('Batch capacity exceeded or repeated event')
        if args.elapsed < 0 or not ready <= members or len(members) != len(args.tasks):
            raise ValueError('Check elapsed time and group membership')
        if len(members) > 1 and not cfg['features']['build_batching']:
            raise ValueError('Batching disabled')
        status = 'WAIT' if args.elapsed < cfg['build']['batch_wait_seconds'] else 'REPLAN'
        if members == ready:
            status = 'FREEZE'
        print(json.dumps(dict(status=status, pending=sorted(members - ready))))
        return int(status != 'FREEZE')
    if args.action == 'actor':
        if not all(re.fullmatch('[A-Za-z_][A-Za-z0-9_]*', v) for v in (args.name, args.module)):
            raise ValueError('Expected C++ identifiers')
        template = config / 'templates/Actor.h.in'
        if not template.is_file():
            template = ROOT / 'integrations/unreal/templates/Actor.h.in'
        print(Template(template.read_text(encoding='utf-8-sig')).substitute(
            name=args.name, module=args.module.upper(), copyright=args.copyright))
        return 0
    if args.action == 'workspace':
        disk = (args.volume or project).resolve(strict=True)
        free = shutil.disk_usage(disk).free // (1024 ** 3)
        count = args.active
        if count is None:
            result = subprocess.run(['git', '-C', str(project), 'worktree', 'list', '--porcelain'],
                                    text=True, capture_output=True)
            count = sum(line.startswith('worktree ') for line in result.stdout.splitlines())
            if result.returncode or not count:
                raise ValueError('Cannot count worktrees; supply --active explicitly')
            count -= 1
        decision = workspace(args.reason, free, args.estimate_gib, limits['min_free_gib'],
                             args.reserved_gib, count, limits['max_worktrees'])
        print(json.dumps(dict(decision=decision, free_gib=free, active=count,
                              estimate_gib=args.estimate_gib, reserved_gib=args.reserved_gib,
                              minimum_free_gib=limits['min_free_gib'],
                              advice='Wait; check estimate, slots and disk; ask before archive or cleanup'
                              if decision == 'WAIT' else 'Check policy before writing')))
        return int(decision == 'WAIT')
    if args.action in ('pin', 'verify'):
        plan = load(args.plan)
        scenarios(plan)
        from .candidate import check, stamp
        from .ue_identity import check_candidate
        check(project, plan)
        check_candidate(project, plan)
        size = len(plan['tasks'])
        if size > cfg['build']['max_batch_tasks'] or (size > 1 and not cfg['features']['build_batching']):
            raise ValueError('Group not allowed by project settings')
        fingerprint = stamp(project, plan)
        if args.action == 'pin':
            print(fingerprint)
            return 0
        if not valid_id(args.approved_pin, 64):
            raise ValueError('Expected an independently recorded approved fingerprint (64 lowercase hex digits)')
        if fingerprint != args.approved_pin:
            status, reason = 'BLOCKED', 'Plan, settings or toolkit changed since the approved fingerprint'
        else:
            status, reason = assess(plan, load(args.report), expected=args.approved_pin)
        check_candidate(project, plan)
        check(project, plan)
        print(json.dumps(dict(status=status, reason=reason)))
        return int(status != 'PASS')
    if args.action == 'ue-build':
        from .ue_identity import preview as descriptor_preview
        if not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*', args.target):
            raise ValueError('Expected an explicit target identifier')
        path, identity = descriptor_preview(project, args.descriptor)
        print(json.dumps(dict(engine=identity['engine_association'], ue=identity,
                              timeout_seconds=cfg['build']['timeout_seconds'], argv=[
            'Engine/Build/BatchFiles/Build.bat', args.target, 'Win64', 'Development',
            '-Project=' + str(path), '-WaitMutex'])))
        return 0
    from uuid import uuid4
    from .candidate import audit, git
    from .flow import claim_record, path_key
    state = plain(config / 'state')
    db = plain(state / 'claims.db')
    shared = None
    if not (project / '.git').exists() and any((parent / '.git').exists() for parent in project.parents):
        raise ValueError('Claims require the Git worktree root; nested project paths are not supported')
    if (project / '.git').exists():
        common = Path(git(project, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        shared = plain(common / 'seap-resources.db')
    if args.action in ('release', 'audit'):
        if not db.is_file():
            raise ValueError('No active claims database')
        if args.action == 'release':
            release(db, args.owner, args.run, shared)
            return 0
        _, keys, _, base, _ = claim_record(db, args.owner, args.run)
        result = audit(project, base, keys)
        print(json.dumps(result))
        return int(bool(result['unexpected']))
    rows = parse((project / 'docs/task-compass.md').read_text(encoding='utf-8-sig'))
    routes = {row.domain: row for row in rows}
    domains = set(args.domains)
    pending = list(domains)
    resources = set(args.resources)
    while pending:
        route = cfg['routes'][pending.pop()]
        resources.update(route['resources'])
        pending.extend(set(route['depends']) - domains)
        domains.update(route['depends'])
    selected = [routes[x] for x in sorted(domains)]
    if any(not r.tags for r in selected):
        raise ValueError('Unresolved domain; do not start another writer')
    tags = sorted({t for r in selected for t in r.tags})
    allowed = [path_key(p) for name in args.domains for p in cfg['routes'][name]['paths']]
    for path in args.paths:
        candidate = project / path
        if (candidate.resolve() != candidate.absolute() or not candidate.resolve().is_relative_to(project)
                or not any(path_key(path).startswith(prefix) for prefix in allowed)):
            raise ValueError('Outside declared route or redirected')
    limit = limits['max_parallel_tasks'] if cfg['features']['parallel_writes'] else 1
    base = git(project, 'rev-parse', 'HEAD') if (project / '.git').exists() else None
    run = uuid4().hex
    state.mkdir(parents=True, exist_ok=True)
    reserve(db, args.owner, tags, args.paths, sorted(resources), limit, base=base, run=run, shared=shared)
    print(json.dumps(dict(owner=args.owner, run=run, tags=tags, paths=args.paths, base=base,
                          resources=sorted(resources), required=[r.required for r in selected])))
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--project', type=Path, required=True)
    commands = cli.add_subparsers(dest='action', required=True)
    commands.add_parser('init').add_argument('--apply', action='store_true')
    batch = commands.add_parser('batch')
    batch.add_argument('--tasks', nargs='+', required=True)
    batch.add_argument('--ready', nargs='*', default=[])
    batch.add_argument('--elapsed', type=int, default=0)
    actor = commands.add_parser('actor')
    actor.add_argument('name')
    actor.add_argument('--module', required=True)
    actor.add_argument('--copyright', default='')
    plan = commands.add_parser('workspace')
    plan.add_argument('reason', choices=['read', 'ordinary', 'conflict', 'experiment', 'separate-revision', 'mandatory'])
    plan.add_argument('--volume', type=Path)
    plan.add_argument('--active', type=int)
    plan.add_argument('--estimate-gib', type=int, default=0)
    plan.add_argument('--reserved-gib', type=int, default=0)
    claim = commands.add_parser('claim')
    claim.add_argument('owner')
    claim.add_argument('--domains', nargs='+', required=True)
    claim.add_argument('--paths', nargs='+', required=True)
    claim.add_argument('--resources', nargs='+', default=[])
    for action in ('release', 'audit'):
        command = commands.add_parser(action)
        command.add_argument('owner')
        command.add_argument('--run', required=True)
    commands.add_parser('pin').add_argument('plan', type=Path)
    verify = commands.add_parser('verify')
    verify.add_argument('--plan', required=True, type=Path)
    verify.add_argument('--report', required=True, type=Path)
    verify.add_argument('--approved-pin', required=True, help='Fingerprint recorded independently before execution')
    ue_build = commands.add_parser('ue-build')
    ue_build.add_argument('--target', required=True)
    ue_build.add_argument('--descriptor', help='Explicit .uproject path relative to --project')
    try:
        return execute(cli.parse_args())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
