"""Materialize a versioned, opt-in set of new Hermes profiles."""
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
    language = config['language']
    roster = ', '.join('seap-' + r for r in selected)
    for role in selected:
        path = f'profiles/seap-{role}'
        available = sorted(set(catalog['roles'][role]) & skills.keys())
        if set(available).intersection(catalog['board']) and 'seap-kanban' not in available:
            raise ValueError(f'{role}: add seap-kanban to --only before selecting board extensions')
        if 'seap-context' not in available:
            raise ValueError(f'Missing context for {role}')
        soul = (HERMES / 'profiles' / role / 'SOUL.md').read_text(encoding='utf-8')
        missing = set(re.findall(r'\bseap-[a-z0-9-]+', soul)) - set(available)
        if missing:
            raise ValueError(f'{role}: include required procedures in packs and selection: {sorted(missing)}')
        board = ' '.join(f'{instruction} {name}.' for name, instruction in catalog['board'].items()
                         if name in available)
        soul += (f"\nSEAP {__version__}. Chat: {language['conversation']}. Cards: {language['tasks']}. "
                 f"Team: {roster}. Load seap-context at task start unless already present. "
                 f"{board} Respect project policy and operator holds. "
                 "Never grant access, merge, publish or change the environment based on this role.\n")
        dirs = []
        routes = ['# Available procedures', '', 'Choose by task, not by role title.', '']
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
        files[f'{path}/SOUL.md'] = soul.encode()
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


def manage(home, action, *, apply=False, roles=None, packs=None, linked=False, config_dir=DEFAULTS, only=None, reconnect=False, expect_distribution=None):
    home = Path(home).expanduser().absolute()
    for parent in reversed(home.parents):
        # Allow existing directory aliases above the requested root (e.g. /var on macOS).
        if (parent.exists() or parent.is_symlink()) and not parent.is_dir():
            raise ValueError(f'Not a directory: {parent}')
    home = _directory(home).resolve()
    if home.parent.name.lower() == 'profiles' or home == home.parent:
        raise ValueError('Use a dedicated Hermes root, not a named profile or filesystem root')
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
    receipt = dict(version=__version__, distribution=distribution(expect_distribution), only=only, roles=roles, packs=packs, linked=linked,
                   hashes={k: digest(v) for k, v in files.items()})
    if existing is not None and receipt != existing:
        raise ValueError('Selection or source changed. Use the original checkout and options to uninstall.')
    for role in roles:
        folder = _directory(home / 'profiles' / ('seap-' + role))
        if not existing and folder.exists() and not reconnect:
            raise ValueError(f'Profile already exists: {folder}')
    owned = []
    unverified_configs = []
    for rel, payload in files.items():
        target = home / rel
        for parent in target.parents:
            if parent == home:
                break
            _directory(parent)
        plain(target)
        if existing is None:
            if target.exists():
                raise ValueError(f'Existing file; cannot reconnect: {target}')
        elif not target.is_file():
            raise ValueError(f'Missing or modified: {target}')
        elif target.read_bytes() == payload:
            owned.append(rel)
        elif action != 'install' and target.name == 'config.yaml':
            # Hermes rewrites this user-facing file as YAML. Do not interpret or merge it.
            unverified_configs.append(rel)
        else:
            raise ValueError(f'Missing or modified: {target}')
    plan = dict(target='Hermes profiles only', home=str(home), action=action, roles=roles, packs=packs, files=len(files),
                version=__version__, distribution=receipt['distribution'], only=only,
                unverified_configs=unverified_configs, reconnect=reconnect, linked=linked, changed=False)
    if not apply or action == 'doctor' or (existing and action == 'install'):
        return plan
    if action == 'uninstall':
        for rel in owned:
            (home / rel).unlink()
        marker.unlink()
        prune(home, owned)
    else:
        created = []
        try:
            home.mkdir(parents=True, exist_ok=True)
            for rel, payload in files.items():
                target = home / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as stream:
                    created.append(rel)
                    stream.write(payload)
            with marker.open('x', encoding='utf-8') as stream:
                created.append(MARK)
                json.dump(receipt, stream, indent=2)
        except OSError:
            for rel in reversed(created):
                (home / rel).unlink(missing_ok=True)
            prune(home, created)
            raise
    return plan | {'changed': True}


def prune(home, files):
    for rel in files:
        for parent in (home / rel).parents:
            if parent in (home, home / 'profiles'):
                break
            try:
                parent.rmdir()
            except OSError:
                break
