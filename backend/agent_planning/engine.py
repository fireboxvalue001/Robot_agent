import copy
import re
from graphlib import CycleError, TopologicalSorter

from ..agent_harness.checks import BRANCHES, hard_checks
from ..agent_harness.knowledge import digest, runtime_rules, source_scenario
from ..planner.conditional import validate_workflow
from ..planner.scenarios import ROOT, local_json
from .contracts import Candidate
from .constraints import dependency_options, issue_options, patch_options, presentation_options

def _policy(root, scenario_id):
    bundle = runtime_rules(root, scenario_id)
    # New agent constraints are runtime evidence, not another rule copy.
    authority = next(s for s in bundle['sources'] if s['id'] == 'PROJECT')
    section = ''
    for line in authority['content'].splitlines():
        heading = re.match(r'^#{2,3} (\d+(?:\.\d+)?)\.?\s', line)
        if heading:
            section = heading[1]
        item = re.match(r'^(\d+)\. (.+)', line)
        if item and section.startswith('7.'):
            bundle['rules'].append({'id': f'PROJECT.{section}.{item[1]}', 'text': item[2],
                                    'source_id': 'PROJECT', 'scope': 'agent_constraints'})
    return bundle


def context_for(request, root=ROOT):
    source = source_scenario(request.workflow, root)
    library = local_json(root, 'data/meta-operations.json', 'data')
    audit = hard_checks(request.workflow, library, source, root)
    if audit['issues']:
        raise ValueError('当前输入与登记场景不一致，请先生成该场景的完整条件草案；不把修改后的卡片或未知图当作规划依据。')
    operations = {o['id']: o for o in library['meta_operations']}
    seed = copy.deepcopy(request.workflow)
    seed['phases'] = copy.deepcopy(source['phases'])
    seed['entry'] = source['entry']
    seed['nodes'] = copy.deepcopy(source['nodes'])
    for node in seed['nodes']:
        node['arguments'] = copy.deepcopy(node.get('input_bindings', {k: {'parameter_ref': k} for k in node.get('requires', [])}))
        absent = any(k not in seed['parameters'] for k in node.get('requires', []))
        node.update(status='needs_input' if absent else 'covered', reason='候选规划，尚未执行')
        op = operations.get(node.get('operation_id'))
        if op:
            node.update(operation_version=op['version'], operation_name=op['name'])
    seed['execution_allowed'] = False
    if seed.get('readiness'):
        seed['readiness'].update(execution_ready=False, draft_ready=False)
    slots = {}
    for node in seed['nodes']:
        if not node.get('operation_id'):
            continue
        op = operations.get(node['operation_id'])
        choices = []
        if op and op['status'] != 'disabled':
            choices = [op['id']] + sorted(o['id'] for o in operations.values()
                if o['id'] != op['id'] and o['status'] != 'disabled' and
                o['category'] == op['category'] and o.get('instrument_id') == op.get('instrument_id') and
                o['inputs'] == op['inputs'] and o['outputs'] == op['outputs'])
        slots[node['id']] = {'id': node['id'], 'phase_id': node['phase_id'],
            'label': node.get('display', {}).get('title', node['label']), 'registered_operation': node['operation_id'],
            'operation_choices': choices if node['kind'] in {'action', 'compute'} else choices[:1],
            'protected': node['kind'] not in {'action', 'compute'},
            'bindings': node['arguments'], 'data_refs': node.get('data_refs', [])}
    goals = [{'id': p['id'], 'label': p['label'], 'action_ids': [s['id'] for s in slots.values() if s['phase_id'] == p['id']]}
             for p in source['phases'] if any(s['phase_id'] == p['id'] for s in slots.values())]
    # Only contiguous action runs may be rewired. Guards and branch/loop contracts stay protected.
    incoming = {id_: set() for id_ in slots}
    for n in seed['nodes']:
        for key in BRANCHES:
            if n.get(key) in incoming:
                incoming[n[key]].add(n['id'])
    consumed, runs = set(), []
    for id_, slot in slots.items():
        if id_ in consumed:
            continue
        run, current = [], id_
        while current in slots and current not in consumed:
            run.append(current)
            consumed.add(current)
            n = next(n for n in seed['nodes'] if n['id'] == current)
            following = n.get('next')
            if slots[current]['protected'] or following not in slots or slots[following]['protected'] or slots[following]['phase_id'] != slot['phase_id'] or incoming[following] != {current}:
                break
            current = following
        runs.append(run)
    policy = _policy(root, seed['scenario_id'])
    return {'task': request.task, 'baseline': copy.deepcopy(request.workflow), 'seed': seed,
        'source': source, 'library': library, 'policy': policy, 'slots': slots, 'goals': goals,
        'reorder_groups': runs, 'max_candidates': request.max_candidates,
        'limits': {'model_attempts_per_stage': 2, 'candidate_count': request.max_candidates,
                   'note': '模板是登记参考，不是已批准实验方法；接口相同不等于操作可替代，替代项仍须确认。'},
        'dependency_options': dependency_options(seed, slots),
        'engine_version': '2.0.0', 'execution_allowed': False}


def build_candidate(proposal, context):
    slots = context['slots']
    goal_ids = {g['id'] for g in context['goals']}
    calls = proposal.calls
    selected = {c.template_id: c for c in calls}
    if len(selected) != len(calls) or len(set(proposal.goal_ids)) != len(proposal.goal_ids):
        raise ValueError('目标和调用实例不能重复；重复元操作须使用各自已登记的对象调用实例。')
    if not set(proposal.goal_ids) <= goal_ids or not set(selected) <= slots.keys():
        raise ValueError('目标或调用模板不在本次登记范围中。')
    if any(slot['protected'] and id_ not in selected for id_, slot in slots.items()):
        raise ValueError('受监控保持等复合保护调用必须完整保留，不能作为普通动作省略或绕过。')
    for id_, call in selected.items():
        if call.operation_id not in slots[id_]['operation_choices']:
            raise ValueError('操作不属于该调用的有限候选；可检索其他已登记调用模板，但不能编造操作或参数。')
    predecessors = {id_: set() for id_ in selected}
    allowed_dependencies = [{k: r[k] for k in ('before', 'after', 'evidence_ref')}
                            for r in context['dependency_options']]
    for dep in proposal.dependencies:
        if dep.before not in selected or dep.after not in selected or dep.model_dump() not in allowed_dependencies:
            raise ValueError('依赖只能选择dependency_options中的完整关系；通用条款不能证明实验先后要求。')
        predecessors[dep.after].add(dep.before)
    try:
        tuple(TopologicalSorter(predecessors).static_order())
    except CycleError:
        raise ValueError('候选依赖形成无界循环；只能保留已有受保护的条件循环。') from None
    result = copy.deepcopy(context['seed'])
    nodes = {n['id']: n for n in result['nodes']}
    issues = []
    for id_ in slots:
        node = nodes[id_]
        call = selected.get(id_)
        if not call:
            issues.append({'type': 'missing_step', 'step_ids': [id_], 'message': '未覆盖操作：' + slots[id_]['label']})
            node.update(kind='wait', status='unsupported', reason='该调用未被候选方案覆盖，不能视为已完成。', arguments={}, outputs=[])
            for key in ('operation_id', 'operation_name', 'operation_version', 'capability_ref'):
                node.pop(key, None)
            node['label'] = '待确认：' + slots[id_]['label']
        elif call.operation_id != slots[id_]['registered_operation']:
            op = next(o for o in context['library']['meta_operations'] if o['id'] == call.operation_id)
            node.update(operation_id=op['id'], operation_name=op['name'], operation_version=op['version'],
                        status='unsupported', reason='接口兼容的替代建议尚未获准，不能视为方法等价。')
            issues.append({'type': 'capability_gap', 'step_ids': [id_], 'message': '替代操作需确认：' + op['name']})
    missing_goals = goal_ids - set(proposal.goal_ids)
    for goal in context['goals']:
        if goal['id'] in missing_goals:
            issues.append({'type': 'scope_mismatch', 'step_ids': goal['action_ids'], 'message': '尚未覆盖任务目标：' + goal['label']})
    if any(slots[id_]['phase_id'] not in proposal.goal_ids for id_ in selected):
        issues.append({'type': 'scope_mismatch', 'step_ids': [], 'message': '选入的操作与声明目标不一致。'})
    positions = {c.template_id: i for i, c in enumerate(calls)}
    rewired = []
    for run in context['reorder_groups']:
        ordered = sorted((id_ for id_ in run if id_ in selected), key=positions.get) + [id_ for id_ in run if id_ not in selected]
        if ordered == run:
            continue
        tail = nodes[run[-1]].get('next')
        for n in result['nodes']:
            if n['id'] not in run:
                for branch in BRANCHES:
                    if n.get(branch) == run[0]:
                        n[branch] = ordered[0]
        for index, id_ in enumerate(ordered):
            if index + 1 < len(ordered):
                nodes[id_]['next'] = ordered[index + 1]
            elif tail:
                nodes[id_]['next'] = tail
            else:
                nodes[id_].pop('next', None)
        rewired.append({'from': run, 'to': ordered})
    # A requested order cannot silently be presented as applied across protected guards.
    group_of = {id_: i for i, group in enumerate(context['reorder_groups']) for id_ in group}
    cross_order = [group_of[c.template_id] for c in calls]
    if cross_order != sorted(cross_order):
        issues.append({'type': 'wrong_order', 'step_ids': [c.template_id for c in calls],
                       'message': '跨保护段的排序建议尚未落实；本版本不会自动移动判断、循环或异常保护。'})
    errors = validate_workflow(result, {o['id']: o for o in context['library']['meta_operations']})
    issues.extend({'type': 'wrong_input', 'step_ids': [], 'message': '输入或条件连接校验未通过。', 'technical_detail': e} for e in errors)
    for dep in proposal.dependencies:
        if positions[dep.before] >= positions[dep.after]:
            issues.append({'type': 'wrong_order', 'step_ids': [dep.before, dep.after], 'message': '声明的前置依赖与候选顺序相反。'})
    required = [r for r in context['dependency_options'] if r['after'] in selected]
    if required:
        adjacency = {id_: {n[k] for k in BRANCHES if n.get(k) in nodes} for id_, n in nodes.items()}
        reachable, pending = set(), [result['entry']]
        while pending:
            current = pending.pop()
            if current not in reachable:
                reachable.add(current)
                pending.extend(adjacency[current] - reachable)
        parents = {id_: {p for p, targets in adjacency.items() if id_ in targets} for id_ in reachable}
        dominators = {id_: {id_} if id_ == result['entry'] else set(reachable) for id_ in reachable}
        changed = True
        while changed:
            changed = False
            for id_ in reachable - {result['entry']}:
                previous = parents[id_] & reachable
                value = {id_} | (set.intersection(*(dominators[p] for p in previous)) if previous else set())
                if value != dominators[id_]:
                    dominators[id_], changed = value, True
        for dep in required:
            before, after = dep['before'], dep['after']
            if before not in selected or before not in dominators.get(after, set()) - {after}:
                issues.append({'type': 'wrong_order', 'step_ids': [before, after],
                    'message': '“' + slots[after]['label'] + '”需要“' + slots[before]['label'] + '”的结果，但当前路径未保证先取得该结果。',
                    'evidence_ref': dep['evidence_ref'], 'source': dep['source'],
                    'expected': {'before': before, 'after': after, 'relation': 'producer_dominates_consumer'},
                    'observed': {'producer_selected': before in selected, 'dominates': before in dominators.get(after, set())}})
    return {'id': proposal.id, 'proposal': proposal.model_dump(), 'definition': result,
            'issues': issues, 'structural_errors': errors, 'rewired_groups': rewired,
            'logical_ready': not issues, 'execution_allowed': False,
            'notice': '独立候选草案；登记参考差异和模型判断不等于实验方法批准。'}


def review_result(review, candidates, context):
    indexed = {c['id']: c for c in candidates}
    if review.selected_id not in indexed or {a.candidate_id for a in review.assessments} != set(indexed) or len(review.assessments) != len(indexed):
        raise ValueError('必须独立审查每个候选并选择实际存在的方案。')
    findings = []
    for assessment in review.assessments:
        catalog = {i['issue_id']: i for i in issue_options(indexed[assessment.candidate_id])}
        ids = [f.issue_id for f in assessment.findings]
        if len(ids) != len(set(ids)) or not set(ids) <= catalog.keys():
            raise ValueError('只能选择该候选issue_options中的已核验问题，不能自行认定顺序错误。')
        if assessment.verdict == 'consistent' and catalog:
            raise ValueError('程序已确认的候选缺口不能由模型判为一致。')
        if assessment.verdict == 'revise' and (not catalog or set(ids) != catalog.keys()):
            raise ValueError('修订结论须完整引用本候选已核验问题；没有证据时不能凭通用规则要求修订。')
        if assessment.verdict != 'revise' and ids:
            raise ValueError('非修订结论不得附带已确认违规结论。')
        for finding in assessment.findings:
            item = catalog[finding.issue_id]
            findings.append({**item, 'title': item['message'],
                'suggestion': '按已核验缺口选择程序提供的修正项；没有可用修正项时保留缺口。'})
    chosen = indexed[review.selected_id]
    modified = Candidate.model_validate(copy.deepcopy(chosen['proposal']))
    allowed_patches = patch_options(chosen, context)
    if len({digest(p.model_dump()) for p in review.patches}) != len(review.patches):
        raise ValueError('修正项不能重复。')
    for patch in review.patches:
        if patch.model_dump() not in allowed_patches:
            raise ValueError('只能选择patch_options中的完整修正项；不得依据泛化规则任意移动操作。')
        ids = [c.template_id for c in modified.calls]
        if patch.kind == 'include_action':
            if patch.anchor_id is not None or patch.operation_id not in context['slots'][patch.target_id]['operation_choices'] or patch.target_id in ids:
                raise ValueError('补入操作只能选登记模板中的未选调用及其候选能力。')
            from .contracts import Call
            source_order = list(context['slots'])
            position = next((i for i, call in enumerate(modified.calls)
                             if source_order.index(call.template_id) > source_order.index(patch.target_id)), len(modified.calls))
            modified.calls.insert(position, Call(template_id=patch.target_id, operation_id=patch.operation_id))
            modified.goal_ids = list(dict.fromkeys([*modified.goal_ids, context['slots'][patch.target_id]['phase_id']]))
        elif patch.kind == 'replace_operation':
            if patch.anchor_id is not None or patch.target_id not in ids or patch.operation_id not in context['slots'][patch.target_id]['operation_choices']:
                raise ValueError('替换建议不属于当前调用的有限能力集合。')
            next(c for c in modified.calls if c.template_id == patch.target_id).operation_id = patch.operation_id
        elif patch.kind == 'move_before':
            if patch.operation_id is not None or patch.target_id not in ids or patch.anchor_id not in ids or patch.target_id == patch.anchor_id:
                raise ValueError('顺序或依赖修正必须引用两个不同的已选调用。')
            call = modified.calls.pop(ids.index(patch.target_id))
            modified.calls.insert(next(i for i, c in enumerate(modified.calls) if c.template_id == patch.anchor_id), call)
    repaired = build_candidate(modified, context)
    issue_keys = lambda c: {(i['type'], tuple(sorted(i['step_ids']))) for i in c['issues']}
    accepted = issue_keys(repaired) <= issue_keys(chosen) and not repaired['structural_errors']
    if review.patches and not accepted:
        raise ValueError('修正未通过程序检查或增加了问题；原候选保留，请按反馈重新选择或修正。')
    selected = repaired if review.patches else copy.deepcopy(chosen)
    remaining = {i['issue_id'] for i in issue_options(selected)}
    selected['model_findings'] = [f for f in findings if f['candidate_id'] == review.selected_id and f['issue_id'] in remaining]
    assessment = next(a for a in review.assessments if a.candidate_id == review.selected_id)
    selected['review_scope'] = '仅已登记且可程序核验的约束，不证明完整专业方法正确。'
    selected['review_incomplete'] = assessment.verdict == 'insufficient_evidence'
    return {'assessments': [a.model_dump() for a in review.assessments], 'findings': findings,
            'patches': [p.model_dump() for p in review.patches], 'selected': selected,
            'revision_accepted': bool(review.patches), 'execution_allowed': False}


def present(view, candidate, context):
    phases = candidate['definition']['phases']
    ids = [p['id'] for p in phases]
    flattened = [id_ for group in view.groups for id_ in group.phase_ids]
    if flattened != ids:
        raise ValueError('展示分组须按实际顺序完整覆盖所有阶段，不能遗漏、重复或改变控制顺序。')
    result = copy.deepcopy(candidate['definition'])
    config = {p['id']: p for p in phases}
    rebuilt = []
    allowed_groups = presentation_options(candidate)
    for group in view.groups:
        if group.model_dump() not in allowed_groups:
            raise ValueError('展示只能选择group_options提供的合法完整组合。')
        source = [config[id_] for id_ in group.phase_ids]
        nodes = [n for n in result['nodes'] if n['phase_id'] in group.phase_ids]
        if len(source) > 1 and (any(p.get('control') or p.get('exception') for p in source) or
                any(n['kind'] in {'guard', 'decision', 'loop_check', 'monitored_hold', 'wait'} for n in nodes)):
            raise ValueError('判断、循环、等待或异常阶段不能通过展示分组合并隐藏。')
        first = copy.deepcopy(source[0])
        first['label'] = '、'.join(p['label'] for p in source)
        subtitles = []
        for phase in source:
            d = phase.get('diagram', {})
            template = d.get('subtitle_without_parameters') if group.wording == 'brief' else d.get('subtitle')
            template = template or d.get('subtitle') or ''
            # Only source templates and frozen parameter values can enter main-diagram text.
            text = re.sub(r'\{\{([a-z0-9_]+)\}\}', lambda m: str(result['parameters'][m[1]]['value'])
                          if m[1] in result['parameters'] else '本次确认量', template)
            subtitles.append(text)
        notes = [i['message'] for i in candidate['issues'] if any(id_ in {n['id'] for n in nodes} for id_ in i['step_ids'])]
        notes = list(dict.fromkeys(notes))
        diagram = first.setdefault('diagram', {})
        for key in ('combine_with', 'combined_label', 'functions', 'subtitle_without_parameters'):
            diagram.pop(key, None)
        diagram.update(user_facing=True, preserve_title=True, subtitle='；'.join(s for s in [*subtitles, *notes] if s))
        rebuilt.append(first)
        for node in nodes:
            node['phase_id'] = first['id']
    result['phases'] = rebuilt
    return {'definition': result, 'layout': view.layout, 'groups': [g.model_dump() for g in view.groups],
            'candidate_id': candidate['id'], 'execution_allowed': False}
