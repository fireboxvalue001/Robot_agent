"use strict";
(() => {
  const dialog = document.createElement("dialog");
  dialog.id = "workflow-docs";
  dialog.innerHTML = `
    <header><strong>实验流程文档</strong><button type="button">关闭</button></header>
    <form>
      <label>流程名称<input required name="name" maxlength="64" placeholder="输入实验或作业流程名称"></label>
      <label>实验资料<input type="file" multiple name="documents" accept=".docx,.doc,.pdf,.txt,.md" required></label>
      <label>补充说明<textarea name="note" maxlength="3000" rows="2"></textarea></label>
      <label>流程整理、前后依赖与元操作匹配<select name="profile"><option value="">本地整理 · 不调用模型</option></select></label>
      <label><input type="checkbox" name="online" value="true"> 联网查找专业资料（标准、仪器说明书、专业网站等）</label>
      <div class="research-options" hidden>
        <label>检索关键词<input name="keyword" maxlength="100" placeholder="留空按实验主题自动检索，也可以指定关键词"></label>
        <p>向 <span class="provider"></span> 发送指定关键词，留空时使用实验名称和相关仪器、方法术语。搜索服务不接收原文。选用模型后，会根据网页标题和摘要筛选资料。</p>
      </div>
      <label hidden>管理员令牌<input type="password" autocomplete="off"></label>
      <p>支持 Word、PDF、TXT、Markdown。扫描件需配置 OCR。每次生成保存为新版本。选择模型后，生成及应用时会向该服务发送步骤原文、条件和候选操作，应用时另做四项智能审查。</p>
      <button type="submit">生成流程草案</button> <button type="button" class="history">查看此实验的历史版本</button>
    </form>
    <p role="status"></p><section></section>`;
  document.body.append(dialog);
  const form = dialog.querySelector("form"), token = form.querySelector('[type=password]');
  const status = dialog.querySelector('[role=status]'), result = dialog.querySelector("section");
  const api = "/api/workflow-documents/";
  let devices = {}, busy = false;
  function add(parent, tag, text, fn) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (fn) node.onclick = () => run(fn);
    parent.append(node);
    return node;
  }
  async function run(fn) {
    if (busy) return;
    busy = true;
    dialog.setAttribute("aria-busy","true");
    try { await fn(); }
    catch (error) { status.textContent = error.message; }
    finally { busy = false; dialog.removeAttribute("aria-busy"); }
  }
  async function request(path, body, blob=false, method=body?"POST":"GET") {
    const headers = {"X-Manual-Import":"1"};
    if (token.value) headers.Authorization = "Bearer " + token.value;
    if (body && !(body instanceof FormData)) {
      headers["Content-Type"]="application/json";
      body=JSON.stringify(body);
    }
    const r = await fetch(api+path,{method,headers,body,cache:"no-store"});
    if (!r.ok) {
      const detail = (await r.json().catch(()=>({}))).detail;
      throw Error(typeof detail==="string"?detail:"请检查文档、实验名称和服务状态");
    }
    return blob ? r.blob() : r.json();
  }
  async function settings() {
    const opts = await request("options");
    devices = opts.devices;
    form.querySelector(".provider").textContent=opts.search_provider || "网页搜索服务";
    const select = form.elements.profile;
    select.length=1;
    for (const key of opts.profiles) select.add(new Option("模型辅助 · "+key,key));
    status.textContent = "可上传 1 至 8 份资料，每份不超过 10 MB。";
  }
  document.getElementById("workflow-docs-open").onclick = () => {
    dialog.showModal();
    run(async()=>{
      const access = await fetch("/api/v1/manual-capabilities/access").then(r=>r.json());
      token.parentElement.hidden=access.mode!=="token";
      if (access.mode==="token" && !token.value) {
        status.textContent="请填写管理员令牌，离开输入框后加载配置。";
        return;
      }
      await settings();
    });
  };
  token.onchange=()=>run(settings);
  dialog.querySelector("header button").onclick=()=>dialog.close();
  dialog.onclose=()=>{ token.value=""; };
  form.elements.online.onchange=()=>{
    dialog.querySelector(".research-options").hidden=!form.elements.online.checked;
  };
  form.onsubmit=e=>{
    e.preventDefault();
    run(async()=>{
      result.replaceChildren();
      status.textContent="正在读取资料并核对操作，请稍候…";
      await show(await request("generate",new FormData(form)));
    });
  };
  dialog.querySelector(".history").onclick=()=>run(()=>historyList(form.elements.name.value));
  async function historyList(name) {
    result.replaceChildren();
    const list = await request("versions?"+new URLSearchParams({name}));
    const removed = await request("removed?"+new URLSearchParams({name}));
    function purge(row,version,archived){
      const button=add(row,"button","永久删除",async()=>{
        const confirmation=prompt("永久删除「"+name+"」"+version+" 的上传副本、生成的 Word 和 JSON？不可恢复。输入版本号 "+version+" 确认：");
        if(confirmation===null) return;
        if(confirmation!==version) throw Error("版本号不一致，未删除。");
        await request("version/permanent?"+new URLSearchParams({name,version}),{removed:archived,confirmation},false,"DELETE");
        const panel=document.getElementById("doc-reference");
        if(panel?.dataset.versionKey===JSON.stringify([name,version])) panel.remove();
        await historyList(name);
        status.textContent=version+" 已永久删除。";
      });
      button.className="remove-version";
      button.setAttribute("aria-label","永久删除 "+version);
    }
    status.textContent=list.length?"点击版本号沿用原步骤重新匹配；重新解析会读取原始附件并保存为新版本。":"没有已生成的文档";
    for(const version of list){
      const row=add(result,"div","");
      add(row,"button",version,async()=>{
        await show(await request("file?"+new URLSearchParams({name,version,kind:"json"})));
      });
      add(row,"button","重新解析并匹配",async()=>{
        const {profile,online,keyword}=form.elements;
        const options={profile:profile.value,online:online.checked,keyword:keyword.value};
        if(!confirm("重新解析「"+name+"」"+version+" 的原始附件和当时的补充说明？将生成新版本，原版本不变。\n"+
          (options.profile?"使用所选模型："+options.profile:"本地整理")+(options.online?"，联网检索。":"，不联网检索。"))) return;
        status.textContent="正在重新解析 "+version+" 的原始资料并匹配元操作…";
        const {flow,check}=await request("reparse?"+new URLSearchParams({name,version}),options);
        await show(flow,null,check);
      }).setAttribute("aria-label","重新解析并匹配 "+version);
      const remove=add(row,"button","移除",async()=>{
        if(!confirm("移除「"+name+"」的 "+version+"？该版本的上传副本和生成文件将移入已移除目录，不影响原件和其他版本。")) return;
        await request("version?"+new URLSearchParams({name,version}),null,false,"DELETE");
        const panel=document.getElementById("doc-reference");
        if(panel?.dataset.versionKey===JSON.stringify([name,version])) panel.remove();
        await historyList(name);
        status.textContent=version+" 已移除，剩余 "+(list.length-1)+" 个版本。";
      });
      remove.className="remove-version";
      remove.setAttribute("aria-label","移除 "+version);
      purge(row,version,false);
    }
    if(removed.length) add(result,"h3","已移除");
    for(const version of removed){
      const row=add(result,"div",version+"　");
      purge(row,version,true);
    }
  }

  window.openDocumentRequirement=(name,version,id)=>{
    if(busy) return;
    form.elements.name.value=name;
    dialog.showModal();
    run(async()=>{
      await settings();
      await show(await request("file?"+new URLSearchParams({name,version,kind:"json"})),id);
    });
  };
  async function show(flow,focusId,initialCheck) {
    result.replaceChildren();
    const {name,version}=flow;
    const query="?"+new URLSearchParams({name,version});
    add(result,"button","应用到实验流程编排",async()=>{
      const snapshot=DocumentDraft.beforeApply();
      if(!snapshot) return;
      const profile=form.elements.profile.value;
      status.textContent=profile?"正在匹配元操作并进行四项智能审查…":"正在按文档顺序匹配元操作…";
      const plan=await request("compose"+query,{order,profile});
      if(!dialog.open) return;
      await reloadManualCatalog();
      if(!dialog.open) return;
      DocumentDraft.apply(plan,snapshot);
      document.getElementById("doc-reference")?.remove();
      dialog.close();
      document.getElementById("intent-input").scrollIntoView({block:"center"});
    }).id="apply-document-plan";
    status.textContent=name+" · "+version+" · "+(flow.model_checks.length?"模型辅助整理文档":"本地规则整理文档")+"，未授权执行";
    if(flow.reparsed_from) status.textContent+=" · 由 "+flow.reparsed_from+" 重新解析生成";
    const short=id=>id?.slice(0,10)||"未记录";
    const versions=add(result,"p","");
    for(const kind of ["docx","json"]) add(result,"button",kind==="docx"?"下载 Word":"下载 JSON",async()=>{
      const link=document.createElement("a");
      link.href=URL.createObjectURL(await request("file"+query+"&kind="+kind,null,true));
      link.download=name+"流程说明-"+version+"."+kind;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),5000);
    });
    if(flow.research){
      const report=flow.research;
      const box=add(result,"details","");
      const failed=report.attempts.filter(a=>a.status==="检索失败").length;
      add(box,"summary","联网资料（"+report.results.length+"）"+(failed?" · "+failed+" 次检索失败":"")+" · 仅供参考");
      add(box,"p",report.selection);
      for(const a of report.attempts) add(box,"p",a.provider+" · "+a.query+"："+a.status);
      for(const item of report.results){
        const line=add(box,"p",item.suggested?"模型推荐：":"");
        if(!/^https?:\/\//i.test(item.url)) continue;
        const link=add(line,"a",item.title+" · "+(item.domain||item.provider));
        link.href=item.url;
        link.target="_blank";
        link.rel="noopener noreferrer";
        link.style.color="#9bd7ff";
        if(item.snippet) add(box,"p",item.snippet);
      }
    }
    const renderStep=(node,p)=>{
      if(p.requires.length) add(node,"p","开始前完成："+p.requires.join("、"));
      if(p.inputs?.length) add(node,"p","输入："+p.inputs.join("、"));
      p.instructions.forEach(s=>(s.display_lines||[s.text]).forEach(line=>add(node,"p",line)));
      if(p.conditions?.length) add(node,"p","关键条件："+p.conditions.join("；"));
      if(p.output) add(node,"p","预期产出："+p.output);
      p.notes?.forEach(t=>add(node,"p",t));
    };
    const actions=add(result,"section","");
    const technical=add(result,"details","");
    actions.className="operation-review";
    function renderMapping(check){
      actions.replaceChildren();
      versions.textContent="生成时：解析规则 "+short(flow.parsing_version)+" · 匹配规则 "+short(flow.matching_version)+
        "　|　本次匹配规则 "+short(check.mapping.matching_version);
      const {requirements,catalog}=check.mapping;
      technical.replaceChildren();
      const records=check.internal_reviews||[];
      technical.hidden=!records.length&&!flow.questions.length;
      add(technical,"summary","技术记录 · 方法与原文依据");
      for(const r of records){
        add(technical,"p",r.step_id+" · "+r.reason);
        add(technical,"p","原文："+r.context);
      }
      flow.questions.forEach(row=>add(technical,"p",row.join("：")));
      const entries=requirements.filter(a=>a.operation_ids.length||a.status==="能力缺失");
      const pending=entries.filter(a=>!a.operation_ids.length).length;
      const verdict={pass:"已覆盖",unknown:"仅供草案预览",fail:"有能力缺口"}[check.capability.verdict];
      const heading=add(actions,"div","");
      heading.className="operation-heading";
      add(heading,"strong","元操作匹配与补充");
      add(heading,"span",verdict).className=pending?"pending-operations":"matched-operations";
      const filters=add(actions,"div","");
      filters.className="operation-filters";
      const tabs=["待处理","已匹配"];
      if(check.integrity?.length) tabs.push("原文核对");
      const lists=tabs.map((name,i)=>{
        const count=i===2?check.integrity.length:i?entries.length-pending:pending;
        const button=add(filters,"button",name+"（"+count+"）");
        const list=add(actions,"div","");
        list.className="operation-list";
        button.onclick=()=>showList(i);
        if(i===2){
          for(const finding of check.integrity) add(list,"p",finding.step_id+" · "+finding.message);
        }else if(!count) add(list,"p",i?"暂无已匹配的元操作。":"没有待处理的元操作。");
        else {
          const head=add(list,"div","");
          head.className="operation-row operation-columns";
          for(const title of ["步骤","操作或观察内容",i?"对应元操作":"匹配状态","处理"]) add(head,"span",title);
        }
        return {button,list};
      });
      function showList(index){
        lists.forEach(({button,list},i)=>{
          button.setAttribute("aria-pressed",String(i===index));
          list.hidden=i!==index;
        });
      }
      showList(pending?0:1);
      async function refresh(message) {
        await review(order);
        status.textContent=message+"，已按最新能力库重新匹配。原文档不变，未授权执行。";
      }
      for(const a of entries){
        const index=a.operation_ids.length?1:0;
        const list=lists[index].list;
        const matched=a.operation_ids.map(id=>catalog[id]).join(" → ");
        const row=add(list,"div","");
        row.className="operation-row";
        add(row,"span",a.step_id);
        add(row,"strong",a.operation_summary||a.display_text||a.context);
        add(row,"span",matched||a.status).className=matched?"matched-operations":a.candidates.length?"candidate-operation":"pending-operations";
        const label=matched?"查看依据":a.sequence?"核对原文":"补充元操作";
        const toggle=add(row,"button",label);
        const item=add(list,"div","");
        item.className="operation-editor";
        function expand(open){
          item.hidden=!open;
          toggle.setAttribute("aria-expanded",String(open));
          toggle.textContent=open?"收起":label;
          row.classList.toggle("is-active",open);
        }
        expand(false);
        toggle.onclick=()=>{
          const previous=list.querySelector('button[aria-expanded="true"]');
          if(previous && previous!==toggle) previous.click();
          expand(item.hidden);
        };
        if(focusId===a.id){
          showList(index);
          toggle.click();
          focusId=null;
          requestAnimationFrame(()=>{toggle.focus({preventScroll:true});row.scrollIntoView({block:"center"});});
        }
        add(item,"p","文档原文："+a.context);
        if(a.evidence) add(item,"p","关联依据："+a.evidence);
        if(a.purpose) add(item,"p","用途："+a.purpose);
        if(a.feedback) add(item,"p",(a.feedback.provider==="vision"?"视觉观察":"状态反馈")+"："+a.feedback.required_evidence+"，无法判断时复核。");
        if(matched){
          add(item,"p",a.status+"："+matched+"（"+({rule:"规则匹配",model:"模型建议",approved:"已审批登记",confirmed:"人工确认复用"}[a.decision])+"）");
          continue;
        }
        add(item,"p","未匹配原因："+a.reason);
        if(a.method_gap||a.sequence) continue;
        const box=add(item,"div","");
        box.className="operation-form";
        const device=add(add(box,"label","所属设备"),"select","");
        for(const [id,title] of Object.entries(devices)) device.add(new Option(title,id));
        device.value="generic";
        const fields=[["单步操作名称","title"],["输入对象","inputs"],["完成后返回的结果","outcome"]].map(([t,key])=>{
          const field=add(add(box,"label",t),"input","");
          field.placeholder=t;
          field.setAttribute("aria-label",t);
          field.value=a.proposal[key];
          return field;
        });
        add(box,"button","审核并登记到能力库", async()=>{
          const [title,inputs,outcome]=fields.map(f=>f.value.trim());
          if (!title||!inputs||!outcome||!device.value) throw Error("请完整填写接口信息");
          if (!confirm("确认新增单步接口「"+title+"」到 "+devices[device.value]+"？仅登记接口，不会自动执行。")) return;
          await request("approve"+query,{action:a.id,title,inputs,outcome,device:device.value,approve:true});
          await refresh("已登记");
          await reloadManualCatalog();
        });
      }
    }
    const view=add(result,"div","");
    const order=flow.phases.map(p=>p.id);
    async function review(next,profile="") {
      view.replaceChildren();
      const check=await request("review"+query+"&profile="+encodeURIComponent(profile),next);
      renderMapping(check);
      order.splice(0,order.length,...next);
      view.replaceChildren();
      add(view,"h3","文档草案审查 · 不替换当前编排");
      add(view,"p",check.ordering.join("；")||(check.choices.ordering==="unknown"?"前序依据不足，需核对":"已声明的前序关系未发现倒置"));
      add(view,"p",(profile?"模型辅助":"本地校验")+" · 匹配到 "+check.capability.total_calls+" 次元操作，"+check.capability_gaps.length+" 项能力缺失。仅供审查，不执行设备。");
      add(view,"p","点击“应用到实验流程编排”后使用此顺序，不修改已保存文档。");
      check.phases.forEach((p,i)=>{
        const stage=add(view,"article","");
        if (i) add(stage,"button","上移",()=>{
          const next=[...order]; [next[i-1],next[i]]=[next[i],next[i-1]]; return review(next);
        });
        const d=add(stage,"details","");
        add(d,"summary",p.id+"  "+p.title+(check.choices[p.id]==="with_output"?"："+p.output:""));
        renderStep(d,p);
      });
    }
    add(result,"button","载入独立草案并检查时序",()=>review(order));
    if(form.elements.profile.options.length>1) add(result,"button","用所选模型审查草案",()=>{
      const key=form.elements.profile.value;
      if(!key) throw Error("请先选择模型；会发送相关操作片段、标题、前序与产出。");
      return review(order,key);
    });
    add(result,"button","在 C3 对照查看",async()=>{
      const check=await request("review"+query,order);
      document.getElementById("doc-reference")?.remove();
      const panel=add(document.querySelector(".flow-panel"),"details","");
      panel.id="doc-reference";
      panel.dataset.versionKey=JSON.stringify([name,version]);
      panel.open=true;
      panel.className="reasoning-trace-panel";
      document.querySelector(".flow-panel .section-title").after(panel);
      add(panel,"summary",name+" "+version+" · 文档参考顺序，不是执行流程");
      add(panel,"button","移除参考",()=>panel.remove());
      check.ordering.forEach(issue=>add(panel,"p",issue));
      check.phases.forEach(p=>{
        const step=add(panel,"details","");
        add(step,"summary",p.id+" "+p.title);
        renderStep(step,p);
      });
      dialog.close();
      panel.scrollIntoView({block:"start"});
    });
    result.append(view);
    renderMapping(initialCheck || await request("review"+query,order));
  }
})();
