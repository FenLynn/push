"""Claim the existing daily Bilibili slot; never invent a new collection time."""
import os
from pathlib import Path
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.claim_scheduled_job import claim, D1RestClient, load_d1_env_file

BJT = timezone(timedelta(hours=8))


def canonical_slot(value, now):
    try:
        instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if instant.tzinfo is None:
            raise ValueError()
        local = instant.astimezone(BJT)
        if (local.date() != now.astimezone(BJT).date() or local.hour not in (8, 20)
                or local.minute != 23 or instant > now):
            raise ValueError()
        # The existing dispatcher ticks at :15. Normalize its timestamp within
        # the original minute so the tick and a same-day repair claim one slot.
        return instant.astimezone(timezone.utc).replace(second=0, microsecond=0).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Expected one of today\'s completed 08:23 or 20:23 Beijing slots') from None


def main():
    audit = os.getenv('AUDIT_ONLY') == 'true'
    if audit:
        claimed, reason = True, 'read-only audit'
    else:
        try:
            slot = canonical_slot(os.getenv('SCHEDULE_SLOT', ''), datetime.now(timezone.utc))
        except ValueError:
            print('Bilibili scheduled slot is invalid; collection suppressed.')
            return 1
        load_d1_env_file()
        claimed, reason = claim('bilibili', slot, D1RestClient(), os.getenv('GITHUB_RUN_ID', ''))
        if not claimed and reason != 'already claimed':
            print('Bilibili scheduled slot could not be confirmed; collection suppressed.')
            return 1
    output = os.getenv('GITHUB_OUTPUT')
    if output:
        with open(output, 'a', encoding='utf-8') as handle:
            handle.write('claimed=' + str(claimed).lower() + '\n')
            if not claimed:
                handle.write('uids=[]\n')
    print('BILIBILI_SLOT: ' + ('claimed' if claimed else 'already claimed') + '; ' + reason)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
