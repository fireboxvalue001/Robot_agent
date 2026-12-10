// Real HTTP and Chrome smoke with a local fake model. No devices or cloud calls.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const {spawn}=require('node:child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const root=path.resolve(__dirname,'..'),temporary=fs.mkdtempSync(path.join(os.tmpdir(),'vd10-candidate-'));
const listen=s=>new Promise(resolve=>s.listen(0,'127.0.0.1',()=>resolve(s.address().port))),sleep=ms=>new Promise(r=>setTimeout(r,ms));
let server,app,browser,calls=[],rejectPlanning=false,rejectedReview=false;
const key='candidate-local-test-key';
function answer(body){
  const p=JSON.parse(body.messages[1].content),role=body.messages[0].content.split('当前职责：').pop();
  assert(!('baseline' in p));assert(!('seed' in p));calls.push(role);
  let value;
  if(role==='planning'){
    if(rejectPlanning)return {model:body.model,choices:[{finish_reason:'stop',message:{content:'{"free_text":"not allowed"}'}}]};
    const sorted=[...p.call_templates].sort((a,b)=>p.reorder_groups.findIndex(g=>g.includes(a.id))-p.reorder_groups.findIndex(g=>g.includes(b.id)));
    value={candidates:[{id:'A',goal_ids:p.goals.map(g=>g.id),calls:sorted.map(s=>({template_id:s.id,operation_id:s.registered_operation})),dependencies:[],strategy:'scope_coverage'}],preferred_id:'A',unresolved_goal_ids:[]};
  }else if(role==='review'){
    assert(p.review_options);assert(p.response_schema.$defs.Assessment.enum);
    if(!rejectedReview){
      rejectedReview=true;
      value={assessments:[{candidate_id:'A',verdict:'revise',findings:[{type:'wrong_order',step_ids:[p.call_templates[0].id],evidence_ref:'PROJECT.4.1'}]}],selected_id:'A',patches:[]};
    }else value={assessments:p.review_options.map(c=>c.assessment_options[0]),selected_id:p.candidates[0].id,patches:[]};
  }
  else value={groups:p.phase_options.map(phase=>({phase_ids:[phase.id],wording:'requirements'})),layout:'wide'};
  return {model:body.model,choices:[{finish_reason:'stop',message:{content:JSON.stringify(value)}}],usage:{prompt_tokens:100,completion_tokens:50}};
}
(async()=>{
  server=http.createServer(async(req,res)=>{try{assert.equal(req.headers.authorization,'Bearer '+key);let text='';for await(const c of req)text+=c;res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(answer(JSON.parse(text))));}catch(e){res.writeHead(500);res.end('{}');}});
  const modelPort=await listen(server),probe=http.createServer(),port=await listen(probe);await new Promise(r=>probe.close(r));
  const env={...process.env,MQTT_ENABLED:'false',DEEPSEEK_API_KEY:'',AGENT_HARNESS_API_KEY:key,AGENT_HARNESS_BASE_URL:`http://127.0.0.1:${modelPort}/v1`,AGENT_HARNESS_ALLOW_LOCAL_MODEL:'true',AGENT_HARNESS_DB:path.join(temporary,'old.sqlite3'),AGENT_PLANNING_DB:path.join(temporary,'new.sqlite3'),AGENT_HARNESS_MODEL_PROFILES:'{"default":{"model":"fake-model"}}'};
  app=spawn(path.join(root,'.venv','Scripts','python.exe'),['-m','uvicorn','backend.server:app','--host','127.0.0.1','--port',String(port)],{cwd:root,env,stdio:'ignore',windowsHide:true});
  const base=`http://127.0.0.1:${port}`;let ready=false;for(let i=0;i<200;i++){try{ready=(await fetch(base+'/api/agent-planning/status')).ok;}catch{}if(ready)break;await sleep(100);}assert(ready,'startup failed');
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  const page=await browser.newPage({viewport:{width:1800,height:1100}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base);await page.waitForSelector('#candidate-planning-open');
  assert.equal(await page.locator('.result-panel #agent-planning-test').count(),1);
  assert.equal(await page.locator('.flow-panel #candidate-planning-open').count(),0);
  assert.equal(await page.locator('.flow-panel #agent-harness-open').count(),1);
  const task='VD10机械臂触屏查看质量状态',response=await fetch(base+'/api/planner/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:task,scenario_id:'vd10_screen_robot_quality',knowledge_mode:'demo',model_mode:'deterministic'})});
  const plan=await response.json();assert.equal(response.status,200);
  await page.evaluate(({plan,task})=>{document.getElementById('intent-input').value=task;receivePlannerResult(plan);},{plan,task});
  const original=await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),cards=await page.locator('#semantic-flow').innerHTML();
  await page.locator('#candidate-planning-open').click();await page.waitForFunction(()=>!document.getElementById('candidate-start').disabled);await page.locator('#candidate-start').click();
  await page.waitForFunction(()=>document.getElementById('candidate-status').textContent.includes('已完成'),{},{timeout:30000});
  assert.deepEqual(calls,['planning','review','review','presentation']);
  assert.equal(await page.locator('#candidate-result .planning-error').count(),0);
  assert(!(await page.locator('#candidate-result .planning-compare').textContent()).includes('步骤先后可能不合理'));
  assert.equal(await page.locator('#agent-planning-dialog .planning-compare svg').count(),2);
  assert.equal(await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),original);
  assert.equal(await page.locator('#semantic-flow').innerHTML(),cards);
  const download=page.waitForEvent('download');await page.locator('#candidate-export').click();const file=await download,record=JSON.parse(fs.readFileSync(await file.path(),'utf8'));
  assert.equal(record.result.conclusion,'logical_candidate');assert.equal(record.execution_allowed,false);assert(!JSON.stringify(record).includes(key));
  assert.equal(record.result.stages.review.accepted_attempt,2);assert(!record.result.stages.review.error);
  assert.equal(record.result.stages.review.attempts[0].accepted,false);
  if(process.env.PLANNING_SCREENSHOT)await page.locator('#agent-planning-dialog').screenshot({path:process.env.PLANNING_SCREENSHOT});
  rejectPlanning=true;await page.locator('#candidate-start').click();await page.waitForFunction(()=>document.getElementById('candidate-status').textContent.includes('部分未完成'),{},{timeout:30000});
  assert.equal(await page.locator('#agent-planning-dialog .planning-compare section').nth(1).locator('svg').count(),0);
  assert.equal(await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),original);assert.deepEqual(errors,[]);
  console.log('Candidate planning browser passed: appended C4 pane, old C3 entry/cards unchanged, three real HTTP stages, independent export and no rule fallback.');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{
  if(browser)await browser.close();if(app&&app.exitCode===null){const exit=new Promise(r=>app.once('exit',r));app.kill();await exit;}if(server)await new Promise(r=>server.close(r));
  const resolved=path.resolve(temporary);if(resolved.startsWith(path.resolve(os.tmpdir())+path.sep)&&path.basename(resolved).startsWith('vd10-candidate-'))fs.rmSync(resolved,{recursive:true,force:true});
});
