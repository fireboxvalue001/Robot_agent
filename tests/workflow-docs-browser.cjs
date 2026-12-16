const {chromium}=require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'vd10-docs-'));
  const server=spawn(path.resolve('.venv/Scripts/python.exe'),['-m','uvicorn','backend.server:app','--port','0'],{
    windowsHide:true,env:{...process.env,MQTT_ENABLED:'false',MANUAL_IMPORT_LOCAL_ACCESS:'1',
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
    await page.click('#workflow-docs-open');
    const modal=page.locator('#workflow-docs');
    await modal.locator('input[name=name]').fill(process.argv[3]||'花椒麻度检测');
    await modal.locator('input[type=file]').setInputFiles(process.argv[2]||{
      name:'demo.txt',mimeType:'text/plain',buffer:Buffer.from('观察样品是否有颜色变化。\n水浴加热至清澈透明。\n确认无泄漏。')});
    await modal.locator('[type=submit]').click();
    if(!process.argv[2]){
      const summary=modal.getByText(/^单步操作与观察需求/);
      await summary.click();
      const done=modal.getByText(/^已匹配（/);
      await done.click();
      await modal.getByText(/清澈透明 · 视觉检测/).waitFor();
      await modal.getByText(/颜色变化 · 需要确认/).click();
      page.once('dialog',d=>d.accept());
      await modal.getByText('确认复用',{exact:true}).click();
      await done.click();
      await modal.getByText(/颜色变化 · 视觉检测/).waitFor();
      await modal.getByText(/无泄漏 · 能力缺失/).click();
      await modal.getByText('申请补充单步接口').filter({visible:true}).click();
      await modal.locator('input[placeholder="输入对象"]:visible').fill('测试对象');
      page.once('dialog',d=>d.accept());
      await modal.getByText('审核并登记到能力库').filter({visible:true}).click();
      await modal.getByText(/单步操作与观察需求 · 已覆盖/).waitFor();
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
    await modal.locator('.history').click();
    const remove=modal.getByRole('button',{name:'移除 V001'});
    page.once('dialog',d=>d.dismiss());
    await remove.click();
    page.once('dialog',d=>d.accept());
    await remove.click();
    await modal.getByText(/V001 已移除/).waitFor();
    assert.equal(await remove.count(),0);
    assert.equal(await page.locator('#doc-reference').count(),0);
    assert.deepEqual(errors,[]);
  } finally {
    await browser?.close();
    server.kill();
    if(path.dirname(tmp)===os.tmpdir() && path.basename(tmp).startsWith('vd10-docs-'))
      fs.rmSync(tmp,{recursive:true,force:true,maxRetries:3});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
