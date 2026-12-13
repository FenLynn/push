# 核心宏观数据：KV 专用归档

## 2026-12-13 起：单份事实与增量写入

以下旧版分片和原文版本约定仅说明冻结的 V1 数据，禁止重放到生产。现有历史及原始资料不清除、不覆盖、不设过期时间。

- 读写共用 `finance:single:v2:`。市场（宏观、估值、资金）和地产（含成都土地公告）分别由一条串行队列负责。V1 解析器生成的兼容视图仅存在于任务内存中。
- 每个序列按原来源、统计口径、频率、指标、日期归属。只有明确映射且值相符的交集可以引用主序列。禁止根据名称或走势相似推断同一数据。零值、缺测、撤回和修订互相独立。
- 初始历史只写入一次。固定入口内含目录、最近两条及未封存变更，不复制到历史页；跨月仅封存移出近期窗口的变更。历史更正以字段差异追加，保留真实修订。时间戳单独变化不触发发布。禁止完整响应原文、按时间复制整库、按版本另写年度快照。
- 写前检查当前入口，写后按字节校验。页冲突、缺页、校验失败或容量超限时停止发布，不自动删除、不用空结果覆盖。KV 无原子比较交换，不允许脱离 workflow 并行跑发布脚本。
- 迁移脚本 `scripts/migrate_finance_single.py` 默认 dry；stage 分批转换且读回核验；verify 只核验；activate 复核新旧清单后只切换一次。启用后不能重做迁移。历史清理必须另经批准。

## V1 历史说明（只读）

2026-12 扩展的 14 组宏观结构与市场价格见 [市场观测 KV 说明](market-observations-kv.md)，继续复用本归档，不增加数据库。

这四组新增数据只使用 Cloudflare Workers KV，不导入 D1 客户端、不建 SQL 表、不回退数据库。原有宏观归档不迁移。

## 数据与口径

| 分组 | 官方来源 | 保存内容 |
| --- | --- | --- |
| `policyfunds` | [央行公开市场公告](https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/index.html) | 分期限逆回购中标量和操作利率；只有公告明确写出到期量时才保存，不推算净投放，不混入香港央票 |
| `creditstructure` | [央行金融统计报告](https://www.pbc.gov.cn/diaochatongjisi/116219/116225/index.html) | 住户/企业短期和中长期贷款、票据融资、报告提供的债券融资；均明确标记年内累计新增，不冒充单月流量 |
| `industryprofit` | [统计局发布](https://www.stats.gov.cn/sj/zxfbhjd/) | 累计利润、官方可比同比、收入利润率、存货、应收账款及周转/回收天数；不相减累计同比 |
| `fxflows` | [结售汇](https://www.safe.gov.cn/safe/2023/0215/22329.html)、[涉外收付款](https://www.safe.gov.cn/safe/2018/0419/8806.html) | 人民币计价月度总额及差额；差额=完整的收入/结汇−支出/售汇，不等于股票外资流入 |

初次验证归档为 22 条序列、1,289 个观测、18 份发布版本、20 个年度分片。结售汇两份工作簿覆盖 2010-01 至 2026-10；信贷为近期 8 期，公开市场为近期 7 份有效公告，工业利润为当前发布的 1 期。**不声称其余分组已有完整多年历史。** 后续随官方发布增量积累，缺失不补零。

## KV 键与发布顺序

- `dashboard:macro-core:v1`：清单、最新值/前值、覆盖数量、各源检查状态。
- `macro:core:v1:year:<group>:<year>:<sha256>`：不可变年度观测分片。
- `macro:core:v1:release:<url-id>:v<version>:<sha256>`：不可变发布版本、官方正文或工作簿哈希及解析记录、前一版本链接；版本号防止内容 A→B→A 时覆盖初版。初次种子键不含版本号，仍永久可读。

发布先写新对象，最后更新清单；不设 TTL，不删除旧版本。相同发布内容只更新检查状态，不重写历史。单位/频率变化、非有限值、重复日期或字段缺失均拒绝写入。采集失败保留旧数据并标记 `retained`，任务返回失败供监测。

KV 是最终一致性存储，这不是数据库事务或强 CAS。GitHub workflow 的 `macro-core-kv-single-writer` 并发组负责串行写入，清单版本复查仅额外防误覆盖；不要同时手动启动多个写入者。读取新清单后若分片尚未传播，接口明确失败并可重试，不回退 D1。已有有效清单可在短暂读取失败时继续使用并标记降级。

## 发布版本的真实性

保留统计期 `date`、官方公开时间（可核实时）、`firstSeenAt`、`collectedAt`、来源 URL、内容哈希、解析 schema、旧值修订链。

历史种子只能称为“本系统首次观察版本”，`vintageOrigin=first-seen-not-guaranteed-original-release`，不能称为市场当时见到的真实初值。工作簿没有可核实的发布时间时 `publishedAt=null`；附件路径日期仅保存为发布日期，不用采集时间冒充。

## 运行与验证

```powershell
python -m unittest discover -s tests -p test_macro_core_kv.py
python scripts/collect_macro_core.py --dry-run
python scripts/collect_macro_core.py
```

`--dry-run` 使用内存 KV，不加载凭据；`--source` 可选一个分组，`--limit` 为近期公告回查上限（默认 8，最大 20），不是任意日期历史补采器。正式运行复用 `.env` 的 `CLOUDFLARE_KV_*` 凭据。公开源与 KV 使用独立直连会话，不修改机器代理设置。

`.github/workflows/macro-core-kv.yml` 可手动调用，也由现有完整 finance 调度调用（07:00 / 12:30 / 20:00），不增加独立 Cron，不经过旧 D1 调度占槽。修改接入代码推送后也会运行。

## Worker 消费接口

- `GET /api/finance/macro?group=core`（或上述四个分组名）只读 KV。
- `GET /api/finance/macro/series?id=finance.kvcore.<group>.<metric>&from=2010-01-01&to=2026-12-31`。
- `vintage=first|latest` 选择本系统首次观察值/最新修订值；`revisions=1` 附带旧值链。
- 现有 finance overview 合并新序列供 Dashboard 使用；只有旧序列仍使用原来的归档链路。

缺少清单返回 503，找不到序列返回 404，不伪造空成功。日频操作量不在本接口自动改成月平均。
