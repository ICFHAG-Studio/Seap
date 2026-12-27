"""Materialize a versioned, opt-in set of Hermes profiles."""
import json
import re
import tomllib
from pathlib import Path

from . import __version__

from .config import DEFAULTS, ROOT, digest, distribution, plain, settings

HERMES = ROOT / 'integrations/hermes'
PACKS = ('core', 'kanban', 'game', 'unreal', 'editor')
ROLES = ('architect', 'hard_architect', 'coder', 'hard_coder', 'reviewer', 'qa_engineer',
         'dev_ops', 'documentation_engineer', 'hermes_steward', 'researcher', 'orchestrator')
MARK = '.seap-install.json'


def render(home, roles, packs, config, linked, only=None):
    if not roles or set(roles) - set(ROLES) or set(packs) - set(PACKS) or 'core' not in packs:
        raise ValueError('Check role and pack names; core is required')
    if 'editor' in packs and ('unreal' not in packs or not config['features']['editor_integration']):
        raise ValueError('Editor pack requires unreal and explicit editor_integration')
    catalog = tomllib.loads((HERMES / 'catalog.toml').read_text(encoding='utf-8'))
    skills = {}
    for pack in packs:
        for skill in catalog['packs'][pack]:
            if not re.fullmatch('seap-[a-z0-9-]+', skill) or skill in skills:
                raise ValueError(f'Invalid or duplicate skill: {skill}')
            source = ROOT / 'skills' / skill / 'SKILL.md'
            if not source.resolve().is_relative_to(ROOT) or f'name: {skill}\n' not in source.read_text(encoding='utf-8'):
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
        soul = plain(HERMES / 'profiles' / role / 'SOUL.md').read_bytes()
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


def manage(home, action, *, apply=False, roles=None, packs=None, linked=False, config_dir=DEFAULTS, only=None, reconnect=False, expect_distribution=None, force=False):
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
    existing = None
    if marker.exists():
        if not marker.is_file():
            raise ValueError(f'Invalid installation receipt: {marker}')
        existing = json.loads(marker.read_text(encoding='utf-8'))
        if not isinstance(existing, dict):
            raise ValueError('Invalid installation receipt')
        if existing.get('version') != __version__:
            raise ValueError('Use the original installer version to inspect or uninstall')
        if action != 'install':
            roles, packs, linked = existing['roles'], existing['packs'], existing['linked']
    elif action != 'install':
        raise ValueError('No installation receipt')
    roles = sorted(ROLES if roles is None else roles)
    packs = sorted(PACKS[:-1] if packs is None else packs)
    if existing and action != 'install':
        only = existing['only']
    only = sorted(set(only)) if only is not None else None
    files = render(home, roles, packs, settings(config_dir), linked, only)
    if force and action != 'install':
        raise ValueError('Force is only available for installation')
    stamp = distribution(expect_distribution)
    selection = dict(roles=roles, packs=packs, only=only, linked=linked)
    if existing and (existing.get('layout') != 'native' or any(existing.get(k) != v for k, v in selection.items())):
        raise ValueError('Different layout or selection; use the original installer and selection for removal')
    if existing and action != 'install' and existing['distribution'] != stamp:
        raise ValueError('Use the matching checkout or update first')
    old = existing['hashes'] if existing else {}
    restore = dict(existing['restore']) if existing else {}
    if not isinstance(old, dict) or not set(old) <= files.keys() or not set(restore) <= old.keys():
        raise ValueError('Invalid receipt or removed paths; inspect with the previous checkout')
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
        if action != 'install' and not present:
            raise ValueError(f'Missing or modified: {target}')
        if name == 'config.yaml' and present and rel not in old:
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
            if not matches and name == 'config.yaml':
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
    plan = dict(target='Hermes profiles only', home=str(home), action=action, **selection, files=len(files),
                version=__version__, distribution=stamp, unverified_configs=unverified, reconnect=reconnect,
                to_merge=pending, replace=list(replaced), create=list(created), remove=remove,
                restore=list(originals) if action == 'uninstall' else [], changed=False)
    if not apply or action == 'doctor':
        return plan
    if action == 'uninstall':
        for rel in remove:
            if rel in originals:
                _replace(home / rel, originals[rel])
            else:
                (home / rel).unlink()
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
    for parent in target.parents:
        if parent == home:
            break
        _directory(parent)
    if plain(target).exists() and not target.is_file():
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
