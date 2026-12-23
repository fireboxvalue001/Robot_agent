"""Review document dependencies without changing the archived order or the editor."""
from collections import defaultdict


def order_evidence(phases):
    producers = defaultdict(list)
    for phase in phases:
        product = phase.get('output', '').strip()
        if product and len(product) >= 2 and not any(x in product for x in ('待确认','未明确','待填写','未提供')):
            producers[product].append(phase['id'])
    rows = []
    for phase in phases:
        pid = phase['id']
        source = phase.get('dependency_source') or (
            'unspecified' if phase.get('prior_note') == '前序关系待核对' else 'document')
        prior = list(phase['requires'])
        products = {link['phase']:link['output'] for link in phase.get('input_links', [])}
        inputs = phase.get('inputs', [])
        if source == 'unspecified':
            for item in inputs:
                providers = [k for k in producers[item.strip()] if k != pid]
                if len(providers) == 1:
                    products[providers[0]] = item
            prior = list(dict.fromkeys([*prior, *products]))
        rows.append(dict(id=pid, title=phase['title'][:90], inputs=inputs, output=phase.get('output',''),
                         requires=prior, products=products, source=source))
    return rows


def finding(plan, row, title, description, suggestion, category='dependency'):
    phases = {p['id'] for p in plan['phases'] if p['source_phase'] == row['id']}
    ids = [n['id'] for n in plan['nodes'] if n['phase_id'] in phases]
    return dict(category=category, step_ids=ids[:1], title=title, description=description,
                suggestion=suggestion)


def conflicts(plan):
    steps = {p['id']:p for p in plan['order_evidence']}
    seen = set()
    issues = []
    for pid, row in steps.items():
        for prev in row['requires']:
            if prev in seen:
                continue
            name = f"{pid}「{row['title']}」"
            if prev not in steps:
                item = finding(plan,row,f'{pid} 缺少前序步骤',
                               f'{name} 要先完成 {prev}，但流程中没有这一步。',
                               f'请核对引用的编号，或补回 {prev}。')
            else:
                before = f"{prev}「{steps[prev]['title']}」"
                product = row['products'].get(prev,'')[:60]
                need = f'需要 {before} 得到的“{product}”' if product else f'需要先完成 {before}'
                item = finding(plan,row,f'{prev} 应在 {pid} 之前',
                               f'{name}{need}，当前顺序相反。',
                               f'请先完成 {before}，再进行 {pid}。','order')
            issues.append(dict(code='DOCUMENT_ORDER', message=item['description'], finding=item))
        seen.add(pid)
    return issues


def questions(rows):
    result = []
    for row in rows:
        if row['source'] != 'unspecified' or row['requires']:
            continue
        pid = row['id']
        candidates = [p['id'] for p in rows if p['id'] != pid]
        choices = [dict(id='unknown',label='无法确定所需材料或结果来自哪一步'),
                   dict(id='independent',label='只需要初始材料或已有资料，可以独立开始')]
        if candidates:
            choices.append(dict(id='depends',label='需要其他步骤的结果，在 issue_ids 中选出必要前序编号'))
        result.append(dict(id='prior:'+pid, target=pid, choices=choices, allowed_issue_ids=candidates,
                           rule=f"{pid}「{row['title']}」开始前需要哪些步骤的结果？"))
    return result


def assess(plan, selections):
    rows = plan['order_evidence']
    rank = {r['id']:i for i,r in enumerate(rows)}
    findings, inferred = [], []
    for row in rows:
        pid = row['id']
        choice = selections.get(pid)
        if not choice:
            continue
        label = f"{pid}「{row['title']}」"
        if choice.choice_id == 'unknown':
            inputs = '、'.join(row['inputs'])[:70] or '材料或数据'
            candidates = [r['id'] for r in rows if r is not row and r['output'] and r['output'] in row['inputs']]
            hint = '请确认使用的是哪一步的结果：'+'、'.join(candidates[:8])+'。' if candidates else (
                f'请核对{inputs}是事先准备好的，还是由其他步骤提供。')
            findings.append(finding(plan,row,f'{pid} 的输入来源尚不明确',
                f'文档没有说明{label}使用的{inputs}来自哪里。', hint))
        elif choice.choice_id == 'depends':
            later = [k for k in choice.issue_ids if rank[k] > rank[pid]]
            if later:
                source = '、'.join(later[:6])
                findings.append(finding(plan,row,f'{pid} 的先后关系需核对',
                    f'{label}可能需要后面 {source} 的结果，但文档没有明确说明。',
                    f'请核对 {pid} 是否必须使用 {source} 的结果，再决定是否调整顺序。'))
            else:
                inferred.append(pid+' 需要先完成 '+'、'.join(choice.issue_ids))
        else:
            inferred.append(pid+' 可独立开始')
    return findings, inferred
