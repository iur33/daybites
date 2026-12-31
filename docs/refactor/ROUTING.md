# 对话如何找到要改的那一笔

假设午餐有两份米饭，分别是 100 克和 150 克。用户说「中午的米饭记多了，应为 80 克」。系统已经知道目标份量，还缺一个选择。

| 这一轮 | 服务端保留的内容 | 用户看见的结果 |
| --- | --- | --- |
| 提出更正 | 午餐两条记录的引用和摘要，目标 80 克 | 询问要改哪一份，列出原份量 |
| 先问「今天吃了多少？」 | 原任务和版本保留，插问单独回答 | 已确认的当日汇总 |
| 回答「后面那份」或「150 克那份」 | 重新核对原来列出的两条记录 | 只预览 150 → 80 克 |
| 说「在刚才那个数上再减 15 克」 | 区分原始记录和未确认的预览 | 核对后预览 150 → 65 克，前一版失效 |
| 确认最新卡片 | 验证展示凭据、版本和账本快照 | 写入一次，返回回执 |

对比「还剩 15 克」，这个说法一般指原来 150 克里剩下 15 克，实际吃了 135 克。模型对自然语言可能有不同解释，确认前请核对目标行和最终份量。若原记录已经被另一台设备修改，请重新选择。

## 从请求到提交

用户只回答「第二份」时可以沿用之前的改动。若同时提出新要求，只继承选中的记录，重新校验操作和份量。拒绝旧要求或没说清新值时，先追问。目标、餐次、份量和每次提交的版本分别核对。

照片默认开启独立草稿。继续对话时，[按行更新草稿](../../backend/daybites/domain/draft.py)依据当前版本的行号和本轮原话合并更改，省略的行继续保留。[合并两份草稿](../../backend/daybites/application/draft_merge.py)需要用户选定另一份草稿，同时校验两份草稿的版本。合并不写账，任一版本已变化则保留原有内容，待用户重新核对。

| 职责 | 实现与约束 |
| --- | --- |
| 关联当前任务 | [网页](../../src/client/turn-routing.ts) 判断是否可走快捷操作。[请求](../../src/app/lab/useTaskActions.ts) 携带任务和版本。[服务端](../../backend/daybites/application/turns.py) 检查账号、会话和有效期，区分接续、插问、另起一餐和从草稿切到已入账项。 |
| 判断能做什么 | [Route](../../backend/daybites/agent/routing.py) 分开判断能否提出更正和能否新增草稿。普通文本不会因缺少某个动词而失去预览工具。明确只读、假设、拒绝修改等限制优先。 |
| 回答缺项 | [Dialogue](../../backend/daybites/agent/dialogue.py) 判断当前回复接续哪项任务。[追问处理](../../backend/daybites/agent/clarification.py) 区分原份量和更正值，保存待补的目标、份量、总重或草稿归属。用[稳定引用](../../backend/daybites/agent/continuity.py)找回原行。 |
| 调用模型 | [请求编排](../../backend/daybites/application/recognition.py) 先检查确定性快捷操作。需要模型时，[主循环](../../backend/daybites/harness.py) 从同一次响应读取动作及可选的 `intent`。拆餐仅针对符合条件的新餐，仍可回到单次识别。 |
| 调用工具 | [工具循环](../../backend/daybites/agent/tool_loop.py) 管理轮次与次数。[工具执行器](../../backend/daybites/infrastructure/tool_session.py) 检查本次登录、权限、参数、预算和新证据。只有用户显式选中的历史照片才能经过[照片复查](../../backend/daybites/infrastructure/media_review.py)检查授权和过期时间后发送给模型。 |
| 核对差异 | 当日单项可直接提出候选。跨日和批量更正须先读取源行。直接候选、工具候选和对话内的份量快捷更正都要核对目标与操作。手工编辑和本地快捷指令经[提案服务](../../backend/daybites/application/proposals.py)在当前账本上试算。 |
| 写入 | 模型没有提交工具。展示后才能确认当前提案，确认时再校验账号、版本、焦点、重复风险与快照。重复的确认请求可取回同一回执。 |

## 为什么问号不会关掉改账工具

「能不能把午餐米饭调到 80 克？」可以是礼貌的更正请求。「如果调到 80 克会怎样？」需要先试算。新版网页把自动判断的咨询倾向放在 `consultHint`。明确的 `consult=1` 和只读查询接口仍强制只读。客户端传入的标记不能开启改账权限。

模型可以在已有响应中补充 `intent.kind`、行引用 `target`、本次原话片段 `quote` 和缺项 `missing`。增减量可用 `delta` 和 `basis` 区分。批量更正可以用数组列出行引用。服务端核对引用与输入、目标行和数值，拒绝缺失、重复或无关的行号。没有把握时会追问或拒绝生成卡片。中文表达、食物别名和配料占比仍有识别边界。

`get_records` 用于读取当天或历史记录。需要 `propose_changes` 时，先读取，下一轮再单独预览。混合调用只处理读取。重复相同参数且没有新证据时停止。默认主循环最多 3 轮工具交换，新策略合计最多 8 次工具调用，达到限制后只能给出最终回复。价格资料暂不支持长期保存，记录饮食习惯需要用户单独确认。

## 复现和排查

在已安装依赖的隔离开发目录，从仓库根运行下列命令。前两条使用合成数据和固定响应。第三条还会构建网页并运行浏览器测试，需要对应浏览器。

```sh
(cd backend && .venv/bin/python -m pytest -q tests/test_routing.py)
backend/.venv/bin/python evals/daybites/acceptance.py \
  --policies v2.continuity.portions.evidence.nutrition.routing \
  --cases polite choice aside
backend/.venv/bin/python evals/verify.py --browsers chromium webkit
```

[口语样例](../../backend/tests/routing_cases.json) 和[接口测试](../../backend/tests/test_routing.py)检查目标行、份量、未授权操作和确认前后状态。[网页路由测试](../../tests/turn-routing.test.ts)检查版本切换和快捷操作。[浏览器测试](../../tests/runtime.spec.ts)覆盖刷新、插问、取消、改口、确认和断线重连。固定响应只检验应用行为。只有[显式配置服务商、模型和密钥](../../backend/README.md#从服务器配置)并给验收脚本加 `--provider` 才会调用真实模型，可能产生费用。建议使用合成输入，比较同一初始账本下的多次结果。

[观测脚本](../../evals/daybites/observe.py) 在数据库主机只读汇总未过期任务。运行 `python evals/daybites/observe.py <数据库路径>` 后，按 `byPolicy` 查看策略。可从下表定位问题。

| 问题 | 看哪里 |
| --- | --- |
| 浏览器有没有发出请求？ | 浏览器本地的 `daybites:route` 事件只含阶段名。结合网络面板看快捷入口、日期校验和是否带上任务。服务端无法统计未发出的输入。 |
| 模型有没有机会更正？ | `routing.relation`、`restriction`、`counts.visibleProposal`、`counts.directAllowed`。明确快捷操作可不调用模型。 |
| 为什么没有卡片？ | 对照 `modelAction`、`intent`、`denial`、`lastToolError`、`missing` 和最终 `outcome`。 |
| 用户是否看到了卡片？ | `proposals` 区分未收到展示回执、已展示待确认、已取消、冲突和已提交。收到展示回执不能证明用户读过内容。 |

新增诊断字段限枚举、布尔值和计数。临时任务工作区仍需保留待确认资料，聊天和用户主动提交的反馈另有各自的存储路径。观测脚本不导出正文、账号、原图或模型参数。汇总只反映保留期内的事件，不能直接当作意图识别准确率。

## 配置与回退

新策略为 `v2.continuity.portions.evidence.nutrition.routing`。`routing` 依赖 `continuity` 和 `evidence`。建议先在独立账号或隔离副本验证再放量。切回 `v2.continuity.portions.evidence.nutrition` 后新任务按上版运行，已经开始的任务继续使用创建时的版本。移除新代码前应等这些任务结束或过期。此变更沿用现有任务、事件和回执表。
