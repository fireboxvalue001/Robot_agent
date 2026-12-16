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
      <p>支持 Word、PDF、TXT、Markdown。扫描件需配置 OCR。每次保存为新版本，选择模型会向已配置的服务发送相关操作段落。</p>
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
    status.textContent=list.length?"选择版本查看归档草案":"没有已生成的文档";
    for(const version of list){
      const row=add(result,"div","");
      add(row,"button",version,async()=>{
        await show(await request("file?"+new URLSearchParams({name,version,kind:"json"})));
      });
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
    }
  }

  async function show(flow) {
    result.replaceChildren();
    const {name,version}=flow;
    const query="?"+new URLSearchParams({name,version});
    status.textContent=name+" · "+version+" · "+(flow.model_checks.length?"模型辅助匹配":"本地规则整理")+"，未授权执行";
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
    if(flow.questions.length){
      const questions=add(result,"details","");
      add(questions,"summary","需要确认的问题（"+flow.questions.length+"）");
      flow.questions.forEach(row=>add(questions,"p",row.join("：")));
    }
    const actions=add(result,"details","");
    function renderMapping(check){
      actions.replaceChildren();
      const {requirements,catalog}=check.mapping;
      const pending=check.unconfirmed.length;
      const verdict={pass:"已覆盖",unknown:"需核对",fail:"有缺口"}[check.capability.verdict];
      add(actions,"summary","单步操作与观察需求 · "+verdict+" · "+pending+" 项待处理");
      const todo=add(actions,"details","");
      todo.open=pending>0;
      add(todo,"summary","待处理（"+pending+"）").className="pending-operations";
      const done=add(actions,"details","");
      add(done,"summary","已匹配（"+requirements.filter(a=>a.operation_ids.length).length+"）").className="matched-operations";
      async function refresh(message) {
        await review(order);
        status.textContent=message+"，已按最新能力库重新匹配。原文档不变，未授权执行。";
      }
      for(const a of requirements){
        if (["非操作内容","流程控制","数据记录"].includes(a.kind)) continue;
        const item=add(a.operation_ids.length?done:todo,"details","");
        const matched=a.operation_ids.map(id=>catalog[id]).join(" → ");
        add(item,"summary",a.step_id+" · "+(a.display_verb||a.verb)+" · "+(matched||a.status));
        add(item,"p",a.display_text||a.context);
        if(a.purpose) add(item,"p","用途："+a.purpose);
        if(a.feedback) add(item,"p",(a.feedback.provider==="vision"?"视觉观察":"状态反馈")+"："+a.feedback.required_evidence+"，无法判断时复核。");
        if(matched){
          add(item,"p",a.status+"："+matched+"（"+({rule:"规则匹配",model:"模型建议",document_model:"文档模型建议",approved:"已审批登记",confirmed:"人工确认复用"}[a.decision])+"）");
          continue;
        }
        add(item,"p",a.reason+"。此项尚未覆盖，不影响查看后续步骤。");
        if(a.candidates.length){
          const list=add(item,"select","");
          for(const id of a.candidates) list.add(new Option(catalog[id],id));
          add(item,"button","确认复用",async()=>{
            if(!confirm("确认「"+catalog[list.value]+"」能够满足该步骤的操作和反馈要求？仅用于当前版本。")) return;
            await request("reuse"+query,{action:a.id,operation_id:list.value,approve:true});
            await refresh("复用已确认");
          });
        }
        const box=add(item,"details","");
        add(box,"summary","申请补充单步接口");
        const device=add(box,"select","");
        for(const [id,title] of Object.entries(devices)) device.add(new Option(title,id));
        device.value="generic";
        const fields=[["单步操作名称","title"],["输入对象","inputs"],["完成后返回的结果","outcome"]].map(([t,key])=>{
          const field=add(box,"input","");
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
      add(view,"p",(profile?"模型辅助":"本地校验")+" · 匹配到 "+check.capability.total_calls+" 次元操作，"+check.unconfirmed.length+" 项待处理。仅供审查，不执行设备。");
      add(view,"p","顺序调整仅供本次检查，能力匹配详情见上方。");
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
    renderMapping(await request("review"+query,order));
  }
})();
