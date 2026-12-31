"""Preview or apply a SEAP installation for Hermes. No Unreal project files are written."""
import argparse
import json
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.config import DEFAULTS
from pipeline.hermes import PACKS, ROLES, manage


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=['install', 'doctor', 'uninstall'], nargs='?', default='install')
    cli.add_argument('--home', type=Path, default=Path.home() / '.seap-hermes')
    cli.add_argument('--config-dir', type=Path, default=DEFAULTS)
    cli.add_argument('--expect-distribution', help='Require this reviewed distribution fingerprint before applying')
    cli.add_argument('--packs', choices=PACKS, nargs='+')
    cli.add_argument('--roles', choices=ROLES, nargs='+')
    cli.add_argument('--only', nargs='+', help='Keep core and these procedures from selected packs')
    cli.add_argument('--reconnect', action='store_true', help='Use inspected residual folders without replacing files')
    cli.add_argument('--linked', action='store_true', default=None,
                     help='Follow source skill directories during development')
    cli.add_argument('--apply', action='store_true', help='Write changes; preview by default')
    cli.add_argument('--force', action='store_true', help='Back up and replace prompt and skill files, never existing host settings')
    args = cli.parse_args()
    try:
        result = manage(**vars(args))
        if args.action == 'doctor':
            result['flow_v1'] = dict(delivery='INSPECTED', policy='NOT_CHECKED',
                                     worker_tools='NOT_CHECKED', bridge='NOT_CHECKED',
                                     isolated_verification='NOT_CHECKED', live_receipt='NOT_CHECKED')
        print(json.dumps(result, indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    main()
