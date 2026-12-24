const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'vd10-docs-'));
  const server=spawn(path.resolve('.venv/Scripts/python.exe'),['-m','uvicorn','backend.server:app','--port','0'],{
    windowsHide:true,env:{...process.env,MQTT_ENABLED:'false',MANUAL_IMPORT_LOCAL_ACCESS:'1',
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
    page.on('pageerror',e=>errors.push(e.message));
    assert.equal((await page.request.get(url+'/api/workflow-documents/options')).status(),403);
    await page.goto(url);
    if(!process.argv[2]){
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
      assert.match(await parts.nth(0).innerText(),/配制记录/);
      assert.equal(await parts.nth(0).locator('.flow-card').count(),2);
      assert.match(await parts.nth(0).innerText(),/按已确认方法取用标准品/);
      assert.match(await parts.nth(1).innerText(),/空白对照液/);
      assert.match(await parts.nth(2).innerText(),/按浓度逐份测量/);
      assert.deepEqual(await parts.locator('.flow-index').allTextContents(),['P01.01.01','P01.01.02','P01.02.01','P01.02.02','P01.03.01']);
      const jumps=page.locator('#reasoning-trace .doc-jump');
      assert.equal(await jumps.count(),2);
      assert.equal(await page.locator('[data-doc-defaults]').count(),0);
      await jumps.first().click();
      const focused=page.locator('.doc-fields input:focus');
      assert.match(await focused.evaluate(el=>el.parentElement.textContent),/标准液的水加入量/);
      await focused.fill('6');
      await page.click('.doc-fields button.primary');
      assert.equal(await jumps.count(),1);
      await jumps.first().click();
      assert.match(await focused.evaluate(el=>el.parentElement.textContent),/空白对照液的水加入量/);
      assert.equal(await focused.inputValue(),'');
      await focused.fill('3');
      await page.click('.doc-fields button.primary');
      assert.equal(await jumps.count(),0);
      await page.reload();
      const demo=JSON.parse(sample);
      demo.name='花椒麻度检测';
      demo.version='V017';
      for(const f of Object.values(demo.parameters)) f.label=f.label.replace('水加入量','甲醇加入量');
      await page.waitForFunction(()=>metaIndex.size>0);
      await page.evaluate(plan=>DocumentDraft.apply(plan,DocumentDraft.beforeApply()),demo);
      await jumps.first().click();
      const inputs=page.locator('.doc-fields input');
      assert.match(await page.locator('.doc-fields').innerText(),/仅供界面测试/);
      await page.click('[data-doc-defaults]');
      assert.deepEqual(await inputs.evaluateAll(xs=>xs.map(x=>x.value)),['10','5']);
      assert.equal(await jumps.count(),2);
      await inputs.first().fill('7');
      await page.click('[data-doc-defaults]');
      assert.equal(await inputs.first().inputValue(),'7');
      await page.click('.doc-fields button.primary');
      assert.equal(await jumps.count(),0);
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
      await page.locator('.doc-jump').first().waitFor();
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
      assert.equal(await page.locator('#reasoning-trace .doc-jump').count(),0);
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
      await page.selectOption('#planner-mode','rules');
      await page.fill('#intent-input','执行一次完整的模拟油脂提取实验');
      page.once('dialog',d=>d.accept());
      await page.click('#parse-intent');
      await page.locator('#semantic-flow .flow-card').first().waitFor();
      assert.equal(await page.locator('#reasoning-trace .doc-node').count(),0);
      assert(await page.locator('#clarification-input').isVisible());
      assert.equal(await page.evaluate(()=>latestConditionalWorkflow?.scenario_id),'soxhlet_simulation');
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
    assert.deepEqual(errors,[]);
  } finally {
    await browser?.close();
    server.kill();
    if(path.dirname(tmp)===os.tmpdir() && path.basename(tmp).startsWith('vd10-docs-'))
      fs.rmSync(tmp,{recursive:true,force:true,maxRetries:3});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
