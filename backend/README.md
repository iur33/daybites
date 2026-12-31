# DayBites Python 后端

自建入口为 [local_v2.py](local_v2.py)，HTTP 路由集中在 [web/app.py](daybites/web/app.py)。Next.js 负责同源转发，API 仅监听回环地址。本站独立管理账号和数据库。开发环境安装和启动见[根目录说明](../README.md)。

## 注册与审批

- 后端 `DAYBITES_REGISTRATION_MODE` 默认 `closed`。设为 `approval` 并绑定有效管理员后开放新申请。`GET /api/registration` 仅返回有效策略和可选链接。管理员变更在下次请求生效。
- 在本目录运行 `python -m daybites.web.admin`，子命令 `status` 只读检查，`init NAME` 初始化本地管理员，`migrate-legacy` 绑定旧版「本人」，`set-admin NAME` 转交给已有账号。使用 `--by-owner` 时按固定标识转交。只有管理员能查看全站用量和共享数据集。
- 本地默认使用 `.lab/`。操作现有生产同步库时，先备份并暂停写入，使用 `--production --dir PATH` 明确指定包含 journal.sqlite3 的目录。禁止在生产同步库执行 init。升级后核对管理员、待审数量和权限，转交前确认已不需降级至按名称授权的版本。

- `POST /api/applications` 接受昵称和说明。申请提交后只返回一次随机登录码，服务端保存摘要。待审申请不会创建账本。同一来源每小时最多提交 5 次，待审上限 200 条。拒绝后清空昵称和说明，状态在 7 天后随常规清理移除。
- `POST /api/session` 兼容登录码和旧邀请码。仅管理员可用 `GET /api/members` 查看申请与成员，用 `POST /api/members` 审批、改显示昵称、停用或恢复。修改成员时传当前 revision，冲突后刷新名单。
- `applications` 保存申请，`membership` 保存账号来源、显示昵称和启用状态。原始账号名称保持稳定。账号由本站独立维护。请保留服务端密钥，迁移前备份数据库。启用后回退到不识别成员状态的代码会丢失停用保护，须先限制访问。
- [接口实现](daybites/web/registration.py) · [权限与重启测试](tests/test_registration.py)

## 站点模型配置

新站默认不开启模型。管理员可以在[网页设置](../README.md#3-配置我的模型)选择 OpenAI 或 DeepSeek，填写与服务商匹配的模型名称和 API Key。全站共用配置。只有管理员可以更改，普通成员可以在隐私说明里查看当前服务商。

`GET /api/site-model` 返回配置来源、可选服务商、当前模型和语音服务。`PUT` 一次提交服务商、模型和新密钥，`DELETE` 移除已保存的配置。请求目标由后端的[预设地址](daybites/model.py)决定。网页不能指定任意地址，服务端不跟随重定向。运行中的对话轮次继续使用开始时的配置。

### 从服务器配置

以下变量只传给 Python 服务。请通过部署环境的密钥管理功能注入凭据，避免放进前端构建变量、仓库或命令历史。

| 后端变量 | 用途 |
| --- | --- |
| `DAYBITES_PY_PROVIDER` | 明确选择 `openai` 或 `deepseek`，对应 OpenAI 或 DeepSeek 的预设地址 |
| `DAYBITES_PY_MODEL` | 服务商提供的模型标识 |
| `DAYBITES_OPENAI_API_KEY` 或 `DAYBITES_DEEPSEEK_API_KEY` | 只设置所选服务商对应的密钥。更换服务商时不会沿用另一家的密钥 |
| `DAYBITES_PY_LIVE` | 新站先配齐以上三项，再设为 `1` 启用。设为 `0` 强制关闭。不设置时使用网页配置 |

服务器管理期间，网页上的模型设置只读。移除 `DAYBITES_PY_LIVE` 并重启会重新加载原来加密保存的配置。模型名、密钥或显式指定的服务商无效时，识别保持关闭，手动记餐和查库仍可用。

离线回放无需上述变量。只有显式使用 `python -m daybites --live` 或为验收脚本添加 `--provider` 时才会调用真实服务，可能产生费用。两者都要求单独提供上表前三项，缺少服务商会在发送前退出。

用量统计保留输入、输出、缓存命中和未返回用量的请求数。历史用量没有逐次记录模型和单价，无法准确换算费用。旧测试接口和验收脚本保留 `yuan` 字段，值为 `null`，表示费用未知。实际费用以服务商账单为准。

### 升级已有站点

- 已通过网页保存的旧服务商可以继续使用和编辑。切换或清除前请备份原配置。切换后新密钥仅用于新选择的服务商。
- 旧变量 `DAYBITES_PY_KEY` 仅用于 Paratera。旧站保持 `DAYBITES_PY_LIVE=1`、只提供旧密钥且未指定服务商时，继续使用原地址并在启动时提示。要保留该配置，请显式设为 `DAYBITES_PY_PROVIDER=paratera`。切换到其他服务商时请移除旧密钥。新密钥缺少服务商、服务商名称无效或密钥不匹配时，服务不会发起请求。
- 语音转写仅在上述兼容服务上可用。默认由该服务的 GLM 转写。另行配置 `DAYBITES_TENCENT_SECRET_ID` 和 `DAYBITES_TENCENT_SECRET_KEY` 后优先使用腾讯云一句话识别。资源包耗尽时当次及当月后续请求改由 GLM 处理，按北京时间换月或进程重启后再尝试腾讯云。GLM 转写计入本站统计。通用选项的密钥不会用于转写。

### 密钥与备份

- 加密保存的凭据位于 SQLite 的 `site_meta`，同时校验服务商、请求地址、用途及模型名。默认首次保存时生成独立的 32 字节密钥文件 `.lab/.daybites-credential.key`。可在首次保存前通过 `DAYBITES_CREDENTIAL_KEY` 提供 32 个随机字节的标准 Base64 编码。此密钥仅用于本站凭据保护，与登录密钥分开。
- 限制数据库和凭据文件的读取权限，分别备份。两者一起泄露时无法保护 API Key。更换凭据密钥前先清除旧配置。无法解密时智能识别保持关闭，恢复原密钥后重启或重新填写。不要把密钥写入网页构建变量、示例文件或提交记录。
- 单个 API 进程维护当前配置。启用模型前可先运行[离线测试](tests/test_site_model.py)，它使用模拟服务响应检查账号权限、密钥保护、服务切换和两版接口。

## 任务框架与服务端确认

[离线架构图](../docs/refactor/architecture.html) · [上线实现](../docs/refactor/IMPLEMENTATION.md) · [协议 JSON Schema](../contracts/runtime-v1.json)

`agent_core` 定义通用运行协议，`runtime_adapters` 提供内存和 SQLite 两种实现，`reference_app` 用于独立验证。食迹在 `daybites/web/runtime_api.py` 装配 V2，`application` 协调请求、提案和写入，`domain` 处理纯业务规则，`agent` 处理拆分和多轮续接，`infrastructure` 连接模型、账号和数据。旧入口共用同一份账本。

[本地入口](local_v2.py) 加载 [V2 配置](examples/local-v2.json)。[兼容配置](examples/runtime-v2.json)默认将新任务分配给 V1。开发环境的 `create_app` 只有显式传入 `runtime_config` 才装配 V2。在不含站点配置的仓库副本根目录运行 `python -B -X utf8 evals/verify.py` 可检查协议、边界、重启、并发、旧接口和业务验收。`--browsers chromium webkit` 额外测试构建、浏览器与交互图。

## 兼容入口与共用组件

1. [账号模块](daybites/infrastructure/accounts.py) 核验登录码和服务端会话，停用账号会注销已有会话。
2. [recognition.py](daybites/application/recognition.py) 处理文字、照片、草稿与额度。[voice.py](daybites/web/voice.py) 只返回可编辑文字，音频为 16 kHz 单声道 PCM16 WAV，最长 60 秒。可用服务和回退条件见[旧站升级说明](#升级已有站点)。
3. [context.py](daybites/context.py)、[harness.py](daybites/harness.py) 与 [prompts.json](daybites/prompts.json) 分别管理输入、模型执行和提示词。[账本服务](daybites/application/ledger_commands.py) 调用 [领域逻辑](daybites/domain/journal.py) 处理确认后的变更。
4. [media.py](daybites/web/media.py) 和 [exports.py](daybites/infrastructure/exports.py) 按授权管理样本、审核和 JSONL 导出。临时聊天图片单独过期。

## 测试与迁移

- 默认使用离线测试。显式设置 `DAYBITES_PY_OFFICIAL=1` 才会启用餐厅公开菜单查询，该开关与食迹官方站的注册和模型配置无关。
- `tests/golden.json` 和 `tests/legacy-transitions.jsonl` 是从迁移前版本导出的合成基线。使用根目录中的验证命令。更改提示词或协议时先审查差异。
- `rehearse.py` 仅对归并 WAL 的独立备份进行临时匿名演练。
- V1 异步任务使用进程内存。V2 将任务、提案和回执放入 SQLite，执行中的协程仍在单个服务进程内。服务重启将未完成执行标为中断或失败，保留可查结果，不自动重发状态不明的外部调用。

## 第三阶段独立测试库

只在 backend 下运行以下命令。只使用合成输入，禁止对公网开放。服务接受预设的模型输出和模拟用量，没有调用真实模型。

```sh
.venv/bin/python -m uvicorn daybites.lab:create_app --factory --host 127.0.0.1 --port 8198
```

在[本机接口文档](http://127.0.0.1:8198/docs)查看请求结构。SQLite 文件位于 `.lab/daybites-phase3-test.sqlite3`，已从 Git 排除。首次启动建库，后续校验应用标识及版本。服务不读取主项目数据库路径。自动测试为每个用例另建临时库。

| 接口 | 用法 |
| --- | --- |
| POST /accounts、/login、/logout | 新建测试账户时返回一次性展示的随机登录码 code 和会话 token。用 code 重新登录。会话有效期 24 小时，退出立即失效 |
| POST /turns | 提交 requestId、day、windowDay、text 和 responses，另可传 photos、parent。服务端按会话读取账本和记忆。重试使用相同请求，修改草稿用新 requestId 和旧草稿的 id 作为 parent |
| GET /pending | 读取当前账号待确认项目，包括重启后保留的预览 |
| POST /turns/{id}/confirm | 用空对象确认。缺少餐次时传 meal。accept 为单独选择的记忆候选下标，从 0 开始，默认不保存。重复项需显式传 allowDuplicates=true |
| POST /turns/{id}/discard | 放弃待确认项目，已经计量的请求保留 |
| GET /ledger/{day}、/me | 按日期查账，查看个人记忆、授权与累计用量。沿用 daybites/database.py 的峰时公式，缓存计入输入，缺失用量单列 |
| PUT /consent、GET /samples | share 控制样本共享，wording 单独控制原文，默认均关闭。只查看本人样本 |

除注册、登录和健康检查外，请求头传 `Authorization: Bearer <token>`。每次确认在同一事务中验证预览、更新账本和记忆、关联样本并保存回执。重复确认返回原回执，参数不同或账本已变化返回 409。未确认的改账只供预览。用量按成功回放的每次模型响应计量，和确认分开，缺失用量不计入有效请求数。

共享只覆盖授权期内发起并确认的纯文字草稿。勾选原文后保留开始输入及确认前的文字修正。样本按记录 ID 读取当前标签，改账后同步，删除最后一项后移除。撤回原文会清空样本和待确认草稿中的共享原文，撤回共享会删除样本。重新开启不补采旧记录。账号私有的最近 120 轮当日上下文与共享数据分开。照片只用于回放，未归档。单账号状态暂用 JSON 快照，串行事务内只执行离线回放，不适合直接接入耗时模型请求。

## 五分钟跑通一次回放

在仓库根目录执行。使用 Python 3.12，运行时不依赖 Node.js。

```sh
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.lock
python -m daybites < examples/rice.json
python -m pytest -q
```

[示例](examples/rice.json)含一份 120 克米饭草稿和预设的模型响应。用户把份量纠正为 100 克，回放应返回 update。普通熟米饭按每 100 克 150 kcal 计算，蛋白质 2.5–2.9 取 25% 得到 2.6 g。钠为 null。回放检验的是给定响应之后的程序行为，不代表模型已正确理解自然语言。

## 只读回放 HTTP

```sh
python -m uvicorn daybites.api:app --host 127.0.0.1 --port 8197
```

另开终端进入 backend 后运行以下命令。接口说明见[本机 Swagger](http://127.0.0.1:8197/docs)。

```sh
curl -fsS http://127.0.0.1:8197/health
curl -fsS -H 'Content-Type: application/json' --data-binary @examples/rice.json http://127.0.0.1:8197/lab/replay
```

| 接口 | 输入与输出 |
| --- | --- |
| GET /health | 报告离线回放模式、禁止持久写入和联网推理 |
| POST /lab/context | 提交 request 与 snapshot，返回与旧版对比用的上下文。移除示例中的 responses 即可 |
| POST /lab/replay | 额外提交按调用顺序排列的 responses，返回草稿、复核状态和模拟用量。主响应缺失、阶段错误或有未使用的响应时会报错 |

该接口用于本机开发，无登录层。快照完全由调用者提供，不可接入公网或生产用户数据。每次请求独立构建状态，只用单账号合成数据。没有持久化账本，没有写操作。执行时按本轮意图单独限制预览权限。请求日期显式传入，照片采用不含前缀的 Base64 JPEG，最多三张，每张最多 1,500,000 字节。仅检查编码、大小和 JPEG 文件头，不做图片消毒。

## 代码阅读顺序

1. [schema.py](daybites/schema.py) 定义本次输入、草稿、对话轮次和单账号快照。这里只接收算法需要的字段，不能直接传完整数据库行。
2. [context.py](daybites/context.py) 合并历史、解析餐次、计算六项营养、注入记忆。窗口日期与目标日期分开。历史预算按 UTF-16 代码单元计算，保留最近的完整轮次。
3. [prompts.py](daybites/prompts.py) 组合当前 evidence 规则、订单、照片与个人记忆提示。额外加上试验环境的只读限制。
4. [harness.py](daybites/harness.py) 处理文字、照片、模型工具循环和复核。最多 3 轮工具，每轮 8 个调用，之后只能生成答案。单餐共享 48 秒，多餐共享 70 秒，复核最多 18 秒。复核失败返回 check，取消直接向上传播。
5. [tools.py](daybites/tools.py) 提供 6 个查询与换算工具和 1 个预览工具。仅查询本次快照。未提供某日数据时无法区分未载入和没有记录，不能据此推断摄入为零。
6. [model.py](daybites/model.py) 包含可替换的模型接口、离线回放和三家服务商的对话适配器。只读回放 HTTP 服务只装配回放模型。

## 第二阶段回放

在 backend 中运行 `python -m daybites < examples/preview.json`。[改账示例](examples/preview.json)先查加餐，再把第 2 行米饭移到晚餐，保留蛋白粉。结果应为 `action=revise`，`preview.changes` 只有米饭，`foods` 为空。即使模型声称已完成，接口也只返回待确认的预览。

- 当天可按上下文中的原行号预览移动、改重、删除或单项替换。跨日和批量工具须先用 get_records 查来源行，再单独调用 propose_changes。一次最多 20 项，一项不合法就拒绝整批。来源和目标日期的 snapshots 用于将来检测数据变动，只读回放不提供写入，独立测试库另有确认接口。
- search_history 最多回看 31 天，search_food_library 支持别名，calculate_nutrition 只换算有克重的记录。试算记录不参与历史查询。查询历史和换算不授予改账权限。
- [verification.py](daybites/verification.py) 复核分餐覆盖与跳餐，失败时按原顺序请求修复，仍无法拆分则保留草稿。营养补缺只能填空值，保留已知的零和未能估算的 null。
- [portion.py](daybites/portion.py) 核对餐前、骨皮与剩余量。未明确克重时，结合模型目测、用户给出的容器尺寸、常见份量和至少三次明确重量的历史，证据冲突时请用户核对。阈值沿用原版，尚未用真实称重数据校准。
- [memory.py](daybites/memory.py) 按已确认的标签、固定做法和勺重换算。新标签、菜名、勺重和长期习惯仅返回 offers。纯文字标签要求基准、能量和三大营养素有原文证据，图片标签依赖模型转录。部分喝汤时不按喝汤比例折算钠。

每个回放最多 8 条响应。主模型和证据复核可沿用旧格式，其他响应必须指定 stage。按实际调用顺序提供 meal、audit、split、verifyLabel、supplement。当天改账可在 meal 后走 revision 分支。可选步骤缺失时保留未知值或请用户核对。例子中的 index 从 0 开始，改账行号和照片分组序号从 1 开始。

```json
{"stage":"supplement","message":{"content":"{\"foods\":[{\"index\":0,\"sodiumMg\":12}]}"}}
```
