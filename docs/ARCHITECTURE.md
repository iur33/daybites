# 食迹 DayBites · 共创者架构指南

[先看全貌](#一个站点内有哪些组件) · [跟一笔账](#一条消息怎样变成一笔账) · [工具与对话](#工具为什么会出现或消失) · [数据和确认](#数据怎样保存和恢复) · [从代码入手](#共创者从哪里动手) · [小模型展望](../ROADMAP.md#小模型实验计划)

**一分钟读懂食迹。** 食迹是一个用中文对话记餐的助手。浏览器和 Android 共用 Next.js 网页，FastAPI 把请求交给一个 Python 服务。对话任务、工具和账本都在这个服务里，SQLite 保存每个站点自己的数据。能查表或直接换算的先用程序处理，复杂理解和估算再交给站点主模型。

> **谁决定改哪一笔？** 模型可以理解“后面那份”的语义。服务端要找到对应的原记录，网页要显示修改前后的差异。用户确认后，服务器还会重查原记录。模型没有直接写账的工具。

| 你接手的工作 | 先读哪里 | 读完应能回答 |
| --- | --- | --- |
| 产品、设计、客户端 | [多轮示例](#一条消息怎样变成一笔账) | 何时追问，何时显示卡片，何时才算记上了？ |
| 后端、数据 | [请求路径](#请求经过哪些代码)和[数据边界](#数据怎样保存和恢复) | 如何恢复未完成任务，为什么两次点击只记一笔？ |
| 模型、算法 | [工具选择](#工具为什么会出现或消失)和[小模型展望](../ROADMAP.md#小模型实验计划) | 哪一步需要模型，哪个判断必须由程序保留？ |
| 想先复现问题 | [协作入口](#共创者从哪里动手) | 从哪条测试开始，怎样判断问题发生在哪一层？ |

## 一个站点内有哪些组件

食迹可以把文字、照片或语音整理成待核对的饮食记录。用户也可以补记昨天的午餐、调整一份菜的重量，或在改账前试算营养变化。

业务服务采用**模块化单体**。各模块按职责分开，在同一个进程内协作。这样一次确认可以把账本变更和回执放在同一个数据库事务里，要么一起成功，要么一起撤销。

```mermaid
flowchart TD
    A["用户 · 浏览器或 Android"] --> B["Next.js · 对话、预览、确认"]
    B --> C["FastAPI · 会话、权限、协议"]
    C --> D["任务内核 · 轮次、版本、恢复"]
    D --> E["食迹业务 · 语境、规则、工具"]
    E <-->|需要时| F["站点主模型 · 理解与估算"]
    E --> G["回答、追问或提案"]
    G -->|展示给用户| B
    B -->|确认已展示的提案| H["确认服务 · 核对原记录与差异"]
    H --> I[("本站 SQLite · 账本与回执")]
    D <-->|任务与工作区| I
    E -.->|读取快照| I
```

**这里有两段不同的请求。** 第一次请求在“回答、追问或提案”处返回。只有看到提案并确认，才发起写账请求。图中的确认请求也经过同一个 FastAPI 入口。模型服务只接收本轮需要的上下文，没有直接操作数据库的接口。

| 层次 | 负责的决定 | 主要代码 |
| --- | --- | --- |
| 网页和 Android | 采集输入、显示当前任务和候选差异、恢复页面。Android 内嵌同站网页 | [聊天界面](../src/app/lab/Chat.tsx) · [任务交互](../src/app/lab/useTaskActions.ts) · [网页转发](../next.config.ts) |
| 接口和会话 | 校验登录、账号范围与请求格式，协商当前可用能力 | [应用入口](../backend/daybites/web/app.py) · [V2 接口](../backend/daybites/web/runtime_api.py) · [会话](../backend/daybites/infrastructure/session.py) |
| 通用任务内核 | 任务有没有过期、版本能不能接续、重复请求应该返回什么 | [Runtime](../backend/agent_core/runtime.py) · [状态转换](../backend/agent_core/state.py) · [数据约定](../backend/agent_core/contracts.py) |
| 食迹业务 | “少吃一半”指哪一份、数值该怎么换算、要不要先问一句 | [轮次编排](../backend/daybites/application/turns.py) · [识别入口](../backend/daybites/application/recognition.py) · [多轮理解](../backend/daybites/agent/dialogue.py) |
| 模型与工具 | 构造模型输入，开放可用工具，检查参数和证据，限制调用次数 | [模型循环](../backend/daybites/harness.py) · [工具执行器](../backend/daybites/infrastructure/tool_session.py) · [模型适配](../backend/daybites/model.py) |
| 账本与存储 | 试算、复核用户看到的变化、保存结果、处理后续导出 | [提案](../backend/daybites/application/proposals.py) · [写账](../backend/daybites/application/ledger_commands.py) · [存储](../backend/runtime_adapters/storage.py) |

我们把围绕模型的一整套执行机制称为 **Agent Harness**。其中 `agent_core` 认识任务、版本和回执，`daybites` 认识食物、份量和餐次。文件 `harness.py` 只覆盖其中的模型交互部分。修复“改错了餐次”通常从业务层查起，修复“断线后重复执行”才需要检查任务内核。

### 从自建入口开始

[本地 V2 入口](../backend/local_v2.py)把[示例配置](../backend/examples/local-v2.json)交给 [create_app](../backend/daybites/web/app.py)。浏览器访问的 `/api/*` 由 Next.js 转发到同一台机器上的 Python 服务。Android 构建时[指定自己的站点](../android/README.md#构建)。自建站与官方站各自保存登录码、申请、会话和账本。首页的官方申请按钮只打开外部链接。

| 你想改变什么 | 在哪里处理 | 需要保留的限制 |
| --- | --- | --- |
| 注册与管理 | [申请与审批](../backend/daybites/web/registration.py) · [站点管理](../backend/daybites/web/admin.py) | 默认关闭新申请。在服务器初始化管理员，按稳定的账号标识授权。昵称和每日识别额度各自独立 |
| 主模型与密钥 | [管理接口](../backend/daybites/web/site_model.py) · [凭据与配置](../backend/daybites/infrastructure/site_model.py) | 只有管理员能更改全站配置，保存后不回传密钥。显式服务器配置优先。详见[备份与恢复](../backend/README.md#站点模型配置) |
| 服务商与语音 | [站点设置](../src/components/settings/SiteModel.tsx) · [服务信息](../src/lib/site-model.ts) · [语音转写](../backend/daybites/web/voice.py) | 后端决定可选服务商和转写服务。网页按站点实际配置显示隐私说明。客户端只能请求异步处理，不能用请求头切换模型 |
| 对话协议与能力 | [策略开关](../backend/daybites/infrastructure/rollout.py) · [网页连接](../src/app/lab/useTaskActions.ts) | V1 是兼容入口。V2 提供任务、提案和恢复。已有任务保留原策略，网页按服务端返回的能力显示操作 |

自建示例使用 `v2.continuity.portions.evidence.nutrition.routing`，依次启用多轮续接、份量换算、证据核验、营养校验和工具路由。路由依赖多轮与证据模块。如果网页能登录却没有新版能力，先检查启动入口是否传入 `runtime_config`。没有传入时不注册 V2 接口，传入但校验失败时默认把新任务分给 V1。

## 一条消息怎样变成一笔账

假设午餐已经有两份普通熟米饭。第一份 100 克，第二份 150 克。为了让数字可复算，示例两份都按本站默认值每 100 克 150 千卡记入。表格只合计这两份米饭。

| 步骤 | 用户输入 | 服务端如何处理 | 已入账的米饭 |
| --- | --- | --- | --- |
| 1 · 追问 | 午餐米饭应该是 80 克 | 找到两条候选，保留目标 80 克和两条记录的引用，追问要改哪份 | 100 + 150 克，375 千卡 |
| 2 · 插问 | 今天吃了多少？ | 单独读取当天已入账数据，回答后检查原任务还能否恢复 | 100 + 150 克，375 千卡 |
| 3 · 预览 | 后面那份 | 重新核对第二条，展示 150 → 80 克，预计减少 105 千卡 | 100 + 150 克，375 千卡 |
| 4 · 确认 | 点击最新卡片的确认按钮 | 复核原行和差异，保存第二份 80 克，返回回执 | **100 + 80 克，270 千卡** |

**为什么能接上“后面那份”？** 服务端在任务的工作区中保存待补的问题、候选引用和已给出的量。恢复时再读账本。行的显示顺序可能改变，不能把“第二份”永久理解为数据库第二行。[恢复逻辑](../backend/daybites/agent/continuity.py)会用记录编号、日期和内容摘要复核原行。若另一台设备已改动目标记录，需要重新核对。

**同一句话，换个起点试试。** 「米饭改成 80 克」在下面四种状态里，产品应给出不同响应。共创者可以直接拿这张表编写回归测试。

| 当前状态 | 用户应该看到 | 应保持不变 |
| --- | --- | --- |
| 只有一份未保存的米饭草稿 | 草稿改成 80 克，等待保存 | 正式账本 |
| 当天只有一条明确匹配的已入账米饭 | 原份量和 80 克的差异预览 | 确认前的原记录 |
| 草稿和账本都有同名米饭，指代不清 | 追问要改草稿还是已记记录 | 两边原值 |
| 明确要求只试算，例如“如果改成 80 克呢，先别记” | 解释预计变化 | 原记录及写入权限 |

[熟米饭参考值](../backend/daybites/domain/rice.py)用于新估算，默认一碗 150 克，即 225 千卡。标签、个人食品库和明确的自定义数据优先。生米、炒饭单独处理。旧记录沿用原有营养数据，改份量时要区分“按原记录缩放”和“按默认值重新估算”。

## 请求经过哪些代码

### 第一步 · 判断这句话接在哪里

1. [选图处理](../src/app/lab/usePhotoIntake.ts)只在本机压缩、预览和裁剪照片。[输入框](../src/app/lab/Composer.tsx)在用户点发送或按回车时才提交照片和本次说明。切换页面、跨日、恢复网络都不会触发上传。普通消息由 [Chat.send](../src/app/lab/Chat.tsx) 和 [planTurn](../src/client/turn-routing.ts) 结合当前任务处理。语音先由[转写接口](../backend/daybites/web/voice.py)转成可编辑文字，用户发送后才进入对话。
2. 网页从 `GET /api/chat-day` 读取对话和可用能力。[TaskApi.recognize](../src/client/task-api.ts) 发出 `POST /api/v2/turns`。这条路径用 `kind=meal` 发送自然语言，咨询也可能从这里进入。不能只根据 `kind` 断定用户想写账。
3. [submit](../backend/daybites/web/runtime_api.py) 校验会话并解析请求。[Turns.admit](../backend/daybites/application/turns.py) 决定它和原任务的关系，交给通用内核受理。网页可以先收到表示“已受理、仍在执行”的 HTTP 202，再按任务编号查询进度。

这里要区分三个概念。**对话**按当前聊天日期 `windowDay` 组织。**任务**代表一件还在办的事，例如更正午餐。**轮次**代表用户的一次输入。一次任务可以经历多轮，中间也可能插入另一个任务。入账日期 `day` 可以不同于聊天日期，例如今天补记昨天的晚餐。

| 关系 | 典型说法 | 服务端动作 |
| --- | --- | --- |
| `fresh` | 第一条“晚餐吃了面” | 没有接续的任务，新建任务 |
| `continue` | “后面那份”“其实是 80 克” | 按原任务和预期版本接续，保留待补信息 |
| `aside` | 修改时问“今天总共吃了多少” | 独立处理只读插问。父任务的版本、有效期与当前焦点仍允许时才恢复 |
| `record` | 草稿还在，用户明确说“改已入账的那份” | 把目标转向正式记录，避免把草稿当成原行 |
| `switch` | “再记一顿晚饭” | 另起任务，隔离旧任务的候选和数量 |

如果插问前已经有待确认卡片，恢复焦点时要重新展示提案，旧的展示凭据失效。这里的“焦点”指服务器认定当前可以继续操作的任务。另一台设备切换了任务时，旧页面不能自行抢回确认权。

### 第二步 · 先找可验证的答案

[prepare_meal](../backend/daybites/application/recognition.py) 在短事务中取得当前账号的账本快照和未过期对话，检查能否在本地回答。随后按需建立 [Route](../backend/daybites/agent/routing.py)，用 [Dialogue.resolve](../backend/daybites/agent/dialogue.py) 处理追问、选择和改口，用食品库核对已知份量。需要外部推理时，数据库读取事务已经结束，避免等待网络时一直占住数据库。

| 上下文来自哪里 | 解决的问题 | 不能代替什么 |
| --- | --- | --- |
| [账本快照与当日汇总](../backend/daybites/context.py) | 今天已经吃了哪些，哪些营养项缺失 | 草稿里的食物不能提前算入已入账合计 |
| [任务工作区和稳定引用](../backend/daybites/agent/continuity.py) | “这份”指向谁，当前还缺哪个数 | 不能跳过原行复核 |
| [近期对话](../backend/daybites/infrastructure/conversation.py)与已确认习惯 | 理解简称、口语和上文 | 历史消息不能授权本次修改 |
| [照片证据](../backend/daybites/agent/evidence.py) | 区分本轮图、旧图、餐前餐后和包装标签 | 旧图还要受账号、日期、有效期和用户意愿约束 |
| [食品规格](../backend/daybites/domain/serving.py) | 一盒、一勺与克、毫升如何换算 | 没有换算依据时不能把体积直接当重量 |

### 编辑草稿和查询食物时，哪些步骤不用模型

[查热量](../src/app/lab/FoodPicker.tsx)调用登录后可用的 `POST /api/food-catalog`。[接口](../backend/daybites/web/catalog.py)按名称检索或接收份量参数，[换算逻辑](../backend/daybites/domain/catalog.py)扣除骨头和剩余部分，再计入实际吃下的额外配料。单独查询不创建对话，也不写入账本。想看具体数值可以跟着[烤鸡腿和米饭](NUTRITION.md#走一遍烤鸡腿和米饭)算一遍。

[草稿编辑器](../src/app/lab/DraftEditor.tsx)固定在对话顶部。加减按钮和直接输入通过[同一套换算](../src/lib/draft-food.ts)更新营养。[撤销与重置](../src/app/lab/useDraftHistory.ts)分别回到上一步和首次草稿。客户端通过任务接口同步当前版本，[服务端](../backend/daybites/domain/draft.py)保留初始内容并核对续接结果。用户手动修过鸡腿的份量，下一轮只想换掉米饭时，要检查其余食物有没有被旧结果覆盖。对照[草稿接续测试](../backend/tests/test_editable_draft.py)和[浏览器用例](../tests/editable-draft.ts)。

### 第三步 · 需要模型时选择处理方式

- **独立新餐的分段。** 客户端传入 `planMeal`，服务端的 `Route.may_plan`、[MealRecognition.plan](../backend/daybites/application/recognition.py) 和 [parallel_meal](../backend/daybites/agent/meal_plan.py) 继续筛选。已有一次名为 `mealPlan` 的模型请求，专门把“2 勺蛋白粉一盒牛奶”拆成原文片段。
- **分段后的估算。** 自建 V2 默认策略校验 2 至 8 段的原文顺序、覆盖和独立性。先用食品库或明确的标准份量，余下部分最多并发处理 4 段，子任务关闭工具。按输入顺序合并成一个完整草稿。缺一项就回到整句识别，避免把半份结果当成完整一餐。
- **整句识别。** 不适合拆分、分段失败或需要理解旧任务时，走 [Harness.run](../backend/daybites/harness.py)。模型可回答、提出追问、生成草稿或修改候选。每一种结果都要符合相应结构和业务规则。附图请求与旧图复查有各自的限制。

如果用户说“鸡腿和米饭加起来 300 克，我只吃了三分之一”，两个食物共享重量和比例。即使找到了两个食物名，也不能各按 300 克估算。这是判断能否独立拆分的典型反例。

## 工具为什么会出现或消失

“工具裁切”指程序在请求模型前筛选它能看到的函数。裁得太少，模型可能对着不相关的工具反复尝试。裁得太多，模型连正确操作都无法提出。定位问题时，先区分**用户想做什么、当前允许做什么、这一轮实际做了什么**。

| 决定 | 谁负责 | 示例 |
| --- | --- | --- |
| 是否确实只读 | [前端提示](../src/client/turn-routing.ts)和[服务端语义规则](../backend/daybites/agent/utterance.py) | “能不能把面调到 280 克？”可能是礼貌的修改请求。网页标记的 `consultHint` 仅提供线索。明确试算、强制只读或拒绝修改优先 |
| 是否允许提案 | [Route.can_propose / constrain](../backend/daybites/agent/routing.py) | 明确只读、另起新餐、当前草稿或日期冲突限制已记记录的修改。缺少“改”这个动词本身不会关闭预览 |
| 给模型哪些工具 | [ToolSession.visible](../backend/daybites/infrastructure/tool_session.py) 和 [ToolLoop.visible](../backend/daybites/agent/tool_loop.py) | 根据本轮范围和用户能力开放工具。附图主请求不开放这组文本工具，旧图复查另有资格检查 |
| 调用和结果是否合法 | 工具执行器、[Session](../backend/daybites/tools.py) 和路由校验 | 校验日期、原行、数量、操作类型和证据。模型声称“用户已确认”不会触发提交 |

### 模型可以请求什么

| 工具 | 用途 | 常见误解 |
| --- | --- | --- |
| `get_records` | 读指定日期的原始记录和行号 | 在工具提案路径上，只有它提供原行已读的依据 |
| `get_goals`、`get_week` | 查目标、已确认习惯、近七天汇总与缺项 | 汇总无法替代某条原始记录 |
| `search_history`、`search_food_library` | 检索历史食物或个人食品库 | 同名命中不代表用户选中了某一行 |
| `calculate_nutrition` | 按给定克重换算已记食物 | 计算结果不会自行写入账本 |
| `propose_changes` | 一次预览本轮要调整的记录 | 必须先读原行，再单独提案。同一轮同时查询和提案时，查询结果还来不及作为提案依据 |
| `review_photo` | 用户点「引用原图追问」，再点「复查原图并发送」，服务端才会复查所选图片 | 主模型不能自行调取。按账号、对话日和有效期核对，过期或撤销时不再读取 |

**两条预览路径。** 当日目标明确的单项更正可以由规则或模型直接提出候选。跨日和批量更正走先读取来源、再提交工具提案的路径。直接候选也要核对目标和操作。排查时看候选是否正确、是否通过校验，不能把“没调用工具”一概当成失败。

**执行上限。** 当前主模型循环默认最多 3 轮工具交互，合计最多 8 次工具调用，达到限制后只能生成无工具答复。重复失败且没有新证据时会停止。这个上限只描述主循环，拆餐估算、照片和其他模型阶段另受[整轮预算](../backend/daybites/infrastructure/provider.py)管理。

## 数据怎样保存和恢复

### 一句话里有多个要求时

「配菜别动，把午餐主菜调到 75 克，再算算今天蛋白质一共多少」会经过三步。

1. [本轮计划](../backend/daybites/agent/turn_plan.py) 标出需要保留的对象、要改的内容和后续问题。对话仍携带本轮原话。用户说「别改了」会终止待选动作，插问才保留返回位置。
2. [修改依据](../backend/daybites/agent/action_evidence.py) 核对模型给出的行号、字段和引文。[路由校验](../backend/daybites/agent/routing.py) 再把改动与真实记录逐行比对。模型也可以沿用单项响应格式，执行前仍经过同一套校验。草稿另按[当前行序](../backend/daybites/domain/draft.py)合并，漏掉一行不会删除它。
3. [预览生成](../backend/daybites/application/proposals.py) 先在副本上应用完整改动，然后按[查询范围](../backend/daybites/domain/ledger_query.py)计算当天合计。查不到指定食物时提示核对，缺失的营养项不会当作零。

[浏览器验收](../tests/editable-draft.ts)检查刷新前后是否为同一份预览。[服务端验收](../backend/tests/test_turn_observation.py)核对工具顺序、确认幂等性以及历史选择。幂等性指同一请求重试也只能写入一次。

### 从预览到回执

```mermaid
sequenceDiagram
    participant U as 用户
    participant W as 网页
    participant S as 任务与提案服务
    participant DB as 站点数据库
    U->>W: 后面那份
    W->>S: 续接任务，带上已知版本
    S->>DB: 重读原行，保存候选差异
    S-->>W: 待确认的最新预览
    W->>S: 渲染后登记 presented
    S-->>W: 展示凭据 presentationId
    U->>W: 确认
    W->>S: confirm，携带展示凭据和 requestId
    S->>DB: 事务内复核版本、原行和差异
    alt 条件仍成立
        DB-->>S: 保存账本和回执
        S-->>W: 返回回执
    else 另一设备已更改目标
        S-->>W: 冲突，重新核对
    end
```

[proposals.prepare](../backend/daybites/application/proposals.py) 对账本副本试算，生成待确认的变更。网页渲染对应版本后才调用 `presented`。**展示凭据只证明客户端展示了这个版本，不能证明用户已经阅读或同意。** 凭据绑定当前会话、任务、提案和焦点代次，最长 30 分钟，且不会超过任务有效期。

用户确认时，[Runtime.confirm](../backend/agent_core/runtime.py) 和 `proposals.commit` 重新核实权限、提案和资源版本。通过后，[ledger_commands.apply](../backend/daybites/application/ledger_commands.py) 调用[账本领域逻辑](../backend/daybites/domain/journal.py)，核对实际变化与预览一致。变更、任务结果、对话和回执在同一事务内保存。后续[授权导出](../backend/daybites/infrastructure/outbox.py)可以独立重试，不会重新记一餐。

### 状态和数据归属

| 状态或数据 | 存放位置 | 业务含义 |
| --- | --- | --- |
| 账号、管理员、申请 | `accounts`、`membership`、`site_meta`、`applications` | 稳定账号标识 `owner` 区分用户，昵称可改 |
| 正式账本 | `profiles.data` 中的记录 | 查账、统计和回执核对以已保存的记录为准 |
| 对话、图片和证据 | `chat`、`media`、`agent_evidence` | 受账号与保留期限制。清理临时预览不会删除正式账目 |
| 当前焦点、任务与执行过程 | `agent_conversations`、`agent_tasks`、`agent_runs`、`agent_steps` | 保存接续需要的工作区、版本、进度和检查点 |
| 提案、展示、回执 | `agent_proposals`、`agent_presentations`、`agent_receipts` | 分别回答“拟改什么”“展示了哪版”“最终提交了什么” |

任务一般经过 `received → planning → executing → verifying`。需要补充时进入 `waiting_input`，有待确认变更时进入 `awaiting_confirmation`。普通回答可以直接 `completed`。**任务完成并不总意味着账本变化**，核对提交要看回执。冲突、取消、中断和过期也都是明确状态，见[状态定义](../backend/agent_core/contracts.py)和[允许的转换](../backend/agent_core/state.py)。

### 接口速查与异常恢复

下表路径都以 `/api/v2` 开头。花括号表示请求中要替换的编号。

| 现场问题 | 接口或字段 | 正确恢复方式 |
| --- | --- | --- |
| 发出一句话后断网 | `POST /turns`、`GET /turns/{client_id}` | 每轮生成 `clientTurnId`。先按同一编号找已受理结果，避免新建一轮 |
| 重开页面或跨设备继续 | `GET /tasks?day=…`、`GET /tasks/{task_id}` | 取回可用任务。续接时带 `taskId` 与 `expectedVersion`，旧页面不能覆盖新版本 |
| 手动编辑或快捷更正 | `POST /proposals` | 可跳过模型，仍需在服务器试算、展示并确认 |
| 页面已显示卡片 | `POST /tasks/{task_id}/presented` | 绑定实际展示的 `proposalId` 和版本，得到 `presentationId` |
| 确认后网络断开 | `POST /tasks/{task_id}/confirm`、`GET /receipts/{request_id}` | 按本次确认的 `requestId` 查回执，再核对任务结果。保留期内重复同一确认不会多记一笔 |
| 用户想切换或放弃 | `POST /tasks/{task_id}/park` 或 `/cancel` | 暂时放下与明确取消分开处理。两者都不会把修改预览写入账本 |

**运行限制。** 任务数据保存在 SQLite，正在执行的异步工作仍由单个业务进程持有。任务默认最长 24 小时。网页断线后，已受理任务可以继续。服务进程重启后，[恢复逻辑](../backend/daybites/application/turns.py)检查未完成任务，结果未知的付费调用不会自动再发。不能只增加进程数量就假定并行工作和恢复仍然正确。

## 共创者从哪里动手

刚拿到仓库时，先按[贡献指南](../CONTRIBUTING.md#怎样验证改动)回放一次米饭更正。想验证多轮交互，可以从[路由用例](../backend/tests/test_routing.py)里的 `test_follow_after_aside` 读起，再对照[浏览器用例](../tests/runtime.spec.ts)看页面如何恢复。这里用的是合成数据和预设响应，可以验证业务行为，无法推断真实模型的准确率。

### 一个问题，从哪一层查起

| 现象 | 先看什么 | 复现或补测试 |
| --- | --- | --- |
| 换种说法就没反应 | 浏览器是否发出请求，`daybites:route` 停在快捷处理还是日期校验 | [网页路由](../tests/turn-routing.test.ts) |
| 问号让“帮我调整”变成只读 | 对照 `consultHint`、强制只读、`restriction`、`visibleProposal` 和 `directAllowed` | [缺动词也能走工具](../backend/tests/test_routing.py) 中的 `test_tool_path_without_verb` |
| 工具可见但没有卡片 | 查看 `modelAction`、`intent`、`lastToolError`、`denial`、`missing`。区分未选工具、参数不对、目标不明和证据不足 | [工具调用次序](../backend/tests/test_routing.py) 中的 `test_same_batch_cannot_use_its_own_observations` |
| 插问后“第二份”失去目标 | 检查是否携带父任务与版本、`relation` 如何判定、焦点是否改变 | [接续与旧卡片失效](../backend/tests/test_routing.py) · [任务界面](../src/app/lab/useTaskActions.ts) |
| 估算遗漏食物或重量翻倍 | 检查是否命中食品库、是否尝试拆分、原文有没有共享总量或否定 | [估算与证据](../backend/tests/test_meal_evidence.py) · [米饭](../backend/tests/test_rice.py) |
| 看到了预览，确认后却不确定是否记上 | 区分提案、展示凭据与回执。核对是否冲突，再按确认编号查结果 | [事务回退和并发](../backend/tests/test_runtime_web.py) · [任务内核](../backend/tests/core/test_runtime.py) |

[只读观测脚本](../evals/daybites/observe.py)能按策略汇总保留期内的任务和错误。浏览器上未发出的消息无法靠服务端统计复原。排查时优先记录阶段、枚举原因和计数，复现用合成账本，避免把用户原话、图片、账号、密钥或整份工作区贴进问题单。

**一次改动的最小验证。** 保留一条原先会失败的用例，再补一条“同样措辞、不同状态”的反例。同时断言界面输出、确认前账本不变、确认后只变目标行。涉及跨设备时，补一次旧预览确认或重复请求。共创者可以用[源码导读](refactor/IMPLEMENTATION.md)和[路由说明](refactor/ROUTING.md)继续深入。

想认领一项改动，请看[共创任务清单](../ROADMAP.md#可以从这里开始)。准备研究前置小模型时，先读[分段和工具推荐的试验边界](../ROADMAP.md#小模型实验计划)。
