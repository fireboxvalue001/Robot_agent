'use strict';

(() => {
  const host=document.querySelector('.top-status');
  if(!host)return;
  const open=document.createElement('button');
  open.id='api-config-open';open.type='button';open.className='api-config-button';open.textContent='统一API配置';
  host.append(open);
  const dialog=document.createElement('dialog');dialog.id='api-config-dialog';dialog.setAttribute('aria-labelledby','api-config-title');
  dialog.innerHTML=`<header><div><h2 id="api-config-title">统一API配置</h2><p>切换后，AI编排、参数提取、文档识别和两套智能体的新任务统一使用此连接。语音与MQTT配置不变。</p></div><form method="dialog"><button class="api-config-button">关闭</button></form></header>
  <label id="api-config-admin-field" hidden>配置管理口令（不是Windows密码或API-Key，由部署者设置）<input id="api-config-admin" type="password" autocomplete="off"></label>
  <button id="api-config-load" class="api-config-button" type="button">读取当前配置</button>
  <form id="api-config-form">
    <details><summary>粘贴JSON快速填入</summary>
      <p>粘贴后点击解析，只填入表单，不自动保存或调用模型。API-Key空白或未提供时保留已有填写；解析成功后清空此文本框。</p>
      <textarea id="api-config-import" rows="7" maxlength="32000" autocomplete="off" spellcheck="false" aria-label="JSON连接配置" placeholder='{"name":"测试连接","base_url":"https://api.openai.com/v1","api_key":"","model":"填写模型名称","request_style":"openai"}'></textarea>
      <button id="api-config-import-apply" type="button" class="api-config-button">解析并填入</button>
    </details>
    <label>连接名称<input id="api-config-name" required maxlength="80"></label>
    <label>API地址<input id="api-config-url" type="url" required maxlength="500" placeholder="https://服务地址/v1"><small>填写接口根地址，不含 /chat/completions；正式连接使用HTTPS。</small></label>
    <label>API-Key<input id="api-config-key" type="text" autocomplete="off" spellcheck="false" autocapitalize="off" data-lpignore="true" data-1p-ignore="true" maxlength="4096"><small id="api-config-key-state">普通文本输入，不使用密码框；保存或关闭后清空，已存Key不会返回页面。</small></label>
    <label>默认模型<input id="api-config-model" required maxlength="160"><small>用于AI编排、参数提取和文档识别。两套智能体仍可从同一连接的模型列表中分别选择。</small></label>
    <label>请求参数类型<select id="api-config-style"><option value="standard">通用 / DeepSeek</option><option value="openai">OpenAI（不发送temperature）</option><option value="qwen">千问（关闭思考模式）</option></select><small>Key不限制前缀和固定长度。OpenAI使用平台API-Key，不是ChatGPT登录凭据；千问使用与地址地域匹配的百炼API-Key。不同模型支持情况以服务商为准。</small></label>
    <details><summary>高级配置与其他可选模型</summary>
      <label>其他模型（每行“配置编号=模型名称”）<textarea id="api-config-profiles" rows="4" placeholder="alternate=另一个模型名称"></textarea></label>
      <div class="api-config-grid"><label>超时（秒）<input id="api-config-timeout" type="number" min="1" max="180" required value="60"></label>
      <label>输出上限（token）<input id="api-config-tokens" type="number" min="512" max="32768" required value="8192"></label></div>
      <label class="api-config-check"><input id="api-config-json" type="checkbox" checked>接口支持JSON模式</label>
      <p>高级参数应用于本次保存的全部模型。关闭JSON模式只是不发送该接口选项，不放宽业务输出格式要求。</p>
    </details>
    <p>“测试连接”会向填写的地址发送密钥及一条简短测试请求，可能产生少量费用，不保存配置；保存不会自动调用模型。正在运行的任务保持原连接。</p>
    <div class="api-config-actions"><button type="button" id="api-config-test" class="api-config-button">测试连接</button><button type="submit" id="api-config-save" class="api-config-button">保存并全局生效</button></div>
  </form><p id="api-config-status" role="status" aria-live="polite"></p>`;
  document.body.append(dialog);
  const $=id=>dialog.querySelector('#api-config-'+id);
  let current=null,busy=false;
  function message(text){$('status').textContent=text;}
  function lock(value){busy=value;for(const button of dialog.querySelectorAll('button'))button.disabled=value;}
  async function request(path='',method='GET',body){
    const headers={'X-LLM-Config-Request':'1'};
    if($('admin').value)headers['X-LLM-Config-Admin']=$('admin').value;
    if(body)headers['Content-Type']='application/json';
    const response=await fetch('/api/llm-config'+path,{method,headers,body:body?JSON.stringify(body):undefined,cache:'no-store'});
    const data=await response.json().catch(()=>({}));
    if(!response.ok){if(response.status===403)$('admin-field').hidden=false;throw new Error(typeof data.detail==='string'?data.detail:'配置请求未通过。');}
    return data;
  }
  async function load(){
    if(busy)return;lock(true);
    try {
      current=await request();$('name').value=current.name;$('url').value=current.base_url;
      $('model').value=current.default_model;$('key').value='';
      $('profiles').value=Object.entries(current.profiles).filter(([id])=>id!=='default').map(([id,p])=>id+'='+p.model).join('\n');
      const first=Object.values(current.profiles).find(p=>p.model===current.default_model)||Object.values(current.profiles)[0];
      $('timeout').value=first.timeout_seconds;$('tokens').value=first.max_tokens;$('json').checked=first.json_mode;
      $('style').value=first.request_style||'standard';$('admin-field').hidden=!current.admin_required;
      $('key-state').textContent=current.has_key?'服务端已配置密钥；留空保持不变，填写新Key则替换。':'尚未配置密钥，请填写。';
      message('当前连接：'+current.name+'；'+(current.storage_notice||'')+' 当前Key不会返回界面。');
    }catch(error){current=null;message(error.message);}finally{lock(false);}
  }
  function collect(){
    if(!current)throw new Error('请先读取当前配置。');
    if(!$('form').reportValidity())throw new Error('请检查必填项和数值范围。');
    const common={timeout_seconds:Number($('timeout').value),max_tokens:Number($('tokens').value),json_mode:$('json').checked,temperature:0,request_style:$('style').value};
    const profiles={default:{...common,model:$('model').value.trim()}};
    for(const line of $('profiles').value.split('\n').map(s=>s.trim()).filter(Boolean)){
      const match=line.match(/^([A-Za-z0-9_-]{1,64})\s*=\s*(.+)$/);
      if(!match||match[1]==='default'||Object.hasOwn(profiles,match[1]))throw new Error('其他模型须每行填写“唯一配置编号=模型名称”，编号不能为default。');
      profiles[match[1]]={...common,model:match[2].trim()};
    }
    return {name:$('name').value.trim(),base_url:$('url').value.trim(),default_model:profiles.default.model,
      api_key:$('key').value,profiles,expected_revision:current.revision};
  }
  async function apply(test){
    if(busy)return;
    try{
      const body=collect();lock(true);message(test?'正在测试连接，原配置未改变…':'正在保存服务端配置…');
      const result=await request(test?'/test':'',test?'POST':'PUT',body);
      if(test)message(result.message);
      else{
        current=result;$('key').value='';$('key-state').textContent='服务端已配置密钥；留空保持不变。';
        $('import').value='';
        message('已全局生效：'+result.name+'。新任务使用新连接，现有流程、实验记录和正在运行的任务不变。Key仅保存在服务端普通文件，请勿分享该文件。');
        window.dispatchEvent(new CustomEvent('autolab:llm-config-changed',{detail:{revision:result.revision}}));
      }
    }catch(error){message(error.message);}finally{lock(false);}
  }
  function importSettings(){
    if(busy)return;
    try{
      const raw=$('import').value;
      if(raw.length>32000)throw new Error('JSON内容过大。');
      let data;try{data=JSON.parse(raw);}catch{throw new Error('JSON格式有误，请检查引号、逗号和括号。');}
      const allowed=['name','base_url','api_key','model','default_model','request_style','timeout_seconds','max_tokens','json_mode'];
      if(!data||Array.isArray(data)||typeof data!=='object'||Object.keys(data).some(k=>!allowed.includes(k)))throw new Error('仅支持name、base_url、api_key、model/default_model、request_style、timeout_seconds、max_tokens和json_mode字段。');
      if(!Object.keys(data).length)throw new Error('JSON不能是空对象。');
      for(const [key,max] of [['name',80],['base_url',500],['api_key',4096],['model',160],['default_model',160]]){
        if(Object.hasOwn(data,key)&&(typeof data[key]!=='string'||data[key].length>max||(key!=='api_key'&&!data[key].trim())))throw new Error('连接名称、地址、Key或模型字段格式不正确。');
      }
      if(data.model&&data.default_model&&data.model!==data.default_model)throw new Error('model与default_model不一致，请只保留一个或填写相同值。');
      if(Object.hasOwn(data,'api_key')&&data.api_key.trim()&&!/^[\x21-\x7e]+$/.test(data.api_key.trim()))throw new Error('API-Key不能包含空白、中文或控制字符。');
      if(data.base_url){let url;try{url=new URL(data.base_url);}catch{throw new Error('API地址格式不正确。');}
        if(!['https:','http:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)throw new Error('API地址须为HTTP(S)地址，不含账号或查询参数。');
        if(url.pathname.replace(/\/+$/,'').endsWith('/chat/completions'))throw new Error('API地址请去掉末尾/chat/completions。');}
      if(Object.hasOwn(data,'request_style')&&!['standard','openai','qwen'].includes(data.request_style))throw new Error('request_style只能是standard、openai或qwen。');
      for(const [key,min,max] of [['timeout_seconds',1,180],['max_tokens',512,32768]])if(Object.hasOwn(data,key)&&(!Number.isInteger(data[key])||data[key]<min||data[key]>max))throw new Error('超时或输出上限超出允许范围。');
      if(Object.hasOwn(data,'json_mode')&&typeof data.json_mode!=='boolean')throw new Error('json_mode必须为true或false。');
      for(const [key,id] of [['name','name'],['base_url','url'],['timeout_seconds','timeout'],['max_tokens','tokens']])if(Object.hasOwn(data,key))$(id).value=data[key];
      if(data.model||data.default_model)$('model').value=data.model||data.default_model;
      if(data.api_key?.trim())$('key').value=data.api_key.trim();
      if(data.request_style)$('style').value=data.request_style;
      else if(data.base_url){const host=new URL(data.base_url).hostname;
        $('style').value=host==='api.openai.com'?'openai':host.endsWith('.aliyuncs.com')?'qwen':'standard';}
      if(Object.hasOwn(data,'json_mode'))$('json').checked=data.json_mode;
      $('import').value='';message('JSON已填入表单，请检查后测试或保存；尚未更改服务端配置。');
    }catch(error){message(error.message);}
  }
  open.addEventListener('click',()=>{dialog.showModal();load();});
  $('load').addEventListener('click',load);
  $('test').addEventListener('click',()=>apply(true));
  $('import-apply').addEventListener('click',importSettings);
  $('form').addEventListener('submit',event=>{event.preventDefault();apply(false);});
  dialog.addEventListener('close',()=>{$('key').value='';$('admin').value='';$('import').value='';});
})();
