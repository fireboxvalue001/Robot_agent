// Real UI and HTTP, with all model/robot services disabled.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const {spawn}=require('node:child_process');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH||'playwright');
const root=path.resolve(__dirname,'..'),temporary=fs.mkdtempSync(path.join(os.tmpdir(),'vd10-apparatus-'));
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let app,browser;
(async()=>{
  const probe=http.createServer();
  const port=await new Promise(resolve=>probe.listen(0,'127.0.0.1',()=>resolve(probe.address().port)));
  await new Promise(resolve=>probe.close(resolve));
  const env={...process.env,MQTT_ENABLED:'false',DEEPSEEK_API_KEY:'',AGENT_HARNESS_API_KEY:'',DOCUMENT_INTENT_API_KEY:'',DASHSCOPE_API_KEY:'',
    LLM_CONFIG_PATH:path.join(temporary,'llm.json'),AGENT_HARNESS_DB:path.join(temporary,'agents.sqlite3'),AGENT_PLANNING_DB:path.join(temporary,'planning.sqlite3')};
  app=spawn(path.join(root,'.venv','Scripts','python.exe'),['-m','uvicorn','backend.server:app','--host','127.0.0.1','--port',String(port)],{cwd:root,env,stdio:'ignore',windowsHide:true});
  const base=`http://127.0.0.1:${port}`;
  let ready=false;for(let i=0;i<200;i++){try{ready=(await fetch(base+'/api/health')).ok;}catch{}if(ready)break;await sleep(100);}assert(ready);
  browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  const page=await browser.newPage(),errors=[];page.on('pageerror',error=>errors.push(error.message));
  await page.goto(base);await page.waitForFunction(()=>document.getElementById('operation-count').textContent==='135 项');
  const robotGroup=page.locator('#operation-library .op-group.robot');
  await robotGroup.locator('summary').first().click();
  assert.equal(await robotGroup.locator('.op-card').first().getAttribute('data-id'),'robot.meta.inspect_sample_appearance');
  assert.equal(await robotGroup.locator('.op-card').first().locator('select').count(),0);
  const additions=[['捣碎罐','robot.meta.pound_sample_once'],['抽水泵','water_pump.meta.start'],['微波炉','microwave.meta.start'],['触控屏','robot.meta.tap_touchscreen']];
  for(let i=0;i<additions.length;i++){
    const [name,id]=additions[i];
    await page.locator('#library-search').fill(name);
    const card=page.locator(`#operation-library .op-card[data-id="${id}"]`).first();
    assert(await card.isVisible(),name+' must be searchable');
    assert((await card.textContent()).includes('仅保留接口'));
    assert.equal(await card.getAttribute('draggable'),'true');
    await card.locator('.op-add').click();
    await page.waitForFunction(count=>document.querySelectorAll('#semantic-flow .flow-card').length===count,i+1);
  }
  const cards=await page.locator('#semantic-flow').textContent();
  for(const text of ['持捣棒单次捣压样品','启动抽水泵','启动微波炉已登记加热程序','机械臂单次点击触控屏'])assert(cards.includes(text));
  const snapshot=await (await fetch(base+'/api/v1/capabilities/meta-operations')).json();
  assert.equal(snapshot.libraryVersion,'1.14.0');assert.equal(snapshot.metaOperations.length,135);
  // Keep the draggable card and its drop target in the same viewport.
  await page.setViewportSize({width:1920,height:1700});
  const vision=page.locator('#operation-library .op-card[data-id="robot.meta.inspect_sample_appearance"]');
  for (const term of ['清澈度','混合外观','加样是否停止','封闭部件']) {
    await page.locator('#library-search').fill(term);
    assert.equal(await vision.count(),1);
  }
  assert.equal(await vision.locator('select').count(),0);
  await vision.locator('.op-add').click();
  await page.locator('#semantic-flow .flow-card').nth(4).waitFor();
  await vision.locator('.op-name-row').dragTo(page.locator('#semantic-flow .flow-card').first());
  await page.waitForFunction(()=>document.querySelectorAll('#semantic-flow .flow-card').length===6,null,{timeout:6000});
  const entries=await page.locator('#semantic-flow .flow-card').allTextContents();
  for(const entry of entries.slice(4)) {
    assert(entry.includes('视觉检测'));
    assert(!entry.includes('检测内容：'));
  }
  assert.deepEqual(errors,[]);
  console.log('Apparatus UI passed: four searchable groups, interface-only draggable cards, all four add to C3 and versioned backend snapshot. No models or hardware called.');
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(async()=>{
  if(browser)await browser.close();
  if(app&&app.exitCode===null){const stopped=new Promise(resolve=>app.once('exit',resolve));app.kill();await stopped;}
  const resolved=path.resolve(temporary);
  if(resolved.startsWith(path.resolve(os.tmpdir())+path.sep)&&path.basename(resolved).startsWith('vd10-apparatus-'))fs.rmSync(resolved,{recursive:true,force:true});
});
