# Review index valuation recovery — 2026-12-04

Only public source observations are archived in immutable KV. No D1, wrangler,
daily expansion, interpolation, or substitute index is used.

| Exact index | Source indexCode | Observed first date | Source snapshots at audit |
| --- | --- | --- | --- |
| 上证50 | 000016.SH | 2005-01-31 | 264 |
| 创业板指 | 399006.SZ | 2010-06-30 | 199 |
| 科创50 | 000688.SH | 2020-07-31 | 78 |
| 中证500 | 000905.SH | 2007-01-31 | 240 |
| 中证1000 | 000852.SH | 2014-10-31 | 147 |

Source: public `legulegu.com/api/stockdata/index-basic-pe`, indexCode above.
The public response contains monthly snapshots and a current observation;
all original dates are retained, including multiple published snapshots in a
month. `addTtmPe` is the aggregate TTM PE; `middleTtmPe` is the median TTM PE.
These are distinct definitions and are not combined into one series.

Existing 沪深300 aggregate/median series remain unchanged in `marketreview`.
Existing 上证平均PE remains in `marketpe` (1999-01-29 onward); it is a market
average PE, not relabeled as a median or TTM aggregate index PE.

科创50 cannot have ten years of actual history: SSE released real-time quotes
on 2020-07-23. No artificial pre-launch valuation is created.
Official reference: https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20200619_5130648.shtml

Unavailable public index identities (e.g. 000922.SH, 000985.SH on this endpoint)
are not silently replaced by a different index or board.

Validation: nine native-recovery unit tests pass; all five live index endpoints
returned the exact monthly dates above and passed the existing cadence check.
The regular single-writer workflow imports full history on first introduction,
then revisits only recent source revisions while retaining every old KV shard.
