"""Route one observed checkpoint. No polling, board writes or authority grants."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .coordination import Identity, owner_for
from .flow import load, valid_id


# Action, coordination reason, default owner for work that needs no wait.
ROUTES = {
    'work': ('CONTINUE', None, 'assignee'),
    'defect': ('REWORK', None, 'writer'),
    'evidence': ('VERIFY', None, 'qa_engineer'),
    'resource': ('WAIT_RESOURCE', 'infrastructure', None),
    'dependency': ('WAIT_DEPENDENCY', 'dependency', None),
    'quota': ('WAIT_COOLDOWN', 'coordination', None),
    'design': ('REQUEST_TECHNICAL_DECISION', 'design', None),
    'fixture': ('PREPARE_TEST', 'evidence', None),
    'environment': ('PREPARE_ENVIRONMENT', 'infrastructure', None),
    'authority': ('REQUEST_OPERATOR_DECISION', 'operator_choice', None),
    'unknown': ('ESCALATE', 'coordination', None),
}
MODES = ('AUTOMATED', 'AGENT_DRIVEN', 'ASSISTED', 'MANUAL_ONLY', 'UNAVAILABLE')


def _text(value):
    return isinstance(value, str) and value and value.strip() == value and value.isprintable()


def _validate(event):
    fields = {'identity', 'criteria', 'cause', 'condition', 'method', 'mode', 'missing', 'evidence'}
    if not isinstance(event, dict) or set(event) != fields or not isinstance(event['identity'], dict):
        raise ValueError('Expected exact checkpoint fields')
    try:
        ident = Identity(**event['identity'])
    except TypeError as exc:
        raise ValueError('Invalid identity fields') from exc
    if not all(_text(v) for v in asdict(ident).values() if v is not None) or not any(
            valid_id(ident.commit, size) and valid_id(ident.tree, size) for size in (40, 64)):
        raise ValueError('Expected canonical identity with full pair')
    criteria = event['criteria']
    if not isinstance(criteria, dict) or not criteria or not all(
            _text(k) and v in ('PASS', 'NOT RUN', 'BLOCKED', 'FAIL') for k, v in criteria.items()):
        raise ValueError('Expected nonempty criteria and known verdicts')
    if ident.remaining_check not in criteria:
        raise ValueError('Unknown focus criterion')
    if not all(_text(event[k]) for k in ('cause', 'condition', 'method', 'evidence')) or (
            event['cause'] not in ROUTES or event['mode'] not in MODES):
        raise ValueError('Expected known cause, mode and concrete observations')
    if not isinstance(event['missing'], list) or not all(_text(v) for v in event['missing']):
        raise ValueError('Expected missing capability identifiers')
    return ident


def _key(identity):
    return identity.project, identity.board, identity.task, identity.epic, identity.workspace


def _effective(event):
    cause = event['cause']
    if cause in ('work', 'evidence', 'defect'):
        if event['mode'] == 'UNAVAILABLE' or event['missing']:
            cause = 'fixture'
        elif 'FAIL' in event['criteria'].values():
            cause = 'defect'
    return cause


def decide(event, history=()):
    """History is ordered, oldest first. Only the current candidate's observations count."""
    ident = _validate(event)
    criteria = event['criteria']
    remaining = sorted(k for k, v in criteria.items() if v != 'PASS')
    cause = _effective(event)
    action, reason, owner = ROUTES[cause]
    attempts = []
    seen = set()
    previous = None
    for old in history:
        prior = _validate(old)
        if _key(prior) != _key(ident) or prior.run in seen:
            raise ValueError('Unrelated history or duplicate run')
        seen.add(prior.run)
        if set(old['criteria']) != set(criteria):
            raise ValueError('Reconcile changed acceptance scope before routing')
        previous = prior
        if (prior.commit, prior.tree) != (ident.commit, ident.tree):
            attempts.clear()
        elif prior.remaining_check == ident.remaining_check and _effective(old) == cause:
            attempts.append(old)
    if ident.run in seen:
        raise ValueError('Run already checkpointed; reconcile instead of redispatch')
    if previous and (ident.commit, ident.tree) != (previous.commit, previous.tree):
        remaining = sorted(criteria)
        action, reason = 'REVALIDATE', 'coordination'
    elif not remaining:
        action, reason, owner = 'HANDOFF', None, 'orchestrator'
    elif criteria[ident.remaining_check] == 'PASS':
        raise ValueError('Focus on an outstanding criterion')
    elif attempts and (reason or cause == 'defect'):
        # Neither elapsed time, a new run nor unrelated PASSes resolve this wait.
        if cause == 'authority':
            action = 'AWAIT_DECISION'
        elif any((old['method'], old['condition'], old['mode'], sorted(old['missing'])) ==
                 (event['method'], event['condition'], event['mode'], sorted(event['missing']))
                 for old in attempts) or len(attempts) >= 2:
            action, reason = 'ESCALATE', 'coordination'
    return dict(action=action, owner=owner_for(reason) if reason else owner,
                wait_reason=reason, remaining=remaining, passed=len(criteria) - len(remaining),
                total=len(criteria), condition=event['condition'], check=ident.remaining_check,
                run=ident.run, evidence=event['evidence'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('--history', nargs='+', type=Path, default=[])
    parser.add_argument('--hermes', choices=('worker', 'managed', 'unsupported'))
    parser.add_argument('--worker-observation', type=Path, help='Reviewed live snapshot for a technical wait')
    args = parser.parse_args(argv)
    if args.worker_observation and args.hermes != 'worker':
        parser.error('--worker-observation requires --hermes worker')
    try:
        event = load(args.checkpoint)
        result = decide(event, [load(path) for path in args.history])
        if args.hermes:
            from integrations.hermes.coordination.routing import handoff
            observation = load(args.worker_observation) if args.worker_observation else None
            result['handoff'] = handoff(event, result, args.hermes, observation)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()