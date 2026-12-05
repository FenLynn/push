"""Verify / refresh existing life snapshots without sending push notifications."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--module', choices=['life', 'damai', 'all'], default='all')
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--env-file', type=Path, default=ROOT / '.env')
    parser.add_argument('--direct', action='store_true', help='Ignore local proxy variables for this verification process only')
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(args.env_file)
    if args.direct:
        for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
            os.environ.pop(key, None)
    from core.dashboard_snapshot import export_dashboard_snapshot
    from sources.life.source import LifeSource
    from sources.damai.source import DamaiSource
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    modules = {}
    if args.module in ('life', 'all'):
        modules['life'] = LifeSource().collect_snapshot()
    if args.module in ('damai', 'all'):
        modules['damai'] = DamaiSource(snapshot_only=True).collect_snapshot()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(modules, ensure_ascii=False, indent=2), encoding='utf-8')
    failed = False
    for name, payload in modules.items():
        statuses = payload.get('sourceStatus') or {}
        report = {'module': name, 'counts': payload.get('summary'), 'sources': statuses}
        if args.publish:
            # Never replace production with an entirely failed collection.
            if not any(info.get('state') == 'fresh' for info in statuses.values()):
                report['published'] = False
                failed = True
            else:
                result = export_dashboard_snapshot(name, payload)
                report['published'] = bool(result.get('success'))
                failed |= not report['published']
        print(json.dumps(report, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
