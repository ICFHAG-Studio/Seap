"""Shared settings and file checks, independent of the agent host."""
import hashlib
import re
import stat
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'pipeline/defaults'
SETTINGS_FILES = ('features.toml', 'seap.toml')


def settings(root=DEFAULTS, *, missing_defaults=False):
    def read(filename):
        source = plain(root / filename)
        if missing_defaults and not source.exists():
            return (DEFAULTS / filename).read_bytes()
        return source.read_bytes() if source.is_file() else None

    return validate_settings(read, label=lambda name: root / name)


def validate_settings(read, *, label=str):
    """Validate a candidate settings pair without materializing it on disk."""
    values = {}
    for filename in SETTINGS_FILES:
        spec = tomllib.loads((DEFAULTS / filename).read_text(encoding='utf-8'))
        raw = read(filename)
        if raw is None:
            raise ValueError(f'Missing settings: {label(filename)}; inspect before initializing')
        data = tomllib.loads(raw.decode('utf-8-sig'))
        if data.keys() != spec.keys():
            raise ValueError(f'Unexpected sections in {filename}')
        for group, defaults in spec.items():
            section = data[group]
            if group == 'features' and isinstance(section, dict):
                section.setdefault('workflow_review', False)  # Older projects remain opted out.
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


def preview_settings(root):
    # Even a broken or redirected settings entry requires validating the project pair.
    for filename in SETTINGS_FILES:
        try:
            (root / filename).lstat()
        except FileNotFoundError:
            continue
        return settings(root)
    return settings()


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def distribution(expected=None):
    entries = ['install.py:' + digest(plain(ROOT / 'install.py').read_bytes().replace(b'\r\n', b'\n'))]
    for folder in ('pipeline', 'installers', 'integrations', 'skills', 'docs/examples'):
        for path in sorted((ROOT / folder).rglob('*'), key=lambda p: p.as_posix()):
            if path.is_file() and path.suffix in {'.py', '.toml', '.md', '.json', '.ignore', '.in', '.example'}:
                content = plain(path).read_bytes().replace(b'\r\n', b'\n')
                entries.append(path.relative_to(ROOT).as_posix() + ':' + digest(content))
    actual = digest('\n'.join(entries).encode())
    if expected is not None and actual != expected:
        raise ValueError('Distribution differs from the reviewed fingerprint; preview again')
    return actual


def plain(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f'Redirected path: {path}')
    return path
