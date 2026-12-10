# 抖音匿名云端可行性验证

本模块仅供手动诊断，不加入正式定时任务。TV 已接入下文验证通过的官方精选路线，按打开页面或手动刷新更新；本模块不发送通知。

2026-12-10 后续发现并[在标准免费 macOS 15 云端验证通过](https://github.com/FenLynn/push/actions/runs/48503869123)：`jingxuan.douyin.com/m/user/<精选作者ID>` 的公开 HTML 自带 JSON，人民日报返回近期十条作品，包含当天发布的视频；独立读取前两条详情，作者 ID 与发布时间均一致。只读取官方公开页面，不发送 Cookie、不执行页面脚本、不取媒体直链，也不需要 NAS 或第三方付费 API。精选作者 ID 通过公开视频 `media_user.id` 解析，不将其与原网站 `sec_uid` 混用。

已接入独立 TV：复用原有 KV 订阅清单，并按作者与视频 ID 分键累计元数据，读取失败保留历史，移除订阅保留旧作品；没有增加 Push 定时规则或通知。公开窗口约十条，不证明完整历史或不会遗漏；TV 可通过博主任一作品链接添加订阅，或直接添加精选作者主页。此成功不代表旧的 `/aweme/v1/web/aweme/post/` 已恢复。

2026-12-10 使用现有公开 Push 仓库的标准 macOS 15 runner，以全新临时浏览器上下文访问人民日报公开主页。结果：主页 HTTP 200，能够核验博主名称；作品接口 HTTP 403；可核验作品 0 条。因此 `passed=false`，不启用后续订阅，不写入 KV，也不替换 TV 的旧数据。

[实际运行记录](https://github.com/FenLynn/push/actions/runs/48473280137)

同日增加了标准免费 Ubuntu 24.04 的一次独立对照（[运行记录](https://github.com/FenLynn/push/actions/runs/48477705304)）：主页 HTTP 200、作品接口 HTTP 403、有效作品 0 条；公共 RSSHub 同一博主路由也返回 HTTP 403。本机安装的 Chrome 158 使用同一脚本、全新匿名上下文，主页 200，但作品响应为空，仍未取得有效列表。这些结果不能单独归因于云端 IP；尚未完成仅改变出口的对照，也未证明游客能读取最新完整列表。

手动诊断可选择 macOS 或 Linux；正式采集仍保留原 macOS 环境与 08:23 / 20:23 时刻。没有新增定时规则，不将公共 RSS 或页面链接自动提升为已核验投稿，不写 KV、不发通知。

替代方案审查：[RSSHub 当前路由](https://github.com/DIYgod/RSSHub/blob/master/lib/routes/douyin/user.ts) 仍依赖浏览器取得作品接口；[DTK 文档](https://github.com/Evil0ctal/Douyin_TikTok_Download_API/blob/main/documents/en/14-troubleshooting.md#an-authors-newest-posts-are-missing-or-the-next-page-will-not-load) 明确提示游客可能缺少最新作品、无法翻页，其演示站也声明不供长期接入；[所谓免费作品 API](https://apizero.cn/aidocs/douyin-works) 仍要求调用者提供含 sessionid 的 Cookie。这些旧路线未验证通过，后续改用上文官方精选页面。

[另一轮云端对照](https://github.com/FenLynn/push/actions/runs/48502632837)：两个手机分享页只有 HTML 外壳、旧手机 API 返回空响应，三个公共 RSS 实例分别返回 503 / 403 / 503；普通 headed Chrome 的网页作品接口仍 403，分享页也没有有效作品。没有通过导入登录态、验证码处理或修改正式频率来回避这些失败。

工作流执行成功只表示诊断完整运行，不代表平台采集通过；判定以结果中的 `passed` 为准。网站仍可能对匿名访客限制最新作品，单次有数据也不证明列表最新或完整。

- 仅 `workflow_dispatch`，没有定时规则，不改变现有 08:23 / 20:23 采集。
- 不导入、读取或上传账号 Cookie，不加载用户浏览器配置；平台自身的临时游客状态随浏览器关闭而丢弃。
- 不读取任何 Secret 或 Push 环境，不连接 KV、NAS 或通知发送流程。
- 不保存截图、浏览器存储、原始响应、媒体文件或 Actions 附件；日志只输出已筛选的公开元数据及状态。
- 核验作品所属博主、视频 ID 和发布时间；空列表、403、验证页或混合作者不算成功。
- 不绕过验证，不自动重试；脚本退出时关闭临时浏览器。

官方精选路线的成功与旧匿名接口失败分别记录；仍需明确公开窗口可能延迟或不完整。

本地边界测试：`node --test douyin/test/*.test.mjs`。标准 runner 在公开仓库免费；工作流会先确认使用现有公开仓库，不需要新建仓库或凭证。
