"""Preview or apply an approved interactive test plan."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .model import Refused, parse
from .runner import approve, run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('plan', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--preview', action='store_true', help='show the plan without launching (default)')
    mode.add_argument('--apply', action='store_true', help='run on the approved isolated Windows desktop')
    parser.add_argument('--approved-plan-sha256', help='independently recorded SHA-256 of the exact plan bytes')
    args = parser.parse_args(argv)
    try:
        with args.plan.open('rb') as stream:
            raw = stream.read(65537)
        if args.apply:
            if args.approved_plan_sha256 is None:
                raise Refused('--apply requires --approved-plan-sha256')
            proof = run(approve(raw, args.approved_plan_sha256))
            status = {'PASS': 0, 'BLOCKED': 2}.get(proof['status'], 1)
        else:
            if args.approved_plan_sha256 is not None:
                raise Refused('--approved-plan-sha256 is only used with --apply')
            plan = parse(raw)
            proof = {
                'status': 'PREVIEW', 'native_dialog_verified': False, 'plan_sha256': plan.digest,
                'cwd': str(plan.cwd), 'argv': plan.command(), 'desktop': plan.desktop,
                'run_dir': str(plan.run_dir), 'exe_sha256': plan.exe_sha256,
                'dialog': asdict(plan.dialog), 'expected_result': plan.result,
                'save': plan.save.as_posix(), 'timeout_seconds': plan.timeout,
                'prerequisites_checked': False,
                'note': 'No child launched. Review the full plan and trusted command before approval.',
            }
            status = 0
    except (OSError, ValueError, RecursionError) as exc:
        proof = {'status': 'BLOCKED', 'native_dialog_verified': False, 'reason': str(exc)}
        status = 2
    except KeyboardInterrupt:
        proof = {'status': 'INTERRUPTED', 'native_dialog_verified': False}
        status = 130
    print(json.dumps(proof, indent=2))
    return status


if __name__ == '__main__':
    raise SystemExit(main())
