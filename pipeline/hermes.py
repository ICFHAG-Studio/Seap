"""Materialize a versioned, opt-in set of Hermes profiles."""
import json
import re
import tomllib
from contextlib import nullcontext
from pathlib import Path

from . import __version__

from .config import DEFAULTS, ROOT, SETTINGS_FILES, digest, distribution, plain, settings, validate_settings
from .update import Status
from .update_session import UpdateSession

HERMES = ROOT / 'integrations/hermes'
PACKS = ('core', 'kanban', 'game', 'unreal', 'editor')
ROLES = ('architect', 'hard_architect', 'coder', 'hard_coder', 'reviewer', 'qa_engineer',
         'dev_ops', 'documentation_engineer', 'hermes_steward', 'researcher', 'orchestrator')
MARK = '.seap-install.json'
UPDATE_DIR = '.seap-hermes-update'
_HASH = re.compile('[0-9a-f]{64}')
# Exact LF blob from 24d7e49d1ba96185c6af8fda1bf4ddc2b9e77a492d2a87e935111b4ea9d5498b:
# skills/seap-workspace/SKILL.md. This snapshot is merge data, not a delivered skill.
_WORKSPACE_BASE_SHA = 'bf734a0d36d8701e623c0b6931d61cdb33aff022d3b8e817183861bba2bd7976'
# The approved transition adds only these references, projected through the
# existing role/pack/only selection. It is not a general path-set migrator.
_ADDITIVE_REFS = frozenset((
    'skills/seap-kanban/references/lifecycle.md',
    'skills/seap-kanban/references/rework.md',
    'skills/seap-kanban/references/sizing.md',
    'skills/seap-ue-test/references/ui-acceptance.md',
))


def _text_path(name):
    return name.endswith('.md')  # Never inspect YAML, sidecars, seeding markers or host state here.


def _copy_engine(home, selection, stamp, paths, incoming=None, **options):
    return UpdateSession(home, 'hermes-copy:' + json.dumps(selection, sort_keys=True), stamp,
                         incoming or {}, allowlist=paths, receipt=MARK, state_dir=UPDATE_DIR, **options)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate Hermes receipt key')
    return result


def _read_receipt(home):
    marker = _file(home, MARK)
    if not marker.exists():
        return None, None
    raw = marker.read_bytes()
    record = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(record, dict):
        raise ValueError('Invalid installation receipt')
    return raw, record


def _selection(existing, roles=None, packs=None, linked=None, only=None):
    if existing is None:
        return dict(roles=sorted(ROLES if roles is None else set(roles)),
                    packs=sorted(PACKS[:-1] if packs is None else set(packs)),
                    only=None if only is None else sorted(set(only)), linked=bool(linked))
    choice = {key: existing.get(key) for key in ('roles', 'packs', 'only', 'linked')}
    for key, allowed in (('roles', ROLES), ('packs', PACKS), ('only', None)):
        value = choice[key]
        if key == 'only' and value is None:
            continue
        if (not isinstance(value, list) or not value or any(not isinstance(x, str) for x in value)
                or value != sorted(set(value)) or (allowed is not None and set(value) - set(allowed))):
            raise ValueError('Invalid Hermes receipt selection')
    if type(choice['linked']) is not bool or existing.get('layout') != 'native' or existing.get('version') != __version__:
        raise ValueError('Unsupported Hermes receipt; use the matching original installer')
    for key, value in dict(roles=roles, packs=packs, only=only, linked=linked).items():
        if value is not None and (value if key == 'linked' else sorted(set(value))) != choice[key]:
            raise ValueError('Different Hermes selection; use the original selection')
    return choice


def _receipt_fields(record, files, selection):
    if record is None:
        return
    for key in ('sources', 'hashes', 'restore', 'accepted'):
        values = record.get(key, {} if key == 'accepted' else None)
        if (not isinstance(values, dict) or not values.keys() <= files.keys()
                or any(not (key == 'accepted' and h is None)
                       and (not isinstance(h, str) or not _HASH.fullmatch(h)) for h in values.values())
                or (key in ('restore', 'accepted') and any(not _text_path(n) for n in values))):
            raise ValueError(f'Invalid Hermes receipt {key}; retain the original receipt')
    overlays = record.get('overlays')
    if (not isinstance(overlays, list) or any(r not in selection['roles'] for r in overlays)
            or any(_text_path(n) and h != record['sources'].get(n) for n, h in record['hashes'].items())
            or not isinstance(record.get('distribution'), str) or not _HASH.fullmatch(record['distribution'])
            or (record.get('format') is not None and (type(record['format']) is not int or record['format'] != 2))
            or ('accepted' in record and record.get('format') != 2)
            or record.get('accepted', {}).keys() & record['hashes'].keys()
            or not record['restore'].keys() <= (record['hashes'].keys() | record.get('accepted', {}).keys())):
        raise ValueError('Invalid Hermes receipt')


def _saved(home, restore):
    copies = {}
    for name, token in restore.items():
        copies[name] = _file(home, '.seap-backups/' + token).read_bytes()
        if digest(copies[name]) != token:
            raise ValueError('Damaged rollback copy')
    return copies


def _old_distribution(root):
    # Same normalized distribution format as config.distribution. Read the
    # previous toolkit as data; never import or execute its installer.
    entries = [('install.py', _file(root, 'install.py'))]
    for folder in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
        for path in sorted(_directory(root / folder).rglob('*'), key=lambda p: p.as_posix()):
            plain(path)
            if path.is_file() and path.suffix in {'.py', '.toml', '.md', '.json', '.ignore', '.in', '.example'}:
                name = path.relative_to(root).as_posix()
                entries.append((name, _file(root, name)))
    lines = []
    for name, path in entries:
        content = path.read_bytes().replace(b'\r\n', b'\n')
        lines.append(f'{name}:{digest(content)}')
    return digest('\n'.join(lines).encode())


class CopyUpdate:
    """Copy-mode adapter: upstream, accepted local text and removal rights differ."""

    def __init__(self, home, roles=None, packs=None, *, config_dir=None, only=None):
        self.home = home
        self.config_dir = DEFAULTS if config_dir is None else config_dir
        self.raw, self.record = _read_receipt(home)
        self.selection = _selection(self.record, roles, packs, only=only)
        self.stamp = distribution()
        self.config, self.files, self.recovery_context = self._render()
        self.sources = {n: digest(b) for n, b in self.files.items()}
        self.text = {n: b for n, b in self.files.items() if _text_path(n)}
        self.engine = _copy_engine(home, self.selection, self.stamp, self.text,
                                   recovery_context=self.recovery_context)
        if self.record is not None and not self.engine.interrupted():
            _receipt_fields(self.record, self.files, self.selection)
            self.engine.verify_bases(required=self.record.get('format') == 2)

    def _render(self):
        try:
            inputs = {name: plain(self.config_dir / name).read_bytes() for name in SETTINGS_FILES}
            config = validate_settings(inputs.get)
            files = render(self.home, config=config, **self.selection)
            context = digest(json.dumps([{n: digest(b) for n, b in inputs.items()},
                                         {n: digest(b) for n, b in files.items()}],
                                        sort_keys=True).encode())
            return config, files, context
        except (OSError, ValueError) as exc:
            raise ValueError(f'Use --config-dir with the original Hermes settings: {exc}') from exc

    def _check_route_languages(self, name, base):
        def language(data):
            if data is not None:
                match = re.findall(rb'^Defaults: conversation in ([a-zA-Z0-9-]+); card text in ([a-zA-Z0-9-]+)\.\r?$',
                                   data, re.MULTILINE)
                if len(match) == 1:
                    return match[0]

        incoming = language(self.text[name])
        if incoming is None or language(base) != incoming:
            raise ValueError(f'Cannot verify the original Hermes route languages for {name}; '
                             'use --config-dir with the original Hermes settings. '
                             'In-place language changes are not supported.')

    def check(self):
        distribution(self.stamp)
        if self._render() != (self.config, self.files, self.recovery_context):
            raise ValueError('Hermes settings or rendering changed; preview again')

    def check_recovery(self):
        self.check()
        if self.record:
            _receipt_fields(self.record, self.files, self.selection)
            _saved(self.home, self.record['restore'])

    def _old_render(self, previous):
        try:
            old = render(self.home, config=self.config, source_root=previous, **self.selection)
            if ({n: digest(b) for n, b in old.items()} != self.record['sources']
                    or _old_distribution(previous) != self.record['distribution']):
                raise ValueError('sources or distribution do not match the receipt')
            return old
        except (OSError, ValueError, KeyError) as exc:
            raise ValueError(f'Cannot prove old render with the previous toolkit and original --config-dir: {exc}') from exc

    def inspect_additive(self, previous):
        record = self.record
        if self.home.parent.name.lower() == 'profiles' or not record or record['linked']:
            raise ValueError('Additive migration requires an existing native Hermes copy receipt')
        if record.get('format') == 2 and record['distribution'] == self.stamp and record['sources'] == self.sources:
            self.noop = True
            return None
        old = self._old_render(previous)
        self.additions = self.files.keys() - old.keys()
        approved = {f'profiles/{role}/{ref}' for role in self.selection['roles'] for ref in _ADDITIVE_REFS
                    if f'profiles/{role}/{ref.split("/references/")[0]}/SKILL.md' in self.files}
        if (not self.additions or self.additions != approved or old.keys() - self.files.keys()
                or any(b != self.files[n] for n, b in old.items() if not _text_path(n))):
            raise ValueError('Expected only the approved additive Hermes references; no removals or non-Markdown changes')
        self.routes = {f'profiles/{role}/skills/seap-context/references/routes.md' for role in self.selection['roles']}
        for name in self.routes:
            self._check_route_languages(name, old[name])
        self.saved = _saved(self.home, record['restore'])
        self._upstream_snapshots()
        self.previous = previous
        managed = record['hashes'].keys() | record.get('accepted', {}).keys()
        baselines = {n: b for n, b in old.items() if n in managed and _text_path(n)}
        incoming = {n: b for n, b in self.text.items() if n in baselines or n in self.additions}
        self.engine = _copy_engine(self.home, self.selection, self.stamp, self.text, incoming,
                                   legacy=(self.raw, baselines), create=self.additions, refresh=True,
                                   recovery_context=self.recovery_context)
        self.before = self.engine.inputs()
        ledger, bases = self.engine.base_snapshot(required=record.get('format') == 2)
        if any(name not in old or data != old[name] for name, data in bases.items()):
            raise ValueError('Hermes base ledger does not match the proven old render')
        self.plan = self.engine.preview(expected_inputs=self.before, expected_ledger=(ledger,))
        for name in incoming:
            if self.plan.entries[name].status == Status.UNSUPPORTED_TEXT:
                raise ValueError(f'Unsupported local text: {name}')
        self.unowned = sorted(self.text.keys() - incoming.keys())
        self.noop = False
        return self.plan

    def check_additive_inputs(self):
        self.check()
        self._old_render(self.previous)
        if _saved(self.home, self.record['restore']) != self.saved:
            raise ValueError('Hermes restore copies changed; preview again')

    def prepare_additive_receipt(self, files):
        self.check_additive_inputs()
        record = self.record
        owned = {n: h for n, h in record['hashes'].items() if n not in self.text}
        accepted = {}
        self._check_additive_delivery(files)
        for name in self.plan.entries:
            original, final = self.before[name], files[name]
            if name in self.additions:
                if original is not None or final != self.text[name]:
                    raise ValueError(f'Creation drift: {name}')
                owned[name] = self.sources[name]
                continue
            if (original is not None and digest(original) == record['hashes'].get(name)
                    and final == self.text[name]):
                owned[name] = self.sources[name]
            else:
                accepted[name] = digest(final) if final is not None else None
        return self._receipt(owned, accepted)

    def _check_additive_delivery(self, files):
        for name in self.routes:
            self._check_route_languages(name, files[name])
        # Limit link checks to the affected delivery; unrelated local links
        # are not part of the migration contract.
        procedures = {n.split('/references/')[0] + '/SKILL.md' for n in self.additions}
        for name in procedures:
            if files[name] is None:
                raise ValueError(f'Missing Hermes procedure for additive references: {name}')
        for name in procedures | self.additions:
            for ref in re.findall(rb'\]\((?:\./)?((?:references/)?[A-Za-z0-9_-]+\.md)(?:#[^)]*)?\)', files[name]):
                dest = name.rsplit('/', 1)[0] + '/' + ref.decode('ascii')
                if dest in self.text and files[dest] is None:
                    raise ValueError(f'Broken Hermes reference in {name}: {dest}')

    def _receipt(self, owned, accepted):
        payload = dict(self.record, format=2, distribution=self.stamp, sources=self.sources,
                       hashes=owned, accepted=accepted)
        payload.pop('upstream', None)
        return (json.dumps(payload, sort_keys=True, indent=2) + '\n').encode('utf-8')

    def _upstream_snapshots(self):
        record = self.record
        seed = record.get('upstream', {})
        if not isinstance(seed, dict) or not seed.keys() <= self.text.keys():
            raise ValueError('Invalid Hermes upstream snapshots')
        baselines = {}
        for name, text in seed.items():
            if not isinstance(text, str):
                raise ValueError('Invalid Hermes upstream snapshot')
            data = text.encode('utf-8')
            if (digest(data) != record['sources'].get(name)
                    or record['hashes'].get(name) != record['sources'].get(name)):
                raise ValueError('Hermes upstream snapshot does not match receipt')
            baselines[name] = data
        return baselines

    def inspect(self):
        record = self.record
        self.before = self.engine.inputs()
        if self.before[MARK] != self.raw or not record or record['linked']:
            raise ValueError('Hermes receipt or copy selection changed')
        if record['sources'].keys() != self.files.keys():
            raise ValueError('Hermes delivery paths changed; see the separate --migrate-additive procedure')
        self.saved = _saved(self.home, record['restore'])
        baselines = self._upstream_snapshots()
        routes = {f'profiles/{role}/skills/seap-context/references/routes.md' for role in self.selection['roles']}
        if record.get('format') != 2:
            for name, data in self.text.items():
                if record['hashes'].get(name) == record['sources'].get(name) == digest(data):
                    baselines.setdefault(name, data)
                elif name in routes and name in record['hashes']:
                    local = self.before[name]
                    if local is not None and digest(local) == record['sources'][name]:
                        baselines.setdefault(name, local)
        workspaces = {f'profiles/{role}/skills/seap-workspace/SKILL.md' for role in self.selection['roles']}
        managed = record['hashes'].keys() | record.get('accepted', {}).keys()
        if record.get('format') != 2:
            for name in sorted(workspaces & self.text.keys() & record['hashes'].keys() - baselines.keys()):
                if record['hashes'][name] == record['sources'][name] == _WORKSPACE_BASE_SHA:
                    base = plain(HERMES / 'legacy/seap-workspace.md').read_bytes()
                    if digest(base) != _WORKSPACE_BASE_SHA:
                        raise ValueError('Invalid bundled legacy seap-workspace base')
                    baselines[name] = base
        self.noop = (record['distribution'] == self.stamp and record['sources'] == self.sources
                     and (record.get('format') == 2 or 'upstream' in record))
        self.unproven = (sorted(record['hashes'].keys() & self.text.keys() - baselines.keys())
                         if record.get('format') != 2 else [])
        self.engine = _copy_engine(self.home, self.selection, self.stamp, self.text,
                                   {} if self.noop else self.text,
                                   legacy=(self.raw, baselines) if baselines else None, refresh=not self.noop)
        self.plan = self.engine.preview(expected_inputs=self.before)
        self.converged_workspaces = set()
        relevant = {n for n in ((workspaces & managed) | routes) & self.text.keys()
                    if self.sources[n] != record['sources'][n]}
        if relevant:
            # Use the engine's receipt-bound ledger and bind this check to the same plan seal.
            _, _, bases = self.engine._inspect(self.plan.seal)
            for name in sorted(relevant):
                old = record['sources'][name]
                base = bases.get(name)
                if base is not None and digest(base) != old:
                    base = None
                if name in routes:
                    local = self.before[name]
                    if base is None and name not in managed and local is not None and digest(local) == old:
                        base = local  # Language evidence only; never adopt local bytes as a merge base.
                    self._check_route_languages(name, base)
                    if name in managed and self.plan.entries[name].status == Status.KEEP_LOCAL:
                        raise ValueError(f'Cannot update {name} with unmerged local routes; '
                                         'use the matching checkout and original --config-dir')
                elif base is None or self.plan.entries[name].status == Status.KEEP_LOCAL:
                    raise ValueError(f'Cannot update {name} without a proven seap-workspace base and local text')
                elif self.before[name] is not None and self.plan.entries[name].status == Status.NO_OP:
                    self.converged_workspaces.add(name)
        return self.plan

    def prepare_receipt(self, files):
        self.check()
        record = self.record
        if _saved(self.home, record['restore']) != self.saved:
            raise ValueError('Hermes restore copies changed; preview again')
        owned = {n: h for n, h in record['hashes'].items() if n not in self.text}
        accepted = {}
        prior = record.get('accepted', {})
        for name, final in files.items():
            original = self.before[name]
            old_hash = digest(original) if original is not None else None
            h = digest(final) if final is not None else None
            status = self.plan.entries[name].status
            if name in self.converged_workspaces and final is not None and final == original:
                # The sealed plan proves convergence, not authority to remove local bytes.
                accepted[name] = h
            elif (h is not None and old_hash is not None and old_hash == record['hashes'].get(name)
                    and h == self.sources[name]):
                owned[name] = h
            elif (final != original or status == Status.NEEDS_MERGE
                  or (name in record['hashes'] and status == Status.KEEP_LOCAL
                      and (h is None or self.sources[name] == record['sources'].get(name)))):
                # Record the retained observation, not permission to remove or restore it.
                accepted[name] = h
            elif name in record['hashes']:
                # Keep the prior observation, so doctor still flags unknown edits.
                accepted[name] = record['hashes'][name]
            elif name in prior:
                accepted[name] = prior[name]
        return self._receipt(owned, accepted)


def render(home, roles, packs, config, linked, only=None, *, source_root=ROOT):
    if not roles or set(roles) - set(ROLES) or set(packs) - set(PACKS) or 'core' not in packs:
        raise ValueError('Check role and pack names; core is required')
    if 'editor' in packs and ('unreal' not in packs or not config['features']['editor_integration']):
        raise ValueError('Editor pack requires unreal and explicit editor_integration')
    catalog = tomllib.loads(_file(source_root, 'integrations/hermes/catalog.toml').read_text(encoding='utf-8'))
    skills = {}
    for pack in packs:
        for skill in catalog['packs'][pack]:
            if not re.fullmatch('seap-[a-z0-9-]+', skill) or skill in skills:
                raise ValueError(f'Invalid or duplicate skill: {skill}')
            source = _file(source_root, f'skills/{skill}/SKILL.md')
            if f'name: {skill}\n' not in source.read_text(encoding='utf-8'):
                raise ValueError(f'Invalid skill source: {skill}')
            skills[skill] = source
    if only is not None:
        selected_names = set(only)
        allowed = {item for role in roles for item in catalog['roles'][role]}
        if not selected_names or not selected_names <= (allowed & skills.keys()):
            raise ValueError('Requested procedure not available to selected roles and packs')
        keep = set(catalog['packs']['core']) | selected_names
        skills = {k: v for k, v in skills.items() if k in keep}
    selected = sorted(set(roles))
    files = {}
    for role in selected:
        path = f'profiles/{role}'
        available = sorted(set(catalog['roles'][role]) & skills.keys())
        if set(available).intersection(catalog['board']) and 'seap-kanban' not in available:
            raise ValueError(f'{role}: add seap-kanban to --only before selecting board extensions')
        if 'seap-context' not in available:
            raise ValueError(f'Missing context for {role}')
        soul = _file(source_root, f'integrations/hermes/profiles/{role}/SOUL.md').read_bytes()
        missing = set(re.findall(r'\bseap-[a-z0-9-]+', soul.decode('utf-8'))) - set(available)
        if missing:
            raise ValueError(f'{role}: include required procedures in packs and selection: {sorted(missing)}')
        dirs = []
        routes = [f'# Available procedures — SEAP {__version__}', '',
                  'Choose by task, not by role title.', '',
                  f'Installed roles: {", ".join(selected)}.',
                  f'Defaults: conversation in {config["language"]["conversation"]}; card text in {config["language"]["tasks"]}.',
                  *([f'Board procedures: {", ".join(name for name in catalog["board"] if name in available)}.']
                    if set(available) & set(catalog['board']) else []), '']
        for name in available:
            source = skills[name]
            folder = plain(source.parent)
            plain(source)
            description = next((line.partition(':')[2].strip() for line in
                                source.read_text(encoding='utf-8').splitlines()
                                if line.startswith('description:')), '')
            if description.startswith('"'):
                description = json.loads(description)
            if not isinstance(description, str) or not description.strip():
                raise ValueError(f'Missing description: {name}')
            routes.append(f'- `{name}`: {description}')
            # The router is always a local snapshot with an installation-specific index.
            if linked and name != 'seap-context':
                dirs.append(str(folder))
                continue
            prefix = f'{path}/skills/{name}'
            files[f'{prefix}/SKILL.md'] = source.read_bytes()
            refs = plain(folder / 'references')
            for ref in sorted(refs.glob('*.md')):
                if not re.fullmatch(r'[A-Za-z0-9_-]+\.md', ref.name):
                    raise ValueError(f'Unexpected reference: {ref.name}')
                files[f'{prefix}/references/{ref.name}'] = plain(ref).read_bytes()
        files[f'{path}/skills/seap-context/references/routes.md'] = ('\n'.join(routes) + '\n').encode()
        files[f'{path}/SOUL.md'] = soul
        files[f'{path}/skills/.no-bundled-skills'] = b''
        # JSON is a YAML subset. Generate new profiles only, never edit existing settings.
        files[f'{path}/config.yaml'] = (json.dumps({
            'skills': {'auto_load': ['seap-context'], 'external_dirs': dirs},
            'auxiliary': {'background_review': {'enabled': False}},
            'description': f'SEAP {role}: ' + ', '.join(available),
        }, indent=2) + '\n').encode()
    return files


def _directory(path):
    plain(path)
    if path.exists() and not path.is_dir():
        raise ValueError(f'Not a directory: {path}')
    return path


def manage(home, action, *, apply=False, roles=None, packs=None, linked=None, config_dir=DEFAULTS, only=None,
           reconnect=False, expect_distribution=None, force=False, seed_copy=False):
    home = Path(home).expanduser().absolute()
    for parent in reversed(home.parents):
        # Allow existing directory aliases above the requested root (e.g. /var on macOS).
        if (parent.exists() or parent.is_symlink()) and not parent.is_dir():
            raise ValueError(f'Not a directory: {parent}')
    home = _directory(home).resolve()
    if home.parent.name.lower() == 'profiles' or home == home.parent:
        raise ValueError('Use a Hermes root, not a named profile or filesystem root')
    _directory(home / 'profiles')
    marker = plain(home / MARK)
    if action not in ('install', 'doctor', 'uninstall'):
        raise ValueError('Unknown action')
    raw, existing = _read_receipt(home)
    if existing is None and action != 'install':
        raise ValueError('No installation receipt')
    selection = _selection(existing, roles, packs, linked, only)
    roles, packs, linked, only = (selection[n] for n in ('roles', 'packs', 'linked', 'only'))
    files = render(home, roles, packs, settings(config_dir), linked, only)
    if force and action != 'install':
        raise ValueError('Force is only available for installation')
    stamp = distribution(expect_distribution)
    _receipt_fields(existing, files, selection)
    if action == 'install' and existing is not None and not linked and existing['sources'].keys() != files.keys():
        raise ValueError('Hermes delivery paths changed; see the separate --migrate-additive procedure in install.py')
    stamped_copy = existing is not None and existing.get('format') == 2
    engine = None
    if not linked and (stamped_copy or plain(home / UPDATE_DIR).exists()):
        engine = _copy_engine(home, selection, stamp, (n for n in files if _text_path(n)))
        if engine.pending() is not None:
            raise ValueError('Finish the pending Hermes update using install.py')
        engine.verify_bases(required=stamped_copy)
    if stamped_copy and action == 'install':
        raise ValueError('Use install.py PATH for an existing transactional Hermes copy')
    if existing and action != 'install' and existing['distribution'] != stamp:
        raise ValueError('Use the matching checkout or update first')
    old = existing['hashes'] if existing else {}
    accepted = existing.get('accepted', {}) if existing else {}
    restore = dict(existing['restore']) if existing else {}
    if existing and existing['sources'] != {k: digest(v) for k, v in files.items()} and action != 'install':
        raise ValueError('Use original configuration for inspection or removal')
    overlays = existing['overlays'] if existing else [r for r in roles if _directory(home / 'profiles' / r).exists()]
    created, replaced, pending, unverified, owned, remove = {}, {}, [], [], {}, []
    originals = {}
    for rel, payload in files.items():
        target = _file(home, rel)
        name = target.name
        overlay = rel.split('/')[1] in overlays
        if overlay and name == '.no-bundled-skills':
            continue
        present = target.exists()
        if reconnect and not existing and present:
            raise ValueError(f'Existing file; cannot reconnect: {target}')
        if action != 'install' and not present and not (rel in accepted and accepted[rel] is None):
            raise ValueError(f'Missing or modified: {target}')
        if name == 'config.yaml' and present and (rel not in old or stamped_copy or seed_copy
                                                 or 'upstream' in (existing or {})):
            matches = False  # Existing host configs are private; never read, copy or replace them.
            current = None
        else:
            current = target.read_bytes() if present else None
            matches = current == payload
        if rel in restore:
            token = restore[rel]
            if name in ('config.yaml', '.no-bundled-skills') or not re.fullmatch('[0-9a-f]{64}', token):
                raise ValueError('Invalid rollback entry')
            saved = _file(home, '.seap-backups/' + token).read_bytes()
            if digest(saved) != token:
                raise ValueError('Damaged rollback copy')
            originals[rel] = saved
        if action != 'install':
            if rel in accepted:
                if (digest(current) if current is not None else None) != accepted[rel]:
                    raise ValueError(f'Missing or modified: {target}')
            elif not matches and name == 'config.yaml':
                unverified.append(rel)
            elif not matches and rel in old:
                raise ValueError(f'Missing or modified: {target}')
            elif not matches:
                pending.append(rel + '.ToMerge')
            elif rel in old:
                remove.append(rel)
            continue
        if rel in old:
            owned[rel] = old[rel]
        if matches:
            continue
        if not present:
            created[rel] = payload
        elif force and name not in ('config.yaml', '.no-bundled-skills'):
            replaced[rel] = current
            restore.setdefault(rel, digest(current))
        else:
            if name == 'config.yaml':
                unverified.append(rel)
            side = rel + '.ToMerge'
            pending.append(side)
            if not _file(home, side).exists():
                created[side] = payload
            continue
        owned[rel] = digest(payload)
    receipt = dict(layout='native', version=__version__, distribution=stamp, **selection,
                   sources={k: digest(v) for k, v in files.items()}, hashes=owned, restore=restore, overlays=overlays)
    if seed_copy and not linked:
        receipt['upstream'] = {n: files[n].decode('utf-8') for n, h in owned.items()
                               if _text_path(n) and digest(files[n]) == h
                               and (n in created or n in replaced or n in (existing or {}).get('upstream', {}))}
    plan = dict(target='Hermes profiles only', home=str(home), action=action, **selection, files=len(files),
                version=__version__, distribution=stamp, unverified_configs=unverified, reconnect=reconnect,
                to_merge=pending, replace=list(replaced), create=list(created), remove=remove,
                restore=[n for n in remove if n in originals] if action == 'uninstall' else [], changed=False)
    if stamped_copy:
        plan['preserved_text'] = sorted(accepted)
        plan['retained_backups'] = sorted(originals.keys() - set(remove))
    if seed_copy and action == 'install':
        plan['receipt_before'] = digest(raw) if raw is not None else None
        plan['replacement_before'] = {n: digest(b) for n, b in replaced.items()}
    if not apply or action == 'doctor':
        return plan
    if action == 'uninstall':
        with engine.exclusive() if engine else nullcontext():
            if _read_receipt(home)[0] != raw:
                raise ValueError('Hermes receipt changed; preview again')
            for rel, expected in accepted.items():
                path = _file(home, rel)
                if (digest(path.read_bytes()) if path.exists() else None) != expected:
                    raise ValueError(f'Missing or modified: {rel}')
            for rel in remove:
                if _file(home, rel).read_bytes() != files[rel]:
                    raise ValueError(f'Missing or modified: {rel}')
            for rel in remove:
                if rel in originals:
                    _replace(home / rel, originals[rel])
                else:
                    (home / rel).unlink()
            if engine:
                engine.forget_bases()
            marker.unlink()
            prune(home, [r for r in remove if r.split('/')[1] not in overlays])
    else:
        if not created and not replaced and receipt == existing:
            return plan
        written, swapped = [], []
        try:
            for rel, content in replaced.items():
                backup = _file(home, '.seap-backups/' + digest(content))
                if not backup.exists():
                    backup.parent.mkdir(mode=0o700, exist_ok=True)
                    with backup.open('xb') as stream:
                        stream.write(content)
                if backup.read_bytes() != content:
                    raise ValueError('Cannot verify rollback copy')
            for rel, payload in created.items():
                target = home / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as stream:
                    written.append(rel)
                    stream.write(payload)
            for rel, content in replaced.items():
                if _file(home, rel).read_bytes() != content:
                    raise ValueError('Profile changed during installation')
                _replace(home / rel, files[rel])
                swapped.append(rel)
            encoded = json.dumps(receipt, indent=2).encode()
            if existing:
                _replace(marker, encoded)
            else:
                with marker.open('xb') as stream:
                    written.append(MARK)
                    stream.write(encoded)
        except (OSError, ValueError):
            for rel in reversed(swapped):
                _replace(home / rel, replaced[rel])
            for rel in reversed(written):
                (home / rel).unlink(missing_ok=True)
            raise
    return plan | {'changed': True}


def _file(home, rel):
    target = home / rel
    if not target.is_relative_to(home) or '..' in Path(rel).parts:
        raise ValueError('Path outside Hermes delivery root')
    for parent in reversed(tuple(p for p in target.parents if p.is_relative_to(home) and p != home)):
        _directory(parent)
    if plain(target).exists() and (not target.is_file() or target.stat().st_nlink != 1):
        raise ValueError(f'Missing or modified: {target}')
    return target


def _replace(target, content):
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_bytes(content)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def prune(home, files):
    for rel in files:
        for parent in (home / rel).parents:
            if parent in (home, home / 'profiles'):
                break
            try:
                parent.rmdir()
            except OSError:
                break
