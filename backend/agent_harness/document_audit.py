"""Bounded, source-linked review of a document plan. Never modify the plan."""
import re
from collections import defaultdict
from ..document_conditions import conditions


TOPICS = {
    'ordering': {
        'reverse': ('可能先使用了后续步骤的结果', '按当前顺序成对列出使用步骤、提供结果的步骤。仅选有明确依赖的步骤。'),
        'prior_missing': ('前置步骤可能遗漏', '只选有明确前提、但本流程没有提供该前提的步骤。不检查外部准备。'),
        'loop': ('操作完成条件需核对', '核对启动、持续时间、结束及循环次数，按节点control和反馈判断，不检查设备配置。'),
    },
    'visualization': {
        'title': ('小标题与操作可能不符', '只选小标题和说明的动作、对象明确矛盾的步骤。沿用阶段名称、省略上下文已说明的对象均不算矛盾。'),
        'condition': ('流程图可能遗漏或改变了条件', '对照原句核对关键用量、终点或限制。合并表达不算遗漏。'),
        'clarity': ('操作说明可能不够清楚', '只选读者无法辨认操作或对象的语句，不要求补入原文未提到的内容。'),
    },
}


SUGGESTIONS = {
    'title': '请核对标题与实际操作是否一致，尤其注意动作和操作对象。',
    'condition': '请核对用量、终点和限制是否完整保留在对应步骤中。',
    'clarity': '请结合上下文写清对什么对象做什么操作。',
    'prior_missing': '请核对本步所需材料或数据是否由前面步骤提供。',
    'loop': '请核对操作的持续时间、完成反馈和循环退出条件。',
}


def questions(plan, role):
    ids = [p['id'] for p in plan['phases']]
    for topic, (title, rule) in TOPICS[role].items():
        if topic == 'reverse' and len(ids) < 2:
            continue
        yield dict(id='audit:'+topic, topic=topic, rule=title+'。'+rule,
                   choices=[dict(id='pass', label='未发现问题，issue_ids 为空'),
                            dict(id='review', label='需核对，issue_ids 只填对应的图中步骤编号')],
                   allowed_issue_ids=ids)


def review(plan, role, selections):
    """Only reproducible discrepancies fail. A model suspicion alone is not proof."""
    phases = {p['id']:p for p in plan['phases']}
    rank = {key:i for i,key in enumerate(phases)}
    nodes = defaultdict(list)
    for n in plan['nodes']:
        nodes[n['phase_id']].append(n)
    errors, pending, seen = [], [], set()

    def add(topic, keys, title, description, suggestion, definite=True):
        marker = (topic, tuple(keys))
        if marker in seen:
            return
        seen.add(marker)
        ids = ([n['id'] for n in plan['nodes'] if n.get('step_id') in keys] if topic=='restriction'
               else [n['id'] for k in keys for n in nodes[k]])
        target = errors if definite else pending
        target.append(dict(category='order' if role=='ordering' else 'visualization',
                           step_ids=ids[:30], title=title[:80], description=description[:400],
                           suggestion=suggestion[:300]))

    if role == 'ordering':
        by_sentence=defaultdict(list)
        for index,node in enumerate(plan['nodes']):
            by_sentence[node.get('step_id')].append((index,node))
        for sid,part in plan.get('sentence_parts',{}).items():
            available=by_sentence[sid].copy()
            registered=part.get('registered') if plan.get('scenario_id') else None
            if registered:
                if (len(available)!=1 or available[0][0]!=registered['index']
                        or available[0][1]['id']!=registered['id']
                        or available[0][1].get('routes')!=registered['routes']):
                    add('registered',[sid],sid+' 登记流程发生变化','节点顺序或分支与登记场景不符。',
                        '请核对登记流程的顺序和各分支出口。')
                continue
            for pos,expected in conditions(part['source']):
                match=next((pair for pair in available if pair[1].get('control')==expected),None)
                key=next((p['id'] for p in phases.values() if p.get('document_step_id')==sid),sid)
                issue=''
                if not match:
                    issue='编排中没有保留这项要求'
                else:
                    available.remove(match)
                    index,node=match
                    key=node['phase_id']
                    owner=node.get('requirement_id')
                    related=[(i,n) for i,n in by_sentence[sid] if n.get('requirement_id')==owner]
                    actions=[(i,n.get('operation_id') or '') for i,n in related if n['kind']=='action']
                    if expected['type']=='destination':
                        if node.get('operation_id')!='filtration_station.meta.collect_volume':
                            issue='未将弃去的滤液分流到废液容器'
                    elif node['kind']!='guard':
                        issue='结束要求只是说明，没有对应的判断'
                    elif expected['type']=='cycles':
                        if (owner not in node.get('requires_feedback',[]) or
                                not any(i<index and op.endswith('.monitor_reflux') for i,op in actions)):
                            issue='循环结束前没有取得对应的完整循环计数'
                    elif expected['verb'] in ('冷却','静置'):
                        if any(i<index and n.get('operation_id')=='robot.meta.read_balance_mass'
                               for i,n in by_sentence[sid]) and re.search('后称量|后称重',part['source'][pos:]):
                            issue='还没等到规定时间就进行了称量'
                    else:
                        starts=[(i,op) for i,op in actions if op.endswith('.start')]
                        if not actions or index<=actions[0][0] or owner not in node.get('requires_feedback',[]):
                            issue='计时前没有对应的操作或启动反馈'
                        elif starts:
                            start,op=starts[0]
                            following=next((n for n in plan['nodes'][index+1:] if n['kind']=='action'),{})
                            if (not start<index or any(n['kind']=='action' for n in plan['nodes'][start+1:index])
                                    or following.get('operation_id')!=op.removesuffix('start')+'stop'):
                                issue='启动、计时和停止的顺序不完整'
                if issue:
                    add(f'control:{sid}:{pos}',[key],f'{sid} {issue}',expected['text']+'。'+issue+'。',
                        '核对该步骤的操作对象和完成条件，满足要求后再进入下一步。')
        # Compare actual calls within one stage and device, not words in a heading.
        reads, prepared = {}, set()
        for key, phase in phases.items():
            for n in nodes[key]:
                device, _, action = (n.get('operation_id') or '').rpartition('.')
                group = phase['source_phase'], device
                if action == 'read_absorbance' and group not in prepared:
                    reads.setdefault(group, key)
                if action == 'set_blank':
                    prepared.add(group)
                    if group in reads:
                        prev = reads.pop(group)
                        add('reverse',[prev,key],f'{prev} 先读数，{key} 才设置参比',
                            f'{prev} 已读取吸光度，但本阶段的空白参比排在读数之后（{key}）。',
                            '核对这次测量使用的参比。若用于本次读数，应先设置参比再读取吸光度。')
    else:
        displayed = defaultdict(str)
        for key, phase in phases.items():
            title, body = phase['label'], phase['subtitle']
            displayed[phase['source_phase']] += body+'。'
            opposite = re.search(r'(停止|关闭|暂停|终止)(?:进行)?(加热|搅拌|冷却|振荡|计时|供水)', body)
            if ((opposite and title.startswith(opposite[2])) or
                    (title!=phase['source_title'] and title.startswith('称量') and '称量瓶' in body
                     and not re.search('称量(?!瓶)|称重|称取',body))):
                add('title',[key],key+' 小标题与操作不符',f'标题是“{title}”，实际说明是“{body}”。',
                    '请按说明中的实际动作命名，区分操作、器具名称和停止指令。')
        for sid, part in plan['sentence_parts'].items():
            source = part['source'].strip('。； ')
            group = sid.split('.')[0]
            if not part['actions'] and re.search(r'不得|严禁|禁止|不允许|不可超过',source):
                compact = re.sub(r'[\s，。；、]', '', displayed[group])
                if re.sub(r'[\s，。；、]', '', source) not in compact:
                    add('restriction',[sid],sid+' 原文限制未在图中找到',f'原文要求：“{source}”。',
                        '核对该限制是否已换一种说法展示；若未展示，请写在相关操作旁。',
                        not re.search('不得|严禁|禁止|不允许|不可|不能|上限',displayed[group]))

    repeated_titles = defaultdict(list)
    for topic, refs in selections.items():
        title, _ = TOPICS[role][topic]
        if topic == 'reverse':
            if len(refs)%2:
                raise ValueError('顺序核对需成对选择使用步骤和后续来源')
            for first, later in zip(refs[::2],refs[1::2]):
                if rank[first]>=rank[later]:
                    raise ValueError('顺序问题必须先列当前步骤，再列排在后面的来源')
                add(topic,[first,later],f'{first} 与 {later} 的顺序需核对',
                    f'“{phases[first]["subtitle"]}”可能依赖后面的“{phases[later]["subtitle"]}”。',
                    '核对前一步是否确实需要后一步的结果，不能只按相邻位置调整。',False)
            continue
        for key in refs:
            phase = phases[key]
            sid = phase.get('document_step_id',key)
            text = plan['sentence_parts'].get(sid,{}).get('source','')
            if topic=='title':
                if (topic,(key,)) in seen:
                    continue
                # A generic object omitted from the instruction is not a contradiction.
                verb = phase['label'].removesuffix('样品')
                if phase['label']==phase['source_title'] or (verb and
                        verb in phase['subtitle'] and
                        '样品' in phase['source_title']):
                    continue
                repeated_titles[phase['label']].append(key)
                continue
            add(topic,[key],key+' '+title,f'“{phase["label"]}”：{phase["subtitle"]}。原文 {sid}：{text}',
                SUGGESTIONS[topic],False)
    for label, keys in repeated_titles.items():
        for start in range(0,len(keys),12):
            batch=keys[start:start+12]
            add('title',batch,'请核对小标题“'+label+'”',
                '、'.join(batch)+' 使用了这个标题。对应说明：'+'；'.join(phases[k]['subtitle'] for k in batch),
                SUGGESTIONS['title'],False)
    return errors, pending
