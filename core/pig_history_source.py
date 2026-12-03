"""Recover the source's complete weekly hog series, without AKShare/SQL.

Transaction prices (CNY/kg) and an index are distinct series; neither is spliced
with Soozhu's short daily quote history or with exchange futures prices.
"""
from __future__ import annotations

import datetime as dt
import json
import math

from core.macro_core_sources import OfficialMacroClient, row

URL = 'https://hqb.nxin.com/pigindex/getPigIndexChart.shtml?regionId=0'


def parse_pig_history(data, url=URL):
    records, seen = [], {}
    if not isinstance(data, dict) or not isinstance(data.get('data'), list):
        raise ValueError('Hog weekly history schema changed')
    for cells in data['data']:
        if not isinstance(cells, list) or len(cells) != 8:
            raise ValueError('Hog history columns changed; do not guess price positions')
        stamp = cells[0]
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
            raise ValueError('Hog observation date missing')
        date = dt.datetime.fromtimestamp(stamp / 1000, dt.timezone(dt.timedelta(hours=8))).date()
        if date > dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date():
            raise ValueError('Future hog observation rejected')
        if date in seen:
            if cells != seen[date]:
                raise ValueError('Conflicting duplicate hog observation dates')
            continue  # The live source repeats four identical rows; count once.
        seen[date] = cells
        for pos, metric, label, unit in [(6, 'transaction_price', '生猪成交均价（周度）', '元/公斤'),
                                          (1, 'index', '生猪市场交易价格指数（周度）', '点')]:
            value = cells[pos]
            if value is None or value == '':
                continue
            if isinstance(value, bool):
                raise ValueError('Boolean hog price rejected')
            value = float(value)
            if not math.isfinite(value) or value <= 0:
                raise ValueError('Invalid hog price/index; not replaced with zero')
            records.append(row(metric, label, value, date.isoformat(), unit, 'weekly', 'industry'))
    if not records:
        raise ValueError('Empty hog weekly history')
    return {'group': 'pig', 'url': url, 'source': '国家生猪市场/行情宝（周度交易均价与指数）',
            'title': '生猪市场（交易）价格指数与成交均价',
            'text': json.dumps(data, ensure_ascii=False, sort_keys=True),
            'publishedAt': None, 'publishedDate': None, 'schema': 'hog-weekly-history-v1',
            'records': sorted(records, key=lambda r: (r['date'], r['metric']))}


class PigHistoryClient(OfficialMacroClient):
    hosts = OfficialMacroClient.hosts | {'hqb.nxin.com'}

    def collect(self, source='pig', limit=8):
        if source != 'pig':
            raise ValueError('Unsupported hog source')
        yield parse_pig_history(json.loads(self.get(URL)))
