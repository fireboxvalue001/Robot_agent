"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const downloadedLinks = [];

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.textContent = "";
  }
  append(node) { this.children.push(node); }
  replaceChildren() { this.children = []; }
  addEventListener(event, fn) { this.listeners[event] = fn; }
  click() { downloadedLinks.push(this); }
  text() { return [this.textContent, ...this.children.map((node) => node.text())].join(" "); }
}

const elements = new Map();
const el = (id) => {
  if (!elements.has(id)) elements.set(id, new Element(id));
  return elements.get(id);
};
const report = fs.readFileSync(process.argv[2], "utf8");
const context = {
  AbortController, setTimeout, clearTimeout,
  document: { getElementById: el, createElement: (tag) => new Element(tag) },
  fetch: () => { throw new Error("Offline viewer must not make network requests"); }
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../offline-eval-view.js"), "utf8"), context);

(async () => {
  const input = el("offline-eval-file");
  input.files = [{ size: report.length, text: async () => report }];
  await input.listeners.change();
  assert.match(el("offline-eval-message").textContent, /72/);
  assert.match(el("offline-eval-summary").text(), /24\/24/);
  assert.match(el("offline-eval-detail").text(), /V1 → V2/);
  assert.match(el("offline-eval-detail").text(), /补观测并等待/);
  const picker = el("offline-eval-run");
  picker.value = "0";
  picker.listeners.change();
  assert.match(el("offline-eval-detail").text(), /符合预期/);
  input.files = [{ size: 2, text: async () => "{}" }];
  await input.listeners.change();
  assert.match(el("offline-eval-message").textContent, /导入失败/);
  assert.equal(el("offline-eval-picker").hidden, true);
  assert.equal(el("offline-eval-detail").children.length, 0);
  const rejected = JSON.stringify({kind: "offline_evaluation", version: 1, simulation_only: true,
    candidate_plan: {validation: {passed: false, issues: [{code: "MISSING_PARAMETER", field: "hold_seconds"}]}},
    runs: [{case_id: "plan_validation", outcome: "stopped", passed: false}], summary: {}});
  input.files = [{size: rejected.length, text: async () => rejected}];
  await input.listeners.change();
  assert.match(el("offline-eval-summary").text(), /候选计划被拦截/);
  assert.match(el("offline-eval-summary").text(), /hold_seconds/);
  assert.match(el("offline-eval-summary").text(), /请补充：静置时长/);
  assert.match(el("offline-eval-message").textContent, /尚未运行模拟/);
  assert.equal(el("offline-eval-picker").hidden, true);
  assert.equal(el("offline-eval-detail").children.length, 0);
  let payload = {planner_result: {plan_id: "plan_current"}};
  context.window = {getOfflineEvaluationInput: () => payload};
  let requests = 0;
  context.fetch = async (url, options) => {
    requests++;
    assert.equal(url, "/api/offline-evaluation/run");
    assert.equal(options.method, "POST");
    assert.deepEqual(JSON.parse(options.body), {payload});
    assert.equal(el("offline-eval-current").disabled, true);
    return {ok: true, json: async () => JSON.parse(report)};
  };
  await el("offline-eval-current").listeners.click();
  assert.equal(requests, 1);
  assert.match(el("offline-eval-message").textContent, /已自动完成 72/);
  assert.equal(el("offline-eval-current").disabled, false);
  if (process.argv[3]) {
    const experimentReport = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
    experimentReport.experiment.cases[0].title = '=HYPERLINK("invalid")';
    const text = JSON.stringify(experimentReport);
    input.files = [{size: text.length, text: async () => text}];
    await input.listeners.change();
    assert.match(el("offline-eval-summary").text(), /实验对照汇总/);
    assert.match(el("offline-eval-summary").text(), /错误计划自动拦截测试：3\/3/);
    assert.equal(el("offline-eval-summary-csv").disabled, false);
    const blobs = [];
    context.Blob = Blob;
    context.URL = {createObjectURL: blob => {blobs.push(blob); return "blob:test";}, revokeObjectURL() {}};
    el("offline-eval-summary-csv").listeners.click();
    el("offline-eval-cases-csv").listeners.click();
    assert.equal(downloadedLinks[0].download, "offline-experiment-summary.csv");
    assert.equal(downloadedLinks[1].download, "offline-experiment-cases.csv");
    const bytes = new Uint8Array(await blobs[0].arrayBuffer());
    assert.deepEqual([...bytes.slice(0, 3)], [239, 187, 191]);
    assert.match(await blobs[0].text(), /任务完成率/);
    assert.match(await blobs[0].text(), /10\/15 \(66.7%\)/);
    assert.match(await blobs[1].text(), /'=HYPERLINK/);
    assert.match(await blobs[1].text(), /""invalid""/);
    input.files = [{size: rejected.length, text: async () => rejected}];
    await input.listeners.change();
    assert.equal(el("offline-eval-summary-csv").disabled, true);
    assert.equal(el("offline-eval-cases-csv").disabled, true);
  }
  assert.equal(el("offline-eval-download").disabled, false);

  context.window.getOfflineEvaluationInput = () => {throw new Error("请先生成编排结果");};
  await el("offline-eval-current").listeners.click();
  assert.equal(requests, 1);
  assert.match(el("offline-eval-message").textContent, /请先生成编排结果/);
  assert.equal(el("offline-eval-download").disabled, true);

  context.window.getOfflineEvaluationInput = () => payload;
  context.fetch = async () => ({ok: false, status: 422, json: async () => ({detail: "当前流程尚无对应模拟规则"})});
  await el("offline-eval-current").listeners.click();
  assert.match(el("offline-eval-message").textContent, /尚无对应模拟规则/);
  context.fetch = async () => ({ok: false, status: 404, json: async () => ({})});
  await el("offline-eval-current").listeners.click();
  assert.match(el("offline-eval-message").textContent, /重启后端/);

  context.fetch = async () => {
    payload = {planner_result: {plan_id: "plan_replaced"}};
    return {ok: true, json: async () => JSON.parse(report)};
  };
  await el("offline-eval-current").listeners.click();
  assert.match(el("offline-eval-message").textContent, /编排结果已变化/);
  assert.equal(el("offline-eval-detail").children.length, 0);

  let finish;
  context.fetch = () => new Promise(resolve => {finish = resolve;});
  const pending = el("offline-eval-current").listeners.click();
  await el("offline-eval-current").listeners.click(); // Duplicate click ignored.
  input.files = [{size: rejected.length, text: async () => rejected}];
  await input.listeners.change();
  finish({ok: true, json: async () => JSON.parse(report)});
  await pending;
  assert.match(el("offline-eval-summary").text(), /候选计划被拦截/);
  assert.equal(el("offline-eval-current").disabled, false);
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
