"use strict";
const fs = require('fs'), vm = require('vm'), assert = require('assert'), path = require('path');
const root = path.resolve(__dirname, '..');
const library = JSON.parse(fs.readFileSync(path.join(root, 'data/meta-operations.json'), 'utf8'));
const byId = new Map(library.meta_operations.map(op => [op.id, op]));
const scene = JSON.parse(fs.readFileSync(path.join(root, 'knowledge/planner_scenarios/huajiao_madu_detection.json'), 'utf8'));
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
const params = Object.fromEntries(Object.entries(scene.parameters).filter(([,p]) => p.default !== undefined)
  .map(([key,p]) => [key,{value:p.default,label:p.label,unit:p.unit,source:'provided_document'}]));
const definition = {...scene, resources:[], parameters:params,
  clarifications:Object.entries(scene.parameters).filter(([k,p]) => !(k in params) && (!p.stage || p.stage==='planning'))
    .map(([field,p])=>({...p,kind:'parameter',field,related_steps:[]})), nodes:scene.nodes.map(n => ({...n,
  arguments:n.input_bindings || {}, status:n.requires.some(k => !(k in params))?'needs_input':'covered', reason:'尚未执行',
  ...(n.operation_id ? {operation_version:byId.get(n.operation_id).version} : {})}))};
const html = ctx.renderConfiguredWorkflow(definition);
for (const label of ['制备系列标准液','标准点测量','标准曲线','70℃','40℃','初滤液25mL','二次定容',
  '254nm','吸光度范围判断与含量计算','人工确认取样与复测']) assert(html.includes(label), label);
assert(html.includes('<polygon'));
assert(!html.includes('extraction-loop-arrow'), 'one-time range check must not be rendered as a retry loop');
assert(html.includes('data-phase-edge="P09:finish"'));
assert(html.includes('data-phase-edge="P09:range_review"'));
const svg = html.slice(html.indexOf('<svg'), html.indexOf('</svg>'));
for (const forbidden of ['能力调用','项检查','定义已匹配','流程控制节点','待补信息见阶段详情','使用能力：','均质','示例量取样']) {
  assert(!svg.includes(forbidden), `Main diagram must not include ${forbidden}`);
}
for (const text of ['搅拌均匀后取样','定容至100mL','最先流出的25mL','待填写：本次目标取样质量',
  '停止计算，由人员确认取样和复测方法']) assert(svg.includes(text), text);
assert(!svg.includes('待确认mL'));
assert(svg.includes('class="flow-requirement flow-requirement-field"'));
assert(svg.includes('data-flow-jump-field="sample_target_g"'));
assert(svg.includes('data-flow-jump-field="methanol_ml"'));
assert(!svg.includes('data-flow-jump-kind="external"'));
assert(svg.includes('点击填写'));
assert(!svg.includes('查看对接'));
assert(!svg.includes('等待对照液配方和空白处理方法确认'));
for (const link of svg.matchAll(/<a\b[^>]*class="flow-requirement[^>]*>([\s\S]*?)<\/a>/g)) {
  assert(!link[1].includes('<rect'), 'parameter navigation must be inline text, not a second box');
}
assert(html.includes('参考文档阶段：样品预热、均质与示例量取样'), 'source titles remain traceable inside details');
assert.equal((svg.match(/class="extraction-svg-title">P0[1-9]/g) || []).length,9);
assert(!html.includes('否，返回'));
assert(!html.includes('索氏'));
assert(!html.includes('湿式检测'));
const clarifications = ctx.renderConfiguredClarifications({clarifications:[{kind:'parameter',field:'primary_profile',
  label:'首次定容操作方案编号',type:'string',related_steps:[],instruction:'确认定容器具及是否转移，不默认锥形瓶具有刻度。'}]});
assert(clarifications.includes('确认定容器具及是否转移'));
ctx.receivePlannerResult({status:'needs_input', workflow_definition:definition,
  reasoning_trace:{validation:{},decision:{logical_executable:false}}});
ctx.renderFlow(ctx.validateWorkflow());
const count = definition.nodes.filter(n => n.operation_id).length;
assert.equal((get('semantic-flow').innerHTML.match(/draggable="true"/g) || []).length, count);
assert.equal((get('physical-flow').innerHTML.match(/data-step-id=/g) || []).length, count);
assert(get('semantic-flow').innerHTML.includes('从两次称量计算实际样品净质量'));
assert(get('semantic-flow').innerHTML.includes('读取二次定容样液吸光度'));
assert(get('semantic-flow').innerHTML.includes('文档阶段：P01'));
assert(get('semantic-flow').innerHTML.includes('文档阶段：P09'));
assert(get('semantic-flow').innerHTML.includes('底色表示类别，不代表报错'));
assert.equal(ctx.validateWorkflow().physicalReady, false);
get('library-search').value = '紫外分光光度计';
ctx.renderLibrary();
assert(get('operation-library').innerHTML.includes('uv_spectrophotometer.meta.read_absorbance'));
assert(get('operation-library').innerHTML.includes('uv_spectrophotometer.meta.fit_standard_curve'));

const stagedParams = {...params, sample_target_g:{value:0.1},methanol_ml:{value:50}};
const pending = Object.entries(scene.parameters).filter(([k]) => !(k in stagedParams))
  .map(([field,spec]) => ({...spec,field,related_steps:[],instruction:spec.instruction || '执行前确认'}));
const staged = {...definition, parameters:stagedParams, clarifications:[], pending_requirements:pending,
  method_fields:[], external_modules:scene.external_modules,
  readiness:{draft_ready:true,execution_ready:false,method_inputs_complete:false,method_revision:'test'},
  nodes:definition.nodes.map(n => ({...n, planning_blocked:false,
    status:n.requires.some(k => !(k in stagedParams))?'needs_input':'covered'}))};
const stagedHtml = ctx.renderConfiguredWorkflow(staged);
const stagedSvg = stagedHtml.slice(stagedHtml.indexOf('<svg'), stagedHtml.indexOf('</svg>'));
assert(stagedSvg.includes('加入50mL甲醇'));
const phaseText = (diagram,id) => diagram.match(new RegExp(`<g data-phase-id="${id}">([\\s\\S]*?)</g>`))[1].replace(/<[^>]*>/g,'');
assert(phaseText(stagedSvg,'P04').includes('目标质量0.1g取样'));
for(const text of ['100mL锥形瓶','加塞密封','磁力搅拌器及搅拌棒','静置冷却至室温']) {
  assert(phaseText(stagedSvg,'P06').includes(text),text);
}
assert(phaseText(stagedSvg,'P07').includes('用移液管移取后续1mL滤液至100mL容量瓶'));
assert(phaseText(stagedSvg,'P03').includes('后续再代入样品读数计算含量'));
const partial = {...definition,parameters:{...params,sample_target_g:{value:0.23}},
  clarifications:definition.clarifications.filter(f=>f.field!=='sample_target_g')};
const partialDiagram = ctx.renderConfiguredWorkflow(partial);
assert(phaseText(partialDiagram,'P04').includes('目标质量0.23g取样'));
assert(!phaseText(partialDiagram,'P04').includes('待填写'));
assert(phaseText(partialDiagram,'P06').includes('静置冷却至室温'));
assert(partialDiagram.includes('data-flow-jump-field="methanol_ml"'));
const custom = {...staged,parameters:{...stagedParams,sample_target_g:{value:0.23},methanol_ml:{value:43}}};
const customDiagram = ctx.renderConfiguredWorkflow(custom);
assert(phaseText(customDiagram,'P04').includes('目标质量0.23g取样'));
assert(phaseText(customDiagram,'P06').includes('加入43mL甲醇'));
assert(!phaseText(customDiagram,'P06').includes('加液量待填写'));
assert(!stagedSvg.includes('待填写：'));
assert(!stagedSvg.includes('data-flow-jump-kind="field"'));
assert(!stagedSvg.includes('data-flow-jump-kind="external"'));
assert(!stagedSvg.includes('等待加热和搅拌状态反馈'));
const failedDiagram = ctx.renderConfiguredWorkflow({...staged,nodes:staged.nodes.map(n=>n.id==='ventilation'
  ? {...n,status:'unsupported',reason:'接口停用'} : n)});
assert(failedDiagram.includes('所需操作不可用：核对甲醇操作工位通风状态'));
assert(failedDiagram.includes('stroke="#ff6b6b"'));
assert(failedDiagram.includes('data-flow-jump-kind="phase"'));
const grouped = ctx.renderConfiguredClarifications(staged);
assert(!grouped.includes('方法信息（首次配置，可复用）'));
assert(!grouped.includes('外部模块对接状态'));
assert(!grouped.includes('data-external-modules'));
assert(!grouped.includes('data-deferred-requirements'));
assert(!grouped.includes('data-extraction-field="dataset_id"'));
assert(!grouped.includes('data-extraction-field="timeout_s"'));
assert(!grouped.includes('data-extraction-field="retained_ml"'));
for (const module of scene.external_modules) for (const field of module.parameter_fields) {
  assert(!grouped.includes(`data-extraction-field="${field}"`),field);
}
assert(!grouped.includes('设备控制模块'));
assert(!grouped.includes('数据处理模块'));
assert.equal(staged.external_modules.length,4,'hiding panels must not remove module contracts');
assert(staged.pending_requirements.length>0,'execution requirements remain preserved');
assert(!grouped.includes('data-save-method-draft'));
ctx.receivePlannerResult({status:'success', workflow_definition:staged,
  reasoning_trace:{validation:{},decision:{logical_executable:true}}});
assert.equal(ctx.validateWorkflow().semanticReady,true);
assert.equal(ctx.validateWorkflow().physicalReady,false);
assert(ctx.semanticStageStatus(ctx.validateWorkflow()).label.includes('草案已生成'));
ctx.renderFlow(ctx.validateWorkflow());
assert.equal(get('simulate-execution').disabled,true);
assert(get('semantic-flow').innerHTML.includes('外部接口待就绪（无需填写内部编号）'));

const storage = new Map();
const adapter = {setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)};
const methodInput = (field,value) => ({dataset:{extractionField:field},value,checkValidity:()=>true});
const inputs = [methodInput('blank_profile','按已确认方法处理甲醇空白'),methodInput('speed_rpm','200')];
const form = {querySelectorAll:()=>inputs};
const reusable = {...staged,scenario_id:'generic_method_test',external_modules:[],method_fields:[
  {field:'blank_profile',label:'空白方法',type:'string'}, {field:'speed_rpm',label:'搅拌转速',type:'number'}]};
assert.equal(ctx.configuredMethodDraft(form,reusable,adapter,'save'),2);
assert(![...storage.values()][0].includes('dataset_id'));
inputs[0].value=''; inputs[1].value='300';
assert.equal(ctx.configuredMethodDraft(form,reusable,adapter,'load'),1);
assert.equal(inputs[1].value,'300','saved values must not overwrite current input');
assert.equal(inputs[0].value,'按已确认方法处理甲醇空白');
assert.throws(()=>ctx.configuredMethodDraft(form,{...reusable,readiness:{method_revision:'changed'}},adapter,'load'));

const actualErrorNode = {...staged.nodes.find(n => n.id === 'ventilation'),status:'unsupported',reason:'测试：操作接口不可用'};
const failed = {...staged,nodes:staged.nodes.map(n=>n.id===actualErrorNode.id?actualErrorNode:n)};
ctx.receivePlannerResult({status:'failed',workflow_definition:failed,
  reasoning_trace:{validation:{},decision:{status:'UNSUPPORTED',logical_executable:false}}});
ctx.renderFlow(ctx.validateWorkflow());
assert(get('semantic-flow').innerHTML.includes('核对甲醇操作工位通风状态：测试：操作接口不可用'));
console.log('Huajiao: independent small-step diagram, non-loop range branches and C2 draggable cards passed');
