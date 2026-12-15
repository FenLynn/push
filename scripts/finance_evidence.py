"""One-time entry point for V2 evidence. Default: read-only audit."""
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
from core.kv_client import CloudflareKVClient
from core.finance_evidence import run, require


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=['audit','start','resume'], default='audit')
    mode = parser.parse_args().mode
    if mode != 'audit':
        require(os.getenv('GITHUB_ACTIONS') == 'true'
                and os.getenv('GITHUB_WORKFLOW_REF','').lower() ==
                'fenlynn/push/.github/workflows/finance-evidence.yml@refs/heads/main'
                and os.getenv('GITHUB_EVENT_NAME') in (('workflow_dispatch',) if mode=='start'
                                                      else ('workflow_dispatch','schedule')),
                'Run only in the serialized main workflow')
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    result = run(CloudflareKVClient(timeout_seconds=60,direct=True),mode)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as file:
            print(f"原键已移除 {result['retired']}，剩余 {result['remaining']}；"
                  f"压缩证据和索引 {result['evidenceBytes']:,} 字节，"
                  f"按 KV 实读净释放 {result['netBytes']:,} 字节。", file=file)


if __name__ == '__main__':
    main()
