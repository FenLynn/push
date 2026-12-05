# 生活简报数据

沿用现有 push 采集 → `dashboard:snapshot:{life|damai}:latest` KV → sci-worker `/api/push/overview` → Dashboard。前端切换分类和筛选不再请求上游，没有新增定时任务，也没有自动 AI 调用。

## 来源

| 列表 | 优先来源 | 备用来源 |
| --- | --- | --- |
| 当日票房 | 产学研创新服务平台公开票房页 | AKShare 的艺恩票房；失败不替换成推荐片单 |
| 年度票房 | 猫眼专业版年度榜 | AKShare 的艺恩票房；统一为亿元 |
| 热门、高分电影 | 豆瓣网页 JSON | 对应豆瓣移动榜单 |
| 新片榜 | 豆瓣电影 `/chart` | 最近成功快照 |
| 剧集、综艺 | 猫眼专业版热度 | AKShare 艺恩，再到豆瓣；显示实际来源，不混称评分和热度 |
| 月度热门图书 | 豆瓣读书 `/chart` | 最近成功快照；保留榜期和分类 |
| 新书速递 | 豆瓣读书 `/latest` | 最近成功快照 |
| 非虚构图书 | 豆瓣移动非虚构榜单 | 最近成功快照 |
| 演出 | 秀动已配置城市公开列表 | 逐城市最近成功快照 |

`damai` 是兼容已有调度的模块名，实际提供方为秀动，不表示全量大麦演出。每个城市最多读取 3 页、保留 40 项，总快照最多 80 项；过滤昨天及更早场次，演出时间按北京时间解析。票价、售票状态以原站为准。

## 时间和缓存

每个榜单、每个演出城市独立记录 `sourceStatus`：来源名称与网页、`updatedAt`（最后成功采集）、`attemptedAt`（本次检查）、`state`（fresh / cached / unavailable）。源站发布的榜期和数据日期另外记录为 `period`、`dataDate`，不把采集时间称为榜单发布时间。

失败只沿用最后成功的数据，不能通过重新发布快照延长有效期。一般列表及演出缓存最多 3 天；年度票房、月度图书榜最多 14 天。缓存期间显示原采集时间；过期清空并显示暂未获取。某城市失败不覆盖其他城市的成功数据。

## 验证和更新

```bash
python -m unittest tests.test_life_catalog tests.test_dashboard_snapshot
python scripts/refresh_life_snapshots.py --module all --output artifacts/life-verified.json
```

第二条默认只读采集和既有缓存，不写 KV、不发通知、不修改演出投递标记。需要本轮进程忽略失效本地代理时可加 `--direct`，不改系统代理。加 `--publish` 才更新 KV，完全失败的采集拒绝覆盖生产。

原来的 `life.yml`、`damai.yml` 支持手动 `snapshot_only: true`，用于发布后刷新数据且不触发通知；未传参的既有定时推送行为保留。GitHub workflow 执行仍会计入相应 Actions 用量，此改造没有新增采集调度。
