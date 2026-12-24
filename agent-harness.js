"use strict";

globalThis.AgentHarnessView = Object.freeze({
  escape(value) {
    return String(value ?? "").replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
      .replaceAll('"','&quot;').replaceAll("'",'&#039;');
  },
  label(value) {
    return {queued:'等待处理',running:'正在处理',completed:'已完成',partial_failed:'部分未完成',failed:'处理失败',
      interrupted:'运行已中断',disabled:'本组未启用',pass:'检查通过',fail:'发现流程问题',unknown:'有内容待核对'}[value] || String(value || '等待处理');
  },
  pendingVisualization(status) {
    return {failed:'智能体流程图生成失败，请查看技术记录后重新审查。',
      interrupted:'本次审查已中断，尚未生成智能体流程图。',
      disabled:'本实验组未启用可视化智能体，不展示流程图。',
      running:'智能体正在生成流程图，请稍候。'}[status] || '等待智能体生成流程图。';
  },
  location(workflow, stepIds) {
    const phases = new Set(workflow.nodes.filter(n=>stepIds.includes(n.id)).map(n=>n.phase_id));
    return workflow.phases.filter(p=>phases.has(p.id)).map(p=>p.label).join('、') || '整体流程';
  },
  splitSummary(workflow, output) {
    if (!workflow.sentence_parts || !output) return '';
    const esc=AgentHarnessView.escape;
    const checks=new Map(output.checks.map(c=>[c.rule_id,c]));
    return '<details><summary>逐句查看原文和切分结果</summary>'+
      Object.entries(workflow.sentence_parts).map(([id,s])=>{
        const check=checks.get('source:'+id);
        const parts=[...(s.prerequisites||[]).map(p=>'前提：'+esc(p)),
          ...s.actions.map(a=>esc([a.action,...(a.temperatures||[])].join(' ')))];
        return '<p><strong>'+esc(id)+' · '+esc(AgentHarnessView.label(check?.verdict))+'</strong><br>'+
          esc(s.source)+'</p><ol>'+parts.map(v=>'<li>'+v+'</li>').join('')+'</ol>'+
          (s.sample_reference?'<p>取样明细见 '+esc(s.sample_reference)+'，不重复取样。</p>':'');
      }).join('')+'</details>';
  },
  capabilitySummary(check, workflow) {
    if (!check) return '';
    const esc = AgentHarnessView.escape;
    const uncovered = check.uncovered_actions || [];
    const gaps = uncovered.length ? `<div class="harness-capability-check"><p class="harness-error">尚未编排的动作（${uncovered.length}）</p><ol>${uncovered.map(a=>
      `<li><strong>${esc(a.step)} · ${esc(a.name)}</strong><p>${esc(a.reason)}</p></li>`).join('')}</ol></div>` : '';
    if (!check.missing_operations.length) return gaps || '<p class="harness-capability-check">能力库核对：本次编排的操作均可在能力库中找到，未发现缺失能力。模型调用或报告处理失败不等于缺少能力。</p>';
    return gaps + `<div class="harness-capability-check"><p class="harness-error">能力库核对：以下操作未找到可用能力：</p><ol>${check.missing_operations.map(op=>`<li><strong>${esc(op.name)}</strong><p>所在步骤：${esc(AgentHarnessView.location(workflow,op.step_ids))}</p><p>${esc(op.reason)}</p><p>请确认已有同用途操作；确需新增时，经用户批准后再加入能力库。</p></li>`).join('')}</ol></div>`;
  },
  definition(workflow, output, findings = []) {
    const copy = JSON.parse(JSON.stringify(workflow));
    const views = new Map(output.phases.map(phase => [phase.phase_id,phase]));
    copy.phases = copy.phases.map(phase => {
      const view = views.get(phase.id);
      if (!view) throw new Error('智能体图缺少阶段，不能展示为完整结果');
      const notes = findings.filter(f=>f.step_ids.some(id=>workflow.nodes.some(n=>n.id===id&&n.phase_id===phase.id))).map(f=>f.title);
      const subtitle = [view.subtitle,...[...new Set(notes)].slice(0,3).map(note=>'待核对：'+note)].join('；');
      const diagram = {...phase.diagram,user_facing:true,preserve_title:true,subtitle};
      for (const key of ['combine_with','combined_label','functions','subtitle_without_parameters']) delete diagram[key];
      return {...phase,label:view.title,diagram};
    });
    return copy;
  },
  variants(mode, models) {
    if (mode === 'ablation') return [{label:'完整四智能体',models,disabled_agents:[]},
      ...['decomposition','capability','ordering','visualization'].map(role=>({label:`移除${role}`,models,disabled_agents:[role]}))];
    const names = [...new Set(Object.values(models))];
    if (names.length < 2) throw new Error('模型替换实验至少需要选择两个不同的服务端模型配置。');
    return names.map(name=>({label:`整链模型：${name}`,models:{decomposition:name,capability:name,ordering:name,visualization:name},disabled_agents:[]}));
  }
});

(() => {
  const header = document.querySelector('.flow-panel .section-title');
  if (!header) return;
  const esc = AgentHarnessView.escape;
  const roles = {decomposition:'分解前后一致性校验',capability:'元操作能力库检查',ordering:'时序与规则检查',visualization:'流程图检查'};
  const button = document.createElement('button');
  button.type = 'button'; button.id = 'agent-harness-open'; button.className = 'button compact';
  button.textContent = '四智能体对比（实验）'; header.append(button);
  const dialog = document.createElement('dialog');
  dialog.id = 'agent-harness'; dialog.setAttribute('aria-labelledby','agent-harness-title');
  dialog.innerHTML = `<header><div><h2 id="agent-harness-title">四智能体审查与对比</h2><p>仅审查规划逻辑，不替换原编排，不执行设备。参数未填完也能审查和画图；当前任务的参数可点击定位，历史任务只读。</p></div><form method="dialog"><button class="button" aria-label="关闭智能体对比">关闭</button></form></header>
    <div class="harness-config"><label>实验方式<select id="harness-mode"><option value="single">单次四智能体审查</option><option value="ablation">组件消融：完整链路与分别移除一个智能体</option><option value="models">模型替换：所选不同模型分别运行整链</option></select></label>
    ${Object.entries(roles).map(([role,label])=>`<label>${label}模型<select data-harness-model="${role}"></select></label>`).join('')}</div>
    <p id="harness-config-note" role="status"></p><div class="harness-actions"><button id="harness-start" class="button primary" type="button">审查当前流程</button><button id="harness-retry" class="button" type="button">刷新当前记录</button><button id="harness-download" class="button" type="button" disabled>下载完整实验JSON</button></div>
    <p id="harness-status" role="status"></p><details><summary>最近实验记录</summary><div id="harness-history"></div></details><div id="harness-result"></div>`;
  document.body.append(dialog);
  const $ = id => dialog.querySelector('#'+id);
  let configured = false, busy = false, sequence = 0, timer = null, handle = null, report = null;
  const terminal = new Set(['completed','partial_failed','failed','interrupted']);
  async function api(path, data) {
    const response = await fetch('/api/agent-harness'+path, data ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)} : {cache:'no-store'});
    const payload = await response.json();
    if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : `接口返回${response.status}，请核对输入和配置。`);
    return payload;
  }
  function lock() { $('harness-start').disabled = busy || !configured; }
  async function history() {
    const result = await api('/runs');
    $('harness-history').innerHTML = result.items.map(item=>`<button type="button" class="button compact" data-harness-history="${esc(item.id)}" data-harness-kind="${esc(item.kind)}">${esc(item.created)} ${item.kind==='comparison'?'对比实验':'单次审查'} ${esc(AgentHarnessView.label(item.status))}</button>`).join('') || '<p>尚无实验记录</p>';
  }
  function isCurrent(workflow) {
    try {
      const current=window.getAgentHarnessInput().workflow;
      if(workflow.source_type==='workflow_document'){
        return current.source_digest===workflow.source_digest &&
          JSON.stringify(current.parameters)===JSON.stringify(workflow.parameters) &&
          JSON.stringify(current.phases)===JSON.stringify(workflow.phases);
      }
      return JSON.stringify(current)===JSON.stringify(workflow);
    }
    catch { return false; }
  }
  function readonlyGraphs(workflow) {
    if (isCurrent(workflow)) return;
    for (const link of dialog.querySelectorAll('[data-flow-jump-kind]')) {
      link.removeAttribute('href'); link.removeAttribute('tabindex'); link.setAttribute('aria-disabled','true');
    }
  }
  function renderRun(data) {
    const context = data.snapshot.context, result = data.result;
    const checks = context.hard_checks;
    const stages = Object.entries(roles).filter(([role])=>role!=='decomposition'||['1.3.0','1.4.0'].includes(context.prompt_version)||result.stages[role]).map(([role,label]) => {
      const stage = result.stages[role];
      const output = stage?.output;
      const legacy = !['1.2.0','1.3.0','1.4.0'].includes(context.prompt_version);
      const findings = (output?.findings || []).filter(f=>!(role==='capability'&&result.capability_check&&f.category==='capability'));
      const capability = role==='capability' ? AgentHarnessView.capabilitySummary(result.capability_check,context.workflow) :
        role==='decomposition' ? AgentHarnessView.splitSummary(context.workflow,output) : '';
      const items = findings.map(f=>`<li><strong>${esc(f.title)}</strong><p><b>所在步骤：</b>${esc(AgentHarnessView.location(context.workflow,f.step_ids))}</p><p><b>问题：</b>${esc(f.description)}</p><p><b>建议：</b>${esc(f.suggestion)}</p></li>`).join('');
      return `<section><h3>${esc(label)}：${esc(AgentHarnessView.label(stage?.status))}</h3>${capability}${output ? `<b class="harness-verdict-${esc(output.verdict)}">${esc(role==='ordering' && context.workflow.source_type==='workflow_document' && output.verdict==='unknown'?'依据不足，需核对':AgentHarnessView.label(output.verdict))}</b><p>${legacy ? '此记录使用旧版审查范围；请重新审查，查看简化后的检查结果。' : esc(role==='ordering' && context.workflow.source_type==='workflow_document'?output.summary:output.summary.slice(0,180))}</p>${items?`<ol class="harness-findings">${items}</ol>`:!legacy&&role==='ordering'?'<p>没有额外列出的规划问题。参数待填及设备接入不在本项检查范围内。</p>':''}` : stage?.error ? `<p class="harness-error">本项处理未完成：${esc(stage.error)}</p><p>其他智能体继续处理；这不是能力库缺项的判断。</p>` : '<p>尚未完成，或本实验组未启用。</p>'}<details><summary>展开规则与技术记录</summary><pre>${esc(JSON.stringify(stage||{},null,2))}</pre></details></section>`;
    }).join('');
    const visualizationStatus = result.stages.visualization?.status || data.status;
    const doc=context.workflow.source_type==='workflow_document';
    const live=doc && isCurrent(context.workflow);
    const baseline=doc ? DocumentDraft.graph(context.workflow,new Map(),live) : renderConfiguredWorkflow(context.workflow);
    let candidate = `<p role="status">${esc(AgentHarnessView.pendingVisualization(visualizationStatus))}</p>`;
    if (result.stages.visualization?.status === 'completed') {
      const findings = ['decomposition','capability','ordering'].flatMap(role=>result.stages[role]?.output?.findings||[]);
      const view=AgentHarnessView.definition(context.workflow,result.stages.visualization.output,findings);
      candidate = doc ? DocumentDraft.graph(view,new Map(view.phases.map(p=>[p.id,p.diagram])),live) : renderConfiguredWorkflow(view);
    }
    $('harness-result').innerHTML = `<p><b>固定任务：</b>${esc(context.task)}</p><p>运行：${esc(AgentHarnessView.label(data.status))}；规划层结论：${esc(AgentHarnessView.label(result.conclusion))}。</p>
      ${result.error ? `<p class="harness-error">${esc(result.error)}</p>` : ''}<p>${esc(result.notice)}</p><details><summary>程序底线检查：${checks.passed?'未发现结构差异':'发现问题'}</summary><pre>${esc(JSON.stringify(checks,null,2))}</pre></details>
      <details><summary>运行时知识与批准范围</summary><ul>${context.knowledge.sources.map(s=>`<li>${esc(s.path)}：${esc(s.approval_scope)}，${esc(s.sha256)}</li>`).join('')}</ul><ul>${context.knowledge.knowledge_gaps.map(g=>`<li>${esc(g)}</li>`).join('')}</ul></details>
      <div class="harness-graphs"><section><h3>${doc?'文档流程（审查基线）':'原规则流程（比较基线，非正确答案）'}</h3>${baseline}</section><section><h3>智能体可视化（原操作与连线不变）</h3>${candidate}</section></div>${stages}
      <details><summary>模型、用量与可复现快照</summary><pre>${esc(JSON.stringify({context_sha256:data.snapshot.context_sha256,models:data.snapshot.models,profiles:data.snapshot.profiles,metrics:result.metrics},null,2))}</pre></details>`;
    readonlyGraphs(context.workflow);
  }
  function renderComparison(data) {
    $('harness-result').innerHTML = `<p>${esc(data.notice)}</p><p>输入与知识快照：${esc(data.snapshot.context_sha256)}</p><div class="harness-table"><table><thead><tr><th>实验组</th><th>状态</th><th>模型配置</th><th>结论</th><th>调用/拒收</th><th>秒</th><th>详情</th></tr></thead><tbody>${data.rows.map(row=>`<tr><td>${esc(row.label)}</td><td>${esc(row.status)}</td><td>${esc(JSON.stringify(row.models))}</td><td>${esc(row.conclusion)}</td><td>${esc(row.metrics?.model_calls??'—')} / ${esc(row.metrics?.rejected_attempts??'—')}</td><td>${esc(row.elapsed_seconds??'—')}</td><td><button type="button" class="button compact" data-harness-history="${esc(row.run_id)}" data-harness-kind="run">查看</button></td></tr>`).join('')}</tbody></table></div><p>这里展示契约稳定性、调用和规则判断，不把无人工标注的结果当作准确率。</p>`;
  }
  async function refresh(token = sequence) {
    if (!handle) return;
    try {
      const current = {...handle};
      const data = await api(`/${current.kind==='comparison'?'comparisons':'runs'}/${current.id}`);
      if (token !== sequence) return;
      report = data; $('harness-download').disabled = false;
      if (data.kind === 'comparison') renderComparison(data); else renderRun(data);
      $('harness-status').textContent = `实验记录状态：${AgentHarnessView.label(data.status)}。原编排未被修改。`;
      busy = !terminal.has(data.status); lock();
      if (busy && dialog.open) timer = setTimeout(()=>refresh(token),2000);
      if (!busy) history().catch(()=>{});
    } catch (error) {
      if (token !== sequence) return;
      busy = false; lock(); $('harness-status').textContent = `读取记录失败：${error.message} 可刷新当前记录，不会重新调用模型。`;
    }
  }
  async function open() {
    dialog.showModal();
    try {
      const settings = await api('/status'); configured = settings.configured;
      for (const select of dialog.querySelectorAll('[data-harness-model]')) {
        const old = select.value;
        select.innerHTML = Object.entries(settings.profiles).map(([id,p])=>`<option value="${esc(id)}">${esc(id)}：${esc(p.model)}</option>`).join('');
        if (settings.profiles[old]) select.value = old;
      }
      $('harness-config-note').textContent = configured ? 'default 跟随全局默认模型，也可以为每个智能体选择独立连接。每个智能体最多调用两次。' : '请先在统一API配置中添加模型。';
      lock(); await history();
      if (handle) { clearTimeout(timer); refresh(sequence); }
    } catch (error) { configured=false;lock();$('harness-config-note').textContent=error.message; }
  }
  button.addEventListener('click',open);
  dialog.addEventListener('close',()=>{clearTimeout(timer);sequence++;});
  $('harness-start').addEventListener('click',async()=>{
    if (busy || !configured) return;
    const token = ++sequence; clearTimeout(timer); busy=true;lock();
    try {
      const input = window.getAgentHarnessInput();
      const models = Object.fromEntries([...dialog.querySelectorAll('[data-harness-model]')].map(s=>[s.dataset.harnessModel,s.value]));
      const mode = $('harness-mode').value;
      report=null;$('harness-download').disabled=true;
      $('harness-result').innerHTML='<p role="status">正在提交新审查，等待智能体流程图生成。</p>';
      $('harness-status').textContent='正在冻结快照并提交独立实验…';
      const result = await api(mode==='single'?'/runs':'/comparisons',mode==='single'?{...input,models}:{...input,variants:AgentHarnessView.variants(mode,models),repetitions:1});
      handle={id:result.run_id||result.comparison_id,kind:mode==='single'?'run':'comparison'};report=null;
      if (token!==sequence) { busy=false;lock();return; }
      await refresh(token);
    } catch(error) { busy=false;lock();if(token===sequence)$('harness-status').textContent=error.message; }
  });
  $('harness-retry').addEventListener('click',()=>{clearTimeout(timer);refresh(++sequence);});
  dialog.addEventListener('click',event=>{
    const jump=event.target.closest('button.doc-jump');
    if(jump && report?.snapshot?.context && isCurrent(report.snapshot.context.workflow)){
      dialog.close(); DocumentDraft.focusField(jump.dataset.key); return;
    }
    const link=event.target.closest('[data-flow-jump-kind]');
    if(link) {
      event.preventDefault();
      if(report?.snapshot?.context && isCurrent(report.snapshot.context.workflow)) {
        dialog.close();jumpToConfiguredRequirement(link,window.getAgentHarnessInput().workflow);
      }
      return;
    }
    const target=event.target.closest('[data-harness-history]');if(!target)return;
    clearTimeout(timer);sequence++;handle={id:target.dataset.harnessHistory,kind:target.dataset.harnessKind};refresh(sequence);
  });
  $('harness-download').addEventListener('click',()=>{
    if(!report)return;
    const blob=new Blob([JSON.stringify(report,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');
    a.href=url;a.download=`${report.id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
})();
