"""Read-only projection of archived workflow steps onto a live C2 snapshot."""
import hashlib
import json
import re
from contextlib import closing
from pathlib import Path

from .. import manual_import as registry
from .skills import decide, VERBS, ROOT
from .knowledge import MatchingKnowledge
from .wording import plain, reading

RULE_HASH = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def binding_key(flow, item):
    evidence = [flow['name'], flow['version'], flow['sources'], item['step_id'],
                item['id'], item['verb'], item['context']]
    return hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()


def bind(conn, flow, item, oid, reason):
    key = binding_key(flow,item)
    previous = conn.execute('SELECT operation_id FROM document_operation_bindings WHERE key=?',(key,)).fetchone()
    if previous and conn.execute("SELECT 1 FROM manual_candidates WHERE id=? AND state='published'",
                                 (previous['operation_id'],)).fetchone():
        return False
    conn.execute("INSERT OR REPLACE INTO document_operation_bindings VALUES (?,?,?,?)",
                 (key,oid,reason,registry.now()))
    return True


KB = MatchingKnowledge()
INSTRUMENTS = KB.instruments()
PREDICATES = KB.general('perception')
PHRASES = [r for r in KB.general('semantics') if 'pattern' in r]
DIRECT = {r['verb']:r for r in KB.general('semantics') if 'pattern' not in r}
SCOPED = [r for r in KB.general('reuse') if 'pattern' in r]
RECORD = next(r for r in KB.general('responsibilities') if r['type']=='RECORD')
SUGGEST = {v:r for r in KB.general('reuse') if 'candidates' in r for v in r['verbs']}
CONTROL, NOTICE, NEGATED, EXPLANATION, LOGIC, STOP, START = (
    KB.patterns[key] for key in ('CONTROL','NOTICE','NEGATED','EXPLANATION','LOGIC','STOP','START')
)


def incidental(verb,before,after):
    if verb=='确认':
        return before.endswith(('已','按','经')) or after.startswith(('的','量','方法'))
    if verb in ('取样','制备','测量','转移','稀释','读数','称量'):
        return after.startswith(('前','量','质量','阶段','体积','波长','方法','条件','液','值','有效','已完成'))
    return verb=='提取' and before.endswith('结束')


def extract(flow):
    actions = {a['id']:a for a in flow['actions']}
    requirements = []
    for phase in flow['phases']:
        steps = list(phase['instructions'])
        for n,condition in enumerate(phase.get('conditions',[])):
            if not any(condition in s['text'] for s in steps) and any(re.search(r['pattern'],condition) for r in PREDICATES):
                steps.append(dict(id=f"{phase['id']}:condition{n}",source=phase['source'],text=condition,actions=[]))
        for step in steps:
            text = step['text']
            lines = reading(text)
            base = dict(phase=phase['id'],step_id=step['id'],context=text,source=step['source'],
                        tools=phase['tools'],quantities=step.get('quantities',[]),
                        conditions=step.get('conditions',[]),inputs=phase.get('inputs',[]))
            if '注意要点' in lines:
                requirements.append(dict(base | {'quantities':[]},id=step['id']+':note',
                                         verb='使用实测样品净质量换算含量',kind='流程控制',
                                         display_text=lines['注意要点']))
                continue
            if EXPLANATION.search(text) or LOGIC.search(text):
                kind='流程控制' if LOGIC.search(text) else '非操作内容'
                requirements.append(dict(base,id=step['id']+':note',verb=kind,kind=kind))
                continue
            rows = []
            spans = []
            for i,rule in enumerate(PHRASES):
                pattern,verb,target = rule['pattern'],rule['verb'],rule['operation']
                if verb=='设置容器封闭状态' and '前提' in lines:
                    continue
                for m in re.finditer(pattern,text):
                    if NEGATED.search(text[:m.start()]):
                        continue
                    spans.append(m.span())
                    rows.append(dict(base,id=f"{step['id']}:phrase{i}:{m.start()}",verb=verb,
                                     kind='数据处理' if '反算' in verb else '动作',target=target,rule_ids=[rule['id']],position=m.end()))
            pending = []
            offset = 0
            for key in step['actions']:
                a = actions[key]
                bath = next((r for r in rows if r['verb']=='水浴加热'),None)
                if a['verb']=='水浴加热' and '前提' in lines and bath:
                    bath['origin_ids'] = [a['id']]
                    continue
                pos = text.find(a['verb'],offset)
                if pos>=0:
                    offset = pos+len(a['verb'])
                    if (NEGATED.search(text[:pos]) or incidental(a['verb'],text[:pos],text[offset:])
                            or any(lo<=pos<hi for lo,hi in spans)):
                        continue
                pending.append((a,pos))
            for i,rule in enumerate(PREDICATES):
                pattern,kind,target,field,aliases = (rule[k] for k in ('pattern','kind','operation','field','aliases'))
                for match in re.finditer(pattern,text):
                    if match[0]=='设置容器封闭状态' and '前提' not in lines:
                        continue
                    if NEGATED.search(text[:match.start()]):
                        continue
                    if field=='mass_g' and any(a['verb']=='称量' for a,_ in pending):
                        continue
                    covered = []
                    for a,pos in pending:
                        if (a['verb'] in aliases and (match.start()<=pos<match.end() or pos<0)
                                or a['verb'] in ('观察','确认','检查') and 0<=pos<=match.start()
                                and not re.search('[，；。]',text[pos:match.start()])):
                            covered.append(a['id'])
                    pending = [(a,pos) for a,pos in pending if a['id'] not in covered]
                    key = covered[0] if covered else f"{step['id']}:state{i}:{match.start()}"
                    verb = '确认混合均匀' if match[0] in ('混合均匀','搅拌均匀') else match[0]
                    rows.append(dict(base,id=key,verb=verb,kind=kind,target=target,field=field,
                                     criterion=rule.get('criterion'),
                                     position=match.end()-1,origin_ids=covered,rule_ids=[rule['id']]))
            for a,pos in pending:
                v = a['verb']
                if v=='记录' and KB.patterns['RECORD'].search(text):
                    rows.append(dict(base,id=a['id'],verb=v,kind='数据记录',position=pos,
                                     rule_ids=[RECORD['id']],owner='data_management'))
                    continue
                if v=='加热' and text[max(0,pos-2):pos]=='水浴' and '停止水浴' in text:
                    continue
                kind = '数据处理' if v=='计算' else a['kind']
                if v=='冷却' and re.search('冷却.*(?:min|分钟|小时|后称量|至可安全)',text):
                    kind='流程控制'
                if v=='记录' and re.search('质量|时间|加入量|次数',text):
                    kind='数据处理'
                rows.append(dict(base,id=a['id'],verb=v,kind=kind,position=pos,
                                 origin_ids=[a['id']],suggestion=a.get('selected')))
            if not rows and KB.patterns['RECORD'].search(text):
                rows.append(dict(base,id=step['id']+':record',verb='关联保存',kind='数据记录',
                                 position=0,rule_ids=[RECORD['id']],owner='data_management'))
            if not rows:
                if not re.fullmatch(r'(?:否则|若.*?则)?(?:重复|返回|跳转至|等待|进入)(?:第?\d+步|上一步|下一步|P\d+)?[。；]?',text):
                    note = NOTICE.search(text) or NEGATED.match(text) or re.search('按经?确认|已确认的',text)
                    rows.append(dict(base,id=step['id']+':source',verb='原文说明' if note else '待识别操作',
                                     kind='非操作内容' if note else '待识别',position=0))
            rows.sort(key=lambda r:r['position'])
            for row in rows:
                del row['position']
                verb = row['verb']
                row['display_text'] = lines.get(verb,plain(text))
                if row.get('criterion'):
                    row['display_verb'] = '观察'+row['criterion']
                if verb=='设置空白参比':
                    row['display_verb'] = '用不含样品的对照液设置参比'
                if verb=='加样已结束':
                    row['required_signal'] = dict(owner='external',text='加样完成',confirmed=False)
                if '前提' in lines and verb in lines:
                    row['quantities'] = [q for q in base['quantities'] if q in lines[verb]]
                    if row['quantities']:
                        row['display_verb'] = verb+' '+ '、'.join(row['quantities'])
                    if verb=='设置容器封闭状态':
                        row['display_text'] = lines['前提']+lines[verb]
                        row['prerequisite'] = dict(text=lines['前提'],owner='external',confirmed=False)
            checks = [a['id'] for a in rows if 'field' in a or a['kind'] in ('视觉观察','状态反馈')]
            if CONTROL.search(text) or checks or not rows or re.search('质量差|称量至恒重',text):
                if re.search('质量差|称量至恒重',text):
                    checks.extend(a['id'] for a in rows if a['verb']=='称量')
                guard = dict(base,id=step['id']+':guard',verb='判断或循环',kind='流程控制',
                             requires_feedback=checks)
                if '清澈透明' in lines and len(checks)==2:
                    rows.insert(1,dict(guard,id=step['id']+':clear',requires_feedback=checks[:1]))
                    rows.append(dict(guard,requires_feedback=checks[1:]))
                elif '前提' in lines and checks:
                    rows.insert(1,dict(guard,quantities=[]))
                else:
                    rows.append(guard)
            requirements.extend(rows)
    return requirements


def options_for(row, names, operations, scenario):
    verb = row['verb']
    text = row['context']
    scope = text+' '+row['tools']
    trace = row.setdefault('rule_ids',[])
    for rule in scenario:
        if verb in rule['verbs'] and re.search(rule['pattern'],scope):
            trace.append(rule['id'])
            row['purpose']=rule['purpose']
            ids=rule['operations']
            return (list(dict.fromkeys(ids)),ids) if all(k in names for k in ids) else ([],[])
    selected = DIRECT.get(verb)
    for rule in INSTRUMENTS:
        if verb in rule['verbs'] and re.search(rule['pattern'],scope) and 'target' not in row:
            trace.append(rule['id'])
            row['purpose']=rule['purpose']
            if len(rule['operations'])>1:
                ids=rule['operations']
                return (list(dict.fromkeys(ids)),ids) if all(k in names for k in ids) else ([],[])
            row['target']=rule['operations'][0]
            break
    for rule in SCOPED:
        if verb in rule['verbs'] and re.search(rule['pattern'],scope) and 'target' not in row:
            selected=rule
            break
    if selected and 'target' not in row:
        trace.append(selected['id'])
    target_id = row.get('target',selected['operation'] if selected else None)
    if target_id and target_id not in names:
        return [],[]
    label = names.get(target_id)
    suggestions = None
    if not label and verb in SUGGEST:
        trace.append(SUGGEST[verb]['id'])
        suggestions = [names[k] for k in SUGGEST[verb]['candidates'] if k in names]
    if verb=='打开' and '瓶盖' not in text:
        suggestions = ['打开设备门'] if '门' in text else []
    if verb=='计算':
        if re.search('脂肪|抽提|萃取物',text):
            suggestions=['根据称量数据计算粗脂肪含量']
        elif '净质量' in text:
            suggestions=['用加样前后质量计算样品净质量']
        elif '浓度' in text:
            suggestions=['根据吸光度和回归方程计算浓度']
        elif '含量' in text:
            suggestions=['按登记的换算方法计算样品含量']
    if verb=='收集' and '滤液' in text:
        suggestions=['收集指定体积滤液']
    if verb=='装入' and '滤纸筒' in text:
        suggestions=['滤纸筒装入皮革样品']
    target = label or VERBS.get(verb)
    choices = []
    for oid,name in names.items():
        if row['kind']=='待识别' and name in text and not NEGATED.search(text[:text.index(name)]):
            choices.append(oid)
            continue
        if STOP.search(name) and not STOP.search(label or verb):
            continue
        if STOP.search(label or verb) and START.search(name):
            continue
        if suggestions is not None and not label:
            if name in suggestions or name==verb:
                choices.append(oid)
        elif name==target or name==verb or (not label and len(verb)>=2 and verb in name):
            choices.append(oid)
    ids = [oid for oid in choices if oid==target_id]
    if len(ids)!=1:
        return choices,[]
    oid = ids[0]
    outputs = operations[oid]['outputs'].get('properties',{})
    if row.get('criterion') and row['kind']=='视觉观察':
        items = operations[oid]['inputs']['properties'].get('inspection_item',{}).get('enum',[])
        if (oid!='robot.meta.inspect_sample_appearance' or row['criterion'] not in items
                or not {row['field'],'observation_result','evidence_refs','manual_review_required'} <= outputs.keys()):
            return [],[]
        choices = [oid]
    elif 'field' in row and row['field'] not in outputs:
        return choices,[]
    for rule in KB.general('compositions'):
        if rule['trigger']==oid and len(re.findall(r'\d+\s*(?:℃|°C)',text))==1:
            trace.append(rule['id'])
            ids = [*rule['before'],oid]
            return (ids,ids) if all(k in names for k in ids) else ([],[])
    return choices,[oid]


def active_operations():
    base = json.loads((ROOT/'data/meta-operations.json').read_bytes())
    return {o['id']:o for o in base['meta_operations']+registry.published()['meta_operations']
            if o['status']!='disabled'}


def match_document(flow, profile=''):
    operations = active_operations()
    names = {k:o['name'] for k,o in operations.items()}
    with closing(registry.db()) as conn:
        bindings = {r['key']:r for r in conn.execute('SELECT * FROM document_operation_bindings')}
    rows = extract(flow)
    scenario = KB.scenario(flow['name'])
    jobs = []
    calls = []
    for row in rows:
        row.update(candidates=[],operation_ids=[],decision='rule')
        if row['kind'] in ('流程控制','非操作内容','数据记录'):
            row['status']=row['kind']
            continue
        if row['kind'] in ('视觉观察','状态反馈'):
            visual = row['kind']=='视觉观察'
            row['feedback']=dict(provider='vision' if visual else 'external',
                                 states=['满足','不满足','无法判断'],unknown='复核',
                                 required_evidence='图像及识别结果' if visual else '实际状态反馈')
            if visual and row.get('criterion'):
                row['feedback'].update(criterion=row['criterion'],result=None,basis='视觉观察接口，尚未获得实测结果')
        choices,ids = options_for(row,names,operations,scenario)
        saved = bindings.get(binding_key(flow,row))
        if saved and saved['operation_id'] in names and (
                saved['reason']=='approved' or saved['operation_id'] in choices):
            ids = [saved['operation_id']]
            row['decision']=saved['reason']
        elif not ids and row.get('suggestion') in choices and row['kind']=='动作':
            ids=[row['suggestion']]
            row['decision']='document_model'
        elif not ids and choices and profile and row['kind']=='动作':
            jobs.append(row)
        row.update(candidates=choices,operation_ids=ids)
    hints = {k:dict(name=o['name'],inputs=o.get('input_hint') or list(o['inputs'].get('properties',{})),
                    outputs=o.get('output_hint') or list(o['outputs'].get('properties',{})))
             for k,o in operations.items()}
    logs = decide(jobs,hints,profile) if jobs else []
    for row in rows:
        if 'status' in row:
            continue
        if row.get('selected'):
            row.update(operation_ids=[row['selected']],decision='model')
        ids = row['operation_ids']
        if not ids:
            row['status']='需要确认' if row['candidates'] or row['kind']=='待识别' else '能力缺失'
            row['reason']=('已有相近操作，需确认能否返回所需结果' if row['candidates'] else
                           '原文未拆出明确动作，需核对操作范围' if row['kind']=='待识别' else '未找到匹配的单步能力')
            row['proposal']=dict(title='' if row['kind']=='待识别' else ('判断' if row.get('feedback') else '')+row['verb'],
                                 inputs='样品图像' if row['kind']=='视觉观察' else '',
                                 outcome='满足、不满足或无法判断' if row.get('feedback') else '')
        else:
            row['status']='组合匹配' if len(ids)>1 else '直接匹配'
            for i,oid in enumerate(ids,1):
                calls.append(dict(id=f"{row['id']}.{i}",phase_id=row['phase'],step_id=row['step_id'],
                                  label=row.get('display_verb',row['verb']),kind='action',operation_id=oid))
                if oid=='robot.meta.inspect_sample_appearance' and row.get('criterion'):
                    calls[-1]['arguments'] = {'inspection_item':row['criterion']}
    return dict(name=flow['name'],version=flow['version'],profile=profile or 'local',
                rules_sha256=RULE_HASH,knowledge_sha256=KB.digest,knowledge_sources=KB.sources,
                scenario=KB.scenarios.get(flow['name']),
                requirements=rows,calls=calls,model_checks=logs,catalog=names,execution_allowed=False)
