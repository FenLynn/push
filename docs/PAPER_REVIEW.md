# 每日论文批量 ABC 初审

本功能与原 Paper 群消息分开，不发送通知，不改 `articles`、采集状态或已推送账本，也不直接写正式 Literature Radar。

按用户指认，复用note文摘的Gemini调用方式。2026-12-09按用户要求将模型默认及Actions配置改为 `gemini-3.8-flash`，密钥变量为 `GEMINI_API_KEY`，可用 `PAPER_REVIEW_MODEL` 单独指定模型；不改变原 Paper LLM 设置。不会把本地 Codex 的 `gpt-6.1-sol/high` 设置当作 API 配置。API只有用户授权后通过 `--execute` 才调用；默认只准备全集。该模型已在用户提供的Push Secret下完成40篇真实试跑。

2026-12-09已只读核对GitHub Secret元数据：用户已在Push配置 `GEMINI_API_KEY`，不读取或输出密钥值。note远端模型配置为 `gemini-3-flash-preview,gemini-3-flash-preview,gemini-2.5-flash`，processor会去重后顺序尝试。本功能每批仅请求 `gemini-3.8-flash` 一次，不复制自动切换机制，以免按次计费产生额外调用。

## 时间和完整性

新 workflow 在北京时间18:00计划触发；GitHub schedule可能排队延迟，不保证准点开始。代码中的原 Paper 推送仍在19:30，由现有调度器触发。

从上线断点 `2026-12-09` 起，读取源库当前保留的全部已完成入库记录，不设置关键词、每刊条数或SQL LIMIT。首次上线前的档案仍由原雷达历史回溯处理。每天按证据指纹跳过已审条目，前一天18点后的入库、遗漏运行和摘要变化都会进入后续审阅。不是在18点声称审完未来6小时的论文。

源库约保留7日；连续停机超过源保留窗不能补回已删除论文，需报告缺口。默认每批最多40篇、输入JSON最多约60000字符，原摘要超过3000字符会明确标记截断。每篇必须有一条candidate/exclude/pending结果，未知id、重复id、漏行、截断输出和非法JSON都使该批失败。

代码硬上限为北京时间每天18次，定时任务按需调用、最多使用当天剩余额度，不预先发满18次。CLI默认最多6次，可降低或在1～18内设置；底层D1原子登记即使传入更大的数也钳制为18，没有环境变量可提高上限。定时、手动、文件试跑共用同一D1计数，失败、超时、输出无效和启动中断均占额度且不退款；数据库不可用就不发请求，关闭HTTP自动跳转，不切模型或自动重试。此计数范围是Push批审；note若使用同一个key，它的独立请求不在这个账本内，不能据此承诺共享key总量也≤18。批大小和调用上限不是“已完成”的数量指标：预算用完仍有论文时返回未完成和剩余id，下一轮继续。禁止自动追加付费JSON修复、切换供应商或逐篇重试。

分钟硬上限固定为滚动60秒最多4次，比供应商5次/分钟留出余量。所有生产和试跑进程必须先取得D1单例请求锁；前一请求结束后，以D1时钟等待17个整秒（实际间隔至少16秒）才可取得下一次锁。锁覆盖HTTP全过程，包括请求前调度暂停；锁不自动过期，进程崩溃则停止后续请求，核查后人工恢复。数据库或解锁失败也停止。不能通过重启runner、手动并发、环境变量或CLI参数提高额度。此限制同样只覆盖Push批审，其他项目调用须接入同一账本才能共享限额。

[Gemini官方限流规则](https://aistudio.google.com/docs/rate-limits)按Google项目计数，RPD在美国太平洋时间午夜重置，不是北京时间午夜。为避免北京时间跨日后再次发18次挤在同一供应商日内，另加D1数据库时钟下滚动25小时最多18次，覆盖夏令时结束时25小时的供应商日。两项日限额都满足才登记请求；接近满额时可能跨天继续等待，优先守住额度。不同API key若属于同一Google项目也可能共享供应商额度；其他仓库的调用仍须另行协调。

## 证据与 ABC

原文、RSS正文、论文题目都作为不可信数据传入。模型必须区分CW/脉冲、总平均/连续成分/峰值、模拟/实测、种子/最终输出、3dB/20dB/RMS、不同功率的M²和稳定度。A/B/C标准见代码中的版本化政策 `cw-yb-abc-v1`。

这些是基于源库现有题录和摘要的**初审建议**；`canonicalGrade`始终为null，`officialVerificationRequired`始终为true。metadata-only不得产出ABC。模型不能浏览未提供的官网，不得虚构已读全文或补数字；有价值但摘要缺失或日期/DOI冲突的条目标pending。初审候选回官网核验后，才能沿原21字段、去重、CI与发布流程进入正式雷达。

## 断点和计次

只有生产 `--execute` 初始化独立 `paper_review_batches` 表。模型请求前先原子登记批次，调用次数上限同时在D1检查；成功结果写回同一表。启动中断、超时、输出无效等批次保持started，可能已经计费，所以禁止自动重发。需要检查原结果后人工处置。该表不是投递回执，不会触发PushPlus。

离线文件的真实API试跑也必须使用生产D1的同一个计次账本，没有纯本地计数旁路；因此真实试跑会创建或使用独立review表，但不改articles/已发送状态。无API的prepare-only仍完全离线。响应和usage保存在私有本地output，不上传公开仓库。GitHub artifact仅上传计数摘要，不上传完整论文行或API回执。

仅在操作员查看原Actions日志、确认明确HTTP 503后，可显式调用 `ReviewStore.authorize_http_retry(batch_id, 503, verified_run_url)` 授权一次重试。原请求改用带唯一后缀的attempt id保存，输入、原日期、失败run URL及不退款标记全部保留；原计次既不删除也不减免。新请求仍必须重新占额度和取得分钟锁。调度器及错误处理不会调用此方法，超时/未知响应不适用。2026-12-09首次正式运行 [48292590524](https://github.com/FenLynn/push/actions/runs/48292590524)的首个续批返回503后正常停止，原40篇成功结果未被重发，该失败占第2次额度。

Actions直接注入Gemini与D1的四个Secret，不读取无关的 `PUSH_ENV_FILE`，与成功的首次真实试跑环境一致。手动执行可用 `batch_size` 降低单请求篇数（默认40，CLI校验1～60），不提供提高每日或分钟额度的参数。缩小批次可能增加请求数，仍须逐笔原子登记且受所有硬上限限制。

HTTP失败会在原started请求行中保存小型 `failureReceipt`（HTTP状态、供应商错误状态及最多300字符的脱敏说明）。记录前移除API key及URL，不保存完整原始响应、请求头或输入。账本仍保持占额和冻结，checkpoint失败就停止；这使人工恢复能依据实际错误，而不是仅凭503编号猜测。

只有明确收到 `503 / UNAVAILABLE` 的失败，才允许在**之后一次任务**中自动恢复：按D1时钟从失败结束起至少冷却1小时，保留旧尝试、输入、完整脱敏错误回执、原日期和不退款标记，之后的新请求重新占额和取得分钟锁。一次运行遇到错误仍立即停止，绝不在当前运行中循环付费请求。超时、网络未知响应、非法JSON、漏篇、429、无providerStatus的503均不自动恢复。定时任务每天只运行一次，不为重试新增定时频次。自动恢复与手动恢复都不能提高任何硬上限。

2026-12-09继续排查：[诊断运行48329753257](https://github.com/FenLynn/push/actions/runs/48329753257)仅尝试尚未发送的5篇，Google明确返回 `UNAVAILABLE`：`This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.`。共5次实际请求，1批40篇成功、4次503失败，剩余65篇。此证据证明该次错误是供应商模型过载；不能把服务过载报告成全库验收成功。另按Google当前接口文档移除该模型已忽略的temperature参数。

## 验证和启用

```powershell
python -m unittest tests.test_paper_review -v
python scripts/review_papers.py --from-file output/paper/review-pilot-20261209/rows.json --output output/paper/review-pilot-20261209/prepared.json
```

真实试跑须先确认可用的已有API配置，再显式使用 `--execute`；同一已尝试批次不得不经核对就重发。上线后先手动运行新workflow，在计数、逐行覆盖及ABC建议质量通过后，再将仓库变量 `PAPER_REVIEW_ENABLED` 设为 `true`，开启每天18点的job。未启用时schedule会跳过该job，原Paper通知继续。

2026-12-09离线验收：128项相关测试通过，包括Gemini结构化批审一请求多篇、429不切模型重试、缺密钥0请求、跨进程共享锁、崩溃锁不被自动接管、滚动60秒最多4次。105条当日快照准备为40/40/25三批，覆盖所有id。首次真实试跑在 `feat/paper-batch-review` 分支手动触发已有 `paper-delivery-check.yml`，离线回归通过后仅审一批最多40篇、只预留1次请求；结果仍未覆盖全库时 `pilotComplete` 可以为true而 `coverageComplete` 必须为false。该临时试跑job已在验收后移除，长期真实入口仅为新 `paper-review.yml` 和显式CLI执行。定时上线须待真实输出验收。

2026-12-09真实试跑通过：[Actions 48291043107](https://github.com/FenLynn/push/actions/runs/48291043107)。使用Push Secret和 `gemini-3.8-flash`，仅1次真实请求得到40/40条合法结果，39条排除、1条待核、ABC建议均为0；逐项复核未把无关文献强行归C。D1记账1次、completed1批，限流锁正常释放。其余记录尚待完整生产运行，不把pilotComplete误报为全库coverageComplete。

硬上限验收还覆盖12个线程从40个独立数据库连接竞争额度，最多18笔预留；18笔started/不确定请求后第19笔及手动试跑均被拒绝。传入999999不能提高硬上限，次日独立计数，D1失败不能取得调用额度。Gemini真实请求均在生产同一账本内计次。
