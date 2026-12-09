# Push 期刊 ABC 标签工作流

ABC 是 Push 内部的文献主题价值标签，依据高功率 CW Yb 方向和提供的题录/摘要判断。标签由 `gemini-3.8-flash` 批量产生；证据不足为 pending，不相关为 exclude。这两种情况都没有 ABC 标签。不得凭标题捏造结果，metadata-only 不能评级。

## 自动处理路径

现有 RSS 调度继续调用 `rss_fetch.yml`。最近运行是北京时间00:30、06:30、12:30、18:30四轮；本次不修改外部调度器或采集频次。

每轮按以下顺序处理：

1. 原采集、元数据补齐、去重、入库确认和常规共享快照导出。
2. 仅在已取得本轮计划槽位、采集成功后，逐篇检查上线断点2026-12-09以来当前保留的数据。关键词不决定是否审阅；已审且证据未变的跳过。
3. 每批最多40篇、输入最多约60000字符，每轮最多2个生成请求。没有待审条目就不调用；不能因单轮预算用完声称全量完成。
4. 有效完整结果先写原请求账本，再投影到 `paper_abc_labels`。标签保存失败后，后续任务可用既有成功响应修复，不再调用模型。
5. 从本轮已生成的 optics_snapshot.json 刷新标签，再发布到原有 optics 共享快照。此步骤不重新采集、不调用模型。

标签阶段失败不会撤销采集或阻断原论文推送；工作流会报告warning、保留明确的剩余数和审阅状态。源库默认保留7天，长时间停机可能造成原始未审数据缺口，不能伪报已审。

独立每日18点的 `paper-review.yml` 定时触发已移除。该workflow只保留手动恢复入口，每轮也最多2次，与RSS路径共用同一账本。原 `PAPER_REVIEW_ENABLED` 变量不再控制新流程。自动执行由RSS采集后的步骤承接，不新增定时任务或聊天。

## 标签数据和关键词保持分开

`paper_abc_labels` 是当前标签投影，按Push article_id关联，并保存规范化DOI或Push身份键。每条包含证据指纹、标签、状态、理由、摘要、缺失证据、审阅时间、规则版本、模型及原题录。原 `paper_review_batches` 继续保留所有尝试和历史结果，绝不为了迁移或恢复删除计次。

历史成功结果可直接同步；兼容旧响应，但移除旧的外部consumer字段。现有付费结果及输入指纹继续复用，不因本次标签接入重新付费审阅。历史记录未保存模型名时留空，不猜测。标签记录独立于短期RSS rows保存，保留已标记文献题录。

共享快照在原有items上**只新增**：

```json
{
  "keywords": ["SBS"],
  "reviewFingerprint": "当前输入的证据指纹",
  "abcGrade": "A",
  "abcTags": ["A"],
  "abcReview": {
    "status": "candidate",
    "grade": "A",
    "tags": ["A"],
    "reason": "标签依据",
    "evidenceScope": "source_feed_excerpt",
    "reviewedAt": "审阅时间"
  }
}
```

上述结构仅为格式示例，不是真实论文结果。keywords不加入A/B/C，因此关键词匹配、高亮、筛选、计数、原排序和Zotero原关键词标签逻辑不受影响。没有评级时abcGrade为null、abcTags为空。

摘要或关键题录变化导致指纹改变时，旧标签不继续冒充当前标签，abcReview.status为stale。新审阅完成后更新标签；pending/exclude结果可以清除此前评级。尚未审阅为unreviewed，标签读取故障为unavailable。故障不等于exclude，也不默认降为C。

更新标签只刷新标签元数据和etag，保留原采集generatedAt。旧格式快照没有reviewFingerprint时，刷新工具拒绝猜测关联；通过下一轮正常RSS构建升级快照。

本次不修改HTML模板、网页、小程序、其他终端或显示样式。下游目前可以忽略新增字段；标签如何显示由后续单独接入。

## 调用硬上限

- 北京时间每天最多18个预留请求。
- 同时限制滚动25小时最多18次，覆盖供应商太平洋日期和夏令时边界。
- 共享D1请求锁覆盖HTTP全过程；前次结束后等待17个整秒，实际至少16秒，任何滚动60秒最多4次。
- 每轮2次是独立的运行上限，不是把全天额度改成2。手动、定时和文件试跑全部共用同一持久化账本。

失败、超时、非法输出、中断都占额度、不退款。数据库不可用不发请求；锁不自动过期；HTTP不跳转、不自动重试、不切模型。每次只发送1个HTTP请求，读取等待上限240秒。没有环境变量或CLI选项能提高固定硬上限。这些额度覆盖Push批审；其他仓库或Google项目里的调用须另行协调。

明确503/UNAVAILABLE在后续一次运行中，按D1时钟从失败结束起冷却至少1小时后才可重排。原尝试、原日期、输入、错误回执和计次都保留，新请求重新占额。当前运行遇到错误立即停。429、未知/超时、非法JSON、漏篇不自动恢复。

未知响应只能在用户明确接受可能重复计费后由操作员调用 `authorize_uncertain_retry`；记录原unknown及用户授权，不把unknown伪造成503。旧run须已结束、锁空闲、没有可用成功结果。该入口不由调度器自动调用。

## 手动维护和验证

```powershell
# 不调用模型，把已有成功响应同步为标签
python scripts/review_papers.py --sync-only

# 只准备，不调用模型或改变账本
python scripts/review_papers.py --from-file output/paper/input.json

# 手动有限生成，仍受共同硬上限约束
python scripts/review_papers.py --execute --batch-size 40 --max-calls 2

# 刷新本轮缓存快照，不重新采集，不调用模型
python scripts/export_paper_labels.py --publish

python -m pytest tests/test_paper_review.py tests/test_paper_labels.py tests/test_paper_feed_integration.py -q
```

rss_fetch.yml手动运行可选tag_mode=sync_only：正常采集后仅同步既有结果与标签快照，生成请求为0。默认process执行有限批审。工作流只上传计数摘要，不上传完整论文、标签理由、API key或完整回执。

本次142项相关离线检查通过，覆盖正向ABC标签、无评级/待核/排除、摘要变化失效、旧结果迁移幂等、投影失败后无模型修复、缓存快照刷新、原关键词和文章顺序不变、已有10次日请求后单轮仍只发2次、所有原硬限额及工作流顺序。实际D1迁移60篇成功结果（59排除、1待核），第二次同步0更新；前后请求账本均为原2026-12-09的10次，本次生成请求0次。当前没有候选ABC，不以测试用例的数据冒充真实标签。

## 项目边界

整个流程只使用Push的采集、D1和原optics共享快照。不调用其他文献项目的预检、评级、验证、入库或发布链路，也不读写其数据。此前添加在本地独立科研任务中的Push补充筛选入口已移除；其原有科研任务和已发布数据独立保留。
