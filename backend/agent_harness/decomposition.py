"""Compare source instructions with their semantic parts, independently of C2 availability."""
import re
from collections import defaultdict

from .contracts import AgentResponse
from ..document_conditions import conditions
from ..workflow_docs.evidence import SOLVENT_PREPARATION


OPTIONS = {
    'pass': '原意一致', 'missing': '漏掉原文要求', 'extra': '多出无依据的操作',
    'duplicate': '重复执行', 'object': '动作或对象不符', 'condition': '条件或用量不符',
    'order': '句内顺序不符', 'unknown': '依据不足',
}

def inspect_sentence(text, actions, linked, reference):
    """Check explicit action/observation pairs independently of the matcher and model."""
    errors = []
    if not text or re.search('无需|禁止|不必|不得|不需要|未要求',text):
        return errors
    def position(pattern):
        return next((i for i,a in enumerate(actions) if re.search(pattern,a['verb'])),None)
    meaning='；'.join(a['action']+a.get('criterion','') for a in actions)
    for material in re.findall(r'(?:^|[，,；;])\s*取(?:用)?\s*([^\d，,；;。]{0,20}(?:标准品|母液|原液))'
                               r'\s*[，,；;]\s*(?:用|以|使用|采用)[^，,；;。]+?(?:配制|制备)',text):
        if not any(material in a['action'] and a['verb'] in ('取用','取','移取','称取','加入') for a in actions):
            errors.append('缺少取用'+material+'的步骤。')
    additions=[a for a in actions if a['verb']=='加入']
    for match in SOLVENT_PREPARATION.finditer(text):
        if match['verb'] not in ('配制','制备') or re.match(r'[，,]\s*(?:加入|移取|取用|称取|补加|量取)',text[match.end():]):
            continue
        product=match['product']
        label='空白对照液' if '空白' in product else '标准液' if '标准' in product else product
        prep=next((a for a in additions if label in a['action'] and match['solvent'] in a['action']),None)
        if not prep:
            errors.append('缺少配制'+label+'时加入'+match['solvent']+'的步骤。')
            continue
        additions.remove(prep)
        if re.search('系列|不同浓度|各浓度',product) and prep.get('control',{}).get('type')!='for_each':
            errors.append('只保留了加液，未区分各浓度'+label+'的配制。')
    remaining=list(actions)
    for _,expected in conditions(text):
        match=next((a for a in remaining if a.get('control')==expected and
                    (expected['type']!='duration' or a['verb'] in (expected['verb'],'水浴加热')
                     and a['verb'].endswith(expected['verb']))),None)
        if match is None:
            errors.append('分解后未保留要求：'+expected['text']+'。')
        else:
            remaining.remove(match)
    scope=re.search(r'[一二三四五六七八九十百两\d]+\s*(?:份(?:独立)?平行样|个工位|个通道|组平行样|个样品|支试管)',text)
    if scope and not actions and re.search('准备|制备|分装|安装|处理|取样',text):
        errors.append(f'原文要求处理“{scope[0]}”，拆分后只有说明，没有对应动作或分组。')
    if (re.search('加入|补加|注入|灌入|加液',text)
            and re.search(r'(?:至|直到|达到)[^，；。]{0,16}(?:高度|液面|液位|刻度|一半|半满)',text)
            and not re.search('液面|液位|高度|刻度|半满|定容',meaning)):
        errors.append('只拆出了加液动作，缺少判断液面何时达到指定位置的步骤。')
    targets=re.findall(r'是否([^，。；、？和及]{1,16})',text)
    if len(targets)>1 and len(actions)<len(targets) and not all(t in meaning for t in targets):
        errors.append('原文要求分别检查“'+'”、“'.join(targets[:5])+'”，拆分后未区分这些判断条件。')
    clear=next((i for i,a in enumerate(actions) if '清澈' in a.get('criterion','')),None)
    even=next((i for i,a in enumerate(actions) if '均匀' in a.get('criterion','')),None)
    stir=position('^搅拌')
    needs_clear=re.search(r'(?:观察|加热|至)[^，；。]{0,10}清澈',text)
    needs_even=re.search(r'(?:搅拌|混合)(?:使其|至|到)?(?:充分)?均匀',text)
    if needs_clear and clear is None:
        errors.append('缺少检查样品是否清澈的步骤。')
    if needs_even:
        if even is None:
            errors.append('缺少检查混合后外观是否均匀的步骤。')
        if '搅拌' in needs_even[0] and stir is None:
            errors.append('缺少搅拌动作，观察外观不能代替搅拌。')
        if even is not None and stir is not None and even < stir:
            errors.append('应先搅拌，再检查外观是否均匀。')
        if needs_clear and needs_clear.start()<needs_even.start() and clear is not None and stir is not None and clear>stir:
            errors.append('原文要求先确认清澈，再开始搅拌。')
    temperatures=re.findall(r'(-?\d+(?:\.\d+)?)\s*(?:℃|°C)',text)
    if len(temperatures)==1 and '水浴' in text and re.search('加热|预热',text) and '停止' not in text:
        bath=position('水浴加热')
        if bath is None:
            errors.append('缺少水浴加热的步骤。')
        else:
            setting=position('设置水浴温度')
            if setting is None or setting>=bath:
                errors.append('启动水浴加热前缺少设置温度的步骤。')
            elif actions[setting].get('temperatures') and not any(
                    re.fullmatch(re.escape(temperatures[0])+r'\s*(?:℃|°C)',v) for v in actions[setting]['temperatures']):
                errors.append(f'设置的水浴温度与原文 {temperatures[0]}℃ 不符。')
            values=actions[bath].get('temperatures',[])
            if not any(re.fullmatch(re.escape(temperatures[0])+r'\s*(?:℃|°C)',v) for v in values):
                errors.append(f'原文要求水浴 {temperatures[0]}℃，拆分后温度不一致或已遗漏。')
            if clear is not None and needs_clear and clear<bath:
                errors.append('应先水浴加热，再检查样品是否清澈。')
    if reference:
        count=sum(a['verb'] in ('取样','取合适','取适量') for a in actions+linked)
        if count!=1:
            errors.append(f'取样与 {reference} 指的是同一次操作，当前共安排了 {count} 次。')
    return errors


def contract(context):
    wf=context['workflow']
    doc=wf.get('source_type')=='workflow_document'
    groups=defaultdict(list)
    for node in wf['nodes']:
        groups[node.get('step_id') if doc else node.get('phase_id')].append(node)
    if doc:
        sources=wf.get('sentence_parts',{})
    else:
        # No uploaded sentences: use the registered stage, never invent source text.
        sources={p['id']:dict(source=p['label']+'：'+(p.get('diagram',{}).get('subtitle') or ''),
                              actions=[dict(action=n['label'],kind=n['kind']) for n in groups[p['id']]])
                 for p in context['scenario']['phases']}
    questions=[]
    for key,source in sources.items():
        text=source['source']
        actions=source['actions']
        reference=source.get('sample_reference')
        linked=sources.get(reference,{}).get('actions',[])
        # Registered labels describe already decomposed nodes. Compare the signed
        # definition directly instead of parsing a guard as a new instruction.
        registered=source.get('registered') if wf.get('scenario_id') else None
        if registered:
            errors=[]
            calls=groups[key]
            expected=actions[0]
            if (len(calls)!=1 or calls[0]['id']!=registered['id'] or calls[0]['label']!=text
                    or calls[0].get('source_kind',calls[0]['kind'])!=registered['kind']
                    or (expected.get('expected_operation') and calls[0]['kind']!='action')
                    or calls[0].get('operation_id')!=expected.get('expected_operation')):
                errors.append('此步骤与登记的节点或元操作不一致。')
        else:
            explanation=source.get('role')=='注意要点' and not actions and not any(n['kind']=='action' for n in groups[key])
            errors=inspect_sentence(text,actions,linked,reference) if doc and not explanation else []
        if doc and not registered and re.search(r'重复|循环|相邻两次',text) and re.search(r'直到|直至|至相邻|至少\d+次',text):
            if not source.get('feedback_required') and not any(a['kind']=='状态反馈' for a in actions):
                errors.append('原文有重复操作的结束条件，拆分后没有对应的判断或反馈。')
        uncertain=(not text or not (actions or source.get('notes'))
                   or (source.get('unresolved_preparation') and not actions)
                   or '待识别操作' in source.get('notes',[]) or any(a['kind']=='待识别' for a in actions))
        choices=['unknown'] if uncertain and not errors else OPTIONS
        questions.append(dict(id='source:'+key,step=key,**source,linked_actions=linked,errors=errors,
                              node_ids=[n['id'] for n in groups[key]],
                              choices=[dict(id=k,label=OPTIONS[k]) for k in choices],allowed_issue_ids=[]))
    if not questions:
        questions=[dict(id='source:none',step='整体流程',source='',actions=[],errors=[],node_ids=[],
                        choices=[dict(id='unknown',label=OPTIONS['unknown'])],allowed_issue_ids=[])]
    return dict(document=doc,questions=questions,issues=[],views=[],parameter_markers={},
                notice='逐条对照 source 和 actions。notes 是说明或流程控制。linked_actions 是同一次取样的后续明细，不是新增操作。'
                       'prerequisites 为明确保留的前提，不是遗漏，也不代表已经完成；配方未提供不要求编造配制动作。'
                       '只比较原文明确的要求。原文未给的参数、配方和设备选择不影响一致性，已保留取用对象、配制范围和明确动作即可通过。'
                       '数量出现在quantities中不代表已经落实；核对对应动作的control中是否保留持续时间、去向和循环终点。'
                       '不检查能力库。判断遗漏、多余、重复、对象、条件和句内顺序。只选给定项，issue_ids 和 views 留空。')


def report(selection, contract):
    answers={d.question_id:d for d in selection.decisions}
    checks,findings=[],[]
    for q in contract['questions']:
        d=answers[q['id']]
        if d.choice_id not in {c['id'] for c in q['choices']} or d.issue_ids or selection.views:
            raise ValueError('分解校验只能逐句选择规定结论，不允许附加问题或流程图')
        verdict='fail' if q['errors'] or d.choice_id not in ('pass','unknown') else d.choice_id
        ids=q['node_ids']
        reason='；'.join(q['errors']) or OPTIONS[d.choice_id]
        if verdict=='unknown' and '待识别操作' in q.get('notes',[]):
            reason='原文尚未识别为具体动作或操作条件，无法确认是否已保留。'
        if not q['errors'] and not q['actions'] and q.get('prerequisites') and d.choice_id in ('missing','unknown'):
            # A prerequisite preserves the request, not its implementation or completion.
            verdict='unknown'
            reason='已作为前提保留：'+'、'.join(q['prerequisites'])[:200]+'。原文未给出完整做法，无法判断是否还需拆分。'
        checks.append(dict(rule_id=q['id'],verdict=verdict,step_ids=ids,note=reason))
        if verdict!='pass':
            actual=' → '.join([*q.get('prerequisites',[]),*(a['action'] for a in q['actions'])])
            findings.append(dict(category='decomposition',step_ids=ids[:30],title=q['step']+' · '+('分解不一致' if verdict=='fail' else '依据不足'),
                                 description=f"{reason} 原文：{q['source'] or '未提供'}"[:400],
                                 suggestion=('当前拆分：'+(actual or '尚无对应操作'))[:300]))
    verdict=next((v for v in ('fail','unknown') if any(c['verdict']==v for c in checks)),'pass')
    summary=f"核对了 {len(checks)} 条原文与拆分结果。" if contract['document'] else f"按登记模板核对了 {len(checks)} 个阶段。"
    return AgentResponse.model_validate(dict(verdict=verdict,summary=summary+('未发现差异。' if not findings else ''),
                                             checks=checks,findings=findings))
