# 第一次参与食迹

你可以从一条说错了又改口的例子开始。报告问题、完善文档、补测试和改代码都欢迎。**不需要官方账号或真实模型密钥。**

[找任务](#选一件事) · [提交问题](#怎样描述一个问题) · [第一次提交代码](#第一次提交代码) · [选择测试](#怎样验证改动) · [安全问题](SECURITY.md)

## 选一件事

| 我想做什么 | 建议从这里开始 |
| --- | --- |
| 我遇到了问题 | [先搜已有问题](https://github.com/iur33/daybites/issues?q=is%3Aissue)，找不到再[提交复现步骤](https://github.com/iur33/daybites/issues/new?template=bug.yml) |
| 我想改文档或第一次写代码 | 从[任务清单](ROADMAP.md#可以从这里开始)选一项，按说明核对文件和验收条件 |
| 我想改善识别或估算 | 提交[对话和估算案例](https://github.com/iur33/daybites/issues/new?template=example.yml)，可以多给一个只改变上下文的反例 |
| 我有新功能的想法 | 对照[路线图](ROADMAP.md)和[架构导读](docs/ARCHITECTURE.md)，用[功能建议](https://github.com/iur33/daybites/issues/new?template=feature.yml)说明想解决的场景 |

Issue 是一条公开的任务或问题记录。清单中的小任务可以直接提交，建议先查一下[正在审核的改动](https://github.com/iur33/daybites/pulls)和相关评论，减少重复劳动。改协议、数据库、第三方服务或大范围界面之前，建议先讨论兼容性和使用场景。

## 怎样描述一个问题

**公开内容一律用虚构数据。** 不要粘贴真实饮食记录、原图、聊天导出、账号、登录码、API Key、请求头、数据库或完整日志。遇到越权、密钥暴露或数据泄漏，按[安全说明](SECURITY.md)私下报告。公开 Issue 也不处理个人注册和找回登录码。

一个可复现的例子可以这样写。

> 自建网页，注明提交版本和浏览器。午餐已有两份米饭，分别为 100 克和 150 克，没有草稿。
>
> 依次发送「午餐米饭应该是 80 克」「今天吃了多少」「后面那份」。
>
> 预期先问哪份。插问后仍能选第二份，预览 150 → 80 克。确认前两份都不变，确认后只有第二份变为 80 克。
>
> 实际表现请填你观察到的第一处偏差，例如第三轮丢失了目标份量。说明是否已经点过确认。

营养问题请注明生熟、单位、可食部分、标签依据和计算过程。外部资料请附原始来源及允许使用的范围。只需要描述场景时，不用安装开发环境。

## 第一次提交代码

1. 在 GitHub 点 **Fork**，把仓库复制到自己的账号。只改文档也可以直接用网页铅笔按钮编辑并预览。
2. 在本机克隆自己的副本，再从主分支新建工作分支。`origin` 是自己的副本，`upstream` 是食迹主仓库。把命令中的 `YOUR_GITHUB_NAME` 换成你的 GitHub 用户名，分支名按改动自取。

```sh
git clone https://github.com/YOUR_GITHUB_NAME/daybites.git
cd daybites
git remote add upstream https://github.com/iur33/daybites.git
git fetch upstream main
git switch -c test/meal-date upstream/main
```

3. 按下方说明安装本次需要的依赖，先跑原有用例。修复问题时先写一条能看见偏差的测试，修复后再跑同一条。一次只处理一个问题。
4. 用 `git status --short` 检查改了哪些文件。提交作者的姓名和邮箱也会随 Git 历史公开，请确认使用了希望公开的身份。下面以日期测试为例，替换成自己的文件名。`git diff --cached` 展示即将提交的完整改动，可用来排除凭据、账本和构建产物。

```sh
git add tests/meal-date.test.ts
git diff --cached
git commit -m "补充跨年补记保留分数份量的测试"
git push -u origin HEAD
```

5. 在 GitHub 选择 **Compare & pull request**，确认目标是 `iur33/daybites` 的 `main`。Pull Request（PR）是请维护者审核并合并这次修改的请求。写明清单中的任务名或相关 Issue、之前和之后的表现、验证结果与未覆盖部分。只有完整解决问题时才用 `Closes #编号`。按评审意见继续提交到同一分支即可。

## 怎样验证改动

下面的验证命令适用于 macOS 和 Linux，都从**仓库根目录**执行。依赖安装需要网络，默认测试使用合成数据和模拟响应，已有兼容环境可以复用。

- **只改文档**可以用 GitHub 的 Preview 查看排版。文档里的命令有变化时，请实际核对相应步骤。
- **只测日期等前端逻辑**可以直接从下方 pnpm 安装步骤开始。
- **后端和完整验证**先用 Python 3.12 建立独立的依赖环境。

```sh
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements-dev.lock
```

网页开发使用 Node.js 24 和 [package.json](package.json) 指定的 pnpm 版本。只做后端可以跳过这一步。`--frozen-lockfile` 让安装严格使用仓库已锁定的版本。

```sh
pnpm install --frozen-lockfile
```

**先试一条离线回放。** 括号让目录切换只对该行生效。回放使用预设响应，把 120 克的米饭草稿改成 100 克。结果应包含 `"action":"update"` 和 `"kcal":150.0`，不会创建真实账号或调用付费模型。

```sh
(cd backend && .venv/bin/python -m daybites < examples/rice.json)
```

| 改动范围 | 最小验证 | 需要核对的行为 |
| --- | --- | --- |
| 文档 | 在 GitHub 预览 Markdown，点开相对链接 | 复制命令时的起始目录、前置条件和预期输出明确 |
| 日期解析 | `node --import tsx --test tests/meal-date.test.ts` | 日期、份量和保留下来的文本都正确 |
| 工具与多轮接续 | `(cd backend && .venv/bin/python -m pytest -q tests/test_routing.py)` | 同一句话有无草稿、只读插问、缺少动词和目标有歧义时都符合预期 |
| 账本与回执 | `(cd backend && .venv/bin/python -m pytest -q tests/test_runtime_web.py)` | 先预览，确认后只写一次，旧版本或并发修改不会覆盖新记录 |
| 界面交互 | `pnpm typecheck`，再用下方浏览器命令验证 | 小屏布局、键盘操作、出错和恢复路径 |
| 可编辑草稿与离线食物库 | `(cd backend && .venv/bin/python -m pytest -q tests/test_catalog.py tests/test_editable_draft.py)` | 保留手动修改、原始依据、重置和未知营养项 |
| 模型配置 | `(cd backend && .venv/bin/python -m pytest -q tests/test_site_model.py)` | 新站默认关闭、旧站兼容、管理员权限和换密钥 |

**和自动检查保持一致。** [GitHub Actions](.github/workflows/verify.yml) 在面向主分支的 PR 和主分支更新时做持续集成（CI），自动验证提交能否通过测试和构建。完整网页测试会调用 Python 账本代码，需要两套依赖。使用没有站点环境文件的干净副本运行[验证脚本](evals/verify.py)。它会检查通用内核与协议、Python 静态规则、后端测试、账本回放、模拟多轮对话、网页测试和类型。第二行另做网页生产构建。

```sh
backend/.venv/bin/python evals/verify.py
DAYBITES_CHAT=1 pnpm exec next build --webpack
```

**浏览器回归另行运行。** 涉及页面交互时，用 Playwright 模拟用户操作。以下命令下载 Chromium，然后在隔离测试站点上构建并重跑检查，包含浏览器用例。需要检查 Safari 相关行为时可把两行的 `chromium` 换成 `webkit`。无需在日常开发中重复安装已具备的浏览器。

```sh
pnpm exec playwright install chromium
backend/.venv/bin/python evals/verify.py --browsers chromium
```

## 提交前再看一眼

- 自动检查失败时，打开 PR 的 **Checks** 查看首个失败步骤。写清本地运行过的命令和未运行的原因，避免只写“测试通过”。
- 把自己当作第一次部署的用户。先用空配置走一遍，再换一家服务商核对界面、隐私说明和请求去向。通用教程和截图避免写死某个站点的地址、型号、配额或单价。已有站点才需要的设置放在升级说明里。
- 修改账本结构时说明旧数据如何读取、迁移失败后怎样恢复。涉及模型、语音或联网服务时写明会发出哪些数据、何时产生费用和如何关闭。
- 修改营养资料前先看[数据来源和许可](NOTICE.md)与[生成说明](docs/NUTRITION.md#数据更新和验证)，保留第三方署名。提交的项目代码按 [MIT 许可证](LICENSE)分发。请勿提交个人数据、训练日志、模型权重或签名材料。
