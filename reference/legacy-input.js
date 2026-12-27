// Retired input planner and diagrams. Reference tests only, never loaded by index.html.
async function generateWorkflowFromPreprocessing() {
  const text = $("intent-input").value.trim();
  if (isDocumentPlan()) {
    if (text === latestConditionalInputText) return DocumentDraft.submit();
    if (!text || !confirm("改用当前文字重新编排？将退出文档草案，未保存的修改会被替换。")) return;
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

  const isMqttSemanticResult = latestSemanticSource.type === "live" &&
    typeof latestSemanticMessage?.workflowId === "string" &&
    typeof latestSemanticMessage?.msgId === "string";
  if (isMqttSemanticResult) {
    if (latestPlannerMessage) {
      receivePlannerResult(latestPlannerMessage, "同事B通过MQTT返回");
    } else {
      lastAnalysis = { matched: false, message: "预处理已完成，正在等待同事B返回元操作链。", factors: [] };
      renderAll();
      showToast(lastAnalysis.message);
    }
    return;
  }
  if (localPlanningInProgress) return;

  const plannerMode = $("planner-mode")?.value || "deepseek";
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
  lastAnalysis = {
    matched: false,
    message: plannerMode === "rules"
      ? "正在通过本地规则与场景模板生成流程..."
      : `正在通过${plannerMode === "deepseek" ? "AI智能编排" : "本地规则编排（离线）"}生成逻辑计划...`,
    factors: []
  };
  renderAll();
  let allowKeywordFallback = false;
  try {
    if (plannerMode === "rules") {
      const selectionResponse = await fetch("/api/planner/resolve", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({text, scenario_id: $("planner-scenario")?.value || "auto"})
      });
      const selection = await selectionResponse.json();
      if (!selectionResponse.ok) throw new Error(selection.detail || "场景解析失败");
      if (selection.reason === "ambiguous") throw new Error(selection.message);
      const explicitScene = $("planner-scenario")?.value && $("planner-scenario").value !== "auto";
      if (selection.status === "resolved" && (selection.engine === "conditional" || explicitScene || selection.ui?.parameter_mode === "resolved_text")) {
        await generateIntelligentPlan(text, "deterministic", selection);
        return;
      }
      allowKeywordFallback = true;
      const response = await fetch("/api/v1/planning/from-text", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
      if (result.preprocessing) {
        receiveSemanticParameters(result.preprocessing, { type: "local_api" });
      }
      receivePlannerResult(result, "本地规则编排（关键词匹配）");
    } else {
      await generateIntelligentPlan(text, plannerMode);
    }
  } catch (error) {
    if (plannerMode === "rules" && allowKeywordFallback) {
      showToast(`后端规则编排不可用，已切换到前端降级规则：${error.message || error}`);
      generateWorkflowLocally();
    } else {
      workflow = [];
      lastAnalysis = { matched: false, message: `编排请求失败：${error.message || error}`, factors: [] };
      renderAll();
      showToast(lastAnalysis.message);
    }
  } finally {
    localPlanningInProgress = false;
    $("parse-intent").disabled = false;
  }
}

function buildLocalPreprocessing(text) {
  const parameters = {
    test_item_description: { type: "string", value: text }
  };
  const countMap = { 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10 };
  const countMatch = text.match(/(\d+|一|二|两|三|四|五|六|七|八|九|十)\s*(?:份|个|台)/);
  if (countMatch) {
    parameters.sample_count = {
      type: "number",
      value: Number(countMatch[1]) || countMap[countMatch[1]],
      unit: "份"
    };
  }

  const volumeMatch = text.match(/(?:每份|最低(?:送检)?(?:体积)?|至少)?\s*(\d+(?:\.\d+)?)\s*(mL|ml|毫升)/i);
  if (volumeMatch) {
    parameters.sample_volume_requirement = {
      type: "number",
      value: Number(volumeMatch[1]),
      unit: "mL"
    };
  }

  if (/静置|无需(?:摇匀|混匀|震荡|振荡)|不需要(?:摇匀|混匀|震荡|振荡)/.test(text)) {
    parameters.mixing_requirement = { type: "string", value: "静置" };
  } else {
    const mixingMatch = text.match(/(摇匀|混匀|震荡|振荡)/);
    if (mixingMatch) parameters.mixing_requirement = { type: "string", value: mixingMatch[1] };
  }

  const instrumentMatch = text.match(/(?:使用|采用|携带|配套|装入|用|盛装(?:于|到)?)[^，。；]*(试管|烧杯|样品瓶|离心管|加热器|加热设备|摇床|混匀仪|微波炉)/);
  if (instrumentMatch) {
    parameters.instrument_requirement = { type: "string", value: instrumentMatch[1] };
  }
  if (/VD10/i.test(text)) parameters.target_device = { type: "string", value: "VD10" };

  const temperatureMatch = text.match(/(?:温度(?:为|设为|设置为|到|至)?|加热(?:到|至))\s*(\d+(?:\.\d+)?)\s*(?:°C|℃|度|°)/i);
  if (temperatureMatch) {
    parameters.temperature_c = { type: "number", value: Number(temperatureMatch[1]), unit: "°C" };
  }
  const processDurationMatch = text.match(/(?:持续|保持)\s*(\d+(?:\.\d+)?)\s*(秒钟?|分钟|小时|secs?|seconds?|mins?|minutes?|hrs?|hours?|s|h)/i);
  if (processDurationMatch) {
    const seconds = durationToSeconds(processDurationMatch[1], processDurationMatch[2]);
    parameters.process_duration_seconds = { type: "number", value: seconds, unit: "s" };
  }
  const holdDurationMatch = text.match(/静置(?:时间为|持续|保持)?\s*(\d+(?:\.\d+)?)\s*(秒钟?|分钟|小时|secs?|seconds?|mins?|minutes?|hrs?|hours?|s|h)/i);
  if (holdDurationMatch) {
    parameters.hold_duration_seconds = {
      type: "number",
      value: durationToSeconds(holdDurationMatch[1], holdDurationMatch[2]),
      unit: "s"
    };
  }
  const mixingDurationMatch = text.match(/(?:摇匀|混匀|震荡|振荡)(?:时间为|持续|保持)?\s*(\d+(?:\.\d+)?)\s*(秒钟?|分钟|小时|secs?|seconds?|mins?|minutes?|hrs?|hours?|s|h)/i);
  if (mixingDurationMatch) {
    parameters.mixing_duration_seconds = {
      type: "number",
      value: durationToSeconds(mixingDurationMatch[1], mixingDurationMatch[2]),
      unit: "s"
    };
  }
  const speedMatch = text.match(/(\d+(?:\.\d+)?)\s*(?:rpm|转每分钟|转\/分)/i);
  if (speedMatch) parameters.mixing_speed_rpm = { type: "number", value: Number(speedMatch[1]), unit: "rpm" };

  const floorMatch = text.match(/(?:送到|送至|搬到|运到|前往|到)\s*(\d+|一|二|两|三|四|五|六|七|八|九|十)\s*(?:楼|层)/);
  if (floorMatch) {
    parameters.destination_floor = {
      type: "string",
      value: `${Number(floorMatch[1]) || countMap[floorMatch[1]] || floorMatch[1]}楼`
    };
  }

  const isSampleTask = /送检|检测|测试|分析/.test(text) &&
    !(/查询|查看|读取|检索/.test(text) && /结果|报告|数据/.test(text));
  const requiredFields = isSampleTask
    ? ["mixing_requirement", "sample_volume_requirement", "instrument_requirement"]
    : [];
  const missingFields = requiredFields.filter((key) => !parameters[key]);
  const questionMap = {
    mixing_requirement: "请补充样品需要静置、摇匀、混匀还是震荡。",
    sample_volume_requirement: "请补充每份或最低送检样品体积。",
    instrument_requirement: "请补充样品使用的容器或配套仪器，例如试管。"
  };
  return {
    type: "local_preprocessing",
    status: "success",
    originalText: text,
    parameters,
    clarification: {
      needed: missingFields.length > 0,
      missingFields,
      questions: missingFields.map((key) => questionMap[key])
    },
    timestamp: Date.now()
  };
}

function durationToSeconds(value, unit) {
  const normalized = String(unit).toLowerCase();
  const multiplier = ["分钟", "min", "mins", "minute", "minutes"].includes(normalized)
    ? 60
    : (["小时", "h", "hr", "hrs", "hour", "hours"].includes(normalized) ? 3600 : 1);
  return Math.round(Number(value) * multiplier);
}

function semanticValue(...keys) {
  const parameters = latestSemanticMessage?.parameters || {};
  for (const key of keys) {
    const field = parameters[key];
    if (field === undefined || field === null) continue;
    if (typeof field === "object" && Object.hasOwn(field, "value")) return field.value;
    return field;
  }
  return null;
}

function librarySupports(pattern) {
  return metaOperations.some((operation) => pattern.test(
    `${operation.name} ${operation.description} ${operation.meta_operation_id}`
  ));
}

function checkCapabilityCoverage(text) {
  const reasons = [];
  const description = String(semanticValue("test_item_description") || "");
  const mixing = String(semanticValue("mixing_requirement") || "");
  const planningText = `${text} ${description}`;

  if (/加热|升温|恒温|温度\s*(?:为|到|至)?\s*\d+/i.test(planningText) &&
      !librarySupports(/加热|升温|恒温|温控/)) {
    reasons.push("元操作能力库中没有加热或温控实验能力");
  }
  if (/摇匀|混匀|震荡|振荡/.test(mixing) && !librarySupports(/摇匀|混匀|震荡|振荡/)) {
    reasons.push(`元操作能力库无法满足样品处理要求：${mixing}`);
  }
  if (/加热|升温|恒温/.test(planningText)) {
    if (semanticValue("temperature_c") === null && !/\d+(?:\.\d+)?\s*(?:°C|℃|度|°)/i.test(planningText)) {
      reasons.push("加热操作缺少目标温度");
    }
  }
  const rawVolume = semanticValue("sample_volume_requirement", "sample_volume", "volume_each");
  const volume = Number(rawVolume);
  if (rawVolume !== null && Number.isFinite(volume) && volume <= 0) reasons.push("样品体积必须大于 0");
  return reasons;
}

async function generateIntelligentPlan(text, modelMode, resolvedSelection = null) {
  const resolution = resolvedSelection ? null : await fetch("/api/planner/resolve", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, scenario_id: $("planner-scenario")?.value || "auto" })
  });
  const selected = resolvedSelection || await resolution.json();
  if (resolution && !resolution.ok) throw new Error(selected.detail || "场景解析失败");
  if (selected.status !== "resolved") throw new Error(`${selected.message} 可选：${(selected.candidates || []).map(item => item.name).join("、")}。请在智能规划选项中选择。`);
  const liquidScene = selected.ui?.parameter_mode === "resolved_text";
  const semanticText = String(latestSemanticMessage?.originalText || "").trim();
  const supplement = latestSemanticSource.type === "clarification" && semanticText && text.startsWith(`${semanticText}\n补充信息：`)
    ? text.slice(semanticText.length + "\n补充信息：".length) : "";
  const confirmedDevice = /(?:目标)?(?:仪器|设备)[^，。；\n]*VD10|VD10[^，。；\n]*(?:仪器|设备)/i.test(supplement) ? "VD10" : null;
  const currentSemanticMatches = latestSemanticMessage &&
    ((!semanticResultStale && text === semanticText) || Boolean(supplement));
  const inlineSampleId = text.match(/(?:样品(?:编号|ID)|sample[_ -]?id)\s*(?:为|是|[:：=])?\s*([A-Za-z0-9_-]+)/i)?.[1] || "";
  const sampleId = String(inlineSampleId || (currentSemanticMatches ? semanticValue("sample_id") : null) || "").trim();
  const handoffConfirmed = Boolean($("planner-handoff-confirmed")?.checked);
  const inlineOperator = text.match(/(?:操作员|operator)\s*(?:为|是|[:：=])\s*([^\s，。；,;]+)/i)?.[1] || "";
  const operator = String(inlineOperator || (currentSemanticMatches ? semanticValue("operator") : null) || "").trim();
  const readResults = $("planner-read-results")?.checked !== false;
  if (selected.ui?.handoff_required && !handoffConfirmed) throw new Error("请明确勾选“样品交接已确认”");

  const requestedTests = currentSemanticMatches ? String(semanticValue("requested_tests") || "")
    .split(/[；;、]/).map((item) => item.trim()).filter(Boolean) : [];
  const sampleCount = Number(currentSemanticMatches ? semanticValue("sample_count") : null);
  const sampleVolume = Number(currentSemanticMatches ? semanticValue("sample_total_volume", "sample_volume_requirement") : null);
  const taskIntent = {
    source: latestInputSource,
    requested_tests: requestedTests,
    sample_count: Number.isInteger(sampleCount) && sampleCount > 0 ? sampleCount : null,
    sample_volume_ml: Number.isFinite(sampleVolume) && sampleVolume > 0 ? sampleVolume : null,
    target_device: currentSemanticMatches ? (confirmedDevice || semanticValue("target_device") || null) : null,
    missing_fields: currentSemanticMatches ? (latestSemanticMessage.clarification?.missingFields || []).filter((field) => !(field === "target_device" && confirmedDevice)) : []
  };
  const workflowId = currentSemanticMatches && latestSemanticMessage.workflowId
    ? latestSemanticMessage.workflowId
    : `wf_ui_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
  const response = await fetch("/api/planner/plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      scenario_id: selected.scenario_id,
      knowledge_mode: "demo",
      model_mode: modelMode,
      workflow_id: workflowId,
      text,
      task_intent: liquidScene ? { source: latestInputSource } : taskIntent,
      parameters: liquidScene ? {} : {
        sample_id: sampleId || null,
        handoff_confirmed: handoffConfirmed,
        operator: operator || null
      },
      read_results: selected.ui?.read_results ?? readResults,
      measurement_repeats: 1
    })
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);

  const issues = Array.isArray(result.issues) ? result.issues : [];
  if (result.workflow_definition) {
    receivePlannerResult({
      status: result.status === "logical_pass" ? "success" : "failed",
      workflow_definition: result.workflow_definition,
      offlinePlannerInput: { original_text: text, planner_result: result },
      warnings: issues.map(formatPlannerIssue).filter(Boolean),
      plannerMetadata: { reasoningTrace: result.reasoning_trace || null }
    }, "通用条件流程编排接口");
    return;
  }
  if (result.status !== "logical_pass") {
    const message = issues.map(formatPlannerIssue).filter(Boolean).join("；") ||
      `规划未通过：${result.status || "unknown"}`;
    receivePlannerResult({
      status: "failed",
      warnings: [message],
      plannerMetadata: { reasoningTrace: result.reasoning_trace || null }
    }, "智能逻辑规划接口");
    return;
  }

  const steps = Array.isArray(result.steps) ? result.steps : [];
  const normalized = {
    type: "planner_result",
    offlinePlannerInput: { original_text: text, planner_result: result },
    status: "success",
    workflowId: result.workflow_id || workflowId,
    operationChain: {
      contractVersion: "1.0.0",
      planId: result.plan_id,
      capabilityLibrary: {
        id: result.knowledge?.source_library_id,
        version: result.knowledge?.source_library_version,
        checksum: result.knowledge?.source_library_checksum || result.reasoning_trace?.capability_library?.checksum || (result.knowledge?.sha256 ? `sha256:${result.knowledge.sha256}` : "")
      },
      operations: steps.map((step, index) => ({
        stepId: step.step_id,
        sequence: index + 1,
        metaOperationId: step.operation_id,
        metaOperationVersion: step.operation_version,
        arguments: step.parameters || {},
        dependsOn: step.depends_on || []
      }))
    },
    plannerMetadata: {
      schemaVersion: result.schema_version,
      modelRuntime: result.generation?.runtime,
      model: result.generation?.model,
      networkInference: result.generation?.network_inference,
      orderRepaired: result.generation?.order_repaired,
      physicalStatus: result.physical_status,
      executionAllowed: result.execution_allowed,
      reasoningTrace: result.reasoning_trace || null,
      issues
    }
  };
  receivePlannerResult(
    normalized,
    modelMode === "deepseek" ? "AI智能编排" : "本地规则编排（场景模板）"
  );
  if (lastAnalysis?.matched) {
    lastAnalysis.factors.push(`模型运行时：${result.generation?.runtime || modelMode}`);
    lastAnalysis.factors.push(`物理状态：${result.physical_status || "not_evaluated"}`);
    renderAll();
  }
}

function formatPlannerIssue(issue) {
  if (!issue || typeof issue !== "object") return "";
  const details = [
    ...(Array.isArray(issue.items) ? issue.items : []),
    ...(Array.isArray(issue.fields) ? issue.fields.map((item) => `缺少字段 ${item}`) : []),
    ...(Array.isArray(issue.checks) ? issue.checks.map((item) => `校验失败 ${item}`) : []),
    ...(Array.isArray(issue.errors) ? issue.errors : [])
  ];
  return [issue.message, ...details].filter(Boolean).join("：");
}

function generateWorkflowLocally() {
  const text = $("intent-input").value.trim();
  workflow = [];
  resetExecutionState();

  if (!text) {
    lastAnalysis = { matched: false, message: "没有输入总体意图。", factors: [] };
    renderAll();
    showToast("请输入总体操作意图");
    return;
  }

  if (!latestSemanticMessage || semanticResultStale ||
      text !== String(latestSemanticMessage.originalText || "").trim()) {
    receiveSemanticParameters(buildLocalPreprocessing(text), { type: "local" });
  }
  if (latestSemanticMessage.status === "failed") {
    lastAnalysis = { matched: false, message: "上游语义预处理失败。", factors: [] };
    renderAll();
    showToast(lastAnalysis.message);
    return;
  }
  if (latestSemanticMessage.clarification?.needed) {
    const questions = latestSemanticMessage.clarification.questions || [];
    lastAnalysis = {
      matched: false,
      message: questions.length ? questions.join("；") : "预处理字段不完整，暂不能生成流程。",
      factors: []
    };
    renderAll();
    showToast("预处理字段不完整，请先补充信息");
    return;
  }

  const coverageIssues = checkCapabilityCoverage(text);
  if (coverageIssues.length) {
    lastAnalysis = { matched: false, message: coverageIssues.join("；"), factors: [] };
    renderAll();
    showToast(`任务不可编排：${coverageIssues[0]}`);
    return;
  }

  const parameterText = Object.values(latestSemanticMessage.parameters || {}).map((field) => {
    return typeof field === "object" && field !== null && Object.hasOwn(field, "value")
      ? `${field.value}${field.unit || ""}`
      : String(field ?? "");
  }).join(" ");
  parseIntent(`${text} ${parameterText}`, latestSemanticMessage);
}

function appendFloorTransport(destinationFloor, targetCount, timing) {
  appendMetaOperation("lab.meta.cross_zone_transport", {
    source: "总体意图匹配",
    evidence: [
      destinationFloor ? `识别到跨楼层目标：${destinationFloor}` : "识别到跨楼层转运要求",
      timing === "after_test" ? "识别到时序要求：检测完成后转运" : "识别到时序要求：检测前转运"
    ],
    params: {
      destination_floor: destinationFloor,
      sample_count: targetCount,
      timing,
      transport_link_id: destinationFloor === "3楼"
        ? "lab.transport.elevator_floor1_to_floor3"
        : null,
      source_location_id: destinationFloor === "3楼"
        ? "lab.location.elevator_lobby_floor1"
        : null,
      target_location_id: destinationFloor === "3楼"
        ? "lab.location.elevator_lobby_floor3"
        : null
    }
  });
}

function appendInstrumentDelivery(targetCount, destinationFloor) {
  appendMetaOperation("lab.meta.transfer_sample_by_agv", {
    source: "总体意图匹配",
    evidence: ["需要通过AGV将样品送到目标仪器工位"],
    params: {
      target_count: targetCount,
      destination_floor: destinationFloor,
      target_type: "instrument",
      source_station: DEFAULT_CHECKIN_LOCATION,
      target_station: DEFAULT_VD10_LOCATION
    }
  });
}

function parseIntent(rawText, semanticMessage = null) {
  const text = rawText.trim();
  workflow = [];
  taskId = createId("task");
  resetExecutionState();

  if (!text) {
    lastAnalysis = { matched: false, message: "没有输入总体意图。", factors: [] };
    renderAll();
    showToast("请输入总体操作意图");
    return;
  }

  const countMatch = text.match(/(\d+|一|二|两|三|四|五|六|七|八|九|十)\s*(?:份|个|台)/);
  const countMap = { 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10 };
  const semanticCount = Number(semanticValue("sample_count", "target_count", "sampleCount", "targetCount"));
  const targetCount = Number.isFinite(semanticCount) && semanticCount > 0
    ? semanticCount
    : (countMatch ? (Number(countMatch[1]) || countMap[countMatch[1]] || 1) : 1);
  const volumeMatch = text.match(/(\d+(?:\.\d+)?)\s*(ml|毫升)/i);
  const semanticVolume = semanticValue(
    "volume_each", "sample_volume", "sample_volume_requirement", "sampleVolume"
  );
  const semanticVolumeField = semanticMessage?.parameters?.sample_volume_requirement ||
    semanticMessage?.parameters?.sample_volume || semanticMessage?.parameters?.volume_each;
  const semanticVolumeUnit = semanticVolumeField?.unit || "ml";
  const volumeEach = semanticVolume !== null
    ? `${semanticVolume}${semanticVolumeUnit}`
    : (volumeMatch ? `${volumeMatch[1]}ml` : null);
  const floorMatch = text.match(/(?:送到|送至|搬到|运到|前往|到)\s*(\d+|一|二|两|三|四|五|六|七|八|九|十)\s*(?:楼|层)/);
  const semanticFloor = semanticValue("destination_floor", "target_floor", "destinationFloor");
  const inferredVd10Floor = /VD10/i.test(text) && /送到|送入|搬运|转运|放到|放入|送检/.test(text)
    ? spatialIndex.get(DEFAULT_VD10_LOCATION)?.floor
    : null;
  const destinationFloor = semanticFloor
    ? String(semanticFloor).replace(/(?:楼|层)?$/, "楼")
    : (floorMatch
      ? `${Number(floorMatch[1]) || countMap[floorMatch[1]] || floorMatch[1]}楼`
      : (inferredVd10Floor || (/楼上/.test(text) ? "楼上" : (/楼下/.test(text) ? "楼下" : null))));
  const factors = [];

  const mentionsSample = /样品|试样|样本/.test(text) || semanticVolume !== null;
  const mentionsSplit = /分成|分为|分装|等分/.test(text);
  const mentionsDeliver = /送到|送入|搬运|转运|放到|放入/.test(text);
  const mentionsVD10 = /vd10/i.test(text);
  const mentionsTest = /检测|测试|分析/.test(text);
  const mentionsHeating = /加热|升温|恒温/.test(text);
  const mixingRequirement = String(semanticValue("mixing_requirement") || "");
  const mentionsMixing = /摇匀|混匀|震荡|振荡/.test(mixingRequirement);
  const holdDurationSeconds = Number(semanticValue("hold_duration_seconds"));
  const textDurationMatch = text.match(/(?:持续|保持)\s*(\d+(?:\.\d+)?)\s*(秒钟?|分钟|小时|secs?|seconds?|mins?|minutes?|hrs?|hours?|s|h)/i);
  const semanticProcessDuration = semanticValue("process_duration_seconds", "heating_duration_seconds");
  const processDurationSeconds = semanticProcessDuration !== null
    ? Number(semanticProcessDuration)
    : (textDurationMatch ? durationToSeconds(textDurationMatch[1], textDurationMatch[2]) : NaN);
  const semanticMixingDuration = semanticValue("mixing_duration_seconds", "process_duration_seconds");
  const mixingDurationSeconds = semanticMixingDuration !== null
    ? Number(semanticMixingDuration)
    : processDurationSeconds;
  const textTemperatureMatch = text.match(/(?:温度(?:为|设为|设置为|到|至)?|加热(?:到|至))\s*(\d+(?:\.\d+)?)\s*(?:°C|℃|度|°)/i);
  const semanticTemperature = semanticValue("temperature_c");
  const temperatureC = semanticTemperature !== null
    ? Number(semanticTemperature)
    : (textTemperatureMatch ? Number(textTemperatureMatch[1]) : NaN);
  const mixingSpeedRpm = Number(semanticValue("mixing_speed_rpm", "speed_rpm"));
  const mentionsRobotTransfer = /机械臂[^，。；]*(?:搬运|移动|移送)|(?:搬运|移动|移送)[^，。；]*机械臂/.test(text);
  const mentionsFloorTransfer = Boolean(destinationFloor) || /跨楼层|上下楼/.test(text);
  const floorAfterTest = mentionsFloorTransfer && mentionsTest &&
    /(?:最后|最终)[^，。]*(?:楼|层)|(?:检测|测试|实验)(?:完成)?(?:后|之后|以后)[^，。]*(?:楼|层)/.test(text);
  const mentionsResult = /查询|查看|读取|检索/.test(text) && /结果|报告|数据/.test(text);
  const mentionsQuality = /质量状态|质量控制|质控/.test(text);
  const mentionsExit = /退出|关闭应用/.test(text);

  if (mentionsSample) factors.push("识别到样品对象");
  if (mentionsSplit) factors.push("识别到分装要求");
  if (mentionsDeliver) factors.push("识别到搬运或送样要求");
  if (mentionsTest) factors.push("识别到仪器检测目标");
  if (mentionsHeating) factors.push("识别到定时加热要求");
  if (mentionsMixing) factors.push(`识别到样品处理要求：${mixingRequirement}`);
  if (Number.isFinite(holdDurationSeconds) && holdDurationSeconds > 0) factors.push(`识别到静置时长：${holdDurationSeconds}秒`);
  if (mentionsRobotTransfer) factors.push("识别到机械臂点到点搬运要求");
  if (targetCount > 1) factors.push(`识别到数量：${targetCount}`);
  if (volumeEach) factors.push(`识别到单份体积：${volumeEach}`);
  if (destinationFloor) factors.push(`识别到目标楼层：${destinationFloor}`);
  if (floorAfterTest) factors.push("识别到时序：检测完成后转运");

  if (mentionsSample && mentionsSplit) {
    appendMetaOperation("robot.meta.aliquot_sample", {
      source: "总体意图匹配",
      evidence: factors.filter((item) => /样品|分装|数量|体积/.test(item)),
      params: {
        target_count: targetCount,
        volume_each: volumeEach,
        source_location_id: DEFAULT_CHECKIN_LOCATION
      }
    });
  }

  const processingStartIndex = workflow.length;

  if (mentionsHeating) {
    appendMetaOperation("robot.meta.heat_sample", {
      source: "机器人样品预处理匹配",
      evidence: factors.filter((item) => /加热|体积/.test(item)),
      params: {
        sample_id: "sample_pending_identification",
        temperature_c: Number.isFinite(temperatureC) ? temperatureC : null,
        duration_seconds: Number.isFinite(processDurationSeconds) ? processDurationSeconds : null,
        completion_condition: Number.isFinite(processDurationSeconds)
          ? "duration_elapsed"
          : "target_temperature_reached",
        heater_id: "heater_pending_binding",
        container_type: semanticValue("instrument_requirement")
      }
    });
  }

  if (mentionsMixing) {
    appendMetaOperation("robot.meta.mix_sample", {
      source: "机器人样品预处理匹配",
      evidence: [`样品处理要求：${mixingRequirement}`],
      params: {
        sample_id: "sample_pending_identification",
        method: /震荡|振荡/.test(mixingRequirement) ? "vortex" : (/混匀/.test(mixingRequirement) ? "mix" : "shake"),
        duration_seconds: Number.isFinite(mixingDurationSeconds) ? mixingDurationSeconds : null,
        completion_condition: Number.isFinite(mixingDurationSeconds)
          ? "duration_elapsed"
          : "sensor_or_human_confirmation",
        speed_rpm: Number.isFinite(mixingSpeedRpm) ? mixingSpeedRpm : null,
        mixer_id: "mixer_pending_binding"
      }
    });
  }

  if (Number.isFinite(holdDurationSeconds) && holdDurationSeconds > 0) {
    appendMetaOperation("robot.meta.hold_sample", {
      source: "机器人样品预处理匹配",
      evidence: [`静置时长：${holdDurationSeconds}秒`],
      params: {
        sample_id: "sample_pending_identification",
        duration_seconds: holdDurationSeconds,
        location_id: DEFAULT_CHECKIN_LOCATION
      }
    });
  }

  const processingPositions = {
    "robot.meta.heat_sample": text.search(/加热|升温|恒温/),
    "robot.meta.mix_sample": text.search(/摇匀|混匀|震荡|振荡/),
    "robot.meta.hold_sample": text.search(/静置/)
  };
  const processingSteps = workflow.splice(processingStartIndex);
  processingSteps.sort((left, right) => {
    const leftPosition = processingPositions[left.operation.meta_operation_id] ?? Number.MAX_SAFE_INTEGER;
    const rightPosition = processingPositions[right.operation.meta_operation_id] ?? Number.MAX_SAFE_INTEGER;
    return (leftPosition < 0 ? Number.MAX_SAFE_INTEGER : leftPosition) -
      (rightPosition < 0 ? Number.MAX_SAFE_INTEGER : rightPosition);
  });
  workflow.push(...processingSteps);

  if (mentionsRobotTransfer && !(mentionsSample && /送到|送入/.test(text))) {
    appendMetaOperation("robot.meta.transfer_object", {
      source: "物理位移要求匹配",
      evidence: ["识别到机械臂点到点搬运要求"],
      params: {
        source_location_id: DEFAULT_CHECKIN_LOCATION,
        target_location_id: mentionsVD10 ? DEFAULT_VD10_LOCATION : "target_location_pending",
        object_id: "sample_pending_identification"
      }
    });
  }

  if (mentionsSample && mentionsDeliver) {
    appendMetaOperation("robot.meta.load_tube_to_agv", {
      source: "总体意图匹配",
      evidence: ["需要将试管装载到AGV"],
      params: {
        target_count: targetCount,
        source_location_id: DEFAULT_CHECKIN_LOCATION
      }
    });
  }

  if (mentionsFloorTransfer && !floorAfterTest) {
    appendFloorTransport(destinationFloor, targetCount, "before_test");
  }
  if (mentionsSample && mentionsDeliver) {
    appendInstrumentDelivery(targetCount, floorAfterTest ? null : destinationFloor);
    appendMetaOperation("robot.meta.prepare_and_load_instrument", {
      source: "总体意图匹配",
      evidence: ["需要将样品送入目标检测仪器"],
      params: {
        target_count: targetCount,
        target_device: mentionsVD10 ? "vd10" : "instrument_pending_assignment",
        target_location_id: mentionsVD10 ? DEFAULT_VD10_LOCATION : "target_location_pending"
      }
    });
  }

  if (mentionsResult) {
    appendMetaOperation("vd10.meta.query_test_results", {
      source: "总体意图匹配",
      evidence: ["识别到检测结果查询要求"]
    });
    appendMetaOperation("robot.meta.read_result_from_screen", {
      source: "VD10结果页面读取",
      evidence: ["需要由机器人读取并结构化VD10页面信息"],
      params: { device_id: "vd10" }
    });
  } else if (mentionsQuality) {
    appendMetaOperation("vd10.meta.inspect_quality_status", {
      source: "总体意图匹配",
      evidence: ["识别到质量状态检查要求"]
    });
  } else if (mentionsExit) {
    appendMetaOperation("vd10.meta.safe_exit", {
      source: "总体意图匹配",
      evidence: ["识别到安全退出要求"]
    });
  } else if (mentionsTest) {
    appendMetaOperation("vd10.meta.sample_test", {
      source: "总体意图匹配",
      evidence: ["识别到 VD10 或仪器检测目标"],
      params: {
        target_count: targetCount,
        sample_volume: volumeEach,
        destination_floor: floorAfterTest ? null : destinationFloor,
        target_device: mentionsVD10 ? "vd10" : "instrument_pending_assignment",
        target_location_id: mentionsVD10 ? DEFAULT_VD10_LOCATION : "target_location_pending"
      }
    });
    appendMetaOperation("vd10.meta.query_test_results", {
      source: "检测完成后自动衔接",
      evidence: ["检测完成后需要打开VD10结果页面"],
      params: {
        sample_id: "sample_pending_identification",
        target_device: mentionsVD10 ? "vd10" : "instrument_pending_assignment"
      }
    });
    appendMetaOperation("robot.meta.read_result_from_screen", {
      source: "检测完成后自动衔接",
      evidence: ["由机器人读取并结构化VD10输出信息"],
      params: { device_id: mentionsVD10 ? "vd10" : "instrument_pending_assignment" }
    });
  }

  if (mentionsFloorTransfer && floorAfterTest) {
    appendFloorTransport(destinationFloor, targetCount, "after_test");
  }

  lastAnalysis = {
    matched: workflow.length > 0,
    message: workflow.length
      ? `能力覆盖检查通过，已从元操作库选择 ${workflow.length} 个元操作。`
      : "当前预处理字段无法匹配到可用元操作，流程未生成。",
    factors
  };
  renderAll();
  showToast(lastAnalysis.message);
}

function renderReasoningTrace() {
  const container = $("reasoning-trace");
  const decisionNode = $("reasoning-decision");
  if (!container || !decisionNode) return;
  if (editorFeedback) {
    const status = editorFeedbackStatus();
    decisionNode.textContent = status.label;
    decisionNode.className = `trace-decision ${status.tone === "error" ? "blocked" : "pending"}`;
    container.innerHTML = renderEditorFeedback(workflow, editorFeedback, latestConditionalWorkflow);
    $("clarification-hint").textContent = "操作卡片修改后自动检查当前顺序和输入；具体问题会标在对应卡片上，不需要每次重新调用AI。";
    return;
  }
  const trace = latestReasoningTrace;
  if (!trace) {
    const questions = latestSemanticMessage?.clarification?.questions || [];
    $("clarification-hint").textContent = questions.length
      ? questions.join("；")
      : "当系统提示目标、设备或参数不明确时，在这里补充后重新编排。";
    decisionNode.textContent = "尚未生成";
    decisionNode.className = "trace-decision";
    container.innerHTML = '<div class="empty compact-empty">选择已登记实验场景并生成流程后显示</div>';
    return;
  }

  const decision = trace.decision || {};
  const decisionLabels = {
    PHYSICAL_PENDING: "流程检查通过 · 待现场确认",
    EXECUTABLE: "可以执行",
    PHYSICAL_BLOCKED: "设备或现场条件不满足",
    NEEDS_INPUT: "需要补充输入",
    NEEDS_REVIEW: "操作资料待审核",
    UNSUPPORTED: "现有仪器或操作不支持",
    LOGICAL_BLOCKED: "流程检查未通过",
    MODEL_ERROR: "智能编排暂时失败",
    ANALYZING: "分析中"
  };
  const decisionClass = decision.status === "PHYSICAL_BLOCKED" ? "blocked" : decision.logical_executable ? "pass" :
    (decision.status === "ANALYZING" ? "pending" : "blocked");
  decisionNode.textContent = !conditionalEditorDirty && decision.logical_executable && latestConditionalWorkflow?.readiness?.draft_ready
    ? latestConditionalWorkflow.external_modules?.length ? "流程草案已生成" : "流程草案已生成 · 执行条件待就绪"
    : decisionLabels[decision.status] || decision.status || "未知状态";
  decisionNode.className = `trace-decision ${decisionClass}`;

  const facts = (trace.facts || []).map((fact) => `
    <div class="trace-fact">
      <span>${escapeHtml(fact.fact_id || "")}</span>
      <b>${escapeHtml(fact.name || "")}</b>
      <code>${escapeHtml(traceDisplayValue(fact.value))}</code>
      <small>${escapeHtml(fact.source?.type || "unknown")} · ${escapeHtml(fact.source?.path || "")}</small>
    </div>`).join("");
  const goalItems = (trace.goals || []).filter((goal) => goal.origin !== "scenario_required");
  const scenarioGoals = (trace.goals || []).filter((goal) => goal.origin === "scenario_required");
  const clarificationItems = goalItems.filter((goal) => ["needs_input", "scenario_blocked", "unsupported"].includes(goal.status));
  $("clarification-hint").textContent = clarificationItems.length
    ? `待处理：${clarificationItems.map((goal) => goal.description).join("、")}。请补充事实；不支持的能力不能仅靠补充文字变为可执行。`
    : "如需补充任务事实，可在此输入并重新编排。";
  if (latestConditionalWorkflow) {
    const missing = [...new Set(trace.validation?.missing_parameters || [])];
    $("clarification-hint").textContent = missing.length
      ? `需要补充 ${missing.length} 项参数。完整名称、单位和用途已列在下方“本次需要补充什么”中，可直接逐项填写。`
      : "请核对实验方法及设备条件；具体待处理内容见流程标记。";
  }
  const coveredGoalCount = goalItems.filter((goal) => goal.status === "covered").length;
  const matchedGoalCount = goalItems.filter((goal) => goal.status === "capability_matched").length;
  const uncoveredGoalCount = goalItems.length - coveredGoalCount;
  const goalStatusLabels = {
    covered: "已覆盖",
    capability_matched: "能力匹配，未编排",
    scenario_blocked: "能力或接口存在，当前场景未开放",
    needs_input: "缺少必要输入",
    unsupported: "现有仪器或操作不支持",
    uncovered: "本次编排未覆盖",
    pending: "待判定"
  };
  const goalStatusClasses = new Set(Object.keys(goalStatusLabels));
  const renderGoal = (goal) => {
    const status = goalStatusClasses.has(goal.status) ? goal.status : "pending";
    const coveredBy = (goal.covered_by || []).join("、");
    const candidates = (goal.candidate_operations || []).join("、");
    const details = [];
    if (status === "covered" && coveredBy) details.push(`对应操作：${(goal.covered_by || []).map((id) => traceOperationName(id, trace)).join("、")}`);
    if (status !== "covered" && candidates) details.push(`可选操作：${(goal.candidate_operations || []).map((id) => traceOperationName(id, trace)).join("、")}`);
    if (goal.reason) details.push(traceUserText(goal.reason, trace));
    if (!details.length) details.push(goalStatusLabels[status]);
    return `
      <div class="trace-goal ${status}">
        <span>${escapeHtml(goal.goal_id || "")}</span>
        <b>${escapeHtml(goal.description || "")}</b>
        <em>${escapeHtml(goalStatusLabels[status])}</em>
        <small>${escapeHtml(details.join("；"))}</small>
      </div>`;
  };
  const goals = goalItems.map(renderGoal).join("");
  const candidateGoals = scenarioGoals.map(renderGoal).join("");
  const cotFlow = latestConditionalWorkflow
    ? `${conditionalEditorDirty ? '<p class="chip chip-warning">下方操作卡片已修改，顶部图为修改前的参考流程，请重新编排校验。</p>' : ""}${renderConfiguredWorkflow(latestConditionalWorkflow)}`
    : renderCotDiagram(trace, goalItems, decisionLabels);
  const mappings = (trace.mappings || []).map((mapping) => {
    const inputs = (mapping.inputs || []).map((input) =>
      `${input.name}=${traceDisplayValue(input.value)} ← ${input.source || "无来源"}`
    ).join("；");
    return `
      <details class="trace-mapping">
        <summary><span>${escapeHtml(mapping.goal_id || "-")} → ${escapeHtml(mapping.operation_name || "")}</span><code>${escapeHtml(mapping.operation_id || "")}</code></summary>
        <p><b>输入绑定：</b>${escapeHtml(inputs || "无")}</p>
        <p><b>声明输出：</b>${escapeHtml((mapping.outputs || []).join("、") || "无")}</p>
        <p><b>依赖步骤：</b>${escapeHtml((mapping.depends_on || []).join("、") || "无")}</p>
        <p><b>证据：</b>${escapeHtml((mapping.evidence_ids || []).join("、") || "无")}</p>
      </details>`;
  }).join("");
  const validationLabels = {
    operation_ids_valid: "操作编号有效",
    parameters_complete: "参数与来源完整",
    dependency_chain_closed: "依赖链闭合",
    goal_coverage_complete: "目标覆盖完整",
    ordering_valid: "操作顺序有效",
    evidence_valid: "证据引用有效"
  };
  const validations = Object.entries(validationLabels).map(([key, label]) => {
    const value = trace.validation?.[key];
    const state = value === true ? "pass" : value === false ? "fail" : "pending";
    const text = value === true ? "通过" : value === false ? "失败" : "待检查";
    return `<span class="trace-check ${state}">${escapeHtml(label)}：${text}</span>`;
  }).join("");
  const unresolved = [
    ...(trace.validation?.unresolved_goals || []),
    ...(trace.validation?.missing_parameters || []),
    ...(trace.validation?.unsupported_operations || [])
  ];

  container.innerHTML = `
    ${cotFlow}
    <details class="cot-evidence"><summary>查看事实、映射和校验明细</summary>
    <section class="trace-section"><h3>1. 输入事实与来源</h3><div class="trace-facts">${facts || '<span class="muted">无事实</span>'}</div></section>
    <section class="trace-section"><h3>2. 用户目标（已验证覆盖 ${coveredGoalCount}/${goalItems.length}，能力匹配未编排 ${matchedGoalCount}，未验证覆盖 ${uncoveredGoalCount}）</h3><div class="trace-goals">${goals || '<span class="muted">无目标</span>'}</div></section>
    <section class="trace-section"><h3>可选操作（匹配到操作后仍需检查执行条件）</h3><div class="trace-goals">${candidateGoals || '<span class="muted">无候选操作</span>'}</div></section>
    <section class="trace-section"><h3>3. 任务对应的操作</h3>${mappings || '<div class="trace-empty">尚未确定对应操作</div>'}</section>
    <section class="trace-section"><h3>4. 操作链内部校验</h3><div class="trace-checks">${validations}</div>${unresolved.length ? `<div class="trace-unresolved">未解决：${escapeHtml(unresolved.join("；"))}</div>` : ""}</section>
    <section class="trace-decision-card ${decisionClass}"><b>${escapeHtml(decisionLabels[decision.status] || decision.status || "未知状态")}</b><p>${escapeHtml(traceUserText(decision.message, trace))}</p></section></details>`;
  const diagram = container.querySelector?.(".cot-diagram");
  if (diagram && diagram.scrollWidth > diagram.clientWidth) {
    diagram.scrollLeft = (diagram.scrollWidth - diagram.clientWidth) / 2;
  }
  if (diagram) bindDiagramHorizontalDrag(diagram);
}

function bindDiagramHorizontalDrag(diagram) {
  let drag = null;
  diagram.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "touch" || event.button !== 0 || diagram.scrollWidth <= diagram.clientWidth) return;
    drag = { pointerId: event.pointerId, x: event.clientX, scrollLeft: diagram.scrollLeft };
    diagram.classList.add("dragging");
    diagram.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  });
  diagram.addEventListener("pointermove", (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    diagram.scrollLeft = drag.scrollLeft - (event.clientX - drag.x);
    event.preventDefault();
  });
  const stopDrag = (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    drag = null;
    diagram.classList.remove("dragging");
    if (diagram.hasPointerCapture?.(event.pointerId)) diagram.releasePointerCapture(event.pointerId);
  };
  diagram.addEventListener("pointerup", stopDrag);
  diagram.addEventListener("pointercancel", stopDrag);
  diagram.addEventListener("lostpointercapture", stopDrag);
}

function traceOperationName(id, trace) {
  return metaIndex.get(id)?.name || (trace.mappings || []).find((mapping) => mapping.operation_id === id)?.operation_name || "未登记的操作";
}

function traceUserText(value, trace) {
  return String(value || "")
    .replace(/(?:[a-z][a-z0-9_]*\.)+meta\.[a-z0-9_]+/gi, (id) => traceOperationName(id, trace))
    .replace(/C2元操作能力库|C2能力库|C2元操作|C2能力|C2/g, "现有仪器与操作")
    .replace(/元操作/g, "操作");
}

function renderCotDiagram(trace, goals, decisionLabels) {
  const center = 380;
  const shapes = [];
  const links = [];
  const wrap = (value, width, fontSize) => {
    const lines = [];
    for (const paragraph of String(value || "").split("\n")) {
      let line = "";
      let lineWidth = 0;
      for (const character of Array.from(paragraph)) {
        const characterWidth = fontSize * (/[^\x00-\x7f]/.test(character) ? 1.05 : 0.65);
        if (line && lineWidth + characterWidth > width) {
          lines.push(line);
          line = "";
          lineWidth = 0;
        }
        line += character;
        lineWidth += characterWidth;
      }
      lines.push(line);
    }
    return lines;
  };
  const textLines = (lines, x, y, spacing, className) =>
    `<text class="${className}">${lines.map((line, index) => `<tspan x="${x}" y="${y + index * spacing}">${escapeHtml(line)}</tspan>`).join("")}</text>`;
  const edge = (x1, y1, x2, y2, label = "", color = "#8fa3c4") =>
    `<path d="M${x1} ${y1} L${x2} ${y2}" fill="none" stroke="${color}" stroke-width="1.7" marker-end="url(#cot-arrow)"/>${label ? `<text x="${(x1 + x2) / 2}" y="${(y1 + y2) / 2 - 5}" class="cot-edge-label">${label}</text>` : ""}`;
  const box = (x, y, width, title, detail, state = "candidate") => {
    const titleLines = wrap(title, width - 28, 13);
    const detailLines = detail ? wrap(detail, width - 28, 11) : [];
    const height = 24 + titleLines.length * 18 + (detailLines.length ? 6 + detailLines.length * 16 : 0);
    shapes.push(`<g class="cot-svg-node ${state}"><title>${escapeHtml(`${title}：${detail}`)}</title><rect x="${x}" y="${y}" width="${width}" height="${height}" rx="7"/>${textLines(titleLines, x + width / 2, y + 24, 18, "cot-svg-title")}${textLines(detailLines, x + width / 2, y + 24 + titleLines.length * 18 + 6, 16, "cot-svg-detail")}</g>`);
    return { top: y, bottom: y + height, centerY: y + height / 2, centerX: x + width / 2 };
  };
  const diamond = (top, title, detail) => {
    const y = top + 52;
    const titleLines = wrap(title, 135, 13);
    shapes.push(`<g class="cot-svg-decision"><title>${escapeHtml(`${title}：${detail}`)}</title><polygon points="${center},${top} ${center + 110},${y} ${center},${top + 104} ${center - 110},${y}"/>${textLines(titleLines, center, y - (titleLines.length - 1) * 9 - 5, 18, "cot-svg-title")}${textLines([detail], center, y + 24, 16, "cot-svg-detail")}</g>`);
    return { top, bottom: top + 104, centerY: y };
  };
  const input = box(250, 12, 260, "任务输入", trace.facts?.find((fact) => fact.name === "user_intent")?.value || "当前任务", "start");
  let cursor = input.bottom + 40;
  links.push(edge(center, input.bottom, center, cursor - 2));
  for (const [index, goal] of goals.entries()) {
    const matched = ["covered", "capability_matched"].includes(goal.status);
    const needsInput = ["needs_input", "pending"].includes(goal.status);
    const candidates = (goal.covered_by?.length ? goal.covered_by : goal.candidate_operations) || [];
    const detail = [traceUserText(goal.description, trace),
      matched ? `${goal.status === "covered" ? "对应操作" : "可选操作（待编排）"}：${candidates.map((id) => traceOperationName(id, trace)).join("、")}` : ""
    ].filter(Boolean).join("\n");
    const requirement = box(250, cursor, 260, `任务要求 ${index + 1}`, detail, matched ? "pass" : "candidate");
    const check = diamond(requirement.bottom + 30, "现有操作支持吗？", "逐项检查要求");
    links.push(edge(center, requirement.bottom, center, check.top - 2));
    if (matched) {
      cursor = check.bottom + 52;
      links.push(edge(center, check.bottom, center, cursor - 2, "是", "#59ce92"));
    } else {
      const problem = box(540, check.centerY - 26, 218, needsInput ? "需要补充信息" : goal.status === "scenario_blocked" ? "当前流程暂不支持" : "暂时无法完成", traceUserText(goal.reason || goal.description, trace), needsInput ? "warning" : "blocked");
      links.push(edge(center + 110, check.centerY, 538, check.centerY, "否", needsInput ? "#eacb65" : "#ef7b89"));
      cursor = Math.max(check.bottom, problem.bottom) + 64;
      links.push(`<path d="M${problem.centerX} ${problem.bottom} V${cursor - 28} H${center} V${cursor - 13}" fill="none" stroke="#8fa3c4" stroke-width="1.7" stroke-dasharray="5 4"/><polygon class="cot-continue-arrow" points="${center - 5},${cursor - 13} ${center + 5},${cursor - 13} ${center},${cursor - 2}" fill="#8fa3c4"/><text x="${(problem.centerX + center) / 2}" y="${cursor - 34}" class="cot-edge-label">记录问题，继续检查</text>`);
    }
  }
  const mappings = trace.mappings || [];
  const overall = diamond(cursor, "流程检查通过吗？", "要求、信息与顺序");
  let bottom = overall.bottom;
  if (trace.decision?.logical_executable && goals.every((goal) => goal.status === "covered") && mappings.length) {
    cursor = overall.bottom + 52;
    links.push(edge(center, overall.bottom, center, cursor - 2, "是", "#59ce92"));
    for (const [index, mapping] of mappings.entries()) {
      const operation = metaIndex.get(mapping.operation_id);
      const node = box(250, cursor, 260, `${index + 1}. ${traceUserText(mapping.operation_name || traceOperationName(mapping.operation_id, trace), trace)}`, traceUserText(operation?.description || "按顺序完成此操作", trace), "pass");
      cursor = node.bottom + 36;
      links.push(edge(center, node.bottom, center, cursor - 2));
    }
    const physicalBlocked = trace.decision.status === "PHYSICAL_BLOCKED";
    bottom = box(250, cursor, 260, decisionLabels[trace.decision.status] || "流程检查通过", traceUserText(trace.decision.message || "等待设备与现场条件确认", trace), physicalBlocked ? "blocked" : "pass").bottom;
  } else {
    const message = [traceUserText(trace.decision?.message || "请补充或调整任务后重新编排", trace),
      mappings.length ? "已有候选步骤尚未通过检查，详见下方明细。" : "尚未生成操作步骤。"
    ].join("\n");
    const issue = box(540, overall.centerY - 26, 218, decisionLabels[trace.decision?.status] || "当前不可执行", message, trace.decision?.status === "NEEDS_INPUT" ? "warning" : "blocked");
    links.push(edge(center + 110, overall.centerY, 538, overall.centerY, "否", "#ef7b89"));
    bottom = Math.max(bottom, issue.bottom);
  }
  return `<div class="cot-diagram" role="img" aria-label="任务检查与操作步骤流程图"><div class="cot-diagram-canvas"><svg viewBox="0 0 780 ${bottom + 24}" xmlns="http://www.w3.org/2000/svg"><defs><marker id="cot-arrow" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0 0 L7 3.5 L0 7 Z" fill="#9aa9c1"/></marker></defs>${links.join("")}${shapes.join("")}</svg></div></div>`;
}

function traceDisplayValue(value) {
  if (value === null || value === undefined || value === "") return "未提供";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
