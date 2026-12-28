// Document-only adapter. The saved definition stays separate from the editable card order.
const DocumentDraft = (() => {
  let activePhase, draft, pending = new Map();
  // Both C3 panels use document headings; calls and parameter links retain their substep IDs.
  const groups=new Map(), groupByStep=new Map();
  const collapsed=new Set();
  function groupSteps(phases,groups,groupByStep){
    groups.clear();
    groupByStep.clear();
    for(const step of phases){
      const id=step.source_phase||step.id;
      if(!groups.has(id)) groups.set(id,{id,label:step.source_title||step.label,steps:[]});
      groups.get(id).steps.push(step);
      groupByStep.set(step.id,id);
    }
  }
  const esc = value => escapeHtml(value);
  const signature = () => JSON.stringify([taskId,$("intent-input").value,editorRevision,
    workflow.map(s=>s.id),latestConditionalWorkflow?.parameters]);
  function beforeApply(){
    if(localPlanningInProgress) throw Error("请等待当前编排完成。");
    if((workflow.length || latestConditionalWorkflow || latestPlannerMessage) &&
        !confirm("替换当前编排和未保存的修改？已归档的文档不会改变。")) return null;
    return signature();
  }
  function apply(plan,snapshot,input=null){
    if(localPlanningInProgress || signature()!==snapshot) throw Error("当前任务已变化，请重新应用。");
    if(plan.source_type!=="workflow_document" || plan.execution_allowed!==false || !plan.phases.length)
      throw Error("不是有效的文档草案。");
    const previous=isDocumentPlan() && latestConditionalWorkflow.source_digest===plan.source_digest
      ? latestConditionalWorkflow : null;
    for(const [key,field] of Object.entries(plan.parameters)){
      const old=previous?.parameters[key];
      if(field.editable && old?.editable && old.step_id===field.step_id && old.label===field.label)
        field.value=old.value;
    }
    for(const n of plan.nodes){
      if(n.kind!=="action") continue;
      const op=metaIndex.get(n.operation_id);
      if(!op || op.status==="disabled" || op.version!==n.operation_version){
        n.kind="gap"; n.reason="能力库已更新，请刷新并重新匹配"; delete n.operation_id;
      }
    }
    plan.clarifications=plan.clarifications.filter(c=>plan.parameters[c.field].value==null);
    draft=plan;
    groupSteps(plan.phases,groups,groupByStep);
    collapsed.clear();
    activePhase=groups.keys().next().value;
    pending.clear();
    const titles=[...groups.values()].slice(0,10).map(p=>p.label.replace(/[。；]$/,""));
    const text=input?.text ?? ("按照《"+plan.name+"》的文档流程，依次完成："+titles.join("、")+
      (groups.size>10?"等 "+groups.size+" 个阶段。":"。"));
    plan.inputOrigin=input?.origin || "流程文档";
    plan.inputSettings=input?.settings;
    plan.documentSource=input?.documentSource;
    $("intent-input").value=text;
    $("clarification-input").value="";
    latestSemanticMessage=null;
    latestLocalSemanticPayload=null;
    latestSemanticSource={type:"workflow_document"};
    semanticResultStale=false;
    taskId=createId("doc");
    receivePlannerResult({status:"draft",workflow_definition:plan,reasoning_trace:{decision:{
      status:"DOCUMENT_DRAFT",logical_executable:false}},warnings:[]});
    $("reasoning-trace").closest("details").open=true;
  }
  function project(steps,plan){
    const nodes=new Map(plan.nodes.map(n=>[n.id,n]));
    for(const step of steps){
      const n=nodes.get(step.id);
      step.phaseId=groupByStep.get(n.phase_id);
      step.documentStepId=n.phase_id;
      step.documentStage=groups.get(step.phaseId).label;
      step.documentSource=n;
      step.source=plan.inputOrigin+" "+plan.version;
      step.evidence=[n.step_id,n.source,n.context];
    }
  }
  function place(step,target,selected){
    const phase=target?.phaseId || selected || activePhase;
    step.phaseId=phase;
    step.documentStepId=step.documentSource?.phase_id || target?.documentStepId || groups.get(phase).steps.at(-1).id;
    step.documentStage=groups.get(phase).label;
    const index=workflow.indexOf(step);
    workflow.splice(index,1);
    const ranks=[...groups.keys()];
    const pos=target?workflow.indexOf(target):workflow.findIndex(s=>ranks.indexOf(s.phaseId)>ranks.indexOf(phase));
    workflow.splice(pos<0?workflow.length:pos,0,step);
  }
  function changed(){
    conditionalEditorDirty=true;
    clearEditorFeedback();
    draft.edit_revision=(draft.edit_revision||0)+1;
  }
  function restore(node){
    const projection=projectConditionalOperations({...draft,nodes:[node]});
    if(!projection.steps.length) return showToast("能力版本已变化，请重新应用该文档。");
    project(projection.steps,draft);
    const phase=groupByStep.get(node.phase_id);
    const next=workflow.find(s=>s.phaseId===phase && s.documentSource &&
      draft.nodes.indexOf(s.documentSource)>draft.nodes.indexOf(node));
    workflow.push(projection.steps[0]);
    place(projection.steps[0],next,phase);
    changed();
    resetExecutionState();
    renderAll();
  }
  function orderReview(){
    return !conditionalEditorDirty && !draft.parametersChanged && draft.agents?.ordering?.output;
  }
  function validate(){
    const issues=[];
    const positions=new Map(workflow.map((s,i)=>[s.id,i]));
    const missing=[], removed=[];
    let last=null;
    const sourceSteps=new Map();
    for(const n of draft.nodes){
      if(n.kind!=="action" && n.kind!=="gap") continue;
      if(!sourceSteps.has(n.step_id)) sourceSteps.set(n.step_id,[]);
      sourceSteps.get(n.step_id).push(n);
    }
    for(const node of draft.nodes){
      if(node.kind==="gap" && !node.method_gap){ missing.push(node); continue; }
      if(node.kind!=="action") continue;
      if(!positions.has(node.id)){removed.push(node);continue;}
      const unmet=node.prerequisites.find(key=>(sourceSteps.get(key)||[]).some(n=>
        !positions.has(n.id) || positions.get(n.id)>=positions.get(node.id)));
      if(unmet) issues.push({id:node.id,message:"前序步骤 "+unmet+" 尚未完整排在此操作之前。"});
      else if(last && positions.get(last.id)>positions.get(node.id)) issues.push({id:node.id,
        message:"与文档顺序不一致，应先完成「"+last.operation_name+"」。"});
      last=node;
    }
    for(const step of workflow){
      const n=step.documentSource;
      const op=metaIndex.get(step.operation.meta_operation_id);
      if(!op || op.status==="disabled" || op.version!==step.operation.version)
        issues.push({id:step.id,message:"此操作已停用或版本已变化，请重新匹配。"});
      else if(!n) issues.push({id:step.id,message:"手动添加的操作，请核对用途及前后关系。"});
      else if(groupByStep.get(n.phase_id)!==step.phaseId) issues.push({id:step.id,message:"此操作原属 "+groupByStep.get(n.phase_id)+"，请核对跨阶段调整。"});
    }
    const pending=draft.clarifications.length;
    const count=missing.length+removed.length;
    const message=[count?count+" 项操作未覆盖":"",issues.length?"请核对卡片顺序和用途":"",
      orderReview() ? ({fail:"步骤顺序有误",unknown:"先后关系依据不足"}[orderReview().verdict]||"") :
        draft.ordering.length?"请核对前序关系":"",pending?"待补 "+pending+" 项实验参数":""].filter(Boolean).join(" · ");
    const stale=latestConditionalInputText!==$("intent-input").value.trim();
    const status={label:stale?"意图已变更，仍展示文档草案":message||"文档草案 · 未执行",tone:"warn"};
    lastAnalysis={matched:true,message:status.label,factors:["来源："+draft.inputOrigin+" "+draft.name+" · "+draft.version,
      "本次范围："+groups.size+" 个阶段",status.label]};
    return {semanticReady:false,physicalReady:false,issues,missing,removed,status};
  }
  function focusField(key){
    const input=Array.from($("clarification-checklist").querySelectorAll("[data-doc-key]")).find(el=>el.dataset.docKey===key);
    if(input){ input.closest("details").open=true; input.focus(); input.scrollIntoView({block:"center"}); }
  }
  function fields(panel){
    const fields=Object.entries(draft.parameters).filter(([,v])=>v.editable);
    const open=panel.querySelector("details")?.open;
    panel.hidden=!fields.length;
    const defaults=fields.some(([,v])=>v.draft_default!=null);
    const status=draft.clarifications.length?"待补 "+draft.clarifications.length+" 项":
      fields.some(([,v])=>v.value==null)?"可选用文档参考值":"已填写，可修改";
    panel.innerHTML=!fields.length?"":`<details class="doc-fields" ${open?"open":""}><summary>本次实验参数 · ${status}</summary>
      ${fields.map(([key,v])=>`<label>${esc(v.phase_id||v.step_id)} · ${esc(v.label)}
        <input ${v.type==="string" ? 'type="text" maxlength="'+esc(v.maxLength||100)+'"' :
          'type="number" step="'+(v.integer?"1":"any")+'" min="'+esc(v.minimum??0)+'" max="'+esc(v.maximum??"")+'"'} data-doc-key="${esc(key)}" value="${esc(pending.get(key)??v.value??"")}"> ${esc(v.unit)} ${esc(v.enum?.join(" / ")||"")}
        ${v.reference>0?`（文档参考：约 ${esc(v.reference)} ${esc(v.unit)}）`:v.draft_default!=null?`<span title="${esc(v.draft_default_note)}">（场景草案：${esc(v.draft_default)} ${esc(v.unit)}）</span>`:""}</label>`).join("")}
      ${defaults?'<button type="button" class="button" data-doc-defaults>一键填入默认值</button>':"<span>请按本次实验要求填写。</span>"}
      <button type="button" class="button primary">应用实验参数</button></details>`;
    for(const input of panel.querySelectorAll("[data-doc-key]")) input.oninput=()=>pending.set(input.dataset.docKey,input.value);
    if(fields.length) panel.querySelector("button.primary").onclick=submit;
    if(defaults) panel.querySelector("[data-doc-defaults]").onclick=()=>{
      let count=0;
      for(const input of panel.querySelectorAll("[data-doc-key]")){
        const value=draft.parameters[input.dataset.docKey].draft_default;
        if(input.value || input.validity.badInput || value==null) continue;
        input.value=String(value);
        pending.set(input.dataset.docKey,input.value);
        count++;
      }
      showToast(count?`已填入 ${count} 项草案默认值，请核对后点击应用实验参数。`:"没有可填入的空白默认项，已填写内容保持不变。");
    };
  }
  function submit(){
    if(latestConditionalInputText!==$("intent-input").value.trim()) return showToast("意图已修改，请先还原文档任务或重新编排。");
    const inputs=[...$("clarification-checklist").querySelectorAll("[data-doc-key]")];
    for(const input of inputs){
      const field=draft.parameters[input.dataset.docKey];
      if(input.type==="text" && input.value.trim() && field.enum && !field.enum.includes(input.value.trim())){
        input.focus(); return showToast(field.label+"请选择 "+field.enum.join(" / "));
      }
      if(!input.reportValidity() || (input.type==="number" && input.value && !(input.valueAsNumber>0))){
        input.focus(); return showToast("实验用量必须是正数。");
      }
    }
    for(const input of inputs){
      const field=draft.parameters[input.dataset.docKey];
      const value=input.type==="text" ? input.value.trim()||null : input.value?input.valueAsNumber:null;
      if(field.value!==value) draft.parametersChanged=true;
      field.value=value;
    }
    pending.clear();
    draft.clarifications=Object.entries(draft.parameters).filter(([,v])=>v.editable && v.value==null && v.reference==null)
      .map(([field,v])=>({field,label:v.label,kind:"parameter"}));
    for(const step of workflow) for(const [key,b] of Object.entries(step.inputBindings||{}))
      if(b.parameter_ref) step.params[key]=draft.parameters[b.parameter_ref].value;
    resetExecutionState();
    renderAll();
    showToast("文档草案已更新，卡片顺序保持不变。");
  }
  function select(id,toCards){
    activePhase=id;
    const list=document.querySelectorAll("[data-doc-phase]");
    for(const el of list) el.classList.toggle("doc-selected",el.dataset.docPhase===id);
    const target=Array.from(list).find(el=>el.dataset.docPhase===id && el.classList.contains(toCards?"doc-group":"doc-node"));
    if(target){
      if(toCards) target.querySelector("details").open=true;
      if(!toCards) $("reasoning-trace").closest("details").open=true;
      target.scrollIntoView({block:"center"});
    }
  }
  function renderTrace(container,decision,v){
    const agents=draft.agents;
    const visual=agents?.visualization;
    const modified=conditionalEditorDirty || draft.parametersChanged;
    decision.textContent=modified?"文档步骤 · 编排已修改":visual&&!visual.output?"文档步骤预览 · 流程图检查未完成":"文档步骤预览";
    if(draft.scenario_id) decision.textContent+=" · 按阶段分组，分支和循环按步骤标注跳转";
    decision.className="trace-decision pending";
    container.innerHTML=graph(draft,new Map(),true);
    for(const el of container.querySelectorAll(".doc-node")) el.onclick=e=>{
      if(!e.target.closest(".doc-jump")) select(el.dataset.docPhase,true);
    };
    for(const el of container.querySelectorAll(".doc-jump")) el.onclick=()=>focusField(el.dataset.key);
  }
  function parameterText(text,fields,interactive){
    function link(key,field,caption,inline=false){
      const cls=inline?"doc-jump doc-inline":"doc-jump";
      const title=field.label+"（点击修改）";
      return interactive
        ? '<button type="button" class="'+cls+'" data-key="'+esc(key)+'" title="'+esc(title)+'" aria-label="'+esc(field.label+'，'+caption)+'">'+esc(caption)+'</button>'
        : '<span class="'+cls+'">'+esc(caption)+'</span>';
    }
    // Link only an unambiguous reference in the owning step, never a vessel capacity.
    if(fields.length===1){
      const [key,f]=fields[0];
      if(f.reference!=null && f.unit){
        const matches=Array.from(text.matchAll(/约\s*(\d+(?:\.\d+)?)\s*([a-zA-Zμµ]+)(?![a-zA-Z/])/g))
          .filter(m=>Number(m[1])===f.reference && m[2].toLowerCase()===f.unit.toLowerCase());
        if(matches.length===1){
          const m=matches[0];
          const caption=f.value==null?m[0]:f.value+" "+f.unit;
          return esc(text.slice(0,m.index))+link(key,f,caption,true)+esc(text.slice(m.index+m[0].length));
        }
      }
    }
    return esc(text)+fields.map(([key,f])=>{
      const missing=f.value==null && f.reference==null;
      const amount=(f.value??("约 "+f.reference))+" "+(f.unit||"");
      const caption=missing?"待填写："+f.label:f.label+"："+amount.trim();
      return link(key,f,caption+(interactive?(missing?"（点击填写）":"（点击修改）"):""));
    }).join("");
  }
  function graph(plan,views=new Map(),interactive=false){
    const sections=new Map(), owners=new Map();
    groupSteps(plan.phases,sections,owners);
    const sequence=[...sections.values()];
    const stepsByNode=new Map(plan.scenario_id?plan.nodes.map(n=>[n.id,n.phase_id]):[]);
    const following=new Map(plan.scenario_id?plan.nodes.map(n=>[n.phase_id,stepsByNode.get(n.routes?.next)]):[]);
    const html=sequence.map((p,i)=>{
      const params=Object.entries(plan.parameters).filter(([,f])=>owners.get(f.phase_id)===p.id && f.editable);
      const warn=params.some(([,f])=>f.value==null && f.reference==null);
      const lines=p.steps.map(step=>{
        const text=views.get(step.id)?.subtitle||step.subtitle||step.label;
        const fields=params.filter(([,f])=>f.phase_id===step.id);
        return '<li>'+(plan.scenario_id?esc(step.id)+"　":"")+parameterText(text,fields,interactive)+'</li>';
      });
      const heading=`<strong>${esc(p.id)}　${esc(p.label)}</strong>`;
      let connector="";
      if(plan.scenario_id && i){
        const previous=sequence[i-1].steps.at(-1);
        connector=following.get(previous.id)===p.steps[0].id
          ? '<div class="doc-arrow" aria-hidden="true">↓</div>' : '<div class="doc-route-break"></div>';
      }
      return connector+`<article class="doc-node ${warn?"doc-attention":""}" ${plan===draft ? `data-doc-phase="${esc(p.id)}"` : ""}>
        ${plan===draft ? `<button type="button" class="doc-locate">${heading}</button>` : heading}
        <ol class="doc-substeps${plan.scenario_id?" doc-numbered":""}">${lines.join("")}</ol>
        </article>`;
    });
    if(plan.scenario_id) return html.join("");
    return html.join('<div class="doc-arrow" aria-hidden="true">↓</div>');
  }
  function cards(v){
    const panel=$("semantic-flow");
    // Method and equipment prerequisites stay in the signed review. Only
    // actual decomposition issues belong beside the editable operation cards.
    const internalChecks=new Set(draft.nodes.filter(n=>n.kind==="guard" &&
      (n.prerequisite || n.control?.type==="preparation")).map(n=>n.id));
    const prerequisites=new Set(draft.nodes.filter(n=>internalChecks.has(n.id)).map(n=>n.phase_id));
    const notices=[draft.matching_notice,...(orderReview()?[]:draft.ordering)].filter(Boolean);
    const roles={decomposition:"分解前后一致性校验",capability:"能力检查",ordering:"时序检查",visualization:"流程图检查"};
    for(const [key,agent] of Object.entries(draft.agents||{})){
      if(agent.error) notices.push(roles[key]+"："+agent.error);
      if(!conditionalEditorDirty && !draft.parametersChanged && ["decomposition","ordering"].includes(key))
        for(const finding of agent.output?.findings||[]){
          if(finding.category==="scope") continue;
          if(key==="decomposition" && finding.step_ids?.length &&
             finding.step_ids.every(id=>internalChecks.has(id)) &&
             agent.output.checks?.some(c=>c.verdict==="unknown" &&
               finding.step_ids.every(id=>c.step_ids.includes(id)))) continue;
          notices.push(finding.description);
        }
    }
    if(notices.length){
      const notice=document.createElement("li");
      notice.className="doc-warning";
      const unique=[...new Set(notices)];
      const details=document.createElement("details");
      const title=document.createElement("summary");
      title.textContent="编排审查 · "+unique.length+" 条提示";
      details.append(title);
      for(const text of unique){
        const line=document.createElement("p");
        line.textContent=text;
        details.append(line);
      }
      notice.append(details);
      panel.append(notice);
    }
    const cardsById=new Map(Array.from(panel.querySelectorAll(".flow-card"),el=>[el.dataset.stepId,el]));
    const rank=new Map(draft.nodes.map((n,i)=>[n.id,i]));
    function branch(parent,key,title,css){
      const item=document.createElement("li");
      item.className=css;
      const details=document.createElement("details");
      const head=document.createElement("summary");
      head.textContent=title;
      const list=document.createElement("ol");
      details.open=!collapsed.has(key);
      details.ontoggle=()=>{
        if(details.isConnected) details.open?collapsed.delete(key):collapsed.add(key);
      };
      details.append(head,list);
      item.append(details);
      parent.append(item);
      return {item,head,list};
    }
    const references=new Map(draft.nodes.filter(n=>n.sample_step_id).map(n=>[
      n.phase_id,draft.nodes.find(dest=>dest.step_id===n.sample_step_id && dest.kind==="action")?.phase_id
    ]));
    for(const p of groups.values()){
      const {item:group,head,list}=branch(panel,p.id,p.id+"　"+p.label,"doc-group");
      group.dataset.docPhase=p.id;
      const locate=document.createElement("button");
      locate.className="text-button";
      locate.textContent="定位流程图";
      locate.onclick=e=>{e.preventDefault();select(p.id,false);};
      head.append(locate);
      const steps=workflow.filter(s=>s.phaseId===p.id);
      const branches=new Map();
      const number=id=>id===p.id?id+".01":id;
      function section(id){
        if(!branches.has(id)){
          const part=p.steps.find(s=>s.id===id);
          const title=part?.subtitle||part?.label||"补充操作";
          const node=branch(list,p.id+":"+id,number(id)+"　"+title,"doc-substep");
          node.item.dataset.docStep=number(id);
          node.count=0;
          branches.set(id,node);
        }
        return branches.get(id);
      }
      for(const s of p.steps) section(s.id);
      for(const n of draft.nodes){
        if(groupByStep.get(n.phase_id)!==p.id) continue;
        const list=section(n.phase_id).list;
        const addInfo=(title,text)=>{
          const item=document.createElement("li");
          item.className="flow-meta";
          item.textContent=title+"："+text;
          list.append(item);
        };
        if(n.criteria){
          for(const label of n.criteria) addInfo("判断条件",label);
        }else if(n.control && n.control.type!=="preparation"){
          const {type,text}=n.control;
          const titles={record:"记录要求",constraint:"操作限制",check:"判断条件"};
          addInfo(titles[type]||"流程要求",text);
        }
        if(n.annotation){
          const details=document.createElement("details");
          const summary=document.createElement("summary");
          summary.textContent="注意要点";
          details.append(summary,document.createTextNode(n.annotation));
          const item=document.createElement("li");
          item.className="flow-meta";
          item.append(details);
          list.append(item);
        }
      }
      for(const step of steps){
        const node=section(step.documentStepId);
        const card=cardsById.get(step.id);
        card.dataset.docPhase=p.id;
        card.querySelector(".flow-index").textContent=number(step.documentStepId)+"."+String(++node.count).padStart(2,"0");
        card.onclick=e=>{if(!e.target.closest("button,summary,.flow-main details")) select(p.id,false);};
        if(step.documentSource){
          const n=step.documentSource;
          card.querySelector(".flow-main").insertAdjacentHTML("beforeend",'<details><summary>文档依据 · '+esc(n.step_id)+'</summary>'+esc(n.context)+'</details>');
          for(const key of n.requires.filter(k=>draft.parameters[k].editable)){
            const edit=document.createElement("button");
            edit.className="text-button";
            edit.textContent="填写或修改"+draft.parameters[key].label;
            edit.onclick=()=>focusField(key);
            card.querySelector(".flow-main").append(edit);
          }
        }
        node.list.append(card);
      }
      for(const n of [...v.missing,...v.removed].filter(n=>groupByStep.get(n.phase_id)===p.id)){
        const gap=document.createElement("li");
        gap.className="flow-card doc-gap";
        gap.dataset.docPhase=p.id;
        const description=n.purpose||n.context;
        const label=n.kind==="gap"?"待补能力":"已移除";
        const substep=p.steps.find(s=>s.id===n.phase_id);
        const title=n.kind==="gap"?(n.label.length<4 || n.label==="待识别操作"?substep.label:n.label):n.operation_name;
        gap.innerHTML='<span class="flow-index">!</span><div class="flow-main"><strong>'+esc(title)+
          '</strong><span class="flow-meta">'+esc(description)+'</span></div><span class="doc-gap-label">'+label+'</span>';
        const button=document.createElement("button");
        button.className="text-button";
        if(n.kind==="gap"){
          button.textContent="补充元操作 ↗";
          button.onclick=()=>draft.scenario_id ? $("manual-import-open").click() : window.openDocumentRequirement(draft.name,draft.version,n.requirement_id);
        }else{
          button.textContent="恢复操作";
          button.onclick=()=>restore(n);
        }
        gap.querySelector(".flow-main").append(button);
        const next=steps.find(s=>s.documentStepId===n.phase_id && s.documentSource && rank.get(s.id)>rank.get(n.id));
        const before=next && cardsById.get(next.id);
        if(before) before.before(gap); else section(n.phase_id).list.append(gap);
      }
      for(const [id,node] of branches){
        const dest=references.get(id);
        if(dest && dest!==id && branches.has(dest)){
          const link=document.createElement("button");
          link.className="text-button";
          link.textContent="取样：见 "+number(dest)+"（仅取一次）";
          link.onclick=()=>{
            const target=branches.get(dest).head;
            target.parentElement.open=true;
            target.focus();
            target.scrollIntoView({block:"center"});
          };
          node.list.after(link);
        }else if(!node.list.children.length){
          if(prerequisites.has(id)){
            // Preserve the documented step without an empty disclosure or confirmation prompt.
            node.item.classList.add("flow-meta");
            node.item.textContent=node.head.textContent;
          }else node.item.remove();
        }
      }
    }
  }
  function summary(step){
    if(step.documentSource?.reference_note){
      const field=Object.values(draft.parameters).find(f=>f.node_id===step.id && f.editable);
      return field?.value!=null ? field.label+"："+field.value+field.unit : step.documentSource.reference_note;
    }
    return Object.entries(step.inputBindings||{}).map(([key,b])=>{
      const f=draft.parameters[b.parameter_ref];
      if(draft.scenario_id && (!f?.editable || !b.parameter_ref)) return "";
      if(f) return f.label+"："+(f.value==null?"待填写":f.value+f.unit);
      return formatParameterSummary({[key]:b.value});
    }).filter(Boolean).join(" · ");
  }
  return {signature,beforeApply,apply,project,place,changed,validate,fields,submit,renderTrace,cards,summary,graph,focusField,owns:plan=>plan===draft};
})();
