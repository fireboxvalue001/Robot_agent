# VD10 实验任务编排台

版本：`0.3.0`

## 开发前必读

本项目修改前必须阅读 [AGENTS.md](AGENTS.md)、[项目权威规则](docs/PROJECT_RULES.md)及[流程编排参考与专业知识](knowledge/workflow_reference/README.md)。规则约束C2能力来源、C3界面分工、用户可理解的流程表达和专业知识批准流程；未经确认的资料不得作为正式编排依据。

本项目用于把实验目标或流程文档转成可查看、可编辑的编排草案。可以输入任务调用预设场景，也可以从 Word 等资料生成独立的文档流程。两条路径共用 C2 元操作库，导入文档不会改写预设模板。当前不直接控制 VD10 或机械臂。

**首次使用：** [配置环境](#首次配置) → [启动服务](#启动) → [导入文档](#从文档到编排)。只验证文档匹配时，可使用本地模式，不需要模型密钥、MQTT 或实验设备。

## 实验资料与知识库

| 场景 | 可导入的原件或方案 | 相关说明 |
|---|---|---|
| 油脂抽提 | [实验步骤（实测输入）](docs/油脂抽提文档/油脂抽提实验步骤%281%29.docx) | [实验室方法、设备、异常处理与布局图](docs/油脂抽提文档/)、[模拟流程](docs/SOXHLET_SIMULATION.md) |
| 花椒麻度检测 | [检测方法（实测输入）](docs/花椒麻度检测/花椒麻度检测方法%20%283%29.doc) | [流程说明](docs/花椒麻度检测/花椒麻度检测流程说明.docx)、[流程拆解资料](docs/花椒麻度检测/)、[预设场景](docs/HUAJIAO_MADU.md) |
| 湿式检测 | [最小实物测试方案](docs/湿式检测/湿式检测最小实物测试方案%281%29.docx) | [操作说明](docs/湿式检测/湿式检测最小实物测试方案（操作说明版）.docx)、[场地布局](docs/油脂抽提文档/湿式检测测试场地与工作台布局图.png)、[场景边界](docs/WET_DETECTION.md) |

- [流程参考知识库](knowledge/workflow_reference/README.md)：通用术语、场景规则与待确认问题分开管理。讨论稿、历史版本和待核对清单不是已批准的方法。
- [元操作匹配知识库](knowledge/operation_matching/README.md)：通用动作、仪器、视觉观察和场景专用规则。匹配规则只引用 [C2 能力库](data/meta-operations.json)，不自行创建能力。
- [预设场景注册表](knowledge/planner_scenarios/registry.json)与[配置说明](docs/CONFIGURED_WORKFLOWS.md)：维护已有模板和适用范围。[文档智能体设计资料](docs/文档自动生成方案/)用于设计参考，实际行为以当前实现和测试为准。

## 三智能体对比（实验）

C3标题旁新增独立审查入口：前置能力检查、时序与规则检查、可视化处理。三者在运行时读取权威规则及适用的已批准知识，默认使用全局连接，也可分别选择已登记的模型连接、运行组件消融并保存对比报告，不替换原编排、不执行设备。配置、界面测试与接口说明见[三智能体旁路审查](docs/AGENT_HARNESS.md)。

## 首次配置

项目运行时使用自己的 `.venv`。首次初始化时需要电脑上已有 Python 3.10 或更新版本，Windows 运行：

```powershell
cd D:\ResearchGroupProject\OCR_agent\robot_agent\VD10\vd10_visual_workflow_handoff_v0.3.0
.\setup-asr.bat
```

腾讯云密钥保存在 `backend/.env`，该文件已被 `.gitignore` 排除。新环境可复制 `backend/.env.example` 后填写：

```text
TENCENTCLOUD_SECRET_ID=你的SecretId
TENCENTCLOUD_SECRET_KEY=你的SecretKey
TENCENTCLOUD_APP_ID=你的腾讯云AppId
TENCENT_ASR_ENGINE=16k_zh
TENCENT_ASR_WORD_INFO=1
TENCENT_ASR_VAD_SILENCE_TIME=800
```

默认使用“AI智能编排”，可在“统一API配置”中登记模型，或在同一文件中配置 DeepSeek 密钥：

```text
DEEPSEEK_API_KEY=你的API密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

不使用云端模型时可选择“本地规则编排（离线）”。AI请求失败不会冒充AI成功或自动切换为离线结果；不要提交或分享真实密钥。

MQTT 默认使用上游示例 Broker。需要覆盖连接参数时，在同一个 `backend/.env` 中填写：

```text
MQTT_ENABLED=true
MQTT_HOST=cangqiong.sjtusc.cn
MQTT_PORT=1883
MQTT_KEEPALIVE=60
MQTT_QOS=0
MQTT_UI_AUTHOR=vd10_ui
MQTT_USERNAME=
MQTT_PASSWORD=
MQTT_TLS=false
MQTT_HISTORY_DIR=
```

如果仍在原始项目目录中，也可以迁移已有腾讯云配置：

```powershell
.\migrate-asr-env.ps1
```

该脚本只适用于原始项目目录，只迁移腾讯云 ASR 设置，不复制 DeepSeek 和报告配置，也不会打印密钥。打包给其他人时不要发送该脚本，接收方应手动填写自己的 `backend/.env`。

## 交接打包

发送整个项目目录中的源码和配置模板即可，但不要发送：

- `.venv/`
- `backend/.env`
- `backend/__pycache__/`、`tests/__pycache__/`
- `data/mqtt_history/*.jsonl`
- `data/execution_history/` 等运行数据库与本地档案（确需迁移时另行备份并检查敏感数据）

接收方解压后运行 `setup-asr.bat`，再复制 `backend/.env.example` 为 `backend/.env`，填写自己的腾讯云和 MQTT 配置，最后运行 `start-demo.bat`。

## 启动

双击 `start-demo.bat`，或运行：

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.server:app --host 127.0.0.1 --port 8877
```

浏览器打开：<http://127.0.0.1:8877>

不要再使用 `python -m http.server`，静态服务器无法提供 ASR 接口。

`start-demo.bat` 还启用了仅限直连本机的说明书导入管理入口，并关闭代理头信任；上述手动 uvicorn 命令不会自动启用该免令牌模式。不要把本机免令牌入口通过反向代理或端口转发公开，远程部署应按[说明书导入说明](docs/MANUAL_IMPORT.md)配置管理员令牌及受保护入口。

## 语音输入

第一部分支持浏览器麦克风录音。配置 AppId 后，前端通过同源的 `/api/asr/realtime` WebSocket 将 16kHz 单声道 PCM 音频流发送给后端，由后端代理到腾讯云。点击开始只启动服务，腾讯 VAD 检测到人声后才记录句子开始时间；每次静音断句都会更新文字，并保留逐句、逐词的起止时间。点击停止后才结束整个会话。

未配置 AppId 时自动回退到 `/api/asr/transcribe` 一句话识别，最长录音30秒。两种模式下密钥都只由 Python 后端读取，不会返回浏览器；需要允许浏览器访问麦克风。

## MQTT语义处理

确认输入框文字后点击“发送语义处理”。后端严格按照上游规范发布 `autolab/ui/input`，并订阅 `autolab/semantic/params`。两条消息通过上游规定的 `workflowId` 关联，收到的语义结果保持原始 JSON；其中 `parameters`、缺失字段和澄清问题会同步显示在“预处理结果”区域。

可以直接输入自然语言并点击“生成实验流程”。界面调用同源的 `POST /api/v1/planning/from-text`，后端提取数量、体积、样品处理、目标设备和楼层等字段，并依据当前元操作能力库生成标准 `planner_result`。接口不可用时，界面才使用原有前端规则降级。已有实时 MQTT 预处理结果时仍等待同事 B 返回操作链，不会用本地编排覆盖外部流程。

自然语言编排接口最小请求：

```json
{
  "text": "将桌上的样品分成4份，每份25ml，送到VD10进行检测"
}
```

可选传入以 `wf_` 开头的 `workflowId`。成功响应直接使用现有 `planner_result` 字段和 `operationChain` 契约，并额外携带 `preprocessing` 供界面展示。缺少分装体积、加热温度或静置时长时返回 `status=failed` 和澄清问题；无法匹配能力时不会强制路由到设备。

时间参数支持中文单位“秒、分钟、小时”和常见缩写 `s`、`sec`、`min`、`h`。编排器会根据文字位置区分检测前处理与“检测完成后”的后处理。

当前已接收 `autolab/planner/result` 和 `autolab/physical/validation`。真实MQTT预处理结果不会再触发本地关键词编排：界面等待同事B返回带元操作ID的 `operationChain`，再等待物理校验模块返回逐步结论。详细契约见 `docs/MODULE_INTERFACE_HANDOFF.md`。

发送和接收记录会按日期追加到 `data/mqtt_history/*.jsonl`。服务重启后仍可通过界面的“查看通信历史”读取最近记录，也可以按 `workflowId` 调用只读历史接口查询。

“查看通信历史”会把语义回包整理成可选择的记录。点击“载入并生成流程”后，界面恢复历史 `originalText` 和 `parameters`，再使用当前版本的元操作能力库重新检查并编排；不会重放历史执行步骤。仍需澄清的成功记录可以载入查看，但补充完整并重新进行语义处理前不会生成流程。

## 本地解析结果编排

C1 的“导入解析结果 JSON”读取同事输出的单个 `add_to` 结果，先将指代替换成包含容器编号和体积的明确自然语言，填入输入框，再自动调用 AI 智能编排。适配层可独立调用 `resolve_local_semantic(payload)` 或 `POST /api/v1/intent/from-semantic`，仅输出明确文字，不选择能力或返回操作链。无需 MQTT 公共字段。

目前支持从瓶子1取出10mL液体加入瓶子2。来源和目标来自解析结果，体积优先取结构化 `arguments.volume`，未提供时只从原文唯一明确的 mL 体积补取。缺失、歧义和冲突会返回澄清提示。示例为 `examples/local-semantic-add.sample.json`，交接与调用方式见 `docs/LOCAL_SEMANTIC_ADAPTER.md`。

## AI智能编排与可验证推理链

界面提供“本地规则编排（离线）”和“AI智能编排”两个入口。本地入口合并关键词匹配与确定性场景模板，不调用云端AI；AI模式使用受限场景知识生成候选计划，后端再依据能力库校验元操作ID、参数来源、依赖闭合、目标覆盖、操作顺序和证据引用。导入解析JSON也尊重当前模式，不会自动切换AI。

中间区域的“任务流程说明”用流程图展示任务、仪器操作、循环、判断分支和待补条件，可展开查看事实、能力映射及校验明细。下方仍保留从能力库选取、可拖曳的操作卡片及物理确认卡片。添加、删除或调整卡片顺序后，会自动调用 `POST /api/planner/editor/validate`，检查能力、输入、数据依赖与顺序约束，不需要每次重新调用 AI。界面即时更新当前顺序预览并指出问题；快速连续修改只采用最后一次校验结果，服务失败可重试且不会丢失卡片。

手动编辑的顺序预览不等于完整条件执行图，原有判断、等待、循环与异常分支保留为只读参考。编辑结果及实时校验结果随条件流程档案保存；实时校验通过不授予设备执行权限。更新后需重启后端以加载新增接口。

逻辑检查关注能力是否登记、参数是否完整、来源是否可核验，以及依赖、目标和顺序是否匹配；通过后进入 `PHYSICAL_PENDING`。外部操作链可通过独立物理确认接口更新执行状态，但本地配置化条件流程始终保持 `execution_allowed=false`，不因逻辑通过、填满默认值或收到文字确认而授权设备执行。接口与JSON格式见 `docs/INTELLIGENT_PLANNER.md` 和 `schemas/reasoning-trace.schema.json`。

## 待补参数与草案默认值

已接入配置化编排的流程共用一套待补表单，根据本次任务范围列出缺失参数的名称、单位、用途和填写要求。表单在 C1 的“本次需要补充什么”中展示，默认收起；C3 只保留“待补参数”等状态，不重复展开整份清单。

1. 输入任务并点击“生成实验流程”。例如：`执行一次完整的油脂提取实验`。
2. 展开“本次需要补充什么”，直接填写，或点击“填入编排草案默认值”。
3. 检查、修改数值后，点击“应用已填写项并重新编排”。也可以在“补充任务信息”中用文字补充。

默认值只填入已配置且当前为空的字段，不覆盖已有内容，填入本身不提交。静置流程配置了30秒及常规存放方式。它们是调试编排的示例值，不是标准规定或设备安全推荐值；实际使用前须核对加热条件、剂量、等待时长和设备能力。实测质量、实际对象标识、现场状态确认不自动编造。

通用的是表单、缺项判断、填入及校验机制，不是所有流程天然都有默认值。新增配置流程需定义参数类型、单位、范围，并按需配置 `draft_default` 和 `draft_default_note`。提交的默认值保留 `source=draft_default`。详见[编排草案默认参数](docs/DRAFT_PARAMETER_DEFAULTS.md)。

## 编排与物理确认

已登记、描述完整且适用范围匹配的方法，不再仅因登记状态为 `draft` 而触发独立的“待方法审核”编排关卡；原始状态不会被自动改为已批准。未登记、不兼容、已否决或停用的方法仍不能通过逻辑检查，明确选择仅允许已批准知识时的场景准入限制也仍有效。

- 方法适用性、实验条件及标准核对作为 `usage_prerequisites`，在 C1“流程使用前提与注意事项”中默认折叠展示，不占待补参数名额。
- 设备适用性、通风、反馈、停止接口和后续烘箱准入等作为 `physical_requirements`，在物理可执行确认区域默认折叠展示，保持 `pending`。
- 这些是后续真实设备校验的结构化接口要求，不表示已实现自动现场检测。缺参时仍可查看流程草案，但不代表编排校验通过，更不代表实机可执行。

## 说明书导入与能力扩展

点击 C2“添加元操作”，选择设备并上传有文字层的 PDF，可以生成带页码证据的候选任务，人工核对后审核、发布；支持新增设备、发布编号、单项或批次撤回。当前解析规则面向 VD10，不是任意仪器说明书的通用自动解析，也不对扫描页执行 OCR。

导入能力使用独立扩展库保存，不修改基础能力库。发布不等于加入原自动编排或授权实机执行；新能力不能直接拖入生产流程，VD10条目可显式启用独立草案预览。这里的候选能力审核与实验流程中已取消的独立方法审核关卡不同。配置、权限、数据库持久化及限制见[说明书导入说明](docs/MANUAL_IMPORT.md)。

## 从文档到编排

1. 在 C1 点击 **导入实验文档**。流程名称填 `油脂抽提` 或 `花椒麻度检测`，选择上表中对应的实测输入。要复现示例，请使用原件，不要同时上传拆解稿。
2. 选择 **本地整理 · 不调用模型**，关闭联网检索，点击 **生成流程草案**。系统按实验名和版本保存原件、供人阅读的 Word 和供系统使用的 JSON。
3. 在 **元操作匹配与补充** 查看「待处理」「已匹配」和有提示时的「原文核对」。缺少标准液配方属于方法问题，不代表 C2 缺少一个叫“制备”的动作。只写目标时保留前置条件，不虚构配制过程。
4. 点击 **应用到实验流程编排**。C1 更新任务摘要，C3 按阶段显示流程图和可拖动卡片。卡片标题来自 C2；`P01.02` 表示第一阶段当前的第二张操作卡，拖动后会重排。“文档依据”保留原文步骤号，两者不一定相同。
5. 再次打开同名实验的历史版本，会按当前能力库和规则重新匹配。旧模型建议不等于人工确认。移除可保留归档，永久删除不可撤销；重新应用会重建卡片，请先核对手动编辑。

新克隆的仓库不含他人的历史版本和本地审批记录，首次使用请先导入原件。支持的格式、OCR、权限和保存路径见[实验流程文档说明](docs/WORKFLOW_DOCUMENTS.md)。旧版[委托单识别接口](docs/DOCUMENT_INTENT_INTEGRATION.md)与当前文档编排入口不同。

## 界面结构

- 顶部：总体意图输入、语音转写和任务预处理。
- 左侧：绿色检测仪器、蓝色机器人、红色实验室环境元操作。
- 中间：意图到元操作和物理可执行确认。
- 右侧：执行状态与记录、结构化实验结果。

## 数据与边界

新增“湿式检测清水测试”和“湿式检测独立定量加料”两个配置场景。前者编排开盖、两次移液、人员封盖确认、摇匀、滑台送样和固定点击器操作；后者单独编排称重与送料，不混入T01。共用现有C1待补参数和草案默认值、C3流程图及可拖曳能力卡片。设备和反馈接口待绑定，禁止直接实机执行。操作样例及边界见[湿式检测说明](docs/WET_DETECTION.md)。基础能力库版本为 1.14.0，共 135 项（仪器 57、机器人 73、环境 5，含历史组合）。视觉检测按检测内容复用同一能力；识别到可见迹象不等于已验证设备安全。

2026-12-14补充捣碎罐（配捣棒）、抽水泵、微波炉、触控屏四个器具分组，新增8个单步接口，其他抓取、搬运、开关门及屏幕能力按原标识复用。新增接口均待设备适配，不自动改变现有实验流程；范围、去重及待确认设备信息见[器具能力说明](docs/APPARATUS_CAPABILITIES.md)。

独立新增“模拟油脂抽提（索氏提取器）”，与“实验室皮革油脂抽提”分开选择。“模拟油脂提取”和“模拟油脂抽提”均可自动识别。流程图按称量、加液、装筒、分件装配、回流模拟、拆卸、转移、复称和计算等小步骤逐步呈现，展开后查看具体动作；仍使用能力库可拖曳卡片。模拟任务使用清水与装填小块，不启动真实加热，不把模拟液转移或计算结果当作真实检测。丝杆夹爪不作为流程节点。界面测试及接口边界见[索氏提取器模拟流程](docs/SOXHLET_SIMULATION.md)。

新增“花椒麻度检测（紫外分光光度法）”独立场景，输入“执行一次完整的花椒麻度检测实验”即可识别。根据原始方法核对doc_agent拆解，新增磁力搅拌、紫外检测、定容、过滤收集及质量/浓度换算等13项单步能力。流程图逐步呈现，吸光度0.3～0.7判断采用一次性分支，超范围交人工处理，不自动重试。标准液配方及实测数据、处理空白、定容方法和结果单位保留为明确的待补信息或外部接口。详见[花椒麻度检测说明](docs/HUAJIAO_MADU.md)。

花椒预设场景只在任务表单确认本次取样质量与甲醇加入量。搅拌转速、设备配置及外部反馈由相关模块负责，不作为用户待填参数。

花椒预设主流程图对应 P01～P09，导入文档则按该文档的实际阶段编排，拖曳卡片标注所属文档阶段。类别底色不作为错误提示；待绑定接口参数默认折叠，真正的逻辑错误摘要显示具体步骤和原因。

流程图、待补表单和条件流程编排已改为配置驱动。场景目录为 `knowledge/planner_scenarios/registry.json`；新增“样品定时静置”用于验证数字、文字、选项和是/否参数跨场景复用。选择“AI智能编排”，可在智能规划选项中选择场景，或自动识别已登记场景；多个匹配不自动拼接。新增配置方式及仍需代码实现的边界见 `docs/CONFIGURED_WORKFLOWS.md`。原有VD10、定量移液适配器及MQTT协议保留。

`data/vd10_agent_only_operation_tree.json` 提供 VD10 小操作节点，`data/meta-operations.json` 是界面、任务编排器和交接程序共同使用的唯一能力库。屏幕场景复用已有测试信息准备、结果查询、质量状态检查、机械臂触摸屏操作和屏幕读取，不新增VD10专属硬件动作；此前未交付的临时九项屏幕接口已移除。C3顶部提供可视化流程；下方保留原有可拖曳C2操作卡片及对应物理确认卡片，不将判断和控制节点当作元操作。手动编辑后须重新校验，条件流程卡片不作为线性执行指令。测试与交接见 `docs/VD10_SCREEN.md`。12组机器人组合示例另存 `data/robot-action-templates.json`，不作为元操作。拆解、复用与控制要求见 `docs/ROBOT_ACTION_CAPABILITIES.md`。登记能力不代表硬件已接入。格式约束见 `schemas/meta-operation-library.schema.json`，交接说明见 `docs/META_OPERATION_SPEC.md`、`docs/META_OPERATION_CATALOG.md` 和 `docs/META_OPERATION_HANDOFF.md`。

皮革油脂抽提采用独立条件流程：选择“AI智能编排”，输入皮革二氯甲烷索氏抽提需求，界面显示阶段流程图、恒重循环及缺失参数。场景0.4.0包含3mm剪样、四处独立恒重、索氏抽提器的抽提室分段加液、至少30次加热后完整回流、原加热工位挥发去除及实际装入干样质量计算；不生成蒸馏回收或重复水分校正。支持完整流程和已登记的局部操作，局部任务保留必要安全检查及收尾，不自动扩展成完整实验。方法使用前提与物理确认要求分开保留，两份平行样/六工位设备绑定和真实反馈仍待完成，不执行硬件。使用方式与独立接口见 `docs/LEATHER_EXTRACTION.md`，场景定义在 `knowledge/planner_scenarios/leather_extraction.json`，资源配置在 `data/leather-extraction-resources.json`。原有MQTT协议不变。

`data/spatial-locations.json` 保存多楼层空间位置注册表，格式约束见 `schemas/spatial-location-library.schema.json`。坐标原点位于一楼墙角，统一使用米。用户提供的一楼送检工作台左下角坐标 `(1.025, 2.93, 0)`，长宽高为 `1.75 / 0.75 / 0.763 m`；VD10 位于三楼并由 `0.76 / 0.63 / 0.70 m` 的小桌支撑。

C2已移除空间位置展示及对应渲染代码。配置、只读接口和物理校验中的位置引用仍保留，不删除历史数据或改变上游契约。

楼层高度暂按 `3.6 m`，VD10、小桌和电梯停靠点坐标均为可替换的临时值。空间库还登记了一楼至三楼的电梯运输链路，规划时通过稳定的位置 ID 和运输链路 ID 引用。上述临时数据只用于可视化和任务编排，现场标定完成并将状态改为 `verified` 前，物理执行仍会被阻止。

元操作仍分为绿色检测仪器、蓝色机器人和红色实验室环境三类。机械臂与 AGV 元操作来自 `机器人操作（机械臂部分）.docx`，不保存负责人信息；尚未完成实机验证的能力会显示“草案”或“待实机验证”。

语音只负责转成可编辑文字，不会自动执行设备。配置 `TENCENTCLOUD_APP_ID` 后使用腾讯云实时 ASR：点击开始只启动麦克风和实时识别服务，界面先显示“等待说话”；腾讯 VAD 检测到人声后才产生 `utteranceStartedAt`，静音断句后返回句级和词级时间戳。未配置 AppId 时自动使用原有30秒一句话识别兼容模式。通过语音转写发送 MQTT 时，`ui_input` 会携带可选的 `asrTiming`；原有摘要字段保持不变，实时模式额外携带 `serviceStartedAt`、`streamStartedAt` 和 `sentences`。手动输入或修改过的转写文字不携带该字段。修改已预处理的文字会使旧结果失效，再点击“生成实验流程”会改用当前文字重新进行本地预处理；也可以重新发送 MQTT 语义处理获得上游结果。模拟执行不会生成虚假的 VD10 测量值，真实数据接入前显示为等待回传。

## 统一API配置

页面顶部“统一API配置”集中更换模型地址、API-Key和模型列表，支持JSON快速填入及DeepSeek、OpenAI、千问、Kimi、GLM请求参数类型。可仅保存备用配置，或设为全局默认。默认连接适用于未单独指定模型的新请求，包括AI编排、参数提取、文档识别和两套智能体；不改变原流程界面，语音与MQTT仍独立配置。Key不回显、不进入模型输入或实验记录，正在运行或已排队的任务保持原连接。测试阶段使用服务端普通文件保存，不绑定Windows账号、不需要加密主密钥；文件包含明文Key，不可随代码发送。远程配置仍需管理员口令和HTTPS。操作、迁移、接口与权限说明见 [统一API配置](docs/UNIFIED_API_SETTINGS.md)。

## 测试

检查匹配规则与文档编排（项目根目录，PowerShell）：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m backend.workflow_docs.knowledge
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p "test_workflow_docs.py"
node tests/meta-operation-library-test.js
```

全量回归（离线查看器测试需要先[生成离线报告](docs/offline-eval.md)，这里使用临时文件）：

```powershell
$report = Join-Path $env:TEMP ("vd10-" + [guid]::NewGuid() + ".json")
.\.venv\Scripts\python.exe offline_eval.py --output $report
if ($LASTEXITCODE -ne 0) { throw "生成离线报告失败" }
Get-ChildItem .\tests -Filter '*-test.js' | ForEach-Object {
    if ($_.Name -eq 'offline-eval-view-test.js') { node $_.FullName $report }
    else { node $_.FullName }
    if ($LASTEXITCODE -ne 0) { throw "前端测试失败：$($_.Name)" }
}
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
.\.venv\Scripts\python.exe -m compileall -q backend
```

以上测试不包含真实云端模型、语音服务或硬件端到端验证。Windows受限环境可能阻止临时数据库或本地HTTP测试，应在具备相应本地权限的终端运行。
