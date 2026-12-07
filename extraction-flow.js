"use strict";

function extractionEscape(value) {
  return String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#039;");
}

function fillConfiguredDraftDefaults(container) {
  let filled = 0;
  for (const input of container.querySelectorAll("[data-extraction-field][data-draft-default]")) {
    if (input.value.trim()) continue;
    input.value = input.dataset.draftDefault;
    if (!input.checkValidity()) { input.value = ""; continue; }
    input.dataset.draftFilled = "true";
    filled++;
  }
  return filled;
}

function renderConfiguredClarifications(definition, section = "planning") {
  const esc = extractionEscape;
  const entries = definition.clarifications || [];
  const parameters = entries.filter(item => item.kind === "parameter");
  const blockers = entries.filter(item => item.kind !== "parameter");
  const methodSection = section === "method";
  const methodPanel = !methodSection && definition.method_fields?.length
    ? renderConfiguredClarifications({clarifications: definition.method_fields, scenario_id: definition.scenario_id}, "method") : "";
  const deferred = (definition.pending_requirements || []).filter(item => ["execution", "runtime"].includes(item.stage));
  const modules = definition.external_modules || [];
  const deferredPanel = modules.length ? ""
    : deferred.length ? `<details class="clarification-checklist-details" data-deferred-requirements><summary class="clarification-checklist-heading"><strong>设备配置与运行数据</strong><span>${deferred.length} 项 · 无需在此填写 · 点击展开</span></summary><div class="clarification-checklist-body"><p>这些信息不阻断流程草案。执行前从设备配置取得等待上限、检查间隔和接液量；测量数据由执行反馈或有效数据导入提供，不自动编造。</p>${deferred.map(item => `<article><b>${item.stage === "runtime" ? "运行时提供" : "设备配置"}：${esc(item.label)}</b><p>${esc(item.instruction)}</p></article>`).join("")}</div></details>` : "";
  const prerequisites = (definition.usage_prerequisites || []).length ? `<details class="clarification-checklist-details clarification-method-review"><summary class="clarification-checklist-heading"><strong>流程使用前提与注意事项</strong><span>不阻断编排 · 点击展开</span></summary><div class="clarification-checklist-body">${definition.usage_prerequisites.map(item => `<article><b>${esc(item.label)}</b><p>${esc(item.instruction)}</p>${item.checks?.length ? `<ul>${item.checks.map(check => `<li>${esc(check)}</li>`).join("")}</ul>` : ""}</article>`).join("")}</div></details>` : "";
  if (!entries.length) return `<p class="clarification-complete">${modules.length ? "本次实验输入已补齐；设备执行仍需独立确认。" : definition.readiness ? "本次实验输入已补齐；方法、设备配置与运行数据仍需就绪，不代表可以执行。" : "本次没有待补参数；设备与现场条件仍需独立确认。"}</p>` + prerequisites + methodPanel + deferredPanel;
  return `<details class="clarification-checklist-details${methodSection ? ' clarification-method-config' : ''}"><summary class="clarification-checklist-heading"><strong>${methodSection ? "方法信息（首次配置，可复用）" : "本次需要补充什么"}</strong><span>${methodSection ? `${parameters.filter(item => item.current_value !== undefined).length}/${parameters.length} 项已填写 · 不阻断草案` : `${parameters.length} 项参数 · ${blockers.length} 项其他待处理`} · 点击展开</span></summary><div class="clarification-checklist-body">
    <p>${methodSection ? "填写实际方法说明，不需要编造方案编号。可保存到当前浏览器并在相同场景手动复用；只是编排填写内容，不代表方法已审核或已绑定执行接口。" : "可以直接填写或选择草案默认值，检查后再应用。默认值仅用于快速完善编排草案，不代表方法已审核、设备已就绪或已获得实测数据。"}</p>
    ${methodSection ? '<div class="clarification-checklist-actions"><button class="button" type="button" data-save-method-draft>保存方法填写内容</button><button class="button" type="button" data-load-method-draft>复用上次方法填写内容</button></div>' : ""}
    ${parameters.some(item => item.draft_default !== undefined && item.type !== "boolean") ? '<div class="clarification-checklist-actions"><button class="button" type="button" data-fill-draft-defaults>填入编排草案默认值</button><small>只填空白项，请核对后再点击下方“应用”。</small></div>' : ""}
    ${blockers.map(item => `<article class="clarification-blocker"><b>${esc(item.label)}</b><p>${esc(item.instruction)}</p>${item.questions?.length ? `<ul>${item.questions.map(question => `<li>${esc(question)}</li>`).join("")}</ul>` : ""}${item.configuration_notice ? `<p><b>系统配置：</b>${esc(item.configuration_notice)}</p>` : ""}${item.format ? `<small>处理完成后填写：${esc(item.format)}</small>` : ""}</article>`).join("")}
    ${parameters.length ? `<div class="clarification-fields">${parameters.map((item, index) => {
      const steps = [...new Set(item.related_steps || [])];
      const inputType = item.type || "number";
      const hasDefault = item.draft_default !== undefined && inputType !== "boolean";
      const id = `extraction-${section}-field-${index}`;
      const attributes = `id="${id}" data-extraction-field="${esc(item.field)}"${methodSection ? ' data-method-field="true"' : ''} data-label="${esc(item.label)}" data-unit="${esc(item.unit || "")}" data-input-type="${esc(inputType)}"${hasDefault ? ` data-draft-default="${esc(item.draft_default)}"` : ""}`;
      const choices = item.enum || (inputType === "boolean" ? ["是", "否"] : null);
      const input = choices ? `<select ${attributes}><option value="">请选择确认值</option>${choices.map(value => `<option value="${esc(typeof value === "boolean" ? value ? "是" : "否" : value)}"${value === item.current_value ? ' selected' : ''}>${esc(typeof value === "boolean" ? value ? "是" : "否" : value)}</option>`).join("")}</select>`
        : methodSection && inputType === "string" ? `<textarea ${attributes} rows="3" maxlength="${esc(item.maxLength || 300)}" placeholder="填写具体方法说明，不需要内部编号">${esc(item.current_value ?? '')}</textarea>`
        : `<input ${attributes} value="${esc(item.current_value ?? '')}" type="${inputType === "number" ? "number" : "text"}" ${item.minimum !== undefined ? `min="${esc(item.minimum)}"` : ""} ${item.maximum !== undefined ? `max="${esc(item.maximum)}"` : ""} step="${item.integer ? "1" : "any"}" placeholder="${methodSection ? '填写方法说明或确认值' : '请填写确认值'}">`;
      return `<label class="clarification-field" for="${id}"><b>${esc(item.label)}</b><small>用于：${esc(steps.slice(0, 2).join("、"))}${steps.length > 2 ? `等${steps.length}处` : ""}</small>
        ${item.instruction ? `<small>${esc(item.instruction)}</small>` : ""}
        <span class="clarification-number">${input}<span>${esc(item.unit || "")}</span></span>
        ${hasDefault ? `<small>草案默认值：${esc(item.draft_default)} ${esc(item.unit || "")}；${esc(item.draft_default_note || "需核对后使用")}</small>` : ""}
        <small>文字填写格式：${esc(item.format)}</small></label>`;
    }).join("")}</div><div class="clarification-checklist-actions"><button class="button primary" type="button" data-apply-extraction-fields>应用已填写项并重新编排</button><small>点击应用才提交；已提交内容如需更改，请修改主输入中对应值，避免出现冲突。不代替方法审批和物理条件确认。</small></div>` : ""}</div></details>${prerequisites}${methodPanel}${deferredPanel}`;
}

function jumpToConfiguredRequirement(trigger, definition, root = document) {
  const { flowJumpKind: kind, flowJumpField: field, flowJumpPhase: phase } = trigger.dataset;
  const checklist = root.getElementById("clarification-checklist");
  let target;
  if (kind === "field") {
    target = [...(checklist?.querySelectorAll("[data-extraction-field]") || [])].find(input => input.dataset.extractionField === field);
  } else if (kind === "phase") {
    target = [...root.querySelectorAll("[data-phase-details]")].find(item => item.dataset.phaseDetails === phase);
  }
  if (!target) return false;
  for (let parent = target; parent; parent = parent.parentElement) {
    if (parent.tagName === "DETAILS") parent.open = true;
  }
  for (const old of root.querySelectorAll(".flow-jump-target")) old.classList.remove("flow-jump-target");
  target.classList.add("flow-jump-target");
  if (kind !== "field") target.setAttribute("tabindex", "-1");
  target.scrollIntoView({ block: "center", inline: "nearest" });
  target.focus({ preventScroll: true });
  return true;
}

function configuredMethodDraft(container, definition, storage, mode) {
  const fields = definition?.method_fields || [];
  if (!fields.length) return 0;
  const signature = JSON.stringify([definition.readiness?.method_revision, fields.map(f => [f.field, f.label, f.type, f.unit, f.enum, f.minimum, f.maximum])]);
  const key = `autolab-method-draft:${definition.scenario_id}`;
  const inputs = [...container.querySelectorAll("[data-method-field]")];
  if (mode === "save") {
    const values = {};
    for (const input of inputs) {
      if (!fields.some(f => f.field === input.dataset.extractionField)) continue;
      if (!input.value.trim()) continue;
      if (!input.checkValidity()) throw new Error("请先检查方法填写内容");
      values[input.dataset.extractionField] = input.value;
    }
    if (!Object.keys(values).length) return 0;
    storage.setItem(key, JSON.stringify({signature, values}));
    return Object.keys(values).length;
  }
  const raw = storage.getItem(key);
  if (!raw) return 0;
  const saved = JSON.parse(raw);
  if (saved.signature !== signature || !saved.values || typeof saved.values !== "object") throw new Error("方法字段已更新，请重新填写并保存");
  let count = 0;
  for (const input of inputs) {
    const value = saved.values[input.dataset.extractionField];
    if (input.value.trim() || typeof value !== "string" || !fields.some(f => f.field === input.dataset.extractionField)) continue;
    input.value = value;
    if (!input.checkValidity()) { input.value = ""; continue; }
    count++;
  }
  return count;
}

function renderConfiguredWorkflow(definition) {
  const groups = new Map();
  for (const phase of definition.phases || []) groups.set(phase.id, []);
  for (const node of definition.nodes || []) {
    const phase = node.phase_id || "default";
    if (!groups.has(phase)) groups.set(phase, []);
    groups.get(phase).push(node);
  }
  const labels = new Map(definition.nodes.map((node) => [node.id, node.label]));
  const esc = extractionEscape;
  const pendingLabels = new Map([...(definition.clarifications || []), ...(definition.pending_requirements || [])].map(f => [f.field, f.label]));
  const phaseItems = [...groups].filter(([, nodes]) => nodes.length).map(([phaseId, nodes]) => {
    const phaseConfig = definition.phases?.find(item => item.id === phaseId);
    const phase = phaseConfig?.label || "流程步骤";
    const missing = nodes.filter((node) => node.status !== "covered");
    const loops = nodes.filter((node) => node.kind === "loop_check");
    return `<details class="extraction-phase" data-phase-details="${esc(phaseId)}"><summary><b>${esc(phase)}</b><span>${nodes.length} 步 · ${missing.length ? `${missing.length} 处待处理` : "定义已匹配"}${loops.length ? " · 含恒重循环" : ""}</span></summary>
      <div class="extraction-node-list">${phaseConfig?.document_label ? `<p>参考文档阶段：${esc(phaseConfig.document_label)}</p>` : ""}${nodes.map((node) => {
        const call = OperationDisplay.describe({ label: node.label, capabilityName: node.operation_name,
          display: node.display, bindings: node.arguments || node.input_bindings, parameters: definition.parameters });
        const isCheck = ["loop_check", "decision", "guard"].includes(node.kind);
        const branches = [];
        for (const [key, label] of [["on_pass", "是"], ["on_fail", "否，更新上次质量后返回"], ["on_limit", "达到循环上限"], ["on_timeout", "超时"], ["on_error", "异常"]]) {
          if (node[key]) branches.push(`<span>${esc(node.display?.branch_labels?.[key] || (key === "on_fail" ? "否，返回" : label))} → ${esc(labels.get(node[key]) || node[key])}</span>`);
        }
        const next = node.next ? `<small>↓ ${esc(labels.get(node.next) || node.next)}</small>` : "";
        const params = (node.requires || []).map((key) => {
          const binding = definition.parameters[key];
          return binding ? `${binding.label || key}=${binding.value}${binding.unit || ""}（${binding.source === "draft_default" ? "编排草案默认值，待审核" : binding.source === "provided_document" ? "实验文档" : binding.source === "user_supplement" ? "用户补充方案" : "用户输入"}）` : `待就绪：${pendingLabels.get(key) || key}`;
        });
        return `<article class="extraction-node ${node.status === "covered" ? "matched" : "missing"}${isCheck ? " condition" : ""}">
          <div class="extraction-node-title"><span>${isCheck ? "◇ 判断" : node.kind === "compute" ? "计算" : node.kind === "monitored_hold" ? "持续监测" : "操作"}</span><b>${esc(call.title)}</b></div>
          ${call.capabilityName ? `<p>使用能力：${esc(call.capabilityName)}</p>` : ""}
          ${call.summary ? `<p>${esc(call.summary)}</p>` : ""}
          <p>${esc(node.reason)}</p>${node.display?.notice ? `<p>${esc(node.display.notice)}</p>` : ""}
          ${params.length ? `<details><summary>参数及来源</summary><p>${esc(params.join("；"))}</p></details>` : ""}
          ${node.data_refs?.length ? `<details><summary>引用前面步骤的数据</summary><p>${esc(node.data_refs.map((ref) => {const [id, field] = ref.split("."); return `${labels.get(id) || id}：${field}`;}).join("；"))}</p></details>` : ""}
          ${branches.length ? `<div class="extraction-branches">${branches.join("")}</div>` : ""}${next}
        </article>`;
      }).join("")}</div></details>`;
  }).join('<div class="extraction-phase-arrow">↓</div>');
  const scope = definition.task_scope;
  const scopeNotice = scope?.mode === "needs_selection"
    ? '<p class="chip chip-warning">尚未确定本次操作范围，请在C1待补清单中选择；当前不会生成完整实验流程。</p>' : "";
  return `<div class="extraction-workflow">${scopeNotice}
    ${definition.readiness ? `<p class="chip chip-warning">${definition.external_modules?.length ? "当前为流程草案，不代表已执行或可直接执行设备。" : "当前展示完整流程草案。标记节点仍需方法、设备配置或运行数据就绪，不能据此执行设备。"}</p>` : ""}
    ${Object.values(definition.parameters || {}).some(item => item.source === "draft_default") ? '<p class="chip chip-warning">本流程含编排草案默认值，使用前需按设备与方法核对；不可据此直接实机执行。</p>' : ""}
    ${renderConfiguredDiagram(groups, definition)}
    <details><summary>展开各阶段的单步动作、参数和分支</summary><div class="extraction-overview">${phaseItems}</div></details>${definition.external_modules?.length ? "" : `<details><summary>待绑定的设备与执行配置</summary>${definition.resources.map((resource) => `<p>${esc(resource.name || resource.id)}：${resource.type === "screen_adapter_profile" ? esc(resource.notice) : `${esc(resource.device_id || "设备待绑定")} / ${esc(resource.location_id || "位置待登记")}`}</p>`).join("")}</details>`}
    <details><summary>结构化流程定义（交接用）</summary><pre>${esc(JSON.stringify(definition, null, 2))}</pre></details></div>`;
}

function renderConfiguredDiagram(groups, definition) {
  const esc = extractionEscape;
  const configs = new Map((definition.phases || []).map(phase => [phase.id, phase]));
  const combinedInto = new Map();
  for (const [id, nodes] of groups) {
    const other = configs.get(id)?.diagram?.combine_with;
    if (other && nodes.length && groups.get(other)?.length) combinedInto.set(other, id);
  }
  const phases = [...groups].filter(([id, nodes]) => nodes.length && !configs.get(id)?.exception && !combinedInto.has(id));
  let shapes = "", edges = "";
  let y = 25;
  const positions = new Map();
  for (const [phaseId, phaseNodes] of phases) {
    const config = configs.get(phaseId) || {label:"流程步骤"};
    const diagram = config.diagram || {};
    const userFacing = diagram.user_facing === true;
    const combined = combinedInto.get(diagram.combine_with) === phaseId;
    const nodes = combined ? [...phaseNodes, ...groups.get(diagram.combine_with)] : phaseNodes;
    const combinedLabel = diagram.combined_label || config.label;
    const phase = combined ? (definition.task_scope?.mode === "partial" ? combinedLabel.replace(/^\d+\.\s*/, "") : combinedLabel) : config.label;
    const loopNode = nodes.find((node) => node.kind === "loop_check");
    const loop = diagram.shape === "decision" || Boolean(loopNode);
    const condition = diagram.shape === "condition";
    const missing = nodes.filter((node) => node.status !== "covered").length;
    const unsupported = nodes.filter(node => node.status === "unsupported");
    const actions = nodes.filter(node => node.operation_id);
    const singleCall = actions.length === 1 ? OperationDisplay.describe({ label: actions[0].label, capabilityName: actions[0].operation_name,
      display: actions[0].display, bindings: actions[0].arguments || actions[0].input_bindings, parameters: definition.parameters }) : null;
    const checkCount = nodes.filter(node => ["guard", "decision", "loop_check"].includes(node.kind)).length;
    const heading = singleCall && actions[0].display?.title && !diagram.preserve_title
      ? `${phase.match(/^\d+\.\s*/)?.[0] || ""}${singleCall.title}` : phase;
    const titleLines = OperationDisplay.wrap(heading, userFacing && (loop || condition) ? 18 : 24);
    const capabilityLines = !userFacing && singleCall?.capabilityName ? OperationDisplay.wrap(`使用能力：${singleCall.capabilityName}`) : [];
    const functionLines = (diagram.functions || []).flatMap(label => OperationDisplay.wrap(label));
    const subtitleTemplate = userFacing && diagram.subtitle_without_parameters && [...(diagram.subtitle || "").matchAll(/\{\{([a-z0-9_]+)\}\}/g)].some(match => definition.parameters[match[1]]?.value === undefined)
      ? diagram.subtitle_without_parameters : diagram.subtitle;
    const subtitle = subtitleTemplate ? subtitleTemplate.replace(/\{\{([a-z0-9_]+)\}\}/g, (_, key) => {
      const parameter = definition.parameters[key];
      const value = parameter?.value;
      if (value !== undefined) return String(value);
      return "待确认";
    }) : userFacing ? "" : `${actions.length ? `${actions.length}次能力调用 · ${checkCount}项检查` : `${nodes.length}个流程控制节点`} · ${missing ? `${missing}处待补充` : "定义已匹配"}`;
    const fields = (definition.clarifications || []).filter(field => field.kind === "parameter" && nodes.some(node => node.requires?.includes(field.field)));
    const color = userFacing ? unsupported.length ? "#ff6b6b" : fields.length ? "#e6c15a" : missing ? "#75879f" : "#4dcd9c"
      : missing ? "#e6c15a" : "#4dcd9c";
    const pendingText = !userFacing || !missing ? "" : unsupported.length
      ? `所需操作不可用：${unsupported.map(node => node.label).join("、")}`
      : fields.length ? `待填写：${fields.map(field => field.label).join("、")}`
      : "";
    const subtitleLines = userFacing ? OperationDisplay.wrap(subtitle, loop || condition ? 22 : 28) : [subtitle];
    const notices = !pendingText ? [] : unsupported.length ? [{ kind: "phase", text: pendingText, action: "查看问题" }]
      : fields.map(field => ({ kind: "field", field: field.field, text: `待填写：${field.label}`, action: "点击填写" }));
    for (const notice of notices) {
      notice.lines = OperationDisplay.wrap(`${notice.text}（${notice.action}）`, loop || condition ? 20 : 26);
    }
    const lines = [...titleLines, ...capabilityLines, ...functionLines, ...subtitleLines];
    const lineCount = lines.length + notices.reduce((sum, notice) => sum + notice.lines.length, 0);
    const height = userFacing ? loop || condition ? Math.max(168, lineCount * 36 + 32) : Math.max(80, lineCount * 21 + 30)
      : loop || condition ? 108 : Math.max(68, (titleLines.length + capabilityLines.length + functionLines.length + 1) * 21 + 24);
    const middle = y + height / 2;
    positions.set(phaseId, {top:y, bottom:y+height, middle});
    shapes += `<g data-phase-id="${esc(phaseId)}"><title>${esc(phase)}：${userFacing ? esc([subtitle, pendingText].filter(Boolean).join("；")) : missing ? `${missing}个节点待补充` : "逻辑定义已匹配，尚未执行"}</title>`;
    shapes += loop || condition
      ? `<polygon points="410,${y} 610,${middle} 410,${y + height} 210,${middle}" fill="#28243f" stroke="${color}"/>`
      : `<rect x="210" y="${y}" width="400" height="${height}" rx="8" fill="#1d2b35" stroke="${color}"/>`;
    if ((loop || condition) && !userFacing) {
      shapes += `<text x="410" y="${middle - 7}" class="extraction-svg-title">${esc(phase)}</text><text x="410" y="${middle + 16}">${esc(subtitle)}</text>`;
    } else {
      const firstY = middle - (lineCount - 1) * 10.5;
      shapes += lines.map((line, index) => `<text x="410" y="${firstY + index * 21}"${index < titleLines.length ? ' class="extraction-svg-title"' : ""}>${esc(line)}</text>`).join("");
    }
    let noticeY = middle - (lineCount - 1) * 10.5 + lines.length * 21;
    for (const notice of notices) {
      const href = notice.kind === "phase" ? "#reasoning-trace" : "#clarification-checklist";
      shapes += `<a href="${href}" tabindex="0" class="flow-requirement flow-requirement-${notice.kind}" data-flow-jump-kind="${notice.kind}" data-flow-jump-phase="${esc(phaseId)}"${notice.field ? ` data-flow-jump-field="${esc(notice.field)}"` : ""} aria-label="${esc(notice.text + '，' + notice.action)}">${notice.lines.map((line,index) => `<text x="410" y="${noticeY + index * 21}">${esc(line)}</text>`).join("")}</a>`;
      noticeY += notice.lines.length * 21;
    }
    shapes += "</g>";
    if (loop) {
      const limit = definition.parameters[diagram.limit_ref || loopNode?.max_iterations_ref]?.value;
      const repeatLines = diagram.repeat_lines || ["否：返回重试"];
      edges += `<path d="M210 ${middle} H65 V${y - 24} H410" stroke="#d2def2" stroke-width="2.3" stroke-dasharray="5 4"/><path d="M410 ${y - 24} V${y - 18}" stroke="#d2def2" stroke-width="2.3"/><polygon class="extraction-loop-arrow" points="402,${y - 18} 418,${y - 18} 410,${y - 2}" fill="#d2def2" stroke="none"/>${repeatLines.map((line, index) => `<text x="125" y="${middle - 9 + index * 20}">${esc(line)}</text>`).join("")}`;
      shapes += userFacing ? `<text x="742" y="${middle - 8}">重复后仍未满足要求</text><text x="742" y="${middle + 14}">停止并复核</text>`
        : `<text x="742" y="${middle - 8}">循环上限：${limit || "待补充"}${limit ? "次" : ""}</text><text x="742" y="${middle + 14}">达到上限 → 停止复核</text>`;
    } else if (missing && !userFacing) shapes += `<text x="740" y="${middle + (condition ? 30 : 0)}" fill="#efcf7b">待补信息见阶段详情</text>`;
    y += height + 42;
  }
  const nodesById = new Map(definition.nodes.map(node => [node.id,node]));
  const phaseEdges = new Map();
  for (const node of definition.nodes) {
    const fromId = combinedInto.get(node.phase_id) || node.phase_id;
    const from = positions.get(fromId);
    if (!from) continue;
    for (const [branch,label] of [["next",""],["on_pass","是"],["on_fail","否"],["on_limit","达到上限"],["on_error","异常"],["on_timeout","超时"]]) {
      const target = nodesById.get(node[branch]);
      const toId = target && (combinedInto.get(target.phase_id) || target.phase_id);
      const to = positions.get(toId);
      if (!to || toId === fromId) continue;
      const key = `${fromId}:${toId}`;
      if (!phaseEdges.has(key)) phaseEdges.set(key, {from, to, labels:new Set()});
      const edgeLabel = label || (branch === "next" ? configs.get(fromId)?.diagram?.next_label : "");
      if (edgeLabel) phaseEdges.get(key).labels.add(edgeLabel);
    }
  }
  for (const [key, {from, to, labels}] of phaseEdges) {
    const label = [...labels].join(" / ");
    const adjacent = to.top > from.bottom && to.top - from.bottom < 50;
    edges += `<g data-phase-edge="${esc(key)}">` + (adjacent
      ? `<path d="M410 ${from.bottom} V${to.top - 3}" marker-end="url(#extraction-arrow)"/>${label ? `<text x="435" y="${from.bottom + 20}">${esc(label)}</text>` : ""}`
      : `<path d="M610 ${from.middle} H850 V${to.middle} H613" marker-end="url(#extraction-arrow)"/><text x="825" y="${from.middle-8}">${esc(label || "继续")}</text>`) + "</g>";
  }
  shapes += `<text x="450" y="${y + 10}">异常或超时 → 对应异常处理分支 → 人工复核</text>`;
  return `<div class="extraction-chart"><svg viewBox="0 0 910 ${y + 40}" role="group" aria-label="${esc(definition.name || "实验")}流程图"><defs><marker id="extraction-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6" fill="#9dacbf" stroke="none"/></marker></defs><g fill="none" stroke="#9dacbf" stroke-width="1.7">${edges}</g>${shapes}</svg></div>`;
}

// Historical function names remain available for cached clients.
function renderExtractionWorkflow(definition) { return renderConfiguredWorkflow(definition); }
function renderExtractionClarifications(definition) { return renderConfiguredClarifications(definition); }

function renderEditorFeedback(steps, feedback, reference) {
  const esc = extractionEscape;
  const issues = feedback.issues || [];
  const important = issues.filter(issue => issue.severity !== "warning");
  let shapes = "", edges = "", y = 24;
  for (const [index, step] of steps.entries()) {
    const call = OperationDisplay.describe({label:step.callLabel || step.operation.name, capabilityName:step.operation.name,
      display:step.callDisplay, bindings:step.inputBindings || step.params, parameters:reference?.parameters});
    const problems = important.filter(issue => issue.step_id === step.id);
    const color = problems.some(issue => issue.severity === "error") ? "#ff6b6b" : problems.length ? "#e6c15a" : "#4dcd9c";
    const lines = OperationDisplay.wrap(`${index + 1}. ${call.title}`);
    const height = Math.max(70, (lines.length + 1) * 21 + 22);
    if (index) edges += `<path d="M410 ${y - 34} V${y - 3}" marker-end="url(#editor-preview-arrow)"/>`;
    shapes += `<g data-editor-step="${esc(step.id)}"><title>${esc(problems.map(issue=>issue.message).join("；") || "当前编辑顺序，仅草案")}</title><rect x="190" y="${y}" width="440" height="${height}" rx="8" fill="#1d2b35" stroke="${color}"/>`;
    const firstY = y + height / 2 - lines.length * 10.5;
    shapes += lines.map((line,i)=>`<text x="410" y="${firstY + i * 21}" class="extraction-svg-title">${esc(line)}</text>`).join("");
    shapes += `<text x="410" y="${firstY + lines.length * 21}">${esc(problems.length ? `需处理${problems.length}项，见对应卡片` : step.documentStage || "编辑草案，未执行")}</text></g>`;
    y += height + 34;
  }
  const notes = important.slice(0, 20).map(issue => {
    const step = steps.find(s => s.id === issue.step_id);
    return `<li>${esc(step ? `${step.callLabel || step.operation.name}：${issue.message}` : issue.message)}</li>`;
  }).join("");
  return `<div class="extraction-workflow"><p class="chip chip-warning">${esc(feedback.notice || "正在自动校验当前编辑内容；不执行设备。")}</p>
    ${feedback.status === "unavailable" ? '<button class="button compact" type="button" data-retry-editor-validation>重试实时校验</button>' : ""}
    ${notes ? `<ul class="editor-feedback-issues">${notes}</ul>` : ""}
    <p>当前卡片顺序实时预览。此图不是完整条件执行图，不能用卡片排序代替判断、等待或异常分支。</p>
    ${steps.length ? `<div class="extraction-chart"><svg viewBox="0 0 820 ${y}" role="img" aria-label="当前编辑卡片顺序"><defs><marker id="editor-preview-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6" fill="#9dacbf" stroke="none"/></marker></defs><g fill="none" stroke="#9dacbf" stroke-width="1.7">${edges}</g>${shapes}</svg></div>` : '<p>当前卡片列表为空，可继续从能力库添加操作。</p>'}
    ${reference ? `<details><summary>原始条件流程（只读参考，分支与安全检查保留）</summary>${renderConfiguredWorkflow(reference)}</details>` : ""}</div>`;
}
