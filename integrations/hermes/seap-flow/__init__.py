"""Hermes entry point. Only an explicit local enrollment enables board actions."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from threading import RLock


SCHEMA = {
    'name': 'seap_flow',
    'description': ('Technical wait: preview or request with an absolute checkpoint and history. '
                    'If next_action=request, release resources, then request with the same inputs and resources_released=true. '
                    'After the independent resolver accepts, park with the same inputs. '
                    'Resolver: accept, then resolve after verification and source exit.'),
    'parameters': {'type': 'object', 'required': ['action'], 'additionalProperties': False,
                   'properties': {
                       'action': {'type': 'string', 'enum': ['preview', 'request', 'accept', 'park', 'resolve']},
                       'checkpoint': {'type': 'string'},
                       'history': {'type': 'array', 'items': {'type': 'string'}},
                       'resources_released': {'type': 'boolean'},
                       'verified': {'type': 'boolean'},
                       'answer': {'type': 'string'}, 'evidence': {'type': 'string'}}}}


def verify_router(root, expected):
    """Do not import the code being checked to calculate its own fingerprint."""
    entries = []
    files = [root / 'install.py']
    for folder in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
        files.extend(p for p in sorted((root / folder).rglob('*'), key=lambda p: p.as_posix())
                     if p.is_file() and p.suffix in {'.py', '.toml', '.md', '.json', '.ignore', '.in', '.example'})
    for file in files:
        if file.resolve(strict=True) != file or file.is_symlink():
            raise ValueError('Unexpected router path')
        digest = sha256(file.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
        entries.append(file.relative_to(root).as_posix() + ':' + digest)
    if sha256('\n'.join(entries).encode()).hexdigest() != expected:
        raise ValueError('Routing installation changed; no import or transition')


def register(ctx):
    # Only a trusted launcher can supply this process-local service. Never load
    # a Python path, factory name or policy from a checkpoint or enrollment.
    authority = getattr(ctx, 'seap_transition_authority', None)
    register_trusted(ctx, authority if callable(authority) else None)


def register_trusted(ctx, authority):
    path = Path(__file__).with_name('enrollment.json')

    def read_enrollment():
        def unique(pairs):
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError('Duplicate enrollment key')
            return result

        if not path.exists():
            return None
        with path.open('rb') as stream:
            raw = stream.read(262145)
        if len(raw) > 262144:
            raise ValueError('Enrollment too large')
        result = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique)
        if not isinstance(result, dict):
            raise ValueError('Expected enrollment object')
        return result

    config = read_enrollment()
    team = bool(config and authority is None and config.get('mode') == 'team_worker'
                and isinstance(config.get('team'), dict) and 'local' not in config)
    local = bool(config and authority is None and config.get('mode') == 'local_worker'
                 and isinstance(config.get('local'), dict))
    successor = bool(local and 'after_run' in config['local'] and 'run' not in config['local'])
    ambiguous = bool(local and 'after_run' in config['local'] and 'run' in config['local'])
    active = team or local or bool(callable(authority) and config and config.get('mode') == 'worker')

    def owns():
        from agent.delegation_context import owned_kanban_task
        task = owned_kanban_task()
        try:
            if not (config and task and os.getenv('HERMES_SESSION_SOURCE') == 'kanban'
                    and os.getenv('HERMES_PROFILE') == config['profile']
                    and os.getenv('HERMES_KANBAN_BOARD') == config['board']
                    and os.getenv('HERMES_KANBAN_DB')
                    and Path(os.environ['HERMES_KANBAN_DB']).resolve() == Path(config['database'])):
                return False
            if team:
                return (task == os.getenv('HERMES_KANBAN_TASK') and config['profile'] in config['roles']
                        and not os.getenv('HERMES_KANBAN_GOAL_MODE'))
            if not local:
                return True
            if ambiguous or os.getenv('HERMES_KANBAN_GOAL_MODE'):
                return False
            scope = config['local']
            return (config['profile'] == scope.get('resolver') or
                    (config['profile'] == 'qa_engineer' and task == scope.get('task')
                     and (successor or os.getenv('HERMES_KANBAN_RUN_ID') == str(scope.get('run')))))
        except (KeyError, OSError, TypeError, ValueError, RuntimeError):
            return False

    pending = set()
    scheduled = set()
    proposed = set()
    manually_stopped = {}
    guarded = set()

    def file_key():
        return (os.getenv('HERMES_KANBAN_TASK'), os.getenv('HERMES_KANBAN_RUN_ID'),
                os.getenv('HERMES_KANBAN_CLAIM_LOCK'), os.getpid())

    def evidence_worker():
        if team:
            return os.getenv('HERMES_KANBAN_TASK') in config.get('evidence_roots', {})
        return local and config['profile'] == 'qa_engineer' and config['local'].get('evidence_only')

    lock = RLock()

    @contextmanager
    def session():
        # Keep tool and hook calls from interleaving this registration's sys.path changes.
        with lock:
            if (team or local) and read_enrollment() != config:
                raise ValueError('Local enrollment changed; restart the worker')
            root = Path(config['router']).resolve(strict=True)
            verify_router(root, config['distribution'])
            # The frozen verification checkout is never a source of router modules.
            for name in ('pipeline', 'integrations'):
                if name in sys.modules and any(Path(p).resolve() != root / name for p in sys.modules[name].__path__):
                    raise RuntimeError('Mixed controller imports; restart the worker')
            sys.path.insert(0, str(root))
            try:
                from integrations.hermes.coordination.runtime import Session, Worker
                from pipeline.config import distribution
                distribution(config['distribution'])
                worker = Worker(os.environ['HERMES_KANBAN_TASK'], int(os.environ['HERMES_KANBAN_RUN_ID']),
                                os.environ['HERMES_KANBAN_CLAIM_LOCK'], config['profile'])
                if team:
                    from integrations.hermes.coordination.team import TeamSession
                    yield TeamSession({k: v for k, v in config.items() if k != 'evidence_roots'}, worker), worker
                else:
                    yield Session(config, worker, authority=authority if active else None), worker
            finally:
                sys.path.remove(str(root))

    def available():
        if not owns():
            return False
        if not team and not successor and not evidence_worker():
            return True
        try:
            with session() as (current, _):
                if team:
                    if not current.available():
                        return False
                    if evidence_worker():
                        guarded.add(file_key())
                    return True
                if evidence_worker():
                    if not current.source_scope():
                        return False
                    guarded.add(file_key())
                    return True
                return current.successor_scope()
        except Exception:
            return False

    def handle(args, **kwargs):
        if not owns():
            return json.dumps({'error': 'No enrolled worker'})
        try:
            if not active and args.get('action') != 'preview':
                raise RuntimeError('Preview only: no trusted transition authority')
            with session() as (current, worker):
                if team and args.get('action') == 'request' and current.available():
                    proposed.add(file_key())
                result = current.invoke(args)
                if not active:
                    result['preview_only'] = True
                elif ((args.get('action') == 'park' or ((local or team) and args.get('action') == 'request'
                       and result.get('delivery') == 'QUEUED')) and result.get('status') == 'scheduled'
                      and result.get('event') and owns() and os.getenv('HERMES_KANBAN_TASK') == worker.task
                      and os.getenv('HERMES_KANBAN_RUN_ID') == str(worker.run)):
                    # A dispatcher worker owns one dedicated interpreter. Never set this on a preview or refusal.
                    os.environ['HERMES_KANBAN_STOP_NUDGE'] = '0'
                key = (worker.task, str(worker.run), worker.claim, os.getpid())
                if (team or local) and result.get('status') == 'scheduled' and result.get('event'):
                    scheduled.add(key)
                if result.get('status') == 'QUEUED' or result.get('handoff', {}).get('request'):
                    pending.add(key)
                elif local and args.get('action') == 'preview' and result.get('next_action') == 'request':
                    proposed.add(key)
                return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({'error': str(exc), 'operation': 'KEEP_HOLD', 'block_allowed': False})

    def stop_undelivered(key, args):
        reason = args.get('reason')
        if key not in manually_stopped and isinstance(reason, str) and reason.strip():
            try:
                with session() as (current, _):
                    manually_stopped[key] = current.manual_stop()
            except Exception:
                pass  # No terminal claim if enrollment, ownership, release or readback failed.
        if key not in manually_stopped:
            return {'action': 'block', 'message': (
                'SEAP: stop unsafe work. Manual schedule not confirmed. Keep the worker open, verify resource release '
                'and reconcile with the coordinator. If still running, use seap_flow action=request for a verified '
                'technical wait. Do not resume or clean up.')}
        event = manually_stopped[key]
        return {'action': 'block', 'message': (
            f'SEAP: native tool denied. This run entered a manual scheduled hold with no timer (event {event}). '
            'No technical request was delivered or accepted. Report the hold to the coordinator and exit without '
            'another terminal call. Only the coordinator may reconcile and explicitly unblock.')}

    def veto(tool_name='', args=None, **kwargs):
        if tool_name not in ('kanban_block', 'kanban_schedule', 'write_file', 'patch') or not owns():
            return None
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return None
        if os.getenv('HERMES_KANBAN_GOAL_MODE'):
            return None
        if tool_name in ('write_file', 'patch'):
            if not evidence_worker():
                return None
            key = file_key()
            refused = {'action': 'block', 'message': 'SEAP: cannot verify the QA evidence directory. Stop writing and contact the coordinator.'}
            try:
                with session() as (current, _):
                    if not (current.available() if team else current.source_scope()):
                        return refused if team or key in guarded else None
                    guarded.add(key)
            except Exception:
                return refused if team or key in guarded else None
            try:
                if team:
                    root = Path(config['evidence_roots'][key[0]])
                    workspace = Path(os.environ['HERMES_KANBAN_WORKSPACE']).resolve(strict=True)
                    if workspace not in root.parents or Path(config['project']) not in workspace.parents:
                        return refused
                else:
                    scope = config['local']
                    root = Path(scope.get('evidence_root', scope['assigned']['path']))
                dest = Path(args['path'])
                if (not args.get('patch') and dest.is_absolute() and '..' not in dest.parts
                        and root.is_dir() and root.resolve(strict=True) == root
                        and root in dest.parents and dest.resolve() == dest and not dest.is_symlink()):
                    return None
            except (KeyError, OSError, TypeError, ValueError, RuntimeError):
                pass
            return {'action': 'block', 'message': 'SEAP: use one absolute path inside the approved QA evidence directory. Do not rely on the terminal working directory.'}
        task = os.environ['HERMES_KANBAN_TASK'].strip()
        target = args.get('task_id')
        if target is not None and str(target).strip() not in ('', task):
            return None
        key = (task, os.getenv('HERMES_KANBAN_RUN_ID'), os.getenv('HERMES_KANBAN_CLAIM_LOCK'), os.getpid())
        with lock:
            if key in scheduled:
                return {'action': 'block', 'message': 'SEAP: request queued and this run scheduled. Report the wait and exit without another terminal call.'}
            if team:
                if key in pending:
                    return {'action': 'block', 'message': 'SEAP: already scheduled. Exit without another terminal call.'}
                if (tool_name == 'kanban_block' and args.get('board') in (None, '', config['board'])
                        and (key in proposed or args.get('kind') == 'capability')):
                    return stop_undelivered(key, args)
                return None
            if args.get('board') not in (None, '', config['board']):
                # Hermes may resolve explicit board arguments through the worker's DB pin.
                if key in proposed or key in pending:
                    return {'action': 'block', 'message': 'SEAP: board argument does not match the enrolled worker. No transition attempted.'}
                return None
            # A confirmed request survives loss of the router or enrollment in this worker.
            # This only denies a conflicting action; it never authorizes a transition.
            if key in pending:
                return {'action': 'block', 'message': 'SEAP: pending request. Park after acceptance or reconcile with the coordinator.'}
            if key in manually_stopped or (key in proposed and tool_name == 'kanban_block'):
                return stop_undelivered(key, args)
            if not (tool_name == 'kanban_block' and args.get('kind') == 'capability'):
                return None
            try:
                source = Path(os.environ['HERMES_KANBAN_WORKSPACE']).resolve(strict=True)
                if not source.is_relative_to(Path(config['project'])) or (local and config['profile'] != 'qa_engineer'):
                    return None
                with session() as (current, _):
                    if not current.source_scope():
                        return None
                    if local:
                        return stop_undelivered(key, args)
            except Exception:
                # A failed scope proof is not a license to veto another worker or card.
                return None
            return {'action': 'block', 'message': 'SEAP: use seap_flow request for technical waits; for a reserved human decision record the exact limit and ask the coordinator.'}

    schema = SCHEMA
    if team:
        schema = json.loads(json.dumps(SCHEMA))
        schema['description'] = ('Choose another enrolled specialist. Omit resolver only if the orchestrator is enrolled and is not you. '
            'Use request with question, condition, evidence and resources_released=true. '
            'On scheduled, exit immediately. Never wait for acknowledgement. '
            'On the decision card use resolve with verified=true, answer and evidence.')
        props = schema['parameters']['properties']
        props.pop('checkpoint')
        props.pop('history')
        props['action']['enum'] = ['request', 'resolve']
        props.update(question={'type': 'string'}, condition={'type': 'string'},
                     resolver={'type': 'string', 'enum': [r for r in config['roles'] if r != config['profile']]})
    if active:
        if local:
            schema = json.loads(json.dumps(SCHEMA))
            schema['description'] = ('Preview with the checkpoint and history. Release resources and request '
                'with resources_released=true. Exit on scheduled. The resolver verifies the answer and calls '
                'resolve after the sender exits. Acceptance is optional.')
            schema['parameters']['properties']['action']['enum'] = ['preview', 'request', 'accept', 'resolve']
        ctx.register_hook('pre_tool_call', veto)
    else:
        schema = json.loads(json.dumps(SCHEMA))
        schema['description'] = 'Preview a technical wait. No dispatch, acceptance or board changes.'
        schema['parameters']['properties']['action']['enum'] = ['preview']
    ctx.register_tool(name='seap_flow', toolset='seap-flow', schema=schema, handler=handle, check_fn=available)
