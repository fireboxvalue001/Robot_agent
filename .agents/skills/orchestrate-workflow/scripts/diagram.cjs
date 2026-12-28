// Use the project's graph view on the archived plan. No live UI or equipment calls.
const fs = require("node:fs");
const vm = require("node:vm");
const {createHash} = require("node:crypto");
const escapeHtml = value => String(value ?? "").replaceAll("&","&amp;")
  .replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#039;");
const data = fs.readFileSync(0);
const plan = JSON.parse(data.toString("utf8"));
const hash = createHash("sha256").update(data).digest("hex");
const source = fs.readFileSync("document-draft.js","utf8");
const html = vm.runInNewContext(source + "\nDocumentDraft.graph(plan)", {plan,escapeHtml}, {timeout:15000});
const groups = new Set(plan.phases.map(step => step.source_phase || step.id));
if (!groups.size || (html.match(/<article class="doc-node/g)||[]).length !== groups.size)
  throw Error("Incomplete diagram");
const style = fs.readFileSync("workflow-docs.css","utf8");
process.stdout.write('<!doctype html><html lang="zh-CN"><meta charset="utf-8">' +
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">' +
  '<meta name="workflow-sha256" content="'+hash+'"><title>'+escapeHtml(plan.name)+'</title><style>'+
  style+'\nbody{background:#090b10;color:#e8edf5;font:16px/1.6 system-ui;margin:2em auto;padding:0 16px;max-width:850px}'+
  '*{box-sizing:border-box}header{text-align:center;margin-bottom:20px} .doc-jump{cursor:default}</style>'+
  '<body><header>'+escapeHtml(plan.name)+' · '+escapeHtml(plan.version)+' · 静态流程图，仅供审查</header>'+
  '<main>'+html+'</main></body></html>');
