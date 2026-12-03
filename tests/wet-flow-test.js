"use strict";
const fs = require('fs'), vm = require('vm'), assert = require('assert'), path = require('path');
const root = path.resolve(__dirname, '..');
const ctx = vm.createContext({});
for (const file of ['operation-display.js','extraction-flow.js','app.js']) {
  if (file === 'app.js') break;
  vm.runInContext(fs.readFileSync(path.join(root,file),'utf8'),ctx);
}
for (const id of ['wet_detection_demo','wet_powder_demo']) {
  const def = JSON.parse(fs.readFileSync(path.join(root,'knowledge/planner_scenarios',id+'.json'),'utf8'));
  def.resources = [];
  def.parameters = {};
  def.nodes = def.nodes.map(n=>({...n,status:'needs_input',reason:'待补参数'}));
  const html = ctx.renderConfiguredWorkflow(def);
  assert(html.includes('<svg'));
  assert(!/恒重|皮革|索氏|萃取物/.test(html));
  if (id === 'wet_detection_demo') {
    for(const text of ['样品瓶开盖','稀释液','试管摇匀','滑台送样','点击面板']) assert(html.includes(text),text);
    assert(!html.includes('vibration_feeder.meta.feed'));
  } else assert(!html.includes('panel_clicker.meta.click'));
}
console.log('Wet workflows: independent phases, diagrams and capability calls passed');
