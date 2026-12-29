"""Opt-in FIFO over the shared claim registry; no dispatcher or lease expiry.

A committed request permanently opts its resource into the queue. Request rows
are retained, so their sequence is a stable generation and ticket IDs cannot
be reused. The outbox is append-only; consumers keep their own event cursor and
must re-check readiness, then use an actual claim to acquire the resource.
"""
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .flow import SHARED_SCHEMA, prepare_registry, validate_registry_schema


QUEUE_SCHEMA = {
    'seap_queue_requests': (
        'generation INTEGER PRIMARY KEY, ticket TEXT NOT NULL UNIQUE, owner TEXT NOT NULL, '
        'resource TEXT NOT NULL, checkout TEXT NOT NULL, state TEXT NOT NULL '
        "CHECK(state IN ('pending', 'claimed', 'cancelled')), run TEXT, "
        "CHECK((state = 'claimed') = (run IS NOT NULL))",
        (('generation', 'INTEGER', 0, 1), ('ticket', 'TEXT', 1, 0), ('owner', 'TEXT', 1, 0),
         ('resource', 'TEXT', 1, 0), ('checkout', 'TEXT', 1, 0), ('state', 'TEXT', 1, 0), ('run', 'TEXT', 0, 0))),
    'seap_queue_events': (
        'id INTEGER PRIMARY KEY AUTOINCREMENT, generation INTEGER NOT NULL UNIQUE',
        (('id', 'INTEGER', 0, 1), ('generation', 'INTEGER', 1, 0))),
    'seap_queue_releases': (
        'run TEXT PRIMARY KEY NOT NULL, owner TEXT NOT NULL, checkout TEXT NOT NULL, '
        'resources TEXT NOT NULL, process_exit TEXT NOT NULL, audit TEXT NOT NULL',
        (('run', 'TEXT', 1, 1), ('owner', 'TEXT', 1, 0), ('checkout', 'TEXT', 1, 0),
         ('resources', 'TEXT', 1, 0), ('process_exit', 'TEXT', 1, 0), ('audit', 'TEXT', 1, 0))),
}


def enabled(con, schema):
    present = con.execute(f'SELECT 1 FROM {schema}.sqlite_master WHERE name IN (?,?,?)',
                          tuple(QUEUE_SCHEMA)).fetchone()
    if present:
        validate_registry_schema(con, schema, QUEUE_SCHEMA)
    return bool(present)


def require_durable(con, *schemas):
    # SQLite's attached-database super-journal requires a file-backed main and
    # on-disk rollback journals (not WAL, OFF or MEMORY) on participating files.
    paths = {schema: path for _, schema, path in con.execute('PRAGMA database_list')}
    for schema in schemas:
        journal, = con.execute(f'PRAGMA {schema}.journal_mode').fetchone()
        sync, = con.execute(f'PRAGMA {schema}.synchronous').fetchone()
        if not paths.get(schema) or journal not in ('delete', 'truncate', 'persist') or sync < 2:
            raise ValueError('Resource queue requires file-backed SQLite rollback journals and full sync')


def _identity(ticket, owner, resource):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', ticket):
        raise ValueError('Invalid queue ticket (use 1-128 ASCII letters, digits, dots, underscores or hyphens)')
    if not owner.strip() or len(owner) > 256 or any(ord(c) < 32 for c in owner):
        raise ValueError('Expected a nonempty queue owner without control characters (max 256 characters)')
    if not re.fullmatch(r'[a-z][a-z0-9_-]*', resource):
        raise ValueError('Invalid queue resource')


@contextmanager
def _open(shared, *, apply=False, initialize=False):
    shared = shared.absolute()
    uri = shared.as_uri() + ('?mode=rwc' if initialize else '?mode=rw' if apply else '?mode=ro')
    if not initialize and not shared.exists():
        yield None, False
        return
    with closing(sqlite3.connect(uri, uri=True)) as con, con:
        con.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        if initialize:
            require_durable(con, 'main')
            prepare_registry(con, 'main', shared, SHARED_SCHEMA)
        present = enabled(con, 'main')
        if present:
            validate_registry_schema(con, 'main', SHARED_SCHEMA)
            if apply:
                require_durable(con, 'main')
        elif initialize:
            for name, (definition, _) in QUEUE_SCHEMA.items():
                con.execute(f'CREATE TABLE main.{name} ({definition})')
            con.execute('CREATE INDEX main.seap_queue_fifo ON seap_queue_requests (resource, state, generation)')
            present = True
        yield con, present


def _held(con, schema):
    held = {name for name, in con.execute(f'SELECT name FROM {schema}.slots')}
    for payload, in con.execute(f'SELECT payload FROM {schema}.active_claims'):
        held.update(json.loads(payload)[2])
    return held


def _head(con, schema, resource):
    row = con.execute(f'SELECT generation FROM {schema}.seap_queue_requests '
                      "WHERE resource=? AND state='pending' ORDER BY generation LIMIT 1", (resource,)).fetchone()
    return row[0] if row else None


def _request(con, schema, ticket):
    return con.execute(f'SELECT generation, owner, resource, checkout, state, run '
                       f'FROM {schema}.seap_queue_requests WHERE ticket=?', (ticket,)).fetchone()


def _ready(con, schema, row):
    generation, _, resource, _, state, _ = row
    return (state == 'pending' and _head(con, schema, resource) == generation
            and resource not in _held(con, schema))


def ready(shared: Path, ticket: str, owner: str, resource: str) -> bool:
    """Read-only snapshot: matching pending ticket is FIFO head and slot is free.

    Not a reservation: revalidate by claiming. Missing/unmanaged returns False;
    invalid input and registry/I/O errors propagate (never authorize on error).
    """
    _identity(ticket, owner, resource)
    with _open(shared) as (con, present):
        row = _request(con, 'main', ticket) if present else None
        return bool(row and row[1:3] == (owner, resource) and _ready(con, 'main', row))


def _emit(con, schema, resources):
    heads = []
    held = _held(con, schema)
    for resource in sorted(set(resources) - held):
        generation = _head(con, schema, resource)
        if generation is not None and not con.execute(
                f'SELECT 1 FROM {schema}.seap_queue_events WHERE generation=?', (generation,)).fetchone():
            heads.append(generation)
    for generation in sorted(heads):
        con.execute(f'INSERT INTO {schema}.seap_queue_events (generation) VALUES (?)', (generation,))


def request(shared, ticket, owner, resource, checkout, *, apply=False, cancel=False):
    _identity(ticket, owner, resource)
    if not checkout:
        raise ValueError('Expected an original queue checkout')
    with _open(shared, apply=apply, initialize=apply and not cancel) as (con, present):
        row = _request(con, 'main', ticket) if present else None
        if row and row[1:4] != (owner, resource, checkout):
            raise ValueError('Queue ticket already belongs to a different request')
        if cancel and (not row or row[4] == 'claimed'):
            raise ValueError('Cannot cancel an unknown or consumed queue ticket')
        if apply:
            if not row:
                con.execute('INSERT INTO seap_queue_requests (ticket, owner, resource, checkout, state) '
                            "VALUES (?,?,?,?,'pending')", (ticket, owner, resource, checkout))
            elif cancel and row[4] == 'pending':
                con.execute("UPDATE seap_queue_requests SET state='cancelled' WHERE ticket=?", (ticket,))
            _emit(con, 'main', [resource])
            row = _request(con, 'main', ticket)
        return dict(mode='apply' if apply else 'preview', action='cancel' if cancel else 'request',
                    ticket=ticket, owner=owner, resource=resource, checkout=checkout,
                    generation=row[0] if row else None, state=row[4] if row else 'absent',
                    run=row[5] if row else None, ready=bool(row and _ready(con, 'main', row)))


def events(shared: Path, *, after: int = 0, limit: int = 100) -> list[dict]:
    """Read retained head-ready events by ascending ID, strictly after cursor."""
    if type(after) is not int or not 0 <= after < 2**63 or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Expected a nonnegative event cursor and a page size from 1 to 1000')
    with _open(shared) as (con, present):
        if not present:
            return []
        return [dict(id=event, kind='head-ready', generation=generation, ticket=ticket,
                     owner=owner, resource=resource, checkout=checkout)
                for event, generation, ticket, owner, resource, checkout in con.execute(
                    'SELECT e.id, e.generation, q.ticket, q.owner, q.resource, q.checkout '
                    'FROM seap_queue_events e JOIN seap_queue_requests q USING (generation) '
                    'WHERE e.id>? ORDER BY e.id LIMIT ?', (after, limit))]


def reconcile(shared, *, apply=False):
    """Recompute missing outbox entries, never release or advance a live claim."""
    with _open(shared, apply=apply) as (con, present):
        missing = []
        if present:
            # Compute exactly the apply result in preview without issuing writes.
            held = _held(con, 'main')
            missing = [generation for resource, generation in con.execute(
                "SELECT resource, MIN(generation) FROM seap_queue_requests WHERE state='pending' "
                'GROUP BY resource HAVING MIN(generation) NOT IN (SELECT generation FROM seap_queue_events) '
                'ORDER BY MIN(generation)') if resource not in held]
            if apply:
                con.executemany('INSERT INTO seap_queue_events (generation) VALUES (?)', [(g,) for g in missing])
        return dict(mode='apply' if apply else 'preview', missing_generations=missing)


def managed(con, resources):
    if not enabled(con, 'repository'):
        return set()
    return {resource for resource in resources if con.execute(
        'SELECT 1 FROM repository.seap_queue_requests WHERE resource=? LIMIT 1', (resource,)).fetchone()}


def check_claim(con, owner, resources, tickets, checkout, local_claims):
    """Under the attached write lock, return exactly the generations to consume."""
    local_resources = {slot for _, payload in local_claims for slot in json.loads(payload)[2]}
    managed_slots = managed(con, local_resources.union(resources))
    required = managed_slots.intersection(resources)
    # Managed release audits the entire checkout, not just the other claims' scopes.
    if local_claims and (required or managed_slots.intersection(local_resources)):
        raise ValueError('WAIT: managed resource requires an exclusive checkout claim')
    if not tickets:
        if required:
            raise ValueError('WAIT: queue ticket required for ' + ', '.join(sorted(required)))
        return []
    if not required or not checkout or len(tickets) != len(set(tickets)):
        raise ValueError('Expected one distinct queue ticket per managed claim resource')
    require_durable(con, 'main', 'repository')
    selected = {}
    for ticket in tickets:
        row = _request(con, 'repository', ticket)
        if (not row or row[1] != owner or row[2] not in required or row[3] != checkout or row[2] in selected):
            raise ValueError('Queue ticket does not match claim owner, resource or checkout')
        if not _ready(con, 'repository', row):
            raise ValueError('WAIT: stale or not-ready queue ticket; inspect and retry if still pending')
        selected[row[2]] = row[0]
    if set(selected) != required:
        raise ValueError('WAIT: queue ticket required for ' + ', '.join(sorted(required - set(selected))))
    return tuple(selected.values())


def consume(con, generations, run):
    for generation in generations:
        if con.execute("UPDATE repository.seap_queue_requests SET state='claimed', run=? "
                       "WHERE generation=? AND state='pending'", (run, generation)).rowcount != 1:
            raise ValueError('Stale queue ticket; inspect and retry')


def record_release(con, db, project, owner, run, claim, resources, process_exit):
    from .candidate import audit

    require_durable(con, 'main', 'repository')
    if (not isinstance(process_exit, str) or not process_exit.strip() or len(process_exit) > 1024
            or any(ord(c) < 32 for c in process_exit)):
        raise ValueError('Managed release requires --process-exit with a coordinator-observed exit reference')
    if project is None or db.absolute() != project / '.seap/state/claims.db':
        raise ValueError('Managed release requires the original checkout for audit')
    result = audit(project, claim[3], claim[1])
    if result['unexpected']:
        raise ValueError('Managed release audit found unexpected paths; inspect with audit before retrying')
    con.execute('INSERT INTO repository.seap_queue_releases VALUES (?,?,?,?,?,?)',
                (run, owner, str(project), json.dumps(sorted(resources)), process_exit, json.dumps(result)))


def report_release(con, resources):
    _emit(con, 'repository', resources)
