"""Project a saved document onto the editable C2 library, never an execution plan."""
import hmac
import json
import secrets
import math
import re
from collections import defaultdict

from .semantics import projected, destination, classify, visible
from .structure import unique

from ..agent_harness.checks import prompt_context, validate_agent_output
from ..agent_harness.contracts import AGENTS, MAX_DOCUMENT_STEPS
from ..agent_harness.decisions import contracts, materialize, response_schema
from ..agent_harness.document_review import check_document
from ..agent_harness.document_order import conflicts, order_evidence
from ..agent_harness.knowledge import runtime_rules, digest
from ..agent_harness.models import gateway_config, generate
from ..agent_harness.service import SYSTEM
from .matching import active_operations, bath_temperature_text, match_document
from .skills import GUARDED, review
from .wording import clarify_steps, measurement_text, plain, prepares_controls


# Only experimental quantities, never the device's own dosing step or control settings.
FIELDS = {
    'gravimetric_doser.meta.dispense': ('target_mass_g', '目标取样质量', 'g', True),
    'liquid_dispenser.meta.dispense': ('volume_ml', '加液量', 'mL', True),
    'robot.meta.transfer_liquid': ('volume_ml', '移液体积', 'mL', True),
    'filtration_station.meta.collect_volume': ('volume_ml', '收集滤液体积', 'mL', False),
    'water_bath.meta.set_temperature': ('temperature_c', '水浴温度', '℃', False),
    'drying_oven.meta.set_temperature': ('temperature_c', '烘箱温度', '℃', False),
    'uv_spectrophotometer.meta.set_wavelength': ('wavelength_nm', '检测波长', 'nm', False),
    'volumetric_station.meta.fill_to_mark': ('target_volume_ml', '定容体积', 'mL', False),
}
SCOPES = {'scenarios/huajiao.json':'huajiao_madu_detection',
          'scenarios/extraction_lab.json':'leather_fat_extraction',
          'scenarios/extraction_sim.json':'soxhlet_simulation'}
INTERNAL = re.compile(r'轮询|超时|检查间隔|控制配置|内部计量|单次计量|设备步长|每次加液|实测|实际称得')
HIDDEN = re.compile(r'能力调用|项检查|定义已匹配|流程控制节点|待补信息见阶段详情|元操作|待对接|外部模块|<[/!a-z]|https?://|javascript:',re.I)


def concise(text, fallback, limit=110):
    text = plain(text).strip()
    if not text or HIDDEN.search(text) or INTERNAL.search(text):
        return fallback
    return text if len(text)<=limit else text[:limit-1]+'…'


def document_suggestions(fields, nodes, blocks):
    """Match an explicit draft amount to one user input, never to a device setting."""
    owners={node['id']:node for node in nodes}
    for operation,unit,quantity in (
            ('gravimetric_doser.meta.dispense','g',r'目标取样质量|目标取样量'),
            ('liquid_dispenser.meta.dispense','mL',r'加液量|加入量')):
        targets=[f for f in fields.values() if f['unit']==unit and f['editable']
                 and owners[f['node_id']].get('operation_id')==operation]
        if len(targets)!=1:
            continue
        field=targets[0]
        if field['reference'] is not None or field['value'] is not None or field['source']!='user':
            continue
        context=owners[field['node_id']]['context']
        candidates={}
        for source,text in blocks.items():
            if not re.search(quantity,text) or not re.search('参考量|参考值|建议量',text) or len(text)>180:
                continue
            if re.search('禁止|不得|不采用|不使用|作废|替代|错误示例',text):
                continue
            if unit=='mL':
                reagent=re.search(r'(?:首次|本次|与|和|、)([\u4e00-\u9fff]{1,10})加入量',text)
                if reagent:
                    if reagent[1].removeprefix('首次') not in context:
                        continue
                elif '加液量' not in text:
                    continue
            amounts=re.findall(r'(?<![\d.])(\d+(?:\.\d+)?)\s*'+unit+r'(?![a-zA-Z/])',text,re.I)
            if not amounts:
                continue
            if re.search(r'\d\s*[-~～至]\s*\d|±|不超过|至少|不低于|不得',text):
                break
            if len(amounts)!=1 or not re.search(r'约\s*\d+(?:\.\d+)?\s*'+unit+r'(?=[，,。；;、和与仅为或\s]|$)',text,re.I):
                break
            value=float(amounts[0])
            if math.isfinite(value) and value>0:
                candidates[value]=source
        else:
            if len(candidates)==1:
                value,source=next(iter(candidates.items()))
                field.update(reference=value,source='reference',reference_source=source)
                owners[field['node_id']]['reference_note']=reference_note(field)


def reference_note(field):
    amount=str(field['reference']).removesuffix('.0')
    return f"{field['label']}：约 {amount} {field['unit']}（文档参考量）"


def bind_quantity(node, row, operation, fields):
    specification = FIELDS.get(operation['id'])
    # A sample target belongs to the draft, never to the balance's measured output.
    weighing = operation['id']=='robot.meta.read_balance_mass' and row['verb']=='称取'
    if weighing:
        specification = ('target_mass_g', '目标取样质量', 'g', True)
    if not specification or INTERNAL.search(row['context']):
        return
    key,label,unit,user = specification
    preparation=row.get('preparation_input')
    if preparation:
        if not preparation['quantity']:
            return
        label=preparation['label']
    spec = operation['inputs']['properties'].get(key)
    if not spec and not weighing:
        return
    text = (preparation['quantity'] if preparation else row['context']).replace('°C','℃')
    if operation['id']=='water_bath.meta.set_temperature':
        text=bath_temperature_text(text)
    if unit=='mL':
        # Separate independent volume requests without borrowing a neighbouring target.
        chunks=re.split(r'[，,；;](?=\s*(?:再|然后|从中)?(?:准确|精确)?(?:加入|移取|收集|定容|补足至|用[^，。；]{1,10}定容))',text)
        local=[part for part in chunks if row['verb'] in part]
        if len(local)==1:
            text=local[0]
    if operation['id']=='robot.meta.transfer_liquid':
        # A receiving flask's capacity is not the amount transferred.
        text=re.sub(r'\d+(?:\.\d+)?\s*mL\s*(?:的)?(?:容量瓶|锥形瓶|烧杯|试管|烧瓶)', '',text,flags=re.I)
    quantities = re.findall(r'(?<![\d.])(\d+(?:\.\d+)?)\s*'+re.escape(unit)+r'(?![a-zA-Z/])',text,re.I)
    if len(quantities)>1 or re.search(r'范围|至少|不超过|不少于|上限|下限|±|\d\s*[-~～至]\s*\d|[<>≤≥]|负数|-\d',text):
        return
    if unit=='mL' and re.search(r'容量|量程|\d\s*mL\s*(?:的)?(?:锥形瓶|烧杯|试管|容量瓶|移液管|烧瓶)',text,re.I):
        return
    value = None
    reference = None
    if quantities and re.search('约|左右|示例|参考|例如',text):
        reference = float(quantities[0])
        if not math.isfinite(reference) or reference<=0:
            return
    elif quantities:
        value = float(quantities[0])
        if not math.isfinite(value) or (value<=0 and unit!='℃'):
            return
    elif not user or re.search(r'\d\s*(?:[μµu]L|mg|克|升|毫升|L\b|kg)|定容|刻度|至.+液位|直至|至[^。；]*高度|至半高|适量|过量|洗涤|冲洗|润洗',text,re.I):
        return
    if weighing and reference is None:
        return
    field = node['id']+':'+key
    fields[field] = dict(label=label, unit=unit, phase_id=node['phase_id'], step_id=row['step_id'],
                         node_id=node['id'], value=value, reference=reference,
                         editable=user and value is None,
                         source='reference' if reference is not None else 'document' if value is not None else 'user',
                         binding_allowed=False)
    if reference is not None:
        node['reference_note']=reference_note(fields[field])
        if not user or weighing:
            return
    node['requires'].append(field)
    node['arguments'][key] = {'parameter_ref':field}


PURPOSE = re.compile(
    r'(?:配制|制备|准备|清洗|冲洗|漂洗|过滤|稀释|测量|测定|检测|校准|标记|转移|'
    r'(?:做|作为?|用作)(?:空白|阴性|阳性)?对照)')
NEW_PURPOSE = re.compile(r'\s*(?:再|另|然后|随后|并)?(?:使用|用|采用|以)[^，,；;。]{1,48}?'+PURPOSE.pattern)


def clauses(text):
    """Keep modifiers with the action. Never split through parentheses or a guard."""
    start = depth = 0
    if not GUARDED.search(text):
        for i, char in enumerate(text):
            depth=max(0,depth+int(char in '（(')-int(char in '）)'))
            if depth or char not in '，,；;':
                continue
            left=text[start:i].rstrip()
            if destination(left,text[i+1:]) or left.endswith(('前','后','时','直到','其中','例如')):
                continue
            parallel=PURPOSE.search(left) and (NEW_PURPOSE.match(text,i+1) or
                re.match(r'\s*(?:另|再|并)?(?:准备|配制|制备)[^，,；;。]+',text[i+1:]))
            measurement=(re.search(r'制备|配制|准备|收集|移取|取出|加入|取',left) and
                         re.match(r'\s*(?:再|随后|然后|并)?(?:(?:使用|用|采用)[^，,；;。]{1,32}?)?'
                                  r'(?:进行)?(?:检测|测量|测定|称量)\s*(?:[，,；;。]|$)',text[i+1:]))
            if parallel or measurement or (re.match(
                    r'\s*(?:取合适|取适量|称取|加入|移取|用[^，；。]{1,16}进行检测|静置|用磁力搅拌器)',text[i+1:])
                    and re.search('加热|搅拌|取样|加入|制备|对照|移取|称取',left)):
                yield start,left
                start=i+1
    yield start,text[start:]


def describe(text, title):
    text=plain(text).strip(' 。；')
    text=re.sub(r'(\d+(?:\.\d+)?)\s*(ml|g|nm)\b',lambda m:m[1]+' '+('mL' if m[2].lower()=='ml' else m[2]),text,flags=re.I|re.ASCII)
    text=re.sub(r'(\d+(?:\.\d+)?)\s*(mL|g)左右',r'约 \1 \2',text)
    text=re.sub(r'[(（]分析纯[)）]','（符合分析实验纯度要求）',text)
    if GUARDED.search(text):
        return title,text
    sample=re.fullmatch(r'取(?:合适|适量)[（(](.+?)[）)]样品于(.+)中',text)
    if sample:
        return '称取样品',f'称取{sample[1]}样品，放入{sample[2]}中'
    bath=re.fullmatch(r'取样前需(.+?)(?:状态)?[，,]搅拌使其均匀后取样',text)
    if bath:
        return '预热并混匀样品',f'将样品在{bath[1]}，搅拌均匀后取样'
    stir=re.fullmatch(r'用磁力搅拌器搅拌(.+?)[（(]搅拌时保持(.+?)水浴加热[，,](.+?)加塞密封[）)]',text)
    if stir:
        return '水浴搅拌',f'将{stir[3]}加塞密封，在{stir[2]}水浴条件下用磁力搅拌器搅拌{stir[1]}'
    if re.fullmatch(r'静置[（(](?:保证)?样品冷却至室温[）)]',text):
        return '静置冷却','静置至样品冷却到室温'
    if '甲醇' in text and '定容至' in text:
        return '补加甲醇至规定体积',text.replace('定容至','将溶液总体积补至')
    standard=re.fullmatch(r'取([^，,]+标准品)[，,]\s*用([^，,]+?)(?:配制|制备)不同浓度的标准(?:溶)?液',text)
    if standard:
        solvent=re.sub(r'^(.+?)（符合分析实验纯度要求）$',r'符合分析实验纯度要求的\1',standard[2])
        return '配制标准液',f'用{solvent}溶解{standard[1]}，配制一系列已知浓度的标准液'
    blank=re.fullmatch(r'(?:另|再|随后|然后|并)?(?:用|使用|以|采用)([^，,；;]+?)(?:做|作为?|用作)空白对照液?',text)
    if blank:
        return '准备空白对照液',f'用{blank[1]}准备不含样品的空白对照液'
    if re.search(r'(制备|配制)[^，,；;]*标准(?:溶)?液',text):
        return '配制标准液',text
    if text.startswith('加入甲醇'):
        return '加入甲醇',re.sub(r'^加入甲醇(约 [\d.]+ mL)$',r'加入\1 甲醇',text)
    return title,text


def reference_units(units):
    """Order the preview by the matched dependency, retaining archived sentence IDs."""
    result=[]
    for step,text,selected in units:
        before=next((r['before_read'] for r in selected if r.get('before_read')),None)
        if before and result:
            original,reading,items=result[-1]
            if items and items[-1]['id']==before:
                if len(items)==1:
                    result.insert(len(result)-1,(step,text,selected))
                    continue
                # A sentence may contain both wavelength setup and a reading.
                split=re.search(r'\d\s*nm\b',reading,re.I|re.ASCII)
                if split:
                    result[-1]=(original,reading[:split.end()],items[:-1])
                    read=items[-1]
                    read['display_step_id']=step['id']
                    target=reading[split.end():].strip(' ，,。；')
                    target=re.sub(r'^对(.+)进行检测$',r'读取\1的吸光度',target)
                    result.append((step,text.rstrip('。；')+'，再'+target,selected+[read]))
                    continue
        result.append((step,text,selected))
    return result


def operation_title(text, phase, selected, fallback):
    """Prefer explicit actions; vessel names and station names are not commands."""
    body=text.strip(' 。；')
    if any(r.get('before_read') for r in selected):
        return '设置参比并读取吸光度' if len(selected)>1 else '设置空白参比'
    if re.search(r'波长.*\d\s*nm$',body,re.I):
        return '设置检测波长'
    if re.match('停止|关闭|暂停|终止|记录|弃去|丢弃|舍弃',body):
        return body.split('，')[0]
    wash=re.fullmatch(r'将(.+?)(清洗|漂洗)(?:干净)?',body)
    if wash:
        return wash[2]+wash[1]
    if '放入' in body and '称量瓶' in body:
        return body
    if any('robot.meta.read_balance_mass' in r.get('operation_ids',[]) for r in selected) and re.search('称量(?!瓶)',body):
        output=phase.get('output','')
        obj=output.removesuffix('质量').removeprefix('各') if output.endswith('质量') else ''
        if not obj:
            for instruction in phase['instructions']:
                if selected and instruction['id']==selected[0]['step_id']:
                    break
                loaded=re.search(r'将([^，。；]{1,16})放入(?:已恒重的?)?(称量瓶|坩埚)',instruction['text'])
                together=re.search(r'将([^，。；]{1,16}(?:及|和|与)[^，。；]{1,10})置于',instruction['text'])
                if loaded or together:
                    obj=loaded[2]+'及'+loaded[1] if loaded else together[1]
                    break
        repeat=re.search('复烘|重复|相邻两次',body)
        if not obj or len(obj)>18:
            return '再次称量并比较质量' if repeat else '读取天平质量'
        return ('再次测量' if repeat else '测量')+obj+'的质量'
    if '称量瓶' in body and fallback=='称量样品':
        return phase['title']
    return fallback


def presentation_steps(phases, rows):
    """Map each call to a reader step without renumbering the archived evidence."""
    by_step=defaultdict(list)
    for row in rows:
        by_step[row['step_id']].append(row)
    views, target, last = [], {}, {}
    outputs = {}
    for phase in phases:
        pid=phase['id']
        source_text=''.join(s['text'] for s in phase['instructions'])
        heading=phase['title']
        if prepares_controls(source_text) and re.fullmatch(
                r'(?:准备|配制)(?:已知浓度的对照液|标准(?:溶)?液)(?:和|、|与)空白对照液?',heading):
            heading='配制标准液和空白对照液'
        # Model-selected fragments are already present in the complete sentences.
        conditions=[plain(t) for t in phase.get('conditions',[]) if t not in source_text
                    and not HIDDEN.search(t) and not INTERNAL.search(t) and not re.search('待确认|待核对|设备就绪',t)]
        units=[]
        attached=[]
        for role,step,body,checks in projected(phase['instructions']):
            group=list(by_step[step['id']])
            if role in ('前提','注意','注意要点','记录要求'):
                attached.extend((r,len(units)-1) for r in group)
                continue
            for check in checks:
                group.extend(dict(r,offset=len(body)-1) for r in by_step[check['id']])
            if group and all(r['kind']=='非操作内容' for r in group):
                continue
            pieces=list(clauses(body))
            for i,(offset,text) in enumerate(pieces):
                end=pieces[i+1][0] if i+1<len(pieces) else len(body)+1
                selected=[r for r in group if offset<=r.get('offset',0)<end]
                if offset or re.match(r'(使用|用|采用)',text):
                    operations=[oid for row in selected for oid in row.get('operation_ids',[])]
                    text=measurement_text(text,step['text'][:offset],operations) or text
                units.append((step,text,selected))
        units=reference_units(units)
        if not units:
            units=[(None,phase['title'],[])]
        start = len(views)
        for i,(step,text,selected) in enumerate(units):
            key=pid if len(units)==1 else f'{pid}.{i+1:02d}'
            for row in selected:
                target[row['id']]=(key,text)
            verbs=[r.get('display_verb',r['verb']) for r in selected
                   if r['kind'] not in ('流程控制','非操作内容','数据记录','待识别')]
            title=phase['title'] if len(units)==1 else next(iter(verbs),'')
            if len(title)<4 or title in ('进行检测','待识别操作'):
                title=next((label for term,label in [
                    ('紫外分光光度计','使用紫外分光光度计检测'),('过滤','过滤样品'),('移取','移取液体'),
                    ('水浴','水浴加热'),('搅拌','搅拌样品'),('静置','静置样品'),
                    ('加液','加入液体'),('定容','补足规定体积')] if term in text),phase['title'])
            label,subtitle=describe(text,title)
            label=concise(label,'实验操作')
            label=concise(operation_title(text,phase,selected,label),label)
            if subtitle=='称量' and label.endswith('的质量'):
                subtitle=label
            elif label.startswith('再次测量') and label.endswith('的质量'):
                subtitle=subtitle.replace('称量',label,1)
            elif label.startswith('测量') and label.endswith('的质量') and subtitle.endswith('后称量'):
                subtitle=subtitle[:-2]+label
            subtitle=concise(subtitle,'',300)
            if not subtitle or subtitle==label:
                subtitle=label
            if i==len(units)-1 and conditions:
                subtitle='；'.join([subtitle,*dict.fromkeys(conditions)])
            views.append(dict(id=key,document_step_id=step['id'] if step else pid,source_phase=pid,
                source_title=concise(heading,label),
                label=label,subtitle=subtitle,requires=[views[-1]['id']] if i else phase['requires'],
                conditions=phase.get('conditions',[]),inputs=phase.get('inputs',[]),output=phase['output'],
                notes=phase.get('notes',[]),links=phase.get('input_links',[]),
                branches=step.get('branch_evidence',[]) if step else []))
        for row,index in attached:
            owner=views[min(start+max(0,index),len(views)-1)]
            target[row['id']]=(owner['id'],row['context'])
            if row['verb']=='注意' and re.search('不得|严禁|禁止|不允许|不可超过',row['context']):
                owner['subtitle']+='（'+row['context'].rstrip('。；')+'）'
        deps=phase['requires']
        clarify_steps(views[start:],phase,outputs.get(deps[0],'') if len(deps)==1 else '')
        outputs[pid]=phase['output'] or ''
        last[pid]=key
    for view in views:
        view['requires']=[last.get(k,k) for k in view['requires']]
    return views,target,last


_REVIEW_KEY = secrets.token_bytes(32)


def review_signature(plan):
    # Freeze the actual C2 selection, including model-assisted choices. Only
    # editable amounts can change between applying the document and review.
    fields = {k:dict(f,value=None) if f['editable'] else f for k,f in plan['parameters'].items()}
    data = dict(plan,parameters=fields)
    raw = json.dumps(data,ensure_ascii=False,sort_keys=True,allow_nan=False)
    # JSON round trips through the browser turn integral floats into integers.
    normalized = json.loads(raw,parse_float=lambda s: int(float(s)) if float(s).is_integer() else float(s))
    return hmac.digest(_REVIEW_KEY,digest(normalized).encode(),'sha256').hex()


def review_snapshot(plan,scope):
    snapshot = {k:plan[k] for k in ('source_type','name','version','source_digest','knowledge_sha256',
                                    'parameters','ordering','order_evidence','execution_allowed')}
    if 'scenario_id' in plan:
        snapshot['scenario_id']=plan['scenario_id']
    snapshot['scope'] = scope
    snapshot['sentence_parts']=plan['sentence_parts']
    snapshot['phases'] = [{k:p[k] for k in ('id','document_step_id','source_phase','source_title','label','subtitle','requires')}
                          for p in plan['phases']]
    snapshot['nodes'] = [{k:n[k] for k in ('id','kind','phase_id','label','operation_id','operation_version',
                                          'requires','arguments','prerequisites','prerequisite','step_id','requirement_id',
                                          'control','criteria','requires_feedback','display_step_id','routes','source_kind','completion_check','duration_ref',
                                          'minimum_count_ref','guard','check','condition') if k in n}
                         for n in plan['nodes']]
    snapshot['signature'] = review_signature(snapshot)
    return snapshot


def document_context(plan,library,scope):
    if len(plan['phases']) > MAX_DOCUMENT_STEPS:
        raise ValueError(f"当前文档有 {len(plan['phases'])} 个细分步骤，超过审查上限 {MAX_DOCUMENT_STEPS}，请分段导入。")
    scenario = dict(name=plan['name'],nodes=plan['nodes'],parameters=plan['parameters'],
                    phases=[dict(id=p['id'],label=p['label'],diagram={'subtitle':p['subtitle']})
                            for p in plan['phases']])
    knowledge = runtime_rules(scenario_id=SCOPES.get(scope,scope if plan.get("scenario_id") else None))
    issues = conflicts(plan)
    return dict(workflow=plan,task=plan['name'],scenario=scenario,library=library,knowledge=knowledge,
                hard_checks=dict(passed=not issues,issues=issues,execution_allowed=False),decision_contracts={})


def review_context(plan):
    signature = plan.pop('signature',None)
    if (not isinstance(signature,str) or not signature.isascii() or not isinstance(plan.get('parameters'),dict)
            or not all(isinstance(f,dict) and 'editable' in f and 'value' in f for f in plan['parameters'].values())
            or not hmac.compare_digest(signature,review_signature(plan))):
        raise ValueError('文档草案已变化或服务已重启，请重新应用该文档后审查。')
    plan['clarifications']=parameter_requests(plan['parameters'])
    for key,field in plan['parameters'].items():
        if field['editable']:
            value=field['value']
            if value is None:
                continue
            if field.get('type')=='string':
                if (not isinstance(value,str) or not value.strip() or len(value)>field.get('maxLength',100)
                        or ('enum' in field and value not in field['enum'])):
                    raise ValueError(field['label']+'填写不符合场景要求。')
            elif type(value) not in (int,float) or not 0 < value < math.inf:
                raise ValueError('实验用量必须是正数。')
            elif (value<field.get('minimum',0) or value>field.get('maximum',math.inf)
                  or (field.get('integer') and value%1)):
                raise ValueError(field['label']+'超出场景允许范围。')
    operations=active_operations()
    used=set()
    for node in plan['nodes']:
        if node['kind']=='gap':
            node['kind']='action'
        elif node['kind']=='action':
            op=operations.get(node['operation_id'])
            if not op or op['version']!=node['operation_version']:
                raise ValueError('能力库已变化，请重新应用文档后审查。')
            used.add(op['id'])
    return document_context(plan,{'meta_operations':[operations[k] for k in sorted(used)]},plan['scope'])


def model_review(plan, library, profile, scope):
    """Same restricted role contracts as registered plans, with document-owned view options."""
    gateway = gateway_config()
    if profile not in gateway.profiles:
        raise ValueError('模型不可用，请检查统一 API 配置中的默认模型')
    context = document_context(plan,library,scope)
    stages = {}
    for role in AGENTS:
        failure = '审查输入不符合要求'
        try:
            contract = contracts(context, role)
            context['decision_contracts'][role] = contract
            packet = dict(prompt_context(context,role,stages),decision_contract=contract,
                          response_schema=response_schema(contract))
            content = json.dumps(packet,ensure_ascii=False)
            if len(content.encode())>650000:
                raise ValueError('审查内容过长')
            failure = '模型连接或请求失败'
            raw,usage = generate(gateway,gateway.profiles[profile],[
                {'role':'system','content':SYSTEM+'\n当前职责：'+role},{'role':'user','content':content}])
            failure = '模型未按规定的选项返回结果'
            if len(raw.encode())>200000:
                raise ValueError('返回过长')
            answer = materialize(json.loads(raw,object_pairs_hook=unique),contract,role,context)
            validate_agent_output(role,answer,context)
            stages[role] = dict(status='completed',output=answer.model_dump(),usage=usage,
                                prompt_sha256=digest(content))
        except Exception:
            # No raw upstream exception or partial output crosses the API boundary.
            stages[role] = dict(status='failed',output=None,error=failure)
    return stages


def compose(flow, order, profile=''):
    issues = review(flow,order)
    matching_notice = ''
    try:
        mapping = match_document(flow,profile)
    except ValueError:
        if not profile:
            raise
        mapping = match_document(flow)
        matching_notice = '模型的候选匹配未通过，仅保留文档已有选择、人工确认和规则匹配。'
    result = check_document(flow,order,mapping,issues)
    operations = active_operations()
    calls = defaultdict(list)
    for call in mapping['calls']:
        calls[call['id'].rsplit('.',1)[0]].append(call)
    instructions = {step['id']:step for phase in flow['phases'] for step in phase['instructions']}
    nodes, fields = [], {}
    phases, target, last = presentation_steps(result['phases'],mapping['requirements'])
    source_steps = {r['id']:r['step_id'] for r in mapping['requirements']}
    for row in result['mapping']['requirements']:
        step = instructions.get(row['step_id'],{})
        phase_id,clause=target.get(row['id'],(last[row['phase']],row['context']))
        base = dict(phase_id=phase_id,step_id=row['step_id'],source=row['source'],
                    context=row['context'],requirement_id=row['id'],rule_ids=row.get('rule_ids',[]),
                    prerequisites=step.get('requires',[]),feedback=row.get('feedback'),
                    prerequisite=row.get('prerequisite'),required_signal=row.get('required_signal'))
        original=row['context']
        brief=visible(original)
        if classify(original)=='注意要点':
            base['annotation']=original
        elif brief!=original and not any(n['step_id']==row['step_id'] and n.get('annotation') for n in nodes):
            base['annotation']=original[len(brief)+1:]
        for field in ('display_step_id','control','criteria','check'):
            if field in row:
                base[field]=row[field]
        if row.get('preparation'):
            if row['kind']=='流程控制':
                base['control']=row['preparation']
            else:
                nodes.append(dict(base,id=row['id']+':prepare',kind='guard',
                                  label=row['preparation']['text'],control=row['preparation']))
        if row.get('resolution')=='internal':
            nodes.append(dict(base,id=row['id'],kind='guard',label=row.get('display_verb',row['verb']),
                              prerequisite=dict(owner='method',confirmed=False,text=row['reason'])))
            continue
        if row['kind'] in ('流程控制','非操作内容','数据记录'):
            if (row['verb']=='判断或循环' and nodes and nodes[-1]['kind']=='guard'
                    and nodes[-1]['step_id']==row['step_id'] and nodes[-1].get('control',{}).get('type')=='cycles'
                    and nodes[-1]['requires_feedback']==row.get('requires_feedback')):
                continue
            if row.get('completion'):
                base['control']=row['completion']
            if row['verb']=='取样' and row.get('reference_to') in source_steps:
                base['sample_step_id']=source_steps[row['reference_to']]
            nodes.append(dict(base,id=row['id'],kind='guard' if row['kind']=='流程控制' else 'note',
                              label=(row.get('prerequisite') or base.get('control') or {}).get('text',row['verb']),
                              requires_feedback=row.get('requires_feedback',[])))
            continue
        group = calls[row['id']]
        if not group or any(c['operation_id'] not in operations for c in group):
            gap = dict(base,id=row['id'],kind='gap',label=concise(row.get('display_verb',row['verb']),'核对操作'),
                       purpose=concise(describe(clause,'')[1],'核对原文中的操作对象'),
                       reason=row.get('reason','能力已变更，需重新匹配'),status=row['status'],
                       method_gap=row.get('method_gap'))
            nodes.append(gap)
            continue
        for call in group:
            op = operations[call['operation_id']]
            node = dict(base,id=call['id'],kind='action',operation_id=op['id'],operation_version=op['version'],
                        operation_name=op['name'],label=op['name'] if len(group)>1 else call['label'],
                        requires=[],arguments={k:{'value':v} for k,v in call.get('arguments',{}).items()})
            bind_quantity(node,{**row,'context':clause},op,fields)
            if op['id']=='filtration_station.meta.collect_volume' and 'volume_ml' not in node['arguments']:
                node['prerequisite']=dict(owner='method',confirmed=False,text='请核对收集体积，不能用后续移取量代替。')
            if row.get('series') and (row.get('preparation_input') or op['id']=='uv_spectrophotometer.meta.read_absorbance'):
                node['control']=row['series']
            nodes.append(node)
            cond=row.get('completion')
            if not cond:
                continue
            if cond['type']=='destination':
                node['control']=cond
            elif (op['id'].endswith('.start') or
                  (call==group[-1] and not op['id'].endswith('.stop'))):
                nodes.append(dict(base,id=call['id']+':end',kind='guard',label=cond['text'],
                                  control=cond,requires_feedback=[row['id']]))
    ranks={phase['id']:i for i,phase in enumerate(phases)}
    nodes.sort(key=lambda n:ranks[n['phase_id']])
    if len(nodes)>5000 or len(set(n['id'] for n in nodes))!=len(nodes):
        raise ValueError('操作数量过多或步骤编号重复，请拆分文档或核对编号')
    document_suggestions(fields,nodes,flow.get('blocks',{}))
    plan = dict(source_type='workflow_document',name=flow['name'],version=flow['version'],
                source_digest=digest(flow),knowledge_sha256=mapping['knowledge_sha256'],profile=profile,
                phases=phases,nodes=nodes,parameters=fields,ordering=issues,questions=flow['questions'],
                order_evidence=order_evidence(result['phases']),
                sentence_parts=mapping['sentence_parts'],
                source_steps=instructions,integrity=result['integrity'],internal_reviews=result['internal_reviews'],
                capability=result['capability'],matching_notice=matching_notice,execution_allowed=False,physical_ready=False)
    return finish_plan(plan,operations,mapping['scenario'])


def parameter_requests(fields):
    return [dict(kind='parameter',field=k,label=v['label']) for k,v in fields.items()
            if v['editable'] and v['value'] is None and v['reference'] is None]


def finish_plan(plan,operations,scope):
    for field in plan['parameters'].values():
        if field['editable'] and field['reference'] is not None:
            field.update(draft_default=field['reference'],draft_default_note='文档参考量')
    plan['clarifications']=parameter_requests(plan['parameters'])
    nodes,profile=plan['nodes'],plan['profile']
    plan['review_snapshot']=review_snapshot(plan,scope)
    if profile:
        used = {n['operation_id'] for n in nodes if n.get('operation_id')}
        library = {'meta_operations':[operations[k] for k in sorted(used)]}
        # Gaps are audit-only action requests, never projected as registered operations.
        audit = {**plan,'nodes':[dict(n,kind='action') if n['kind']=='gap' else n for n in nodes]}
        plan['agents'] = model_review(audit,library,profile,scope)
    return plan
