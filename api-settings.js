'use strict';

(() => {
  const host=document.querySelector('.top-status');
  if(!host)return;
  const open=document.createElement('button');
  open.id='api-config-open';open.type='button';open.className='api-config-button';open.textContent='统一API配置';
  host.append(open);
  const dialog=document.createElement('dialog');dialog.id='api-config-dialog';dialog.setAttribute('aria-labelledby','api-config-title');
  dialog.innerHTML=`<header><div><h2 id="api-config-title">统一API配置</h2><p>编排和参数提取使用默认模型。文档与审查智能体可单独选用已保存的模型。</p></div><form method="dialog"><button class="api-config-button">关闭</button></form></header>
  <label id="api-config-admin-field" hidden>配置管理口令（不是Windows密码或API-Key，由部署者设置）<input id="api-config-admin" type="password" autocomplete="off"></label>
  <button id="api-config-load" class="api-config-button" type="button">读取当前配置</button>
  <label>模型配置<select id="api-config-selection"></select></label>
  <form id="api-config-form">
    <div class="api-config-grid">
      <label>配置编号<input id="api-config-id" pattern="[a-zA-Z0-9_\\-]{1,64}" required maxlength="64" placeholder="例如 kimi_lab"></label>
      <label>连接名称<input id="api-config-name" required maxlength="80"></label>
    </div>
    <details><summary>粘贴JSON快速填入</summary>
      <p>粘贴后点击解析，只填入表单，不自动保存或调用模型。仅在地址不变时保留已有密钥；解析成功后清空此文本框。</p>
      <textarea id="api-config-import" rows="7" maxlength="32000" autocomplete="off" spellcheck="false" aria-label="JSON连接配置" placeholder='{"name":"测试连接","base_url":"https://api.openai.com/v1","api_key":"","model":"填写模型名称","request_style":"openai"}'></textarea>
      <button id="api-config-import-apply" type="button" class="api-config-button">解析并填入</button>
    </details>
    <label>API地址<input id="api-config-url" type="url" required maxlength="500" placeholder="https://服务地址/v1"><small>填写接口根地址，不含 /chat/completions；正式连接使用HTTPS。</small></label>
    <label>API-Key<input id="api-config-key" type="text" autocomplete="off" spellcheck="false" autocapitalize="off" data-lpignore="true" data-1p-ignore="true" maxlength="4096"><small id="api-config-key-state">普通文本输入，不使用密码框；保存或关闭后清空，已存Key不会返回页面。</small></label>
    <div class="api-config-grid">
      <label>请求参数类型<select id="api-config-style"><option value="standard">通用兼容接口</option><option value="deepseek">DeepSeek</option><option value="openai">OpenAI / GPT</option><option value="qwen">千问</option><option value="kimi">Kimi</option><option value="glm">智谱 GLM</option></select></label>
      <label>模型名称<input id="api-config-model" required maxlength="160"></label>
    </div>
    <details><summary>当前模型的高级参数</summary>
      <div class="api-config-grid">
        <label>思考模式<select id="api-config-thinking"><option value="auto">跟随模型</option><option value="enabled">开启</option><option value="disabled">关闭</option></select></label>
        <label>温度（留空跟随模型）<input id="api-config-temperature" type="number" min="0" max="2" step="any"></label>
      </div>
      <small id="api-config-hint"></small>
      <div class="api-config-grid"><label>超时（秒）<input id="api-config-timeout" type="number" min="1" max="180" required value="60"></label>
      <label>输出上限（token）<input id="api-config-tokens" type="number" min="512" max="32768" required value="8192"></label></div>
      <label class="api-config-check"><input id="api-config-json" type="checkbox" checked>接口支持JSON模式</label>
      <p>仅影响当前配置。关闭JSON模式只是不发送该接口选项，不放宽业务输出格式要求。</p>
    </details>
    <p>“测试连接”会向填写的地址发送密钥及一条简短测试请求，可能产生少量费用，不保存配置；保存不会自动调用模型。正在运行的任务保持原连接。</p>
    <div class="api-config-actions"><button type="button" id="api-config-test" class="api-config-button">测试连接</button><button type="submit" id="api-config-save" class="api-config-button">保存并设为默认</button><button type="button" class="api-config-button" id="api-config-keep">仅保存配置</button><button type="button" class="api-config-button" id="api-config-remove">删除备用配置</button></div>
  </form><p id="api-config-status" role="status" aria-live="polite"></p>`;
  document.body.append(dialog);
  const $=id=>dialog.querySelector('#api-config-'+id);
  let current=null,busy=false;
  function message(text){$('status').textContent=text;}
  function lock(value){
    busy=value;
    for(const control of dialog.querySelectorAll('button,select,input,textarea'))control.disabled=value;
    if(!value)syncStyle();
  }
  async function request(path='',method='GET',body){
    const headers={'X-LLM-Config-Request':'1'};
    if($('admin').value)headers['X-LLM-Config-Admin']=$('admin').value;
    if(body)headers['Content-Type']='application/json';
    const response=await fetch('/api/llm-config'+path,{method,headers,body:body?JSON.stringify(body):undefined,cache:'no-store'});
    const data=await response.json().catch(()=>({}));
    if(!response.ok){if(response.status===403)$('admin-field').hidden=false;throw new Error(typeof data.detail==='string'?data.detail:'配置请求未通过。');}
    return data;
  }
  function syncStyle(){
    const style=$('style').value;
    $('thinking').disabled=style==='standard';
    if(style==='standard')$('thinking').value='auto';
    $('temperature').disabled=['openai','kimi'].includes(style)||(style==='deepseek'&&$('thinking').value!=='disabled');
    $('hint').textContent=(style==='openai'?'开启 / 关闭分别发送 reasoning_effort=medium / none。':'')+
      ($('temperature').disabled?'本模式不发送温度。':'')+'部分模型不支持切换思考模式，建议先选“跟随模型”。';
  }
  function choose(){
    const id=$('selection').value;
    const entry=current.entries[id], p=entry?.profile||{};
    $('id').value=id;$('id').readOnly=!!id;
    $('name').value=entry?.name||'';$('url').value=entry?.base_url||'';
    $('model').value=p.model||'';$('key').value='';$('import').value='';
    $('style').value=p.request_style||'standard';
    $('thinking').value=p.thinking||($('style').value==='qwen'?'disabled':'auto');
    $('temperature').value=p.temperature??'';
    $('timeout').value=p.timeout_seconds??60;$('tokens').value=p.max_tokens??8192;
    $('json').checked=p.json_mode??true;
    $('key-state').textContent=entry?.has_key?'留空保留此配置的密钥；更换地址必须重新填写。':'请填写此地址对应的 API-Key。';
    $('remove').hidden=!id||id===current.active_id;
    $('keep').hidden=!current.has_key;
    syncStyle();
  }
  function populate(data,selected){
    current=data;
    const options=Object.entries(data.entries).map(([id,c])=>new Option(
      (id===data.active_id?'默认 · ':'')+id+' · '+c.name+' / '+c.profile.model,id));
    $('selection').replaceChildren(...options,new Option('＋ 新增模型配置',''));
    $('selection').value=selected||data.active_id;
    choose();
  }
  async function load(){
    if(busy)return;lock(true);
    try{
      const data=await request();
      populate(data);$('admin-field').hidden=!data.admin_required;
      message('当前默认：'+data.name+'；'+(data.storage_notice||''));
    }catch(error){current=null;message(error.message);}finally{lock(false);}
  }
  function collect(action){
    if(!current)throw new Error('请先读取当前配置。');
    if(!$('form').reportValidity())throw new Error('请检查必填项和数值范围。');
    const id=$('id').value.trim();
    if(id==='default'||(!$('selection').value&&Object.hasOwn(current.entries,id)))throw new Error('请使用未占用的配置编号，不能为 default。');
    return {profile_id:id,action,name:$('name').value.trim(),base_url:$('url').value.trim(),
      api_key:$('key').value,expected_revision:current.revision,profile:{
        model:$('model').value.trim(),request_style:$('style').value,thinking:$('thinking').value,
        temperature:$('temperature').disabled||!$('temperature').value?null:Number($('temperature').value),
        timeout_seconds:Number($('timeout').value),max_tokens:Number($('tokens').value),json_mode:$('json').checked}};
  }
  async function apply(action){
    if(busy)return;
    const test=action==='test';
    try{
      if(action==='remove'&&!confirm('删除备用配置 '+$('selection').value+' 及其保存的密钥？'))return;
      const body=collect(test?'save':action);
      lock(true);message(test?'正在测试当前模型，不会保存…':'正在更新服务端配置…');
      const result=await request(test?'/test':'',test?'POST':'PUT',body);
      if(test)message(result.message);
      else{
        populate(result,action==='remove'?null:body.profile_id);
        message((action==='activate'?'已全局生效：':action==='remove'?'已删除备用配置。当前默认：':'已保存。当前默认：')+
          result.name+' / '+result.default_model+'。正在运行的任务不变。密钥保存在服务端普通文件，请勿分享。');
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
      const allowed=['name','base_url','api_key','model','default_model','request_style','timeout_seconds','max_tokens','json_mode','thinking','temperature'];
      if(!data||Array.isArray(data)||typeof data!=='object'||Object.keys(data).some(k=>!allowed.includes(k)))throw new Error('仅支持name、base_url、api_key、model/default_model、request_style、timeout_seconds、max_tokens、json_mode、thinking和temperature字段。');
      if(!Object.keys(data).length)throw new Error('JSON不能是空对象。');
      for(const [key,max] of [['name',80],['base_url',500],['api_key',4096],['model',160],['default_model',160]]){
        if(Object.hasOwn(data,key)&&(typeof data[key]!=='string'||data[key].length>max||(key!=='api_key'&&!data[key].trim())))throw new Error('连接名称、地址、Key或模型字段格式不正确。');
      }
      if(data.model&&data.default_model&&data.model!==data.default_model)throw new Error('model与default_model不一致，请只保留一个或填写相同值。');
      if(Object.hasOwn(data,'api_key')&&data.api_key.trim()&&!/^[\x21-\x7e]+$/.test(data.api_key.trim()))throw new Error('API-Key不能包含空白、中文或控制字符。');
      if(data.base_url){let url;try{url=new URL(data.base_url);}catch{throw new Error('API地址格式不正确。');}
        if(!['https:','http:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)throw new Error('API地址须为HTTP(S)地址，不含账号或查询参数。');
        if(url.pathname.replace(/\/+$/,'').endsWith('/chat/completions'))throw new Error('API地址请去掉末尾/chat/completions。');}
      if(Object.hasOwn(data,'request_style')&&![...$('style').options].some(o=>o.value===data.request_style))throw new Error('不支持此请求参数类型。');
      for(const [key,min,max] of [['timeout_seconds',1,180],['max_tokens',512,32768]])if(Object.hasOwn(data,key)&&(!Number.isInteger(data[key])||data[key]<min||data[key]>max))throw new Error('超时或输出上限超出允许范围。');
      if(Object.hasOwn(data,'json_mode')&&typeof data.json_mode!=='boolean')throw new Error('json_mode必须为true或false。');
      if(Object.hasOwn(data,'thinking')&&!['auto','enabled','disabled'].includes(data.thinking))throw new Error('思考模式应为auto、enabled或disabled。');
      if(data.temperature!==undefined&&data.temperature!==null&&(!Number.isFinite(data.temperature)||data.temperature<0||data.temperature>2))throw new Error('温度应为0到2的数字或null。');
      if(data.base_url&&data.base_url!==$('url').value)$('key').value='';
      for(const [key,id] of [['name','name'],['base_url','url'],['timeout_seconds','timeout'],['max_tokens','tokens']])if(Object.hasOwn(data,key))$(id).value=data[key];
      if(data.model||data.default_model)$('model').value=data.model||data.default_model;
      if(data.api_key?.trim())$('key').value=data.api_key.trim();
      if(data.request_style)$('style').value=data.request_style;
      else if(data.base_url){const host=new URL(data.base_url).hostname;
        $('style').value=host==='api.openai.com'?'openai':host.endsWith('.aliyuncs.com')?'qwen':host==='api.deepseek.com'?'deepseek':host==='open.bigmodel.cn'?'glm':['api.moonshot.cn','api.moonshot.ai'].includes(host)?'kimi':'standard';}
      if(data.base_url||data.request_style||data.thinking)$('thinking').value=data.thinking||'auto';
      if(Object.hasOwn(data,'temperature'))$('temperature').value=data.temperature??'';
      syncStyle();
      if(Object.hasOwn(data,'json_mode'))$('json').checked=data.json_mode;
      $('import').value='';message('JSON已填入表单，请检查后测试或保存；尚未更改服务端配置。');
    }catch(error){message(error.message);}
  }
  open.addEventListener('click',()=>{dialog.showModal();load();});
  $('load').addEventListener('click',load);
  $('selection').addEventListener('change',()=>{if(current){choose();message('当前默认：'+current.name+'。选中配置不会切换默认模型。');}});
  $('style').addEventListener('change',syncStyle);
  $('thinking').addEventListener('change',syncStyle);
  $('url').addEventListener('input',()=>{$('key').value='';});
  $('keep').addEventListener('click',()=>apply('save'));
  $('remove').addEventListener('click',()=>apply('remove'));
  $('test').addEventListener('click',()=>apply('test'));
  $('import-apply').addEventListener('click',importSettings);
  $('form').addEventListener('submit',event=>{event.preventDefault();apply("activate");});
  dialog.addEventListener('close',()=>{$('key').value='';$('admin').value='';$('import').value='';$('model').value='';});
})();
