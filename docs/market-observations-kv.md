# 宏观与实际市场价格：KV 观测扩展

复用 `dashboard:macro-core:v1` 清单和不可变年度分片，不引入 D1、SQL 或 Wrangler。前端沿用宏观原有分类、顶栏和单序列下拉；不新增一级目录。所有值是来源实际公布的观测，不插值、不填零、不把累计值伪装成单月值。

## 新增分组

| 现有分类 | 分组 | 口径 |
| --- | --- | --- |
| 景气 | `pmistructure` | 国家统计局制造业 PMI 分项，季调扩散指数；不混非制造业表 |
| 景气 | `householdincome` | 全国居民收支与中位数，年内累计；名义和实际同比采用官方值 |
| 产业 | `capacity` | 工业和主要行业当季产能利用率，不取年内累计列 |
| 物价 | `coreprices` | 核心、食品、非食品、消费品、服务 CPI 同比与环比 |
| 货币 | `reporates` | 中国货币网 DR001/DR007 加权利率；不是 FDR 定盘利率；当天快照附时点 |
| 商品 | `materialprices` | 13 种固定品级生产资料旬度监测价，旬末为统计期；规格和单位变化不合并 |
| 商品 | `foodprices` | 农业农村部当前批发价格指数；2026 调样后口径，不混拼旧文字报告 |
| 商品 | `globalenergy` / `globalmetals` / `globalagri` / `globalfertilizer` | 世界银行 Pink Sheet 名义美元月度基准价，原始计量单位分别保留 |
| 商品 | `energyphysical` | EIA WTI/Brent 日度现货、美国商业原油周库存（不含 SPR，千桶） |
| 海外 | `dollarfunding` | 纽约联储 SOFR 及成交量，按 effectiveDate 而非采集日期 |
| 海外 | `usrealrates` | 美国财政部 TIPS 5/10/30 年实际收益率，官方 manifest 校验 CSV SHA256 |

## 已核实的长期范围与限制

- 世界银行多种序列从 1960-01 开始，但每种起点可能不同，缺失不补。
- EIA 商业库存从 1982 年开始，原油日度现货起点另列，不把周库存补成日频。
- SOFR 从 2018-04-02 开始；TIPS 5/10 年从 2003-01-02 开始，30 年从 2010-02-22 开始。
- PMI 分项已补至 2020-12；核心物价已补至 2021-12。其余 NBS 范围以生成覆盖报告为准。
- 居民收支与产能利用率已补至 2022-06，分别保留季度年内累计与当季口径；某些中位数和行业值缺期不补。
- 农业农村部当前指数端点只返回近期两个交易日；本系统从此开始增量积累，不能声称补齐了 2016 年后的历史。
- 回购利率官方图表当前约有三个月，盘中数据与日终历史分别标识。
- 上金所访问被拦截、农业农村部部分正文被拦截、航运历史有订阅限制；R007 和交易所库存尚无通过本轮验证的采集链路，不伪造数据、不暴露空入口。

NBS 历史翻页遇到 404 时保留已发现链接；单篇解析失败记入 `historyErrors`。HTTP 200 安全验证页不视为空成功：有限退避后停止密集历史请求，保留 KV；不执行验证脚本或绕过验证。默认调度只回查近期公告和修订窗口，避免每天重复保存数十年完整快照。

## 验证与运行

```powershell
python -m unittest discover -s tests -p test_market_observations.py
python -m unittest discover -s tests -p test_macro_core_kv.py
python scripts/collect_macro_core.py --dry-run --source observations --report artifacts/market-coverage.json
python scripts/collect_macro_core.py --source nbs --pages 60 --limit 1000 --backfill --report artifacts/market-nbs-coverage.json
```

现有 GitHub workflow 支持 `source/pages/limit/backfill`，与原任务共用 single-writer 并发组；覆盖报告作为 artifact 保存。手动本机补采不得与 workflow 同时写。KV 批量写仅用于不可变对象暂存，全部成功并复查原清单后才单独发布清单；不是事务、不减少 KV 按键写入计费。历史不设 TTL。

前端新增分组可选全部单项，不把不同单位压在同一坐标轴；默认对照只选择兼容单位。来源、统计期、已存观测数及首尾日期放信息面板，页面不堆小字。历史种子是本系统首次看到的版本，不声称恢复了发布当时的初值。

## 长历史读取回归

生产接口实测曾在 1960 年至今的 67 个年分片触发 Worker 外部子请求上限。Worker 已改为每批最多 25 个键的 Cloudflare KV REST **只读**批量请求，不修改额度或部署配置、不调用 Wrangler；67 年只需 3 个读取请求。缺片仍明确失败，不丢弃年份返回假完整。线上已核实国际能源、金属、农产、化肥各代表序列返回 803 个真实月度观测（1960-01 至 2026-11）。

## 2026-12-03 写入额度与恢复

首轮已发布 14 组新增数据、98 条序列，超过 5.9 万个观测。生产资料全历史共获取 154 份官方报告；其中 148 份未被当前清单引用的历史报告已完整暂存，但当日 Cloudflare KV 免费写额度返回 HTTP 429，未发布其新增年度分片。当前公开的生产资料仍只有 2026-09-20 起 6 个旬期，不声称全量补采已完成。

不修改付费计划、不绕过限额、不清理历史省额度。原有调度的恢复步骤扫描未引用的官方暂存报告，验证来源、schema 和 SHA256，复用原始不可变对象及采集时间，合并到最新清单；先全部暂存成功再发布清单。触及日额度不即时重复写。额度恢复后可自动继续，无需再次爬取这 148 份报告。

```powershell
python scripts/recover_macro_staging.py --group materialprices        # 只读审计
python scripts/recover_macro_staging.py --group materialprices --publish
```
