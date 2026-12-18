"""Manual verification of the one-time provenance cutover; default is read-only."""
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
from core.kv_client import CloudflareKVClient
from core.finance_cutover import run, require


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=['audit','stage','retire'], default='audit')
    mode = parser.parse_args().mode
    if mode != 'audit':
        require(os.getenv('GITHUB_ACTIONS') == 'true'
                and os.getenv('GITHUB_WORKFLOW_REF','').lower() ==
                'fenlynn/push/.github/workflows/finance-evidence.yml@refs/heads/main'
                and os.getenv('GITHUB_EVENT_NAME') == 'workflow_dispatch'
                and os.getenv('MODE') == mode, 'Only the serialized manual main workflow')
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    run(CloudflareKVClient(timeout_seconds=65,direct=True),mode)


if __name__ == '__main__':
    main()
