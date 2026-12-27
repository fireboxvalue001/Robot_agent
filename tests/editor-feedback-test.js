"use strict";
const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const root=path.resolve(__dirname,'..');
const library=JSON.parse(fs.readFileSync(path.join(root,'data/meta-operations.json'),'utf8'));
const scene=JSON.parse(fs.readFileSync(path.join(root,'knowledge/planner_scenarios/vd10_screen_robot_quality.json'),'utf8'));
const ops=new Map(library.meta_operations.map(op=>[op.id,op]));
const definition={...scene,resources:[],parameters:{},nodes:scene.nodes.map(n=>({...n,status:'covered',reason:'尚未执行',
  arguments:n.input_bindings || {},...(n.operation_id?{operation_version:ops.get(n.operation_id).version}:{})}))};
const trace={validation:{},decision:{status:'PHYSICAL_PENDING',logical_executable:true}};
const elements=new Map();
const get=id=>{
  if(!elements.has(id))elements.set(id,{value:'',innerHTML:'',textContent:'',addEventListener(){},classList:{toggle(){}}});
  return elements.get(id);
};
const requests=[];
const context=vm.createContext({document:{getElementById:get,querySelectorAll:()=>[]},window:{},library,
  fetch:(url,options)=>new Promise((resolve,reject)=>requests.push({url,body:JSON.parse(options.body),resolve,reject}))});
for(const file of ['operation-display.js','extraction-flow.js','app.js','reference/legacy-input.js']) {
  vm.runInContext(fs.readFileSync(path.join(root,file),'utf8').replace(/initialize\(\);\s*$/,''),context);
}
vm.runInContext('loadMetaOperationLibrary(library);showToast=()=>{};renderAll=()=>{renderFlow(validateWorkflow());if(editorFeedback)renderReasoningTrace();};',context);
const drain=()=>new Promise(resolve=>setImmediate(resolve));
const respond=(request,status,issues=[])=>request.resolve({ok:true,json:async()=>({revision:request.body.revision,status,issues,
  error_count:issues.filter(i=>i.severity==='error').length,pending_count:issues.filter(i=>i.severity==='pending').length,
  execution_allowed:false,notice:'只校验手工草案，不执行设备'})});

(async()=>{
  const reset=()=>context.receivePlannerResult({status:'success',workflow_definition:structuredClone(definition),reasoning_trace:structuredClone(trace)});
  reset();
  const original=vm.runInContext('JSON.stringify(latestReasoningTrace)',context);
  context.addMetaOperation('robot.meta.envelop_grasp');
  assert.equal(get('semantic-state').textContent,'实时校验中');
  assert.equal(vm.runInContext('JSON.stringify(latestReasoningTrace)',context),original,'editing must not rewrite original model evidence');
  await drain();
  assert.equal(requests.length,1);
  assert.equal(requests[0].url,'/api/planner/editor/validate');
  const added=requests[0].body.steps.at(-1).step_id;
  respond(requests[0],'needs_input',[{step_id:added,severity:'pending',message:'缺少操作对象',code:'MISSING_INPUT'}]);
  await drain();
  assert.equal(get('semantic-state').textContent,'实时校验：待完善1项');
  assert(get('semantic-flow').innerHTML.includes('缺少操作对象'));
  assert(get('reasoning-trace').innerHTML.includes('原始条件流程（只读参考'));
  assert(get('reasoning-trace').innerHTML.includes(`data-editor-step="${added}"`));
  assert(!get('semantic-flow').innerHTML.includes('请重新编排和校验'));
  const first=requests[0].body.steps[0].step_id;
  context.moveWorkflowStep(added,first);
  await drain();
  assert.equal(requests[1].body.steps[0].step_id,added);
  context.removeWorkflowStep(added);
  await drain();
  assert.equal(requests.length,3);
  respond(requests[2],'valid');
  await drain();
  assert(get('semantic-state').textContent.includes('实时校验通过'));
  respond(requests[1],'invalid',[{step_id:first,severity:'error',message:'旧请求的顺序问题',code:'ORDER_CONFLICT'}]);
  await drain();
  assert(get('semantic-state').textContent.includes('实时校验通过'),'older responses must not overwrite newer edits');
  assert(!get('semantic-flow').innerHTML.includes('旧请求的顺序问题'));
  assert.equal(context.validateWorkflow().physicalReady,false);
  assert.equal(get('simulate-execution').disabled,true);
  let snapshot=context.getExecutionArchiveSnapshot();
  assert.equal(snapshot.plan.editor_projection.live_validation.status,'valid');
  assert.equal(snapshot.plan.editor_projection.dirty,true);
  assert.equal(snapshot.execution_records.length,3);
  assert(snapshot.execution_records.every(r=>r.status==='pending'));
  assert.deepEqual(JSON.parse(JSON.stringify(snapshot.plan.definition)),definition);

  context.addMetaOperation('robot.meta.envelop_grasp');
  await drain();
  requests[3].reject(new Error('test network failure'));
  await drain();
  assert.equal(get('semantic-state').textContent,'实时校验服务不可用');
  assert(get('reasoning-trace').innerHTML.includes('data-retry-editor-validation'));
  assert.equal(vm.runInContext('workflow.length',context),4);
  context.invalidateReasoningTrace('重试');
  context.renderAll();
  await drain();
  respond(requests[4],'valid');
  await drain();
  assert(get('semantic-state').textContent.includes('实时校验通过'));
  snapshot=context.getExecutionArchiveSnapshot();
  assert.equal(snapshot.execution_records.length,4);
  assert(snapshot.execution_records.some(r=>r.step_id===requests[4].body.steps.at(-1).step_id));

  context.addMetaOperation('robot.meta.envelop_grasp');
  await drain();
  reset();
  respond(requests[5],'invalid',[{severity:'error',message:'过期错误',code:'EXPIRED'}]);
  await drain();
  assert.equal(get('semantic-state').textContent,'匹配通过');
  assert.equal(vm.runInContext('editorFeedback',context),null);
  assert.equal(vm.runInContext('workflow.length',context),3);
  console.log('Realtime editor: add, reorder, remove, latest-response wins, retry, archive and execution lock passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
