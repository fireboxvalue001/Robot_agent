const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'vd10-docs-'));
  const server=spawn(path.resolve('.venv/Scripts/python.exe'),['-m','tests.workflow_model_stub'],{
    windowsHide:true,env:{...process.env,MQTT_ENABLED:'false',MANUAL_IMPORT_LOCAL_ACCESS:'1',
    LLM_CONFIG_PATH:path.join(tmp,'model.json'),DEEPSEEK_API_KEY:'browser-test-only',
    DEEPSEEK_MODEL:'browser-test',DEEPSEEK_BASE_URL:'https://test.example.com/v1',
    AGENT_HARNESS_BASE_URL:'https://test.example.com/v1',AGENT_HARNESS_MODEL_PROFILES:'{"default":{"model":"browser-test"}}',
    EXECUTION_HISTORY_DB:path.join(tmp,'history.db'),
    MANUAL_IMPORT_DB:path.join(tmp,'manual.db'),WORKFLOW_DOCUMENTS_DIR:path.join(tmp,'docs')}});
  let browser;
  try {
    const url=await new Promise((resolve,reject)=>{
      const timeout=setTimeout(()=>reject(Error('server not ready')),15000);
      server.stderr.on('data',d=>{
        const m=d.toString().match(/http:\/\/127\.0\.0\.1:\d+/);
        if(m){ clearTimeout(timeout);resolve(m[0]); }
      });
    });
    browser=await chromium.launch({executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
    const page=await browser.newPage();
    page.setDefaultTimeout(6000);
    const errors=[];
    let expectedProfile='default';
    page.on('request',request=>{
      const endpoint=new URL(request.url()).pathname;
      if(endpoint.startsWith('/api/workflow-documents/') && request.method()==='POST'){
        if(/\/(from-text|compose|reparse)$/.test(endpoint) && request.postDataJSON().profile!==expectedProfile){
          errors.push('Missing model default: '+endpoint);
        }
      }
      if(/\/api\/(planner\/(plan|resolve|scenarios)|v1\/planning\/from-text)(\?|$)/.test(request.url()))
        errors.push('Unexpected legacy planner: '+request.url());
    });
    const archived=new Set();
    page.on('response',response=>{
      const endpoint=new URL(response.url()).pathname.split('/').pop();
      if(response.headers()['x-test-stale']) return;
      if(!response.ok() || !response.url().includes('/api/workflow-documents/') ||
          !['generate','reparse','from-text','compose'].includes(endpoint)) return;
      try {
        const id=response.headers()['x-workflow-run'];
        const state=['generate','reparse'].includes(endpoint)?'prepared':'completed';
        assert.equal(response.headers()['x-workflow-state'],state,endpoint+' '+id);
        assert.match(id,/^\d{8}T\d{6}Z-[a-f0-9]{32}$/);
        const dir=path.join(tmp,'workflow_runs',id);
        const read=name=>JSON.parse(fs.readFileSync(path.join(dir,name),'utf8'));
        const meta=read('manifest.json');
        assert.equal(meta.state,state);
        archived.add(endpoint+'-'+meta.mode);
        if(state==='prepared') return;
        const plan=read('workflow.json');
        assert.equal(plan.review_snapshot,undefined);
        assert.equal(plan.execution_allowed,false);
        assert.equal(plan.profile?'ai':'offline',meta.mode);
        const parent=response.request().headers()['x-workflow-import'];
        if(parent) assert.equal(read('intake.json').prepared_run,parent);
        const html=fs.readFileSync(path.join(dir,'diagram.html'),'utf8');
        assert.ok(html.includes(meta.artifacts['workflow.json'].sha256));
        assert.equal((html.match(/<article class="doc-node/g)||[]).length,
          new Set(plan.phases.map(p=>p.source_phase||p.id)).size);
      } catch(error) { errors.push(error.message); }
    });
    page.on('pageerror',e=>errors.push(e.message));
    assert.equal((await page.request.get(url+'/api/workflow-documents/options')).status(),403);
    await page.goto(url);
    if(!process.argv[2]){
      await page.waitForFunction(()=>metaIndex.size>0);
      assert.equal(await page.locator('#planner-mode,#task-route,#planner-scenario,#task-profile,#agent-planning-test').count(),0);
      const equipment=page.locator('#operation-library > .smart-equipment');
      await equipment.waitFor();
      assert.ok(await page.locator('#operation-library > .op-group').nth(3).evaluate(
        el=>el.classList.contains('smart-equipment') && !el.open));
      const reserved=await (await page.request.get(url+'/api/v1/capabilities/smart-equipment')).json();
      assert.equal(reserved.planning_allowed,false);
      assert.equal(reserved.execution_allowed,false);
      assert.equal(await equipment.locator('.instrument-group').count(),reserved.devices.length);
      assert.equal(await equipment.locator('button,[draggable=true],.op-card').count(),0);
      const signals=reserved.devices.flatMap(d=>d.interfaces.map(row=>row.id).filter(Boolean));
      assert.ok(signals.length);
      assert.ok(await page.evaluate(ids=>ids.every(id=>!metaIndex.has(id) && !appendMetaOperation(id)),signals));
      await page.fill('#library-search','无线可控移液枪');
      assert.equal(await equipment.locator('.instrument-group').count(),1);
      await equipment.locator('.equipment-interface > summary').first().click();
      assert.match(await equipment.innerText(),/robot.meta.aspirate_liquid/);
      assert.equal(await page.evaluate(()=>workflow.length),0);
      await page.fill('#library-search','');
      for(const width of [1920,1024,390]){
        await page.setViewportSize({width,height:900});
        const mode=await page.locator('#workflow-mode').boundingBox();
        const submit=await page.locator('#parse-intent').boundingBox();
        await page.fill('#library-search','定容刻度');
        const feedback=equipment.locator('.equipment-interface').filter({hasText:'定容刻度'});
        await feedback.locator('summary').click();
        assert.ok(await feedback.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await page.fill('#library-search','');
        assert.ok(mode.width<=120 && submit.width<=180 && Math.abs(mode.y-submit.y)<3);
        assert.ok(submit.x+submit.width<=width);
      }
      await page.setViewportSize({width:1280,height:900});
      const original='称取约2 g样品。\n加入约50 mL甲醇。\n搅拌均匀。';
      await page.fill('#intent-input',original);
      await page.click('#parse-intent');
      await page.locator('.doc-node').first().waitFor();
      assert.equal(await page.inputValue('#intent-input'),original);
      assert.ok(await page.isDisabled('#simulate-execution'));
      const projection=()=>page.evaluate(()=>{
        const {phases,nodes,parameters,clarifications,execution_allowed}=latestConditionalWorkflow;
        return {phases,nodes,parameters,clarifications,execution_allowed};
      });
      const typed=await projection();
      assert.equal(await page.locator('#workflow-docs select[name=profile]').count(),0);
      const stages=await page.evaluate(()=>Object.values(latestConditionalWorkflow.agents));
      assert.equal(stages.length,4);
      assert.ok(stages.every(s=>s.status==='completed' && s.usage.model==='browser-test'),
        JSON.stringify(stages.map(s=>[s.status,s.error,s.usage?.model])));
      await page.click('#clear-flow');
      await page.click('#workflow-docs-open');
      await page.fill('#workflow-docs input[name=name]','试验流程');
      await page.setInputFiles('#workflow-docs input[type=file]',{
        name:'method.txt',mimeType:'text/plain',buffer:Buffer.from(original)});
      const generated=page.waitForResponse(r=>r.url().endsWith('/workflow-documents/generate'));
      await page.click('#workflow-docs [type=submit]');
      const uploaded=await (await generated).json();
      assert.equal(uploaded.mode,'default');
      assert.equal(uploaded.model_checks[0].usage.model,'browser-test');
      await page.locator('#workflow-docs .operation-review').getByText('元操作匹配与补充').waitFor();
      page.once('dialog',d=>d.accept());
      await page.click('#pin-document-method');
      await page.getByText('设置局部复用范围').click();
      await page.fill('#workflow-docs input[placeholder^="范围名称"]','样品准备');
      await page.locator('#workflow-docs details input[type=checkbox]').first().check();
      await page.click('#pin-document-scope');
      await page.click('#apply-document-plan');
      await page.locator('.doc-node').first().waitFor();
      assert.deepEqual(await projection(),typed);
      assert.match(await page.innerText('#task-progress'),/编排已归档/);
      await page.click('#clear-flow');
      await page.fill('#intent-input','帮我进行试验流程。');
      await page.click('#parse-intent');
      await page.locator('.doc-node').first().waitFor();
      assert.deepEqual(await projection(),typed);
      assert.match(await page.innerText('#task-progress'),/复用方法.*V001/);
      await page.click('#clear-flow');
      await page.fill('#intent-input','试验流程，只完成样品准备部分');
      await page.click('#parse-intent');
      await page.locator('.doc-node').first().waitFor();
      assert.match(await page.innerText('#task-progress'),/复用方法.*样品准备/);
      assert.ok((await projection()).phases.length<typed.phases.length);
      await page.click('#clear-flow');
      await page.fill('#intent-input','试验流程，只完成未确认范围');
      await page.click('#parse-intent');
      await page.locator('#task-progress').filter({hasText:'未匹配已确认的局部范围'}).waitFor();
      assert.equal(await page.locator('.doc-node').count(),0);

      await page.fill('#intent-input','执行一次完整的模拟油脂提取实验');
      let release;
      const held=new Promise(resolve=>{release=resolve;});
      await page.route('**/workflow-documents/from-text',async route=>{
        await held;
        await route.fulfill({headers:{'x-test-stale':'1'},json:{name:'过期草案',execution_allowed:false}});
      },{times:1});
      const sent=page.waitForRequest(r=>r.url().endsWith('/workflow-documents/from-text'));
      await page.click('#parse-intent');
      await sent;
      await page.fill('#intent-input','更换任务');
      release();
      await page.locator('#task-progress').filter({hasText:'未应用上次结果'}).waitFor();
      assert.equal(await page.locator('.doc-node').count(),0);
      await page.fill('#library-search','视觉检测');
      await page.locator('.op-card[data-id="robot.meta.inspect_sample_appearance"] .op-add').first().click();
      await page.locator('#reasoning-trace .doc-node').first().waitFor();
      await page.click('#clear-flow');
      // A registered alias must reuse the definition without creating an upload revision.
      await page.fill('#intent-input','花椒麻度测定');
      await page.press('#intent-input','Control+Enter');
      await page.locator('#reasoning-trace .doc-node').first().waitFor();
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.version),'V017');
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.source_type),'workflow_document');
      assert.ok(await page.isDisabled('#simulate-execution'));
      await page.reload();
      console.log('text, upload and pinned version agree');
      const sample=require('node:child_process').execFileSync(path.resolve('.venv/Scripts/python.exe'),
        ['-X','utf8','-c',[
          'import json',
          'from backend.workflow_docs import router as api',
          'flow=api.analyze("通用检测","V001",{"S1-段1":"P01 配制对照液","S1-段2":"操作：取标准品，用水制备不同浓度的标准液，用水做空白对照，用分光光度计进行检测。","S1-段3":"P02 拟合","S1-段4":"操作：以吸光度为纵坐标、浓度为横坐标绘制标准曲线。"},[])',
          'print(json.dumps(api.compose(flow,["P01","P02"])))'
        ].join('\n')],{encoding:'utf8',env:{...process.env,MANUAL_IMPORT_DB:path.join(tmp,'manual.db')}});
      await page.waitForFunction(()=>metaIndex.size>0);
      await page.evaluate(plan=>DocumentDraft.apply(plan,DocumentDraft.beforeApply()),JSON.parse(sample));
      const parts=page.locator('#semantic-flow .doc-group').first().locator('.doc-substep');
      assert.equal(await parts.count(),3);
      assert.doesNotMatch(await parts.nth(0).innerText(),/配制记录|配制说明|待确认前提|待核对方法/);
      assert.ok(await page.evaluate(()=>latestConditionalWorkflow.review_snapshot.nodes.some(
        n=>n.control?.type==="preparation" && n.control.confirmed===false)));
      assert.equal(await parts.nth(0).locator('.flow-card').count(),2);
      assert.match(await parts.nth(0).innerText(),/按已确认方法取用标准品/);
      assert.match(await parts.nth(1).innerText(),/空白对照液/);
      assert.match(await parts.nth(2).innerText(),/按浓度逐份测量/);
      assert.deepEqual(await parts.locator('.flow-index').allTextContents(),['P01.01.01','P01.01.02','P01.02.01','P01.02.02','P01.03.01']);
      assert.equal(await page.locator('#reasoning-trace .doc-jump').count(),0);
      assert.equal(await page.locator('.doc-fields input').count(),0);
      assert.equal(await page.locator('[data-doc-defaults]').count(),0);
      await page.reload();
    }
    await page.click('#workflow-docs-open');
    const modal=page.locator('#workflow-docs');
    await modal.locator('input[name=name]').fill(process.argv[3]||'花椒麻度检测');
    await modal.locator('input[type=file]').setInputFiles(process.argv[2]||{
      name:'demo.txt',mimeType:'text/plain',buffer:Buffer.from('观察样品是否有颜色变化。\n水浴加热至清澈透明。\n确认无泄漏。\n加入约50 mL甲醇。')});
    await modal.locator('[type=submit]').click();
    if(!process.argv[2]){
      const review=modal.locator('.operation-review');
      await review.getByText('元操作匹配与补充').waitFor();
      assert.equal(await review.locator('details').count(),0);
      await review.getByText(/^原文核对（/).click();
      await review.getByText(/水浴加热的停止操作/).waitFor();
      await review.getByText(/^待处理（/).click();
      const pending=modal.getByText(/^待处理（/);
      const row=text=>review.locator('.operation-row:visible').filter({hasText:text});
      assert.equal(await pending.getAttribute('aria-pressed'),'true');
      const done=modal.getByText(/^已匹配（/);
      await done.click();
      await row(/清澈透明.*视觉检测/).waitFor();
      await pending.click();
      assert.equal(await pending.innerText(),'待处理（1）');
      assert.equal(await row(/颜色变化|需要确认/).count(),0);
      const technical=modal.getByText('技术记录 · 方法与原文依据');
      await technical.click();
      await modal.locator('details[open]').getByText(/原文：.*颜色变化/).first().waitFor();
      await technical.click();
      const viewport=page.viewportSize();
      await page.setViewportSize({width:375,height:760});
      await row(/无泄漏.*能力缺失/).locator('button').click();
      const input=review.locator('input[placeholder="输入对象"]:visible');
      await input.fill('保留草稿');
      await row(/无泄漏.*能力缺失/).locator('button').click();
      assert.equal(await review.locator('.operation-editor:visible').count(),0);
      await row(/无泄漏.*能力缺失/).locator('button').click();
      assert.equal(await input.inputValue(),'保留草稿');
      assert(await review.evaluate(el=>el.scrollWidth<=el.clientWidth));
      await page.setViewportSize(viewport);
      await modal.locator('input[placeholder="输入对象"]:visible').fill('测试对象');
      page.once('dialog',d=>d.accept());
      await modal.getByText('审核并登记到能力库').filter({visible:true}).click();
      await review.getByText('仅供草案预览').waitFor();
    }
    await modal.getByText('载入独立草案并检查时序').click();
    await modal.locator('article').first().waitFor();
    console.log('stages',await modal.locator('article').count());
    const download=page.waitForEvent('download');
    await modal.getByText('下载 Word').click();
    assert.equal(await (await download).failure(),null);
    await modal.getByText('在 C3 对照查看').click();
    await page.locator('#doc-reference').waitFor();
    await page.click('#workflow-docs-open');
    if(!process.argv[2]){
      await modal.locator('#apply-document-plan').click();
      await page.locator('.doc-node').first().waitFor();
      assert.match(await page.inputValue('#intent-input'),/花椒麻度检测/);
      assert(await page.isDisabled('#simulate-execution'));
      assert.equal(await page.locator('#semantic-flow .doc-gap').count(),0);
      assert(await page.locator('#semantic-flow .flow-card').count()>=3);
      await page.click('.doc-fields summary');
      const amount=page.locator('[data-doc-key]').first();
      await page.click('[data-doc-defaults]');
      assert.equal(await amount.inputValue(),'50');
      const currentAmount=()=>page.evaluate(()=>Object.values(window.getAgentHarnessInput().workflow.parameters).find(f=>f.editable).value);
      assert.equal(await currentAmount(),null);
      await amount.fill('42');
      await page.click('[data-doc-defaults]');
      assert.equal(await amount.inputValue(),'42');
      await page.click('.doc-fields button.primary');
      assert.equal(await currentAmount(),42);
      await page.click('#workflow-docs-open');
      await modal.locator('input[name=name]').fill('未知流程');
      await modal.locator('input[type=file]').setInputFiles({name:'new.txt',mimeType:'text/plain',
        buffer:Buffer.from('P01 样品处理\n操作：加入甲醇。水浴加热（70℃）至样品清澈透明。\nP02 检查装置\n操作：检查无法识别的装置。')});
      await modal.locator('[type=submit]').click();
      await modal.getByText('元操作匹配与补充').waitFor();
      page.once('dialog',d=>d.dismiss());
      await modal.locator('#apply-document-plan').click();
      assert.match(await page.inputValue('#intent-input'),/花椒麻度检测/);
      page.once('dialog',d=>d.accept());
      await modal.locator('#apply-document-plan').click();
      await page.locator('#reasoning-trace .doc-jump').filter({hasText:'待填写：加液量'}).first().waitFor();
      const titles=await page.locator('.doc-node .doc-locate').allTextContents();
      assert.equal(titles.length,2);
      assert.deepEqual(titles,await page.locator('#semantic-flow .doc-group > details > summary').evaluateAll(
        heads=>heads.map(h=>h.firstChild.textContent)));
      assert.equal(await page.locator('.doc-node').first().locator('.doc-substeps > li').count(),2);
      assert.equal(await page.locator('.doc-arrow').count(),1);
      const reviewInput=await page.evaluate(()=>window.getAgentHarnessInput());
      assert.equal(reviewInput.workflow.source_type,'workflow_document');
      assert.equal(reviewInput.workflow.execution_allowed,false);
      assert.ok(reviewInput.workflow.signature);
      assert.ok(!reviewInput.workflow.source_steps);
      assert.ok(await page.evaluate(()=>DocumentDraft.graph(window.getAgentHarnessInput().workflow).includes('待填写')));
      let submitted;
      await page.route('**/api/agent-harness/**',route=>{
        const request=route.request(), path=new URL(request.url()).pathname;
        if(path.endsWith('/status')) return route.fulfill({json:{configured:true,profiles:{default:{model:'test'}}}});
        if(request.method()==='POST'){
          submitted=request.postDataJSON().workflow;
          return route.fulfill({json:{run_id:'doc-test'}});
        }
        if(path.endsWith('/runs')) return route.fulfill({json:{items:[]}});
        const phases=submitted.phases.map(p=>({phase_id:p.id,title:p.label,subtitle:p.subtitle}));
        return route.fulfill({json:{status:'completed',snapshot:{context:{workflow:submitted,hard_checks:{passed:true},
          knowledge:{sources:[],knowledge_gaps:[]}}},result:{stages:{visualization:{status:'completed',output:{phases}}}}}});
      });
      await page.click('#agent-harness-open');
      await page.click('#harness-start');
      await page.locator('.harness-graphs section').last().locator('button.doc-jump').first().click({timeout:5000});
      assert.deepEqual(submitted,reviewInput.workflow);
      const field=page.locator('[data-doc-key]').first();
      assert(await field.evaluate(el=>el===document.activeElement));
      await field.fill('12');
      await page.click('.doc-fields button');
      assert.ok(await page.evaluate(()=>Object.values(window.getAgentHarnessInput().workflow.parameters).some(p=>p.value===12)));
      assert.equal(await page.locator('#reasoning-trace .doc-jump').filter({hasText:'待填写'}).count(),0);
      assert.match(await page.locator('#reasoning-trace .doc-jump').first().innerText(),/12.*点击修改/);
      const cards=page.locator('#semantic-flow .flow-card[data-step-id]');
      async function checkNumbers(){
        const counts=new Map();
        for(const card of await cards.all()){
          const phase=await card.evaluate(el=>el.closest('.doc-substep').dataset.docStep);
          const name=await card.evaluate(el=>workflow.find(step=>step.id===el.dataset.stepId).operation.name);
          assert.equal(await card.locator('.flow-main strong').first().innerText(),name);
          assert.doesNotMatch(await card.innerText(),/使用能力：/);
          const number=(counts.get(phase)||0)+1;
          counts.set(phase,number);
          assert.equal(await card.locator('.flow-index').innerText(),phase+'.'+String(number).padStart(2,'0'));
        }
      }
      await checkNumbers();
      const firstGroup=page.locator('#semantic-flow .doc-group').first();
      const firstStep=firstGroup.locator('.doc-substep').first();
      await firstStep.locator(':scope > details > summary').click();
      assert.equal(await cards.first().isVisible(),false);
      await firstStep.locator(':scope > details > summary').click();
      assert.equal(await cards.first().isVisible(),true);
      assert.equal(await page.locator('.doc-node details, #reasoning-trace .doc-warning').count(),0);
      assert.equal(await page.locator('#semantic-flow .flow-card.doc-gap:not([data-step-id])').count(),1);
      assert.equal(await page.locator('#semantic-flow .doc-gap[draggable=true]').count(),0);
      assert.equal(await page.locator('#reasoning-trace').getByText(/操作和依据|待确认操作|能力缺失|待补能力/).count(),0);
      assert.equal(await cards.count(),4);
      assert.match(await cards.first().innerText(),/12mL/);
      assert.match(await cards.nth(1).innerText(),/70℃/);
      assert.equal(await page.locator('#semantic-flow .doc-gap').count(),1);
      const dragged=await cards.nth(1).getAttribute('data-step-id');
      await cards.nth(1).evaluate(el=>el.scrollIntoView({block:'center'}));
      await cards.nth(1).locator('.flow-index').dragTo(cards.nth(2).locator('.flow-index'));
      assert.equal(await cards.nth(2).getAttribute('data-step-id'),dragged);
      await assert.rejects(page.evaluate(()=>window.getAgentHarnessInput()),/卡片已修改/);
      await page.locator('#semantic-flow').getByText(/与文档顺序不一致/).first().waitFor();
      await cards.first().locator('.flow-remove').click();
      assert.equal(await cards.count(),3);
      await checkNumbers();
      assert.equal(await page.locator('#semantic-flow .doc-gap').count(),2);
      await page.getByText('恢复操作',{exact:true}).click();
      assert.equal(await cards.count(),4);
      assert.match(await cards.first().innerText(),/12mL/);
      await page.locator('.doc-node .doc-locate').first().click();
      assert(await cards.first().evaluate(el=>el.classList.contains('doc-selected')));
      await cards.first().locator('strong').first().click();
      assert.equal(await page.locator('.doc-node.doc-selected').count(),1);
      await page.fill('#library-search','视觉检测');
      await page.locator('.op-card[data-id="robot.meta.inspect_sample_appearance"] .op-add').first().click();
      assert.equal(await cards.count(),5);
      assert.equal(await cards.nth(4).getAttribute('data-doc-phase'),'P01');
      await page.locator('#semantic-flow .doc-gap button').click();
      await modal.locator('.operation-row.is-active:visible').waitFor();
      assert.match(await modal.locator('.operation-row.is-active strong').innerText(),/无法识别的装置/);
      assert.equal(await modal.locator('.operation-editor:visible').count(),1);
      await modal.locator('header button').click();
      assert.equal(await page.locator('#planner-mode,#task-route,#planner-scenario,#task-profile,#agent-planning-test').count(),0);
      await page.fill('#intent-input','执行一次完整的模拟油脂提取实验');
      page.once('dialog',d=>d.accept());
      await page.click('#parse-intent');
      await page.locator('#reasoning-trace .doc-node').first().waitFor();
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.source_type),'workflow_document');
      assert.equal(await page.locator('.extraction-chart,.cot-diagram').count(),0);
      assert.equal(await page.inputValue('#intent-input'),'执行一次完整的模拟油脂提取实验');
      assert.equal(await page.locator('#reasoning-trace .doc-node').count(),21);
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.scenario_id),'soxhlet_simulation');
      assert.ok(await page.locator('#semantic-flow .flow-card').count()>60);
      assert.ok(await page.isDisabled('#simulate-execution'));
      await page.click('#clear-flow');
      assert.equal(await page.locator('#reasoning-trace .doc-node').count(),0);
      assert(await page.locator('#clarification-input').isVisible());
      await page.click('#workflow-docs-open');
      await modal.locator('input[name=name]').fill('花椒麻度检测');
    }
    await modal.locator('.history').click();
    if(!process.argv[2]){
      page.once('dialog',d=>d.accept());
      await modal.getByRole('button',{name:'重新解析并匹配 V001'}).click();
      await modal.getByText(/V002 .*由 V001 重新解析生成/).waitFor({timeout:6000});
      await modal.getByText(/生成时：解析规则 [a-f0-9]{10} .*本次匹配规则 [a-f0-9]{10}/).waitFor();
      await modal.getByText('元操作匹配与补充').waitFor();
      await modal.locator('.history').click();
      await modal.getByRole('button',{name:'V002',exact:true}).waitFor();
    }
    const remove=modal.getByRole('button',{name:'移除 V001'});
    page.once('dialog',d=>d.dismiss());
    await remove.click();
    page.once('dialog',d=>d.accept());
    await remove.click();
    await modal.getByText(/V001 已移除/).waitFor();
    assert.equal(await remove.count(),0);
    const purge=modal.getByRole('button',{name:'永久删除 V001'});
    page.once('dialog',d=>d.dismiss());
    await purge.click();
    page.once('dialog',d=>d.accept('V001'));
    await purge.click();
    await modal.getByText(/V001 已永久删除/).waitFor();
    assert.equal(await purge.count(),0);
    assert.equal(await page.locator('#doc-reference').count(),0);
    if(!process.argv[2]){
      await modal.locator('header button').click();
      await page.click('#clear-flow');
      assert.equal(await page.inputValue('#workflow-mode'),'default');
      await page.fill('#intent-input','进行花椒麻度检测');
      const nodes=page.locator('#reasoning-trace .doc-node');
      const checkPepper=async()=>{
        await nodes.nth(5).waitFor({timeout:15000});
        assert.equal(await nodes.count(),6);
        assert.deepEqual(await nodes.evaluateAll(items=>items.map(el=>el.querySelectorAll('li').length)),[3,6,4,2,1,1]);
        assert.match(await nodes.first().innerText(),/配制标准液和空白对照液/);
        assert.match(await nodes.last().innerText(),/根据测量结果换算含量/);
        assert.match(await nodes.nth(2).innerText(),/用滤纸过滤已补足体积的溶液/);
        assert.equal(await page.locator('#semantic-flow .doc-gap').count(),0);
        assert.equal(await page.locator('#semantic-flow .flow-card').count(),29);
        assert.equal(await page.locator('#semantic-flow .doc-group').count(),6);
        assert.ok(await page.isDisabled('#simulate-execution'));
        assert.equal(await page.inputValue('#intent-input'),'进行花椒麻度检测');
        const links=nodes.locator('button.doc-jump');
        assert.equal(await links.count(),2);
        assert.equal(await nodes.nth(1).locator('.doc-inline').count(),2);
        assert.equal(await nodes.locator('.doc-jump').filter({hasText:'待填写'}).count(),0);
        const panel=page.locator('.doc-fields');
        const inputs=panel.locator('input');
        assert.equal(await inputs.count(),2);
        if(await inputs.first().isVisible()) await panel.locator('summary').click();
        for(let i=0;i<2;i++){
          const link=links.nth(i);
          assert.equal(await link.getAttribute('data-key'),await inputs.nth(i).getAttribute('data-doc-key'));
          await link.click();
          assert.ok(await inputs.nth(i).evaluate(el=>el===document.activeElement));
          await page.mouse.move(0,0);
          assert.deepEqual(await link.evaluate(el=>[getComputedStyle(el).color,getComputedStyle(el).textDecorationLine]),
            ['rgb(255, 218, 126)','underline']);
        }
        assert.doesNotMatch(await panel.innerText(),/仅供界面测试|单份|空白对照液的甲醇加入量/);
        const fillDefaults=panel.getByRole('button',{name:'一键填入默认值',exact:true});
        assert.equal(await fillDefaults.evaluate(el=>getComputedStyle(el).backgroundColor),'rgb(25, 69, 121)');
        await fillDefaults.click();
        assert.deepEqual(await inputs.evaluateAll(xs=>xs.map(x=>x.value)),['0.1','50']);
        assert.ok(await page.evaluate(()=>Object.values(latestConditionalWorkflow.parameters)
          .filter(f=>f.editable).every(f=>f.value===null)));
        await inputs.first().fill('0.12');
        await fillDefaults.click();
        assert.equal(await inputs.first().inputValue(),'0.12');
        await panel.locator('button.primary').click();
        assert.equal(await links.count(),2);
        assert.equal(await links.first().innerText(),'0.12 g');
        await links.first().click();
        assert.equal(await inputs.first().inputValue(),'0.12');
      };
      await page.click('#parse-intent');
      await checkPepper();
      assert.equal(await page.evaluate(()=>Object.keys(latestConditionalWorkflow.agents).length),4);
      const titles=await nodes.locator('strong').allTextContents();
      expectedProfile='';
      await page.selectOption('#workflow-mode','');
      page.once('dialog',d=>d.accept());
      const offline=page.waitForResponse(r=>r.url().endsWith('/workflow-documents/from-text'));
      await page.click('#parse-intent');
      assert.equal((await (await offline).json()).profile,'');
      await checkPepper();
      assert.deepEqual(await nodes.locator('strong').allTextContents(),titles);
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.agents),undefined);
      assert.match(await page.innerText('#task-progress'),/离线编排/);
      await page.click('#clear-flow');
      await page.fill('#intent-input','样品定时静置');
      await page.click('#parse-intent');
      await nodes.nth(2).waitFor();
      assert.equal(await nodes.count(),3);
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.agents),undefined);
      await page.locator('.doc-jump[data-key=sample_name]').click();
      await page.fill('[data-doc-key=sample_name]','测试样品');
      await page.click('[data-doc-defaults]');
      assert.equal(await page.inputValue('[data-doc-key=sample_name]'),'测试样品');
      assert.equal(await page.inputValue('[data-doc-key=target_location]'),'');
      assert.equal(await page.inputValue('[data-doc-key=hold_seconds]'),'30');
      assert.equal(await page.inputValue('[data-doc-key=storage_mode]'),'常规');
      await page.fill('[data-doc-key=hold_seconds]','90');
      await page.click('.doc-fields button.primary');
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.parameters.sample_name.value),'测试样品');
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.parameters.hold_seconds.value),90);
      assert.ok(await page.isDisabled('#simulate-execution'));
      await page.click('#clear-flow');
      await page.click('#workflow-docs-open');
      assert.equal(await page.inputValue('#document-mode'),'');
      assert.ok(await modal.locator('[name=online]').isDisabled());
      await modal.locator('input[name=name]').fill('离线测试');
      await modal.locator('input[type=file]').setInputFiles({
        name:'steps.txt',mimeType:'text/plain',buffer:Buffer.from('称量样品。')});
      const generated=page.waitForResponse(r=>r.url().endsWith('/workflow-documents/generate'));
      await modal.locator('[type=submit]').click();
      assert.equal((await (await generated).json()).mode,'local');
      await modal.locator('.operation-review').getByText('元操作匹配与补充').waitFor();
      assert.ok(await modal.locator('#doc-ai-review').isHidden());
      await modal.locator('#apply-document-plan').click();
      await nodes.first().waitFor();
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow.profile),'');
      const registry=JSON.parse(fs.readFileSync('knowledge/planner_scenarios/registry.json','utf8'));
      for(const profile of ['', 'default']){
        expectedProfile=profile;
        await page.selectOption('#workflow-mode',profile);
        for(const entry of registry.scenarios.filter(e=>e.enabled && !e.input_method)){
          const config=JSON.parse(fs.readFileSync(entry.file,'utf8'));
          const steps=config.nodes||config.operations;
          const count=(config.phases||steps).length;
          await page.click('#clear-flow');
          await page.fill('#intent-input',entry.name);
          await page.click('#parse-intent');
          await nodes.nth(count-1).waitFor({timeout:15000});
          assert.equal(await nodes.count(),count,entry.id);
          assert.equal(await page.evaluate(()=>latestConditionalWorkflow.scenario_id),entry.id);
          assert.equal(await page.evaluate(()=>latestConditionalWorkflow.profile),profile);
          assert.equal(await page.locator('#semantic-flow .flow-card').count(),
            steps.filter(n=>n.operation_id).length,entry.id);
          assert.ok(await page.isDisabled('#simulate-execution'));
        }
      }
      // A newly imported alias works without pinning or changing the document app.
      const capture=()=>page.evaluate(()=>({
        graph:document.getElementById('reasoning-trace').innerText,
        cards:[...document.querySelectorAll('#semantic-flow .flow-card')].map(el=>[el.dataset.stepId,el.textContent]),
        phases:latestConditionalWorkflow.phases, nodes:latestConditionalWorkflow.nodes,
        digest:latestConditionalWorkflow.source_digest
      }));
      for(const profile of ['default','']){
        expectedProfile=profile;
        await page.click('#clear-flow');
        await page.selectOption('#workflow-mode',profile);
        await page.click('#workflow-docs-open');
        await modal.locator('input[name=name]').fill('油脂抽提');
        await modal.locator('input[type=file]').setInputFiles('docs/油脂抽提文档/油脂抽提实验步骤(1).docx');
        await modal.locator('[type=submit]').click();
        await modal.locator('.operation-review').getByText('元操作匹配与补充').waitFor({timeout:30000});
        await modal.locator('#apply-document-plan').click();
        await nodes.nth(8).waitFor({timeout:15000});
        const uploaded=await capture();
        await page.click('#clear-flow');
        await page.fill('#intent-input','进行皮革油脂提取');
        await page.click('#parse-intent');
        await nodes.nth(8).waitFor({timeout:15000});
        assert.deepEqual(await capture(),uploaded);
        assert.ok(await page.isDisabled('#simulate-execution'));
        console.log('Document and alias agree:',profile||'offline',uploaded.cards.length,'cards');
      }
      console.log('Registered scenarios: both modes, stage and card counts verified');
      console.log('AI and offline: complete P01–P06, document upload and execution lock verified');
    }
    assert.deepEqual(errors,[]);
    if(!process.argv[2]){
      for(const mode of ['ai','offline']) for(const route of ['generate','compose','from-text'])
        assert.ok(archived.has(route+'-'+mode),route+'-'+mode);
    }
  } finally {
    await browser?.close();
    server.kill();
    if(path.dirname(tmp)===os.tmpdir() && path.basename(tmp).startsWith('vd10-docs-'))
      fs.rmSync(tmp,{recursive:true,force:true,maxRetries:3});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
