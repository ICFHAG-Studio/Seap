"""Read-only comparison of declared task domains. Never grants a write lock."""
import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Route:
    domain: str
    required: str
    area: str
    tags: tuple[str, ...]
    paths: tuple[str, ...]
    depends: tuple[str, ...]
    resources: tuple[str, ...]


def cells(line):
    return [c.strip().replace(r'\|', '|') for c in re.split(r'(?<!\\)\|', line[1:-1])]


def parse(text):
    lines = [line.strip() for line in text.splitlines()]
    starts = [i for i, line in enumerate(lines) if re.match(r'^\|\s*Task domain\s*\|', line)]
    if len(starts) != 1:
        raise ValueError('Expected one Task domain table')
    start = starts[0]
    base = ['Task domain', 'Required', 'Main Implementation area']
    header = cells(lines[start])
    if header != base + ['Tags', 'Paths', 'Depends', 'Resources'] or not lines[start].endswith('|'):
        raise ValueError('Expected seven compass columns: Task domain, Required, Main Implementation area, Tags, Paths, Depends, Resources')
    routes = []
    names = set()
    for i, line in enumerate(lines[start + 1:], start + 2):
        if not line:
            break
        fields = cells(line)
        if not line.startswith('|') or not line.endswith('|') or len(fields) != len(header):
            raise ValueError(f'Invalid row at line {i}')
        if i == start + 2:
            if not all(re.fullmatch(':?-{3,}:?', x) for x in fields):
                raise ValueError('Invalid table separator')
            continue
        domain, required, area = fields[:3]
        if not all(fields[:3]) or domain.casefold() in names:
            raise ValueError(f'Missing data or duplicate domain at line {i}')
        names.add(domain.casefold())
        lists = [tuple(part.strip() for part in cell.split(',')) if cell else () for cell in fields[3:]]
        tags, paths, depends, resources = lists
        if any(len(set(items)) != len(items) or not all(items) for items in lists):
            raise ValueError(f'Empty or duplicate entry at line {i}')
        if any(not re.fullmatch('[a-z][a-z0-9_-]*', t) for t in tags + resources):
            raise ValueError(f'Invalid tag or resource at line {i}')
        from .flow import path_key
        for path in paths:
            path_key(path)
        routes.append(Route(domain, required, area, tags, paths, depends, resources))
    known = {row.domain for row in routes}
    for row in routes:
        if not set(row.depends) <= known or row.domain in row.depends:
            raise ValueError(f'Invalid dependency for {row.domain}')
    if not routes:
        raise ValueError('No routes')
    return routes


def compare(left, right, *, isolated=False):
    if not left or not right or any(not row.tags for row in (*left, *right)):
        return 'UNRESOLVED', []
    common = {t for r in left for t in r.tags} & {t for r in right for t in r.tags}
    if isolated and common:
        return 'REVIEW_OVERLAP', sorted(common)
    return ('WAIT' if common else 'NO_TAG_CONFLICT'), sorted(common)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('file', type=Path)
    cli.add_argument('--left', type=int, nargs='+')
    cli.add_argument('--right', type=int, nargs='+')
    cli.add_argument('--isolated', action='store_true', help='Compare already isolated writers for landing review')
    args = cli.parse_args()
    try:
        rows = parse(args.file.read_text(encoding='utf-8-sig'))
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    if not args.left and not args.right:
        for i, row in enumerate(rows, 1):
            print(i, row.domain, ','.join(row.tags) or '(untagged)')
        return 0
    if not args.left or not args.right or any(i < 1 or i > len(rows) for i in args.left + args.right):
        cli.error('Select valid 1-based route numbers on both sides')
    left, right = [[rows[i - 1] for i in ids] for ids in (args.left, args.right)]
    status, tags = compare(left, right, isolated=args.isolated)
    print(json.dumps(dict(status=status, shared=tags, left=left, right=right), default=asdict))
    return 0 if status in ('NO_TAG_CONFLICT', 'REVIEW_OVERLAP') else 1


if __name__ == '__main__':
    raise SystemExit(main())
