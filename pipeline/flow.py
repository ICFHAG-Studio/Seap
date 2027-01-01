"""Advisory workspace selection, cooperative write claims and evidence checks."""
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path


def workspace(reason, free, estimate, floor, reserved, count, limit):
    values = (free, estimate, floor, reserved, count, limit)
    if any(type(v) is not int or v < 0 for v in values):
        raise ValueError('Expected non-negative disk and count inputs')
    if reason == 'read':
        return 'READ_ONLY'
    if not estimate or free < floor + reserved + estimate:
        return 'WAIT'
    # The disk probe has no authoritative chain, branch or live owner evidence.
    if reason == 'assigned':
        return 'WAIT'
    if reason in ('ordinary', 'experiment', 'separate-revision', 'mandatory') and estimate and count < limit:
        return 'ISOLATE'
    return 'WAIT'


def path_key(path):
    parts = path.replace('\\', '/').casefold().split('/')
    if any(not p or p.endswith(('.', ' ')) or ':' in p or p == '.git' for p in parts):
        raise ValueError('Expected canonical repository-relative file or directory')
    return '/'.join(parts) + '/'


def attach(con, shared):
    if shared is not None:
        con.execute('ATTACH DATABASE ? AS repository', (str(shared),))


LOCAL_SCHEMA = {
    'claims': ('owner TEXT PRIMARY KEY, payload TEXT',
               (('owner', 'TEXT', 0, 1), ('payload', 'TEXT', 0, 0))),
}
SHARED_SCHEMA = {
    'active_claims': ('run TEXT PRIMARY KEY NOT NULL, owner TEXT NOT NULL, payload TEXT NOT NULL, '
                      'task_limit INTEGER NOT NULL',
                      (('run', 'TEXT', 1, 1), ('owner', 'TEXT', 1, 0), ('payload', 'TEXT', 1, 0),
                       ('task_limit', 'INTEGER', 1, 0))),
    'slots': ('name TEXT PRIMARY KEY, run TEXT', (('name', 'TEXT', 0, 1), ('run', 'TEXT', 0, 0))),
}


def validate_registry_schema(con, schema, tables):
    """Inspect an existing registry without initializing or repairing it."""
    for table, (_, expected) in tables.items():
        kind = con.execute(f'SELECT type FROM {schema}.sqlite_master WHERE name=?', (table,)).fetchone()
        columns = con.execute(f'PRAGMA {schema}.table_xinfo({table})').fetchall()
        if kind != ('table',) or tuple((name, datatype.upper(), required, pk)
                                      for _, name, datatype, required, _, pk, _ in columns) != expected:
            raise ValueError(f'Invalid claim registry schema: {schema}.{table}')


def prepare_registry(con, schema, path, tables):
    # SQLite may allocate page one in memory at BEGIN. Check the file under the
    # write lock so concurrent first use cannot race schema creation.
    if Path(path).stat().st_size == 0:
        for table, (definition, _) in tables.items():
            con.execute(f'CREATE TABLE {schema}.{table} ({definition})')
    else:
        validate_registry_schema(con, schema, tables)


def reserve(db, owner, tags, paths, resources, limit, *, base=None, run=None, shared=None, isolated=None,
            check_route=None, tickets=(), checkout=None):
    from . import resource_queue

    if not owner.strip() or not tags or not paths:
        raise ValueError('Unresolved owner, tags or paths')
    if any(not re.fullmatch('[a-z][a-z0-9_-]*', t) for t in tags + resources):
        raise ValueError('Invalid claim identifier')
    if shared is not None and not run:
        raise ValueError('Expected a run identifier for a shared claim')
    if tickets and (shared is None or not base):
        raise ValueError('Queue tickets require a shared Git claim with a recorded base')
    keys = [path_key(p) for p in paths]
    if isolated and shared is None:
        raise ValueError('Isolation requires a shared Git registry')
    payload = json.dumps([tags, keys, resources, base, run] + ([isolated] if isolated else []))
    with closing(sqlite3.connect(db)) as con, con:
        attach(con, shared)
        # Persist only DDL so a rejected first claim leaves inspectable, empty registries.
        con.execute('BEGIN IMMEDIATE')
        prepare_registry(con, 'main', db, LOCAL_SCHEMA)
        if shared is not None:
            prepare_registry(con, 'repository', shared, SHARED_SCHEMA)
        con.commit()

        con.execute('BEGIN IMMEDIATE')
        # Revalidate only after acquiring both write locks, before changing either registry.
        if check_route is not None:
            check_route()
        capacity = limit
        local = con.execute('SELECT owner, payload FROM claims').fetchall()
        if local and (isolated or any(len(json.loads(item)) == 6 for _, item in local)):
            raise ValueError('WAIT: checkout already reserved')
        if shared is None:
            rows = local
        else:
            active = con.execute('SELECT owner, payload, task_limit FROM repository.active_claims').fetchall()
            # A more permissive checkout cannot override an active writer's limit.
            capacity = min([limit] + [cap for _, _, cap in active])
            rows = [(other, record) for other, record, _ in active]
        if len(rows) >= capacity:
            raise ValueError('WAIT: capacity reached')
        if con.execute('SELECT 1 FROM claims WHERE owner=?', (owner,)).fetchone():
            raise ValueError(f'WAIT: held by {owner}')
        held_slots = set()
        for other, record in rows:
            prior = json.loads(record)
            areas, files, slots = prior[:3]
            if isolated and len(prior) == 6:
                if other == owner or set(isolated) & set(prior[5]):
                    raise ValueError(f'WAIT: held by {other}')
                held_slots.update(slots)
                continue
            overlap = any(x.startswith(y) or y.startswith(x) for x in keys for y in files)
            if overlap or set(tags) & set(areas) or (shared is None and set(resources) & set(slots)):
                raise ValueError(f'WAIT: held by {other}')
            held_slots.update(slots)
        if shared is not None:
            generations = resource_queue.check_claim(con, owner, resources, tickets, checkout, local)
            for slot in resources:
                if slot in held_slots or con.execute(
                        'SELECT 1 FROM repository.slots WHERE name=?', (slot,)).fetchone():
                    raise ValueError(f'WAIT: repository resource {slot}')
                con.execute('INSERT INTO repository.slots VALUES (?,?)', (slot, run))
            con.execute('INSERT INTO repository.active_claims VALUES (?,?,?,?)', (run, owner, payload, limit))
        con.execute('INSERT INTO claims VALUES (?,?)', (owner, payload))
        if shared is not None:
            resource_queue.consume(con, generations, run)


def claim_record(db, owner, run, remove=False, shared=None, *, project=None, process_exit=None):
    from . import resource_queue

    with closing(sqlite3.connect(db)) as con, con:
        attach(con, shared)
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT payload FROM claims WHERE owner=?', (owner,)).fetchone()
        if not row or len(record := json.loads(row[0])) not in (5, 6) or record[4] != run:
            raise ValueError('Unknown or stale claim')
        if remove:
            resources = set()
            if shared is not None:
                resources = resource_queue.managed(con, record[2])
                if resources:
                    resource_queue.record_release(con, db, project, owner, run, record, resources, process_exit)
                removed = con.execute('DELETE FROM repository.active_claims WHERE run=? AND owner=? AND payload=?',
                                      (run, owner, row[0])).rowcount
                count = con.execute('DELETE FROM repository.slots WHERE run=?', (run,)).rowcount
                if removed != 1 or count != len(record[2]):
                    raise ValueError('Shared claims changed; inspect before release')
            con.execute('DELETE FROM claims WHERE owner=?', (owner,))
            if resources:
                resource_queue.report_release(con, resources)
        return record[:5]


def release(db, owner, run=None, shared=None, *, project=None, process_exit=None):
    claim_record(db, owner, run, remove=True, shared=shared, project=project, process_exit=process_exit)


def names(items):
    return (isinstance(items, list) and bool(items)
            and all(isinstance(x, str) and x.strip() for x in items)
            and len(items) == len(set(items)))


def load(path):
    return decode_json(path.read_text(encoding='utf-8-sig'))


def decode_json(text):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError('Duplicate JSON key')
        return obj
    return json.loads(text, object_pairs_hook=unique)


def pin(plan):
    from .config import digest
    return digest(json.dumps(plan, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())


def valid_id(value, size):
    return (isinstance(value, str) and len(value) == size and bool(value.strip('0'))
            and bool(re.fullmatch('[0-9a-f]+', value)))


def scenarios(plan):
    fields = {'schema', 'commit', 'tree', 'engine', 'target', 'tasks', 'interactions'}
    if (not isinstance(plan, dict) or set(plan) - {'ue'} != fields
            or type(plan['schema']) is not int or plan['schema'] != 1):
        raise ValueError('Expected a schema 1 verification plan')
    if not any(all(valid_id(plan[k], n) for k in ('commit', 'tree')) for n in (40, 64)):
        raise ValueError('Missing candidate commit or tree')
    tasks, joint = plan['tasks'], plan['interactions']
    if not all(names([plan[k]]) for k in ('engine', 'target')) or not isinstance(tasks, dict) or not names(list(tasks)):
        raise ValueError('Expected target, engine and task map')
    if 'ue' in plan:
        from .ue_identity import descriptor_parts
        ue = plan['ue']
        if (not isinstance(ue, dict) or ue.keys() != {'descriptor', 'descriptor_sha256', 'engine_association'}
                or not valid_id(ue['descriptor_sha256'], 64)
                or not (ue['engine_association'] is None or isinstance(ue['engine_association'], str))):
            raise ValueError('Expected UE descriptor path, SHA-256 and EngineAssociation')
        descriptor_parts(ue['descriptor'])
    if not all(names(items) for items in tasks.values()) or not (names(joint) or (len(tasks) == 1 and joint == [])):
        raise ValueError('Require scenarios per task and interactions for groups')
    required = [item for items in tasks.values() for item in items] + joint
    if not names(required):
        raise ValueError('Give each check a distinct identifier')
    return set(required)


def assess(plan, data, *, expected=None):
    try:
        required = scenarios(plan)
    except ValueError as exc:
        return 'BLOCKED', str(exc)
    if not isinstance(data, dict) or set(data) - {'review', 'ready', 'build', 'qa', 'results', 'incidents'}:
        return 'BLOCKED', 'Invalid evidence fields; requirements belong to the plan'
    if not names(data.get('ready')) or set(data['ready']) != set(plan['tasks']):
        return 'BLOCKED', 'Group incomplete or changed'
    key = expected or pin(plan)
    if data.get('review') != dict(plan=key, verdict='APPROVE'):
        return 'BLOCKED', 'Missing approval for this plan'
    build = data.get('build')
    if not isinstance(build, dict) or build.get('plan') != key:
        return 'BLOCKED', 'Missing or stale build identity'
    identity = {field: plan[field] for field in ('engine', 'target')}
    if any(build.get(k) != v for k, v in identity.items()):
        return 'BLOCKED', 'Build engine or target missing or different from plan'
    if 'ue' in plan:
        if build.get('ue') != plan['ue']:
            return 'BLOCKED', 'Build UE descriptor identity missing or different from plan'
        identity['ue'] = plan['ue']
    elif 'ue' in build:
        return 'BLOCKED', 'Unexpected UE identity for a generic plan'
    if build.get('status') == 'FAIL':
        return 'FAIL', 'Build failed'
    binary = build.get('binary')
    if build != dict(plan=key, status='PASS', binary=binary, **identity) or not valid_id(binary, 64):
        return 'BLOCKED', 'Need successful build and binary SHA-256'
    qa_identity = identity if 'ue' in plan else {}
    if data.get('qa') != dict(plan=key, binary=binary, **qa_identity):
        return 'BLOCKED', 'QA plan, loaded binary or observed identity mismatch'
    incidents, results = data.get('incidents'), data.get('results')
    entries = incidents if isinstance(incidents, list) else []
    described = sum(isinstance(item, str) and bool(item.strip()) for item in entries)
    missing_shape = not isinstance(incidents, list) or described != len(entries) or not isinstance(results, dict)
    unexpected_checks = isinstance(results, dict) and bool(results.keys() - required)
    invalid_status = isinstance(results, dict) and any(
        status not in ('PASS', 'NOT RUN', 'FAIL') for status in results.values())
    if described or (isinstance(results, dict) and any(results.get(k) == 'FAIL' for k in required)):
        incomplete = missing_shape or unexpected_checks or invalid_status
        detail = '; incomplete report: supply incidents and scenario results for the plan' if incomplete else ''
        failed = sorted(k for k in required if isinstance(results, dict) and results.get(k) == 'FAIL')
        skipped = sorted(k for k in required if isinstance(results, dict) and
                         (k not in results or results[k] == 'NOT RUN'))
        if failed:
            detail += '; failed: ' + ', '.join(failed)
        if skipped:
            detail += '; not run: ' + ', '.join(skipped)
        return 'FAIL', 'Runtime incident or failed check' + detail
    if unexpected_checks:
        return 'BLOCKED', 'Unexpected scenario outside the plan'
    if missing_shape:
        return 'BLOCKED', 'Supply incidents and scenario results'
    if invalid_status or 'FAIL' in results.values():
        return 'BLOCKED', 'Unexpected scenario or status'
    missing = sorted(k for k in required if results.get(k) != 'PASS')
    if missing:
        return 'NOT RUN', ', '.join(missing)
    return 'PASS', 'Supplied evidence matches the plan; not proof of execution'


def verify(data, plan=None):
    return assess(plan, data)[0]
