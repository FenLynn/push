# 2026-12-03：RSS 来源修复与回滚

## 实测结果与边界

原 44 个来源保留原名称、类型与数量；修复共用失效 `rsshub.pseudoyu.com` 的 7 个来源，并为两本 MDPI 期刊提供有界备用读取。其余来源的配置与读取路径不变。**两本中文期刊仍有上游限制，不能宣称 11 个来源已经全部恢复。**

| 来源 | 调整 | 2026-12-03 本地只读验证 |
| --- | --- | --- |
| IEEE Journal of Quantum Electronics | [IEEE 官方 RSS](https://ieeexplore.ieee.org/rss/TOC3.XML) | HTTP 200，1 条；最近日期 2026-11-05 |
| IEEE Photonics Journal | [IEEE 官方 RSS](https://ieeexplore.ieee.org/rss/TOC4563994.XML) | HTTP 200，25 条；最近日期 2026-11-25 |
| IEEE Photonics Technology Letters | [IEEE 官方 RSS](https://ieeexplore.ieee.org/rss/TOC68.XML) | HTTP 200，28 条；最近日期 2026-11-16 |
| 曾令发 | [ORCID 匿名公开成果](https://pub.orcid.org/v3.0/0000-0001-6787-2987/works) | HTTP 200，10 组；最近日期 2025-01-01 |
| 李峰云 | [ORCID 匿名公开成果](https://pub.orcid.org/v3.0/0000-0002-8995-8463/works) | HTTP 200，331 组 |
| 陶汝茂 | [ORCID 匿名公开成果](https://pub.orcid.org/v3.0/0000-0002-7458-0074/works) | HTTP 200，194 组，1 组缺出版日期，排除并记 partial |
| 黄良金 | [ORCID 匿名公开成果](https://pub.orcid.org/v3.0/0000-0001-9119-0345/works) | HTTP 200，32 组；最近日期仅到 2018 年，不能承诺完整追踪当前成果 |
| Micromachines | 官方 RSS 优先；失败后按 ISSN `2072-666X` 读取已有 Crossref 公共 API | RSS 403；备用查询返回近 7 个日历日 38 条，其中 33 条处于严格滚动 7 天窗 |
| Photonics | 官方 RSS 优先；失败后按 ISSN `2304-6732` 读取已有 Crossref 公共 API | RSS 403；备用查询返回 37 条，其中 29 条处于严格滚动 7 天窗 |
| 红外与激光工程 | [出版社官方新域名 RSS](https://www.spacejournal.cn/hwyjggc/rss/current.xml) | 本地可达但 30 条全部缺日期；GitHub runner 返回 HTTP 420。保留失败/partial 审计，不能以频道更新时间替代 |
| 物理学报 | 保留原官方地址与失败状态 | 官方接口仍 403；备用 Crossref 记录只有年份，不接入为“最新文章” |

IEEE 的官方 RSS 是当前期目录，不保证包含所有 Early Access 论文。ORCID 仅能反映研究者自行公开、维护的成果，不等同于其全部论文。来源可读与近 7 天有新论文是两件事，零新增不作为故障。

## 日期与数据真实性

- ORCID 只读取 public 成果；同组选择 display-index 最高的摘要；按 DOI 去重。缺日期排除，日期不以 ORCID 记录修改时间代替。仅有年月或年份时，以该已知时间段的起点保守比较，`date_precision` 与审计说明保留精度。
- Crossref 限定固定期刊 ISSN，采用 online/print/published/issued 中最早的有效出版日期；不使用 created、deposited、indexed 时间冒充出版时间。不返回别的期刊、不把无效响应当空成功。
- 新适配器没有“缺日期就用现在”的分支。尤其不将《红外与激光工程》频道的动态刷新时间赋给每篇旧论文。
- 入库与 PaperSource 的直接读取后备共用适配器。原有 DOI/标题去重、已推送标记、7 天保留窗、推送任务、LLM 与通知通道不变。
- 结构化元数据读取不逐条抓文章页面，缺作者/摘要时保持缺失；正常 RSS 原处理逻辑保留。
- `fetchFailedTotal` 保留真实失败；新增 `fallbackTotal`、`partialSourceTotal`、`sourceIssues`，工作流摘要会显示备用读取与缺日期等限制，不把 partial 隐藏为全部恢复。

## 请求、额度与运行边界

- ORCID 匿名接口不使用 Token。依据 [ORCID 官方限额说明](https://info.orcid.org/ufaqs/what-are-the-api-limits/)，匿名读取按 IP 限额；这里每位研究者每次只读一次，无分页。
- [Crossref 官方 REST 文档](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)说明无需注册，使用出版方提交的元数据。本项目已使用该 API，本补丁只增加两个固定期刊的列表读取，并非新接入付费服务。
- 固定来源每次响应最多 4 MiB，超时 5 秒连接/20 秒读取，不跟随跳转、不重试。每次先读 MDPI 官方 RSS；失败后每刊仅 1 次 Crossref 请求，最多 100 条，无分页，截断显式记 partial。
- 对这 11 个来源，单次首轮最多 13 个来源请求（主读取 11 个 + MDPI 备用 2 个）；IEEE 原读取器最多 3 次重试保留，按其上限合计最多 19 个直接请求，不含 HTTP 跳转及原有未修改的逐文元数据处理。原每 6 小时 RSS 任务计，首轮约 52 个、含 IEEE 重试上限约 76 个直接来源请求/天。相比旧失败地址各重试 3 次，上游请求通常减少。
- 没有新 Token、Secret、数据库、表、索引、KV Key、Cron 或调度频率调整。恢复后正常新文章会经过原入库流程，不能承诺新增数据完全不消耗 D1。
- 本地与 GitHub 的检查脚本只做公共 GET，不导入 `.env`、D1/KV 客户端、入库 main() 或推送通道；不会认领计划槽位、执行推送或修改已发送记录。
- 新增的 `Paper feed source checks (read-only)` 仅在相关代码 push/PR 时执行。它不使用业务 Secrets、仅有 contents:read，包含离线测试与公共来源检查。保留已知中文期刊失败/partial 的明确输出；其他 9 个可用来源发生读取失败时检查不通过。

## 验证命令与上线

```powershell
python -m pytest tests/test_paper_feed_sources.py tests/test_paper_feed_integration.py tests/test_paper_dedup.py -q
python scripts/check_paper_feed_sources.py
python scripts/generate_feeds_json.py
```

本地 45 项测试通过，涵盖日期、旧文不入库、同刊 ISSN、HTML 200 错误页、超大响应、截断、读取失败、直接读取后备兼容及原去重逻辑。网络检查单独显示各来源状态，不能当作已经完成生产入库验收。

GitHub 分支验证 [47064344957](https://github.com/FenLynn/push/actions/runs/47064344957) 已通过：16 项无网络适配器测试通过；公共来源检查确认 3 个 IEEE、4 个 ORCID、2 个 MDPI 备用读取可用，陶汝茂的 1 条缺日期历史记录排除并标为 partial；两个中文来源实际分别返回 403 和 420。检查通过只表示已修复的 9 个来源没有读取失败，并不表示两个已知受限来源恢复。

先提交到独立分支，由 GitHub 只读检查验证运行环境；通过后快进主分支。生产抓取仅等待既有自然调度，不手工 dispatch/rerun RSS 或 Paper 工作流。

## 回滚

基线为 `34786015a36f1a8382cd0a4ee2f3e32fb225dd75`。仅 revert 本次来源修复独立提交，再正常推送；不要 reset 主分支或覆盖其他任务提交。回滚须同时包含 `config/default.ini`、生成的 `config/feeds.json`、适配器及其两个调用入口，避免 ORCID JSON 进入旧 XML 读取器。

不需要更改 Secret、迁移、删除 KV 或清理生产数据。回滚恢复原来源读取方式，但原失效 RSSHub 地址和官方拒绝问题也会恢复。已按原流程处理的真实新文章、去重状态保留，不触发历史重发。

仍待解决：物理学报提供可读且带有效日期的官方入口；红外与激光工程在条目中补出版日期，或提供可验证、请求量受控的日期接口。不要通过伪造当前日期、“年份改今日”或不明 RSS 代理使检查变绿。
