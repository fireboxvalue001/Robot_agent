'use strict';

globalThis.CandidatePlanningView=Object.freeze({
  escape(value){return String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#039;');},
  stageError(stage){return stage?.status==='completed'&&stage?.output?'':stage?.error||'';},
  label(value){return {queued:'等待处理',running:'处理中',completed:'已完成',partial_failed:'部分未完成',failed:'处理失败',blocked:'暂无法处理',disabled:'本组未启用',unknown:'尚待核对',needs_review:'候选存在待核对项',review_incomplete:'审查依据不足，候选图仍可查看',logical_candidate:'已形成逻辑候选',consistent:'所给依据下未发现矛盾',revise:'建议修订',insufficient_evidence:'依据不足'}[value]||value||'等待处理';}
});

(()=>{
  const host=document.querySelector('.result-panel');if(!host)return;
  const esc=CandidatePlanningView.escape,label=CandidatePlanningView.label;
  const pane=document.createElement('section');pane.id='agent-planning-test';
  pane.innerHTML='<h3>智能体候选规划测试</h3><p>独立比较能力组合、逻辑修正和展示方案，不替换原流程、不执行设备。</p><button type="button" id="candidate-planning-open" class="button compact">打开候选规划测试</button>';
  host.append(pane);
  const dialog=document.createElement('dialog');dialog.id='agent-planning-dialog';dialog.setAttribute('aria-labelledby','candidate-planning-title');
  const roles={capability:'目标拆解与能力组合',ordering:'独立审查与受限修正',visualization:'分组与展示规划'};
  dialog.innerHTML=`<header><div><h2 id="candidate-planning-title">独立候选规划对比</h2><p>新链路只在此测试。原规则流程、C3编排及现有三智能体审查入口保持不变。</p></div><form method="dialog"><button class="button" aria-label="关闭候选规划测试">关闭</button></form></header>
  <div class="planning-settings">${Object.entries(roles).map(([id,name])=>`<label>${name}模型<select data-planning-model="${id}"></select></label>`).join('')}<label>最多候选数<select id="candidate-count"><option value="1">1个（完整长流程建议先选此项）</option><option value="2">2个（需足够模型输出额度）</option></select></label></div>
  <details><summary>高级测试：组件消融</summary>${Object.entries(roles).map(([id,name])=>`<label><input type="checkbox" data-planning-disabled="${id}">本次不启用${name} </label>`).join('')}<p>被关闭的环节不会由规则结果冒充；没有合法AI候选时不绘制候选图。</p></details>
  <div class="planning-actions"><button type="button" id="candidate-start" class="button">规划当前任务</button><button type="button" id="candidate-refresh" class="button">刷新记录</button><button type="button" id="candidate-export" class="button" disabled>导出测试JSON</button></div>
  <p id="candidate-status" role="status"></p><details><summary>候选测试历史（独立存储）</summary><div id="candidate-history"></div></details><div id="candidate-result"></div>`;
  document.body.append(dialog);
  const $=id=>dialog.querySelector('#'+id);
  let configured=false,busy=false,record=null,id=null,timer=null,generation=0,selected=null;
  const terminal=new Set(['completed','partial_failed','failed','interrupted']);
  function lock(){$('candidate-start').disabled=busy||!configured;}
  async function api(path,payload){const response=await fetch('/api/agent-planning'+path,payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{cache:'no-store'});const data=await response.json();if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'请求未通过，请核对配置和任务范围。');return data;}
  async function history(){const data=await api('/runs');$('candidate-history').innerHTML=data.items.map(item=>`<button type="button" class="button planning-candidate" data-candidate-record="${esc(item.id)}">${esc(item.created)} ${esc(label(item.status))}</button>`).join('')||'<p>暂无独立测试记录</p>';}
  function render(data){
    const c=data.snapshot.context,r=data.result;
    const choices=(r.candidates||[]).map(choice=>r.selected?.id===choice.id?r.selected:choice);
    if(!choices.some(choice=>choice.id===selected))selected=r.selected?.id||choices[0]?.id;
    const candidate=r.selected?.id===selected?r.selected:choices.find(choice=>choice.id===selected);
    const view=r.presentation?.candidate_id===selected?r.presentation:null;
    const graph=view?`<div class="${view.layout==='wide'?'planning-graph-wide':''}">${renderConfiguredWorkflow(view.definition)}</div>`:'<p role="status">尚无已通过展示契约的候选图；不使用规则图或旧图占位。</p>';
    const issues=(candidate?.issues||[]).map(issue=>`<li>${esc(issue.message)}</li>`).join('');
    const stages=Object.entries({planning:'目标拆解与组合',review:'独立审查与修正',presentation:'展示规划'}).map(([role,name])=>{
      const stage=r.stages[role],error=CandidatePlanningView.stageError(stage);return `<section><h3>${name}：${esc(label(stage?.status))}</h3>${error?`<p class="planning-error">${esc(error)}</p>`:''}<details><summary>查看有限选项、反馈和原始记录</summary><pre>${esc(JSON.stringify(stage||{},null,2))}</pre></details></section>`;
    }).join('');
    const findings=(candidate?.model_findings||r.review?.findings||[]).filter(f=>f.candidate_id===selected).map(f=>`<li><strong>${esc(f.title)}</strong><p>涉及：${esc(f.step_ids.map(id=>c.slots[id]?.label||id).join('、'))}</p><p>${esc(f.suggestion)}</p><small>${f.status==='program_verified'?'已由程序核验当前候选的登记约束；不代表完整方法审查。':'历史模型意见，未经本版证据校验，不作为已确认问题。'}</small><details><summary>查看判断依据和实际检查记录</summary><pre>${esc(JSON.stringify({evidence_ref:f.evidence_ref,source:f.source,expected:f.expected,observed:f.observed},null,2))}</pre></details></li>`).join('');
    $('candidate-result').innerHTML=`<p><strong>任务：</strong>${esc(c.task)}</p><p>运行：${esc(label(data.status))}；结论：${esc(label(r.conclusion))}</p><p>${esc(r.notice||'独立测试进行中，不修改原流程。')}</p>${r.error?`<p class="planning-error">${esc(r.error)}</p>`:''}
    <p>${esc(r.review_scope||'本记录只用于候选比较，不证明完整专业方法或物理条件已满足。')}</p><div>${choices.map(choice=>`<button type="button" class="button planning-candidate" data-candidate-choice="${esc(choice.id)}" aria-pressed="${selected===choice.id}">候选${esc(choice.id)} · ${choice.issues.length?'需核对':'程序检查未发现问题'}</button>`).join('')}</div>
    ${candidate?`<section><h3>候选${esc(candidate.id)}检查结果</h3>${issues?`<ul class="planning-warning">${issues}</ul>`:'<p>程序检查未发现候选缺口；不代表实验方法获批或设备就绪。</p>'}${findings?`<ol>${findings}</ol>`:''}<details><summary>候选动作与依赖（不是执行指令）</summary><pre>${esc(JSON.stringify(candidate.proposal,null,2))}</pre></details></section>`:''}
    <div class="planning-compare"><section><h3>原规则流程（只读基线）</h3>${renderConfiguredWorkflow(c.baseline)}</section><section><h3>AI候选规划与展示${view?'':'（待生成）'}</h3>${graph}</section></div>${stages}
    <details><summary>规则、版本与模型配置快照</summary><pre>${esc(JSON.stringify({context_sha256:data.snapshot.context_sha256,models:data.snapshot.models,metrics:r.metrics,knowledge_limits:c.policy.knowledge_gaps,engine_version:c.engine_version},null,2))}</pre></details>`;
    // The comparison is a historical experiment; navigation must not alter the live task.
    for(const link of dialog.querySelectorAll('[data-flow-jump-kind]')){link.removeAttribute('href');link.removeAttribute('tabindex');link.setAttribute('aria-disabled','true');}
  }
  async function refresh(token=generation){if(!id)return;try{const data=await api('/runs/'+id);if(token!==generation)return;record=data;render(data);$('candidate-export').disabled=false;busy=!terminal.has(data.status);lock();$('candidate-status').textContent='候选测试：'+label(data.status)+'；原流程未改变。';if(busy&&dialog.open)timer=setTimeout(()=>refresh(token),1500);else if(!busy)history().catch(()=>{});}catch(e){if(token===generation){busy=false;lock();$('candidate-status').textContent='读取记录失败：'+e.message+'。刷新不会重复调用模型。';}}}
  pane.querySelector('button').addEventListener('click',async()=>{dialog.showModal();try{const status=await api('/status');configured=status.configured;for(const select of dialog.querySelectorAll('[data-planning-model]')){const old=select.value;select.innerHTML=Object.entries(status.profiles).map(([id,p])=>`<option value="${esc(id)}">${esc(id)}：${esc(p.model)}</option>`).join('');if(status.profiles[old])select.value=old;}$('candidate-status').textContent=configured?'共享服务端密钥，按职责选择模型；请先在原界面生成已登记场景的草案。':'尚未配置共享模型密钥。';lock();await history();if(id)refresh(generation);}catch(e){configured=false;lock();$('candidate-status').textContent=e.message;}});
  dialog.addEventListener('close',()=>{generation++;clearTimeout(timer);});
  $('candidate-start').addEventListener('click',async()=>{if(busy||!configured)return;const token=++generation;clearTimeout(timer);busy=true;lock();try{
    const source=window.getAgentHarnessInput();
    const models=Object.fromEntries([...dialog.querySelectorAll('[data-planning-model]')].map(s=>[s.dataset.planningModel,s.value]));
    const disabled_agents=[...dialog.querySelectorAll('[data-planning-disabled]:checked')].map(s=>s.dataset.planningDisabled);
    record=null;selected=null;$('candidate-export').disabled=true;$('candidate-result').innerHTML='<p>正在提交独立规划，尚无AI候选图。</p>';
    const response=await api('/runs',{...source,models,disabled_agents,max_candidates:Number($('candidate-count').value)});id=response.run_id;if(token===generation)refresh(token);else{busy=false;lock();}
  }catch(e){busy=false;lock();if(token===generation)$('candidate-status').textContent=e.message;}});
  $('candidate-refresh').addEventListener('click',()=>{clearTimeout(timer);refresh(++generation);});
  dialog.addEventListener('click',e=>{const choice=e.target.closest('[data-candidate-choice]');if(choice&&record){selected=choice.dataset.candidateChoice;render(record);}const history=e.target.closest('[data-candidate-record]');if(history){clearTimeout(timer);id=history.dataset.candidateRecord;selected=null;refresh(++generation);}if(e.target.closest('[data-flow-jump-kind]'))e.preventDefault();});
  $('candidate-export').addEventListener('click',()=>{if(!record)return;const url=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='candidate-'+record.id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
})();
