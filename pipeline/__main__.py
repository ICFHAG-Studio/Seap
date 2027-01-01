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
from .config import ROOT, plain, preview_settings, settings
from .providers import AREAS, HARNESSES, checked_project, describe, resolve


# Batch evaluates supplied events; it neither reserves a workspace nor dispatches work.
PROVIDER_AREA = {'workspace': 'workspace', 'claim': 'workspace', 'resource-queue': 'workspace', 'pin': 'verification',
                 'verify': 'verification', 'review-workflow': 'verification', 'ue-build': 'verification'}


class ClaimRouteBlocked(Exception):
    pass


def init(project, apply, *, expected=None):
    from .project import BASE_FILES, merge_copy
    pending = {}
    for dest, src in BASE_FILES.items():
        target = project / dest
        plain(target.parent)
        plain(target)
        if target.parent.exists() and not target.parent.is_dir():
            raise ValueError(f'Not a directory: {target.parent}')
        if target.exists() and not target.is_file():
            raise ValueError(f'Not a file: {target}')
        payload = (ROOT / src).read_bytes()
        if not target.exists():
            pending[dest] = payload
        elif side := merge_copy(project, dest, payload):
            if not (project / side).exists():
                pending[side] = payload
            else:
                if expected is None:
                    print('keep', side)
    if expected is None:
        for dest in dict.fromkeys([*BASE_FILES, *pending]):
            print('create' if dest in pending else 'keep', dest)
    if not apply:
        return pending
    if expected is not None and expected != pending:
        raise ValueError('Project changed during preview; run again')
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
    if args.action == 'land':
        from .landing import land

        result = land(args.project, args.request, args.approved_request, harness=args.harness, apply=args.apply)
        print(json.dumps(result, sort_keys=True))
        return int(result['status'] == 'BLOCKED')
    area = PROVIDER_AREA.get(args.action)
    uses_providers = area is not None or args.action in ('providers', 'batch')
    project = checked_project(args.project) if uses_providers else args.project.resolve(strict=True)
    if not project.is_dir():
        raise ValueError(f'Not a directory: {project}')
    config = plain(project / '.seap')
    if args.action == 'init':
        init(project, args.apply)
        return 0
    if uses_providers:
        local_harness = getattr(args, 'provider_harness', None)
        if args.harness and local_harness and args.harness != local_harness:
            raise ValueError('Conflicting CLI harnesses')
        harness = local_harness or args.harness
        snapshot, sources = resolve(project, harness)
        effective = describe(snapshot, sources)
        if args.action == 'providers':
            print(json.dumps(effective, sort_keys=True))
            return int(args.check is not None and effective['providers'][args.check]['status'] == 'BLOCKED')
        if area is not None and effective['providers'][area]['status'] == 'BLOCKED':
            blocked = effective['providers'][area]
            if args.action == 'review-workflow':
                print(json.dumps(dict(advisory_only=True, observation='BLOCKED',
                                      reason='Native verification is not confirmed.', suggestion=blocked['action'])))
            else:
                print(json.dumps(dict(area=area, **blocked)))
            return 1
    # Existing receipts are recoverable even when provider or project policy is invalid.
    if args.action not in ('release', 'audit', 'resource-queue'):
        if args.action == 'actor':
            cfg = settings()
        elif args.action in ('workspace', 'ue-build'):
            cfg = preview_settings(config)
        else:
            cfg = settings(config)
        limits = cfg['workspace']
    if args.action == 'review-workflow':
        if not cfg['features']['workflow_review']:
            raise ValueError('Enable workflow_review in project features.toml to analyze a report')
        if args.approved_pin is not None and not valid_id(args.approved_pin, 64):
            raise ValueError('Expected a 64-character lowercase fingerprint')
        plan, report = load(args.plan), load(args.report)
        scenarios(plan)
        if args.approved_pin is not None:
            status, reason = check_evidence(project, plan, args, cfg, snapshot, harness, report=report)
        else:
            status, reason = assess(plan, report)
            if status == 'PASS':
                status, reason = 'BLOCKED', 'An independently recorded pin is required to interpret passing evidence.'
        suggestion = {
            'BLOCKED': 'Resolve approval, identity or evidence gaps before interpreting the results.',
            'NOT RUN': 'Add the missing check to the handoff and require its result before closure.',
            'FAIL': 'Preserve the reproduction and add a regression control before retrying.',
            'PASS': 'No process change indicated by this report alone.',
        }[status]
        results = report.get('results') if isinstance(report, dict) else None
        if status == 'NOT RUN' and isinstance(results, dict) and any(
                results.get(k, 'NOT RUN') == 'NOT RUN' for k in plan['interactions']):
            suggestion = 'Schedule the missing interaction on the same artifact before closing the group.'
        print(json.dumps(dict(advisory_only=True, observation=status, reason=reason, suggestion=suggestion)))
        return 0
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
                              advice='Verify chain, live owner release, branch and exact commit/tree before reuse'
                              if args.reason == 'assigned' else 'Wait; check estimate, slots and disk; ask before archive or cleanup'
                              if decision == 'WAIT' else 'Check policy before writing')))
        return int(decision == 'WAIT')
    if args.action in ('pin', 'verify'):
        plan = load(args.plan)
        scenarios(plan)
        if args.action == 'pin':
            fingerprint = candidate_fingerprint(project, plan, cfg, snapshot)
            if resolve(project, harness)[0] != snapshot:
                raise ValueError('Provider configuration changed during pinning; retry after settings stabilize')
            if settings(config) != cfg:
                raise ValueError('Project settings changed during pinning; retry after settings stabilize')
            print(fingerprint)
            return 0
        if not valid_id(args.approved_pin, 64):
            raise ValueError('Expected an independently recorded approved fingerprint (64 lowercase hex digits)')
        status, reason = check_evidence(project, plan, args, cfg, snapshot, harness)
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
    if args.action == 'resource-queue':
        from . import resource_queue

        if shared is None or Path(git(project, 'rev-parse', '--show-toplevel')).resolve() != project:
            raise ValueError('Resource queue requires a Git worktree root')
        if args.queue_action == 'events':
            result = resource_queue.events(shared, after=args.after, limit=args.limit)
        elif args.queue_action == 'reconcile':
            result = resource_queue.reconcile(shared, apply=args.apply)
        else:
            result = resource_queue.request(shared, args.ticket, args.owner, args.resource, str(project),
                                            apply=args.apply, cancel=args.queue_action == 'cancel')
        print(json.dumps(result))
        return 0
    if args.action in ('release', 'audit'):
        if not db.is_file():
            raise ValueError('No active claims database')
        if args.action == 'release':
            release(db, args.owner, args.run, shared, project=project, process_exit=args.process_exit)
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
        route = routes[pending.pop()]
        resources.update(route.resources)
        pending.extend(set(route.depends) - domains)
        domains.update(route.depends)
    selected = [routes[x] for x in sorted(domains)]
    if any(not r.tags for r in selected) or any(not routes[d].paths for d in args.domains):
        raise ValueError('Unresolved domain; do not start another writer')
    tags = sorted({t for r in selected for t in r.tags})
    allowed = [path_key(p) for name in args.domains for p in routes[name].paths]
    for path in args.paths:
        candidate = project / path
        if (candidate.resolve() != candidate.absolute() or not candidate.resolve().is_relative_to(project)
                or not any(path_key(path).startswith(prefix) for prefix in allowed)):
            raise ValueError('Outside declared route or redirected')
    limit = limits['max_parallel_tasks'] if cfg['features']['parallel_writes'] else 1
    isolated = None
    if args.isolated:
        if not shared or not (project / '.git').is_file() or git(project, 'rev-parse', '--show-prefix'):
            raise ValueError('Expected a linked worktree root')
        private = Path(git(project, 'rev-parse', '--absolute-git-dir')).resolve()
        if private.parent != (common / 'worktrees').resolve() or Path(git(project, 'rev-parse', '--show-toplevel')).resolve() != project:
            raise ValueError('Expected a registered linked worktree')
        branch = git(project, 'branch', '--show-current')
        if not branch:
            raise ValueError('Isolated claims require a named branch')
        isolated = ['gitdir:' + str(private), 'branch:' + branch]
        limit = limits['max_parallel_tasks']
    base = git(project, 'rev-parse', 'HEAD') if (project / '.git').exists() else None
    run = uuid4().hex

    def check_route():
        try:
            current, _ = resolve(project, harness)
        except (ValueError, OSError) as exc:
            raise ClaimRouteBlocked(f'Cannot confirm workspace provider before reservation: {exc}') from exc
        if (current['harness'] != snapshot['harness']
                or current['providers']['workspace'] != snapshot['providers']['workspace']):
            raise ClaimRouteBlocked('Workspace provider route changed before reservation; inspect providers and retry.')

    state.mkdir(parents=True, exist_ok=True)
    try:
        reserve(db, args.owner, tags, args.paths, sorted(resources), limit, base=base, run=run, shared=shared,
                isolated=isolated, check_route=check_route, tickets=args.queue_ticket, checkout=str(project))
    except ClaimRouteBlocked as exc:
        print(json.dumps(dict(area='workspace', status='BLOCKED', reason=str(exc))))
        return 1
    print(json.dumps(dict(owner=args.owner, run=run, tags=tags, paths=args.paths, base=base,
                          resources=sorted(resources), required=[r.required for r in selected])))
    return 0


def candidate_fingerprint(project, plan, cfg, snapshot):
    from .candidate import check, stamp
    from .ue_identity import check_candidate
    check(project, plan)
    check_candidate(project, plan)
    size = len(plan['tasks'])
    if size > cfg['build']['max_batch_tasks'] or (size > 1 and not cfg['features']['build_batching']):
        raise ValueError('Group not allowed by project settings')
    return stamp(project, plan, providers=snapshot, config=cfg)


def check_evidence(project, plan, args, cfg, snapshot, harness, *, report=None):
    from .candidate import check
    from .ue_identity import check_candidate
    fingerprint = candidate_fingerprint(project, plan, cfg, snapshot)
    if fingerprint != args.approved_pin:
        result = 'BLOCKED', 'Plan, settings or toolkit changed since the approved fingerprint'
    else:
        result = assess(plan, load(args.report) if report is None else report, expected=args.approved_pin)
    check_candidate(project, plan)
    check(project, plan)
    if resolve(project, harness)[0] != snapshot:
        return 'BLOCKED', 'Provider configuration changed during verification; repeat pin and verification'
    if settings(plain(project / '.seap')) != cfg:
        return 'BLOCKED', 'Project settings changed during verification; repeat pin and verification'
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--project', type=Path, required=True)
    cli.add_argument('--harness', choices=HARNESSES)
    commands = cli.add_subparsers(dest='action', required=True)
    commands.add_parser('init').add_argument('--apply', action='store_true')
    providers = commands.add_parser('providers', help='Report effective workflow providers without probing the host')
    providers.add_argument('--harness', dest='provider_harness', choices=HARNESSES)
    providers.add_argument('--check', choices=AREAS, help='Exit nonzero if the selected provider is blocked')
    batch = commands.add_parser('batch')
    batch.add_argument('--tasks', nargs='+', required=True)
    batch.add_argument('--ready', nargs='*', default=[])
    batch.add_argument('--elapsed', type=int, default=0)
    actor = commands.add_parser('actor')
    actor.add_argument('name')
    actor.add_argument('--module', required=True)
    actor.add_argument('--copyright', default='')
    plan = commands.add_parser('workspace')
    plan.add_argument('reason', choices=['read', 'ordinary', 'assigned', 'conflict', 'experiment', 'separate-revision', 'mandatory'])
    plan.add_argument('--volume', type=Path)
    plan.add_argument('--active', type=int)
    plan.add_argument('--estimate-gib', type=int, default=0)
    plan.add_argument('--reserved-gib', type=int, default=0)
    claim = commands.add_parser('claim')
    claim.add_argument('owner')
    claim.add_argument('--isolated', action='store_true', help='Reserve a named linked worktree and shared resources')
    claim.add_argument('--domains', nargs='+', required=True)
    claim.add_argument('--paths', nargs='+', required=True)
    claim.add_argument('--resources', nargs='+', default=[])
    claim.add_argument('--queue-ticket', action='append', default=[], help='One ticket per managed resource; repeat as needed')
    for action in ('release', 'audit'):
        command = commands.add_parser(action)
        command.add_argument('owner')
        command.add_argument('--run', required=True)
        if action == 'release':
            command.add_argument('--process-exit', help='Coordinator-observed exit reference for managed releases')
    queue = commands.add_parser('resource-queue', help='Inspect or explicitly apply changes to a Git resource FIFO')
    queue_commands = queue.add_subparsers(dest='queue_action', required=True)
    for action in ('request', 'cancel'):
        operation = queue_commands.add_parser(action)
        operation.add_argument('resource')
        operation.add_argument('owner')
        operation.add_argument('--ticket', required=True)
        operation.add_argument('--apply', action='store_true', help='Commit the action (otherwise read-only preview)')
    queue_commands.add_parser('reconcile').add_argument('--apply', action='store_true',
                                                        help='Record missing ready events (otherwise preview)')
    events = queue_commands.add_parser('events')
    events.add_argument('--after', type=int, default=0)
    events.add_argument('--limit', type=int, default=100)
    commands.add_parser('pin').add_argument('plan', type=Path)
    review = commands.add_parser('review-workflow', help='Suggest a process improvement from one report, not approval')
    review.add_argument('--plan', type=Path, required=True)
    review.add_argument('--report', type=Path, required=True)
    review.add_argument('--approved-pin', help='Recorded candidate pin; without it, passing evidence is blocked')
    verify = commands.add_parser('verify')
    verify.add_argument('--plan', required=True, type=Path)
    verify.add_argument('--report', required=True, type=Path)
    verify.add_argument('--approved-pin', required=True, help='Fingerprint recorded independently before execution')
    land = commands.add_parser('land', help='Preview or apply one authorized fast-forward and safe worktree retirement')
    land.add_argument('request', type=Path, help='Absolute path to the approved schema 1 landing request')
    land.add_argument('--approved-request', required=True, help='SHA-256 recorded at independent landing approval')
    land.add_argument('--apply', action='store_true', help='Apply or recover the exact intent (default: read-only preview)')
    ue_build = commands.add_parser('ue-build')
    ue_build.add_argument('--target', required=True)
    ue_build.add_argument('--descriptor', help='Explicit .uproject path relative to --project')
    try:
        return execute(cli.parse_args())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
