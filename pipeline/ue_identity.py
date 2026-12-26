"""Read Unreal descriptor identity without invoking the engine or resolving an installation."""
import re

from .config import digest, plain


def descriptor_name(name):
    return isinstance(name, str) and name.casefold().endswith('.uproject')


def descriptor_parts(name):
    if not descriptor_name(name) or re.search(r'[\\:*?"<>|\x00-\x1f]', name):
        raise ValueError('Expected a canonical project-relative .uproject descriptor path')
    parts = name.split('/')
    if any(not part or part.endswith(('.', ' ')) or part.casefold() == '.git' for part in parts):
        raise ValueError('Expected a canonical project-relative .uproject descriptor path')
    return parts


def read_descriptor(root, name):
    from .flow import decode_json

    path = root
    for part in descriptor_parts(name):
        path = plain(path / part)
    if not path.is_file():
        raise ValueError(f'Missing project descriptor: {name}')
    raw = path.read_bytes()
    try:
        descriptor = decode_json(raw.decode('utf-8-sig'))
    except ValueError as exc:
        raise ValueError(f'Invalid project descriptor JSON: {name}: {exc}') from exc
    if not isinstance(descriptor, dict):
        raise ValueError(f'Expected a JSON project descriptor object: {name}')
    association = descriptor.get('EngineAssociation')
    if 'EngineAssociation' in descriptor and not isinstance(association, str):
        raise ValueError(f'Expected a string EngineAssociation in descriptor: {name}')
    return path, dict(descriptor=name, descriptor_sha256=digest(raw), engine_association=association)


def check_candidate(root, plan):
    from .candidate import git

    if git(root, 'rev-parse', '--show-prefix'):
        raise ValueError('Verification requires the Git worktree root')
    descriptors = {}
    for entry in filter(None, git(root, 'ls-tree', '-r', '-z', plan['tree']).split('\0')):
        metadata, name = entry.split('\t', 1)
        if descriptor_name(name):
            descriptors[name] = metadata.split(' ', 1)[0]
    if 'ue' not in plan:
        if descriptors:
            raise ValueError('Candidate contains .uproject files; the plan requires explicit UE identity')
        return
    name = plan['ue']['descriptor']
    if name not in descriptors:
        raise ValueError(f'Project descriptor is not tracked in this candidate: {name}')
    if descriptors[name] not in ('100644', '100755'):
        raise ValueError(f'Expected a tracked regular project descriptor: {name}')
    _, observed = read_descriptor(root, name)
    if observed != plan['ue']:
        raise ValueError(f'Project descriptor SHA-256 or EngineAssociation differs from the plan: {name}')


def preview(root, name):
    if name is None:
        matches = [path.name for path in root.iterdir() if descriptor_name(path.name)]
        if len(matches) != 1:
            raise ValueError('Select a project descriptor explicitly with --descriptor')
        name = matches[0]
    return read_descriptor(root, name)
