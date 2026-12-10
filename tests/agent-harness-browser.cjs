// Optional integration smoke: a local fake gateway, real HTTP API and Chrome UI.
// No production credential, cloud endpoint or device is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const {spawn} = require('node:child_process');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const root = path.resolve(__dirname,'..');
const sleep = ms => new Promise(resolve=>setTimeout(resolve,ms));
const listen = server => new Promise(resolve=>server.listen(0,'127.0.0.1',()=>resolve(server.address().port)));
const key = 'local-browser-test-key-only';
let calls = [], browser, app, gateway, failUpstream = false, failVisualization = false;
let holdVisualization = true, releaseVisualization = null;
const temporary = fs.mkdtempSync(path.join(os.tmpdir(),'vd10-harness-'));
function modelResponse(body) {
  const prompt=JSON.parse(body.messages[1].content),wf=prompt.workflow;
  const role=body.messages[0].content.split('当前职责：').pop();
  const contract=prompt.decision_contract;
  if((failUpstream&&role!=='visualization')||(failVisualization&&role==='visualization')) return {model:body.model,choices:[{message:{content:'{"summary":"free output is forbidden"}'},finish_reason:'stop'}]};
  const output={decisions:contract.questions.map(q=>{const choice=q.choices.find(c=>c.id==='pass')||q.choices[0];
    return {question_id:q.id,choice_id:choice.id,issue_ids:choice.id==='fail'?q.allowed_issue_ids:[]};}),
    views:contract.views.map(v=>({phase_id:v.phase_id,title_choice:v.titles[0].id,subtitle_choice:v.subtitles[0].id}))};
  return {model:body.model,choices:[{message:{content:JSON.stringify(output)},finish_reason:'stop'}],usage:{prompt_tokens:100,completion_tokens:50}};
}
(async()=>{
  gateway=http.createServer(async(req,res)=>{
    try {
      assert.equal(req.headers.authorization,'Bearer '+key);
      let raw='';for await(const chunk of req)raw+=chunk;
      const body=JSON.parse(raw);calls.push(body.model);
      if(holdVisualization&&body.messages[0].content.endsWith('visualization')) await new Promise(resolve=>{releaseVisualization=resolve;});
      res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(modelResponse(body)));
    }catch(e){res.writeHead(500);res.end('{}');}
  });
  const gatewayPort=await listen(gateway);
  const probe=http.createServer();const appPort=await listen(probe);await new Promise(resolve=>probe.close(resolve));
  const env={...process.env,MQTT_ENABLED:'false',DEEPSEEK_API_KEY:'',
    AGENT_HARNESS_API_KEY:key,AGENT_HARNESS_BASE_URL:`http://127.0.0.1:${gatewayPort}/v1`,
    AGENT_HARNESS_ALLOW_LOCAL_MODEL:'true',AGENT_HARNESS_DB:path.join(temporary,'harness.sqlite3'),
    AGENT_HARNESS_MODEL_PROFILES:JSON.stringify({default:{model:'test-A'},alternate:{model:'test-B',json_mode:false}})};
  app=spawn(path.join(root,'.venv','Scripts','python.exe'),['-m','uvicorn','backend.server:app','--host','127.0.0.1','--port',String(appPort)],{cwd:root,env,stdio:'ignore',windowsHide:true});
  const base=`http://127.0.0.1:${appPort}`;
  let ready=false;
  for(let i=0;i<200;i++){try{ready=(await fetch(base+'/api/agent-harness/status')).ok;}catch{}if(ready)break;await sleep(100);}
  assert(ready,'server did not start');
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  const page=await browser.newPage({viewport:{width:1600,height:1100}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base);await page.waitForFunction(()=>typeof getAgentHarnessInput==='function'&&typeof receivePlannerResult==='function');
  const task='VD10机械臂触屏查看质量状态';
  const response=await fetch(base+'/api/planner/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({scenario_id:'vd10_screen_robot_quality',text:task,model_mode:'deterministic',knowledge_mode:'demo'})});
  assert.equal(response.status,200);const result=await response.json();
  await page.evaluate(({result,task})=>{document.getElementById('intent-input').value=task;receivePlannerResult(result);},{result,task});
  const original=await page.evaluate(()=>JSON.stringify(getAgentHarnessInput()));
  await page.locator('#agent-harness-open').click();
  await page.waitForFunction(()=>!document.getElementById('harness-start').disabled);
  await page.locator('[data-harness-model="ordering"]').selectOption('alternate');
  await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.querySelectorAll('#agent-harness .harness-graphs section').length===2);
  assert.equal(await page.locator('#agent-harness .harness-graphs section').nth(0).locator('svg').count(),1);
  assert.equal(await page.locator('#agent-harness .harness-graphs section').nth(1).locator('svg').count(),0);
  holdVisualization=false;if(releaseVisualization)releaseVisualization();
  await page.waitForFunction(()=>document.getElementById('harness-status').textContent.includes('已完成'),{},{timeout:30000});
  assert.deepEqual(calls,['test-A','test-B','test-A']);
  assert.equal(await page.locator('#agent-harness .harness-graphs svg').count(),2);
  assert.equal(await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),original);
  const download=page.waitForEvent('download');await page.locator('#harness-download').click();
  const file=await download;const report=JSON.parse(fs.readFileSync(await file.path(),'utf8'));
  assert.equal(report.result.metrics.model_calls,3);assert.equal(report.execution_allowed,false);
  assert(!JSON.stringify(report).includes(key));
  if(process.env.HARNESS_SCREENSHOT)await page.locator('#agent-harness').screenshot({path:process.env.HARNESS_SCREENSHOT});
  await page.locator('#harness-mode').selectOption('ablation');await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.querySelectorAll('#agent-harness tbody tr').length===4&&document.getElementById('harness-status').textContent.includes('已完成'),{},{timeout:30000});
  assert.equal(calls.length,12);
  await page.locator('#harness-mode').selectOption('models');await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.querySelectorAll('#agent-harness tbody tr').length===2&&document.getElementById('harness-status').textContent.includes('已完成'),{},{timeout:30000});
  assert.equal(calls.length,18);
  assert.equal(await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),original);
  const huaTask='执行一次完整的花椒麻度检测实验';
  const huaResponse=await fetch(base+'/api/planner/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({scenario_id:'huajiao_madu_detection',text:huaTask,model_mode:'deterministic',knowledge_mode:'demo'})});
  const huaResult=await huaResponse.json();assert.equal(huaResponse.status,200);
  await page.locator('button[aria-label="关闭智能体对比"]').click();
  await page.evaluate(({result,task})=>{document.getElementById('intent-input').value=task;receivePlannerResult({...result,offlinePlannerInput:{original_text:task}});semanticResultStale=true;},{result:huaResult,task:huaTask});
  assert.equal(await page.evaluate(()=>getAgentHarnessInput().task),huaTask);
  await page.locator('#agent-harness-open').click();await page.locator('#harness-mode').selectOption('single');
  await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.getElementById('harness-result').textContent.includes('固定任务：执行一次完整的花椒麻度检测实验')&&document.getElementById('harness-status').textContent.includes('已完成'),{},{timeout:30000});
  assert.equal(await page.locator('#agent-harness .harness-graphs svg').count(),2);
  const parameterLink=page.locator('#agent-harness .harness-graphs section').nth(1).locator('[data-flow-jump-field="sample_target_g"]').first();
  assert.equal(await parameterLink.getAttribute('aria-disabled'),null);
  if(process.env.HARNESS_SCREENSHOT)await page.locator('#agent-harness').screenshot({path:process.env.HARNESS_SCREENSHOT});
  await parameterLink.click();assert.equal(await page.locator('#agent-harness').evaluate(n=>n.open),false);
  assert(await page.evaluate(()=>document.activeElement.getAttribute('data-configured-field')==='sample_target_g'||document.activeElement.outerHTML.includes('sample_target_g')));
  await page.locator('#agent-harness-open').click();failUpstream=true;
  await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.getElementById('harness-status').textContent.includes('部分未完成'),{},{timeout:30000});
  const failedDownload=page.waitForEvent('download');await page.locator('#harness-download').click();
  const failedFile=await failedDownload;const failedReport=JSON.parse(fs.readFileSync(await failedFile.path(),'utf8'));
  assert.equal(failedReport.result.stages.capability.status,'failed');
  assert.equal(failedReport.result.stages.visualization.status,'completed');
  assert.equal(await page.locator('#agent-harness .harness-graphs svg').count(),2);
  failUpstream=false;failVisualization=true;
  await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.getElementById('harness-status').textContent.includes('部分未完成'),{},{timeout:30000});
  assert.equal(await page.locator('#agent-harness .harness-graphs section').nth(0).locator('svg').count(),1);
  assert.equal(await page.locator('#agent-harness .harness-graphs section').nth(1).locator('svg').count(),0);
  assert.match(await page.locator('#agent-harness .harness-graphs section').nth(1).textContent(),/生成失败/);
  assert.match(await page.locator('.harness-capability-check').textContent(),/未发现缺失能力/);
  failVisualization=false;
  const oilTask='执行一次完整的油脂提取实验';
  const oilResponse=await fetch(base+'/api/planner/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({scenario_id:'leather_fat_extraction',text:oilTask,model_mode:'deterministic',knowledge_mode:'demo'})});
  const oilResult=await oilResponse.json();assert.equal(oilResponse.status,200);
  await page.locator('button[aria-label="关闭智能体对比"]').click();
  await page.evaluate(({result,task})=>{document.getElementById('intent-input').value=task;receivePlannerResult({...result,offlinePlannerInput:{original_text:task}});},{result:oilResult,task:oilTask});
  await page.locator('#agent-harness-open').click();await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.getElementById('harness-result').textContent.includes('固定任务：执行一次完整的油脂提取实验')&&/已完成|部分未完成/.test(document.getElementById('harness-status').textContent),{},{timeout:30000});
  const oilDownload=page.waitForEvent('download');await page.locator('#harness-download').click();
  const oilFile=await oilDownload;const oilReport=JSON.parse(fs.readFileSync(await oilFile.path(),'utf8'));
  assert.equal(oilReport.result.stages.capability.status,'completed');
  assert.equal(oilReport.result.stages.capability.output.coverage.length,199);
  assert.equal(oilReport.result.stages.capability.attempts.length,1);
  assert.match(await page.locator('.harness-capability-check').textContent(),/未发现缺失能力/);
  assert.equal(oilReport.result.stages.visualization.status,'completed',JSON.stringify(oilReport.result.stages.visualization));
  const missingWorkflow=structuredClone(oilResult.workflow_definition);
  const missingAction=missingWorkflow.nodes.find(n=>n.operation_id);missingAction.operation_id='test.missing.operation';
  const missingResponse=await fetch(base+'/api/agent-harness/runs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task:oilTask,workflow:missingWorkflow})});
  const missingRun=await missingResponse.json();assert.equal(missingResponse.status,202);
  await page.locator('#harness-retry').click();
  await page.locator('#agent-harness #harness-history').locator(`[data-harness-history="${missingRun.run_id}"]`).waitFor({state:'attached'});
  await page.locator('#agent-harness details').filter({has:page.locator('#harness-history')}).evaluate(n=>n.open=true);
  await page.locator(`[data-harness-history="${missingRun.run_id}"]`).click();
  await page.waitForFunction(()=>document.querySelector('.harness-capability-check')?.textContent.includes('以下操作未找到可用能力'),{},{timeout:30000});
  assert((await page.locator('.harness-capability-check').textContent()).includes(missingAction.label));
  await page.locator('button[aria-label="关闭智能体对比"]').click();
  const filledTask=huaTask+'；本次目标取样质量：0.23g；首次甲醇加入量：43mL';
  const filledResponse=await fetch(base+'/api/planner/plan',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({scenario_id:'huajiao_madu_detection',text:filledTask,model_mode:'deterministic',knowledge_mode:'demo'})});
  const filledResult=await filledResponse.json();assert.equal(filledResponse.status,200);
  assert.equal(filledResult.workflow_definition.parameters.sample_target_g.value,0.23);
  assert.equal(filledResult.workflow_definition.parameters.methanol_ml.value,43);
  await page.evaluate(({result,task})=>{document.getElementById('intent-input').value=task;
    receivePlannerResult({...result,offlinePlannerInput:{original_text:task}});},{result:filledResult,task:filledTask});
  const mainGraph=page.locator('#reasoning-trace svg');
  assert((await mainGraph.locator('[data-phase-id="P04"]').textContent()).includes('目标质量0.23g取样'));
  assert((await mainGraph.locator('[data-phase-id="P06"]').textContent()).includes('加入43mL甲醇'));
  assert.equal(await mainGraph.locator('[data-flow-jump-kind="field"]').count(),0);
  const exportTools=mainGraph.locator('..').locator(':scope > .diagram-export-tools');
  await exportTools.waitFor();
  const sourceBeforeExport=await page.evaluate(()=>JSON.stringify(getAgentHarnessInput()));
  const expectedSize=await mainGraph.evaluate(svg=>WorkflowDiagramExport.dimensions(svg.viewBox.baseVal.width,svg.viewBox.baseVal.height));
  const pngDownload=page.waitForEvent('download');
  await exportTools.locator('[data-diagram-export="png"]').click();
  const pngFile=await pngDownload,pngBytes=fs.readFileSync(await pngFile.path());
  assert(pngFile.suggestedFilename().endsWith('.png'));
  assert.equal(pngBytes.toString('hex',0,8),'89504e470d0a1a0a');
  assert.equal(pngBytes.readUInt32BE(16),expectedSize.width);
  assert.equal(pngBytes.readUInt32BE(20),expectedSize.height);
  assert(expectedSize.height>680,'export must include the whole graph, not just the scroll viewport');
  if(process.env.DIAGRAM_EXPORT_PNG)fs.copyFileSync(await pngFile.path(),process.env.DIAGRAM_EXPORT_PNG);
  const svgDownload=page.waitForEvent('download');
  await exportTools.locator('[data-diagram-export="svg"]').click();
  const svgFile=await svgDownload,vector=fs.readFileSync(await svgFile.path(),'utf8');
  assert(vector.includes('P09'));
  assert(vector.includes('0.23g'));
  assert(vector.includes('43mL'));
  assert(vector.includes('url(#extraction-arrow)'));
  assert(vector.includes('font-family:'));
  assert(!vector.includes('href='),'image export must not retain interactive links');
  assert.equal(await page.evaluate(()=>JSON.stringify(getAgentHarnessInput())),sourceBeforeExport);
  const overflow=await mainGraph.evaluate(svg=>[...svg.querySelectorAll('g[data-phase-id]')].flatMap(group=>{
    const shape=group.querySelector('rect,polygon');if(!shape)return [];
    const box=shape.getBBox();return [...group.querySelectorAll('text')].filter(text=>{
      const b=text.getBBox();return b.x<box.x-1||b.x+b.width>box.x+box.width+1||b.y<box.y-1||b.y+b.height>box.y+box.height+1;
    }).map(text=>({phase:group.dataset.phaseId,text:text.textContent}));
  }));
  assert.deepEqual(overflow,[],'expanded descriptions must fit inside their step shapes');
  if(process.env.HUAJIAO_DETAIL_SCREENSHOT)await mainGraph.screenshot({path:process.env.HUAJIAO_DETAIL_SCREENSHOT});
  await page.locator('#agent-harness-open').click();await page.locator('#harness-start').click();
  await page.waitForFunction(()=>document.getElementById('harness-result').textContent.includes('0.23g')&&
    document.getElementById('harness-status').textContent.includes('已完成'),{},{timeout:30000});
  const reviewed=page.locator('#agent-harness .harness-graphs section').nth(1);
  assert((await reviewed.locator('[data-phase-id="P04"]').textContent()).includes('目标质量0.23g取样'));
  assert((await reviewed.locator('[data-phase-id="P06"]').textContent()).includes('加入43mL甲醇'));
  assert((await reviewed.locator('[data-phase-id="P06"]').textContent()).includes('静置冷却至室温'));
  assert.equal(await reviewed.locator('[data-flow-jump-kind="field"]').count(),0);
  assert.equal(await page.locator('#agent-harness [data-diagram-export]').count(),0);
  assert.equal(await page.locator('#agent-planning-dialog [data-diagram-export]').count(),0);
  assert.deepEqual(errors,[]);
  console.log('Real HTTP + browser passed: no rule fallback while pending or failed, finite choices, model groups, parameter navigation and independent visualization.');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{
  if(browser)await browser.close();
  if(app&&app.exitCode===null){const exit=new Promise(resolve=>app.once('exit',resolve));app.kill();await exit;}
  if(gateway)await new Promise(resolve=>gateway.close(resolve));
  const resolved=path.resolve(temporary),base=path.resolve(os.tmpdir())+path.sep;
  if(resolved.startsWith(base)&&path.basename(resolved).startsWith('vd10-harness-'))fs.rmSync(resolved,{recursive:true,force:true});
});
