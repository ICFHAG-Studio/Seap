"""Preview, install and check a project or Hermes home without staging files."""
import argparse
from pathlib import Path

from pipeline.config import plain, settings
from pipeline.project import manage
from pipeline.local_ignore import exclusions, append_exclusions
from pipeline.__main__ import init


def install_team(root, args):
    from pipeline.hermes import manage as team
    options = dict(roles=args.roles, packs=args.packs, force=args.force)
    plan = team(root, 'install', **options)
    print('Hermes home:', root)
    print('Roles:', ', '.join(plan['roles']))
    print('Create:', len(plan['create']), 'Replace:', len(plan['replace']))
    for key in ('replace', 'to_merge'):
        for name in plan[key]:
            print(key, name)
    if args.preview:
        return
    if not args.apply and input('Install these Hermes files? [y/N] ').strip().lower() not in ('y', 'yes'):
        print('Cancelled. No files written.')
        return
    if team(root, 'install', **options) != plan:
        raise ValueError('Installation plan changed; preview again')
    result = team(root, 'install', apply=True, expect_distribution=plan['distribution'], **options)
    print('Installed.' if result['changed'] else 'No changes.')
    if result['to_merge']:
        print('Review local differences before using these profiles.')
    else:
        team(root, 'doctor')
        print('Verified Hermes files.')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('project', type=Path, help='Project or Hermes data root')
    cli.add_argument('--apply', action='store_true', help='Apply without prompting')
    cli.add_argument('--preview', action='store_true', help='Show changes only')
    cli.add_argument('--no-local-ignore', action='store_true', help='Do not add local Git exclusions')
    cli.add_argument('--update', action='store_true', help='Reconcile project templates with this checkout')
    from pipeline.hermes import ROLES, PACKS
    cli.add_argument('--hermes', action='store_true', help='Explicitly select a Hermes data root')
    cli.add_argument('--roles', nargs='+', choices=ROLES)
    cli.add_argument('--packs', nargs='+', choices=PACKS)
    cli.add_argument('--force', action='store_true', help='Back up and replace selected Hermes prompts and skill files')
    args = cli.parse_args()
    if args.apply and args.preview:
        cli.error('Choose either --apply or --preview')
    try:
        root = plain(args.project).resolve(strict=True)
        if not root.is_dir():
            raise ValueError('Expected an existing project directory')
        profiles = plain(root / 'profiles')
        detected = (root / '.seap-install.json').is_file() or (profiles.is_dir() and (
            (root / 'config.yaml').is_file() or any((profiles / r / 'SOUL.md').is_file() for r in ROLES)))
        if detected or args.hermes:
            if any(root.glob('*.uproject')) or (root / '.seap').exists() or args.no_local_ignore:
                raise ValueError('Ambiguous Hermes and project targets')
            return install_team(root, args)
        if args.force or args.roles or args.packs or root.parent.name.lower() == 'profiles':
            raise ValueError('Select a Hermes data root, not a project or individual profile')
        config = plain(root / '.seap')
        unreal = any(p.suffix.lower() == '.uproject' for p in root.iterdir())
        print(f"{'Unreal' if unreal else 'Generic'} project: {root}")
        receipt = plain(config / 'unreal-install.json')
        action = 'install'
        if unreal and receipt.is_file():
            import json
            from pipeline.config import distribution
            record = json.loads(receipt.read_text(encoding='utf-8'))
            if not isinstance(record, dict):
                raise ValueError('Invalid project receipt')
            if args.update or record.get('distribution') != distribution():
                action = 'update'
        if action == 'update':
            plan = manage(root, action)
            stamp = plan['distribution']
            pending = plan['changed']
            for name in plan['create']:
                print('create', name)
            for name in plan['preserved']:
                print('keep', name)
            if pending:
                print('update .seap/unreal-install.json')
        elif unreal:
            plan = manage(root, 'install')
            stamp = plan['distribution']
            pending = not (config / 'unreal-install.json').exists()
            for name in plan['managed']:
                print('create' if pending else 'installed', name)
            for name in plan['preserved']:
                print('keep', name)
            if pending:
                print('create .seap/unreal-install.json')
        else:
            if (config / 'unreal-install.json').exists():
                raise ValueError('Existing Unreal installation; check the project descriptor')
            settings(config, missing_defaults=True)
            pending = init(root, False)
        ignore = None if args.no_local_ignore else exclusions(root)
        if ignore:
            print('refresh .git/info/exclude (keep .ToMerge visible):', *ignore[2])
        if args.preview:
            return
        if pending or ignore:
            if not args.apply and input('Install these files? [y/N] ').strip().lower() not in ('y', 'yes'):
                print('Cancelled. No files written.')
                return
            if unreal:
                if manage(root, action, expect_distribution=stamp) != plan:
                    raise ValueError('Project changed during preview; run again')
                manage(root, action, apply=True, expect_distribution=stamp)
            else:
                init(root, True, expected=pending)
        if unreal:
            manage(root, 'doctor', expect_distribution=stamp)
        else:
            settings(config)
        if ignore:
            if exclusions(root) != ignore:
                raise ValueError('Local excludes changed; rerun to finish setup')
            append_exclusions(ignore)
        print('Verified project settings. Compare any .ToMerge files manually.')
    except EOFError:
        cli.error('No confirmation received; use --preview or --apply')
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    main()
