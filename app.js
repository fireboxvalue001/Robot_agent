"use strict";

const DATA_PATH = "data/vd10_agent_only_operation_tree.json";
const META_OPERATION_PATH = "data/meta-operations.json";
const SPATIAL_LOCATION_PATH = "data/spatial-locations.json";
const DEFAULT_CHECKIN_LOCATION = "lab.location.sample_checkin_station";
const DEFAULT_VD10_LOCATION = "lab.location.vd10_station";
const VISUAL_INSPECTION_ID = "robot.meta.inspect_sample_appearance";
const FOUNDATION_OPERATION_IDS = new Set([
  "robot.meta.heat_sample",
  "robot.meta.mix_sample",
  "robot.meta.hold_sample",
  "robot.meta.transfer_object"
]);

const CATEGORY_INFO = {
  instrument: { title: "检测仪器元操作", className: "instrument" },
  robot: { title: "机器人元操作", className: "robot" },
  lab: { title: "实验室环境元操作", className: "lab" }
};

const RESERVED_ATOMS = {
  "vd10.test.start": "开始蒸馏测试（受限接口）",
  "vd10.report.export": "导出测试报告（受限接口）",
  "vd10.calibration": "执行仪器校准（受限接口）"
};

let sourceTree = null;
let atomicIndex = new Map();
let metaOperations = [];
let metaIndex = new Map();
let instrumentDefinitions = [];
let metaOperationLibraryInfo = null;
let spatialLocationLibrary = null;
let spatialLocations = [];
let spatialIndex = new Map();
let workflow = [];
let taskId = createId("task");
let lastAnalysis = null;
let latestSemanticMessage = null;
let latestLocalSemanticPayload = null;
let latestPlannerMessage = null;
let latestPhysicalValidation = null;
let latestReasoningTrace = null;
let latestConditionalWorkflow = null;
function isDocumentPlan() {
  return latestConditionalWorkflow?.source_type === "workflow_document" &&
    typeof DocumentDraft !== "undefined" && DocumentDraft.owns(latestConditionalWorkflow);
}
let latestConditionalInputText = null;
let conditionalEditorDirty = false;
let editorFeedback = null;
let editorRevision = 0;
let editorController = null;
let activeExternalPlanId = null;
let latestSemanticSource = { type: "live" };
let latestInputSource = "text";
let semanticResultStale = false;
let localPlanningInProgress = false;
let executionRecords = [];
let executionRun = {
  status: "not_started",
  started_at: null,
  finished_at: null
};

const $ = (id) => document.getElementById(id);

function createId(prefix) {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

// This optional catalogue stays outside metaOperations, metaIndex and editor drag events.
let smartEquipment = [];
async function loadSmartEquipment() {
  const response = await fetch("/api/v1/capabilities/smart-equipment", {cache:"no-store", signal:AbortSignal.timeout(3000)});
  if (!response.ok) throw new Error("智能装备接口目录暂不可用");
  const catalog = await response.json();
  if (catalog.planning_allowed !== false || catalog.execution_allowed !== false ||
      !Array.isArray(catalog.devices)) throw new Error("智能装备目录格式无效");
  smartEquipment = catalog.devices;
}

let baseManualCatalog = null;
async function reloadManualCatalog() {
  const response = await fetch("/api/v1/manual-capabilities/published", { cache: "no-store" });
  if (!response.ok) throw new Error("无法读取扩展能力库。");
  const { meta_operations: published, instruments = [] } = await response.json();
  const baseIds = new Set(baseManualCatalog.meta_operations.map(operation => operation.id));
  const baseInstruments = baseManualCatalog.instruments || [];
  const instrumentIds = new Set(baseInstruments.map(instrument => instrument.id));
  loadMetaOperationLibrary({ ...baseManualCatalog,
    instruments: [...baseInstruments, ...instruments.filter(instrument => !instrumentIds.has(instrument.id))
      .map(instrument => ({ ...instrument, manual_device: true }))],
    meta_operations: [
    ...baseManualCatalog.meta_operations, ...published.filter(operation => !baseIds.has(operation.id))
  ] });
  renderLibrary();
}

async function initialize() {
  bindStaticEvents();
  try {
    const [treeResponse, metaResponse, spatialResponse] = await Promise.all([
      fetch(DATA_PATH),
      fetch(META_OPERATION_PATH, { cache: "no-store" }),
      fetch(SPATIAL_LOCATION_PATH)
    ]);
    if (!treeResponse.ok) throw new Error(`能力树读取失败：HTTP ${treeResponse.status}`);
    if (!metaResponse.ok) throw new Error(`元操作库读取失败：HTTP ${metaResponse.status}`);
    if (!spatialResponse.ok) throw new Error(`空间位置库读取失败：HTTP ${spatialResponse.status}`);
    sourceTree = await treeResponse.json();
    const metaOperationLibrary = await metaResponse.json();
    baseManualCatalog = metaOperationLibrary;
    const spatialLocationLibrary = await spatialResponse.json();
    buildAtomicIndex();
    loadMetaOperationLibrary(metaOperationLibrary);
    loadSpatialLocationLibrary(spatialLocationLibrary);
    await Promise.all([
      reloadManualCatalog().catch(() => { /* Keep the built-in catalog available. */ }),
      loadSmartEquipment().catch(() => { smartEquipment = null; })
    ]);
    renderLibrary();
    renderAll();
  } catch (error) {
    $("operation-library").innerHTML =
      `<div class="empty">能力树读取失败，请通过本目录的启动脚本打开。<br>${escapeHtml(error.message)}</div>`;
  }
}

function loadSpatialLocationLibrary(library) {
  spatialLocationLibrary = library;
  spatialLocations = library.locations || [];
  spatialIndex = new Map(spatialLocations.map((location) => [location.id, location]));
}


function loadMetaOperationLibrary(library) {
  metaOperationLibraryInfo = {
    id: library.library_id,
    version: library.schema_version
  };
  instrumentDefinitions = library.instruments || [];
  metaOperations = (library.meta_operations || []).map((operation) => ({
    meta_operation_id: operation.id,
    version: operation.version,
    name: operation.name,
    category: operation.category,
    instrument_id: operation.instrument_id || null,
    manual_import: operation.extensions?.manual_import || null,
    related_instrument_ids: operation.extensions?.related_instrument_ids || [],
    description: operation.description,
    status: operation.status,
    inputs: operation.inputs || {},
    outputs: operation.outputs || {},
    precondition_refs: operation.precondition_refs || [],
    input_hint: operation.input_hint || summarizeSchema(operation.inputs),
    output_hint: operation.output_hint || summarizeSchema(operation.outputs),
    execution_policy: operation.execution_policy,
    is_legacy_composite: (operation.operation_tree?.children || []).length > 1,
    internal_operations: (operation.operation_tree?.children || []).map((node) => ({
      capability_id: node.node_ref,
      name: node.name,
      execution_policy: node.execution_policy,
      source_type: node.source_type
    })),
    physical_requirements: operation.physical_requirements || [],
    aliases: operation.extensions?.aliases || [],
    supported_objects: operation.extensions?.supported_objects || [],
    control_requirements: operation.extensions?.control_requirements || [],
    capability_boundary: operation.capability_boundary || {},
    source: operation.source || {}
  }));
  metaIndex = new Map(metaOperations.map((operation) => [operation.meta_operation_id, operation]));
  $("operation-count").textContent = `${metaOperations.length} 项`;
}

function summarizeSchema(schema) {
  return Object.keys(schema?.properties || {}).join("、") || "无额外参数";
}

function buildAtomicIndex() {
  (sourceTree.capability_tree || []).forEach((category) => {
    (category.capabilities || []).forEach((capability) => {
      atomicIndex.set(capability.capability_id, capability);
    });
  });
  Object.entries(RESERVED_ATOMS).forEach(([id, name]) => {
    atomicIndex.set(id, {
      capability_id: id,
      name,
      execution_policy: "interface_only",
      risk_level: "restricted"
    });
  });
}

function atom(id, fallbackName) {
  const source = atomicIndex.get(id);
  return {
    capability_id: id,
    name: source?.name || fallbackName || id,
    execution_policy: source?.execution_policy || "demo_only",
    risk_level: source?.risk_level || "unknown"
  };
}

function buildLegacyMetaOperationLibrary() {
  metaOperations = [
    {
      meta_operation_id: "vd10.meta.sample_test",
      name: "VD10 样品检测",
      category: "instrument",
      description: "完成一次 VD10 样品检测所需的完整仪器操作。",
      input_hint: "待检测样品、样品编号、操作员",
      output_hint: "VD10 检测任务与检测结果",
      execution_policy: "requires_physical_confirmation",
      internal_operations: [
        atom("vd10.menu.enter_test"),
        atom("vd10.test.fill_sample_id"),
        atom("vd10.test.select_operator"),
        atom("vd10.test.read_form_state"),
        atom("vd10.test.start")
      ],
      physical_requirements: ["样品已放置到仪器", "仪器处于可检测状态", "开始测试需下游确认"]
    },
    {
      meta_operation_id: "vd10.meta.query_test_results",
      name: "VD10 检测结果查询",
      category: "instrument",
      description: "进入结果数据库，检索并打开目标检测结果。",
      input_hint: "检索条件或样品编号",
      output_hint: "结构化检测结果",
      execution_policy: "agent_allowed_with_precheck",
      internal_operations: [
        atom("vd10.menu.enter_database"),
        atom("vd10.database.search"),
        atom("vd10.database.open_result"),
        atom("vd10.database.switch_result_view")
      ],
      physical_requirements: []
    },
    {
      meta_operation_id: "vd10.meta.inspect_quality_status",
      name: "VD10 质量状态检查",
      category: "instrument",
      description: "进入质量状态页面并读取当前质量控制状态。",
      input_hint: "VD10 当前页面与运行状态",
      output_hint: "质量状态信息",
      execution_policy: "agent_allowed_with_precheck",
      internal_operations: [
        atom("vd10.menu.enter_quality"),
        atom("vd10.quality.open_status"),
        atom("vd10.quality.read_status")
      ],
      physical_requirements: []
    },
    {
      meta_operation_id: "vd10.meta.safe_exit",
      name: "VD10 安全退出",
      category: "instrument",
      description: "确认测试未运行后安全退出 VD10 应用。",
      input_hint: "测试运行状态",
      output_hint: "VD10 应用已退出",
      execution_policy: "agent_allowed_with_precheck",
      internal_operations: [atom("vd10.app.exit")],
      physical_requirements: []
    },
    {
      meta_operation_id: "robot.meta.split_and_deliver",
      name: "样品分装并送样",
      category: "robot",
      description: "识别样品，按要求分装并搬运到一个或多个仪器位置。",
      input_hint: "样品位置、分装数量、单份体积、目标仪器",
      output_hint: "样品按要求放置到目标仪器",
      execution_policy: "requires_physical_confirmation",
      internal_operations: [
        atom("robot.atom.identify_sample", "识别并定位样品"),
        atom("robot.atom.pick_sample", "抓取样品"),
        atom("robot.atom.split_sample", "按体积分装样品"),
        atom("robot.atom.transfer_sample", "规划路径并搬运样品"),
        atom("robot.atom.place_sample", "将样品放置到仪器工位")
      ],
      physical_requirements: ["确认样品容器和夹具", "确认分装位置", "确认目标仪器工位与运动路径"]
    },
    {
      meta_operation_id: "robot.meta.prepare_sample_batch",
      name: "样品定量分装",
      category: "robot",
      description: "识别样品并按照指定数量和体积完成批量分装。",
      input_hint: "样品位置、分装数量、单份体积",
      output_hint: "多个已定量分装的样品",
      execution_policy: "requires_physical_confirmation",
      internal_operations: [
        atom("robot.atom.identify_sample", "识别并定位样品"),
        atom("robot.atom.pick_sample", "抓取样品"),
        atom("robot.atom.split_sample", "按体积分装样品"),
        atom("robot.atom.place_containers", "将分装样品放入周转容器")
      ],
      physical_requirements: ["确认样品容器和夹具", "确认分装位置与周转容器"]
    },
    {
      meta_operation_id: "robot.meta.transfer_sample",
      name: "样品批量搬运",
      category: "robot",
      description: "将指定样品从起始位置搬运到目标位置。",
      input_hint: "一组样品、起始位置、目标仪器位置",
      output_hint: "各样品到达对应仪器工位",
      execution_policy: "requires_physical_confirmation",
      internal_operations: [
        atom("robot.atom.locate_sample", "定位样品"),
        atom("robot.atom.pick_sample", "抓取样品"),
        atom("robot.atom.move_to_target", "移动到目标位置"),
        atom("robot.atom.place_sample", "放置样品")
      ],
      physical_requirements: ["确认抓取姿态", "确认目标位置和运动路径"]
    },
    {
      meta_operation_id: "robot.meta.shake_sample",
      name: "样品震荡处理",
      category: "robot",
      description: "按照实验要求完成样品震荡和复位。",
      input_hint: "样品、震荡强度、持续时间",
      output_hint: "完成震荡处理的样品",
      execution_policy: "requires_physical_confirmation",
      internal_operations: [
        atom("robot.atom.load_shaker", "将样品放入震荡装置"),
        atom("robot.atom.set_shaking", "设置震荡参数"),
        atom("robot.atom.unload_shaker", "取出并复位样品")
      ],
      physical_requirements: ["确认样品固定状态", "确认震荡装置可用"]
    },
    {
      meta_operation_id: "lab.meta.cross_zone_transport",
      name: "实验室跨区域转运",
      category: "lab",
      description: "完成门禁联动和实验室区域之间的样品转运。",
      input_hint: "起始区域、目标区域、门禁权限",
      output_hint: "样品或机器人到达目标区域",
      execution_policy: "requires_environment_confirmation",
      internal_operations: [
        atom("lab.atom.request_access", "请求门禁权限"),
        atom("lab.atom.open_door", "打开门禁"),
        atom("lab.atom.move_between_zones", "跨区域移动"),
        atom("lab.atom.close_door", "关闭门禁")
      ],
      physical_requirements: ["确认门禁状态", "确认通道可用", "确认区域权限"]
    }
  ];
  metaIndex = new Map(metaOperations.map((operation) => [operation.meta_operation_id, operation]));
  $("operation-count").textContent = `${metaOperations.length} 项`;
}

function bindStaticEvents() {
  $("reasoning-trace")?.addEventListener("click", event => {
    if (!event.target.closest?.("[data-retry-editor-validation]")) return;
    invalidateReasoningTrace("重新检查当前手工编辑草案。");
    renderAll();
  });
  window.autolabLocalSemantic = { plan: generateLocalSemanticPlan };
  $("local-semantic-upload").addEventListener("click", () => $("local-semantic-file").click());
  $("local-semantic-file").addEventListener("change", async () => {
    const input = $("local-semantic-file");
    const file = input.files?.[0];
    if (!file) return;
    try {
      if (file.size > 1024 * 1024) throw new Error("解析结果文件不能超过1MB");
      await generateLocalSemanticPlan(JSON.parse((await file.text()).replace(/^\uFEFF/, "")));
    } catch (error) {
      showToast(`解析结果导入失败：${error.message || error}`);
    } finally {
      input.value = "";
    }
  });
  $("parse-intent").addEventListener("click", generateWorkflowFromPreprocessing);
  $("clarification-submit").addEventListener("click", async () => {
    const addition = $("clarification-input").value.trim();
    if (!addition) return showToast("请先填写需要补充的信息");
    if (localPlanningInProgress) return;
    const original = $("intent-input").value.trim();
    if (latestLocalSemanticPayload && !semanticResultStale) {
      const payload = JSON.parse(JSON.stringify(latestLocalSemanticPayload));
      payload.originalText = `${original}\n补充信息：${addition}`;
      $("clarification-input").value = "";
      await generateLocalSemanticPlan(payload);
      return;
    }
    $("intent-input").value = `${original}\n补充信息：${addition}`;
    $("clarification-input").value = "";
    latestSemanticSource = { type: "clarification" };
    semanticResultStale = true;
    latestPlannerMessage = null;
    latestReasoningTrace = null;
    workflow = [];
    await generateWorkflowFromPreprocessing();
  });
  $("intent-input").addEventListener("input", () => {
    latestInputSource = "text";
    if (isDocumentPlan()) {
      renderAll();
      return;
    }
    if (!latestSemanticMessage) return;
    semanticResultStale = $("intent-input").value.trim() !==
      String(latestSemanticMessage.originalText || "").trim();
    if (semanticResultStale) {
      clearEditorFeedback();
      latestLocalSemanticPayload = null;
      workflow = [];
      latestReasoningTrace = null;
      lastAnalysis = null;
      resetExecutionState();
    }
    renderAll();
  });
  $("intent-input").addEventListener("keydown", (event) => {
    if (event.ctrlKey && event.key === "Enter") generateWorkflowFromPreprocessing();
  });
  $("clear-flow").addEventListener("click", () => {
    if (isDocumentPlan()) latestPlannerMessage = null;
    clearEditorFeedback();
    workflow = [];
    latestReasoningTrace = null;
    taskId = createId("task");
    lastAnalysis = null;
    resetExecutionState();
    renderAll();
  });
  $("simulate-execution").addEventListener("click", simulateExecution);
  $("library-search").addEventListener("input", renderLibrary);
  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => activateTab(button.dataset.tab));
  });
  ["semantic-flow", "physical-flow"].forEach((id) => {
    $(id).addEventListener("dragover", (event) => event.preventDefault());
    $(id).addEventListener("drop", (event) => {
      event.preventDefault();
      const metaId = event.dataTransfer.getData("text/meta-operation");
      if (metaIndex.has(metaId)) addMetaOperation(metaId, { source: "从元操作能力库拖入",
        target: isDocumentPlan() ? event.target.closest("[data-step-id]")?.dataset.stepId : null,
        phase: isDocumentPlan() ? event.target.closest("[data-doc-phase]")?.dataset.docPhase : null });
    });
  });
  window.addEventListener("autolab:semantic-params", (event) => {
    receiveSemanticParameters(event.detail, { type: "live" });
  });
  window.addEventListener("autolab:asr-transcription", () => {
    latestInputSource = "asr";
  });
  window.addEventListener("autolab:document-intent", (event) => {
    const semantic = event.detail?.semanticParams;
    if (!semantic?.originalText) {
      showToast("委托单识别结果缺少标准语义字段");
      return;
    }
    $("intent-input").value = semantic.originalText;
    receiveSemanticParameters(semantic, {
      type: "document",
      document_id: event.detail?.intent?.document_id || null
    });
  });
  window.addEventListener("autolab:planner-result", (event) => {
    if (event.detail?.workflow_definition || isDocumentPlan() || localPlanningInProgress) return;
    receivePlannerResult(event.detail, "同事B通过MQTT返回");
  });
  window.addEventListener("autolab:physical-validation", (event) => {
    receivePhysicalValidation(event.detail);
  });
  window.addEventListener("autolab:semantic-history-selected", (event) => {
    const detail = event.detail || {};
    if (!detail.message?.originalText) {
      showToast("历史语义记录缺少原始文字，无法载入");
      return;
    }
    $("intent-input").value = detail.message.originalText;
    receiveSemanticParameters(detail.message, {
      type: "history",
      workflow_id: detail.history?.workflowId || detail.message.workflowId || null,
      msg_id: detail.history?.msgId || detail.message.msgId || null,
      recorded_at: detail.history?.recorded_at || null
    });
    generateWorkflowFromPreprocessing();
  });
}

function receiveSemanticParameters(message, source = { type: "live" }) {
  clearEditorFeedback();
  latestLocalSemanticPayload = null;
  latestSemanticMessage = message && typeof message === "object" ? message : null;
  latestSemanticSource = source;
  if (["document", "history", "live"].includes(source.type)) latestInputSource = source.type === "live" ? "semantic" : source.type;
  semanticResultStale = false;
  latestPlannerMessage = null;
  latestPhysicalValidation = null;
  latestReasoningTrace = null;
  activeExternalPlanId = null;
  workflow = [];
  taskId = createId("task");
  lastAnalysis = null;
  resetExecutionState();
  renderAll();

  if (!latestSemanticMessage) showToast("收到的语义预处理结果格式无效");
  else if (latestSemanticMessage.status === "failed") showToast("预处理需要确认，请查看提示信息");
  else if (latestSemanticMessage.clarification?.needed) showToast("预处理结果仍缺少必要字段，请补充后重新发送");
  else if (source.type === "local") showToast("已从自然语言提取本地预处理字段");
  else if (source.type === "document") showToast("委托单字段已载入，请核对待确认项后再生成流程");
  else showToast("预处理字段已载入，可以生成实验流程");
}

function receivePlannerResult(message, sourceLabel = "外部任务编排接口返回") {
  clearEditorFeedback();
  latestPlannerMessage = message && typeof message === "object" ? message : null;
  latestReasoningTrace = latestPlannerMessage?.plannerMetadata?.reasoningTrace ||
    latestPlannerMessage?.reasoning_trace || null;
  latestPhysicalValidation = null;
  latestConditionalWorkflow = latestPlannerMessage?.workflow_definition || null;
  latestConditionalInputText = latestConditionalWorkflow
    ? (latestPlannerMessage?.offlinePlannerInput?.original_text ?? $("intent-input").value).trim() : null;
  conditionalEditorDirty = false;
  activeExternalPlanId = null;
  workflow = [];
  resetExecutionState();
  if (latestConditionalWorkflow) {
    const projection = projectConditionalOperations(latestConditionalWorkflow);
    workflow = projection.steps;
    if (isDocumentPlan()) DocumentDraft.project(workflow, latestConditionalWorkflow);
    const issues = latestPlannerMessage.warnings || [];
    issues.push(...projection.errors);
    lastAnalysis = { matched: latestPlannerMessage.status === "success" && !projection.errors.length,
      message: latestReasoningTrace?.decision?.status === "MODEL_ERROR" ? latestReasoningTrace.decision.message : issues.length ? `已生成${latestConditionalWorkflow.name || "实验"}草案，${issues.length}项参数或方法需要确认，请查看流程中的标记。` : "逻辑流程检查通过，待设备与现场确认。",
      factors: [`场景：${latestConditionalWorkflow.name || "实验流程"}`, "条件流程：不转换为线性执行链", "物理状态：待确认，禁止直接执行"] };
    renderAll();
    showToast(lastAnalysis.matched ? "逻辑流程已生成" : "已生成实验草案，请补充标记内容");
    return;
  }
  if (!latestPlannerMessage || latestPlannerMessage.status === "failed") {
    const warnings = Array.isArray(latestPlannerMessage?.warnings) ? latestPlannerMessage.warnings : [];
    lastAnalysis = { matched: false, message: warnings.join("；") || "任务编排失败。", factors: [] };
    renderAll();
    showToast(lastAnalysis.message);
    return;
  }

  const chain = latestPlannerMessage.operationChain;
  const operations = Array.isArray(chain?.operations)
    ? [...chain.operations].sort((left, right) => left.sequence - right.sequence)
    : [];
  const errors = [];
  if (latestSemanticMessage?.workflowId && latestPlannerMessage.workflowId !== latestSemanticMessage.workflowId) {
    errors.push("规划结果与当前预处理结果的 workflowId 不一致");
  }
  const knownStepIds = new Set(operations.map((operation) => operation.stepId));
  if (chain?.capabilityLibrary?.id !== metaOperationLibraryInfo?.id) {
    errors.push(`能力库ID不匹配：${chain?.capabilityLibrary?.id || "未提供"}`);
  }
  if (chain?.capabilityLibrary?.version !== metaOperationLibraryInfo?.version) {
    errors.push(`能力库版本不匹配：需要 ${metaOperationLibraryInfo?.version}，收到 ${chain?.capabilityLibrary?.version || "未提供"}`);
  }
  operations.forEach((planned) => {
    const operation = metaIndex.get(planned.metaOperationId);
    if (!operation) {
      errors.push(`未知元操作ID：${planned.metaOperationId}`);
      return;
    }
    if (operation.version !== planned.metaOperationVersion) {
      errors.push(`${planned.metaOperationId} 版本不匹配：需要 ${operation.version}，收到 ${planned.metaOperationVersion}`);
      return;
    }
    const unknownDependency = (planned.dependsOn || []).find((dependency) => !knownStepIds.has(dependency));
    if (unknownDependency) {
      errors.push(`${planned.stepId} 引用了未知依赖：${unknownDependency}`);
      return;
    }
    workflow.push({
      id: planned.stepId,
      operation,
      params: planned.arguments || {},
      source: sourceLabel,
      evidence: [`planId: ${chain.planId}`],
      dependsOn: planned.dependsOn || []
    });
  });

  if (errors.length || workflow.length !== operations.length || !workflow.length) {
    workflow = [];
    lastAnalysis = { matched: false, message: errors.join("；") || "外部操作链为空。", factors: [] };
    renderAll();
    showToast("外部任务链校验失败");
    return;
  }
  activeExternalPlanId = chain.planId;
  taskId = chain.planId;
  lastAnalysis = {
    matched: true,
    message: `已载入编排接口生成的 ${workflow.length} 个元操作。`,
    factors: [`计划：${chain.planId}`, `来源：${sourceLabel}`, `能力库版本：${chain.capabilityLibrary.version}`]
  };
  renderAll();
  showToast(lastAnalysis.message);
}

function projectConditionalOperations(definition) {
  const steps = [];
  const errors = [];
  for (const node of definition.nodes || []) {
    if (!node.operation_id) {
      if (node.kind === "action") errors.push(`${node.label} 缺少C2能力引用`);
      continue;
    }
    const operation = metaIndex.get(node.operation_id);
    if (!operation || operation.status === "disabled" || operation.version !== node.operation_version) {
      errors.push(`${node.operation_id} 未登记、已停用或版本不匹配`);
      continue;
    }
    const params = {};
    for (const [key, binding] of Object.entries(node.arguments || {})) {
      if ("value" in binding) params[key] = binding.value;
      else if (binding.parameter_ref && definition.parameters[binding.parameter_ref]) params[key] = definition.parameters[binding.parameter_ref].value;
      else params[key] = binding;
    }
    steps.push({ id: node.id, operation, params, source: "C2能力编排视图",
      evidence: ["仅供编辑；分支、循环及反馈约束保留在顶部流程中"],
      callDisplay: node.display || {}, callLabel: node.label,
      inputBindings: node.arguments || {}, configuredStatus: node.status, configuredReason: node.reason,
      configuredPlanningBlocked: node.planning_blocked,
      documentStage: definition.phases?.find(phase => phase.id === node.phase_id && phase.document_step_id)?.label });
  }
  return { steps: errors.length ? [] : steps, errors };
}

function receivePhysicalValidation(message) {
  if (!message || message.status === "failed") {
    latestPhysicalValidation = message || null;
    renderAll();
    showToast("外部物理可执行确认失败");
    return;
  }
  if (!activeExternalPlanId || message.planId !== activeExternalPlanId ||
      (latestPlannerMessage?.workflowId && message.workflowId !== latestPlannerMessage.workflowId)) {
    showToast("物理校验结果与当前计划不匹配，已忽略");
    return;
  }
  latestPhysicalValidation = message;
  if (latestReasoningTrace?.decision?.logical_executable) {
    const executable = message.result === "executable";
    const blockers = (message.stepResults || []).flatMap((item) => item.blockers || []);
    latestReasoningTrace.decision = {
      status: executable ? "EXECUTABLE" : "PHYSICAL_BLOCKED",
      logical_executable: true,
      physical_executable: executable,
      message: executable
        ? "C2逻辑校验与外部物理可执行确认均已通过。"
        : `逻辑校验通过，但物理执行被阻断：${blockers.join("；") || "外部物理条件未通过"}`
    };
  }
  renderAll();
  showToast(message.result === "executable" ? "物理可执行确认通过" : "已收到物理校验结论");
}

function semanticFieldText(key, field) {
  const labels = {
    operation_description: "操作要求",
    source_object_id: "来源容器编号",
    target_object_id: "目标容器编号",
    source_object_name: "来源容器",
    target_object_name: "目标容器",
    volume_ml: "移液体积",
    test_item_description: "检测项目",
    mixing_requirement: "样品处理要求",
    sample_volume_requirement: "最低样品体积",
    instrument_requirement: "配套仪器",
    sample_count: "样品数量",
    target_count: "目标数量",
    destination_floor: "目标楼层",
    target_device: "目标设备",
    temperature_c: "目标温度",
    process_duration_seconds: "处理时长",
    hold_duration_seconds: "静置时长",
    mixing_duration_seconds: "混匀时长",
    mixing_speed_rpm: "混匀转速"
  };
  const value = typeof field === "object" && field !== null && Object.hasOwn(field, "value")
    ? field.value
    : field;
  const unit = typeof field === "object" && field?.unit ? ` ${field.unit}` : "";
  return `${labels[key] || key}：${value ?? "--"}${unit}`;
}

async function generateWorkflowFromPreprocessing() {
  if (localPlanningInProgress) return;
  const text = $("intent-input").value.trim();
  const bridge = window.workflowText;
  let documentSource;
  if (isDocumentPlan()) {
    if (text === latestConditionalInputText && (!latestConditionalWorkflow.inputSettings ||
        latestConditionalWorkflow.inputSettings === bridge?.settingsKey())) return DocumentDraft.submit();
    if (text === latestConditionalInputText) documentSource=latestConditionalWorkflow.documentSource;
    if (!text || !confirm("重新编排将替换当前草案和未保存的修改，是否继续？")) return;
  }
  if (!text) {
    lastAnalysis = { matched: false, message: "没有输入总体意图。", factors: [] };
    renderAll();
    showToast("请输入总体操作意图");
    return;
  }
  if (latestLocalSemanticPayload && !semanticResultStale) {
    await generateLocalSemanticPlan(latestLocalSemanticPayload);
    return;
  }

  if (!bridge) return showToast("文档编排模块尚未加载，请刷新页面。");
  clearEditorFeedback();
  latestReasoningTrace = null;
  latestConditionalWorkflow = null;
  latestPlannerMessage = null;
  latestPhysicalValidation = null;
  activeExternalPlanId = null;
  workflow = [];
  resetExecutionState();
  localPlanningInProgress = true;
  $("parse-intent").disabled = true;
  lastAnalysis = {matched:false, message:"正在整理实验步骤并匹配元操作…", factors:[]};
  renderAll();
  const snapshot = DocumentDraft.signature();
  const settings = bridge.settingsKey();
  try {
    const {plan,origin} = await bridge.planInput(text,documentSource);
    if (snapshot !== DocumentDraft.signature() || settings !== bridge.settingsKey()) {
      throw Error("任务或选项已变化，未应用上次结果，请重新生成。");
    }
    localPlanningInProgress = false;
    DocumentDraft.apply(plan,snapshot,{text,origin,settings,documentSource});
    $("doc-reference")?.remove();
    bridge.progress.textContent = origin+" · "+plan.name+" "+plan.version+" · "+bridge.modeLabel(plan.profile)+" · 仅供审查";
    bridge.appendReceipt(bridge.progress,plan);
  } catch (error) {
    bridge.progress.textContent = "本次未应用新流程。"+error.message;
    if (snapshot === DocumentDraft.signature()) {
      lastAnalysis = {matched:false, message:bridge.progress.textContent, factors:[]};
      renderAll();
    }
    showToast(bridge.progress.textContent);
  } finally {
    localPlanningInProgress = false;
    $("parse-intent").disabled = false;
  }
}

async function generateLocalSemanticPlan(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    showToast("解析结果应为 JSON 对象");
    return;
  }
  if (localPlanningInProgress) {
    showToast("正在编排，请稍后再提交解析结果");
    return;
  }
  localPlanningInProgress = true;
  $("parse-intent").disabled = true;
  $("local-semantic-upload").disabled = true;
  let resolved = null;
  try {
    const response = await fetch("/api/v1/intent/from-semantic", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : `HTTP ${response.status}`);
    if (!result.preprocessing) throw new Error("指代解析结果缺少预处理字段");
    $("intent-input").value = result.resolvedText || result.preprocessing.originalText || "";
    receiveSemanticParameters(result.preprocessing, { type: "local_json" });
    latestLocalSemanticPayload = result.status === "success" ? null : JSON.parse(JSON.stringify(payload));
    latestInputSource = "semantic";
    $("local-semantic-json").textContent = JSON.stringify(result, null, 2);
    $("local-semantic-result").hidden = false;
    if (result.status === "success" && result.resolvedText) {
      resolved = result;
    } else {
      lastAnalysis = { matched: false, message: (result.warnings || []).join("；") || "请补充明确的操作信息", factors: [] };
      renderAll();
    }
  } catch (error) {
    showToast(`本地解析结果编排失败：${error.message || error}`);
  } finally {
    localPlanningInProgress = false;
    $("parse-intent").disabled = false;
    $("local-semantic-upload").disabled = false;
  }
  if (resolved) await generateWorkflowFromPreprocessing();
  return resolved;
}

function renderLibrary() {
  if (!metaOperations.length) return;
  const query = $("library-search").value.trim().toLowerCase();
  const deviceMatch = /^设备[:：]\s*(.+)$/.exec(query);
  const selectedDevice = deviceMatch && instrumentDefinitions.find(instrument =>
    instrument.name.trim().toLowerCase() === deviceMatch[1].trim());
  const matches = (operation) => {
    if (deviceMatch) return Boolean(selectedDevice) && operation.category === "instrument" &&
      operation.instrument_id === selectedDevice.id;
    const devices = instrumentDefinitions.filter(instrument =>
      instrument.id === operation.instrument_id || operation.related_instrument_ids.includes(instrument.id));
    const text = [operation.name, operation.meta_operation_id, operation.description, ...operation.aliases,
      ...(operation.inputs?.properties?.inspection_item?.enum || []),
      ...operation.supported_objects, ...operation.control_requirements, ...devices.map(device => device.name)];
    return !query || text.join(" ").toLowerCase().includes(query);
  };
  const relatedItems = metaOperations.filter(operation => operation.category !== "instrument" &&
    operation.related_instrument_ids.length && matches(operation));
  const categorySections = Object.entries(CATEGORY_INFO).map(([category, info]) => {
    const items = metaOperations.filter(operation => operation.category === category && matches(operation)).sort((left, right) => {
      if (left.is_legacy_composite !== right.is_legacy_composite) return left.is_legacy_composite ? 1 : -1;
      const leftPriority = left.meta_operation_id === VISUAL_INSPECTION_ID ? -1 : FOUNDATION_OPERATION_IDS.has(left.meta_operation_id) ? 0 : 1;
      const rightPriority = right.meta_operation_id === VISUAL_INSPECTION_ID ? -1 : FOUNDATION_OPERATION_IDS.has(right.meta_operation_id) ? 0 : 1;
      return leftPriority - rightPriority;
    });
    const hasMatchingDevice = category === "instrument" && instrumentDefinitions.some(instrument =>
      deviceMatch ? instrument === selectedDevice : instrument.manual_device && instrument.name.toLowerCase().includes(query));
    if (!items.length && !(category === "instrument" && relatedItems.length) && !hasMatchingDevice) return "";
    const content = category === "instrument"
      ? renderInstrumentGroups(items, query, relatedItems, selectedDevice?.id)
      : `<ul class="op-list">${items.map(renderMetaOperation).join("")}</ul>`;
    return `
      <details class="op-group ${info.className}" ${query ? "open" : ""}>
        <summary class="op-group-title"><span>${info.title}</span><span>${items.length + (category === "instrument" ? relatedItems.length : 0)} 项</span></summary>
        ${content}
      </details>`;
  }).join("");
  $("operation-library").innerHTML = (categorySections + renderSmartEquipment(query)) || '<div class="empty">没有匹配的元操作</div>';

  document.querySelectorAll(".op-card").forEach((card) => {
    const addButton = card.querySelector(".op-add");
    if (!addButton) return;
    card.addEventListener("dragstart", (event) => {
      event.dataTransfer.setData("text/meta-operation", card.dataset.id);
    });
    addButton.addEventListener("click", () => addMetaOperation(card.dataset.id));
  });
}

function renderSmartEquipment(query) {
  if (!smartEquipment) return query ? "" : '<div class="helper">智能装备目录暂不可用</div>';
  const term = query.replace(/^设备[:：]\s*/, "");
  const devices = smartEquipment.filter(device => [
    "智能装备", device.id, device.name, device.description,
    ...device.interfaces.flatMap(item => [item.name, item.reference || item.id, ...item.inputs, ...item.outputs])
  ].join(" ").toLowerCase().includes(term));
  if (!devices.length) return "";
  const escape = escapeHtml;
  const interfaceRow = item => `
    <details class="equipment-interface">
      <summary>${escape(item.name)} <small>${item.reference ? "已有定义" : "预留"}</small></summary>
      <code>${escape(item.reference || item.id)}</code>
      <div>输入　${escape(item.inputs.join(" · "))}</div>
      <div>输出　${escape(item.outputs.join(" · "))}</div>
    </details>`;
  return `<details class="op-group smart-equipment" ${query ? "open" : ""}>
    <summary class="op-group-title"><span>智能装备</span><span>${devices.length} 组 · 仅接口</span></summary>
    <div class="instrument-menu">
      <div class="equipment-note">仅供查阅，暂不参与编排或执行。</div>
      ${devices.map(device => `<details class="instrument-group" ${query ? "open" : ""}>
        <summary><span>${escape(device.name)}</span><span>${device.interfaces.length} 项</span></summary>
        <p>${escape(device.description)}</p>
        ${device.interfaces.map(interfaceRow).join("")}
      </details>`).join("")}
    </div>
  </details>`;
}

function renderInstrumentGroups(items, query, relatedItems = [], selectedDeviceId) {
  const knownInstrumentIds = new Set(instrumentDefinitions.map((instrument) => instrument.id));
  const groups = [...instrumentDefinitions];
  const changedDevices = new Set(metaOperations.filter(operation => operation.manual_import).map(operation => operation.instrument_id));
  if (items.some((operation) => !knownInstrumentIds.has(operation.instrument_id))) {
    groups.push({ id: "unassigned", name: "待绑定仪器", description: "尚未指定所属仪器的元操作。" });
  }
  return `<div class="instrument-menu">${groups.map((instrument) => {
    if (selectedDeviceId && instrument.id !== selectedDeviceId) return "";
    const operations = items.filter((operation) =>
      operation.instrument_id === instrument.id ||
      (instrument.id === "unassigned" && !knownInstrumentIds.has(operation.instrument_id))
    );
    const related = relatedItems.filter(operation => operation.related_instrument_ids.includes(instrument.id));
    const empty = !operations.length && !related.length;
    if (empty && instrument.id !== selectedDeviceId &&
        !(instrument.manual_device && instrument.name.toLowerCase().includes(query))) return "";
    const mark = instrument.manual_device || changedDevices.has(instrument.id)
      ? ' <span class="op-new-mark" title="新登记设备或有新增元操作">新</span>' : "";
    return `
      <details class="instrument-group" ${query ? "open" : ""}>
        <summary><span>${escapeHtml(instrument.name)}${mark}</span><span>${operations.length || empty ? `${operations.length} 项` : ""}${related.length ? `${operations.length ? " + " : ""}${related.length} 项关联` : ""}</span></summary>
        ${instrument.description ? `<p>${escapeHtml(instrument.description)}</p>` : ""}
        ${empty ? "<p>暂无已发布元操作。</p>" : `<ul class="op-list">${[...operations, ...related].map(renderMetaOperation).join("")}</ul>`}
      </details>`;
  }).join("")}</div>`;
}

function renderMetaOperation(operation) {
  const statusLabels = {
    verified: "已验证",
    pending_verification: "待实机验证",
    draft: "草案",
    interface_only: "仅保留接口",
    disabled: "已停用"
  };
  return `
    <li class="op-card${operation.manual_import ? " op-card-imported" : ""}" draggable="${!operation.manual_import}" data-id="${escapeHtml(operation.meta_operation_id)}">
      <div class="op-info">
        <div class="op-name-row"><strong>${escapeHtml(operation.name)}</strong>${operation.manual_import
          ? '<span class="op-new-mark" title="由说明书新增">新</span>'
          : `<span class="op-status">${operation.is_legacy_composite ? "历史组合" : "单步动作"}</span><span class="op-status status-${escapeHtml(operation.status)}">${escapeHtml(statusLabels[operation.status] || operation.status)}</span>`}</div>
        <details class="operation-details">
          <summary>${operation.manual_import ? "查看内部操作树" : operation.is_legacy_composite ? "查看历史组合与内部操作树" : "查看单步动作说明"}</summary>
          ${operation.manual_import ? `<p><b>状态：</b>${operation.manual_import.preview_enabled ? "已入库 · 已启用 VD10 草案预览" : "已入库 · 未启用编排"} · 待实机验证</p>` : ""}
          <p>${escapeHtml(operation.description)}</p>
          ${operation.supported_objects.length ? `<p><b>涉及对象：</b>${escapeHtml(operation.supported_objects.join("、"))}</p>` : ""}
          ${operation.control_requirements.length ? `<p><b>关键控制要求：</b>${escapeHtml(operation.control_requirements.join("；"))}</p>` : ""}
          <p><b>输入：</b>${escapeHtml(operation.input_hint)}</p>
          <p><b>输出：</b>${escapeHtml(operation.output_hint)}</p>
          <div class="operation-tree">
            <span>${operation.manual_import ? "说明书任务" : operation.is_legacy_composite ? "历史组合" : "单步动作定义"} · ${operation.internal_operations.length} 个节点</span>
          <ol>${operation.internal_operations.map((step) =>
            `<li>${escapeHtml(step.name)}<code>${escapeHtml(step.capability_id)}</code></li>`
          ).join("")}</ol>
          </div>
        </details>
      </div>
      ${operation.manual_import ? "" : '<button class="op-add" type="button" title="加入任务流程">+</button>'}
    </li>`;
}

function appendMetaOperation(metaId, options = {}) {
  const operation = metaIndex.get(metaId);
  if (!operation || operation.manual_import) return false;
  workflow.push({
    id: createId("step"),
    operation,
    params: options.params || {},
    source: options.source || "从元操作能力库加入",
    evidence: options.evidence || [operation.name]
  });
  return true;
}

function addMetaOperation(metaId, options = {}) {
  if (!appendMetaOperation(metaId, options)) return;
  if (isDocumentPlan()) DocumentDraft.place(workflow.at(-1), workflow.find(s=>s.id===options.target), options.phase);
  invalidateReasoningTrace("流程已手动加入元操作，需要重新进行AI编排和C2校验。");
  resetExecutionState();
  renderAll();
}

function invalidateReasoningTrace(message) {
  if (isDocumentPlan()) return DocumentDraft.changed();
  if (latestConditionalWorkflow) conditionalEditorDirty = true;
  const revision = ++editorRevision;
  editorController?.abort();
  editorFeedback = {revision, status: "checking", issues: [], notice: message, execution_allowed: false};
  const payload = {revision, reference: latestConditionalWorkflow,
    steps: workflow.map(step => ({step_id:step.id, operation_id:step.operation.meta_operation_id,
      operation_version:step.operation.version, arguments:step.inputBindings || step.params || {},
      depends_on:step.dependsOn || []}))};
  Promise.resolve().then(async () => {
    if (revision !== editorRevision) return;
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    editorController = controller;
    const timer = controller && window.setTimeout ? window.setTimeout(() => controller.abort(), 10000) : null;
    try {
      const response = await fetch("/api/planner/editor/validate", {method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify(payload), ...(controller ? {signal:controller.signal} : {})});
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail :
        response.status === 404 ? "实时校验接口尚未加载，请重启后端服务" : `校验请求未被接受（HTTP ${response.status}）`);
      if (revision !== editorRevision) return;
      if (result.revision !== revision || !["valid","needs_input","invalid"].includes(result.status) || !Array.isArray(result.issues)) {
        throw new Error("校验服务返回格式不正确");
      }
      editorFeedback = {...result, execution_allowed:false, physical_ready:false};
    } catch (error) {
      if (revision !== editorRevision) return;
      editorFeedback = {revision,status:"unavailable",execution_allowed:false,issues:[],
        notice:`实时校验暂不可用：${error.name === "AbortError" ? "请求超时" : error.message || error}。卡片已保留，继续修改可重试。`};
    } finally {
      if (timer !== null) window.clearTimeout(timer);
    }
    if (revision === editorRevision) renderAll();
  });
}

function clearEditorFeedback() {
  editorRevision++;
  editorController?.abort();
  editorController = null;
  editorFeedback = null;
}

function editorFeedbackStatus() {
  if (!editorFeedback) return null;
  if (editorFeedback.status === "checking") return {label:"实时校验中",tone:"warn"};
  if (editorFeedback.status === "unavailable") return {label:"实时校验服务不可用",tone:"warn"};
  if (editorFeedback.status === "invalid") return {label:`实时校验：${editorFeedback.error_count}处问题`,tone:"error"};
  if (editorFeedback.status === "needs_input") return {label:`实时校验：待完善${editorFeedback.pending_count}项`,tone:"warn"};
  return {label:"实时校验通过 · 仅编辑草案",tone:"warn"};
}

function removeWorkflowStep(id) {
  if (!workflow.some(step => step.id === id)) return false;
  workflow = workflow.filter(step => step.id !== id);
  invalidateReasoningTrace("已删除卡片，自动检查剩余操作与数据依赖。");
  resetExecutionState();
  renderAll();
  return true;
}

function moveWorkflowStep(id, targetId) {
  const from = workflow.findIndex(step => step.id === id);
  const to = workflow.findIndex(step => step.id === targetId);
  if (from < 0 || to < 0 || from === to) return false;
  const [moved] = workflow.splice(from, 1);
  workflow.splice(to, 0, moved);
  if (isDocumentPlan()) {
    const target = workflow.find(step=>step.id===targetId);
    moved.phaseId = target.phaseId;
    moved.documentStepId = target.documentStepId;
    moved.documentStage = target.documentStage;
  }
  invalidateReasoningTrace("已调整卡片顺序，自动检查先后条件与数据依赖。");
  resetExecutionState();
  renderAll();
  return true;
}

function isDataCalculationOnly() {
  const nodes = latestConditionalWorkflow?.nodes || [];
  return !conditionalEditorDirty && workflow.length === 0 && nodes.some(node => node.kind === "compute") &&
    nodes.every(node => !node.operation_id && (["start", "compute", "end"].includes(node.kind) ||
      (node.kind === "guard" && ["provided_measurement", "external_confirmation"].includes(node.check?.type))));
}

function validateWorkflow() {
  if (isDocumentPlan()) return DocumentDraft.validate();
  const issues = [];
  let physicalReady = true;

  workflow.forEach((step) => {
    if (!step.operation.internal_operations.length) {
      issues.push({ id: step.id, message: "元操作没有内部操作树。" });
    }
    const restrictedAtoms = step.operation.internal_operations.filter(
      (operation) => operation.execution_policy === "interface_only"
    );
    if (restrictedAtoms.length) {
      physicalReady = false;
    }
    if (step.operation.physical_requirements.length) {
      physicalReady = false;
    }
    if (step.operation.meta_operation_id === "vd10.meta.sample_test" &&
        step.params.target_device === "instrument_pending_assignment") {
      issues.push({ id: step.id, warning: true, message: "目标仪器类型尚未明确，当前按 VD10 演示流程编排。" });
      physicalReady = false;
    }
  });

  if (activeExternalPlanId) {
    physicalReady = latestPhysicalValidation?.result === "executable";
    (latestPhysicalValidation?.stepResults || []).forEach((result) => {
      if (!result.executable || result.blockers?.length) {
        issues.push({
          id: result.stepId,
          physical: true,
          warning: true,
          message: (result.blockers || []).join("；") || "外部物理校验未通过"
        });
      }
    });
  }

  if (editorFeedback) {
    physicalReady = false;
    for (const issue of editorFeedback.issues || []) {
      issues.push({id:issue.step_id || undefined, warning:issue.severity === "warning", message:issue.message});
    }
    return {semanticReady:editorFeedback.status === "valid" && !issues.some(i=>!i.warning),physicalReady:false,issues};
  }
  if (latestConditionalWorkflow) {
    physicalReady = false;
    if (conditionalEditorDirty || !latestReasoningTrace?.decision?.logical_executable) {
      const reasons = latestConditionalWorkflow.clarifications?.map((item) => item.label).filter(Boolean) || [];
      issues.push({ message: conditionalEditorDirty ? "操作卡片已手动修改，请重新编排和校验；不需要因此补填设备参数。"
        : reasons.length ? reasons.join("；") : latestReasoningTrace?.decision?.message || "顶部流程尚未通过逻辑校验，请查看任务流程说明" });
    }
    workflow.forEach((step) => {
      if (step.configuredStatus && step.configuredStatus !== "covered") {
        issues.push({ id: step.id, warning: Boolean(latestConditionalWorkflow.readiness &&
          step.configuredStatus === "needs_input" && step.configuredPlanningBlocked === false),
          message: step.configuredReason || "此操作仍有待补条件" });
      }
    });
  }

  return {
    semanticReady: (workflow.length > 0 || isDataCalculationOnly()) && !issues.some((issue) => !issue.warning),
    physicalReady: workflow.length > 0 && physicalReady,
    issues
  };
}

function physicalMessage(step) {
  if (activeExternalPlanId) {
    if (!latestPhysicalValidation) return "等待外部物理可执行确认";
    const result = (latestPhysicalValidation.stepResults || []).find((item) => item.stepId === step.id);
    if (!result) return "外部校验结果未包含此步骤";
    if (result.blockers?.length) return `阻断：${result.blockers.join("；")}`;
    if (result.executable) return `通过：${(result.checks || []).join("；") || "外部物理校验通过"}`;
    return "待确认：外部物理校验未通过";
  }
  const locationKeys = [
    "source_location_id", "target_location_id", "location_id", "source_station", "target_station"
  ];
  const referencedLocations = locationKeys
    .map((key) => step.params?.[key])
    .filter(Boolean);
  const missingLocations = referencedLocations.filter((id) => !spatialIndex.has(id));
  if (missingLocations.length) {
    return `待确认：位置未登记（${missingLocations.join("、")}）`;
  }
  const placeholderLocations = referencedLocations
    .map((id) => spatialIndex.get(id))
    .filter((location) => location?.placeholder || location?.status !== "verified");
  if (placeholderLocations.length) {
    return `待确认：${placeholderLocations.map((location) => location.name).join("、")}仍为占位坐标，实机执行前必须标定`;
  }
  const restricted = step.operation.internal_operations.some(
    (operation) => operation.execution_policy === "interface_only"
  );
  if (restricted) return "待确认：内部包含受限小操作，不能直接自动执行";
  if (step.operation.physical_requirements.length) {
    return `待确认：${step.operation.physical_requirements.join("；")}`;
  }
  return "通过：当前元操作不需要额外物理动作确认";
}

function renderAll() {
  if (!latestReasoningTrace) latestConditionalWorkflow = null;
  if (!latestConditionalWorkflow) conditionalEditorDirty = false;
  const entry = $("clarification-input")?.closest?.(".intent-clarification");
  if (entry) entry.hidden = isDocumentPlan();
  const checklist = $("clarification-checklist");
  if (checklist && isDocumentPlan()) DocumentDraft.fields(checklist);
  else if (checklist) {
    checklist.hidden = true;
    checklist.innerHTML = "";
  }
  $("clarification-input").placeholder = latestConditionalWorkflow
    ? "可直接填写下方清单，也可在此按“参数名：数值单位”补充；方法审核问题需先由维护者处理。"
    : "例如：目标仪器是 VD10，检测项目为蒸馏特性；样品编号为 S-001";
  const validation = validateWorkflow();
  if (isDocumentPlan()) DocumentDraft.renderTrace($("reasoning-trace"), $("reasoning-decision"), validation);
  else renderReasoningTrace();
  renderFlow(validation);
  renderIntentSummary();
  syncExecutionRecords();
  renderExecutionStatus(validation);
  renderStructuredResults(validation);
  window.dispatchEvent(new CustomEvent("autolab:archive-changed"));
}

function getExecutionArchiveSnapshot() {
  if (!latestConditionalWorkflow && !workflow.length) return null;
  const conditional = Boolean(latestConditionalWorkflow);
  const recordNodes = conditionalEditorDirty ? workflow.map(step => ({id:step.id,label:step.callLabel || step.operation.name,
    operation_name:step.operation.name,operation_id:step.operation.meta_operation_id,arguments:step.inputBindings || step.params,
    display:step.callDisplay,input_bindings:step.inputBindings || step.params})) : latestConditionalWorkflow?.nodes;
  const validation = validateWorkflow();
  return {
    task_id: taskId,
    source_text: $("intent-input").value,
    kind: conditional ? "conditional" : "linear",
    record_source: !conditional && executionRun.status === "simulation_completed" ? "simulation" : "plan_draft",
    plan: {
      capability_library: metaOperationLibraryInfo,
      reasoning_trace: latestReasoningTrace,
      definition: conditional ? latestConditionalWorkflow : createTaskHandoff(validation),
      editor_projection: conditional ? { dirty: conditionalEditorDirty, execution_allowed: false,
        live_validation: editorFeedback,
        steps: workflow.map((step) => ({ step_id: step.id, operation_id: step.operation.meta_operation_id,
          operation_version: step.operation.version, params: step.params, input_bindings: step.inputBindings || {}, display: step.callDisplay || {} })) } : null
    },
    execution_run: conditional ? { status: "not_started", started_at: null, finished_at: null } : executionRun,
    execution_records: conditional ? recordNodes.map((node) => ({
      step_id: node.id, name: OperationDisplay.describe({ label: node.label || node.id, display: node.display,
        capabilityName: node.operation_name, bindings: node.arguments, parameters: latestConditionalWorkflow.parameters }).title,
      capability_name: node.operation_name || null, meta_operation_id: node.operation_id || null,
      status: "pending", started_at: null, finished_at: null, duration_ms: null,
      key_data: node.input_bindings || {}
    })) : executionRecords,
    structured_result: conditional ? { result_status: "not_executed", measurements: null } : buildStructuredExperimentResult(validation)
  };
}

window.getExecutionArchiveSnapshot = getExecutionArchiveSnapshot;

function renderReasoningTrace() {
  const container = $("reasoning-trace");
  const decision = $("reasoning-decision");
  if (!container || !decision) return;
  const questions = latestSemanticMessage?.clarification?.questions || [];
  $("clarification-hint").textContent = questions.join("；") || "补充实验对象、操作要求或条件后重新生成。";
  decision.className = "trace-decision";
  if (editorFeedback) {
    decision.textContent = editorFeedbackStatus().label;
    const phases = workflow.map((step,index) => ({
      id: String(index+1),
      label: step.callLabel || step.operation.name,
      subtitle: step.documentStage || step.operation.input_hint || step.operation.name
    }));
    const retry = editorFeedback.status === "unavailable"
      ? '<button class="button compact" data-retry-editor-validation>重试实时校验</button>' : "";
    const preview = phases.length ? DocumentDraft.graph({phases,parameters:{}}) : "";
    container.innerHTML = `<p>手工编辑顺序预览，未执行。具体问题见下方操作卡片。</p>${retry}${preview}`;
    return;
  }
  decision.textContent = "尚未生成";
  container.innerHTML = '<div class="empty compact-empty">输入实验步骤或导入实验文档后生成流程</div>';
}

function semanticStageStatus(validation) {
  if (isDocumentPlan()) return validation.status;
  if (editorFeedback) return editorFeedbackStatus();
  const present = workflow.length > 0 || isDataCalculationOnly() || Boolean(latestConditionalWorkflow);
  if (!present) return {label: "待生成", tone: ""};
  if (conditionalEditorDirty) return {label: "待重新校验", tone: "warn"};
  if (validation.semanticReady) return latestConditionalWorkflow?.readiness
    ? {label: latestConditionalWorkflow.external_modules?.length ? "草案已生成" : "草案已生成 · 执行前待确认", tone: "warn"}
    : {label: isDataCalculationOnly() ? "计算流程已匹配" : "匹配通过", tone: "pass"};
  const decision = latestReasoningTrace?.decision?.status;
  const fields = latestConditionalWorkflow?.clarifications || [];
  const hasError = ["MODEL_ERROR", "UNSUPPORTED", "LOGICAL_BLOCKED"].includes(decision) ||
    fields.some(item => item.kind === "issue") ||
    latestConditionalWorkflow?.nodes?.some(node => node.status === "unsupported");
  if (hasError) return {label: "存在问题", tone: "error"};
  if (fields.some(item => item.kind === "parameter")) return {label: isDataCalculationOnly() ? "待补数据" : "待补参数", tone: "warn"};
  if (fields.some(item => item.kind === "method")) return {label: "待补方法信息", tone: "warn"};
  if (decision === "NEEDS_REVIEW") return {label: "待审核确认", tone: "warn"};
  return {label: "存在问题", tone: "error"};
}

function renderFlow(validation) {
  const calculationOnly = isDataCalculationOnly();
  $("simulate-execution").disabled = Boolean(latestConditionalWorkflow);
  $("semantic-flow").innerHTML = workflow.map((step, index) =>
    renderFlowCard(step, index, validation, false)
  ).join("");
  if (isDocumentPlan()) DocumentDraft.cards(validation);
  if (calculationOnly) {
    const calculations = latestConditionalWorkflow.nodes.filter(node => node.kind === "compute");
    $("semantic-flow").innerHTML = `<li class="empty" role="status"><strong>已生成 ${calculations.length} 个软件计算步骤</strong><p>${calculations.map(node => escapeHtml(node.label)).join("；")}</p><p>本任务仅处理已有数据，无需添加机器人或仪器元操作；输入数据、依赖与计算规则见顶部流程。</p></li>`;
  }
  const globalIssues = validation.issues.filter((issue) => !issue.physical && !issue.warning);
  const status = semanticStageStatus(validation);
  const clarificationInC1 = latestConditionalWorkflow?.clarifications?.length && !conditionalEditorDirty && status.tone !== "error";
  if (globalIssues.length && !clarificationInC1 && !isDocumentPlan()) {
    const detail = globalIssues.map(issue => {
      const step = issue.id && workflow.find(item => item.id === issue.id);
      return `<p>${escapeHtml(step ? `${step.callLabel || step.operation.name}：${issue.message}` : issue.message)}</p>`;
    }).join("");
    $("semantic-flow").innerHTML = `<li class="flow-validation-notice" role="status"><strong>${escapeHtml(status.label)}</strong>${detail}</li>` + $("semantic-flow").innerHTML;
  }
  $("physical-flow").innerHTML = workflow.map((step, index) =>
    renderFlowCard(step, index, validation, true)
  ).join("");
  if (calculationOnly) {
    $("physical-flow").innerHTML = '<li class="empty" role="status">本任务仅使用已有数据进行软件计算，无需机械臂、加热或称量动作。测量来源、单位和数据有效性仍须核对；此提示不表示已经完成计算或生成实验结果。</li>';
  }
  document.querySelectorAll(".flow-remove").forEach((button) => {
    button.addEventListener("click", () => {
      removeWorkflowStep(button.dataset.id);
    });
  });

  document.querySelectorAll("#semantic-flow .flow-card").forEach((card) => {
    if (!card.dataset.stepId) return;
    card.addEventListener("dragstart", (event) => {
      event.dataTransfer.setData("text/workflow-step", card.dataset.stepId);
    });
    card.addEventListener("dragover", (event) => event.preventDefault());
    card.addEventListener("drop", (event) => {
      event.preventDefault();
      const sourceId = event.dataTransfer.getData("text/workflow-step");
      const sourceIndex = workflow.findIndex((step) => step.id === sourceId);
      if (sourceIndex < 0) return;
      moveWorkflowStep(sourceId, card.dataset.stepId);
    });
  });

  const semanticStatus = semanticStageStatus(validation);
  $("semantic-state").textContent = semanticStatus.label;
  $("semantic-state").className = `check-state ${semanticStatus.tone}`;
  $("physical-state").textContent = calculationOnly ? "无需物理元操作" : workflow.length
    ? (validation.physicalReady ? "校验通过" : "待确认")
    : "待校验";
  $("physical-state").className =
    `check-state ${workflow.length ? (validation.physicalReady ? "pass" : "warn") : ""}`;
}

function renderFlowCard(step, index, validation, physicalStage) {
  const call = OperationDisplay.describe({ capabilityName: step.operation.name, label: step.callLabel,
    display: step.callDisplay, bindings: step.inputBindings || step.params, parameters: latestConditionalWorkflow?.parameters });
  const title = isDocumentPlan() ? step.operation.name : call.title;
  const issue = validation.issues.find((item) =>
    item.id === step.id && Boolean(item.physical) === physicalStage
  );
  const message = physicalStage
    ? physicalMessage(step)
    : (issue?.message || `元操作包含 ${step.operation.internal_operations.length} 个内部小操作`);
  const external = Boolean(latestConditionalWorkflow?.external_modules?.length);
  const deferredBindings = Object.entries(step.params).filter(([,v]) => external && v && typeof v === "object" &&
    (v.resource_ref || v.parameter_ref));
  const visibleParams = Object.fromEntries(Object.entries(step.params).filter(([k]) => !deferredBindings.some(([name]) => name === k)));
  const parameterSummary = isDocumentPlan() ? DocumentDraft.summary(step) :
    step.callDisplay?.fields ? call.summary : formatParameterSummary(visibleParams);
  return `
    <li class="flow-card flow-${escapeHtml(step.operation.category)} ${issue ? "warn" : ""}" data-step-id="${escapeHtml(step.id)}"
        ${physicalStage ? "" : 'draggable="true"'}>
      <span class="flow-index">${index + 1}</span>
      <div class="flow-main">
        <strong>${escapeHtml(title)}</strong>
        ${step.documentStage ? `<span class="flow-meta">文档阶段：${escapeHtml(step.documentStage)}</span>` : ""}
        ${step.operation.category === "lab" ? '<span class="flow-meta">实验室环境类（底色表示类别，不代表报错）</span>' : ""}
        ${title !== step.operation.name ? `<span class="flow-meta">使用能力：${escapeHtml(step.operation.name)}</span>` : ""}
        <code>${escapeHtml(step.operation.meta_operation_id)}</code>
        ${parameterSummary ? `<span class="flow-params">${escapeHtml(parameterSummary)}</span>` : ""}
        ${deferredBindings.length ? `<details class="flow-interface-bindings"><summary>外部接口待就绪（无需填写内部编号）</summary><span class="flow-params">${escapeHtml(formatParameterSummary(Object.fromEntries(deferredBindings)))}</span></details>` : ""}
        <span class="flow-meta">${escapeHtml(message)}</span>
      </div>
      ${physicalStage ? "" : `<button class="flow-remove" data-id="${escapeHtml(step.id)}" title="移除">×</button>`}
    </li>`;
}

function formatParameterSummary(params) {
  const labels = {
    inspection_item: "检测内容",
    target_count: "数量",
    source_object_id: "来源容器编号",
    target_object_id: "目标容器编号",
    source_object_name: "来源容器",
    target_object_name: "目标容器",
    volume_ml: "移液体积",
    sample_count: "样品数",
    volume_each: "单份体积",
    sample_volume: "样品体积",
    destination_floor: "目标楼层",
    timing: "执行时序",
    target_type: "目标类型",
    target_device: "目标设备",
    source_location_id: "起始位置",
    target_location_id: "目标位置",
    source_station: "起始工位",
    target_station: "目标工位",
    location_id: "操作位置",
    temperature_c: "目标温度",
    duration_seconds: "持续时间",
    speed_rpm: "转速",
    method: "处理方式",
    heater_id: "加热设备",
    mixer_id: "混匀设备",
    container_type: "容器",
    transport_link_id: "运输链路"
  };
  const values = Object.entries(params || {}).filter(([, value]) => {
    return value !== null && value !== undefined && value !== "" &&
      (!Array.isArray(value) || value.length > 0);
  });
  return values.map(([key, value]) => {
    let display = Array.isArray(value) ? value.join("、") : value && typeof value === "object"
      ? value.result_ref ? `前序反馈 ${value.result_ref}` : value.resource_ref ? `待绑定 ${value.resource_ref}` : value.parameter_ref ? `待补充 ${value.parameter_ref}` : JSON.stringify(value)
      : String(value);
    if (key === "volume_ml") display = `${display} mL`;
    if ((key === "target_count" || key === "sample_count") && /^\d+$/.test(display)) {
      display = `${display}份`;
    }
    if (key === "target_type" && display === "instrument") display = "仪器";
    if (key === "target_device" && display === "instrument_pending_assignment") display = "仪器待分配";
    if (key === "timing" && display === "before_test") display = "检测前";
    if (key === "timing" && display === "after_test") display = "检测后";
    return `${labels[key] || key}：${display}`;
  }).join(" · ");
}

function renderIntentSummary() {
  const parameters = latestSemanticMessage?.parameters || {};
  const sourceLabels = {
    history: "历史语义记录",
    local: "自然语言本地提取",
    local_api: "自然语言编排接口",
    local_json: "本地解析结果 JSON",
    document: "委托单文档识别",
    live: "实时 MQTT 回包"
  };
  const sourceChips = latestSemanticMessage
    ? [`<span class="chip">来源：${sourceLabels[latestSemanticSource.type] || latestSemanticSource.type}</span>`]
    : [];
  const parameterChips = Object.entries(parameters).map(([key, field]) =>
    `<span class="chip">${escapeHtml(semanticFieldText(key, field))}</span>`
  );
  const clarification = latestSemanticMessage?.clarification || {};
  const missingChips = (clarification.missingFields || []).map((field) =>
    `<span class="chip chip-warning">缺少字段：${escapeHtml(field)}</span>`
  );
  const questionChips = (clarification.questions || []).map((question) =>
    `<span class="chip chip-warning">待补充：${escapeHtml(question)}</span>`
  );
  const analysisChips = (lastAnalysis?.factors || []).map((factor) =>
    `<span class="chip chip-analysis">${escapeHtml(factor)}</span>`
  );
  const decisionChips = lastAnalysis && !lastAnalysis.matched
    ? [`<span class="chip chip-warning">编排结论：${escapeHtml(lastAnalysis.message)}</span>`]
    : [];
  const chips = [
    ...sourceChips,
    ...parameterChips,
    ...missingChips,
    ...questionChips,
    ...analysisChips,
    ...decisionChips
  ];
  $("intent-summary").innerHTML = chips.length
    ? chips.join("")
    : '<span class="chip muted">等待 MQTT 返回预处理字段</span>';

  if (isDocumentPlan()) $("intent-state").textContent = latestConditionalWorkflow.clarifications.length ? "实验草案待补充" : "已生成实验草案";
  else if (latestConditionalWorkflow) $("intent-state").textContent = lastAnalysis?.matched ? "逻辑流程已生成" : "实验草案待补充";
  else if (semanticResultStale) $("intent-state").textContent = "预处理结果已过期";
  else if (!latestSemanticMessage) $("intent-state").textContent = "等待预处理";
  else if (latestSemanticMessage.status === "failed") $("intent-state").textContent = "预处理失败";
  else if (clarification.needed) $("intent-state").textContent = "需要补充信息";
  else if (latestSemanticSource.type === "live" && latestSemanticMessage.workflowId && !latestPlannerMessage) $("intent-state").textContent = "等待同事B编排";
  else if (lastAnalysis?.matched) $("intent-state").textContent = "已生成元操作流程";
  else if (lastAnalysis) $("intent-state").textContent = "当前任务不可编排";
  else $("intent-state").textContent = "预处理完成";
}

function resetExecutionState() {
  executionRecords = [];
  executionRun = {
    status: "not_started",
    started_at: null,
    finished_at: null
  };
}

function syncExecutionRecords() {
  executionRecords = workflow.map((step) => {
    const existing = executionRecords.find((record) => record.step_id === step.id);
    return existing || {
      step_id: step.id,
      meta_operation_id: step.operation.meta_operation_id,
      name: OperationDisplay.describe({ capabilityName: step.operation.name, label: step.callLabel,
        display: step.callDisplay, bindings: step.inputBindings || step.params, parameters: latestConditionalWorkflow?.parameters }).title,
      capability_name: step.operation.name,
      category: step.operation.category,
      status: "pending",
      started_at: null,
      finished_at: null,
      duration_ms: null,
      key_data: formatParameterSummary(step.params) || "暂无关键参数"
    };
  });
}

function simulateExecution() {
  if (latestConditionalWorkflow) {
    showToast("条件流程的操作卡片仅供编辑，尚未接入执行运行器");
    return;
  }
  if (!workflow.length) {
    showToast("请先生成任务流程");
    return;
  }
  const validation = validateWorkflow();
  if (!validation.semanticReady) {
    showToast("语义校验未通过，不能模拟执行");
    return;
  }

  const finishTime = Date.now();
  const baseTime = finishTime - workflow.length * 1200;
  executionRun = {
    status: "simulation_completed",
    started_at: new Date(baseTime).toISOString(),
    finished_at: new Date(finishTime).toISOString()
  };
  executionRecords = workflow.map((step, index) => {
    const startedAt = baseTime + index * 1200;
    const durationMs = 800 + index * 100;
    return {
      step_id: step.id,
      meta_operation_id: step.operation.meta_operation_id,
      name: step.operation.name,
      category: step.operation.category,
      status: "simulated_success",
      started_at: new Date(startedAt).toISOString(),
      finished_at: new Date(startedAt + durationMs).toISOString(),
      duration_ms: durationMs,
      key_data: formatParameterSummary(step.params) ||
        `内部小操作：${step.operation.internal_operations.length}项`
    };
  });
  renderAll();
  activateTab("status");
  showToast("模拟执行完成，未向真实设备发送指令");
}

function formatTimestamp(value) {
  if (!value) return "--";
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

function createTaskHandoff(validation) {
  const locationKeys = [
    "source_location_id", "target_location_id", "location_id", "source_station", "target_station"
  ];
  const referencedLocationIds = new Set();
  workflow.forEach((step) => {
    locationKeys.forEach((key) => {
      if (step.params?.[key]) referencedLocationIds.add(step.params[key]);
    });
  });
  return {
    task_id: taskId,
    source_text: $("intent-input").value,
    semantic_preprocessing: latestSemanticMessage,
    semantic_source: latestSemanticSource,
    spatial_context: {
      map_id: spatialLocationLibrary?.map_id || null,
      coordinate_frame: spatialLocationLibrary?.coordinate_frame || null,
      building: spatialLocationLibrary?.building || null,
      locations: [...referencedLocationIds]
        .map((id) => spatialIndex.get(id) || { id, status: "unregistered" }),
      transport_links: spatialLocationLibrary?.transport_links || []
    },
    operation_sequence: workflow.map((step, index) => ({
      order: index + 1,
      meta_operation_id: step.operation.meta_operation_id,
      name: step.operation.name,
      category: step.operation.category,
      params: step.params,
      internal_operation_tree: step.operation.internal_operations.map((operation, atomIndex) => ({
        order: atomIndex + 1,
        capability_id: operation.capability_id,
        name: operation.name,
        execution_policy: operation.execution_policy
      })),
      physical_requirements: step.operation.physical_requirements
    })),
    semantic_validation: validation.semanticReady ? "pass" : "blocked",
    physical_validation: validation.physicalReady ? "pass" : "pending",
    execution_mode: "simulation_only",
    execution_run: executionRun,
    execution_records: executionRecords,
    structured_experiment_result: buildStructuredExperimentResult(validation)
  };
}

function renderExecutionStatus(validation) {
  if (!workflow.length) {
    $("tab-status").innerHTML = '<div class="empty">生成任务流程后显示逐步执行状态与记录</div>';
    return;
  }

  const runStatus = isDocumentPlan() ? "文档草案 · 未执行" : executionRun.status === "simulation_completed"
    ? "模拟执行完成"
    : "等待模拟执行";
  $("tab-status").innerHTML = `
    <div class="status-card execution-summary">
      <strong>当前任务：${escapeHtml(taskId)}</strong>
      <div class="status-line"><span>任务状态</span><span class="${executionRun.status === "simulation_completed" ? "success" : "warning"}">${runStatus}</span></div>
      <div class="status-line"><span>语义校验</span><span class="${validation.semanticReady ? "success" : "warning"}">${validation.semanticReady ? "通过" : "已阻止"}</span></div>
      <div class="status-line"><span>物理校验</span><span class="${validation.physicalReady ? "success" : "warning"}">${validation.physicalReady ? "通过" : "等待真实环境确认"}</span></div>
      <div class="status-line"><span>任务开始</span><span>${escapeHtml(formatTimestamp(executionRun.started_at))}</span></div>
      <div class="status-line"><span>任务完成</span><span>${escapeHtml(formatTimestamp(executionRun.finished_at))}</span></div>
    </div>
    <div class="execution-records">
      ${executionRecords.map((record, index) => `
        <article class="execution-record record-${escapeHtml(record.category)}">
          <div class="record-head">
            <span class="record-index">${index + 1}</span>
            <strong>${escapeHtml(record.name)}</strong>
            <span class="record-badge ${record.status === "simulated_success" ? "done" : "pending"}">
              ${record.status === "simulated_success" ? "模拟完成" : "待执行"}
            </span>
          </div>
          <div class="record-data"><span>开始时间</span><b>${escapeHtml(formatTimestamp(record.started_at))}</b></div>
          <div class="record-data"><span>完成时间</span><b>${escapeHtml(formatTimestamp(record.finished_at))}</b></div>
          <div class="record-data"><span>耗时</span><b>${record.duration_ms === null ? "--" : `${record.duration_ms} ms`}</b></div>
          <div class="record-key-data"><span>关键数据</span><p>${escapeHtml(record.key_data)}</p></div>
        </article>`).join("")}
    </div>`;
}

function buildStructuredExperimentResult(validation) {
  const allParams = workflow.map((step) => step.params || {});
  const pickFirst = (...keys) => {
    for (const params of allParams) {
      for (const key of keys) {
        const value = params[key];
        if (value !== null && value !== undefined && value !== "") return value;
      }
    }
    return null;
  };
  const instrumentOperations = workflow.filter((step) => step.operation.category === "instrument");
  return {
    task_id: taskId,
    result_status: executionRun.status === "simulation_completed"
      ? "simulation_completed_waiting_device_data"
      : "not_executed",
    sample: {
      count: pickFirst("target_count", "sample_count"),
      volume_each: pickFirst("volume_each", "sample_volume")
    },
    destination: {
      floor: pickFirst("destination_floor")
    },
    execution: {
      semantic_validation: validation.semanticReady ? "pass" : "blocked",
      physical_validation: validation.physicalReady ? "pass" : "pending",
      started_at: executionRun.started_at,
      finished_at: executionRun.finished_at
    },
    instrument_results: instrumentOperations.map((step) => ({
      meta_operation_id: step.operation.meta_operation_id,
      device: step.params.target_device || "pending_assignment",
      status: "waiting_real_device_data",
      measurements: null
    }))
  };
}

function renderStructuredResults(validation) {
  const result = buildStructuredExperimentResult(validation);
  const instrumentResults = result.instrument_results.length
    ? result.instrument_results.map((item, index) => `
        <article class="instrument-result">
          <div><span>仪器任务 ${index + 1}</span><b>${escapeHtml(item.device === "pending_assignment" || item.device === "instrument_pending_assignment" ? "仪器待分配" : item.device)}</b></div>
          <div><span>数据状态</span><b class="warning">等待真实设备回传</b></div>
          <div><span>测量数据</span><b>--</b></div>
        </article>`).join("")
    : '<div class="empty compact-empty">当前流程中没有检测仪器元操作</div>';

  $("tab-results").innerHTML = `
    <div class="result-overview">
      <div><span>结果状态</span><b>${executionRun.status === "simulation_completed" ? "模拟流程完成" : "尚未执行"}</b></div>
      <div><span>样品数量</span><b>${result.sample.count ?? "--"}</b></div>
      <div><span>单份体积</span><b>${escapeHtml(result.sample.volume_each ?? "--")}</b></div>
      <div><span>目标楼层</span><b>${escapeHtml(result.destination.floor ?? "--")}</b></div>
    </div>
    <h3 class="result-subtitle">仪器检测结果</h3>
    ${instrumentResults}
    <p class="simulation-note">当前为模拟模式，只记录流程和参数，不生成虚假的 VD10 测量值。</p>
  `;
}

function activateTab(name) {
  document.querySelectorAll(".tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.tab === name);
  });
  document.querySelectorAll(".tab-content").forEach((panel) => {
    panel.hidden = panel.id !== `tab-${name}`;
  });
}

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.remove("show"), 1800);
}

window.getAgentHarnessInput = () => {
  if (!latestConditionalWorkflow || !latestReasoningTrace) throw new Error("请先生成流程或应用实验文档。");
  if (localPlanningInProgress) throw new Error("正在生成流程，请等待本次编排完成后再审查。");
  if (conditionalEditorDirty) throw new Error(isDocumentPlan() ? "卡片已修改，请重新应用文档后审查，避免提交旧流程。" : "卡片已修改，请先重新生成完整条件流程；不会将旧图当作当前卡片提交。");
  if (latestConditionalInputText !== $("intent-input").value.trim()) throw new Error("输入已修改，请先重新编排后再审查；尚未填完的实验参数不影响审查。");
  const plan = latestConditionalWorkflow;
  if (isDocumentPlan()) {
    if (!plan.review_snapshot) throw new Error("请重新应用文档以获取审查快照。");
    return JSON.parse(JSON.stringify({task:latestConditionalInputText,
      workflow:{...plan.review_snapshot,parameters:plan.parameters}}));
  }
  return JSON.parse(JSON.stringify({task: $("intent-input").value.trim(), workflow: plan}));
};

window.getOfflineEvaluationInput = () => {
  if (isDocumentPlan()) throw new Error("文档草案不参与预设场景执行对照。");
  if (!latestPlannerMessage) throw new Error("请先生成编排结果");
  if (conditionalEditorDirty) throw new Error("当前为手工编辑草案，实时校验结果见流程区；原始条件流程未自动重建，不能直接用于原计划的执行对照。");
  if (semanticResultStale) throw new Error("输入已修改，请先更新编排结果再验证");
  const saved = latestPlannerMessage.offlinePlannerInput;
  if (saved?.original_text && saved.original_text.trim() !== $("intent-input").value.trim()) {
    throw new Error("当前输入与编排结果不一致，请先重新编排");
  }
  return JSON.parse(JSON.stringify({ kind: "offline_plan_input", version: 1,
    ...(saved || { planner_result: latestPlannerMessage }) }));
};

document.getElementById("offline-export-plan")?.addEventListener("click", () => {
  if (!latestPlannerMessage) return showToast("请先生成编排结果");
  let payload;
  try { payload = window.getOfflineEvaluationInput(); }
  catch (error) { return showToast(error.message); }
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "offline-plan-input.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

initialize();
