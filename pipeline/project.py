"""Install project-owned files without editing the engine or existing assets."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from . import __version__
from .config import ROOT, digest, distribution, plain, settings
from .flow import LOCAL_SCHEMA, validate_registry_schema

BASE_FILES = {
    '.seap/README.md': 'pipeline/defaults/README.md',
    'AGENTS.md.ToMerge': 'docs/examples/AGENTS.md.example',
    '.seap/features.toml': 'pipeline/defaults/features.toml',
    '.seap/seap.toml': 'pipeline/defaults/seap.toml',
    '.seap/.gitignore': 'pipeline/defaults/state.ignore',
    'docs/task-compass.md': 'docs/examples/task-compass.md',
}
UNREAL = {**BASE_FILES, '.seap/templates/Actor.h.in': 'integrations/unreal/templates/Actor.h.in'}


def _text_digest(content):
    # These files are text; a Git checkout can change CRLF without changing content.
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


def _update(project, receipt, files, stamp, apply):
    import tempfile
    import re
    previous = receipt.read_bytes()
    record = json.loads(previous)
    if (not isinstance(record, dict) or record.get('version') != __version__
            or not re.fullmatch('[a-f0-9]{64}', str(record.get('distribution')))
            or not isinstance(record.get('files'), dict)):
        raise ValueError('Unsupported receipt; keep the original installer')
    settings(receipt.parent, missing_defaults=True)
    old = record['files']
    allowed = set(files) | {k + '.ToMerge' for k in files if not k.endswith('.ToMerge')}
    if any(k not in allowed or not re.fullmatch('[a-f0-9]{64}', str(v)) for k, v in old.items()):
        raise ValueError('Invalid installation receipt')
    owned, additions, kept = {}, {}, []
    for name, data in files.items():
        side = merge_copy(project, name, data)
        for key in (name, side):
            if not key:
                continue
            path = project / key
            checksum = _text_digest(data)
            if not path.exists():
                additions[key] = data
                owned[key] = checksum
            elif old.get(key) == checksum == _text_digest(path.read_bytes()):
                owned[key] = checksum
            else:
                kept.append(key)
    updated = dict(version=__version__, distribution=stamp, files=owned)
    plan = dict(distribution=stamp, previous=digest(previous), create=sorted(additions),
                preserved=sorted(kept), changed=record != updated or bool(additions))
    if apply and plan['changed']:
        created = []
        try:
            for key, data in additions.items():
                dest = project / key
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open('xb') as out:
                    created.append(dest)
                    out.write(data)
            with tempfile.NamedTemporaryFile(dir=receipt.parent, delete=False) as tmp:
                created.append(Path(tmp.name))
                tmp.write(json.dumps(updated, indent=2).encode())
            if receipt.read_bytes() != previous:
                raise ValueError('Receipt changed during update')
            created[-1].replace(receipt)
        except (OSError, ValueError):
            for path in reversed(created):
                path.unlink(missing_ok=True)
            raise
    return plan


def manage(project, action, apply=False, expect_distribution=None):
    project = plain(Path(project)).resolve(strict=True)
    descriptors = list(project.glob('*.uproject'))
    if len(descriptors) != 1:
        raise ValueError('Select a directory with exactly one .uproject')
    descriptor = json.loads(plain(descriptors[0]).read_text(encoding='utf-8-sig'))
    if not isinstance(descriptor, dict):
        raise ValueError('Expected a JSON project descriptor')
    config = plain(project / '.seap')
    receipt = plain(config / 'unreal-install.json')
    stamp = distribution(expect_distribution)
    files = {}
    for name, source in UNREAL.items():
        target = project / name
        for parent in target.parents:
            if parent == project:
                break
            if plain(parent).exists() and not parent.is_dir():
                raise ValueError(f'Not a directory: {parent}')
        if plain(target).exists() and not target.is_file():
            raise ValueError(f'Not a file: {name}')
        files[name] = (ROOT / source).read_bytes()
    if action == 'update':
        return _update(project, receipt, files, stamp, apply)
    originals = set(files) - {'AGENTS.md.ToMerge'}
    suggestions = {'AGENTS.md.ToMerge': files['AGENTS.md.ToMerge']}
    if action == 'install' and not receipt.exists():
        for name, content in files.items():
            side = merge_copy(project, name, content)
            if side:
                suggestions[side] = content
    exists = receipt.exists()
    if exists:
        record = json.loads(receipt.read_text(encoding='utf-8'))
        if not isinstance(record, dict) or record.get('version') != __version__ or record.get('distribution') != stamp:
            raise ValueError('Use the original project installer version or preview install.py PROJECT --preview')
        for name in originals:
            side = name + '.ToMerge'
            if isinstance(record.get('files'), dict) and side in record['files']:
                plain(project / side)
                files[side] = files[name]
                suggestions[side] = files[name]
        owned = record.get('files')
        if not isinstance(owned, dict) or any(
                k not in files or _text_digest(files[k]) != v for k, v in owned.items()):
            raise ValueError('Receipt does not match this distribution')
    elif action == 'install':
        files.update(suggestions)
        owned = {k: _text_digest(v) for k, v in files.items() if not (project / k).exists()}
    else:
        raise ValueError('No Unreal project installation receipt')
    changed = [k for k in owned if exists and (not (project / k).exists()
               or _text_digest((project / k).read_bytes()) != owned[k])]
    if action != 'uninstall':
        if exists or any((config / name).exists() for name in ('features.toml', 'seap.toml')):
            settings(config, missing_defaults=not exists and action == 'install')
        if (set(changed) & originals) - {'.seap/features.toml', '.seap/seap.toml', 'docs/task-compass.md'} or (exists and any(not (project / k).exists() for k in originals)):
            raise ValueError('Missing or modified project files; review before reinstalling')
    managed = sorted(set(owned) - set(changed))
    state = plain(config / 'state')
    if action == 'uninstall' and state.exists():
        db = plain(state / 'claims.db')
        if db.exists():
            try:
                with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as con:
                    # Validate and inspect the same SQLite snapshot.
                    con.execute('BEGIN')
                    validate_registry_schema(con, 'main', LOCAL_SCHEMA)
                    active = con.execute('SELECT 1 FROM main.claims LIMIT 1').fetchone()
            except (ValueError, sqlite3.Error) as exc:
                raise ValueError('Cannot inspect local claims') from exc
            if active:
                raise ValueError('Stop workers and release active claims first')
        managed = [k for k in managed if k != '.seap/.gitignore']
    plan = dict(target='Unreal project only', project=str(project), action=action,
                version=__version__, distribution=stamp, customized=changed, engine=descriptor.get('EngineAssociation'),
                to_merge=sorted(suggestions), managed=managed, preserved=sorted(set(files) - set(managed)), changed=False)
    if not apply or action == 'doctor' or (exists and action == 'install'):
        return plan
    if action == 'uninstall':
        for name in managed:
            (project / name).unlink()
        receipt.unlink()
        for folder in (config / 'templates', config):
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
    elif action == 'install':
        created = []
        try:
            for name in managed:
                target = project / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as out:
                    created.append(target)
                    out.write(files[name])
            with receipt.open('x', encoding='utf-8') as out:
                created.append(receipt)
                json.dump(dict(version=__version__, distribution=stamp, files=owned), out, indent=2)
        except OSError:
            for path in reversed(created):
                path.unlink(missing_ok=True)
            raise
    else:
        raise ValueError('Unknown action')
    return plan | {'changed': True}
