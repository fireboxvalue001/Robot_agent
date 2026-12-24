'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');
const root = path.resolve(__dirname, '..');
const context = vm.createContext({document:{querySelector:()=>null}});
vm.runInContext(fs.readFileSync(path.join(root,'agent-harness.js'),'utf8'),context);
const view = context.AgentHarnessView;
assert.equal(view.escape('<script>"&'), '&lt;script&gt;&quot;&amp;');
const wf = {execution_allowed:false,phases:[{id:'p',label:'old',diagram:{combine_with:'q',functions:['internal'],shape:'decision'}}],
  nodes:[{id:'n',phase_id:'p',on_pass:'end',on_fail:'n',operation_id:'existing'}]};
const before = JSON.stringify(wf);
const output = {phases:[{phase_id:'p',title:'检查样品',subtitle:'不满足条件时停止复核',parameter_fields:[]}]};
const candidate = view.definition(wf,output);
assert.equal(JSON.stringify(wf),before);
assert.equal(JSON.stringify(candidate.nodes),JSON.stringify(wf.nodes));
assert.equal(candidate.phases[0].diagram.combine_with,undefined);
assert.equal(candidate.phases[0].diagram.shape,'decision');
assert.equal(candidate.execution_allowed,false);
assert.equal(candidate.phases[0].diagram.user_facing,true);
const marked = view.definition(wf,output,[{step_ids:['n'],title:'请核对前一步结果'}]);
assert.match(marked.phases[0].diagram.subtitle,/待核对：请核对前一步结果/);
assert.equal(JSON.stringify(marked.nodes),JSON.stringify(wf.nodes));
assert.equal(view.label('pass'),'检查通过');
assert.match(view.capabilitySummary({missing_operations:[]},wf),/未发现缺失能力/);
const unbound=view.capabilitySummary({missing_operations:[],uncovered_actions:[
  {step:'P03.01',name:'取用试剂',reason:'未编排<script>'}]},wf);
assert.match(unbound,/P03.01 · 取用试剂/);
assert.doesNotMatch(unbound,/未发现缺失能力|<script>/);
const gap=view.capabilitySummary({missing_operations:[{name:'抓取试管',step_ids:['n'],reason:'能力库中没有对应操作'}]},wf);
assert.match(gap,/抓取试管/);
assert.match(gap,/所在步骤：old/);
assert.match(gap,/能力库中没有对应操作/);
assert(!view.capabilitySummary({missing_operations:[{name:'<script>',step_ids:[],reason:'missing'}]},wf).includes('<script>'));
for(const status of ['queued','running','failed','interrupted','disabled']) {
  const message=view.pendingVisualization(status);
  assert(!message.includes('<svg'));
  assert(!message.includes('原流程参考预览'));
  assert(message.includes('流程图'));
}
assert.equal(view.location(wf,['n']),'old');
assert.throws(()=>view.definition(wf,{phases:[]}));
const models={decomposition:'a',capability:'a',ordering:'b',visualization:'a'};
assert.equal(view.variants('ablation',models).length,5);
assert.equal(view.variants('models',models).length,2);
assert.throws(()=>view.variants('models',{capability:'a',ordering:'a',visualization:'a'}));
console.log('Agent harness immutable diagram and experiment variants passed.');
