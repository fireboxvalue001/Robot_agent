"use strict";

const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const indexHtml = fs.readFileSync(path.join(root, "index.html"), "utf8");
const plannerCss = fs.readFileSync(path.join(root, "reference/legacy-input.css"), "utf8");
const elements = new Map();
const windowListeners = new Map();
let lastIntelligentRequest = null;
let lastLocalSemanticRequest = null;
const diagramStub = {
  scrollWidth: 900,
  clientWidth: 600,
  scrollLeft: 0,
  listeners: {},
  classList: { add() {}, remove() {} },
  addEventListener(type, listener) { this.listeners[type] = listener; }
};

function makeElement(id) {
  return {
    id,
    value: id === "intent-input"
      ? "将桌上的样品分成4份，每份25ml，分别送到四个仪器中进行检测"
      : "",
    innerHTML: "",
    textContent: "",
    hidden: false,
    checked: false,
    dataset: {},
    listeners: {},
    className: "",
    classList: { add() {}, remove() {}, toggle() {} },
    addEventListener(type, listener) { this.listeners[type] = listener; },
    querySelector(selector) { return id === "reasoning-trace" && selector === ".cot-diagram" ? diagramStub : null; }
  };
}

[
  "parse-intent", "intent-input", "clear-flow", "library-search", "simulate-execution",
  "operation-count", "operation-library", "semantic-flow", "physical-flow",
  "semantic-state", "physical-state", "intent-summary", "intent-state",
  "tab-status", "tab-results", "toast", "spatial-location-count", "spatial-location-list",
  "planner-mode",
  "planner-handoff-confirmed", "planner-read-results", "clarification-input",
  "clarification-submit", "clarification-hint"
].forEach((id) => elements.set(id, makeElement(id)));

global.document = {
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeElement(id));
    return elements.get(id);
  },
  querySelectorAll() { return []; }
};

global.window = {
  addEventListener(type, listener) {
    const listeners = windowListeners.get(type) || [];
    listeners.push(listener);
    windowListeners.set(type, listeners);
  },
  dispatchEvent(event) {
    (windowListeners.get(event.type) || []).forEach((listener) => listener(event));
  }
};
global.CustomEvent = class CustomEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.detail = init.detail;
  }
};

global.fetch = async (resource, options = {}) => {
  if (String(resource).includes("/api/planner/scenarios")) {
    return { ok: true, json: async () => JSON.parse(fs.readFileSync(path.join(root, "knowledge/planner_scenarios/registry.json"), "utf8")) };
  }
  if (String(resource).includes("/api/planner/resolve")) {
    const request = JSON.parse(options.body);
    const scenes = JSON.parse(fs.readFileSync(path.join(root, "knowledge/planner_scenarios/registry.json"), "utf8")).scenarios;
    const scene = scenes.find(item => request.scenario_id !== "auto" ? item.id === request.scenario_id : item.routing_patterns.some(pattern => new RegExp(pattern, "i").test(request.text)));
    return { ok: true, json: async () => scene ? { status:"resolved", scenario_id:scene.id, name:scene.name, engine:scene.engine, ui:scene.ui } : { status:"needs_input", message:"请选择场景", candidates:[] } };
  }
  if (String(resource).includes("/api/v1/intent/from-semantic")) {
    const payload = JSON.parse(options.body);
    lastLocalSemanticRequest = payload;
    const source = payload.parameters.operations[0].arguments.sourceObject;
    const target = payload.parameters.operations[0].arguments.targetObject;
    const complete = payload.originalText.includes("10ml");
    const resolvedText = `从${source.objectName}（容器编号：${source.objectId}）中吸取10mL液体，加入${target.objectName}（容器编号：${target.objectId}）中。`;
    const parameters = {
      source_object_name: { type: "string", value: source.objectName },
      target_object_name: { type: "string", value: target.objectName },
      ...(complete ? { volume_ml: { type: "number", value: 10, unit: "mL" } } : {})
    };
    return { ok: true, json: async () => ({
      type: "resolved_intent", status: complete ? "success" : "failed", workflowId: "wf_local_json", resolvedText: complete ? resolvedText : null,
      preprocessing: {
        originalText: complete ? resolvedText : payload.originalText, workflowId: "wf_local_json", status: complete ? "success" : "failed", parameters,
        clarification: { needed: !complete, missingFields: complete ? [] : ["volume"], questions: complete ? [] : ["请补充移液体积"] }
      },
      warnings: complete ? [] : ["请补充移液体积"]
    }) };
  }
  if (String(resource).includes("/api/planner/plan")) {
    const request = JSON.parse(options.body || "{}");
    lastIntelligentRequest = request;
    if (request.scenario_id === "liquid_transfer_demo") {
      return { ok: true, json: async () => ({
        schema_version: "0.2.0", plan_id: "plan_liquid_ai", workflow_id: request.workflow_id,
        status: "logical_pass", issues: [], physical_status: "not_evaluated", execution_allowed: false,
        knowledge: { source_library_id: "autolab.vd10.meta_operations", source_library_version: "1.14.0" },
        generation: { runtime: request.model_mode === "deepseek" ? "deepseek_api" : "deterministic", network_inference: request.model_mode === "deepseek" },
        steps: [{ step_id: "s01", operation_id: "robot.meta.transfer_liquid", operation_version: "1.0.0", name: "容器间定量移液",
          parameters: { source_object_id: "bottle_1", target_object_id: "bottle_2", source_object_name: "瓶子1", target_object_name: "瓶子2", volume_ml: 10 }, depends_on: [] }]
      }) };
    }
    const sampleDeferred = !request.parameters.sample_id;
    const operationIds = request.read_results === false
      ? [
          "robot.meta.receive_and_register_sample",
          "vd10.meta.prepare_test",
          "vd10.meta.sample_test"
        ]
      : [
          "robot.meta.receive_and_register_sample",
          "vd10.meta.prepare_test",
          "vd10.meta.sample_test",
          "vd10.meta.query_test_results",
          "robot.meta.read_result_from_screen"
        ];
    return {
      ok: true,
      status: 200,
      json: async () => ({
        schema_version: "0.2.0",
        plan_id: "plan_ui-test",
        workflow_id: request.workflow_id,
        status: sampleDeferred ? "needs_input" : "logical_pass",
        physical_status: "not_evaluated",
        execution_allowed: false,
        knowledge: {
          source_library_id: "autolab.vd10.meta_operations",
          source_library_version: "1.14.0",
          sha256: "test"
        },
        steps: operationIds.map((operationId, index) => ({
          step_id: `smart_${index + 1}`,
          operation_id: operationId,
          operation_version: "1.0.0",
          parameters: operationId === "robot.meta.receive_and_register_sample"
            ? { ...(sampleDeferred ? {} : { sample_id: request.parameters.sample_id }), handoff_confirmed: true }
            : {},
          depends_on: index ? [`smart_${index}`] : []
        })),
        issues: sampleDeferred
          ? [{ code: "DEFERRED_SAMPLE_ID", message: "候选链已生成，样品编号待补充", fields: ["sample_id"] }]
          : [{ code: "LOGICAL_ONLY", message: "logical only" }],
        generation: {
          runtime: request.model_mode === "deepseek" ? "deepseek_api" : "deterministic",
          network_inference: request.model_mode === "deepseek",
          order_repaired: false
        },
        reasoning_trace: {
          trace_id: "trace_ui-test",
          trace_type: "verified_decision_trace",
          facts: [
            { fact_id: "F01", name: "sample_id", value: request.parameters.sample_id, source: { type: "request_parameter", path: "request.parameters.sample_id" } },
            { fact_id: "F02", name: "target_device", value: "VD10", source: { type: "scenario_constraint", path: "scenario.scope" } }
          ],
          goals: operationIds.map((operationId, index) => ({
            goal_id: `G${index + 1}`,
            description: operationId,
            origin: "scenario_required",
            status: sampleDeferred ? "capability_matched" : "covered",
            covered_by: sampleDeferred ? [] : [operationId],
            candidate_operations: [operationId],
            reason: `由元操作 ${operationId} 覆盖。`
          })),
          mappings: operationIds.map((operationId, index) => ({
            goal_id: `G${index + 1}`,
            step_id: `smart_${index + 1}`,
            operation_id: operationId,
            operation_name: operationId,
            inputs: index === 0 ? [{ name: "sample_id", value: request.parameters.sample_id, source: "request.parameters.sample_id" }] : [],
            outputs: ["verified_output"],
            depends_on: index ? [`smart_${index}`] : [],
            evidence_ids: [`cap:${operationId}`]
          })),
          validation: {
            operation_ids_valid: true,
            parameters_complete: !sampleDeferred,
            dependency_chain_closed: true,
            goal_coverage_complete: !sampleDeferred,
            ordering_valid: true,
            evidence_valid: true,
            unresolved_goals: [],
            missing_parameters: [],
            unsupported_operations: []
          },
          decision: {
            status: sampleDeferred ? "NEEDS_INPUT" : "PHYSICAL_PENDING",
            logical_executable: !sampleDeferred,
            physical_executable: null,
            message: "C2元操作组合校验通过，等待物理可执行确认。"
          }
        }
      })
    };
  }
  if (String(resource).includes("/api/v1/planning/from-text")) {
    return { ok: false, status: 503, json: async () => ({ detail: "test fallback" }) };
  }
  return {
    ok: true,
    json: async () => JSON.parse(fs.readFileSync(path.join(
      root,
      "data",
      String(resource).includes("meta-operations")
        ? "meta-operations.json"
        : (String(resource).includes("spatial-locations")
          ? "spatial-locations.json"
          : "vd10_agent_only_operation_tree.json")
    ), "utf8"))
  };
};

require(path.join(root, "operation-display.js"));
// Exercise archived planner behavior in isolation. The browser suite covers the shipped entry.
const source = file => fs.readFileSync(path.join(root,file), "utf8");
require("node:vm").runInThisContext(`(function(){
${source("app.js")}
${source("reference/legacy-input.js")}
})();`);

function dispatchSemantic(originalText, parameters, clarification = {}) {
  window.dispatchEvent(new CustomEvent("autolab:semantic-params", {
    detail: {
      type: "semantic_params",
      status: "success",
      originalText,
      parameters,
      clarification: {
        needed: false,
        missingFields: [],
        questions: [],
        ...clarification
      }
    }
  }));
}

function setIntent(text) {
  const input = elements.get("intent-input");
  input.value = text;
  if (input.listeners.input) input.listeners.input();
}

setTimeout(async () => {
  const semantic = elements.get("semantic-flow");
  const parseButton = elements.get("parse-intent");
  const defaultText = elements.get("intent-input").value;

  assert(elements.get("operation-count").textContent === "136 项", "the interface should show single actions and compatibility entries");
  for (const name of ["捣碎罐（配捣棒）", "抽水泵", "微波炉", "触控屏", "持捣棒单次捣压样品", "机械臂单次点击触控屏"]) {
    assert(elements.get("operation-library").innerHTML.includes(name), `apparatus must be visible: ${name}`);
  }
  assert(elements.get("operation-library").innerHTML.includes("历史组合"), "legacy multi-action entries must be visibly distinguished");
  for (const name of ["包络式稳定抓取", "持物搬运", "释放物体", "指尖精细捏取", "持瓶扶正或回正", "托盘孔位对准", "旋开瓶盖", "旋紧瓶盖", "密封面受控预压", "持瓶受控倾斜", "受控倾倒液体", "小幅持瓶振荡摇匀", "插入枪头或软塞", "拔出枪头或软塞", "药勺取样", "固体样品留样释放", "定量吸液", "定量排液", "玻璃棒引流", "识别样品身份与位置", "判定样品分类", "仪器面板按键轻按"]) {
    assert(elements.get("operation-library").innerHTML.includes(name), `single action must be visible: ${name}`);
  }
  assert(elements.get("operation-library").innerHTML.includes("关键控制要求"), "action control constraints must be visible in details");
  assert(elements.get("operation-library").innerHTML.includes("运动黏度测定仪"), "viscometer group should be visible");
  assert(elements.get("operation-library").innerHTML.includes("颗粒计数仪"), "particle counter group should be visible");
  assert(elements.get("operation-library").innerHTML.includes("FTIR光谱采集接口"), "FTIR capability should be visible");
  assert(elements.get("operation-library").innerHTML.includes("样品定时加热"), "heating operation should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("样品摇匀混合"), "mixing operation should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("样品定时静置"), "holding operation should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("机械臂物体点到点搬运"), "physical transfer should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("样品接收与信息登记"), "sample registration should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("样品水浴恒温"), "water-bath conditioning should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("样品过滤除杂"), "sample filtering should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("规范取样与采样记录"), "sample collection should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("视觉检测"), "visual inspection should be visible in the library");
  assert(elements.get("operation-library").innerHTML.includes("检测任务科室与设备路由"), "test routing should be visible in the library");
  assert(!elements.get("operation-library").innerHTML.includes("新增基础能力"), "new capabilities must remain in the three standard categories");
  assert(
    elements.get("operation-library").innerHTML.indexOf("VD10自动蒸馏测定仪") <
      elements.get("operation-library").innerHTML.indexOf("VD10测试信息准备"),
    "VD10 operations should be nested under the VD10 instrument menu"
  );
  assert(elements.get("operation-library").innerHTML.includes("通用/待绑定检测仪器"), "generic instrument menu should be visible");
  assert(
    elements.get("operation-library").innerHTML.indexOf("VD10自动蒸馏测定仪") <
      elements.get("operation-library").innerHTML.indexOf("VD10检测结果查询"),
    "VD10 result query should be nested under the VD10 instrument menu"
  );
  assert(!elements.get("operation-library").innerHTML.includes('class="op-group instrument" open'), "instrument category should be collapsed by default");
  assert(!elements.get("operation-library").innerHTML.includes('class="op-group robot" open'), "robot category should be collapsed by default");
  assert(!elements.get("operation-library").innerHTML.includes('class="op-group lab" open'), "laboratory category should be collapsed by default");
  assert(!indexHtml.includes('class="spatial-location-panel"'), "the unused spatial panel should be removed");
  assert(!indexHtml.includes('value="deterministic"'), "the duplicated offline option should be merged");
  assert(!indexHtml.includes('id="planner-mode"') && !indexHtml.includes("legacy-input.js"), "archived planners stay out of C1");
  elements.get("planner-mode").value = "rules";
  assert(
    elements.get("operation-library").innerHTML.indexOf("机械臂物体点到点搬运") <
      elements.get("operation-library").innerHTML.indexOf("试管识别与位置标定"),
    "physical transfer should appear first in the robot category"
  );
  assert(elements.get("spatial-location-list").innerHTML === "", "removed spatial panel should no longer be rendered");
  assert(!semantic.innerHTML.includes("样品定量分装"), "workflow must wait for MQTT preprocessing");

  window.dispatchEvent(new CustomEvent("autolab:document-intent", {
    detail: {
      intent: { document_id: "DOC-UI-001" },
      semanticParams: {
        msgId: "msg_document-ui", type: "semantic_params", author: "vd10_document_intent",
        workflowId: "wf_document-ui", index: 1, status: "success", history: [],
        originalText: "委托单DOC-UI-001，样品SAMPLE-001，检测项目：蒸馏特性",
        parameters: {
          sample_id: { type: "string", value: "SAMPLE-001" },
          requested_tests: { type: "string", value: "蒸馏特性（GB/T 6536）" },
          target_device: { type: "string", value: "VD10" }
        },
        clarification: { needed: false, missingFields: [], conflictingFields: [], questions: [] },
        timestamp: Date.now()
      }
    }
  }));
  assert(elements.get("intent-summary").innerHTML.includes("来源：委托单文档识别"), "document input source should be visible");
  assert(elements.get("intent-summary").innerHTML.includes("SAMPLE-001"), "document semantic fields should be visible");

  setIntent(defaultText);
  await parseButton.listeners.click();
  assert(elements.get("intent-state").textContent.includes("需要补充信息"), "incomplete direct input must request required fields");

  const directText = "请将桌上的样品分成4份，每份25 mL；样品保持静置，无需摇匀；使用试管盛装，并分别送到4台VD10仪器中进行检测。";
  setIntent(directText);
  await parseButton.listeners.click();
  assert(elements.get("intent-summary").innerHTML.includes("来源：自然语言本地提取"), "direct input should show local preprocessing source");
  assert(semantic.innerHTML.includes("样品定量分装"), "complete direct natural language should generate workflow");
  assert(semantic.innerHTML.includes("VD10样品检测"), "direct input should select VD10 testing");
  assert(semantic.innerHTML.includes("VD10检测结果查询"), "testing should automatically open the VD10 result view");
  assert(semantic.innerHTML.includes("非联网仪器屏幕数据读取"), "testing should append robot result acquisition");
  assert(semantic.innerHTML.includes("实验室跨区域转运"), "VD10 delivery should include floor-1 to floor-3 transport");
  assert(semantic.innerHTML.includes("lab.transport.elevator_floor1_to_floor3"), "VD10 delivery should reference the elevator route");
  assert(semantic.innerHTML.indexOf("样品定量分装") < semantic.innerHTML.indexOf("实验室跨区域转运"), "sample preprocessing must precede spatial transport");
  assert(semantic.innerHTML.indexOf("实验室跨区域转运") < semantic.innerHTML.indexOf("VD10样品检测"), "spatial transport must precede instrument execution");
  assert(semantic.innerHTML.indexOf("VD10样品检测") < semantic.innerHTML.indexOf("VD10检测结果查询"), "VD10 result query must follow instrument execution");
  assert(semantic.innerHTML.indexOf("VD10检测结果查询") < semantic.innerHTML.indexOf("非联网仪器屏幕数据读取"), "robot information acquisition must follow the VD10 result query");

  setIntent(defaultText);

  dispatchSemantic(defaultText, {
    test_item_description: { type: "string", value: "样品分装送检" },
    sample_volume_requirement: { type: "number", value: 25, unit: "mL" }
  }, {
    needed: true,
    missingFields: ["instrument_requirement"],
    questions: ["请问需要配套哪些仪器？"]
  });
  assert(elements.get("intent-summary").innerHTML.includes("最低样品体积：25 mL"), "preprocessing fields should be visible");
  assert(elements.get("intent-summary").innerHTML.includes("缺少字段：instrument_requirement"), "missing fields should be visible");
  await parseButton.listeners.click();
  assert(!semantic.innerHTML.includes("样品定量分装"), "incomplete preprocessing must not produce workflow");

  dispatchSemantic(defaultText, {
    test_item_description: { type: "string", value: "样品分装并送到仪器检测" },
    mixing_requirement: { type: "string", value: "静置" },
    sample_volume_requirement: { type: "number", value: 25, unit: "mL" },
    instrument_requirement: { type: "string", value: "试管" }
  });
  await parseButton.listeners.click();
  assert(semantic.innerHTML.includes("样品定量分装"), "complete result should select sample aliquoting");
  assert(semantic.innerHTML.includes("试管装载至AGV"), "complete result should load tubes onto AGV");
  assert(semantic.innerHTML.includes("AGV工位间样品运输"), "complete result should select AGV transport");
  assert(semantic.innerHTML.includes("检测仪器送样准备与装载"), "complete result should select instrument loading");
  assert(semantic.innerHTML.includes("VD10样品检测"), "complete result should select test operation");
  assert(semantic.innerHTML.indexOf("VD10样品检测") < semantic.innerHTML.indexOf("VD10检测结果查询"), "result acquisition must follow instrument testing");
  assert(semantic.innerHTML.includes("4份"), "workflow should retain count from the processed intent");
  assert(semantic.innerHTML.includes("25mL"), "workflow should use the semantic volume field");

  const historyText = "将桌上的样品分成3份，每份20ml，送到仪器进行检测";
  window.dispatchEvent(new CustomEvent("autolab:semantic-history-selected", {
    detail: {
      message: {
        type: "semantic_params",
        status: "success",
        workflowId: "wf_history-test",
        msgId: "msg_history-test",
        originalText: historyText,
        parameters: {
          test_item_description: { type: "string", value: "样品分装送检" },
          mixing_requirement: { type: "string", value: "静置" },
          sample_volume_requirement: { type: "number", value: 20, unit: "mL" },
          instrument_requirement: { type: "string", value: "试管" }
        },
        clarification: { needed: false, missingFields: [], questions: [] }
      },
      history: {
        workflowId: "wf_history-test",
        msgId: "msg_history-test",
        recorded_at: "2026-09-07T20:39:58.659+08:00"
      }
    }
  }));
  await new Promise((resolve) => setImmediate(resolve));
  assert(elements.get("intent-input").value === historyText, "history loading should restore original text");
  assert(elements.get("intent-summary").innerHTML.includes("来源：历史语义记录"), "history source should be visible");
  assert(semantic.innerHTML.includes("样品定量分装"), "history loading should regenerate with the current library");
  assert(semantic.innerHTML.includes("3份"), "history planning should restore historical task parameters");

  const floorText = "将桌上的样品分成4份，每份25ml，分别送到四个仪器中进行检测，最后送到2楼";
  setIntent(floorText);
  dispatchSemantic(floorText, {
    test_item_description: { type: "string", value: "四份样品送检后转运" },
    mixing_requirement: { type: "string", value: "静置" },
    sample_volume_requirement: { type: "number", value: 25, unit: "mL" },
    instrument_requirement: { type: "string", value: "试管" },
    destination_floor: { type: "string", value: "2楼" }
  });
  await parseButton.listeners.click();
  assert(semantic.innerHTML.indexOf("非联网仪器屏幕数据读取") < semantic.innerHTML.indexOf("实验室跨区域转运"), "final transfer must occur after result acquisition");
  assert(semantic.innerHTML.includes("执行时序：检测后"), "post-test timing should be visible");

  setIntent(`${floorText}，请尽快`);
  await parseButton.listeners.click();
  assert(elements.get("intent-state").textContent.includes("需要补充信息"), "edited text should be preprocessed again and request missing fields");
  assert(elements.get("intent-summary").innerHTML.includes("来源：自然语言本地提取"), "edited text should not reuse stale MQTT fields");
  assert(!semantic.innerHTML.includes("VD10样品检测"), "incomplete local preprocessing must not produce workflow");

  const heatingText = "帮我做一个温度为50度，持续60分钟的加热实验";
  setIntent(heatingText);
  dispatchSemantic(heatingText, {
    test_item_description: { type: "string", value: "50度持续60分钟加热" },
    mixing_requirement: { type: "string", value: "静置" },
    sample_volume_requirement: { type: "number", value: 50, unit: "mL" },
    instrument_requirement: { type: "string", value: "试管" }
  });
  await parseButton.listeners.click();
  assert(semantic.innerHTML.includes("样品定时加热"), "heating should select the basic heating operation");
  assert(semantic.innerHTML.includes("目标温度：50"), "heating should preserve target temperature");
  assert(semantic.innerHTML.includes("持续时间：3600"), "heating should convert minutes to seconds");
  assert(!semantic.innerHTML.includes("VD10样品检测"), "a heating experiment must not be mistaken for VD10 testing");

  const mixingText = "将样品使用试管盛装，以300 rpm摇匀2分钟，每份最低25 mL";
  setIntent(mixingText);
  await parseButton.listeners.click();
  assert(semantic.innerHTML.includes("样品摇匀混合"), "mixing intent should select the mixing operation");
  assert(semantic.innerHTML.includes("持续时间：120"), "mixing duration should be normalized to seconds");
  assert(semantic.innerHTML.includes("转速：300"), "mixing speed should be preserved");

  const combinedText = "请将这个润滑油样品充分摇匀后取50ml送检，用微波炉加热到100°。";
  setIntent(combinedText);
  dispatchSemantic(combinedText, {
    mixing_requirement: { type: "string", value: "充分摇匀" },
    sample_volume_requirement: { type: "number", value: 50, unit: "mL" },
    instrument_requirement: { type: "string", value: "微波炉" },
    test_item_description: { type: "string", value: "加热到100°" }
  });
  await parseButton.listeners.click();
  assert(semantic.innerHTML.includes("样品摇匀混合"), "combined task should include mixing without a fixed duration");
  assert(semantic.innerHTML.includes("样品定时加热"), "combined task should include heating with a degree symbol");
  assert(semantic.innerHTML.includes("目标温度：100"), "bare degree symbol should preserve temperature");
  assert(semantic.innerHTML.includes("completion_condition：sensor_or_human_confirmation"), "unspecified mixing duration should remain a confirmation boundary");
  assert(semantic.innerHTML.indexOf("样品摇匀混合") < semantic.innerHTML.indexOf("样品定时加热"), "processing operations should follow natural-language order");

  const holdingText = "将25 mL样品使用试管盛装，在检录台静置10分钟";
  setIntent(holdingText);
  await parseButton.listeners.click();
  assert(semantic.innerHTML.includes("样品定时静置"), "timed holding intent should select the holding operation");
  assert(semantic.innerHTML.includes("持续时间：600"), "holding duration should be normalized to seconds");
  assert(elements.get("physical-flow").innerHTML.includes("仍为占位坐标"), "placeholder locations must block physical readiness");

  const transferText = "请让机械臂将物体从检录台搬运到VD10工位";
  setIntent(transferText);
  await parseButton.listeners.click();
  assert(semantic.innerHTML.includes("机械臂物体点到点搬运"), "robot transfer intent should select physical displacement");
  assert(semantic.innerHTML.includes("lab.location.sample_checkin_station"), "transfer should use the check-in location id");
  assert(semantic.innerHTML.includes("lab.location.vd10_station"), "transfer should use the VD10 location id");

  elements.get("planner-mode").value = "deterministic";
  elements.get("planner-handoff-confirmed").checked = true;
  elements.get("planner-read-results").checked = true;
  assert(!indexHtml.includes('id="planner-sample-id"'), "C1 should not require a dedicated sample-id field");
  assert(!indexHtml.includes('id="planner-operator"'), "C1 should not require a dedicated operator field");
  setIntent("将已交接样品送入VD10检测并读取结果");
  await parseButton.listeners.click();
  assert(lastIntelligentRequest.parameters.sample_id === null, "AI planning should accept a missing sample ID for candidate planning");
  assert(elements.get("reasoning-trace").innerHTML.includes("cap:vd10.meta.sample_test"), "a missing sample ID should still show candidate mappings");
  assert(!semantic.innerHTML.includes("样品接收与信息登记"), "incomplete candidate chain must not become an executable workflow");
  setIntent("样品编号为sample-ui-001，将已交接样品送入VD10检测并读取结果");
  await parseButton.listeners.click();
  assert(lastIntelligentRequest.parameters.sample_id === "sample-ui-001", "sample ID should be read from task text");
  assert(semantic.innerHTML.includes("样品接收与信息登记"), "intelligent planning should render sample registration");
  assert(semantic.innerHTML.includes("VD10测试信息准备"), "intelligent planning should render VD10 preparation");
  assert(semantic.innerHTML.includes("VD10样品检测"), "intelligent planning should render VD10 testing");
  assert(semantic.innerHTML.includes("VD10检测结果查询"), "intelligent planning should render result query");
  assert(semantic.innerHTML.includes("非联网仪器屏幕数据读取"), "intelligent planning should render robot result reading");
  assert(elements.get("physical-flow").innerHTML.includes("等待外部物理可执行确认"), "intelligent plans must wait for physical validation");
  assert(elements.get("intent-summary").innerHTML.includes("模型运行时：deterministic"), "planner runtime should be visible");
  assert(elements.get("reasoning-decision").textContent.includes("流程检查通过"), "verified reasoning decision should be visible");
  assert(elements.get("reasoning-trace").innerHTML.includes("操作编号有效：通过"), "independent validation checks should be visible");
  assert(elements.get("reasoning-trace").innerHTML.includes("request.parameters.sample_id"), "parameter provenance should be visible");
  assert(elements.get("reasoning-trace").innerHTML.includes("cap:vd10.meta.sample_test"), "capability evidence should be visible");
  assert(elements.get("reasoning-trace").innerHTML.includes('class="cot-diagram"'), "C3 should show the SVG flowchart");
  assert(elements.get("reasoning-trace").innerHTML.includes('class="cot-diagram-canvas"'), "flowchart should use a centered canvas");
  const userDiagram = elements.get("reasoning-trace").innerHTML.split('<details class="cot-evidence">')[0];
  assert(!/C2|元操作|(?:vd10|robot)\.meta\./.test(userDiagram), "user flowchart should show operation names instead of internal terminology and IDs");
  assert(userDiagram.includes("VD10样品检测"), "flowchart should identify the instrument and operation");
  assert(userDiagram.includes("进入测试界面"), "operation nodes should explain what will happen");
  assert(userDiagram.indexOf("流程检查通过吗？") < userDiagram.indexOf("1. 样品接收与信息登记"), "the overall yes/no check must precede operation steps");
  assert(!userDiagram.includes("已匹配所需操作"), "matched requirements must not terminate in a detached success branch");
  assert(userDiagram.includes("<tspan"), "node text should wrap instead of truncating");
  const initialScroll = diagramStub.scrollLeft;
  diagramStub.listeners.pointerdown({ pointerType: "mouse", button: 0, pointerId: 1, clientX: 100, preventDefault() {} });
  diagramStub.listeners.pointermove({ pointerId: 1, clientX: 60, preventDefault() {} });
  assert(diagramStub.scrollLeft === initialScroll + 40, "dragging the diagram should pan horizontally");
  diagramStub.listeners.pointerup({ pointerId: 1 });
  diagramStub.listeners.pointermove({ pointerId: 1, clientX: 20, preventDefault() {} });
  assert(diagramStub.scrollLeft === initialScroll + 40, "horizontal panning should stop on pointer release");
  assert(/\.cot-diagram\s*\{[^}]*width:\s*100%/s.test(plannerCss), "flowchart viewport should fill C3 width");
  assert(/\.cot-diagram\s*\{[^}]*height:\s*clamp\(420px,\s*60vh,\s*620px\)/s.test(plannerCss), "flowchart viewport should show more of the task chain");
  assert(/\.cot-diagram svg\s*\{[^}]*width:\s*min\(100%,\s*680px\)/s.test(plannerCss), "SVG nodes should stay compact on wide screens");
  assert(/\.cot-diagram-canvas\s*\{[^}]*justify-items:\s*center/s.test(plannerCss), "diagram canvas should center the SVG");
  assert(/\.cot-diagram-canvas\s*\{[^}]*width:\s*calc\(100% \+ 240px\)/s.test(plannerCss), "diagram should have horizontal drag room even on wide screens");
  assert(elements.get("reasoning-trace").innerHTML.includes('class="cot-svg-decision"'), "C3 should show decision diamonds");
  assert(elements.get("reasoning-trace").innerHTML.includes("marker-end=\"url(#cot-arrow)\""), "C3 should show directed edges");
  window.dispatchEvent(new CustomEvent("autolab:planner-result", { detail: {
    status: "failed", warnings: ["等待补充"], plannerMetadata: { reasoningTrace: {
      facts: [{ name: "user_intent", value: "VD10蒸馏并送至其他仪器" }],
      goals: [
        { goal_id: "U01", description: "VD10蒸馏", origin: "user_request", status: "capability_matched", candidate_operations: ["vd10.meta.sample_test"], covered_by: [] },
        { goal_id: "U02", description: "其他仪器检测", origin: "user_request", status: "needs_input", candidate_operations: [], covered_by: [], reason: "目标仪器未指定" }
      ], mappings: [], validation: {}, decision: { status: "NEEDS_INPUT", logical_executable: false, message: "目标仪器未指定" }
    } }
  } }));
  assert(elements.get("reasoning-trace").innerHTML.includes("可选操作（待编排）"), "matched requirement should remain visible when another goal fails");
  assert(elements.get("reasoning-trace").innerHTML.includes("目标仪器未指定"), "missing-input branch should show the blocker");
  assert(elements.get("reasoning-trace").innerHTML.includes("尚未生成操作步骤"), "unmapped capabilities must not become an execution chain");
  const longTask = "将来源容器中的样品分配给多个明确登记的检测仪器，并逐一确认各仪器的操作要求与样品信息完整。";
  const longBlocker = "目标仪器未指定，请补充仪器名称、具体编号、检测项目与样品体积，系统将记录问题并继续核对其他任务要求。";
  window.dispatchEvent(new CustomEvent("autolab:planner-result", { detail: {
    status: "failed", plannerMetadata: { reasoningTrace: {
      facts: [{ name: "user_intent", value: longTask }],
      goals: [
        { description: "VD10蒸馏", origin: "user_request", status: "covered", covered_by: ["vd10.meta.sample_test"] },
        { description: longTask, origin: "user_request", status: "needs_input", reason: longBlocker }
      ], mappings: [{ operation_id: "vd10.meta.sample_test", operation_name: "VD10样品检测" }],
      decision: { status: "NEEDS_INPUT", logical_executable: false, message: longBlocker }
    } }
  } }));
  const blockedDiagram = elements.get("reasoning-trace").innerHTML.split('<details class="cot-evidence">')[0];
  const visibleText = [...blockedDiagram.matchAll(/<tspan[^>]*>(.*?)<\/tspan>/g)].map((match) => match[1]).join("");
  assert(visibleText.includes(longTask) && visibleText.includes(longBlocker), "long task and blocker text must remain fully visible across wrapped lines");
  assert(!blockedDiagram.includes("…"), "flowchart must not add ellipses to long node content");
  assert(blockedDiagram.includes("记录问题，继续检查"), "failed requirement must route through issue recording before checking remaining requirements");
  assert(blockedDiagram.includes(">是</text>") && blockedDiagram.includes(">否</text>"), "mixed requirements should show meaningful yes and no paths");
  assert(!blockedDiagram.includes("1. VD10样品检测"), "blocked overall check must not lead into candidate execution steps");
  const clarificationText = "对已交接样品进行蒸馏检测";
  setIntent(clarificationText);
  dispatchSemantic(clarificationText, {
    requested_tests: { type: "string", value: "蒸馏特性" },
    sample_id: { type: "string", value: "sample-ui-001" }
  }, { needed: true, missingFields: ["target_device"] });
  elements.get("clarification-input").value = "目标仪器是VD10";
  await elements.get("clarification-submit").listeners.click();
  assert(lastIntelligentRequest.task_intent.requested_tests[0] === "蒸馏特性", "clarification must preserve upstream test fields");
  assert(lastIntelligentRequest.task_intent.target_device === "VD10", "clarification should confirm the device");
  assert(!lastIntelligentRequest.task_intent.missing_fields.includes("target_device"), "resolved device must leave missing-fields list");
  assert(lastIntelligentRequest.text.includes("补充信息：目标仪器是VD10"), "clarification should be submitted with the original task");
  elements.get("planner-mode").value = "rules";

  const externalText = "将样品分成2份送到VD10检测";
  setIntent(externalText);
  window.dispatchEvent(new CustomEvent("autolab:semantic-params", {
    detail: {
      msgId: "msg_external-semantic", type: "semantic_params", author: "intent_preprocessor",
      workflowId: "wf_external", index: 1, status: "success", history: [],
      originalText: externalText,
      parameters: { sample_count: { type: "number", value: 2, unit: "份" } },
      clarification: { needed: false, missingFields: [], conflictingFields: [], questions: [] },
      timestamp: Date.now()
    }
  }));
  await parseButton.listeners.click();
  assert(elements.get("intent-state").textContent.includes("等待同事B"), "MQTT semantic input must wait for the external planner");
  assert(!semantic.innerHTML.includes("样品定量分装"), "MQTT semantic input must not fall back to local keyword planning");

  window.dispatchEvent(new CustomEvent("autolab:planner-result", {
    detail: {
      msgId: "msg_external-planner", type: "planner_result", author: "planner",
      workflowId: "wf_external", index: 2, status: "success", history: [],
      experimentName: "VD10检测", steps: [], parameters: {}, timestamp: Date.now(),
      operationChain: {
        contractVersion: "1.0.0", planId: "plan_external",
        capabilityLibrary: { id: "autolab.vd10.meta_operations", version: "1.14.0", checksum: "sha256:test" },
        operations: [
          {
            stepId: "external_001", sequence: 1, metaOperationId: "robot.meta.aliquot_sample",
            metaOperationVersion: "1.0.0", arguments: { target_count: 2 }, dependsOn: []
          },
          {
            stepId: "external_002", sequence: 2, metaOperationId: "vd10.meta.sample_test",
            metaOperationVersion: "1.0.0", arguments: { target_device: "vd10" }, dependsOn: ["external_001"]
          }
        ]
      }
    }
  }));
  assert(semantic.innerHTML.includes("样品定量分装"), "external planner operation ids should render local operation cards");
  assert(semantic.innerHTML.indexOf("样品定量分装") < semantic.innerHTML.indexOf("VD10样品检测"), "external planner sequence should be preserved");

  window.dispatchEvent(new CustomEvent("autolab:physical-validation", {
    detail: {
      msgId: "msg_external-physical", type: "physical_validation", author: "physical_validator",
      workflowId: "wf_external", index: 3, status: "success", history: [],
      planId: "plan_external", result: "blocked", timestamp: Date.now(),
      stepResults: [
        { stepId: "external_001", executable: true, checks: ["分装能力已登记"], blockers: [] },
        { stepId: "external_002", executable: false, checks: [], blockers: ["VD10状态未确认"] }
      ]
    }
  }));
  assert(elements.get("physical-flow").innerHTML.includes("VD10状态未确认"), "external physical blockers should be displayed on the matching step");

  const localPayload = JSON.parse(fs.readFileSync(path.join(root, "examples/local-semantic-add.sample.json"), "utf8"));
  elements.get("planner-mode").value = "deepseek";
  elements.get("local-semantic-file").files = [{ size: 500, text: async () => "\uFEFF" + JSON.stringify(localPayload) }];
  await elements.get("local-semantic-file").listeners.change();
  assert(lastLocalSemanticRequest.parameters.operations[0].operationId === "op_001", "local import should preserve the colleague's operation ID");
  assert(elements.get("intent-input").value === "从瓶子1（容器编号：bottle_1）中吸取10mL液体，加入瓶子2（容器编号：bottle_2）中。", "JSON import should replace ambiguous input with precise natural language");
  assert(lastIntelligentRequest.text === elements.get("intent-input").value && lastIntelligentRequest.scenario_id === "liquid_transfer_demo", "AI should receive only the resolved task text in the liquid scenario");
  assert(lastIntelligentRequest.model_mode === "deepseek" && Object.keys(lastIntelligentRequest.parameters).length === 0, "JSON adapter should defer capability selection and argument binding to AI planning");
  assert(semantic.innerHTML.includes("容器间定量移液"), "local semantic JSON should produce the new robot operation");
  assert(semantic.innerHTML.includes("瓶子1") && semantic.innerHTML.includes("瓶子2") && semantic.innerHTML.includes("10 mL"), "local operation card should show both containers and quantity");
  assert(elements.get("intent-summary").innerHTML.includes("本地解析结果 JSON"), "local source should be visible in preprocessing");
  assert(elements.get("physical-flow").innerHTML.includes("等待外部物理可执行确认"), "local plan must wait for physical confirmation");
  lastLocalSemanticRequest = null;
  elements.get("planner-mode").value = "deepseek";
  await parseButton.listeners.click();
  assert(lastLocalSemanticRequest === null && lastIntelligentRequest.scenario_id === "liquid_transfer_demo", "regenerating a resolved task should use AI directly without repeating JSON adaptation");
  elements.get("planner-mode").value = "rules";
  await window.autolabLocalSemantic.plan(localPayload);
  assert(elements.get("planner-mode").value === "rules" && lastIntelligentRequest.model_mode === "deterministic", "JSON import must honor the merged offline mode rather than switching to AI");
  assert(semantic.innerHTML.includes("容器间定量移液"), "merged offline mode must retain the liquid template");
  elements.get("planner-mode").value = "deepseek";
  const incompletePayload = JSON.parse(JSON.stringify(localPayload));
  incompletePayload.originalText = "把这个加到这个里面";
  lastIntelligentRequest = null;
  await window.autolabLocalSemantic.plan(incompletePayload);
  assert(lastIntelligentRequest === null, "incomplete resolution must not call AI");
  assert(!semantic.innerHTML.includes("容器间定量移液"), "incomplete local result must clear the previous operation chain");
  assert(elements.get("intent-summary").innerHTML.includes("请补充移液体积"), "incomplete local input should display a clarification");
  elements.get("clarification-input").value = "移液体积为10ml";
  await elements.get("clarification-submit").listeners.click();
  assert(lastLocalSemanticRequest.parameters.operations[0].arguments.sourceObject.objectId === "bottle_1", "clarification should retain the local object binding");
  assert(semantic.innerHTML.includes("容器间定量移液"), "local volume clarification should regenerate the operation chain");

  console.log("MQTT preprocessing and planning smoke test passed");
}, 50);

function assert(condition, message) {
  if (!condition) {
    console.error(`FAILED: ${message}`);
    process.exit(1);
  }
}
