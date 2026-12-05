# Native valuation archive (2026-12-05)

Pure KV. No D1, CLI deployment, estimated days, monthly-to-daily expansion, or
cross-provider series splicing. Rollback baseline: `13a9838`; the old macro
archive is not deleted. Five duplicate legacy index collection jobs stop; their
parsers and existing records remain available for rollback.

## Verified coverage and definitions

- Eastmoney `RPT_VALUEINDUSTRY_DET`: 308,128 rows across 128 historical industry
  identities (127 active), generally 2017-01-03 to 2026-12-04. PE_TTM, PE_LAR,
  PB_MRQ and PS_TTM stay separate. Choice industry classifications are not
  relabelled as an SWS or CSI index. `016147` is animal husbandry including pigs,
  not a pure pork index. The discontinued sports industry retains its last date.
- CSI official `*indicator.xls`: PE1/PE2 and dividend yield1/2 retain the original
  total-capital/calculation-capital definitions. The verified files contained
  only 20 actual dates, 2026-11-09 to 2026-12-04, not a decade. Availability can
  be restricted by the source (403); failures retain data and report status.
  No challenge bypass or fabricated history is used.
- Legu public index histories: original monthly snapshots, separately labelled.
  The moving latest point is reconciled, not accumulated as fake monthly days.
  The genuine latest-day observation is also kept in a separate daily archive
  starting at collection time. It does not imply historical daily coverage.
- CSI's public historical-chart endpoint `csindex-home/perf/index-perf` also
  supplies `peg`. The official chart explicitly labels this field **PETTM /
  滚动市盈率**, not the PEG growth ratio and not the indicator file's PE1/PE2.
  It is archived independently as `csi_history/<code>/pe_ttm`. Direct source
  probes on 2026-12-05 verified 2016-12-05–2026-12-04 for new energy and the
  older core indices; innovative drug has actual valuations from 2019-04-15,
  STAR50 from 2020-07-06. No pre-valuation price rows become PE observations.
- The historical API inserts non-trading start anchors and has a stray
  2018-06-18 holiday record. Independently verified SSE day-bar session dates
  filter these out. That calendar contributes no prices/valuations and never
  fills missing dates. One bounded chart request per index avoids excessive
  year-by-year requests. A 401/403 stops further requests to that endpoint for
  this run; failures are visible and keep prior history. No challenge bypass.
- ChiNext is not covered by the CSI chart. Its separately named
  `funddb_daily/399006/provider_pe` uses the unauthenticated public index chart
  at funddb.cn (not its paid tools). Verified source range:
  2016-12-05–2026-12-04, 2,429 sessions. The page calls this PE but does not
  disclose aggregation details. Accordingly it is **not** renamed PETTM,
  market-average PE, or Legu aggregate PE, and is never spliced into those.
- New long daily providers are preferred on new selections. A one-time UI
  upgrade moves the old short-file/monthly default to the available long daily
  series; subsequent explicit choices survive refresh/reload. Source captions
  distinguish recent PE1/PE2 from historical PETTM and show the starting year.

## Storage and update contract

### PB and dividend-yield expansion

`funddb_pb/<code>/pb` and `funddb_yield/<code>/dividend_yield` are separate
source identities. They never alter the immutable metrics contract of the
existing ChiNext PE object or splice the provider's values into CSI/Choice.
Only the unauthenticated public chart's PB/股息率 labels are used; weighting
details are not disclosed, and dividend yield is not relabelled TTM or CSI D/P1/2.
Values are archived in the provider's native multiples/percentage units.

Fourteen verified index identities support these metrics. The public provider
does not list 300地产 (000952), so that identity is not substituted; Choice's
房地产开发/房地产服务 industries retain their existing independent daily PB.
Most new histories reach 2016-12-05. Innovative drug and photovoltaic themes
start 2019-04-22; STAR50 PB starts 2019-12-31 and yield starts 2020-05-07. These
provider-specific retrospective ranges are not made equal to CSI PETTM ranges.
Some photovoltaic/animal-husbandry sessions are missing. Independently verified
session gaps are marked null solely to break chart lines, never interpolated;
manifest metric counts include only actual finite observations, not null gaps.

The measured complete expansion dry run contains 28 objects in 44 compressed
parts, 589,081 bytes including metadata, with 46 planned writes (budget and
manifest included). Routine collection only merges the recent 14-day overlap;
the existing run/day budgets still apply. Source failures retain old data and
report a failed collection step rather than silently returning empty history.

`dashboard:valuation:v1` is the manifest. Immutable parts under
`valuation:history:v1:` are grouped by source and closed year, or source and
current-year month. Each object is a deterministic gzip/base64 column block.
Dates, nulls, negatives and original numeric precision are retained. Revisions
store only genuinely changed values. No timestamp/URL is repeated per value.

The full industry dry run used 21 parts and about 14.44 MB including metadata.
Only the recent 14-day overlap is fetched in routine industry updates. Unchanged
data creates no new part. Old months fold into annual parts after year rollover.
Superseded parts get a seven-day reader grace, then only those exact keys are
eligible for cleanup. A checksum and manifest revision guard publication;
readers never fall back to SQL. An incomplete page set is not published as a
complete year. A source failure leaves its previously verified observations.

The existing serialized GitHub workflow is the only writer. Collector coverage
reports are workflow artifacts, not checked-in datasets. Worker bulk reads
validate checksums and inflate only the selected object. Browser raw curves
preserve invalid/non-positive values; positive-sample percentiles exclude them,
never mix cadence/providers, and state actual observed dates and sample count.

If free KV writes are exhausted, no paid upgrade is attempted and the old
manifest is retained. A temporary compressed CI retry file goes into the
existing resumable workflow cache, not a public alternate backend. It is removed
after successful publication. Retry reuse checks the parent manifest revision
and exact immutable part hashes; completed staged keys are not written again.
The workflow exposes a deferred-publication failure instead of claiming data is
live. This step does not prevent unrelated collectors from attempting updates.
The small valuation-only daily job runs at 08:05 Beijing after the UTC daily
budget reset, reusing the same single-writer workflow/cache. Existing full
finance dispatches can still refresh recent values; unchanged history adds no
new snapshot. Scheduling is not an assertion that a source publishes every day.

## Recovery and limits verified 2026-12-05

The new GitHub cron had no actual run after 08:05, although it was active.
Do not report a configured schedule as a verified execution. A valuation-only
manual dispatch restored the archive successfully at 09:37 Beijing. This proved
the prior day's write limit had reset; the failure was not a full storage volume.

The daily workflow now also follows the trusted main-branch `Module: Morning
Push` run created during 00:00–00:59 UTC, dispatched by the existing central
scheduler. Only successful same-repository main runs qualify. GitHub cron stays
as an independent fallback, and all paths share the same serialized writer.

Writes are planned before staging. Defaults are 100 KV writes per run and 150
reserved valuation writes per UTC day. One fixed KV budget key records the
reservation, counting itself, new parts and manifest updates. It is conservative
after failures; a retry reuses verified existing immutable parts. Exceeding a
budget defers publication and preserves retry staging and the old manifest.
This is an estimate/reservation for this valuation collector, NOT an account-wide
remaining-quota counter; other account workloads can still exhaust Cloudflare's
free allowance. No paid upgrade, D1 or deployment CLI is used.

Valuation source/config pushes now trigger the valuation-only workflow, rather
than accidentally launching all historical macro backfills. Full finance
dispatches remain intact. The first config-triggered full backfill from this
repair was cancelled after valuation succeeded, to avoid unrelated write load.

## Checks

`python -m unittest discover -s tests -p test_valuation_kv.py`

`python scripts/collect_valuation.py --dry-run --report artifacts/valuation-coverage.json`

Source endpoints:

- https://datacenter-web.eastmoney.com/api/data/v1/get
- https://data.eastmoney.com/gzfx/hylist.html
- https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/indicator/000300indicator.xls
- https://legulegu.com/stockdata/sz50-ttm-lyr
- https://www.csindex.com.cn/csindex-home/perf/index-perf
- https://www.csindex.com.cn/zh-CN/indices/index-detail/931152
- https://funddb.cn/tools/index-valuation
- https://ai2.jiucaishuo.com/api/index-valuation/history
## Historical null repair, without replacement series

The normal FundDB PB/yield fetch already returns a native full-history response.
Routine runs now compare it with recorded older null dates as well as the recent
14-day overlap. Only periods whose bounds record missing values are read from
KV. A same-source, same-code, same-metric finite value can replace an old null;
an untracked historical day or a revision to a known historical value does not
enter this targeted repair path. No extra provider request or second archive is
created. Good closed periods stay immutable and unchanged periods cost no part
writes. Full revision review remains an explicit `--backfill` operation.

Collection logs include `historicalGapsRechecked`, `historicalGapsRecovered` and
`historicalGapsRemaining`. Decade sufficiency counts native non-null values, not
inserted null session markers. The run/day write budgets remain unchanged.

On 2026-12-05 the original 931151.CSI PB endpoint and the provider website's
supported 1/5/10-year statistic windows all returned the same 1,688 values,
2019-04-22–2026-12-04. None of the 162 known missing sessions was republished.
There is no estimated or other-index repair; future native republications will
be picked up by routine runs.

## Read-only full PB/yield audit

`python scripts/audit_valuation_gaps.py --report artifacts/valuation-gaps.json`
reads every published PB/yield series to completion, validates native frequency,
duplicate dates, exact observation counts and verified trading sessions, then
rechecks gaps only at the original provider/code/metric. It also distinguishes
an internal gap from an old source which no longer reaches the current session.
It never writes KV or creates substitute/estimated values.

The 2026-12-05 audit checked 182 series: 128 industry PB, 14 index PB, 14 index
yields and 26 intentionally recent CSI yields. Four source histories contain
internal gaps (livestock PB 131 / yield 84; photovoltaic PB 162 / yield 155),
with zero original-provider values newly available. Photovoltaic PB's breaks
were retained without another source re-read as requested. 127 industry PB
series reach 2026-12-04; sports II 016161 ends 2025-12-30 and the original table
explicitly returns `9201 / 返回数据为空` for the later period. These absences are
not zeros and must not be expanded into fake observations.
