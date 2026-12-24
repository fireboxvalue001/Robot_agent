import json
import re

from jsonschema import Draft202012Validator

from ..planner.conditional import validate_workflow
from ..planner.process_parameters import parameter_value
from .knowledge import assigned_rules

BRANCHES = ('next', 'on_pass', 'on_fail', 'on_limit', 'on_error', 'on_timeout')


def phase_user_parameters(workflow):
    fields = {f['field'] for f in workflow.get('clarifications', []) if f['kind'] == 'parameter'}
    return {p['id']: sorted(fields & {k for n in workflow['nodes'] if n['phase_id'] == p['id']
                                     for k in n.get('requires', [])}) for p in workflow['phases']}


def uncovered_actions(workflow):
    """Join each semantic occurrence to its own calls, never to a similar neighbouring step."""
    if workflow.get('source_type') != 'workflow_document':
        return []
    by_requirement = {}
    for node in workflow['nodes']:
        if node.get('requirement_id'):
            by_requirement.setdefault((node['step_id'], node['requirement_id']), []).append(node)
    uncovered = []
    for step, sentence in workflow['sentence_parts'].items():
        for action in sentence['actions']:
            if action['kind'] in ('流程控制', '非操作内容', '数据记录', '待识别'):
                continue
            requirement = action.get('requirement_id') or action.get('id')
            nodes = by_requirement.get((step, requirement), [])
            calls = [n for n in nodes if n['kind']=='action']
            # Explicit gaps and invalid C2 calls are already reported by the library lookup.
            if any(n['kind']=='gap' or (n['kind']=='action' and not n.get('operation_id')) for n in nodes):
                continue
            if action.get('expected_operation'):
                calls = [n for n in calls if n.get('operation_id')==action['expected_operation']]
            if action['kind']=='判断条件':
                calls = [n for n in calls if action['criterion'] in n.get('criteria',[])]
            if not calls:
                uncovered.append(dict(step=step, action_id=action.get('id'), name=action['action'],
                    step_ids=[n['id'] for n in nodes[:30]],
                    reason='已拆出这个动作，但没有对应的元操作。请核对取用方式后再匹配。'
                           if action['verb']=='取用' else '已拆出这个动作，但没有对应的元操作。请核对匹配和编排结果。'))
    return uncovered


def capability_inventory(context):
    operations = {o['id']: o for o in context['library']['meta_operations']}
    calls = [{'step_id': n['id'], 'phase_id': n['phase_id'], 'label': n['label'],
              'operation_id': n.get('operation_id'),
              'found': n.get('operation_id') in operations and operations[n['operation_id']]['status'] != 'disabled'}
             for n in context['workflow']['nodes'] if n.get('operation_id') or n['kind'] in ('action','gap')]
    uncovered = uncovered_actions(context['workflow'])
    return {'verdict': 'pass' if not uncovered and all(c['found'] for c in calls) else 'fail',
            'calls': calls, 'uncovered_actions': uncovered,
            'scope': '核对拆分动作是否已编排、所用元操作是否在库；不审查参数完整度、设备连接或现场条件。'}


def capability_report(context):
    inventory = capability_inventory(context)
    operations = {o['id']: o for o in context['library']['meta_operations']}
    missing = {}
    for call in inventory['calls']:
        if call['found']:
            continue
        key = call['operation_id'] or call['step_id']
        if key not in missing:
            operation = operations.get(call['operation_id'])
            missing[key] = {'operation_id': call['operation_id'],
                'name': operation['name'] if operation else call['label'],
                'reason': '能力库中的该操作已停用' if operation else '尚未登记操作标识' if not call['operation_id'] else '能力库中没有对应操作',
                'step_ids': [], 'call_labels': []}
        missing[key]['step_ids'].append(call['step_id'])
        missing[key]['call_labels'].append(call['label'])
    return {'verdict': inventory['verdict'], 'total_calls': len(inventory['calls']),
            'uncovered_actions': inventory['uncovered_actions'],
            'missing_operations': list(missing.values()), 'source': 'program_library_lookup',
            'notice': '程序依据本次能力库快照核对，不代表模型调用成功或设备可执行。'}


def hard_checks(workflow, library, scenario, root):
    schema = json.loads((root / 'schemas/conditional-workflow.schema.json').read_text(encoding='utf-8'))
    if list(Draft202012Validator(schema).iter_errors(workflow)):
        raise ValueError('输入不是完整的条件流程定义，请重新生成流程或核对契约')
    operations = {o['id']: o for o in library['meta_operations']}
    errors = [{'code': 'WORKFLOW_CONTRACT', 'message': e} for e in validate_workflow(workflow, operations, root)[:100]]
    nodes = {n['id']: n for n in workflow['nodes']}
    expected = {n['id']: n for n in scenario['nodes']}
    phases = [p['id'] for p in workflow['phases']]
    if len(set(phases)) != len(phases) or set(phases) != {p['id'] for p in scenario['phases']}:
        errors.append({'code': 'PHASE_DIFFERENCE', 'message': '阶段集合与登记范围不一致'})
    for key, reference in expected.items():
        candidate = nodes.get(key)
        if not candidate:
            errors.append({'code': 'MISSING_STEP', 'step_id': key, 'message': '缺少登记流程步骤：' + reference['label']})
            continue
        for field in (*BRANCHES, 'kind', 'operation_id', 'data_refs', 'comparison', 'minimum_count_ref',
                      'max_iterations_ref', 'threshold_ref', 'duration_ref', 'guard', 'check',
                      'previous_state_ref', 'repeat_state_updates', 'requires', 'outputs', 'phase_id'):
            if candidate.get(field) != reference.get(field):
                errors.append({'code': 'REFERENCE_GRAPH_DIFFERENCE', 'step_id': key,
                               'message': f'与登记参考的{field}不一致；需审查，不自动改回或视作方法批准'})
        bindings = reference.get('input_bindings', {k: {'parameter_ref': k} for k in reference.get('requires', [])})
        actual_bindings = dict(candidate.get('arguments', {}))
        if reference.get('method_requirement'):
            bindings = dict(bindings)
            method_arg = reference.get('method_argument', 'method_id')
            bindings.pop(method_arg, None)
            actual_bindings.pop(method_arg, None)
        if actual_bindings != bindings:
            errors.append({'code': 'INPUT_BINDING_DIFFERENCE', 'step_id': key,
                           'message': '输入来源与登记参考不一致，不能用常量代替模块反馈或实际测量'})
    if workflow['entry'] != scenario['entry']:
        errors.append({'code': 'ENTRY_DIFFERENCE', 'message': '流程入口与登记参考不一致'})
    for key in nodes.keys() - expected.keys():
        errors.append({'code': 'UNREVIEWED_STEP', 'step_id': key, 'message': '包含当前登记范围外步骤'})
    for key, binding in workflow['parameters'].items():
        spec = scenario['parameters'].get(key)
        if not spec:
            errors.append({'code': 'UNKNOWN_PARAMETER', 'message': '参数未在当前范围登记：' + key})
            continue
        if spec.get('source_policy') == 'external_module':
            errors.append({'code': 'MODULE_VALUE_NOT_VERIFIED', 'message': '模块值缺少独立接入验证，不接受用户或模型代填：' + key})
        if spec.get('default_source') == 'provided_document' and binding.get('value') != spec.get('default'):
            errors.append({'code': 'METHOD_VALUE_DIFFERENCE', 'message': '源文方法参数被修改：' + key})
        try:
            parameter_value(binding.get('value'), spec)
        except (ValueError, TypeError, AttributeError):
            errors.append({'code': 'INVALID_PARAMETER', 'message': '参数类型、单位约定或数值不符合登记要求：' + key})
    return {'passed': not errors, 'issues': errors[:150], 'execution_allowed': False,
            'reference_notice': '登记配置用于发现差异，不是绝对正确答案，也不等于专业方法已批准。'}


def validate_agent_output(role, output, context):
    workflow = context['workflow']
    node_ids = {n['id'] for n in workflow['nodes']}
    phase_ids = {p['id'] for p in workflow['phases']}
    rules = {r['id'] for r in assigned_rules(context['knowledge'], role)}
    if role=='decomposition':
        rules={q['id'] for q in context['decision_contracts'][role]['questions']}
    actual = [c.rule_id for c in output.checks]
    if len(set(actual)) != len(actual) or set(actual) != rules:
        raise ValueError('规则检查必须逐项覆盖本智能体收到的规则编号，不得引用不存在的规则')
    if any(not set(c.step_ids) <= node_ids for c in output.checks):
        raise ValueError('规则检查引用未知步骤')
    for finding in output.findings:
        if not set(finding.step_ids) <= node_ids:
            raise ValueError('问题必须定位到实际步骤')
        if role == 'ordering' and finding.category == 'capability':
            raise ValueError('时序检查只报告步骤顺序、依赖、判断和范围问题')
    if role == 'capability':
        if output.phases:
            raise ValueError('能力检查智能体不能改写可视化')
        covered = set()
        operations = {o['id'] for o in context['library']['meta_operations']}
        for row in output.coverage:
            if row.phase_id not in phase_ids or not set(row.operation_ids) <= operations:
                raise ValueError('能力覆盖引用未知阶段或C2能力')
            selected = [n for n in workflow['nodes'] if n['id'] in row.step_ids]
            if len(selected) != len(set(row.step_ids)) or any(n['phase_id'] != row.phase_id for n in selected):
                raise ValueError('能力覆盖必须引用本阶段的实际步骤')
            used = {n['operation_id'] for n in selected if n.get('operation_id')}
            if row.verdict == 'matched' and used != set(row.operation_ids):
                raise ValueError('matched覆盖必须对应实际C2调用，其他能力建议只能写入recommendations')
            if output.verdict == 'pass' and row.verdict in {'missing', 'unknown'}:
                raise ValueError('存在能力缺口或不确定项不能宣称通过')
            covered.update(row.step_ids)
        if not {n['id'] for n in workflow['nodes'] if n.get('operation_id')} <= covered:
            raise ValueError('能力检查遗漏了已编排动作')
        if output.verdict != capability_inventory(context)['verdict']:
            raise ValueError('能力检查只判断动作是否在元操作库中；全部找到即通过，参数和外部状态不影响此结论')
    elif output.coverage:
        raise ValueError('非能力智能体不得返回能力映射')
    if role != 'visualization':
        if output.phases:
            raise ValueError('只有可视化智能体可以生成展示描述')
        return
    if {p.phase_id for p in output.phases} != phase_ids or len(output.phases) != len(phase_ids):
        raise ValueError('可视化必须完整保留阶段，不能增删或合并丢失来源')
    user_fields = {f['field'] for f in workflow.get('clarifications', []) if f['kind'] == 'parameter'}
    allowed_numbers = set(re.findall(r'\d+(?:\.\d+)?', json.dumps(
        [b['value'] for b in workflow['parameters'].values()], ensure_ascii=False)))
    for view in context.get('decision_contracts', {}).get('visualization', {}).get('views', []):
        for option in view['subtitles']:
            allowed_numbers.update(re.findall(r'\d+(?:\.\d+)?', option['text']))
    reference_names = context['scenario']['name'] + ' ' + ' '.join(n['label'] for n in context['scenario']['nodes'])
    # Instrument model names (e.g. VD10) are not experimental numeric values.
    identifiers = set(re.findall(r'[A-Za-z][A-Za-z-]*\d+[A-Za-z0-9-]*', reference_names))
    for phase in output.phases:
        required = {key for n in workflow['nodes'] if n['phase_id'] == phase.phase_id for key in n.get('requires', [])}
        if set(phase.parameter_fields) != user_fields & required:
            raise ValueError('待填跳转必须完整且仅引用本阶段用户参数，不能暴露模块内部字段')
        text = phase.title + '\n' + phase.subtitle
        if re.search(r'能力调用|\d+项检查|定义已匹配|流程控制节点|待补信息见阶段详情|\bC2\b|元操作|待对接|外部模块待就绪|<[A-Za-z/!]|https?://|javascript:', text, re.I):
            raise ValueError('可视化含内部术语、待对接提示或HTML，而非面向用户的文字')
        if any(key in text for key in context['scenario']['parameters'] if context['scenario']['parameters'][key].get('source_policy') == 'external_module'):
            raise ValueError('可视化不能暴露模块内部参数名')
        # Phase IDs are locators, not experimental numeric values.
        numeric_text = text.replace(phase.phase_id, '')
        for identifier in sorted(identifiers, key=len, reverse=True):
            numeric_text = re.sub(r'(?<![A-Za-z0-9])' + re.escape(identifier) + r'(?![A-Za-z0-9])',
                                  '', numeric_text, flags=re.I)
        if not set(re.findall(r'\d+(?:\.\d+)?', numeric_text)) <= allowed_numbers:
            raise ValueError('可视化新增了缺少来源的数值；请仅使用输入中已确认的参数值')


def prompt_context(context, role, earlier):
    workflow = context['workflow']
    if role=='decomposition':
        return dict(task=context['task'],rules=assigned_rules(context['knowledge'],role),
                    workflow=dict(nodes=[],phases=[]),earlier_agents={})
    used = {n['operation_id'] for n in workflow['nodes'] if n.get('operation_id')}
    node_fields = {'id', 'phase_id', 'kind', 'label', 'operation_id', 'operation_version', 'arguments',
                   'requires', 'outputs', 'data_refs', *BRANCHES, 'check', 'guard', 'comparison',
                   'minimum_count_ref', 'max_iterations_ref', 'threshold_ref', 'duration_ref',
                   'previous_state_ref', 'repeat_state_updates', 'status', 'planning_blocked'}
    if role=='ordering' and workflow.get('source_type')=='workflow_document':
        node_fields.update(('control','requires_feedback','step_id','requirement_id'))
    projection = {k: workflow[k] for k in ('scenario_id', 'entry', 'parameters', 'clarifications',
                  'pending_requirements', 'readiness', 'execution_allowed', 'task_scope') if k in workflow}
    projection['nodes'] = [{k: v for k, v in n.items() if k in node_fields} for n in workflow['nodes']]
    projection['phases'] = [{'id': p['id'], 'label': p['label']} for p in workflow['phases']]
    if role in ('ordering','visualization') and workflow.get('source_type')=='workflow_document':
        projection['original_sentences']={k:v['source'] for k,v in workflow['sentence_parts'].items()}
        for row,p in zip(projection['phases'],workflow['phases']):
            row.update(source_id=p.get('document_step_id',p['id']),stage=p['source_title'])
        if role=='ordering':
            projection['feedback_steps']=[k for k,v in workflow['sentence_parts'].items() if v.get('feedback_required')]
    if role=='ordering' and workflow.get('source_type')=='workflow_document':
        projection['dependencies']={p['id']:p['requires'] for p in workflow['phases']}
        projection['order_evidence']=workflow['order_evidence']
        projection['phase_steps']=[dict(phase=p['source_phase'],step=p['id'],action=p['subtitle'])
                                   for p in workflow['phases']]
        projection['order_issues']=[i['message'] for i in context['hard_checks']['issues']]
    if role == 'capability':
        projection['nodes'] = [{k: n[k] for k in ('id', 'phase_id', 'kind', 'label', 'operation_id') if k in n}
                               for n in workflow['nodes'] if n.get('operation_id') or n['kind'] == 'action']
    else:
        # Runtime equipment readiness and low-level settings are not this review's scope.
        for key in ('pending_requirements', 'readiness'):
            projection.pop(key, None)
        for node in projection['nodes']:
            node.pop('status', None)
            node.pop('planning_blocked', None)
    return {'task': context['task'], 'rules': assigned_rules(context['knowledge'], role),
            'review_scope': '流程规划层审查；不验证真实设备、外部接口或内部配置是否就绪，也不批准物理执行。',
            'workflow': projection,
            'phase_user_parameters': phase_user_parameters(workflow),
            'capability_inventory': capability_inventory(context) if role == 'capability' else None,
            'c2_catalog': [{'id': o['id'], 'name': o['name'], 'status': o['status']} for o in context['library']['meta_operations']],
            'known_knowledge_limits': '只判断已提供且适用的知识逻辑；尚无完整SOP不作为所有步骤一律失败的理由。',
            'earlier_agents': {key: {'status': value['status'], 'output': {k: v for k, v in (value.get('output') or {}).items()
                                                                 if k in {'verdict', 'findings'}}}
                               for key, value in earlier.items()}}
