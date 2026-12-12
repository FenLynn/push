# B站投稿

为私有 TV 页面提供公开投稿快照，并复用 PushPlus 的逐事件投递账本发送新增投稿。

- 每天北京时间 **08:23、20:23**，由现有 Cloudflare auto-scheduler 精确派发，标准 `macos-15` runner；匿名 gRPC，不使用 Cookie 或 NAS。GitHub 不再保留另一套原生 cron。
- TV 网页通过已有 KV 管理最多 50 个 UID；任务每轮读取 KV，新增作者在下一轮首次采集。删除作者不清空其他数据，不再为其发送通知。通知前重新读取清单。
- `data/<UID>.json` 保留最多 60 条已经独立核对作者、BV 号和发布日期的公开元数据。单个作者失败保留上次快照，不影响其他作者和 Push 业务。
- TV 继续管理名称、收藏、顺序和未看状态；云端清单只保存 UID。

匿名 gRPC 可能返回 HTTP 200、状态 0 但正文为零字节；这不代表作者没有投稿。
对这种响应使用同一匿名请求信息，最多三次尝试，间隔 2 秒、6 秒。
仍无有效列表时仅尝试一次官方公开视频 feed 和一次官方投稿检索；候选视频仍由
gRPC 详情独立核对本人 UID、BV 和准确发布时间。明确拒绝、协议错误、网络超时
不进入备用列表循环。恢复和备用读取只在原采集轮内执行，不新增调度或账户登录。
若某个匿名 feed RPC 返回 UNKNOWN(2) 或 UNIMPLEMENTED(12)，将其视为该接口
不可用，继续尚未尝试的官方公开列表；不会重试该 RPC。权限或认证拒绝仍立即停止。

清单使用 `tv:bilibili:subscription:v1:<UID>`，初始化标记为 `tv:bilibili:registry:v1`，与其他业务前缀隔离。每个 UID 单独写入启停状态，删除使用停用标记。KV 失败则停止该轮处理，绝不回退旧的仓库清单或自动恢复默认作者。保留原有标准 macOS 采集环境、并发上限和计划频率。

Push 复用 `PUSH_ENV_FILE` 中的 KV 与 D1 配置。调度器先通过现有 Durable Object 锁定时段，准备任务再通过现有 D1 时段表确认唯一执行；不向 macOS 采集任务传递这些凭证。不需要新增令牌或资源。

## 通知

首次有效快照只建立 D1 基线。后续仅通知基线之后发布、此前没有登记过的 BV；稍后补齐的历史目录也不会补推。

使用独立的 `bilibili_owners`、`bilibili_uploads` 表保存基线和历史 BV。投递复用 `notification_deliveries`，作用域为 B站模块，不与其他业务混用事件。每页最多 5 条，每个 BV 单独登记回执。明确失败在当天重试；结果不明时停止自动重发，避免重复通知。跨日失败不会冒充当日更新。

复用现有 `PUSH_ENV_FILE` 内的 `PUSHPLUS_TOKEN` 和 D1 配置，默认只发给自己（`me`）。如需修改主题，可在私有配置中添加 `BILIBILI_NOTIFY_TOPIC`；无需修改其他任务的配置。

## 核验

Actions → **Module: Bilibili uploads** → Run workflow：

- 正常定时由调度器填写 `schedule_slot`。当天维护补跑必须填写当日已经到达的原计划 UTC 时刻，例如北京时间 20:23 对应 `YYYY-MM-DDT12:23:00.000Z`；禁止跨日补跑或任意增加时刻。
- 同一时段其他 run 会跳过采集。同一 run 的失败任务可在当天重试，通知仍逐 BV 核对投递账本。
- 勾选 `audit_only`：只查询基线和登记数量，不访问 B站，不发送通知。
- 勾选 `collect_only`：在原 `macos-15` 环境核验已订阅作者并更新有效公开快照；
  不占用正式时段，不运行投稿通知或追剧作业。可与 `uids` 一起用于修复核验，
  失败保留旧快照，发布前仍须验证作者和发布时间。
- `uids` 仅用于选择已订阅的作者，不会新增订阅；通知始终使用 KV 的正式订阅清单。

```sh
node --test bilibili/test/*.test.mjs
python -m pytest tests/test_bilibili.py tests/test_bilibili_registry.py -q
```

本模块不截屏、不上传 Actions artifacts，不保存视频、Cookie、个人域名或部署凭证。工作流独立运行，不改动 Push 其他业务的配置、依赖安装和调度。

2026-12-11 [macOS 无通知核验](https://github.com/FenLynn/push/actions/runs/48795531788)：
痒痒看世界（565188607）12 条、有思独行（411491748）12 条、六水漫游
（52459027）19 条均独立验证并发布。六水漫游第一页前两次为空、第三次取得正文，
第二页一次恢复后正常；未使用 Cookie、代理或 NAS。通知及追剧作业均跳过。
该次验证证明有界恢复处理了真实空响应，不保证平台永久可用；后续整轮失败仍保留旧快照。
