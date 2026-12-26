"""Shared settings and file checks, independent of the agent host."""
import hashlib
import re
import stat
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'pipeline/defaults'


def settings(root=DEFAULTS, *, missing_defaults=False):
    values = {}
    for filename in ('features.toml', 'seap.toml'):
        spec = tomllib.loads((DEFAULTS / filename).read_text(encoding='utf-8'))
        source = plain(root / filename)
        if missing_defaults and not source.exists():
            data = spec
        else:
            data = tomllib.loads(source.read_text(encoding='utf-8-sig')) if source.is_file() else None
        if data is None:
            raise ValueError(f"Missing settings: {source}; inspect before initializing")
        if data.keys() != spec.keys():
            raise ValueError(f'Unexpected sections in {filename}')
        for group, defaults in spec.items():
            section = data[group]
            if group == 'routes':
                if not isinstance(section, dict):
                    raise ValueError('Expected routes table')
                for route in section.values():
                    if (not isinstance(route, dict) or set(route) != {'paths', 'depends', 'resources'}
                            or not route['paths'] or not all(isinstance(items, list) and
                            all(isinstance(x, str) and x.strip() for x in items) for items in route.values())
                            or not set(route['depends']) <= section.keys()):
                        raise ValueError('Invalid route or dependency')
                    from .flow import path_key
                    for path in route['paths']:
                        path_key(path)
                continue
            if not isinstance(section, dict) or section.keys() != defaults.keys():
                raise ValueError(f'Invalid {group} settings')
            for key, value in section.items():
                if type(value) is not type(defaults[key]):
                    raise ValueError(f'Invalid type: {key}')
                if group == 'features' and type(value) is not bool:
                    raise ValueError('Flags must be boolean')
                if group == 'language' and not re.fullmatch('[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*', value):
                    raise ValueError('Expected language code')
                if type(value) is int and value < int(key in ('max_parallel_tasks', 'max_batch_tasks', 'timeout_seconds')):
                    raise ValueError(f'Invalid limit: {key}')
        values.update(data)
    return values


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def distribution(expected=None):
    entries = []
    for folder in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
        for path in sorted((ROOT / folder).rglob('*'), key=lambda p: p.as_posix()):
            if path.is_file() and path.suffix in {'.py', '.toml', '.md', '.json', '.ignore', '.in'}:
                content = plain(path).read_bytes().replace(b'\r\n', b'\n')
                entries.append(path.relative_to(ROOT).as_posix() + ':' + digest(content))
    actual = digest('\n'.join(entries).encode())
    if expected is not None and actual != expected:
        raise ValueError('Distribution differs from the reviewed fingerprint; preview again')
    return actual


def plain(path):
    if path.is_symlink() or (path.exists() and getattr(path.lstat(), 'st_file_attributes', 0)
                             & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f'Redirected path: {path}')
    return path
