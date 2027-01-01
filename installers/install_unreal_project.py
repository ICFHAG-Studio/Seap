"""Install SEAP settings, Task Compass and Actor template in one Unreal project. No engine or Hermes changes."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.project import manage


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', nargs='?', default='install', choices=['install', 'doctor', 'uninstall'])
    cli.add_argument('--project', required=True, type=Path, help='Directory containing one .uproject')
    cli.add_argument('--expect-distribution', help='Require this reviewed distribution fingerprint before applying')
    cli.add_argument('--apply', action='store_true', help='Write changes; preview by default')
    try:
        print(json.dumps(manage(**vars(cli.parse_args())), indent=2))
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    main()
