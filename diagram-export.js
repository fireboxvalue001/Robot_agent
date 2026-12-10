'use strict';

globalThis.WorkflowDiagramExport = (() => {
  const namespace = 'http://www.w3.org/2000/svg';
  const properties = ['fill','fill-opacity','fill-rule','stroke','stroke-width','stroke-opacity',
    'stroke-dasharray','stroke-dashoffset','stroke-linecap','stroke-linejoin','opacity',
    'font-family','font-size','font-weight','font-style','letter-spacing','word-spacing',
    'text-anchor','dominant-baseline','text-decoration','paint-order','marker-start','marker-mid','marker-end'];

  function dimensions(width, height, scale = 2) {
    if (![width,height,scale].every(Number.isFinite) || width <= 0 || height <= 0 || scale < 1 || scale > 3) {
      throw new Error('流程图尺寸或导出倍率无效。');
    }
    const applied = Math.min(scale, 16384 / width, 16384 / height, Math.sqrt(48000000 / (width * height)));
    if (applied < 1) throw new Error('流程图过长，无法清晰导出单张PNG，请使用SVG保存完整图。');
    return {width:Math.ceil(width * applied),height:Math.ceil(height * applied)};
  }

  function filename(title, format) {
    const name = String(title || '实验流程图').replace(/[<>:"/\\|?*\x00-\x1f]/g,'_')
      .replace(/[. ]+$/g,'').trim().slice(0,100) || '实验流程图';
    return name + '.' + format;
  }

  function snapshot(svg) {
    if (svg?.namespaceURI !== namespace || svg.localName !== 'svg' || !svg.isConnected) {
      throw new Error('当前没有可导出的流程图，请先生成流程。');
    }
    const box = svg.viewBox.baseVal;
    const width = box.width, height = box.height;
    if (![width,height].every(Number.isFinite) || width <= 0 || height <= 0) throw new Error('流程图缺少完整尺寸。');
    const copy = svg.cloneNode(true);
    const originals = [svg,...svg.querySelectorAll('*')], clones = [copy,...copy.querySelectorAll('*')];
    originals.forEach((node,index) => {
      const target = clones[index], style = getComputedStyle(node);
      target.removeAttribute('style');
      for (const property of properties) {
        // Browsers resolve marker URLs against the page; exported images need local IDs.
        const value = style.getPropertyValue(property).replace(/url\(["']?[^)"']*#([^)"']+)["']?\)/g,'url(#$1)');
        if (value) target.style.setProperty(property,/url\((?!#)/.test(value)?'none':value);
      }
      for (const attribute of [...target.attributes]) {
        if (/^on/i.test(attribute.name) || ['tabindex','href','xlink:href'].includes(attribute.name)) target.removeAttribute(attribute.name);
      }
    });
    for (const node of copy.querySelectorAll('script,foreignObject,image,animate,animateMotion,animateTransform,set')) node.remove();
    copy.setAttribute('xmlns',namespace);
    copy.setAttribute('width',width);
    copy.setAttribute('height',height);
    copy.style.cssText += `;width:${width}px;height:${height}px;min-width:0;max-width:none;`;
    let background = '#101827';
    for (let node = svg.parentElement; node; node = node.parentElement) {
      const color = getComputedStyle(node).backgroundColor;
      if (color && color !== 'transparent' && color !== 'rgba(0, 0, 0, 0)') { background = color; break; }
    }
    const rect = document.createElementNS(namespace,'rect');
    for (const [key,value] of Object.entries({x:box.x,y:box.y,width,height,fill:background})) rect.setAttribute(key,value);
    copy.insertBefore(rect,copy.firstChild);
    return {width,height,xml:new XMLSerializer().serializeToString(copy)};
  }

  async function create(svg, {format = 'png', scale = 2} = {}) {
    if (!['png','svg'].includes(format)) throw new Error('仅支持PNG或SVG格式。');
    if (document.fonts?.ready) await document.fonts.ready;
    const source = snapshot(svg);
    const vector = new Blob([source.xml],{type:'image/svg+xml;charset=utf-8'});
    if (format === 'svg') return {blob:vector,width:source.width,height:source.height,format};
    const size = dimensions(source.width,source.height,scale);
    const url = URL.createObjectURL(vector);
    try {
      const image = new Image();
      await new Promise((resolve,reject) => { image.onload=resolve;image.onerror=()=>reject(new Error('流程图转为图片失败，请尝试导出SVG。'));image.src=url; });
      const canvas = document.createElement('canvas');
      canvas.width=size.width;canvas.height=size.height;
      const context = canvas.getContext('2d');
      if (!context) throw new Error('浏览器无法创建图片画布，请导出SVG。');
      context.drawImage(image,0,0,size.width,size.height);
      const blob = await new Promise((resolve,reject) => canvas.toBlob(value=>value?resolve(value):reject(new Error('图片过大或编码失败，请导出SVG。')),'image/png'));
      return {blob,...size,format};
    } finally { URL.revokeObjectURL(url); }
  }

  async function download(svg, options = {}) {
    const result = await create(svg,options);
    const url = URL.createObjectURL(result.blob), link = document.createElement('a');
    try {
      link.href=url;link.download=filename(options.title || svg.getAttribute('aria-label'),result.format);
      document.body.append(link);link.click();
    } finally { link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000); }
    return result;
  }

  return Object.freeze({create,download,dimensions,filename});
})();

(() => {
  if (typeof document === 'undefined' || !document.body) return;
  const selector = '#reasoning-trace .extraction-chart,#reasoning-trace .cot-diagram';
  function attach(root) {
    const charts = [...(root.matches?.(selector)?[root]:[]),...root.querySelectorAll(selector)];
    for (const chart of charts) {
      if (!chart.querySelector('svg') || chart.querySelector(':scope > .diagram-export-tools')) continue;
      const toolbar = document.createElement('div');
      toolbar.className='diagram-export-tools';
      toolbar.innerHTML='<button type="button" class="button compact" data-diagram-export="png">导出PNG</button><button type="button" class="button compact" data-diagram-export="svg">导出SVG</button><span role="status" aria-live="polite"></span>';
      toolbar.addEventListener('pointerdown',event=>event.stopPropagation());
      chart.prepend(toolbar);
    }
  }
  attach(document);
  new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) if (node.nodeType===1) {
      attach(node);
      const chart=node.closest(selector);if(chart)attach(chart);
    }
  }).observe(document.body,{childList:true,subtree:true});
  document.addEventListener('click',async event => {
    const button=event.target.closest?.('[data-diagram-export]');
    if (!button || button.disabled) return;
    const toolbar=button.closest('.diagram-export-tools'),chart=toolbar?.parentElement;
    if (!chart?.matches(selector)) return;
    const status=toolbar.querySelector('[role="status"]');
    const buttons=[...toolbar.querySelectorAll('button')];
    buttons.forEach(item=>item.disabled=true);status.textContent='正在导出完整流程图…';
    try {
      const svg=chart.querySelector('svg');
      const origin=chart.closest('section')?.querySelector('h3')?.textContent || '';
      const result=await WorkflowDiagramExport.download(svg,{format:button.dataset.diagramExport,
        title:[origin,svg?.getAttribute('aria-label')||'流程图'].filter(Boolean).join('-')});
      status.textContent=`已导出${result.format.toUpperCase()}（${result.width}×${result.height}）`;
    } catch(error) { status.textContent='导出失败：'+error.message; }
    finally { buttons.forEach(item=>item.disabled=false); }
  });
})();
