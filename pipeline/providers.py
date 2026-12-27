"""Explicit workflow provider selection; never probes or invokes a host."""
import stat
import tomllib

from .config import ROOT, plain

VERSION = 1
AREAS = ('task_management', 'delegation', 'workspace', 'verification')
DEFAULT = 'pipeline/defaults/providers.toml'
PROJECT = '.seap/providers.toml'
HARNESSES = {'hermes': 'integrations/hermes/providers.toml'}

SEAP = {
    'task_management': ('MANUAL', 'Record task scope, readiness and evidence in the existing issue or handoff '
                        'per docs/handoff.md; SEAP does not maintain a task queue.'),
    'delegation': ('MANUAL', 'Hand off manually to a named owner with scope, checks and evidence '
                   'per docs/handoff.md; SEAP does not dispatch workers.'),
    'workspace': ('AVAILABLE', 'Run workspace for planning and claim for cooperative reservations; '
                  'use audit and release with the original run ID.'),
    'verification': ('AVAILABLE', 'Use pin, record the fingerprint independently, then run verify '
                     'with observed build and QA evidence.'),
}
HERMES = {
    'task_management': 'Hand off to the Hermes Kanban adapter in the host; confirm the board, live tool access and authority there.',
    'delegation': 'Hand off to the Hermes delegate_task adapter in the host; confirm live tool access, scope and authority there.',
}


def checked_project(path):
    if '..' in path.parts:
        raise ValueError('Use an explicit project path without parent traversal')
    path = path.absolute()
    for parent in (*reversed(path.parents), path):
        if not plain(parent).is_dir():
            raise ValueError(f'Not a directory: {parent}')
    return path.resolve(strict=True)


def _layer(root, name, *, project=False):
    path = root
    parts = name.split('/')
    for part in parts[:-1]:
        path = plain(path / part)
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            if project:
                return {}, None
            raise
        if not stat.S_ISDIR(mode):
            raise ValueError(f'Not a directory: {path}')
    path = plain(path / parts[-1])
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        if project:
            return {}, None
        raise
    if not stat.S_ISREG(mode):
        raise ValueError(f'Not a regular file: {path}')
    try:
        data = tomllib.loads(path.read_text(encoding='utf-8-sig'))
    except ValueError as exc:
        raise ValueError(f'{name}: {exc}') from exc
    if data.keys() - ({'providers', 'harness'} if project else {'providers'}):
        raise ValueError(f'Unknown setting in {name}')
    harness = data.get('harness')
    if harness is not None:
        _check_harness(harness)
    values = data.get('providers', {})
    if not isinstance(values, dict) or values.keys() - set(AREAS):
        raise ValueError(f'Invalid [providers] table in {name}')
    for area, value in values.items():
        if not isinstance(value, str) or value not in ('native', 'seap'):
            raise ValueError(f'{name}: {area} must be "native" or "seap"')
    return values, harness


def _check_harness(harness):
    if not isinstance(harness, str) or harness not in HARNESSES:
        raise ValueError(f'Unsupported harness: {harness!r}')


def resolve(project, harness=None):
    overrides, configured = _layer(project, PROJECT, project=True)
    if harness is not None:
        _check_harness(harness)
    if harness is not None and configured is not None and harness != configured:
        raise ValueError('CLI harness conflicts with .seap/providers.toml')
    harness = harness or configured
    values, _ = _layer(ROOT, DEFAULT)
    if values.keys() != set(AREAS):
        raise ValueError(f'Incomplete provider defaults: {DEFAULT}')
    sources = dict.fromkeys(values, DEFAULT)

    def overlay(changes, source):
        values.update(changes)
        sources.update(dict.fromkeys(changes, source))

    if harness is not None:
        source = HARNESSES[harness]
        overlay(_layer(ROOT, source)[0], source)
    overlay(overrides, PROJECT)
    snapshot = dict(version=VERSION, harness=harness, providers=values)
    return snapshot, sources


def describe(snapshot, sources):
    effective = {}
    for area in AREAS:
        value = snapshot['providers'][area]
        if value == 'seap':
            status, action = SEAP[area]
        else:
            status = 'BLOCKED'
            if snapshot['harness'] == 'hermes' and area in HERMES:
                action = HERMES[area]
            else:
                action = (f'No native {area} adapter is available in SEAP v1; '
                          f'ask the project owner to explicitly configure {area} = "seap" if appropriate.')
        effective[area] = dict(value=value, source=sources[area], status=status, action=action)
    return {**snapshot, 'providers': effective}
