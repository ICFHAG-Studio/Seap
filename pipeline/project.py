"""Install project-owned files without editing the engine or existing assets."""
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .compass import parse
from .config import ROOT, digest, distribution, plain, settings, validate_settings
from .flow import LOCAL_SCHEMA, validate_registry_schema
from .providers import checked_project
from .update_session import UpdateSession

BASE_FILES = {
    '.seap/README.md': 'pipeline/defaults/README.md',
    'AGENTS.md.ToMerge': 'docs/examples/AGENTS.md.example',
    '.seap/features.toml': 'pipeline/defaults/features.toml',
    '.seap/seap.toml': 'pipeline/defaults/seap.toml',
    '.seap/.gitignore': 'pipeline/defaults/state.ignore',
    'docs/task-compass.md': 'docs/examples/task-compass.md',
}
UNREAL_VERIFICATION = 'docs/seap-unreal-verification.md'
UNREAL_SUPPRESSED = 'unreal_verification_suppressed'
UNREAL = {
    **BASE_FILES,
    '.seap/templates/Actor.h.in': 'integrations/unreal/templates/Actor.h.in',
    UNREAL_VERIFICATION: 'integrations/unreal/templates/verification.md',
}
GENERIC_RECEIPT = '.seap/project-install.json'
UNREAL_RECEIPT = '.seap/unreal-install.json'
COMPASS = 'docs/task-compass.md'


def _text_digest(content):
    return digest(content.replace(b'\r\n', b'\n'))


def merge_copy(project, name, template):
    """Suggest a comparison file only for a differing, existing project file."""
    if name.endswith('.ToMerge'):
        return None
    target = project / name
    if not target.exists() or _text_digest(target.read_bytes()) == _text_digest(template):
        return None
    side = plain(project / (name + '.ToMerge'))
    if side.exists() and not side.is_file():
        raise ValueError(f'Not a file: {side}')
    return name + '.ToMerge'


def _project_target(project):
    descriptors = sorted(p for p in project.iterdir() if p.suffix.lower() == '.uproject')
    if not descriptors:
        return None, None
    if len(descriptors) != 1:
        raise ValueError('Select a directory with exactly one .uproject')
    path = plain(descriptors[0])
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('Expected a regular project descriptor')
    raw = path.read_bytes()
    if not isinstance(json.loads(raw.decode('utf-8-sig')), dict):
        raise ValueError('Expected a JSON project descriptor')
    return path.name, raw


def _template_sources(unreal):
    files = dict(UNREAL if unreal else BASE_FILES)
    files.update({name + '.ToMerge': source for name, source in files.items()
                  if not name.endswith('.ToMerge')})
    return files


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError('Duplicate project receipt key')
    return value


def _receipt(raw, allowlist):
    record = json.loads(raw, object_pairs_hook=_unique)
    required = {'version', 'distribution', 'files'}
    if (not isinstance(record, dict) or set(record) not in (
            required, required | {'format'}, required | {'format', 'pending_excludes'},
            required | {'format', UNREAL_SUPPRESSED})
            or record['version'] != __version__
            or ('format' in record and (type(record['format']) is not int or record['format'] != 2))
            or not isinstance(record['distribution'], str) or not re.fullmatch('[a-f0-9]{64}', record['distribution'])
            or not isinstance(record['files'], dict)
            or any(name not in allowlist or not isinstance(value, str) or not re.fullmatch('[a-f0-9]{64}', value)
                   for name, value in record['files'].items())):
        raise ValueError('Unsupported project receipt; keep the original installer and back up the project')
    if UNREAL_SUPPRESSED in record and (UNREAL_VERIFICATION not in allowlist
                                        or record[UNREAL_SUPPRESSED] is not True
                                        or UNREAL_VERIFICATION in record['files']):
        raise ValueError('Invalid Unreal verification suppression in project receipt')
    if 'pending_excludes' in record:
        git_id = record['pending_excludes']
        if (not isinstance(git_id, list) or len(git_id) != 2
                or any(type(x) is not int or x < 0 for x in git_id) or git_id[1] == 0):
            raise ValueError('Invalid pending local exclusions in project receipt')
    return record


def _base_snapshot(engine, record, *, required=False):
    suppressed = record.get(UNREAL_SUPPRESSED, False)
    raw, bases = engine.base_snapshot(required=required or suppressed)
    if suppressed and UNREAL_VERIFICATION in bases:
        raise ValueError('Suppressed Unreal verification path has an upstream base')
    return raw, bases


def _receipt_bytes(record):
    return (json.dumps(record, sort_keys=True, indent=2) + '\n').encode('utf-8')


def _check_exclusions_toolkit(expected, actual):
    if expected != actual:
        raise ValueError('PENDING_EXCLUSIONS: use the matching toolkit '
                         f'({expected}) and run install.py PROJECT --preview')


def _no_claims(project):
    state = plain(plain(project / '.seap') / 'state')
    db = plain(state / 'claims.db')
    if not db.exists():
        return
    try:
        if not db.is_file() or db.stat().st_nlink != 1:
            raise ValueError('Expected a private local claim registry')
        for suffix in ('-journal', '-shm', '-wal'):
            if plain(db.with_name(db.name + suffix)).exists():
                raise ValueError('Claim registry is in use or needs recovery')
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as con:
            con.execute('BEGIN')
            validate_registry_schema(con, 'main', LOCAL_SCHEMA)
            active = con.execute('SELECT 1 FROM main.claims LIMIT 1').fetchone()
    except (ValueError, sqlite3.Error) as exc:
        raise ValueError('Cannot inspect local claims') from exc
    if active:
        raise ValueError('Stop workers and release active claims first')


@dataclass
class ProjectUpdate:
    """Project adapter for the interactive installer and its transaction engine."""

    root: Path

    def __post_init__(self):
        self.root = checked_project(self.root)
        self.target = _project_target(self.root)
        self.unreal = self.target[0] is not None
        self.receipt = UNREAL_RECEIPT if self.unreal else GENERIC_RECEIPT
        self.other_receipt = GENERIC_RECEIPT if self.unreal else UNREAL_RECEIPT
        self.sources = _template_sources(self.unreal)
        self.stamp = distribution()
        self.toolkit = {name: plain(ROOT / src).read_bytes() for name, src in self.sources.items()}
        self.selection = 'project:unreal' if self.unreal else 'project:generic'
        self.revision = self.stamp
        if self.unreal:
            name, raw = self.target
            self.revision += ':' + digest(name.encode('utf-8') + b'\0' + raw)
        self._check_kind()
        self.engine = self._engine({})

    def _check_kind(self):
        if plain(plain(self.root / '.seap') / self.other_receipt.split('/')[-1]).exists():
            raise ValueError('Existing installation for a different project kind; check the project descriptor')

    def _engine(self, incoming, **options):
        return UpdateSession(self.root, self.selection, self.revision, incoming,
                             allowlist=self.sources, receipt=self.receipt, **options)

    def inspect(self):
        self.local = self.engine.inputs()
        raw = self.local[self.receipt]
        self.record = _receipt(raw, self.sources) if raw is not None else None
        if self.record is not None and 'pending_excludes' in self.record:
            _check_exclusions_toolkit(self.record['distribution'], self.stamp)
            self.action = 'PENDING_EXCLUSIONS'
            return None  # The installer inspects the receipt-only completion plan, not an update.
        bases, expected_ledger = {}, ()
        if self.record is not None:
            ledger, bases = _base_snapshot(self.engine, self.record, required=self.record.get('format') == 2)
            expected_ledger = (ledger,)
        self.suppressed = bool(self.record and self.record.get(UNREAL_SUPPRESSED))
        initial, legacy, additions = {}, None, ()
        self.unproven = []
        originals = UNREAL if self.unreal else BASE_FILES
        if self.record is None:
            self.action = 'INSTALL'
            for name in originals:
                data = self.local[name]
                if data is None:
                    initial[name] = self.toolkit[name]
                elif (not name.endswith('.ToMerge') and _text_digest(data) != _text_digest(self.toolkit[name])
                      and self.local[name + '.ToMerge'] is None):
                    initial[name + '.ToMerge'] = self.toolkit[name]
            incoming = initial
        elif self.record.get('format') == 2 and self.record['distribution'] == self.stamp:
            self.action, incoming = 'NO_OP', {}
        else:
            self.action = 'UPDATE'
            incoming = {name: self.toolkit[name] for name in originals
                        if not name.endswith('.ToMerge') and name != '.seap/.gitignore'}
            if 'format' not in self.record:
                # The verified incoming bytes prove an old base only if they
                # match its recorded digest. Never infer a base from live bytes.
                old = {name: data for name, data in incoming.items()
                       if self.record['files'].get(name) == _text_digest(data)}
                legacy = (raw, old)
                self.unproven = sorted(set(incoming) - old.keys())
                # Preserve the legacy KEEP_LOCAL decision across migration without
                # retaining a stale ownership digest or inventing baseline bytes.
                self.suppressed = (self.unreal and UNREAL_VERIFICATION in self.record['files']
                                   and UNREAL_VERIFICATION not in old and UNREAL_VERIFICATION not in bases)
            if self.unreal:
                rule = UNREAL_VERIFICATION
                local = self.local[rule]
                owned = rule in self.record['files']
                if self.suppressed:
                    # The first suppression migration must also leave local bytes opaque.
                    del incoming[rule]
                elif rule not in bases and not owned:
                    if local is None:
                        additions = (rule,)
                        if legacy is None:
                            legacy = (raw, {})
                    else:
                        # Omitted from text merge, not from the path/drift checks.
                        del incoming[rule]
                    if rule in self.unproven:
                        self.unproven.remove(rule)
        self.additions = additions
        self.engine = self._engine(incoming, legacy=legacy, initial=initial, create=additions,
                                   refresh=self.action != 'NO_OP')
        plan = self.engine.preview(expected_inputs=self.local, expected_ledger=expected_ledger)
        if self.action == 'NO_OP':
            self._validate(self.local)
        return plan

    @staticmethod
    def _validate(files):
        validate_settings(lambda name: files[f'.seap/{name}'])
        if files[COMPASS] is None:
            raise ValueError(f'Missing {COMPASS}; restore the project copy explicitly')
        try:
            parse(files[COMPASS].decode('utf-8-sig'))
        except ValueError as exc:
            raise ValueError(f'Invalid {COMPASS}: {exc}') from exc

    def check(self, *, pending_exclusions=False):
        if _project_target(self.root) != self.target:
            raise ValueError('Project descriptor changed; preview again')
        self._check_kind()
        if pending_exclusions:
            _check_exclusions_toolkit(self.stamp, distribution())
        else:
            distribution(self.stamp)
        _no_claims(self.root)

    def prepare_receipt(self, files, *, pending_excludes=None):
        self.check()
        self._validate(files)
        owned = {}
        for name, data in files.items():
            if self.suppressed and name == UNREAL_VERIFICATION:
                continue
            if data is None or _text_digest(data) != _text_digest(self.toolkit[name]):
                continue
            old = self.local[name]
            if (name in self.additions or self.record is None and old is None
                    or self.record is not None and old is not None
                    and self.record['files'].get(name) == _text_digest(old)):
                owned[name] = _text_digest(data)
        record = dict(format=2, version=__version__, distribution=self.stamp, files=owned)
        if pending_excludes is not None:
            record['pending_excludes'] = pending_excludes
        if self.suppressed:
            record[UNREAL_SUPPRESSED] = True
        return _receipt_bytes(record)

    def exclusions_completion(self):
        """Prepare a receipt-only transaction without changing file ownership or bases."""
        engine = self._engine({}, refresh=True)
        local = engine.inputs()
        raw = local[self.receipt]
        if raw is None:
            raise ValueError('Project receipt disappeared; preview again')
        record = _receipt(raw, self.sources)
        if 'pending_excludes' not in record:
            raise ValueError('Local exclusions are no longer pending; preview again')
        _check_exclusions_toolkit(record['distribution'], self.stamp)
        engine.verify_bases(required=True)
        self._validate(local)
        plan = engine.preview(expected_inputs=local)

        def finish(files):
            self.check(pending_exclusions=True)
            self._validate(files)
            return _receipt_bytes({k: v for k, v in record.items() if k != 'pending_excludes'})

        return record['pending_excludes'], engine, plan, finish

    def check_recovery_toolkit(self):
        # A receipt can already be committed while its journal still exists.
        raw = self.engine.inputs()[self.receipt]
        if raw is not None:
            record = _receipt(raw, self.sources)
            # The live ledger can already be newer than this receipt. Recovery
            # checks the journal's exact staged and live rows, not a live pair.
            if 'pending_excludes' in record:
                _check_exclusions_toolkit(record['distribution'], self.stamp)


def manage(project, action, apply=False, expect_distribution=None):
    """Compatibility surface of the dedicated Unreal installer."""
    project = checked_project(Path(project))
    name, descriptor = _project_target(project)
    if name is None:
        raise ValueError('Select a directory with exactly one .uproject')
    if action not in ('install', 'doctor', 'uninstall'):
        raise ValueError('Unknown action')
    config = plain(project / '.seap')
    receipt = project / UNREAL_RECEIPT
    if plain(project / GENERIC_RECEIPT).exists():
        raise ValueError('Existing Generic installation; check the project descriptor')
    stamp = distribution(expect_distribution)
    sources = _template_sources(True)
    engine = UpdateSession(project, 'project:unreal', stamp, {}, allowlist=sources, receipt=UNREAL_RECEIPT)
    if engine.pending() is not None:
        raise ValueError('Resolve the pending update with install.py first')
    local = engine.inputs()
    raw = local[UNREAL_RECEIPT]
    templates = {name: plain(ROOT / src).read_bytes() for name, src in sources.items()}
    suggestions = {'AGENTS.md.ToMerge'}
    names = set(UNREAL)
    if raw is not None:
        record = _receipt(raw, sources)
        if action == 'doctor' and 'pending_excludes' in record:
            _check_exclusions_toolkit(record['distribution'], stamp)
        ledger, _ = _base_snapshot(engine, record, required=record.get('format') == 2 and action != 'uninstall')
        owned = record['files']
        if record['distribution'] != stamp or any(_text_digest(templates[k]) != v for k, v in owned.items()):
            raise ValueError('Use the original project installer or preview install.py PROJECT --preview')
        suggestions.update(n for n in owned if n.endswith('.ToMerge'))
        names.update(suggestions)
    elif action == 'install':
        for name in UNREAL:
            if not name.endswith('.ToMerge') and local[name] is not None and (
                    _text_digest(local[name]) != _text_digest(templates[name])):
                suggestions.add(name + '.ToMerge')
        names.update(suggestions)
        owned = {k: _text_digest(templates[k]) for k in names if local[k] is None}
    else:
        raise ValueError('No Unreal project installation receipt')
    changed = {k for k in owned if raw is not None and (local[k] is None or _text_digest(local[k]) != owned[k])}
    managed = sorted(set(owned) - changed)
    if action == 'uninstall':
        _no_claims(project)
        if (config / 'state').exists():
            managed = [k for k in managed if k != '.seap/.gitignore']
    elif action == 'doctor' and record.get('format') == 2:
        ProjectUpdate._validate(local)
    elif raw is not None or any(local[f'.seap/{n}'] is not None for n in ('features.toml', 'seap.toml')):
        settings(config, missing_defaults=raw is None)
    if raw is not None and 'format' not in record and action != 'uninstall':
        originals = set(UNREAL) - {'AGENTS.md.ToMerge'}
        editable = {'.seap/seap.toml', '.seap/features.toml', COMPASS}
        if changed & (originals - editable) or any(local[k] is None for k in originals):
            raise ValueError('Missing or modified project files; review before reinstalling')
    plan = dict(target='Unreal project only', project=str(project), action=action, version=__version__,
                distribution=stamp, customized=sorted(changed),
                engine=json.loads(descriptor.decode('utf-8-sig')).get('EngineAssociation'),
                to_merge=sorted(suggestions), managed=managed, preserved=sorted(names - set(managed)), changed=False)
    if action == 'doctor' and 'pending_excludes' in record:
        plan.update(status='PENDING_EXCLUSIONS',
                    next_step='Run install.py PROJECT --preview from the matching toolkit')
    if not apply or action == 'doctor' or (raw is not None and action == 'install'):
        return plan
    if action == 'uninstall':
        with engine.exclusive():
            _no_claims(project)
            if engine.inputs() != local or _project_target(project) != (name, descriptor):
                raise ValueError('Uninstall inputs changed; inspect again')
            if record.get(UNREAL_SUPPRESSED) and _base_snapshot(engine, record)[0] != ledger:
                raise ValueError('Uninstall base ledger changed; inspect again')
            for path in managed:
                (project / path).unlink()
            engine.forget_bases()
            receipt.unlink()
            folder = config / 'templates'
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
    else:
        # Dedicated installer keeps its existing receipt/initial behavior.
        created = []
        try:
            for name in managed:
                target = project / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as out:
                    created.append(target)
                    out.write(templates[name])
            with receipt.open('x', encoding='utf-8') as out:
                created.append(receipt)
                json.dump(dict(version=__version__, distribution=stamp, files=owned), out, indent=2)
        except OSError:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            raise
    return plan | {'changed': True}
