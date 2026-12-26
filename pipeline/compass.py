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
    if header not in (base, base + ['Tags']) or not lines[start].endswith('|'):
        raise ValueError('Invalid compass columns')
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
        tags = tuple(t.strip() for t in fields[3].split(',')) if fields[3:] and fields[3] else ()
        if len(set(tags)) != len(tags) or any(not re.fullmatch('[a-z][a-z0-9_-]*', t) for t in tags):
            raise ValueError(f'Invalid tags at line {i}')
        routes.append(Route(domain, required, area, tags))
    if not routes:
        raise ValueError('No routes')
    return routes


def compare(left, right):
    if not left or not right or any(not row.tags for row in (*left, *right)):
        return 'UNRESOLVED', []
    common = {t for r in left for t in r.tags} & {t for r in right for t in r.tags}
    return ('WAIT' if common else 'NO_TAG_CONFLICT'), sorted(common)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('file', type=Path)
    cli.add_argument('--left', type=int, nargs='+')
    cli.add_argument('--right', type=int, nargs='+')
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
    status, tags = compare(left, right)
    print(json.dumps(dict(status=status, shared=tags, left=left, right=right), default=asdict))
    return 0 if status == 'NO_TAG_CONFLICT' else 1


if __name__ == '__main__':
    raise SystemExit(main())
