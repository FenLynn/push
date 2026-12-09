# B站投稿

为私有 TV 页面提供公开投稿快照，并复用 PushPlus 的逐事件投递账本发送新增投稿。

- 每天北京时间 **08:23、20:23**，标准 `macos-15` runner；匿名 gRPC，不使用 Cookie 或 NAS。
- `subscriptions.json` 管理最多 50 个 UID；修改清单只安排新增作者的首次采集。删除作者不清空其他数据，不再为其发送通知。
- `data/<UID>.json` 保留最多 60 条已经独立核对作者、BV 号和发布日期的公开元数据。单个作者失败保留上次快照，不影响其他作者和 Push 业务。
- TV 继续管理名称、收藏、顺序和未看状态；云端清单只保存 UID。

## 通知

首次有效快照只建立 D1 基线。后续仅通知基线之后发布、此前没有登记过的 BV；稍后补齐的历史目录也不会补推。

使用独立的 `bilibili_owners`、`bilibili_uploads` 表保存基线和历史 BV。投递复用 `notification_deliveries`，作用域为 B站模块，不与其他业务混用事件。每页最多 5 条，每个 BV 单独登记回执。明确失败在当天重试；结果不明时停止自动重发，避免重复通知。跨日失败不会冒充当日更新。

复用现有 `PUSH_ENV_FILE` 内的 `PUSHPLUS_TOKEN` 和 D1 配置，默认只发给自己（`me`）。如需修改主题，可在私有配置中添加 `BILIBILI_NOTIFY_TOPIC`；无需修改其他任务的配置。

## 核验

Actions → **Module: Bilibili uploads** → Run workflow：

- 正常运行：读取当前清单，采集并处理新增投稿。
- 勾选 `audit_only`：只查询基线和登记数量，不访问 B站，不发送通知。
- `uids` 仅用于单独采集验证，不自动加入订阅；通知始终使用最新的正式订阅清单。

```sh
node --test bilibili/test/*.test.mjs
python -m pytest tests/test_bilibili.py -q
```

本模块不截屏、不上传 Actions artifacts，不保存视频、Cookie、个人域名或部署凭证。工作流独立运行，不改动 Push 其他业务的配置、依赖安装和调度。
