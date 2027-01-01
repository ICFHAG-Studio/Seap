"""Preview, install and check a project or Hermes home without staging files."""
import argparse
from pathlib import Path

from pipeline.config import plain
from pipeline.local_ignore import exclusions, append_exclusions
from pipeline.project import ProjectUpdate
from pipeline.providers import checked_project
from pipeline.update import MergeError, preview


def install_team(root, args):
    from pipeline.hermes import CopyUpdate, manage as team
    update = CopyUpdate(root, args.roles, args.packs, config_dir=args.config_dir)
    record = update.record
    if record and record['linked']:
        raise ValueError('This is a linked Hermes installation; use the matching dedicated installer')
    if args.migrate_additive is not None:
        return migrate_team(update, args)
    if update.engine.interrupted() or (record is not None and not args.force):
        print('Hermes home:', root)
        print('Roles:', ', '.join(update.selection['roles']))
        if update.engine.interrupted():
            return recover_update(update, args)
        pending = update.engine.pending()
        if pending is not None:
            return handle_pending(update, args, pending)
        if args.continue_update or args.abort:
            raise ValueError('No pending update session')
        plan = update.inspect()
        if update.noop:
            print('NO_OP: no Hermes copy update needed. Use doctor to inspect delivery.')
            return
        print_plan('UPDATE', plan, args.diff)
        if update.unproven:
            print('Legacy text without a proven base stays unchanged:', *update.unproven)
        print('Host configuration and existing .ToMerge files are not inspected or updated.')
        if args.preview or args.diff or (not args.apply and not confirm('Update these Hermes files?')):
            return
        update.check()
        result = update.engine.apply(plan, update.prepare_receipt)
        if result.status == 'conflict':
            show_conflicts(result)
            return 1
        print('Hermes copy updated. Use doctor to inspect delivery.')
        return
    if args.continue_update or args.abort:
        raise ValueError('No pending update session')
    if args.force and record and record['distribution'] != update.stamp:
        raise ValueError('--force is not an update fallback; preview the update without --force')
    if args.force and record and record['sources'] != update.sources:
        raise ValueError('--force cannot change Hermes sources; use --config-dir with the original Hermes settings')
    options = dict(roles=args.roles, packs=args.packs, force=args.force, seed_copy=True,
                   config_dir=update.config_dir)
    plan = team(root, 'install', **options)
    print('Hermes home:', root)
    print('INSTALL')
    print('Roles:', ', '.join(plan['roles']))
    print('Create:', len(plan['create']), 'Replace:', len(plan['replace']))
    for key in ('replace', 'to_merge'):
        for name in plan[key]:
            print(key, name)
    if args.diff:
        before = update.engine.inputs()
        for name, data in sorted(update.text.items()):
            diff = preview(None, before[name], data).diff
            if diff:
                print(name)
                print(diff, end='')
    if args.preview or args.diff:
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
        print('Use doctor to inspect delivery.')


def migrate_team(update, args):
    from pipeline.hermes import ROOT

    if update.engine.interrupted():
        print('RECOVER: rerun with the same incoming toolkit and settings, without migration flags.')
        return 1
    pending = update.engine.pending()
    if pending is not None and not args.continue_update:
        show_conflicts(pending)
        return 1
    if pending is None and args.continue_update:
        raise ValueError('No pending update session')
    previous = checked_project(args.migrate_additive)
    if (previous.is_relative_to(update.home) or update.home.is_relative_to(previous)
            or previous == ROOT):
        raise ValueError('Use a separate previous toolkit, outside the Hermes home')
    plan = update.inspect_additive(previous)
    if update.noop:
        print('NO_OP: no Hermes copy migration needed. Use doctor to inspect delivery.')
        return
    print('Hermes home:', update.home)
    print('Roles:', ', '.join(update.selection['roles']))
    print('Packs:', ', '.join(update.selection['packs']))
    print('Only:', ', '.join(update.selection['only'] or ()) or '(no filter)')
    print('Previous distribution:', update.record['distribution'])
    print('Incoming distribution:', update.stamp)
    print_plan('MIGRATE_ADDITIVE', plan, args.diff, create=update.additions)
    for name in sorted(update.additions):
        print('sha256', update.sources[name], name)
    for name in update.unowned:
        print('keep unowned', name)
    print('Migration seal:', plan.seal)
    if not (args.apply or args.continue_update):
        return
    if args.expect_migration != plan.seal:
        raise ValueError('Missing or mismatched --expect-migration seal; preview again')
    update.check()
    if args.continue_update:
        update.engine.continue_update(pending.session, update.prepare_additive_receipt,
                                      before_commit=update.check_additive_inputs)
    else:
        result = update.engine.apply(plan, update.prepare_additive_receipt,
                                     before_commit=update.check_additive_inputs)
        if result.status == 'conflict':
            show_conflicts(result)
            print('Continue with the same migration flags and seal; abort without migration flags.')
            return 1
    print('Hermes additive migration applied. Use doctor to inspect delivery.')


def confirm(question):
    if input(question + ' [y/N] ').strip().lower() in ('y', 'yes'):
        return True
    print('Cancelled. No files written.')
    return False


def show_conflicts(pending):
    print('CONFLICT:', pending.session)
    for name, path in pending.resolutions.items():
        print(f'  {name}: {path}')
    print('Live files unchanged by the conflict. Edit the results, then rerun with --continue or --abort.')


def recover_update(update, args):
    print('RECOVER: an interrupted transaction must be checked before a new preview.')
    if args.preview or args.diff:
        return 1
    if args.continue_update or args.abort:
        raise ValueError('Run install.py PATH --apply to recover before continuing or aborting')
    if args.apply or confirm('Recover the interrupted installation?'):
        update.check_recovery()
        print('Recovery:', update.engine.recover().status)
        print('Rerun install.py PATH to inspect the target.')


def handle_pending(update, args, pending):
    if args.abort:
        update.engine.abort(pending.session)
        print('Conflict session discarded. Live files unchanged.')
    elif args.continue_update:
        update.inspect()
        update.check()
        update.engine.continue_update(pending.session, update.prepare_receipt)
        print('Update applied.')
    else:
        show_conflicts(pending)
        return 1


def print_plan(action, plan, show_diff, *, create=()):
    print(action)
    for name, entry in sorted(plan.entries.items()):
        print('create' if action == 'INSTALL' or name in create else entry.status, name)
        if show_diff and entry.diff:
            print(entry.diff, end='')


def finish_exclusions(update, args, *, confirmed_plan=None):
    git_id, engine, plan, finish = update.exclusions_completion()
    print('PENDING_EXCLUSIONS: finish the initial local Git exclusions.')
    if args.no_local_ignore:
        print('Local exclusions not changed; rerun without --no-local-ignore to finish.')
        return
    ignore = exclusions(update.root, pending=git_id)
    if confirmed_plan is not None and ignore != confirmed_plan:
        raise ValueError('Local exclusions changed; preview again')
    if ignore:
        print('refresh .git/info/exclude (keep .ToMerge visible):', *ignore.missing)
    if args.preview or args.diff:
        return
    if not (confirmed_plan is not None or args.apply or confirm('Finish local Git exclusions?')):
        return
    update.check(pending_exclusions=True)
    if engine.preview().seal != plan.seal or exclusions(update.root, pending=git_id) != ignore:
        raise ValueError('Project or local exclusions changed; preview again')
    if ignore:
        append_exclusions(ignore)

    def prepare(files):
        if exclusions(update.root, pending=git_id) is not None:
            raise ValueError('Local exclusions still pending; preview again')
        return finish(files)

    engine.apply(plan, prepare)
    print('Local Git exclusions complete. Rerun to inspect any toolkit update.')


def install_project(root, args):
    update = ProjectUpdate(root)
    print(f"{'Unreal' if update.unreal else 'Generic'} project: {root}")
    if update.engine.interrupted():
        update.check_recovery_toolkit()
        print('RECOVER: an interrupted transaction must be checked before a new preview.')
        if args.preview or args.diff:
            return 1
        if args.continue_update or args.abort:
            raise ValueError('Run install.py PATH --apply to recover before continuing or aborting')
        if args.apply or confirm('Recover the interrupted installation?'):
            update.check()
            print('Recovery:', update.engine.recover().status)
            print('Rerun install.py PATH to inspect the project.')
        return
    pending = update.engine.pending()
    if pending is not None:
        if args.abort:
            update.engine.abort(pending.session)
            print('Conflict session discarded. Live files unchanged.')
            return
        if not args.continue_update:
            show_conflicts(pending)
            return 1
        update.inspect()
        update.check()
        update.engine.continue_update(pending.session, update.prepare_receipt)
        print('Verified project settings. Update applied.')
        return
    if args.continue_update or args.abort:
        raise ValueError('No pending update session')
    plan = update.inspect()
    if update.action == 'PENDING_EXCLUSIONS':
        return finish_exclusions(update, args)
    print_plan(update.action, plan, args.diff)
    if update.action == 'INSTALL':
        for name, data in update.local.items():
            if data is not None and name not in plan.entries:
                print('keep', name)
    if update.unproven:
        print('Legacy paths without a proven base are kept (including absence):', *update.unproven)
        print('Back up the project and original receipt; compare these files manually with the previous toolkit.')
    if update.action == 'NO_OP':
        print('Verified project settings. No changes.')
        return
    print('write receipt', update.receipt)
    ignore = (exclusions(root) if update.action == 'INSTALL' and not args.no_local_ignore else None)
    if ignore:
        print('refresh .git/info/exclude (keep .ToMerge visible):', *ignore.missing)
    if args.preview or args.diff:
        return
    if not args.apply and not confirm(f'{update.action.title()} these project files?'):
        return
    update.check()
    def prepare(files):
        if ignore and exclusions(root) != ignore:
            raise ValueError('Local excludes changed; preview again')
        return update.prepare_receipt(files, pending_excludes=ignore.git_id if ignore else None)

    result = update.engine.apply(plan, prepare)
    if result.status == 'conflict':
        show_conflicts(result)
        return 1
    if ignore:
        finish_exclusions(update, args, confirmed_plan=ignore)
    print('Verified project settings. Compare any .ToMerge files manually.')


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument('project', type=Path, help='Project or Hermes data root')
    cli.add_argument('--apply', action='store_true', help='Apply without prompting')
    cli.add_argument('--preview', action='store_true', help='Show changes only')
    cli.add_argument('--no-local-ignore', action='store_true', help='Do not add local Git exclusions')
    cli.add_argument('--diff', action='store_true', help='Show the text comparison without writing')
    cli.add_argument('--continue', dest='continue_update', action='store_true', help='Apply edited conflict results')
    cli.add_argument('--abort', action='store_true', help='Discard the pending conflict session')
    from pipeline.hermes import ROLES, PACKS
    cli.add_argument('--hermes', action='store_true', help='Explicitly select a Hermes data root')
    cli.add_argument('--config-dir', type=Path, help='SEAP settings directory used for Hermes delivery')
    cli.add_argument('--roles', nargs='+', choices=ROLES)
    cli.add_argument('--packs', nargs='+', choices=PACKS)
    cli.add_argument('--force', action='store_true', help='Back up and replace selected Hermes prompts and skill files')
    cli.add_argument('--migrate-additive', type=Path, metavar='PREVIOUS_TOOLKIT',
                     help='Preview the bounded Hermes reference migration against the original toolkit')
    cli.add_argument('--expect-migration', metavar='SEAL', help='Require this exact reviewed migration plan')
    args = cli.parse_args()
    if sum((args.apply, args.preview or args.diff, args.continue_update, args.abort)) > 1:
        cli.error('Choose --apply, --preview/--diff, --continue or --abort')
    if args.expect_migration is not None and (args.migrate_additive is None or not (args.apply or args.continue_update)):
        cli.error('--expect-migration requires --migrate-additive and --apply or --continue')
    if args.migrate_additive is not None and (args.force or args.abort):
        cli.error('--migrate-additive cannot be combined with --force or --abort')
    try:
        root = checked_project(args.project)
        profiles = plain(root / 'profiles')
        detected = (root / '.seap-install.json').is_file() or (profiles.is_dir() and (
            (root / 'config.yaml').is_file() or any((profiles / r / 'SOUL.md').is_file() for r in ROLES)))
        if detected or args.hermes:
            if args.force and (args.diff or args.continue_update or args.abort):
                raise ValueError('--force cannot be combined with --diff, --continue or --abort')
            if any(root.glob('*.uproject')) or (root / '.seap').exists() or args.no_local_ignore:
                raise ValueError('Ambiguous Hermes and project targets')
            return install_team(root, args)
        if args.config_dir is not None:
            raise ValueError('--config-dir is only supported for a Hermes data root')
        if args.force or args.roles or args.packs or args.migrate_additive or root.parent.name.lower() == 'profiles':
            raise ValueError('Select a Hermes data root, not a project or individual profile')
        return install_project(root, args)
    except EOFError:
        cli.error('No confirmation received; use --preview or --apply')
    except (OSError, ValueError, MergeError) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
