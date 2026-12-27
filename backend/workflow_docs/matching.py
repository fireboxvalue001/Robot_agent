"""Read-only projection of archived workflow steps onto a live C2 snapshot."""
import hashlib
import json
import re
from contextlib import closing
from pathlib import Path

from .semantics import classify, destination
from .. import manual_import as registry
from .. import document_conditions
from .skills import decide, VERBS, ROOT
from .knowledge import MatchingKnowledge
from .wording import plain, reading
from . import evidence

RULE_HASH = hashlib.sha256(Path(__file__).read_bytes()+Path(evidence.__file__).read_bytes()
                           +Path(document_conditions.__file__).read_bytes()).hexdigest()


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
MATCH_VERSION = hashlib.sha256((RULE_HASH + KB.digest).encode() + b''.join(
    Path(__file__).with_name(file).read_bytes() for file in ('knowledge.py','skills.py','wording.py','semantics.py')
)).hexdigest()
INSTRUMENTS = KB.instruments()
ABSORBANCE = KB.rules['uv_spectrophotometer.3']
OTHER_OPTICS = re.compile(r'荧光|激发波长|发射波长|透[射过]率|色谱|散射|发光强度|拉曼')
READING_LIMIT = re.compile(r'(?:保证|确保)(?:测定|测量|读取)?(?:的)?(?:样品)?吸光度(?:值)?(?:应|需)?(?:在|为|介于|不超过|不低于)')
PREDICATES = KB.general('perception')
PHRASES = [r for r in KB.general('semantics') if 'pattern' in r]
DIRECT = {r['verb']:r for r in KB.general('semantics') if 'pattern' not in r}
SCOPED = [r for r in KB.general('reuse') if 'pattern' in r]
RECORD = next(r for r in KB.general('responsibilities') if r['type']=='RECORD')
SUGGEST = {v:r for r in KB.general('reuse') if 'candidates' in r for v in r['verbs']}
CONTROL, NOTICE, NEGATED, EXPLANATION, LOGIC, STOP, START = (
    KB.patterns[key] for key in ('CONTROL','NOTICE','NEGATED','EXPLANATION','LOGIC','STOP','START')
)


GUARD_PREFIX = re.compile(r'^(?:仅)?当【[^】]+】时[：:]?')
PAST_READING = re.compile(r'已(?:经)?(?:读取|测量|称量|测定)(?:并记录)?')
MASS_SAMPLE = re.compile(r'取约\s*\d+(?:\.\d+)?\s*g\s*(?:的)?(?:样品|试样)',re.I)


def instruction_role(text):
    body = GUARD_PREFIX.sub('',text).strip(' ；。')
    if re.fullmatch(r'(?:本步|下步|接下来)?(?:使用|采用|选用)磁力搅拌器',body):
        return '非操作内容'
    if re.fullmatch(r'(?:先核验)?[^，。；]+待确认，未确认不得继续|'
                    r'[^，；。]+需先确认(?:[a-zA-Z_]\w*_pending)?|'
                    r'原文未(?:明确|给出)[^；。]+(?:不得进入本步骤|不能自行补出异常处置)|'
                    r'[^，；。]+需由后续[^，；。]+检查决定，不将[^，；。]+|'
                    r'当[^，；。]+时，需调整[^，；。]+后重新处理并检测',body):
        return '流程控制'
    if re.fullmatch(r'(?:此动作|本步)仅采用[^，；。]+路线|原文另列计算公式[^，；。]+(?:，其中[^，；。]+)?|'
                    r'[^，；。]*已(?:经)?(?:读取|测量|称量|测定)(?:并记录)?',body):
        return '非操作内容'


def incidental(verb,before,after):
    if verb=='固定' and after.startswith(('量','值','浓度','体积','参数')):
        return True
    if verb=='取样' and before.endswith('所') and after.startswith('品'):
        return True
    if verb in ('称量','测量','检测') and after.startswith(('设备','仪器','操作参数','参数')):
        return True
    if before.endswith(('保证','确保')) and READING_LIMIT.match(before[-2:]+verb+after):
        return True
    if verb=='搅拌' and (after.startswith('器') or after.startswith(('时','期间','过程中')) and '搅拌' in before):
        return True
    if verb=='取样' and re.match(r'[，,]\s*取(?:合适|适量|约|\d)',after):
        return True
    if verb=='密封' and before.endswith('加塞') and not after.startswith(('性','是否')):
        return True
    if verb=='连接' and after.startswith(('好的','完成的')):
        return True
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
            if (not any(condition in s['text'] for s in steps)
                    and not re.match(r'^[^，；。]*已(?:经)?[^，；。]*(?:加热至|搅拌均匀|读取|测量完成)',condition)
                    and any(re.search(r['pattern'],condition) for r in PREDICATES)):
                steps.append(dict(id=f"{phase['id']}:condition{n}",source=phase['source'],text=condition,actions=[]))
        for step_index,step in enumerate(steps):
            text = step['text']
            lines = reading(text)
            base = dict(phase=phase['id'],step_id=step['id'],context=text,source=step['source'],
                        tools=phase['tools'],quantities=step.get('quantities',[]),
                        conditions=step.get('conditions',[]),inputs=phase.get('inputs',[]))
            role=classify(text)
            if role=='前提':
                requirements.append(dict(base,id=step['id']+':verify',verb='核对材料与标识',kind='流程控制',
                                         prerequisite=dict(owner='preparation',confirmed=False,text=text)))
                continue
            if role in ('记录要求','注意','判断'):
                kind={'记录要求':'数据记录','注意':'流程控制','判断':'流程控制'}[role]
                control={'注意':'constraint','记录要求':'record','判断':'check'}[role]
                requirements.append(dict(base,id=step['id']+':note',verb=role,kind=kind,
                                         control=dict(type=control,text=text.rstrip('。；'))))
                continue
            limit = READING_LIMIT.match(text)
            if limit and re.fullmatch(r'[\d\s.～~至到与和\-–]+(?:之间|范围内|以内)?[。；]?',text[limit.end():]):
                previous = steps[step_index-1]['id'] if step_index else None
                source = requirements[-1] if requirements else None
                refs = []
                if source and source['step_id']==previous and source['verb'] in ABSORBANCE['verbs']:
                    source['measurement_limit'] = text
                    refs.append(source['id'])
                requirements.append(dict(base,id=step['id']+':guard',kind='流程控制',
                                         verb='核对吸光度范围',requires_feedback=refs))
                continue
            if '注意要点' in lines:
                requirements.append(dict(base | {'quantities':[]},id=step['id']+':note',
                                         verb='使用实测样品净质量换算含量',kind='流程控制',
                                         display_text=lines['注意要点']))
                continue
            if role=='注意要点':
                requirements.append(dict(base,id=step['id']+':note',verb='注意要点',kind='非操作内容'))
                continue
            role = instruction_role(text)
            if role or EXPLANATION.search(text) or LOGIC.search(text):
                kind=role or ('流程控制' if LOGIC.search(text) else '非操作内容')
                item=dict(base,id=step['id']+':note',verb=kind,kind=kind)
                if kind=='流程控制' and text.count('是否')>1:
                    checks=[t for t in re.split('[、，,；]|以及',text.rstrip('。；')) if '是否' in t]
                    if len(checks)>1:
                        item['criteria']=checks
                requirements.append(item)
                continue
            rows = []
            # Preserve original offsets and archived IDs while ignoring input references.
            spans = [m.span() for p in (GUARD_PREFIX,PAST_READING) for m in p.finditer(text)]
            references = spans.copy()
            for pattern,verb in ((evidence.BLANK_USE,'使用空白对照'),(evidence.REGRESSION,'带入标准曲线')):
                for match in pattern.finditer(text):
                    if any(lo<=match.start()<hi for lo,hi in references) or NEGATED.search(text[:match.start()]) or NEGATED.search(match[0]):
                        continue
                    if verb=='带入标准曲线' and '带入标准曲线' in match[0]:
                        continue  # Preserve the original action and any saved binding.
                    spans.append(match.span())
                    rows.append(dict(base,id=f"{step['id']}:meaning:{match.start()}",verb=verb,
                                     kind='数据处理' if verb=='带入标准曲线' else '动作',position=match.start()))
            for i,rule in enumerate(PHRASES):
                pattern,verb,target = rule['pattern'],rule['verb'],rule['operation']
                if verb=='设置波长' and OTHER_OPTICS.search(text+' '+phase['tools']):
                    continue
                if verb=='设置容器封闭状态' and '前提' in lines:
                    continue
                for m in re.finditer(pattern,text):
                    if any(lo<=m.start()<hi for lo,hi in references) or NEGATED.search(text[:m.start()]):
                        continue
                    spans.append(m.span())
                    rows.append(dict(base,id=f"{step['id']}:phrase{i}:{m.start()}",verb=verb,
                                     kind='数据处理' if '反算' in verb else '动作',target=target,rule_ids=[rule['id']],
                                     position=m.end()-1 if verb.startswith('设置') else m.end()))
            pending = []
            offset = 0
            for key in step['actions']:
                a = actions[key]
                bath = next((r for r in rows if r['verb']=='水浴加热'),None)
                if a['verb']=='水浴加热' and '前提' in lines and bath:
                    bath['origin_ids'] = [a['id']]
                    continue
                pos = text.find(a['verb'],offset)
                # The parser skips instrument nouns; align archived verbs the same way.
                if a['verb']=='搅拌' and pos>=0:
                    actual = re.search(r'搅拌(?!器|棒|仪)',text[pos:])
                    if actual:
                        pos += actual.start()
                if pos>=0:
                    offset = pos+len(a['verb'])
                    if a['verb']=='调整至':
                        # Retain archived action IDs and any version-specific manual bindings.
                        setting=next((r for r in rows if r['verb'].startswith('设置') and r['position']==offset-1),None)
                        if setting:
                            setting.update(id=a['id'],verb=a['verb'],origin_ids=[a['id']])
                            continue
                    if (destination(text[:pos].rstrip("，,"),text[pos:]) or NEGATED.search(text[:pos]) or incidental(a['verb'],text[:pos],text[offset:])
                            or any(lo<=pos<hi for lo,hi in spans)):
                        continue
                pending.append((a,pos))
            for i,rule in enumerate(PREDICATES):
                for match in re.finditer(rule['pattern'],text):
                    if any(lo<=match.start()<hi for lo,hi in references):
                        continue
                    kind,target,field,aliases = (rule[k] for k in ('kind','operation','field','aliases'))
                    criterion = rule.get('criterion')
                    scope = rule.get('scope')
                    if scope:
                        clause = re.split('[；。]',text[:match.start()])[-1]
                        water = bool(re.search('冷却水|冷凝水',clause))
                        if scope in ('cooling_water','apparatus') and water != (scope=='cooling_water'):
                            continue
                        if ((scope=='apparatus' and not re.search('抽提器|提取器|装置|管路|设备',clause+phase['tools']))
                                or (scope=='thimble' and '滤纸筒' not in clause+phase['tools'])):
                            kind,target,field,criterion = '状态反馈',None,None,None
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
                    verb = '确认混合均匀' if criterion=='样品外观是否均匀' else match[0]
                    rows.append(dict(base,id=key,verb=verb,kind=kind,target=target,field=field,
                                     criterion=criterion,
                                     position=match.end()-1,origin_ids=covered,rule_ids=[rule['id']]))
            for a,pos in pending:
                v = a['verb']
                if v=='记录' and (KB.patterns['RECORD'].search(text) or
                                re.match(r'记录[^，；。]{0,20}(?:重量|吸光度|吸光值|测量值)',text[pos:])):
                    rows.append(dict(base,id=a['id'],verb=v,kind='数据记录',position=pos,
                                     rule_ids=[RECORD['id']],owner='data_management'))
                    continue
                if v=='加热' and text[max(0,pos-2):pos]=='水浴' and '停止水浴' in text:
                    continue
                kind = '数据处理' if v=='计算' else a['kind']
                if v=='静置' or (v=='冷却' and re.search('冷却.*(?:min|分钟|小时|后称量|至可安全)',text)):
                    kind='流程控制'
                if v=='记录' and re.search('质量|时间|加入量|次数',text):
                    kind='数据处理'
                rows.append(dict(base,id=a['id'],verb=v,kind=kind,position=pos,
                                 origin_ids=[a['id']]))
            if not OTHER_OPTICS.search(text+' '+phase['tools']):
                evidence.supplement_optics(rows,base,NEGATED)
            for sample in MASS_SAMPLE.finditer(text):
                if (not NEGATED.search(text[:sample.start()]) and not GUARDED_TEXT.search(text)
                        and not any(lo<=sample.start()<hi for lo,hi in references)
                        and not any(sample.start()-1<=r['position']<sample.end() for r in rows)):
                    rows.append(dict(base,id=f"{step['id']}:sample:{sample.start()}",verb='取样',
                                     kind='动作',position=sample.start(),display_verb='按目标质量取样',
                                     target='gravimetric_doser.meta.dispense'))
            if not rows and KB.patterns['RECORD'].search(text):
                rows.append(dict(base,id=step['id']+':record',verb='关联保存',kind='数据记录',
                                 position=0,rule_ids=[RECORD['id']],owner='data_management'))
            if not rows:
                if not re.fullmatch(r'(?:否则|若.*?则)?(?:重复|返回|跳转至|等待|进入)(?:第?\d+步|上一步|下一步|P\d+)?[。；]?',text):
                    note = NOTICE.search(text) or NEGATED.match(text) or re.search('按经?确认|已确认的',text)
                    rows.append(dict(base,id=step['id']+':source',verb='原文说明' if note else '待识别操作',
                                     kind='非操作内容' if note else '待识别',position=0))
            # A parenthetical prerequisite belongs before stirring, not a second start.
            if re.search(r'搅拌[^（(]*[（(]搅拌时保持[^）)]*水浴加热',text) and not GUARDED_TEXT.search(text):
                for row in rows:
                    if row['verb']=='搅拌':
                        row['position']=len(text)
            evidence.merge_lid_positions(rows,text,phase['tools'])
            evidence.level_endpoint(rows,base)
            rows.sort(key=lambda r:r['position'])
            for row in rows:
                row['offset']=row.pop('position')
                verb = row['verb']
                row['display_text'] = lines.get(verb,plain(text))
                if row.get('criterion') and not row.get('display_verb'):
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
    evidence.interpret(flow,requirements,OTHER_OPTICS,NEGATED)
    requirements=evidence.preparation_actions(requirements)
    for row in requirements:
        evidence.control_detail(row)
    attach_conditions(requirements)
    return requirements


def attach_conditions(rows):
    """Associate each condition with one occurrence, not every call in the sentence."""
    groups={}
    for row in rows:
        groups.setdefault(row['step_id'],[]).append(row)
    for group in groups.values():
        for pos,control in document_conditions.conditions(group[0]['context']):
            if control['type']=='duration':
                candidates=[r for r in group if r['verb']==control['verb'] or
                            (control['verb']=='加热' and r['verb']=='水浴加热')]
            elif control['type']=='cycles':
                candidates=[r for r in group if r.get('field')=='completed_cycles']
            else:
                candidates=[r for r in group if r['verb'] in ('弃去','舍弃','丢弃')]
            if not candidates:
                continue
            owner=min(candidates,key=lambda r:abs(r.get('offset',0)-pos))
            if owner.get('completion') or owner.get('control'):
                continue
            if control['type']=='destination':
                owner.update(target='filtration_station.meta.collect_volume',display_verb=control['text'])
            owner['completion']=control


GUARDED_TEXT = re.compile('若|否则|禁止|不得|无需|不应|如果')


def measurement_scope(row):
    """Limit the measured quantity to this action, not every instrument in the phase."""
    text = row['context']
    pos = max(0,row.get('offset',0))
    left = re.split('[，,；;。]',text[:pos])[-1]
    right = re.split(r'[；;。]|[，,](?!\s*(?:保证|确保|记录))|(?:并|再|然后)(?:读取|测量|测定|进行检测)',text[pos:])[0]
    return left + right + row.get('measurement_limit','')


def options_for(row, names, operations, scenario):
    verb = row['verb']
    if row.get('preparation_input') or row.get('target')=='robot.meta.take_reference_material':
        oid=row['target']
        return ([oid],[oid]) if oid in names else ([],[])
    if row.get('method_gap'):
        return [],[]
    if row.get('sequence'):
        ids=row['sequence']
        if not all(oid in names for oid in ids):
            return [],[]
        return ids,ids
    text = row['context']
    scope = text+' '+row['tools']
    if (verb in ('取合适','取样','取适量') and not GUARDED_TEXT.search(text)
            and re.search(r'取(?:合适|样|适量)\s*[（(]?\s*约?\s*\d+(?:\.\d+)?\s*g(?:左右)?\s*[）)]?\s*(?:的)?样品',text,re.I)):
        row['display_verb']='按目标质量取样'
        row['target']='gravimetric_doser.meta.dispense'
    trace = row.setdefault('rule_ids',[])
    for rule in scenario:
        if verb in rule['verbs'] and re.search(rule['pattern'],scope):
            trace.append(rule['id'])
            row['purpose']=rule['purpose']
            ids=rule['operations']
            return (list(dict.fromkeys(ids)),ids) if all(k in names for k in ids) else ([],[])
    selected = DIRECT.get(verb)
    for rule in INSTRUMENTS:
        if verb not in rule['verbs'] or row.get('target'):
            continue
        evidence = scope
        if rule is ABSORBANCE:
            evidence = measurement_scope(row).replace('吸光值','吸光度')
            if OTHER_OPTICS.search(scope) or NEGATED.search(evidence.partition('吸光度')[0]):
                continue
            if not re.search(rule['pattern'],evidence) and verb=='进行检测' and re.search(
                    r'波长|分光光度计|\d\s*nm',scope,re.I):
                trace.append(rule['id'])
                row['candidate_reason']='已找到读取吸光度的能力，但未明确检测指标，请核对是否测量吸光度'
                return [oid for oid in rule['operations'] if oid in names],[]
        if re.search(rule['pattern'],evidence):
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
    if verb in ('加入','补加') and not selected and not row.get('target'):
        obj = re.split('[，,；;。]|(?:直?至)(?=液面|液位|高度|半高)',text[row['offset']+len(verb):])[0].strip()
        if re.fullmatch(r'(?:蒸馏|去离子|纯|清|超纯)?水|(?:样品|待测|标准|缓冲)?(?:溶液|液体)',obj):
            row.update(target='liquid_dispenser.meta.dispense',evidence=obj,purpose='向指定容器中加液')
    if selected and 'target' not in row:
        trace.append(selected['id'])
    target_id = row.get('target',selected['operation'] if selected else None)
    if target_id and target_id not in names:
        return [],[]
    if row.get('placement_state'):
        states=operations[target_id]['inputs']['properties'].get('placement_state',{}).get('enum',[])
        if row['placement_state'] not in states:
            return [],[]
    label = names.get(target_id)
    suggestions = None
    # Exact registered readouts outrank the generic "读取" fallback (no candidates).
    if not label and verb in ('读取','测量','测定') and row['kind']=='动作':
        reading = measurement_scope(row)
        subject = re.fullmatch(r'(?:先|再|然后)?'+verb+r'\s*(.+?)\s*',reading)
        exact = [oid for oid,name in names.items() if subject and name=='读取'+subject[1]]
        if exact:
            return exact,exact if len(exact)==1 else []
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
        if re.search(r'收集(?:后续|随后流出的)?\s*\d+(?:\.\d+)?\s*ml\s*(?:的)?滤液',text,re.I):
            oid='filtration_station.meta.collect_volume'
            return ([oid],[oid]) if oid in names else ([],[])
    if verb=='称取' and re.search('样品|试样|干样',text) and re.search(r'称量|记录实际.*质量|称取约?\s*\d+(?:\.\d+)?\s*(?:[mkμµ]?g\b|[mkμµ]?g(?=样|试|干)|毫克|克)',scope,re.I):
        oid='robot.meta.read_balance_mass'
        return ([oid],[oid]) if oid in names else ([],[])
    if verb in ('干燥','复烘','烘干') and '烘箱' not in scope and not label:
        if re.search('复烘|烘干|℃|°C',text) and 'drying_oven.meta.start' in names:
            row['candidate_reason']='本步未明确使用的干燥设备，请核对是否使用烘箱'
            return ['drying_oven.meta.start'],[]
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
        if rule['trigger']==oid and len(re.findall(r'\d+\s*(?:℃|°C)',bath_temperature_text(text)))==1:
            trace.append(rule['id'])
            ids = [*rule['before'],oid]
            return (ids,ids) if all(k in names for k in ids) else ([],[])
    return choices,[oid]


def bath_temperature_text(text):
    """Only interpret bare 度 as Celsius for an explicit water bath setting."""
    return re.sub(r'(水浴(?:锅|槽)?(?:加热|预热|温度)(?:到|至|设为|设定为|设置为)?\s*\d+(?:\.\d+)?\s*)(?:摄氏)?度(?!角)',
                  r'\1℃',text)


def active_operations():
    base = json.loads((ROOT/'data/meta-operations.json').read_bytes())
    return {o['id']:o for o in base['meta_operations']+registry.published()['meta_operations']
            if o['status']!='disabled'}


def sentence_parts(flow, rows):
    """Freeze the semantic split before binding operations or consulting model choices."""
    steps={s['id']:dict(source=s['text'],actions=[]) for p in flow['phases'] for s in p['instructions']}
    owners={r['id']:r['step_id'] for r in rows}
    for row in rows:
        step=steps.get(row['step_id'])
        if step is None:
            continue
        if row.get('reference_to'):
            if row['verb']=='取样':
                step['sample_reference']=owners[row['reference_to']]
            continue
        if row.get('method_gap') and row['kind'] not in ('流程控制','非操作内容','数据记录'):
            step.setdefault('prerequisites',[]).append(row['method_gap'])
            step['unresolved_preparation']=True
            continue
        if row.get('preparation'):
            step.setdefault('prerequisites',[]).append(row['preparation']['text'])
        if row.get('control') and row['control']['type'] not in ('constraint','record'):
            step['actions'].append(dict(id=row['id'],action=row['control']['text'],verb=row['verb'],
                                        kind='流程控制',control=row['control']))
            continue
        if row.get('control'):
            step.setdefault('notes',[]).append(row['control']['text'])
            continue
        if row.get('criteria'):
            for i,item in enumerate(row['criteria']):
                step['actions'].append(dict(id=f"{row['id']}:check{i}",action='检查'+item,verb='检查',
                                            kind='流程控制' if row['kind']=='流程控制' else '判断条件',criterion=item,requirement_id=row['id']))
            continue
        if row['kind'] in ('非操作内容','流程控制','数据记录'):
            if row['kind']=='非操作内容' and classify(row['context'])=='注意要点':
                step['role']='注意要点'
            if row.get('completion'):
                cond=row['completion']
                step['actions'].append(dict(id=row['id'],kind='流程控制',verb=row['verb'],
                                            action=cond['text'],control=cond))
                continue
            if row.get('prerequisite') and not row.get('preparation'):
                step.setdefault('prerequisites',[]).append(row['prerequisite']['text'])
            if row.get('unresolved_preparation'):
                step['unresolved_preparation']=True
            if row['verb']=='判断或循环' and row.get('requires_feedback'):
                step['feedback_required']=True
            if row['verb']!='判断或循环':
                step.setdefault('notes',[]).append(row['verb'])
            continue
        part=dict(id=row['id'],action=row.get('display_verb',row['verb']),verb=row['verb'],kind=row['kind'])
        if row.get('series'):
            part.update(action=row['series']['text'],control=row['series'])
        if row.get('completion'):
            part['control']=row['completion']
            part['action']=row['completion']['text']
        if re.search(r'(绘制|建立|拟合)(标准|校准)曲线',row['verb']) and '回归' in step['source']:
            part['action']+='并拟合回归方程'
        if row.get('criterion'):
            part['criterion']=row['criterion']
        elif row['verb']=='搅拌均匀':
            part['action']='搅拌'
        elif row['verb']=='水浴加热' or (row['verb']=='预热' and '水浴' in step['source']):
            part['temperatures']=[q for q in row['quantities'] if '℃' in q or '°C' in q]
            source=bath_temperature_text(step['source'])
            temps=re.findall(r'\d+(?:\.\d+)?\s*(?:℃|°C)',source)
            if len(temps)==1 and not re.search(r'约|左右|范围|至少|不超过|上限|下限|±|\d\s*[-~～至]\s*\d|[<>≤≥]|-\d',source):
                part.update(action='启动水浴加热',verb='水浴加热',temperatures=temps)
                part['expected_operation']='water_bath.meta.start'
                if not any(a['verb']=='设置水浴温度' for a in step['actions']):
                    step['actions'].append(dict(id=row['id']+':temperature',action='设置水浴温度为'+temps[0],
                                                requirement_id=row['id'],expected_operation='water_bath.meta.set_temperature',
                                                verb='设置水浴温度',kind='动作',temperatures=temps))
                step.setdefault('quantities',[]).extend(temps)
        step['actions'].append(part)
        step['quantities']=list(dict.fromkeys(step.get('quantities',[])+row['quantities']))
    return steps


def match_document(flow, profile=''):
    operations = active_operations()
    names = {k:o['name'] for k,o in operations.items()}
    with closing(registry.db()) as conn:
        bindings = {r['key']:r for r in conn.execute('SELECT * FROM document_operation_bindings')}
    rows = extract(flow)
    scenario = KB.scenario(flow['name'])
    jobs = []
    calls = []
    matched_by_step = {}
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
            if row.get('criterion'):
                row['feedback'].update(criterion=row['criterion'],result=None,
                    basis='视觉观察接口，尚未获得实测结果' if visual else '等待实际读数')
            if row.get('criteria'):
                row['feedback']['checks']=[dict(criterion=c,result=None) for c in row['criteria']]
        choices,ids = options_for(row,names,operations,scenario)
        saved = bindings.get(binding_key(flow,row))
        if not row.get('method_gap') and not row.get('sequence') and saved and saved['operation_id'] in names and (
                (saved['reason']=='approved' and not row.get('criterion')) or saved['operation_id'] in choices):
            ids = [saved['operation_id']]
            row['decision']=saved['reason']
        elif profile and not ids and choices and row['kind']=='动作' and not row.get('candidate_reason'):
            jobs.append(row)
        prior = matched_by_step.setdefault(row['step_id'],set())
        if len(ids)>1 and any(r.startswith('compositions.') for r in row.get('rule_ids',[])):
            # Only omit inferred prerequisites; explicit repeated actions remain independent.
            ids = [oid for oid in ids[:-1] if oid not in prior] + ids[-1:]
        prior.update(ids)
        row.update(candidates=choices,operation_ids=ids)
    evidence.optical_readiness(rows,OTHER_OPTICS)
    split = sentence_parts(flow,rows)
    hints = {k:dict(name=o['name'],inputs=o.get('input_hint') or list(o['inputs'].get('properties',{})),
                    outputs=o.get('output_hint') or list(o['outputs'].get('properties',{})))
             for k,o in operations.items()}
    logs = decide(jobs,hints,profile) if jobs else []
    for row in jobs:
        if row.get('selected') and row['selected'] in row['candidates']:
            row.update(operation_ids=[row['selected']],decision='model')
    evidence.order_references(flow,rows)
    # Only close bounded runs on devices with a registered stop. Reuse an
    # explicit following stop rather than inserting a second device command.
    for index,row in enumerate(rows):
        ids=row['operation_ids']
        if not ids or row.get('completion',{}).get('type')!='duration':
            continue
        start=ids[-1]
        if start not in ('magnetic_stirrer.meta.start','drying_oven.meta.start',
                         'water_bath.meta.start','tube_mixer.meta.start'):
            continue
        stop=start.removesuffix('start')+'stop'
        following=next((r for r in rows[index+1:] if r['kind'] not in ('非操作内容','数据记录')),None)
        if stop in names and not (following and stop in following['operation_ids']):
            row['operation_ids']=[*ids,stop]
    for row in rows:
        if 'status' in row:
            continue
        ids = row['operation_ids']
        if not ids:
            internal = bool(row.get('method_gap') or row['candidates'] or row['kind']=='待识别')
            row['status']='需要确认' if internal else '能力缺失'
            row['resolution']='internal' if internal else 'capability_gap'
            row['reason']=row.get('method_gap') or (
                row.get('candidate_reason','已有相近操作，需确认能否返回所需结果') if row['candidates'] else
                '原文未拆出明确动作，需核对操作范围' if row['kind']=='待识别' else '未找到匹配的单步能力')
            if internal:
                continue
            row['proposal']=dict(title=('判断' if row.get('feedback') else '')+row['verb'],
                                 inputs='样品图像' if row['kind']=='视觉观察' else '',
                                 outcome='满足、不满足或无法判断' if row.get('feedback') else '')
        else:
            row['status']='组合匹配' if len(ids)>1 else '直接匹配'
            for i,oid in enumerate(ids,1):
                calls.append(dict(id=f"{row['id']}.{i}",phase_id=row['phase'],step_id=row['step_id'],
                                  label=names[oid] if oid.endswith('.stop') else row.get('display_verb',row['verb']),
                                  kind='action',operation_id=oid))
                if oid=='robot.meta.inspect_sample_appearance' and row.get('criterion'):
                    calls[-1]['arguments'] = {'inspection_item':row['criterion']}
                if oid=='robot.meta.place_vessel_lid' and row.get('placement_state'):
                    calls[-1]['arguments'] = {'placement_state':row['placement_state']}
    return dict(name=flow['name'],version=flow['version'],profile=profile or 'local',
                matching_version=MATCH_VERSION,rules_sha256=RULE_HASH,knowledge_sha256=KB.digest,knowledge_sources=KB.sources,
                scenario=KB.scenarios.get(flow['name']),
                sentence_parts=split,requirements=rows,calls=calls,model_checks=logs,catalog=names,execution_allowed=False)
