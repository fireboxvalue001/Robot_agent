"use strict";

(() => {
  const input = document.getElementById("offline-eval-file");
  if (!input) return;
  const el = (id) => document.getElementById(id);
  const picker = el("offline-eval-run");
  const detail = el("offline-eval-detail");
  const rollup = el("offline-eval-summary");
  const notice = el("offline-eval-message");
  const runButton = el("offline-eval-current");
  const download = el("offline-eval-download");
  const summaryDownload = el("offline-eval-summary-csv");
  const casesDownload = el("offline-eval-cases-csv");
  let lastReport = null;
  const policy = { fixed: "固定分支", global: "全流程搜索", local: "依赖定位局部修正" };
  const fields = { hold_seconds: "静置时长", sample_name: "样品标识", label_confirmed: "样品标识已核对",
    target_location: "静置位置", storage_mode: "存放方式", object_id: "操作对象",
    target_location_id: "目标位置", operation_id: "操作", control_profile_id: "设备控制配置" };
  const steps = { pick: "抓取样品", move: "移动样品", release: "释放样品", hold: "定时静置" };
  const issueText = {
    PLANNER_NOT_PASSED: "当前编排尚未通过，请先补充任务信息或处理编排问题。",
    MISSING_PARAMETER: "请补充", INVALID_PARAMETER: "参数值不符合要求，请核对",
    INVALID_OPERATION_INPUT: "操作参数缺失或格式不正确，请核对",
    MISSING_REQUIRED_STEP: "缺少必要步骤", ORDER_OR_COVERAGE_INVALID: "步骤顺序或覆盖范围不符合当前模拟规则。",
    UNKNOWN_OR_DISABLED_OPERATION: "操作未登记或已停用", OPERATION_MISMATCH: "操作与当前模拟规则不匹配",
    OPERATION_VERSION_MISMATCH: "操作版本已变化，请重新编排。", BINDING_MISMATCH: "参数来源与流程定义不一致",
    CONTROL_EDGE_CHANGED: "流程衔接或判断条件与模拟规则不一致", SCENARIO_MISMATCH: "计划场景与模拟规则不匹配。",
    ENTRY_MISMATCH: "当前完整流程与模拟片段范围不一致，暂不能验证。",
    UNSUPPORTED_PLAN_CONTRACT: "当前计划格式尚未支持，不能自动补齐步骤后验证。",
    INVALID_NODES: "流程节点格式不正确。", DUPLICATE_STEP_ID: "流程步骤编号重复。",
    BROKEN_OR_CYCLIC_CHAIN: "流程存在断开的连接或循环。", UNMODELLED_STEP: "步骤尚无模拟规则",
    NODE_KIND_CHANGED: "步骤类型与模拟规则不一致", UNSUPPORTED_BRANCH: "当前分支尚无模拟规则",
    INVALID_PARAMETERS: "任务参数格式不正确。", INVALID_BINDING: "操作参数来源格式不正确",
    UNRESOLVED_BINDING: "无法确定操作参数的来源"
  };
  const actions = { repair: "重建受影响步骤", verified_retry: "确认未生效后重试", observe_and_wait: "补观测并等待" };
  const events = { environment_event: "模拟环境事件", precheck: "前置检查", dispatch: "模拟下发",
    effect_check: "效果核对", reobserve_effect: "重新观测结果", revision: "计划更新",
    observe_and_wait: "等待并复查", wait_check: "静置条件核对", verified: "步骤已验证",
    goal_check: "目标检查", terminal: "运行结束" };
  const outcomes = { completed: "模拟目标达成", stopped: "已停止", pass: "满足", failed: "不满足",
    unknown: "证据不足", success: "返回成功", timeout: "返回超时", error: "返回失败" };
  const reasons = { goal_verified: "目标证据满足", fixed_branch_stop: "固定分支转异常复核",
    observation_budget_exhausted: "观察预算用完", effect_unverified_no_repeat: "效果未确认，禁止重发",
    effect_unknown_no_repeat: "效果未知，禁止重发", budget_exhausted: "运行预算用完",
    goal_not_verified: "最终目标未验证" };
  const str = (value) => typeof value === "string" ? value : "";
  const list = (value) => Array.isArray(value) ? value : [];
  const add = (parent, tag, value, className) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value) node.textContent = value;
    parent.append(node);
    return node;
  };
  const label = (labels, value) => Object.hasOwn(labels, str(value)) ? labels[value] : str(value);
  let runs = [];
  let loadVersion = 0;
  const summaryColumns = [
    ["策略", "policy"], ["案例数", "total"], ["任务完成率", "completion_rate"],
    ["正确停止率", "correct_stop_rate"], ["异常恢复率", "recovery_rate"], ["符合预期比例", "expectation_rate"],
    ["重复下发数", "repeat_dispatches"], ["等待修订数", "wait_revisions"], ["重试修订数", "retry_revisions"],
    ["插入修订数", "insertion_revisions"], ["插入步骤数", "inserted_steps"],
    ["修正候选总数", "repair_candidates"], ["搜索状态总数", "search_states"],
    ["约束违反数", "constraint_violations"], ["错误完成数", "false_completions"]
  ];
  const caseColumns = [["策略", "policy"], ["案例ID", "case_id"], ["案例", "title"],
    ["预期结果", "expected_outcome"], ["实际结果", "outcome"], ["符合预期", "passed"],
    ["属于可恢复异常", "recovery_case"], ["模拟时刻数", "ticks"], ["下发数", "dispatches"], ...summaryColumns.slice(6)];
  function cellValue(value, key) {
    if (value && typeof value === "object" && "denominator" in value) {
      return value.denominator ? `${value.numerator}/${value.denominator} (${(100 * value.value).toFixed(1)}%)` : "不适用（分母为0）";
    }
    if (typeof value === "boolean") return value ? "是" : "否";
    if (key === "policy") return label(policy, value);
    if (key === "outcome" || key === "expected_outcome") return label(outcomes, value);
    return value == null ? "未提供" : String(value);
  }
  function table(parent, columns, rows) {
    const scroll = add(parent, "div", "", "offline-experiment-table");
    const grid = add(scroll, "table");
    const head = add(add(grid, "thead"), "tr");
    for (const [title] of columns) add(head, "th", title);
    const body = add(grid, "tbody");
    for (const row of rows) {
      const line = add(body, "tr");
      for (const [, key] of columns) add(line, "td", cellValue(row[key], key));
    }
  }
  function renderExperiment(experiment) {
    if (!experiment || experiment.version !== 1) {
      add(rollup, "p", "此报告没有实验汇总数据，请重新点击一键验证生成。", "helper");
      return;
    }
    const panel = add(rollup, "details");
    panel.open = true;
    add(panel, "summary", "实验对照汇总（表格可横向滚动）");
    table(panel, summaryColumns, list(experiment.policies));
    for (const definition of Object.values(experiment.definitions || {})) add(panel, "p", str(definition), "helper");
    const controls = experiment.negative_controls;
    if (controls) {
      const negative = add(rollup, "details");
      negative.open = true;
      add(negative, "summary", `错误计划自动拦截测试：${Number(controls.passed)}/${Number(controls.total)}`);
      add(negative, "p", controls.original_unchanged ? "原始计划保持不变；仅对副本注入错误。" : "原始计划一致性检查未通过，请勿使用本次测试结论。");
      table(negative, [["测试", "title"], ["被拦截", "rejected"], ["模拟下发数", "dispatches"], ["符合预期", "passed"]], list(controls.tests));
    }
    const raw = add(rollup, "details");
    add(raw, "summary", "复现依据：配置、文件校验值与模型来源");
    add(raw, "pre", JSON.stringify(experiment.provenance, null, 2));
  }
  function saveFile(content, filename, type) {
    const url = URL.createObjectURL(new Blob([content], {type}));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function saveCsv(columns, rows, name) {
    const escape = (value) => {
      const text = /^[=+\-@\t\r\n]/.test(value) ? "'" + value : value;
      return '"' + text.replace(/"/g, '""') + '"';
    };
    const data = [columns.map(([title]) => title), ...rows.map(row => columns.map(([, key]) => cellValue(row[key], key)))];
    saveFile("\uFEFF" + data.map(row => row.map(escape).join(",")).join("\r\n") + "\r\n", name, "text/csv;charset=utf-8");
  }

  function renderRun() {
    detail.replaceChildren();
    const run = runs[Number(picker.value)];
    if (!run) return;
    const names = { observe_and_wait: "补观测并等待" };
    for (const step of list(run.initial_plan)) if (step) names[str(step.id)] = str(step.label);
    const chain = (ids) => list(ids).map((id) => label(names, id)).filter(Boolean).join(" → ") || "无";
    add(detail, "h3", label(outcomes, run.outcome) + " · " + (run.passed ? "符合预期" : "未达预期"));
    add(detail, "p", label(reasons, run.reason), "helper");
    add(detail, "p", "V1 初始流程：" + chain(list(run.initial_plan).map((step) => step?.id)));
    for (const item of list(run.revisions)) {
      if (!item) continue;
      const panel = add(detail, "article", "", "execution-record");
      add(panel, "strong", `V${Number(item.from_version)} → V${Number(item.to_version)} · ${label(actions, item.action)}`);
      add(panel, "p", "触发：" + str(item.trigger_label) + "；条件：" + list(item.fields).map(str).join("、"));
      add(panel, "p", "保留已验证：" + chain(item.preserved));
      add(panel, "p", "修正前：" + chain(item.before));
      add(panel, "p", "修正后：" + chain(item.after));
    }
    const log = add(detail, "details");
    add(log, "summary", "执行事件与模拟观测");
    for (const item of list(run.trace)) {
      if (!item) continue;
      const row = add(log, "article", "", "execution-record");
      add(row, "strong", `t=${Number(item.tick)} · ${label(events, item.kind)}` + (item.label ? " · " + str(item.label) : ""));
      if (item.feedback || item.result) add(row, "p", [
        item.feedback ? "动作：" + label(outcomes, item.feedback) : "",
        item.result ? "判定：" + label(outcomes, item.result) : ""
      ].filter(Boolean).join("；"));
      if (list(item.fields).length) add(row, "p", "关联条件：" + item.fields.map(str).join("、"));
      if (item.observed || item.patch) {
        const data = add(row, "details");
        add(data, "summary", item.observed ? "当时可见状态" : "模拟状态变更");
        add(data, "p", JSON.stringify(item.observed || item.patch), "helper");
      }
    }
  }

  function clearReport() {
    picker.replaceChildren();
    detail.replaceChildren();
    rollup.replaceChildren();
    el("offline-eval-picker").hidden = true;
    notice.textContent = "";
    runs = [];
    lastReport = null;
    if (download) download.disabled = true;
    if (summaryDownload) summaryDownload.disabled = true;
    if (casesDownload) casesDownload.disabled = true;
  }

  function showReport(report, source = "已导入") {
      if (report?.kind !== "offline_evaluation" || report.version !== 1 ||
          report.simulation_only !== true || !Array.isArray(report.runs) ||
          !report.runs.length || !report.runs.every((run) => run && typeof run.case_id === "string")) {
        throw new Error("请选择运行器生成的离线评测报告");
      }
      runs = report.runs;
      lastReport = report;
      if (download) download.disabled = false;
      if (report.candidate_plan) {
        const candidate = report.candidate_plan;
        add(rollup, "strong", candidate.validation?.passed ? "候选计划校验通过（仅限已建模的模拟范围）" : "候选计划被拦截，未进行模拟执行");
        const seen = new Set();
        for (const issue of list(candidate.validation?.issues)) {
          if (!issue) continue;
          const message = issueText[issue.code] || "计划校验未通过，请查看技术详情。";
          const text = [message, label(steps, issue.step), label(fields, issue.field)].filter(Boolean).join("：");
          if (!seen.has(text)) add(rollup, "p", text);
          seen.add(text);
        }
        const original = add(rollup, "details");
        add(original, "summary", "技术详情：原始错误码、编排输入与验证范围");
        add(original, "pre", JSON.stringify(candidate, null, 2));
        if (candidate.validation?.passed === false) {
          notice.textContent = "计划校验未通过，尚未运行模拟。请在上方补充任务信息后重新编排，再点击验证。";
          return;
        }
      }
      for (const [key, stats] of Object.entries(report.summary || {})) {
        if (!stats) continue;
        add(rollup, "p", `${label(policy, key)}：符合预期 ${Number(stats.passed)}/${Number(stats.total)}；恢复 ${Number(stats.recovered)}/${Number(stats.recovery_cases)}`);
      }
      renderExperiment(report.experiment);
      if (summaryDownload) summaryDownload.disabled = !report.experiment;
      if (casesDownload) casesDownload.disabled = !report.experiment;
      runs.forEach((run, index) => {
        const option = add(picker, "option", label(policy, run.policy) + " · " + (str(run.title) || run.case_id));
        option.value = String(index);
      });
      const changed = runs.findIndex((run) => run.policy === "local" && list(run.revisions).length);
      picker.value = String(Math.max(0, changed));
      el("offline-eval-picker").hidden = false;
      notice.textContent = `${source} ${runs.length} 条离线模拟运行`;
      renderRun();
  }

  picker.addEventListener("change", renderRun);
  input.addEventListener("change", async () => {
    const generation = ++loadVersion;
    clearReport();
    const file = input.files?.[0];
    if (!file) return;
    try {
      if (file.size > 12 * 1024 * 1024) throw new Error("报告超过 12 MB，请按案例导出");
      const report = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
      if (generation !== loadVersion) return;
      showReport(report);
    } catch (error) {
      if (generation === loadVersion) notice.textContent = "导入失败：" + error.message;
    }
  });

  runButton?.addEventListener("click", async () => {
    if (runButton.disabled) return;
    const generation = ++loadVersion;
    clearReport();
    runButton.disabled = true;
    notice.textContent = "正在校验当前计划并运行模拟对照…";
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 60000);
    try {
      const payload = window.getOfflineEvaluationInput();
      const fingerprint = JSON.stringify(payload);
      const response = await fetch("/api/offline-evaluation/run", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ payload }), signal: controller.signal
      });
      const report = await response.json().catch(() => ({}));
      if (generation !== loadVersion) return;
      if (!response.ok) throw new Error(response.status === 404 ? "后端尚未加载新接口，请重启后端并刷新页面" :
        (typeof report.detail === "string" ? report.detail : `验证请求失败：HTTP ${response.status}`));
      if (fingerprint !== JSON.stringify(window.getOfflineEvaluationInput())) {
        throw new Error("编排结果已变化，请重新点击验证");
      }
      showReport(report, "已自动完成");
    } catch (error) {
      if (generation === loadVersion) notice.textContent = "验证未完成：" +
        (error.name === "AbortError" ? "请求超时，请稍后重试" : error.message);
    } finally {
      clearTimeout(timer);
      runButton.disabled = false;
    }
  });

  download?.addEventListener("click", () => {
    if (!lastReport) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(lastReport, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "candidate-report.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  summaryDownload?.addEventListener("click", () => {
    if (lastReport?.experiment) saveCsv(summaryColumns, list(lastReport.experiment.policies), "offline-experiment-summary.csv");
  });
  casesDownload?.addEventListener("click", () => {
    if (lastReport?.experiment) saveCsv(caseColumns, list(lastReport.experiment.cases), "offline-experiment-cases.csv");
  });
})();
