"use strict";
const fs = require('fs'), vm = require('vm'), assert = require('assert'), path = require('path');
const root = path.resolve(__dirname, '..');
const library = JSON.parse(fs.readFileSync(path.join(root, 'data/meta-operations.json'), 'utf8'));
const byId = new Map(library.meta_operations.map(op => [op.id, op]));
const scene = JSON.parse(fs.readFileSync(path.join(root, 'knowledge/planner_scenarios/soxhlet_simulation.json'), 'utf8'));
const elements = new Map();
const get = id => {
  if (!elements.has(id)) elements.set(id, {value:'', innerHTML:'', textContent:'', addEventListener(){}, classList:{toggle(){}}});
  return elements.get(id);
};
const ctx = vm.createContext({document:{getElementById:get, querySelectorAll:()=>[]}, window:{}, library});
for (const file of ['operation-display.js', 'extraction-flow.js', 'app.js']) {
  vm.runInContext(fs.readFileSync(path.join(root,file),'utf8').replace(/initialize\(\);\s*$/, ''), ctx);
}
vm.runInContext('loadMetaOperationLibrary(library); renderAll = () => {}; showToast = () => {};', ctx);
const definition = {...scene, resources:[], parameters:{}, nodes:scene.nodes.map(n => ({...n,
  arguments:n.input_bindings || {}, status:'covered', reason:'仅用于模拟验证，尚未执行',
  ...(n.operation_id ? {operation_version:byId.get(n.operation_id).version} : {})}))};
const html = ctx.renderConfiguredWorkflow(definition);
for (const label of ['空提取瓶称量','烧瓶加入模拟萃取液','样品称量','装入滤纸筒','模拟烘干除水',
  '放置提取瓶','安装索氏提取管','将滤纸筒放入索氏提取管','安装冷凝管','接通冷凝水',
  '模拟回流抽提','回收模拟液','取下样品包','模拟烘干提取瓶','冷却称重','计算演示含量']) {
  assert(html.includes(label), label);
}
assert(!html.includes('丝杆夹爪'));
assert(!html.includes('元操作链起点'));
assert(!html.includes('恒重循环'));
for (const edge of ['empty_weigh:dose_liquid', 'dose_liquid:sample_weigh', 'sample_weigh:load_thimble',
  'place_flask:install_tube', 'install_tube:insert_thimble', 'insert_thimble:install_condenser',
  'cool_weigh:calculate_content', 'calculate_content:finish']) {
  assert(html.includes(`data-phase-edge="${edge}"`), edge);
}
assert.equal((html.match(/data-phase-edge=/g) || []).length, 19);
const count = definition.nodes.filter(n => n.operation_id).length;
ctx.receivePlannerResult({status:'success', workflow_definition:definition,
  reasoning_trace:{validation:{},decision:{logical_executable:true}}});
ctx.renderFlow(ctx.validateWorkflow());
assert.equal((get('semantic-flow').innerHTML.match(/draggable="true"/g) || []).length, count);
assert.equal((get('physical-flow').innerHTML.match(/data-step-id=/g) || []).length, count);
assert(get('semantic-flow').innerHTML.includes('向提取瓶加入清水'));
assert(get('semantic-flow').innerHTML.includes('计算演示含量'));
assert.equal(ctx.validateWorkflow().physicalReady, false);
console.log('Soxhlet simulation: functional diagram, registered draggable cards and physical gate passed');
