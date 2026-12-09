"""Prepare the bounded macOS matrix from the current cloud registry."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.bilibili_registry import UID, load_kv_environment, read_registry
from core.runtime_env import load_runtime_env


def main():
    load_runtime_env()
    load_kv_environment(os.getenv('ENV_TEXT'))
    try:
        registry = read_registry()
        requested = os.getenv('REQUESTED_UIDS', '').strip()
        uids = [uid.strip() for uid in requested.split(',')] if requested else registry['uids']
        if len(uids) > 50 or any(not UID.fullmatch(uid) for uid in uids):
            raise ValueError('Invalid requested UID')
        uids = list(dict.fromkeys(uids))
        # Restrict manual inputs to subscribed owners. Inactive authors must not
        # be re-enabled by a validation run or an old repository JSON file.
        if any(uid not in registry['uids'] for uid in uids):
            raise ValueError('UID not subscribed')
        output = os.getenv('GITHUB_OUTPUT')
        if output:
            with open(output, 'a', encoding='utf-8') as handle:
                handle.write('uids=' + json.dumps(uids, separators=(',', ':')) + '\n')
        print(json.dumps({'cloudSubscriptions': len(registry['uids']), 'selected': len(uids)}))
        return 0
    except (RuntimeError, ValueError):
        print('BILIBILI_REGISTRY: cloud read failed; collection and notification stopped safely.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
