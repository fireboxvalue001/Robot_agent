"""Read-only checks for a manual card projection, never an execution plan."""
import json
import math

from jsonschema import Draft202012Validator
from pydantic import Field, model_validator

from .scenarios import ROOT, local_json
from .types import StrictModel


class EditorStep(StrictModel):
    step_id: str = Field(min_length=1, max_length=200)
    operation_id: str = Field(min_length=1, max_length=200)
    operation_version: str = Field(min_length=1, max_length=100)
    arguments: dict = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list, max_length=5000)


class EditorValidationRequest(StrictModel):
    revision: int = Field(ge=0)
    steps: list[EditorStep] = Field(max_length=5000)
    reference: dict | None = None

    @model_validator(mode='after')
    def bounded(self):
        if len(json.dumps(self.model_dump(), ensure_ascii=False, allow_nan=False).encode()) > 5 * 1024 * 1024:
            raise ValueError('Editor request exceeds 5 MiB')
        if self.reference:
            nodes = self.reference.get('nodes', [])
            if not isinstance(nodes, list) or len(nodes) > 5000 or any(not isinstance(n, dict) or not isinstance(n.get('id'), str) for n in nodes):
                raise ValueError('Reference nodes must have valid IDs')
            if not isinstance(self.reference.get('parameters', {}), dict):
                raise ValueError('Reference parameters must be an object')
            for node in nodes:
                if not isinstance(node.get('data_refs', []), list) or any(not isinstance(v, str) for v in node.get('data_refs', [])):
                    raise ValueError('Reference data_refs must be strings')
        return self


LABELS = {'object_id': '操作对象', 'source_object_id': '来源对象', 'target_object_id': '目标对象',
          'volume_ml': '移液体积', 'device_id': '目标设备', 'control_profile_id': '控制配置',
          'target_location_id': '目标位置', 'tool_id': '操作工具', 'station_id': '操作工位'}


def validate_editor(request: EditorValidationRequest, root=ROOT):
    library = local_json(root, 'data/meta-operations.json', 'data')
    operations = {o['id']: o for o in library['meta_operations']}
    reference = request.reference or {}
    nodes = {n['id']: n for n in reference.get('nodes', []) if isinstance(n, dict) and isinstance(n.get('id'), str)}
    steps = {s.step_id: s for s in request.steps}
    positions = {s.step_id: i for i, s in enumerate(request.steps)}
    values = reference.get('parameters', {})
    pending = {f['field']: f for f in [*reference.get('clarifications', []), *reference.get('pending_requirements', [])]
               if isinstance(f, dict) and isinstance(f.get('field'), str)}
    issues, seen = [], set()

    def issue(code, message, step_id=None, severity='error'):
        key = (code, step_id, message)
        if key not in seen:
            seen.add(key)
            issues.append({'code': code, 'message': message, 'step_id': step_id, 'severity': severity})

    def name(key):
        step = steps.get(key)
        return operations.get(step.operation_id, {}).get('name', key) if step else nodes.get(key, {}).get('label', key)

    def dependency(before, after, reason):
        if before not in positions:
            issue('MISSING_DEPENDENCY', f'缺少前置操作“{name(before)}”：{reason}', after)
        elif positions[before] >= positions[after]:
            issue('ORDER_CONFLICT', f'需要先完成“{name(before)}”再执行本步：{reason}', after)

    def result_sources(ref, visiting=None):
        key, _, field = ref.partition('.')
        visiting = set() if visiting is None else visiting
        if key in visiting:
            return set()
        visiting = visiting | {key}
        if key in steps:
            op = operations.get(steps[key].operation_id, {})
            if field not in op.get('outputs', {}).get('properties', {}):
                return None
            return {key}
        source = nodes.get(key)
        if not source or field not in source.get('outputs', []):
            return None
        if source.get('operation_id'):
            return {key}
        sources = set()
        for upstream in source.get('data_refs', []):
            found = result_sources(upstream, visiting)
            if found is None:
                return None
            sources.update(found)
        return sources

    if not request.steps:
        issue('EMPTY_EDITOR', '当前没有操作卡片，请加入所需操作。')
    if len(steps) != len(request.steps):
        issue('DUPLICATE_STEP_ID', '卡片调用编号重复；重复使用同一能力时须保留不同调用编号。')
    for step in request.steps:
        op = operations.get(step.operation_id)
        if not op or op.get('status') == 'disabled':
            issue('UNKNOWN_OPERATION', '此操作未登记或已停用，不能用于当前编排。', step.step_id)
            continue
        if step.operation_version != op['version']:
            issue('VERSION_MISMATCH', '卡片能力版本与当前能力库不一致，请重新选取该操作。', step.step_id)
        schema = op['inputs']
        properties = schema.get('properties', {})
        missing = set(schema.get('required', [])) - set(step.arguments)
        if missing:
            issue('MISSING_INPUT', '缺少：' + '、'.join(LABELS.get(k, k) for k in sorted(missing)) + '；请补齐输入或绑定对应外部模块。', step.step_id, 'pending')
        if schema.get('additionalProperties') is False and set(step.arguments) - set(properties):
            issue('UNKNOWN_INPUT', '包含该能力未声明的参数。', step.step_id)
        for key, partners in schema.get('dependentRequired', {}).items():
            if key in step.arguments and set(partners) - set(step.arguments):
                issue('DEPENDENT_INPUT', f'{LABELS.get(key, key)}缺少配套反馈或控制参数。', step.step_id, 'pending')
        external = False
        for key, value in step.arguments.items():
            if isinstance(value, dict) and set(value) & {'value', 'parameter_ref', 'resource_ref', 'result_ref', 'object_ref', 'method_ref'}:
                if len(value) != 1:
                    issue('INVALID_BINDING', f'{LABELS.get(key, key)}的输入绑定格式不正确。', step.step_id)
                    continue
                kind, data = next(iter(value.items()))
                if kind == 'value':
                    value = data
                elif not isinstance(data, str) or not data.strip():
                    issue('INVALID_BINDING', f'{LABELS.get(key, key)}的引用不能为空。', step.step_id)
                    continue
                elif kind == 'parameter_ref':
                    if data not in values:
                        declared = pending.get(data)
                        issue('PENDING_PARAMETER' if declared else 'UNKNOWN_PARAMETER',
                              '待提供：' + (declared.get('label', data) if declared else data), step.step_id,
                              'warning' if declared and declared.get('stage') in {'method', 'execution', 'runtime'} else 'pending' if declared else 'error')
                        continue
                    value = values[data].get('value')
                elif kind == 'result_ref':
                    sources = result_sources(data)
                    if sources is None:
                        issue('UNKNOWN_RESULT', f'引用的前置结果不存在：{data}', step.step_id)
                    else:
                        for source in sources:
                            dependency(source, step.step_id, '本步使用其输出数据')
                    source_id, _, field = data.partition('.')
                    source_step = steps.get(source_id)
                    source_op = operations.get(source_step.operation_id, {}) if source_step else {}
                    output = source_op.get('outputs', {}).get('properties', {}).get(field, {})
                    expected = properties.get(key, {})
                    def types(spec):
                        value = spec.get('type', [])
                        return {value} if isinstance(value, str) else set(value)
                    accepted_types = types(expected)
                    if 'number' in accepted_types:
                        accepted_types.add('integer')
                    if types(output) and accepted_types and not types(output) <= accepted_types:
                        issue('RESULT_TYPE_MISMATCH', f'{LABELS.get(key, key)}与前置输出的数据类型不匹配。', step.step_id)
                    if output.get('unit') and expected.get('unit') and output['unit'] != expected['unit']:
                        issue('RESULT_UNIT_MISMATCH', f'{LABELS.get(key, key)}与前置输出的单位不一致，不能直接衔接。', step.step_id)
                    continue
                else:
                    external = True
                    continue
            if isinstance(value, float) and not math.isfinite(value) or key in properties and not Draft202012Validator(properties[key]).is_valid(value):
                issue('INVALID_INPUT', f'{LABELS.get(key, key)}的类型、数值或单位约定不符合能力定义。', step.step_id)
        if external:
            issue('EXTERNAL_PENDING', '外部执行接口仍待绑定；不影响继续编辑，不代表可执行。', step.step_id, 'warning')
        for before in step.depends_on:
            dependency(before, step.step_id, '卡片声明的前置依赖')
        for ref in nodes.get(step.step_id, {}).get('data_refs', []):
            sources = result_sources(ref)
            if sources is None:
                issue('UNKNOWN_RESULT', f'原流程的数据引用已不成立：{ref}', step.step_id)
            else:
                for source in sources:
                    dependency(source, step.step_id, '原流程的数据依赖')

    # Keep control boundaries visible without pretending the card list is a new conditional graph.
    flow_keys = ('next', 'on_pass', 'on_fail', 'on_limit')

    def forward_targets(node):
        return [node[k] for k in flow_keys if node.get(k) and not
                (k == 'on_fail' and node.get('kind') in {'loop_check', 'decision'} and node.get('max_iterations_ref') and node.get('on_limit'))]

    parents = {key: set() for key in nodes}
    for key, node in nodes.items():
        for target in forward_targets(node):
            if target in parents:
                parents[target].add(key)

    def closest_actions(keys, upstream=False):
        found, visited, stack = set(), set(), list(keys)
        while stack:
            key = stack.pop()
            if key in visited or key not in nodes:
                continue
            visited.add(key)
            n = nodes[key]
            if n.get('operation_id'):
                found.add(key)
            else:
                stack.extend(parents[key] if upstream else forward_targets(n))
        return found

    for key, node in nodes.items():
        if node.get('operation_id') or node.get('kind') in {'start', 'end'}:
            continue
        upstream = closest_actions(parents[key], True)
        downstream = closest_actions(forward_targets(node))
        for after in downstream & positions.keys():
            for before in upstream:
                dependency(before, after, f'须先通过“{node.get("label", key)}”')
    object_keys = {'object_id', 'source_object_id', 'target_object_id', 'device_id', 'tool_id', 'vessel_id', 'assembly_id'}

    def objects(step):
        return {json.dumps(v, sort_keys=True, ensure_ascii=False) for k, v in step.arguments.items() if k in object_keys}

    for key, node in nodes.items():
        after = node.get('next')
        if key in steps and after in steps and objects(steps[key]) & objects(steps[after]):
            dependency(key, after, '同一对象的连续操作顺序')
    errors = sum(i['severity'] == 'error' for i in issues)
    pending_count = sum(i['severity'] == 'pending' for i in issues)
    return {'revision': request.revision, 'status': 'invalid' if errors else 'needs_input' if pending_count else 'valid',
            'issues': issues, 'error_count': errors, 'pending_count': pending_count,
            'execution_allowed': False, 'physical_ready': False,
            'notice': '实时检查卡片能力、输入、顺序与依赖。当前顺序预览不是完整条件执行图；原始判断、等待和异常分支保留为参考，实机执行仍不可用。'}
