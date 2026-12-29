"""Read-only verification planning from a caller-supplied snapshot.

    python -B -m pipeline.evidence_plan REQUEST.json [--project ROOT] [--harness H]

Schema 1 request: candidate (commit/tree/engine/target, optional ue), tasks
(task ID -> execution declaration plus checks), interactions (check ID ->
execution declaration), and available (resource IDs, condition ID -> bool,
role ID -> methods/scope/capabilities, and completed dependency receipts).
Execution declarations name method, role, scope, resources, capabilities,
conditions and depends; all but method and role are lists. A completion
receipt has source='observed', verdict='PASS', and the exact commit and tree.
Dependencies address task IDs or interaction IDs, not individual task checks.

Optional repeat: approved_pin from independent pin/approval, execution_fingerprint
recorded with the prior execution, report (existing verify format), and separate
build, qa and artifact observations. Each observation has source='observed',
commit, tree, engine, target, binary (SHA-256), and ue if required. The artifact
observation describes the artifact currently available for the repeat. Supply
these from trusted, independent observations, never from expected values.

Output's plan is the complete input for pin/verify; selected_checks is only a
scheduling recommendation. A project is required for repeat; otherwise READY
without a project is only a snapshot consistency result. Exit 0 READY, 1
BLOCKED, 2 invalid input. No reservation, approval, execution or waiver is made.
Neither the API nor the CLI can authenticate the snapshot or observe execution.
"""
import argparse
import json
import re
from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from . import candidate, config, flow, providers, ue_identity

_EXECUTION = {'method', 'role', 'scope', 'resources', 'capabilities', 'conditions', 'depends'}
_CANDIDATE = {'commit', 'tree', 'engine', 'target'}
_REQUEST = {'schema', 'candidate', 'tasks', 'interactions', 'available'}
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
_SCOPE_INVALID = re.compile(r'[\\:*?"<>|\x00-\x1f\x7f]')
_DEVICE = re.compile(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]', re.IGNORECASE)


def _fields(value, fields, label, *, optional=()):
    if not isinstance(value, dict) or not fields <= value.keys() or value.keys() - fields - set(optional):
        raise ValueError(f'Invalid fields for {label}')


def _id(value, label):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f'Invalid identifier for {label}')
    return value


def _scope(value, label):
    if (not isinstance(value, str) or _SCOPE_INVALID.search(value) or any(
            not part or part.endswith(('.', ' ')) or part.casefold() == '.git'
            or _DEVICE.fullmatch(part.split('.')[0].rstrip(' ')) for part in value.split('/'))):
        raise ValueError(f'Expected canonical repository-relative scope for {label}')
    return value


def _items(value, label, *, validator=_id, required=False):
    if not isinstance(value, list) or (required and not value):
        raise ValueError(f'Expected a list for {label}')
    items = {validator(item, label) for item in value}
    if len(items) != len(value):
        raise ValueError(f'Duplicate entries for {label}')
    return items


def _mapping(value, label):
    if not isinstance(value, dict):
        raise ValueError(f'Expected a map for {label}')
    for key in value:
        _id(key, label)
    return value


def _execution(raw, label, *, task):
    _fields(raw, _EXECUTION | ({'checks'} if task else set()), label)
    return dict(
        method=_id(raw['method'], f'{label} method'), role=_id(raw['role'], f'{label} role'),
        scope=_items(raw['scope'], f'{label} scope', validator=_scope, required=True),
        **{key: _items(raw[key], f'{label} {key}') for key in ('resources', 'capabilities', 'conditions', 'depends')},
    )


def _snapshot(raw, work):
    _fields(raw, {'roles', 'resources', 'conditions', 'completed'}, 'available')
    roles = {}
    for role, offer in _mapping(raw['roles'], 'roles').items():
        _fields(offer, {'methods', 'scope', 'capabilities'}, f'role {role}')
        roles[role] = dict(methods=_items(offer['methods'], f'{role} methods'),
                           scope=_items(offer['scope'], f'{role} scope', validator=_scope),
                           capabilities=_items(offer['capabilities'], f'{role} capabilities'))
    conditions = _mapping(raw['conditions'], 'conditions')
    if any(type(value) is not bool for value in conditions.values()):
        raise ValueError('Condition observations must be booleans')
    completed = _mapping(raw['completed'], 'completed dependencies')
    if completed.keys() - work.keys():
        raise ValueError('Unknown completed dependency')
    for name, receipt in completed.items():
        _fields(receipt, {'commit', 'tree', 'verdict', 'source'}, f'completion receipt {name}')
    return roles, _items(raw['resources'], 'available resources'), conditions, completed


def _preflight(work, available, plan):
    roles, resources, conditions, completed = _snapshot(available, work)
    graph = {key: item['depends'] for key, item in work.items()}
    if any(deps - work.keys() for deps in graph.values()):
        raise ValueError('Unknown execution dependency')
    try:
        order = tuple(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError('Cyclic execution dependencies') from exc

    pair = {key: plan[key] for key in ('commit', 'tree')}
    confirmed = set()
    checks = {}
    for name in order:
        req = work[name]
        blockers = {}
        if req['role'] not in roles:
            blockers['role'] = [req['role']]
        else:
            role = roles[req['role']]
            if req['method'] not in role['methods']:
                blockers['method'] = [req['method']]
            unmatched = {path for path in req['scope'] if not any(
                path == allowed or path.startswith(allowed + '/') for allowed in role['scope'])}
            if unmatched:
                blockers['scope'] = sorted(unmatched)
            if missing := req['capabilities'] - role['capabilities']:
                blockers['capabilities'] = sorted(missing)
        missing_deps = req['depends'] - confirmed
        for key, missing in (('resources', req['resources'] - resources),
                             ('conditions', {cond for cond in req['conditions'] if conditions.get(cond) is not True}),
                             ('depends', missing_deps)):
            if missing:
                blockers[key] = sorted(missing)
        if not missing_deps and completed.get(name) == dict(pair, verdict='PASS', source='observed'):
            confirmed.add(name)
        checks[name] = dict(status='BLOCKED' if blockers else 'READY', blockers=blockers)
    return checks


def _fingerprint(project, plan, harness):
    root = providers.checked_project(Path(project))
    settings_dir = config.plain(root / '.seap')
    snapshot, sources = providers.resolve(root, harness)
    if providers.describe(snapshot, sources)['providers']['verification']['status'] != 'AVAILABLE':
        raise ValueError('SEAP verification provider is not available')
    cfg = config.settings(settings_dir)
    size = len(plan['tasks'])
    if size > cfg['build']['max_batch_tasks'] or (size > 1 and not cfg['features']['build_batching']):
        raise ValueError('Group not allowed by project settings')
    candidate.check(root, plan)
    ue_identity.check_candidate(root, plan)
    fingerprint = candidate.stamp(root, plan, providers=snapshot, config=cfg)
    candidate.check(root, plan)
    if providers.resolve(root, harness)[0] != snapshot or config.settings(config.plain(settings_dir)) != cfg:
        raise ValueError('Project configuration changed during planning')
    return fingerprint


def _repeat(plan, required, repeat, fingerprint, execution_fingerprint):
    _fields(repeat, {'approved_pin', 'execution_fingerprint', 'report', 'build', 'qa', 'artifact'}, 'repeat')
    approved = repeat['approved_pin']
    if fingerprint is None or not flow.valid_id(approved, 64) or approved != fingerprint:
        return [], 'Repeat requires the unchanged project candidate and its independently approved pin'
    if repeat['execution_fingerprint'] != execution_fingerprint:
        return [], 'Verification execution requirements changed or lack a recorded fingerprint'
    report = repeat['report']
    verdict, reason = flow.assess(plan, report, expected=approved)
    if verdict != 'NOT RUN':
        return [], f'Repeat requires missing evidence only; prior report: {verdict}: {reason}'
    observed = {key: plan[key] for key in ('commit', 'tree', 'engine', 'target')}
    if 'ue' in plan:
        observed['ue'] = plan['ue']
    observed.update(source='observed', binary=report['build']['binary'])
    for field in ('build', 'qa', 'artifact'):
        if repeat[field] != observed:
            return [], f'Repeat {field} observation missing or inconsistent with exact candidate and artifact'
    return sorted(name for name in required if report['results'].get(name) != 'PASS'), None


def plan_verification(request, *, project=None, harness=None):
    """Return an advisory plan/preflight from JSON-shaped data; invalid input raises ValueError."""
    _fields(request, _REQUEST, 'request', optional={'repeat'})
    if type(request['schema']) is not int or request['schema'] != 1:
        raise ValueError('Expected a schema 1 planning request')
    if harness is not None and project is None:
        raise ValueError('A harness requires a project root')
    identity = request['candidate']
    _fields(identity, _CANDIDATE, 'candidate', optional={'ue'})
    tasks = _mapping(request['tasks'], 'tasks')
    interactions = _mapping(request['interactions'], 'interactions')
    if tasks.keys() & interactions.keys():
        raise ValueError('Task and interaction identifiers must be distinct')
    work = {key: _execution(raw, f'task {key}', task=True) for key, raw in tasks.items()}
    work.update({key: _execution(raw, f'interaction {key}', task=False) for key, raw in interactions.items()})
    plan = dict(schema=1, **deepcopy(identity), tasks={key: deepcopy(raw['checks']) for key, raw in tasks.items()},
                interactions=list(interactions))
    required = flow.scenarios(plan)
    preflight = _preflight(work, request['available'], plan)
    execution_fingerprint = flow.pin(dict(tasks=tasks, interactions=interactions))
    result = dict(advisory_only=True, status='BLOCKED', mode='FULL', plan=plan,
                  execution_fingerprint=execution_fingerprint, preflight=preflight,
                  selected_checks=[], reason=None)
    try:
        fingerprint = _fingerprint(project, plan, harness) if project is not None else None
    except (OSError, ValueError) as exc:
        result['reason'] = str(exc)
        return result
    if 'repeat' in request:
        result['mode'] = 'EVIDENCE_ONLY'
        selected, reason = _repeat(plan, required, request['repeat'], fingerprint, execution_fingerprint)
        if reason:
            result['reason'] = reason
            return result
    else:
        selected = [name for names in plan['tasks'].values() for name in names] + plan['interactions']
    active = {name for name, names in plan['tasks'].items() if set(names).intersection(selected)}
    active.update(set(plan['interactions']).intersection(selected))
    if any(preflight[name]['status'] != 'READY' for name in active):
        result['reason'] = 'Selected checks have unresolved execution prerequisites'
        return result
    result.update(status='READY', selected_checks=selected)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('request', type=Path, help='schema 1 planning request JSON')
    parser.add_argument('--project', type=Path, help='clean Git worktree root for candidate checks')
    parser.add_argument('--harness', choices=providers.HARNESSES)
    args = parser.parse_args(argv)
    try:
        result = plan_verification(flow.load(args.request), project=args.project, harness=args.harness)
    except (OSError, ValueError, RecursionError) as exc:
        print(json.dumps(dict(status='ERROR', reason=str(exc))))
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(result['status'] != 'READY')


if __name__ == '__main__':
    raise SystemExit(main())
