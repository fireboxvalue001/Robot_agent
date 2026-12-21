# 元操作匹配知识库

## 文档操作补充

用户确认补充清洗后沥干、登记编号和核对编号三个单步接口。登记编号不包含贴标。冷却水泄漏、装置泄漏、堵塞迹象、滤纸筒漂浮、异常暴沸与瓶内液量均复用 C2 视觉检测。仅记录可见现象，不推断管路畅通、精确体积或残留量。文档历史中的模型建议不是人工确认，本轮匹配以当前 C2 和匹配规则为准。

只供文档审查选取 C2 元操作，不登记能力、批准方法、生成实测值或控制设备。项目约束见 ../../docs/PROJECT_RULES.md。

## 两类知识

- general/instruments/：通用仪器。balance 天平、water_bath 水浴、drying_oven 烘箱、magnetic_stirrer 磁力搅拌、uv_spectrophotometer 紫外分光、condenser 冷凝水、volumetric_station 定容。以文档动词和具体对象、仪器为依据，不绑定某个实验。
- general/：跨仪器规则。semantics 规范操作表达；perception 观察与反馈；compositions 组合；reuse 候选复用；responsibilities 记录、说明与控制；exclusions 否定与方向排除。记录要求只标明数据管理职责，不表示已保存数据。
- scenarios/：专用经验。huajiao 为花椒麻度检测，extraction_lab 为实验室油脂抽提。extraction_sim、wet_detection、vd10 独立预留。流程名称须精确命中文件的 names，未命中只用通用规则。不会从名字相似的实验借用专用内容。

## 匹配流程

先识别动作、状态和职责，再对照当前场景、仪器和通用候选。专用规则按文件顺序匹配 verbs 和 pattern，operations 为有序 C2 标识，purpose 区分对象和目的，不绑定物理设备。通用仪器的单项结果还可触发组合。组合不完整时不能用残缺调用冒充完成。模型仅在程序提供的剩余候选内选择。最终以实时库为准，接口已登记不等于设备就绪。

例如，花椒的初滤液与后续滤液共用收集能力，但接收目的不同。清澈度、混合外观、加样是否停止和封闭部件是否就位共用视觉检测（robot.meta.inspect_sample_appearance），各次调用以 inspection_item 区分检测内容，仍须视觉结果。审查响应 mapping 中的 rule_ids、knowledge_sources、knowledge_sha256 用于核对规则、来源与版本。

## 维护

1. 新经验先在 pending/ 按说明登记。一次复用、审批新增 C2 或模型推荐都不构成推广批准。
2. 明确批准后，由维护者将规则归入对应文件，更新 version、source 和 approval。使用文件名加稳定后缀作为唯一规则编号，不复用旧编号。pattern 为维护者审核的 Python 正则，禁止直接导入网页、文档或模型提供的表达式。
3. 运行 python -m backend.workflow_docs.knowledge 校验，再运行 python -m unittest discover -s tests -p test_operation_knowledge.py。规则随服务启动加载，修改后重启。无效的正式规则会阻止加载；待确认区不参与加载。
