// Local fake model, real HTTP and Chrome. Never uses a production credential or device.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const {spawn}=require('node:child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const root=path.resolve(__dirname,'..'),temporary=fs.mkdtempSync(path.join(os.tmpdir(),'vd10-api-settings-'));
const listen=s=>new Promise(r=>s.listen(0,'127.0.0.1',()=>r(s.address().port))),sleep=ms=>new Promise(r=>setTimeout(r,ms));
const calls=[];let gateway,app,browser;
const oldKey='old-local-browser-test-key',newKey='new-local-browser-test-key';
function answer(body){
  if(body.messages.length===1)return {ok:true};
  const p=JSON.parse(body.messages[1].content),role=body.messages[0].content.split('当前职责：').pop();
  if(p.document_text)return {document_id:null,intent:'unknown',sample:{},tests:[],instruments:[],report_requirements:{},constraints:[],unresolved:['测试文档'],confidence:0};
  if(p.retrieved_operations)return {steps:p.retrieved_operations.map(o=>({operation_id:o.operation_id,evidence_ids:[o.evidence_id]})),unresolved_requests:[]};
  if(p.decision_contract){const c=p.decision_contract;return {decisions:c.questions.map(q=>{
    const choice=q.choices.find(v=>v.id==='pass')||q.choices[0];return {question_id:q.id,choice_id:choice.id,issue_ids:choice.id==='fail'?q.allowed_issue_ids:[]};
  }),views:c.views.map(v=>({phase_id:v.phase_id,title_choice:v.titles[0].id,subtitle_choice:v.subtitles[0].id}))};}
  if(role==='planning'){
    const slots=[...p.call_templates].sort((a,b)=>p.reorder_groups.findIndex(g=>g.includes(a.id))-p.reorder_groups.findIndex(g=>g.includes(b.id)));
    return {candidates:[{id:'A',goal_ids:p.goals.map(g=>g.id),calls:slots.map(s=>({template_id:s.id,operation_id:s.registered_operation})),dependencies:[],strategy:'scope_coverage'}],preferred_id:'A',unresolved_goal_ids:[]};
  }
  if(role==='review')return {assessments:p.review_options.map(c=>c.assessment_options[0]),selected_id:'A',patches:[]};
  if(role==='presentation')return {groups:p.phase_options.map(p=>({phase_ids:[p.id],wording:'requirements'})),layout:'standard'};
  throw Error('unexpected test role');
}
(async()=>{
  gateway=http.createServer(async(req,res)=>{
    try{let raw='';for await(const c of req)raw+=c;const body=JSON.parse(raw);
      assert.equal(req.headers.authorization,'Bearer '+(req.url.startsWith('/a/')?oldKey:newKey));
      calls.push({url:req.url,model:body.model});
      res.writeHead(200,{'Content-Type':'application/json'});
      res.end(JSON.stringify({model:body.model,choices:[{message:{content:JSON.stringify(answer(body))},finish_reason:'stop'}],usage:{prompt_tokens:1,completion_tokens:1}}));
    }catch(error){res.writeHead(400);res.end('{}');}
  });
  const modelPort=await listen(gateway),probe=http.createServer(),port=await listen(probe);await new Promise(r=>probe.close(r));
  const env={...process.env,MQTT_ENABLED:'false',DEEPSEEK_API_KEY:oldKey,DEEPSEEK_BASE_URL:`http://127.0.0.1:${modelPort}/a/v1`,DEEPSEEK_MODEL:'old-model',
    AGENT_HARNESS_API_KEY:'ignored-legacy-key',AGENT_HARNESS_MODEL_PROFILES:'',LLM_CONFIG_ALLOW_LOCAL_MODEL:'true',LLM_CONFIG_ADMIN_TOKEN:'',
    LLM_CONFIG_PATH:path.join(temporary,'config.json'),AGENT_HARNESS_DB:path.join(temporary,'agents.sqlite3'),AGENT_PLANNING_DB:path.join(temporary,'planning.sqlite3')};
  app=spawn(path.join(root,'.venv','Scripts','python.exe'),['-m','uvicorn','backend.server:app','--host','127.0.0.1','--port',String(port)],{cwd:root,env,stdio:'ignore',windowsHide:true});
  const base=`http://127.0.0.1:${port}`;
  async function api(url,body){const r=await fetch(base+url,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});const data=await r.json();assert(r.ok,JSON.stringify(data));return data;}
  let ready=false;for(let i=0;i<200;i++){try{ready=(await fetch(base+'/api/health')).ok;}catch{}if(ready)break;await sleep(100);}assert(ready);
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  const page=await browser.newPage({viewport:{width:1600,height:1100}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base);await page.waitForSelector('#api-config-open');
  const task='VD10机械臂触屏查看质量状态';
  const plan=await api('/api/planner/plan',{scenario_id:'vd10_screen_robot_quality',text:task,model_mode:'deterministic',knowledge_mode:'demo'});
  await page.evaluate(({plan,task})=>{document.getElementById('intent-input').value=task;receivePlannerResult(plan);},{plan,task});
  const original=await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),cards=await page.locator('#semantic-flow').innerHTML();
  await page.locator('#api-config-open').click();await page.waitForFunction(()=>document.getElementById('api-config-model').value==='old-model');
  assert.equal(await page.locator('#api-config-key').inputValue(),'');
  assert.equal(await page.locator('#api-config-key').getAttribute('type'),'text');
  assert.equal(await page.locator('#api-config-key').getAttribute('autocomplete'),'off');
  assert(!await page.locator('#api-config-admin-field').isVisible());
  await page.locator('#api-config-form > details').first().locator('summary').click();
  const importBox=page.locator('#api-config-import');
  await importBox.fill('{"api_key":"do-not-echo-test-value",');
  await page.locator('#api-config-import-apply').click();
  assert(!(await page.locator('#api-config-status').textContent()).includes('do-not-echo-test-value'));
  assert.equal(await page.locator('#api-config-model').inputValue(),'old-model');
  for(const [base_url,style] of [['https://api.openai.com/v1','openai'],['https://dashscope.aliyuncs.com/compatible-mode/v1','qwen']]){
    await importBox.fill(JSON.stringify({base_url}));await page.locator('#api-config-import-apply').click();
    assert.equal(await page.locator('#api-config-style').inputValue(),style);
  }
  await importBox.fill(JSON.stringify({name:'本地统一切换测试',base_url:`http://127.0.0.1:${modelPort}/b/v1`,api_key:newKey,model:'new-model'}));
  await page.locator('#api-config-import-apply').click();
  assert.equal(await importBox.inputValue(),'');assert.equal(calls.length,0,'JSON import must not call models');
  assert(!fs.existsSync(env.LLM_CONFIG_PATH),'JSON import must not save');
  await importBox.fill('{"api_key":"","json_mode":true}');await page.locator('#api-config-import-apply').click();
  assert.equal(await page.locator('#api-config-key').inputValue(),newKey);
  await page.locator('#api-config-test').click();await page.waitForFunction(()=>document.getElementById('api-config-status').textContent.includes('连接成功'));
  assert(!fs.existsSync(env.LLM_CONFIG_PATH),'connection test must not save');
  await page.locator('#api-config-save').click();await page.waitForFunction(()=>document.getElementById('api-config-status').textContent.includes('已全局生效'));
  assert.equal(await page.locator('#api-config-key').inputValue(),'');
  assert.equal(JSON.parse(fs.readFileSync(env.LLM_CONFIG_PATH,'utf8')).connection.api_key,newKey);
  for(const file of ['/data/agent_harness/llm-settings.json','/backend/.env','/backend/llm_config.py']){
    assert.equal((await fetch(base+file)).status,404,'server credentials and code are not public assets');
  }
  if(process.env.API_SETTINGS_SCREENSHOT)await page.locator('#api-config-dialog').screenshot({path:process.env.API_SETTINGS_SCREENSHOT});
  await page.locator('#api-config-dialog header button').click();
  assert.equal(await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),original);
  assert.equal(await page.locator('#semantic-flow').innerHTML(),cards);
  for(const url of ['/api/agent-harness/status','/api/agent-planning/status']){
    const status=await api(url);assert.equal(status.profiles.default.model,'new-model');assert(!JSON.stringify(status).includes(newKey));
  }
  const first=calls.length;
  await api('/api/planner/plan',{text:'将已交接样品送入VD10检测并读取结果',scenario_id:'vd10_single_sample_demo',knowledge_mode:'demo',model_mode:'deepseek',parameters:{sample_id:'test-sample',handoff_confirmed:true,operator:'tester'}});
  const doc=new FormData();doc.append('document',new Blob(['测试文档'],{type:'text/plain'}),'test.txt');
  assert((await fetch(base+'/api/intent/document',{method:'POST',body:doc})).ok);
  for(const prefix of ['/api/agent-harness','/api/agent-planning']){
    const run=await api(prefix+'/runs',{task,workflow:plan.workflow_definition,max_candidates:undefined});
    let record;for(let i=0;i<200;i++){record=await api(prefix+'/runs/'+run.run_id);if(['completed','partial_failed','failed'].includes(record.status))break;await sleep(50);}
    assert.equal(record.status,'completed',JSON.stringify(record.result));assert(!JSON.stringify(record).includes(newKey));
    assert.equal(record.snapshot.connection.name,'本地统一切换测试');
  }
  assert(calls.length-first>=8,'planner, document and both three-agent paths must call the new connection');
  for(const call of calls.slice(first)){assert(call.url.startsWith('/b/'));assert.equal(call.model,'new-model');}
  await page.locator('#api-config-open').click();await page.waitForFunction(()=>document.getElementById('api-config-model').value==='new-model');
  assert.equal(await page.locator('#api-config-key').inputValue(),'');
  const field=id=>page.locator('#api-config-'+id);
  await field('selection').selectOption({value:''});
  await field('id').fill('alternate');
  await field('name').fill('备用测试');
  await field('model').fill('other-model');
  await field('url').fill(`http://127.0.0.1:${modelPort}/a/v1`);
  await field('key').fill(oldKey);
  await field('style').selectOption('glm');
  await field('form').locator(':scope > details').last().locator('summary').click();
  await field('thinking').selectOption('enabled');
  if(!await importBox.isVisible())await field('form').locator(':scope > details').first().locator('summary').click();
  await importBox.fill('{"thinking":"disabled","temperature":0.4}');
  await field('import-apply').click();
  assert.equal(await field('temperature').inputValue(),'0.4');
  await field('test').click();
  await page.waitForFunction(()=>document.getElementById('api-config-status').textContent.includes('连接成功'));
  assert.equal(calls.at(-1).model,'other-model');
  await field('keep').click();
  await page.waitForFunction(()=>document.getElementById('api-config-status').textContent.includes('已保存。'));
  const after=await api('/api/agent-harness/status');
  assert.equal(after.profiles.default.model,'new-model');
  assert.equal(after.profiles.alternate.temperature,0.4);
  assert.equal(after.profiles.alternate.thinking,'disabled');
  assert(!JSON.stringify(after).includes(oldKey));
  await field('save').click();
  await page.waitForFunction(()=>document.getElementById('api-config-status').textContent.includes('已全局生效'));
  assert.equal((await api('/api/agent-planning/status')).profiles.default.model,'other-model');
  await field('selection').selectOption('primary');
  assert.equal(await field('key').inputValue(),'');
  assert.equal(await field('model').inputValue(),'new-model');
  assert.equal(await field('style').inputValue(),'standard');
  await field('save').click();
  await page.waitForFunction(()=>document.getElementById('api-config-status').textContent.includes('已全局生效'));
  assert.equal((await api('/api/agent-harness/status')).profiles.default.model,'new-model');
  assert.equal(await page.locator('#semantic-flow').innerHTML(),cards);
  assert.deepEqual(errors,[]);
  console.log('Unified API browser passed: JSON import, provider styles, server-file save, four consumer paths switch, no key responses and unchanged workflow/cards.');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{
  if(browser)await browser.close();if(app&&app.exitCode===null){const exit=new Promise(r=>app.once('exit',r));app.kill();await exit;}if(gateway)await new Promise(r=>gateway.close(r));
  const resolved=path.resolve(temporary);if(resolved.startsWith(path.resolve(os.tmpdir())+path.sep)&&path.basename(resolved).startsWith('vd10-api-settings-'))fs.rmSync(resolved,{recursive:true,force:true});
});
