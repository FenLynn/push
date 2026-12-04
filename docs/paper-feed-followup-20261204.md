# RSS 自动任务复核及中文期刊后续修复（2026-12-04）

**发布状态：候选修复未合并主分支，生产版本保持不变。** 本地适配器与读取验证通过，但 GitHub runner 上出版社目录接口同样返回 420，尚不满足上线条件。

## 自动任务中的真实结果

只读核对了两个自然调度，不执行 workflow dispatch/rerun，不认领槽位，不发送通知。

| 自动任务（北京时间） | 抓取步骤 | 失败来源 | 其他情况 |
| --- | --- | --- | --- |
| [12-04 12:30](https://github.com/FenLynn/push/actions/runs/47267037658) | 实际执行成功 | 物理学报、红外与激光工程、Laser Physics、Laser Physics Letters | 两本 IOP 期刊出现临时失败 |
| [12-04 18:30](https://github.com/FenLynn/push/actions/runs/47316527292) | 实际执行成功 | 仅物理学报、红外与激光工程 | 两本 IOP 期刊自然恢复；KV 快照导出成功，无 D1 超额错误 |

原来共用 RSSHub 的 7 个来源在两轮自动任务中均未报读取失败。3 本 IEEE 使用官方 RSS，4 位研究者使用 ORCID 匿名接口；其中陶汝茂 1 条历史成果缺日期，依然排除并标注 partial。最近一轮 IEEE Photonics Technology Letters 处理 2 条近 7 天条目，李峰云 1 条、陶汝茂 2 条；其他条目按原保留窗跳过。**日志中的 processed/Inserted 计数包含成功执行的 upsert，不能当作新增唯一论文数。**

Micromachines、Photonics 的 Crossref 备用读取在两轮中均启用且没有来源失败，最近一轮分别处理 35、27 条保留窗内元数据。没有将 DOI 登记时间改为出版时间。

## 红外与激光工程：官方公开目录备用读取

- 来源仍优先 [出版社官方 RSS](https://www.spacejournal.cn/hwyjggc/rss/current.xml)。RSS 有条目日期时不增加请求。
- RSS 在 GitHub 返回 HTTP 420；本地能返回 30 条，但条目的出版日期全为空，频道刷新时间随请求更新，不能赋给每篇论文。
- 出版社首页公开加载的 [init.js](https://www.spacejournal.cn/style/js/init.js) 的 `getIssueArticleList` 使用 `POST https://www.spacejournal.cn/hwyjggc/data/tplData` **读取**当期目录；固定参数为 `dataModel=article,current=1,year='',issue='',max=60`。这是匿名元数据查询，不是内容修改、订阅注册或推送。
- 本地实测该固定查询 HTTP 200、约 0.89 MB，返回 2026 年 55 卷 10 期、30 条文章。`catalog.publishDate` 是 `Oct 22, 2026 1:08:25 PM`；与同一官方首页 `currentCatalog.publishDate=1792645705000` 对应的北京时间一致，转换为 `2026-10-22T05:08:25Z`。
- 按**期刊目录出版时间**为条目提供 issue 精度日期，记 `metadata_source=publisher-current-issue`、`date_precision=issue`、`latest_entry_date_source=publisher_issue`；不将它宣称为精确的文章首次在线日期。每条文章的期刊 ISSN、年卷期必须与目录一致，否则整次来源读取失败。
- 官方当前目录仍停留在 10 期，现有条目已经超过原 7 天保留窗，正常结果应是读到旧文后跳过，并不是补入 30 条“今日新文”。这条路径覆盖当前期接口返回的有限样本，不包含优先出版和全部过刊，也不能承诺出版社网站完整及时。
- 元数据包含作者、摘要、DOI，不逐篇抓取网页；两个现有入口（RSS 入库和 PaperSource 的直接读取后备）仍共用原适配器。

## 物理学报：仍受上游阻塞

原 [官方 RSS](https://wulixb.iphy.ac.cn/rss/current.xml)、官方 RSS 说明页、新站 `www.cpsjournals.cn` 仍返回 nginx HTTP 403。没有登录凭证、验证码、代理轮换或访问限制绕过。

已读取 [Crossref 1000-3290 期刊元数据](https://api.crossref.org/journals/1000-3290/works?sort=deposited&order=desc&rows=3) 的最新实际字段：`published-print`、`published`、`issued` 以及 `journal-issue.published-print` 都只有 2026 年；最新 deposited 日期虽是 12-04，部分 created 日期早在 7 月。以 deposited 日期发布“新文”会重发旧文，因此不采用。国家科技期刊平台的公开目录仅到 2026 年 20 期，也不冒充可靠的实时替代源。

该来源继续保留明确失败，等待官方可读且有有效日期的入口。其他来源照常处理，不因为这一项失败阻断全批次。

## 资源、验证与回滚

- 无新增 Token、Secret、API 权限、数据库结构、KV 键、Cron 或采集频率。仍使用既有每 6 小时自然 RSS 调度，不手工重跑 RSS、Paper 或任何推送任务。
- 红外与激光工程每轮最多 1 次官方 RSS GET + 1 次固定公开目录读取 POST；无重试、无分页、最多 60 条、响应上限 4 MiB。读请求连接超时 5 秒、读取超时 20 秒；不跟随重定向，不携带 Authorization。每天最多增加 4 次目录读取；实测总计约 3.6 MB/天，不逐篇请求。
- 日期或响应结构无效、期刊/卷期不匹配、HTTP 失败均保持失败；条数达到上限或官方总数超过返回数时标为 partial，不当作完整覆盖。
- 本地 `python -m pytest tests/test_paper_feed_sources.py tests/test_paper_feed_integration.py tests/test_paper_dedup.py -q`：54 项通过，覆盖原有去重、直接读取后备、旧文不入库及北京时间跨年目录校验。
- 分支 GitHub 只读验证增加红外与激光工程到必须可读的名单，不再豁免；物理学报仍是唯一明确未恢复项。检查脚本不导入业务 .env、数据库客户端或推送通道。发布前必须核实 GitHub runner 的目录读取结果。
- 基线为 `2f455cb`。本次作为独立提交发布，回滚仅 revert 该提交并正常推送，保留其他宏观历史等并行修改；不用改 Secret、删 KV、清数据库或重置主分支。

## 最终验证与未发布原因

本地 54 项测试通过；本地只读网络检查能够读取红外与激光工程 30 条当前期目录元数据。GitHub 隔离验证 [47359274376](https://github.com/FenLynn/push/actions/runs/47359274376) 及包含跨年校验修正的 [47359496919](https://github.com/FenLynn/push/actions/runs/47359496919) 均在公共来源网络检查阶段未通过：物理学报 403，红外与激光工程的公开目录后备也为 420。原先修复的 9 个来源在这些检查中依然可读。

因此没有通过放宽断言、豁免红外与激光工程或更换抓取时间来让检查变绿。`codex/rss-irla-current-issue-20261204` 分支保留解析器、离线测试及可复查记录；主分支未采用本候选，下一次原定自动任务仍沿用当前生产版本。

恢复条件是官方入口允许 GitHub 运行环境匿名读取，或提供带可验证日期的其他公开入口。条件满足并通过同一只读验证后，才能考虑合并；合并后再等待原定自然任务验收，不手工执行入库或推送。
