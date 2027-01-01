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
    local = bool(config and authority is None and config.get('mode') == 'local_worker'
                 and isinstance(config.get('local'), dict))
    successor = bool(local and 'after_run' in config['local'] and 'run' not in config['local'])
    ambiguous = bool(local and 'after_run' in config['local'] and 'run' in config['local'])
    active = local or bool(callable(authority) and config and config.get('mode') == 'worker')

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
    lock = RLock()

    @contextmanager
    def session():
        # Keep tool and hook calls from interleaving this registration's sys.path changes.
        with lock:
            if local and read_enrollment() != config:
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
                yield Session(config, worker, authority=authority if active else None), worker
            finally:
                sys.path.remove(str(root))

    def available():
        if not owns():
            return False
        if not successor:
            return True
        try:
            with session() as (current, _):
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
                result = current.invoke(args)
                if not active:
                    result['preview_only'] = True
                elif (args.get('action') == 'park' and result.get('status') == 'scheduled'
                      and result.get('event') and owns() and os.getenv('HERMES_KANBAN_TASK') == worker.task
                      and os.getenv('HERMES_KANBAN_RUN_ID') == str(worker.run)):
                    # A dispatcher worker owns one dedicated interpreter. Never set this on a preview or refusal.
                    os.environ['HERMES_KANBAN_STOP_NUDGE'] = '0'
                if result.get('status') == 'QUEUED' or result.get('handoff', {}).get('request'):
                    pending.add((worker.task, str(worker.run), worker.claim, os.getpid()))
                return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({'error': str(exc), 'operation': 'KEEP_HOLD', 'block_allowed': False})

    def veto(tool_name='', args=None, **kwargs):
        if tool_name not in ('kanban_block', 'kanban_schedule') or not owns():
            return None
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return None
        if os.getenv('HERMES_KANBAN_GOAL_MODE'):
            return None
        task = os.environ['HERMES_KANBAN_TASK'].strip()
        target = args.get('task_id')
        if target is not None and str(target).strip() not in ('', task):
            return None
        key = (task, os.getenv('HERMES_KANBAN_RUN_ID'), os.getenv('HERMES_KANBAN_CLAIM_LOCK'), os.getpid())
        # A confirmed request survives loss of the router or enrollment in this worker.
        # This only denies a conflicting action; it never authorizes a transition.
        if key in pending:
            return {'action': 'block', 'message': 'SEAP: pending request. Park after acceptance or reconcile with the coordinator.'}
        if not (tool_name == 'kanban_block' and args.get('kind') == 'capability'):
            return None
        try:
            source = Path(os.environ['HERMES_KANBAN_WORKSPACE']).resolve(strict=True)
            if not source.is_relative_to(Path(config['project'])) or (local and config['profile'] != 'qa_engineer'):
                return None
            with session() as (current, _):
                if not current.source_scope():
                    return None
        except Exception:
            # A failed scope proof is not a license to veto another worker or card.
            return None
        return {'action': 'block', 'message': 'SEAP: use seap_flow request for technical waits; for a reserved human decision record the exact limit and ask the coordinator.'}

    schema = SCHEMA
    if active:
        ctx.register_hook('pre_tool_call', veto)
    else:
        schema = json.loads(json.dumps(SCHEMA))
        schema['description'] = 'Preview a technical wait. No dispatch, acceptance or board changes.'
        schema['parameters']['properties']['action']['enum'] = ['preview']
    ctx.register_tool(name='seap_flow', toolset='seap-flow', schema=schema, handler=handle, check_fn=available)
