# B站投稿

为私有 TV 页面提供公开投稿快照，并复用 PushPlus 的逐事件投递账本发送新增投稿。

- 每天北京时间 **08:23、20:23**，标准 `macos-15` runner；匿名 gRPC，不使用 Cookie 或 NAS。
- TV 网页通过已有 KV 管理最多 50 个 UID；任务每轮读取 KV，新增作者在下一轮首次采集。删除作者不清空其他数据，不再为其发送通知。通知前重新读取清单。
- `data/<UID>.json` 保留最多 60 条已经独立核对作者、BV 号和发布日期的公开元数据。单个作者失败保留上次快照，不影响其他作者和 Push 业务。
- TV 继续管理名称、收藏、顺序和未看状态；云端清单只保存 UID。

清单使用 `tv:bilibili:subscription:v1:<UID>`，初始化标记为 `tv:bilibili:registry:v1`，与其他业务前缀隔离。每个 UID 单独写入启停状态，删除使用停用标记。KV 失败则停止该轮处理，绝不回退旧的仓库清单或自动恢复默认作者。保留原有标准 macOS 采集环境、并发上限和计划频率。

Push 复用 `PUSH_ENV_FILE` 中的 `CLOUDFLARE_KV_ACCOUNT_ID`、`CLOUDFLARE_KV_NAMESPACE_ID`、`CLOUDFLARE_KV_API_TOKEN`。准备任务只加载这三项凭证，不向 macOS 采集任务传递 KV 凭证。不需要 GitHub 个人令牌。

## 通知

首次有效快照只建立 D1 基线。后续仅通知基线之后发布、此前没有登记过的 BV；稍后补齐的历史目录也不会补推。

使用独立的 `bilibili_owners`、`bilibili_uploads` 表保存基线和历史 BV。投递复用 `notification_deliveries`，作用域为 B站模块，不与其他业务混用事件。每页最多 5 条，每个 BV 单独登记回执。明确失败在当天重试；结果不明时停止自动重发，避免重复通知。跨日失败不会冒充当日更新。

复用现有 `PUSH_ENV_FILE` 内的 `PUSHPLUS_TOKEN` 和 D1 配置，默认只发给自己（`me`）。如需修改主题，可在私有配置中添加 `BILIBILI_NOTIFY_TOPIC`；无需修改其他任务的配置。

## 核验

Actions → **Module: Bilibili uploads** → Run workflow：

- 正常运行：读取当前清单，采集并处理新增投稿。
- 勾选 `audit_only`：只查询基线和登记数量，不访问 B站，不发送通知。
- `uids` 仅用于选择已订阅的作者，不会新增订阅；通知始终使用 KV 的正式订阅清单。

```sh
node --test bilibili/test/*.test.mjs
python -m pytest tests/test_bilibili.py tests/test_bilibili_registry.py -q
```

本模块不截屏、不上传 Actions artifacts，不保存视频、Cookie、个人域名或部署凭证。工作流独立运行，不改动 Push 其他业务的配置、依赖安装和调度。
