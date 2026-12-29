# VD10 实验任务编排台

项目版本：`1.0`。可在页面右上角或 [本机健康检查](http://127.0.0.1:8877/api/health) 核对。

输入实验名称、操作步骤或导入资料，即可生成**可审查的实验流程**。在网页上，可以从流程图定位操作卡，核对步骤依据，修改本次实验参数。命令行 Skill 和网页共用主链路，保存各阶段交接记录、流程 JSON 和静态流程图。

**当前交付终点是编排草案与流程图。** 生成成功、能力匹配或归档完整都不代表设备就绪。文档草案的“模拟执行”保持禁用，主链路不向设备下发指令。

[快速启动](#快速启动) · [网页操作](#网页操作) · [整体架构](#整体架构) · [主链路流程图](#主链路流程图) · [归档与验档](#归档与验档) · [常见问题](#常见问题) · [开发与测试](#开发与测试)

## 快速启动

以下命令在 Windows PowerShell 中运行。准备 Python 3.10 或更新版本、浏览器，以及用于生成静态流程图的 Node.js（建议 22 或更新版本）。首次安装依赖需要访问软件包源。

已有项目或解压包时，直接打开含 `setup-asr.bat` 和 `index.html` 的目录。首次从 Git 下载时执行以下命令。

```powershell
git clone https://github.com/fireboxvalue001/Robot_agent.git
Set-Location Robot_agent
```

在项目根目录安装并启动。`setup-asr.bat` 会创建 `.venv` 并安装[后端依赖](backend/requirements.txt)。后续启动可跳过安装。

```powershell
.\setup-asr.bat
node --version
$env:MQTT_ENABLED = "false"
.\start-demo.bat
```

打开 <http://127.0.0.1:8877>，保持服务窗口运行。按 `Ctrl+C` 停止。启动脚本仅监听本机并启用本地资料访问。直接打开 HTML 文件无法使用后端。

**首次试用时**，在顶部选择“离线编排”，输入 `样品定时静置`，点击“生成实验流程”。检查中间区域的阶段图和操作卡，再查看输入区下方的归档状态。这个示例无需模型密钥、MQTT、麦克风或设备。

MQTT 默认开启。以上环境变量只影响当前 PowerShell 及其子进程。需要长期关闭时，在 `backend/.env` 中设置 `MQTT_ENABLED=false`。网页切换到离线编排不会关闭独立运行的通信服务。

## 网页操作

### 选择编排方式

| 方式 | 设置方法 | 数据与调用 |
|---|---|---|
| AI 编排（默认） | 右上角“统一API配置”中填写地址、模型和密钥，按需“测试连接”，点击“保存并设为默认” | 输入框和文档共用默认模型。相关资料、步骤和候选操作可能发送给该服务，只提交获准使用的内容 |
| 离线编排 | 在输入区或导入窗口选择“离线编排”，两处选择同步 | 使用本地规则、知识和能力库，不调用模型或联网检索 |

“仅保存配置”可登记备用模型。切换默认模型后，后续编排直接使用新配置。AI 模式下如有审查未完成，请查看对应提示。需要离线结果时明确切换模式。详见[统一 API 配置](docs/UNIFIED_API_SETTINGS.md)。

### 从输入框生成

1. 输入完整名称、已登记别名或一段具体步骤。例如 `进行花椒麻度检测`。直接点击“生成实验流程”，也可按 `Ctrl+Enter`。无需先点“发送语义处理”。
2. 若同一名称对应多个已确认版本，选择所需版本后重新生成。核对输入区显示的来源、版本和模式。
3. 在 C3 对照阶段图与操作块。更换任务或模式前，先处理未保存的修改。输入、选项或当前任务已经改变时，页面会阻止迟到的结果覆盖新任务。

### 从文档生成

1. 点击“导入实验文档”，输入流程名称，按顺序选择 1–8 份文件，每份不超过 10 MB。支持 DOCX、DOC、PDF、TXT、Markdown。需要补充范围或要求时填写“补充说明”。
2. 选择编排方式。AI 模式下可按需启用“联网查找专业资料”。点击“生成流程草案”，系统保存新资料版本。此时可以先核对资料，无需立即应用。
3. 在“元操作匹配与补充”中核对原文、匹配结果和待处理项。需要调整阶段顺序时使用“上移”，再检查依赖提示。区分资料依据不足、参数缺失与元操作缺口。
4. 点击“应用到实验流程编排”。系统校验审查时的资料摘要，再按本次顺序和范围生成 C3 草案。若资料已变更，重新打开版本核对，避免套用旧审查结果。

旧版 DOC 解析失败时可另存为 DOCX。PDF 最多 100 页。无文字层的页面需要服务端可用的 Poppler（`pdftoppm`）和 Tesseract（`chi_sim+eng`），也可先自行 OCR。对照原件复核识别出的数值、单位、图片和公式。

### 让名称复用指定文档

需要让输入框和文档入口得到一致的结果时，先固定**同一份资料、版本、顺序与范围**，然后使用相同模式和能力库比较。

- **复用整份**。在文档窗口完成审查后点“确认此版本供输入框复用”。在同一浏览器输入完整流程名即可调用。浏览器只保存复用引用，资料版本仍需在服务端可用。
- **复用一部分**。展开“设置局部复用范围”，命名范围并勾选步骤，包含必要前序和收尾，然后点“确认局部复用”。输入 `流程名称，只完成范围名称`。缺少必要前序时需修正选择。
- **查看或换版**。输入流程名称，点击“查看此实验的历史版本”。打开版本会沿用归档步骤并按当前能力库核对。“重新解析”会从原始附件和当时的补充说明生成新版本。移除与永久删除是不同操作，永久删除不可撤销。

**未指定版本时如何匹配？** 网页先检查本浏览器确认的复用引用。其他文字请求由后端识别完整名称。登记了明确参考方法的场景优先使用该方法，否则查找符合名称的有效上传版本，再使用匹配的登记场景。普通步骤文字走文字资料解析。自动查找不会把之前输入框生成的文字版本当作上传原件。名称有歧义时请写完整名称。

例如，项目内的花椒麻度检测名称映射到 [V017 参考方法](knowledge/planner_scenarios/input_methods/huajiao_v017.json)。若要比较另一版，请先确认该版供输入框复用。不同原文、补充说明、顺序、范围或能力库可能改变阶段和卡片数量。详见[名称解析](backend/workflow_docs/scenario_reference.py)。

### 调整参数和核对操作块

- **黄色下划线**可跳到 C1“本次实验参数”。已有参考值或已应用的可调参数仍可修改，只有缺失的必填项标为待填写。
- **一键填入默认值**仅填有依据的空项，保留手填值。核对后点击“应用实验参数”。填写和应用分两步，目标值不能代替实测值。
- **阶段与卡片**按来源分组。点击图中阶段标题或卡片区的“定位流程图”可双向定位。一个阶段可含多个步骤，一个步骤也可能对应多个操作块。
- **黄色缺口卡**表示尚未覆盖的操作。先检查原文和现有能力，再决定是否补充元操作。仪器、机器人和环境的分类底色只表示类别。设备内部参数、互锁和外部反馈由对应模块负责。
- **手动编辑**会改变当前编排。修改卡片后，先重新核对或应用文档，再进行需要原审查快照的对比。服务端生成时的归档不会随网页编辑更新。

## 整体架构

网页和命令行共用 Python 主链路。网页由 FastAPI 提供页面与接口，命令行直接调用项目内的编排入口。Skill 描述主链路的职责、交接和验档规则，运行器按节点配置执行。实验知识、能力匹配与审查规则由各自模块维护。

```mermaid
flowchart TB
    Web["网页 C1 输入与导入"] --> API["FastAPI 文档路由"]
    API --> Adapter["网页适配器 WebRun"]
    CLI["Skill 命令行 run.py"] --> Core["共用运行器 Journal 与 Stages"]
    Adapter --> Core
    Config["chain.json 节点与依赖"] --> Core
    Core --> Plan["文档解析、名称识别与编排"]
    KB["参考方法、登记场景、匹配知识"] --> Plan
    Lib["C2 已登记元操作"] --> Plan
    Plan --> Review["规则校验与受限审查"]
    Model["统一默认模型，仅 AI 模式"] --> Review
    Review --> Draft["编排草案"]
    Draft --> Editor["网页 C3 阶段图与可编辑操作卡"]
    Draft --> Archive["流程 JSON 与静态 HTML 图"]
    Core --> Logs["日志、交接摘要与归档清单"]
    Editor -.-> History["C4 状态与本地执行档案"]
```

| 层次 | 项目入口 | 职责 |
|---|---|---|
| C1 输入与预处理 | [页面](index.html)、[输入控制](app.js)、[文档窗口](workflow-docs.js) | 维护模式、来源、版本引用、用户输入及当前任务，避免旧请求覆盖新任务 |
| C2 元操作能力库 | [基础能力](data/meta-operations.json)、[说明书扩展](docs/MANUAL_IMPORT.md) | 搜索、查看、拖入或添加已登记能力。说明书候选需审核和发布，发布本身不授予执行权限 |
| C2 第 4 类 · 智能装备 | [独立接口目录](data/smart-equipment.json)、[查阅与移除](docs/META_OPERATION_CATALOG.md) | 可搜索和展开查看输入输出。只读预留，不计入可编排总数，不能拖入流程 |
| C3 任务流程编排 | [草案展示与参数](document-draft.js)、[样式](workflow-docs.css) | 按来源阶段展示流程图、操作卡、参数链接和缺口。保留编辑与校验状态 |
| C4 执行状态与实验结果 | [执行档案](docs/EXECUTION_HISTORY.md)、[离线评测](docs/offline-eval.md) | 查看记录与结构化结果。模拟评测只适用于支持的计划，文档草案不参与预设场景执行对照 |
| 后端服务 | [FastAPI](backend/server.py)、[文档路由](backend/workflow_docs/router.py)、[网页适配器](backend/workflow_docs/web_run.py) | 处理权限、资料版本、来源校验和运行回执。回执与可编辑草案分开传递 |
| 编排与审查 | [编排实现](backend/workflow_docs/compose.py)、[智能体约束](docs/AGENT_HARNESS.md) | 程序提供候选项并验证输出、引用与权限。模型只在已给范围内判断，不自行创建能力 |

C3 的“四智能体对比（实验）”可独立比较分解一致性、能力、时序和流程图审查。对比可能发送实验上下文并产生模型费用。结果供比较，不回写当前流程。日常生成无需打开对比面板。

## 主链路流程图

[Skill](.agents/skills/orchestrate-workflow/SKILL.md) 与网页读取同一份[节点配置](.agents/skills/orchestrate-workflow/chain.json)。图中的两次“接收”代表网页导入后再应用的两次独立运行。命令行直接导入文件时可在一次运行中完成全部阶段。

```mermaid
flowchart TD
    A["网页导入或重新解析"] --> B["receive 接收资料"]
    B --> C["prepare 解析并保存资料版本"]
    C --> D["prepared 关闭本次导入记录"]
    D --> E["网页审查、调整顺序、选择范围"]
    E --> F["点击应用，发起新运行"]
    H["网页输入框或历史版本复用"] --> I["receive 记录来源与模式"]
    F --> I
    J["命令行文字、文件或版本"] --> I
    I --> K["prepare 准备文字或版本依据"]
    K --> L["compose 沿用当前模式与既有规则"]
    L --> M["workflow.json 编排草案"]
    M --> N["diagram 复用项目绘图逻辑"]
    N --> O["diagram.html 静态流程图"]
    M --> P["deliver 核对图与流程摘要、阶段引用"]
    O --> P
    P --> Q["completed 生成交付摘要并关闭归档"]
```

每次交接都记录上游产物摘要，下游读取时重新校验。失败时保留已写入的记录和产物，检查最后阶段。**网页归档出错时仍可保留有效草案**，页面会显示“运行归档未完成”。归档异常不会导致再次上传或再次请求模型。

网页请求均以 `/api/workflow-documents/` 为前缀。

| 请求 | 用途 |
|---|---|
| `POST generate`、`POST reparse` | 新建资料版本、用原附件重新解析 |
| `POST review` | 按当前顺序检查文档及匹配结果 |
| `POST from-text` | 识别名称或解析文字任务 |
| `POST compose` | 对指定版本、顺序与可选范围进行编排，包括已确认的名称复用 |
| `GET versions`、`GET file` | 查看历史版本、读取对应资料产物 |

上述生成、重新解析和编排请求通过 `X-Workflow-Run`、`X-Workflow-State` 返回运行编号与归档状态。审查与查询不会生成一套新的交付文件。网页和静态图共用 [DocumentDraft.graph](document-draft.js)，静态图仅供阅读，参数跳转与卡片编辑请在网页操作。

## 归档与验档

**资料版本号**定位一份来源，**运行编号**定位一次处理。同一版本可以多次应用。网页状态末尾显示编号后八位，悬停可查看完整编号。归档中的 `completed` 表示生成和校验完成，无法据此判断浏览器是否应用了草案或是否执行过实验。

| 记录 | 默认位置 | 用途 |
|---|---|---|
| 文档版本 | `data/execution_history/workflow_documents/` | 按名称、版本保存用户输入和智能体输出。可用 `WORKFLOW_DOCUMENTS_DIR` 指定目录 |
| 编排运行 | `data/execution_history/workflow_runs/<运行编号>/` | 核对主链路、交接、草案和静态图。网页使用 `MANUAL_IMPORT_DB` 所在目录下的 `workflow_runs`，命令行使用项目下的默认运行目录 |
| 本地执行档案 | C4“本地执行档案” | 查看执行与编辑历史，独立于文档版本及编排运行记录 |

网页导入和重新解析的 `prepared` 记录包含 `intake.json`、`source.json` 和日志。直接应用时，可按新运行 `intake.json` 中的 `prepared_run` 追溯导入。若没有关联编号，按资料名称、版本与摘要核对。删除资料版本不会自动清除独立的运行档案。

| 运行文件 | 排查时看什么 |
|---|---|
| `chain.json` | 当次实际使用的节点顺序和输入依赖 |
| `intake.json`、`source.json` | 来源类型、输入摘要或版本依据、适用的顺序与范围 |
| `events.jsonl` | 按序查看接收、完成、转交、失败和关闭事件 |
| `workflow.json`、`diagram.html` | 生成时的流程数据和可在本机打开的静态图。流程导出不含可重新提交的审查签名 |
| `delivery.json` | 检查结论、缺口、待填参数与交付文件摘要 |
| `manifest.json` | 归档状态、最后阶段、文件大小和 SHA-256 摘要 |

### 命令行生成与复核

在项目根目录执行。以下三种输入按需选一条。`--mode` 省略时使用 AI，离线需显式传 `offline`。文件导入会新建版本，已有版本可直接引用。把最后一条中的名称和版本换成本机实际值。

```powershell
$python = ".\.venv\Scripts\python.exe"
$skill = ".\.agents\skills\orchestrate-workflow\scripts"

& $python -X utf8 "$skill\run.py" --mode offline --text "样品定时静置"
& $python -X utf8 "$skill\run.py" --mode offline --name "油脂抽提" --document "docs\油脂抽提文档\油脂抽提实验步骤(1).docx"
& $python -X utf8 "$skill\run.py" --mode offline --name "油脂抽提" --version V001
```

多文件可重复使用 `--document`，补充说明用 `--note`。从 UTF-8 标准输入读取文字用 `--text -`。核查已有档案时直接运行以下命令，不会重新编排或调用模型。

```powershell
$run = Read-Host "粘贴完整运行目录路径"
.\.venv\Scripts\python.exe -X utf8 .agents/skills/orchestrate-workflow/scripts/verify.py "$run"
```

验档可以检查记录和文件的一致性，不能证明实验方法正确。遇到 `failed`、缺失关闭记录或摘要不符时，先查 `events.jsonl` 和已保留文件，避免重复导入。不要手工补写成功状态。

## 可选功能与配置

| 需求 | 如何使用 |
|---|---|
| 语音转文字 | 配置腾讯云 `TENCENTCLOUD_SECRET_ID`、`TENCENTCLOUD_SECRET_KEY` 和实时识别所需的 `TENCENTCLOUD_APP_ID`。点击“开始语音输入”，允许使用麦克风，核对转写文字后生成 |
| 导入解析结果 JSON | 选择[单条语义结果示例](examples/local-semantic-add.sample.json)。解析成功后按当前模式生成，存在歧义时先补充信息。此入口接收语义结果，不接收归档的 `workflow.json`。见[适配接口](docs/LOCAL_SEMANTIC_ADAPTER.md) |
| MQTT 语义处理 | 按[通信说明](docs/MQTT_INTEGRATION.md)设置连接，确认文字后点击“发送语义处理”，在“查看通信历史”核对消息。常规编排可独立使用 |
| 说明书与能力扩展 | 从 C2“添加元操作”导入说明书、核对候选与证据。见[说明书管理](docs/MANUAL_IMPORT.md)和[元操作目录](docs/META_OPERATION_CATALOG.md) |
| 服务端部署 | 本地启动脚本仅适用于本机。远程资料管理需配置 `MANUAL_IMPORT_ADMIN_TOKEN` 并使用受信任的 HTTPS。见[部署说明](deploy/README.md)和[运维手册](docs/SERVER_OPERATIONS_RUNBOOK.md) |

环境变量名见 [backend/.env.example](backend/.env.example)。只在本机 `backend/.env` 配置所需服务，改动后重启。模型连接也可通过网页统一管理。请勿提交密钥、运行数据库或用户材料。远程管理员共享资料，不能假设不同用户的文档相互隔离。

## 实验资料与知识库

示例文件用于检查导入与编排。新克隆的项目包含登记场景和仓库参考资料，不包含其他用户的历史版本、浏览器复用选择或本地审批记录。

| 示例 | 可导入资料 | 相关说明 |
|---|---|---|
| 油脂抽提 | [实验步骤](docs/油脂抽提文档/油脂抽提实验步骤%281%29.docx) | [实验室流程](docs/LEATHER_EXTRACTION.md)与[模拟流程](docs/SOXHLET_SIMULATION.md)各自使用独立配置 |
| 花椒麻度检测 | [检测方法](docs/花椒麻度检测/花椒麻度检测方法%20%283%29.doc)、[流程说明](docs/花椒麻度检测/花椒麻度检测流程说明.docx) | [资料目录](docs/花椒麻度检测/) |
| 湿式检测 | [最小实物测试方案](docs/湿式检测/湿式检测最小实物测试方案%281%29.docx) | [操作说明](docs/湿式检测/湿式检测最小实物测试方案（操作说明版）.docx)、[场景边界](docs/WET_DETECTION.md) |

- [场景登记表](knowledge/planner_scenarios/registry.json)记录启用状态、名称、别名和配置路径。新增场景从[配置说明](docs/CONFIGURED_WORKFLOWS.md)开始。
- [流程参考知识库](knowledge/workflow_reference/README.md)区分已批准的通用知识、专用条目和待确认问题。待确认内容不能直接作为正式依据。
- [元操作匹配知识库](knowledge/operation_matching/README.md)负责把需求对应到已有能力。设备说明和模块接口见[模块交接文档](docs/MODULE_INTERFACE_HANDOFF.md)。

## 常见问题

| 现象 | 先检查 |
|---|---|
| 页面打不开或启动提示端口占用 | 访问本机健康检查，确认 8877 端口上的服务。首次运行或依赖更新后重新执行 `setup-asr.bat` |
| 提示缺少默认模型 | 在“统一API配置”保存默认连接，或切换到离线编排。语音与 MQTT 的凭据单独配置 |
| 文档操作提示 403 | 本机使用 `start-demo.bat` 启动并访问 `127.0.0.1:8877`。远程访问检查管理员令牌和部署配置 |
| 同名实验的图或卡片不同 | 核对来源、版本、选中范围、顺序、编排方式和能力库。指定版本时优先使用“确认此版本供输入框复用” |
| 点击生成没有新运行编号 | 同一文档草案的输入和选项未变时，页面会应用当前参数。需要重新生成时先保留修改，再清空流程或重新应用文档 |
| 显示“运行归档未完成” | 保留当前草案。检查服务进程能否找到 `node`、运行目录能否写入、部署包是否包含节点配置及绘图脚本。用编号核对失败阶段 |
| 想从历史恢复设备执行 | 资料版本可重用，执行档案只供查看。当前主链路没有实机执行授权 |

## 开发与测试

修改前先读 [AGENTS.md](AGENTS.md)、[项目规则](docs/PROJECT_RULES.md)、[知识索引](knowledge/workflow_reference/README.md)与[设计和变更 SOP](docs/CHANGE_SOP.md)。按影响范围复测，登记改动与证据。收到用户明确验收后，按原编号追加决定。

扩展主链路时，在 [chain.json](.agents/skills/orchestrate-workflow/chain.json) 声明节点、依赖和唯一产物，在[共用运行器](backend/workflow_chain.py)注册受信任的处理函数。检查网页导入暂停点、失败停止和旧档兼容性。具体方法维护在知识库和对应模块，Skill 不写实验专用分支。

### 快速检查

```powershell
.\.venv\Scripts\python.exe -X utf8 -m backend.workflow_docs.knowledge
.\.venv\Scripts\python.exe -X utf8 -m unittest tests.test_workflow_skill tests.test_workflow_docs
```

### 全量回归

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p "test_*.py"
if ($LASTEXITCODE -ne 0) { throw "后端测试失败" }
$report = Join-Path $env:TEMP ("vd10-" + [guid]::NewGuid() + ".json")
.\.venv\Scripts\python.exe -X utf8 offline_eval.py --output $report
if ($LASTEXITCODE -ne 0) { throw "生成离线报告失败" }
Get-ChildItem .\tests -Filter '*-test.js' | ForEach-Object {
    if ($_.Name -eq 'offline-eval-view-test.js') { node $_.FullName $report }
    else { node $_.FullName }
    if ($LASTEXITCODE -ne 0) { throw "前端测试失败：$($_.Name)" }
}
git diff --check
```

浏览器回归另需可加载的 Playwright 和 Chrome。若不在默认路径，用 `PLAYWRIGHT_MODULE_PATH` 指定 Playwright 模块路径、`CHROME_PATH` 指定浏览器可执行文件。运行 `node tests/workflow-docs-browser.cjs`，检查两种来源、两种模式、名称复用、阶段分组、参数跳转和归档。测试使用模拟模型，不验证真实云服务、语音或硬件。

交接源码时保留 `.agents/skills/orchestrate-workflow/`、静态资源、后端、知识库和配置模板。排除 `.venv/`、`backend/.env`、缓存、`data/mqtt_history/`、`data/execution_history/` 以及自定义路径下的密钥和运行档案。部署打包入口见 [package-source.ps1](deploy/package-source.ps1)。
