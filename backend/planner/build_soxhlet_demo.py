"""Build an independent, non-executing water-bench Soxhlet scenario."""
import copy
import json
from pathlib import Path
from .extraction_policy import apply_extraction_policy

ROOT = Path(__file__).resolve().parents[2]
SID = 'soxhlet_simulation'
NAME = '模拟油脂抽提（索氏提取器）'


def read(path):
    return json.loads((ROOT / path).read_text(encoding='utf-8'))


def write(path, value):
    (ROOT / path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def build():
    lib = read('data/meta-operations.json')
    template = next(o for o in lib['meta_operations'] if o['id'] == 'extraction_heater.meta.stop')
    additions = [
        ('liquid_dispenser.meta.dispense', '电控加液装置', '向指定容器定量加液',
         {'device_id': 'string', 'target_object_id': 'string', 'volume_ml': 'number', 'control_profile_id': 'string'},
         {'dispensed': 'boolean'}),
        ('soxhlet.meta.calculate_content', '索氏抽提器', '根据称量数据计算粗脂肪含量',
         {'empty_flask_mass_g': 'number', 'final_flask_mass_g': 'number', 'dry_sample_mass_g': 'number'},
         {'content_percent': 'number'}),
    ]
    for oid, instrument_name, label, fields, outputs in additions:
        instrument = oid.split('.')[0]
        if not any(i['id'] == instrument for i in lib['instruments']):
            lib['instruments'].append({'id': instrument, 'name': instrument_name, 'status': 'interface_only'})
        if any(o['id'] == oid for o in lib['meta_operations']):
            continue
        op = copy.deepcopy(template)
        op.update(id=oid, name=label, instrument_id=instrument,
                  description=('一次定量加液；抓取、定位与完成检查由流程单独安排。' if instrument == 'liquid_dispenser' else
                               '单次计算：(提取后瓶质量-空瓶质量)/干样质量×100；拒绝非正干样质量、非有限数值和负质量差。不执行称量。'),
                  source={'type': 'system_requirement', 'reference': '用户提供的索氏提取器功能表及模拟场景说明', 'sections': ['功能级操作']})
        props = {key: {'type': typ, **({'minLength': 1} if typ == 'string' else {'minimum': 0})}
                 for key, typ in fields.items()}
        for key in ('volume_ml', 'dry_sample_mass_g'):
            if key in props:
                props[key] = {'type': 'number', 'exclusiveMinimum': 0}
        op['inputs'] = {'type': 'object', 'additionalProperties': False, 'required': list(props), 'properties': props}
        op['outputs'] = {'type': 'object', 'required': list(outputs), 'properties': {k: {'type': v} for k, v in outputs.items()}}
        op['operation_tree']['children'][0].update(node_ref=oid.replace('.meta.', '.action.'), name=label,
            parameter_bindings={key: 'inputs.' + key for key in props})
        op['extensions'].update(scenario=SID, hardware_binding='pending')
        if instrument == 'soxhlet':
            op['physical_requirements'] = ['三项称量数据来源、质量单位、干样基准及公式适用性需核对；模拟数据不得作为真实检测结果。']
        lib['meta_operations'].append(op)
    lib.update(schema_version='1.11.0', updated_at='2026-12-05T00:00:00Z')
    write('data/meta-operations.json', lib)
    ops = {o['id']: o for o in lib['meta_operations']}
    params = {}

    def param(key, label, unit, draft, maximum, minimum=0.01, integer=False):
        params[key] = {'type': 'number', 'label': label, 'unit': unit, 'minimum': minimum,
                       'maximum': maximum, 'integer': integer, 'anchors': [label], 'draft_default': draft,
                       'draft_default_note': '仅用于清水、无加热的模拟编排草案；须按测试器件核对，不是实验室检测参数。'}
    param('volume_ml', '模拟液加液量', 'mL', 20, 500)
    param('dry_s', '模拟除水等待时长', '秒', 5, 600)
    param('flask_dry_s', '模拟提取瓶烘干等待时长', '秒', 5, 600)
    param('reflux_s', '模拟回流观察时长', '秒', 10, 600)
    param('interval_s', '状态检查间隔', '秒', 1, 60)
    param('timeout_s', '单步等待上限', '秒', 30, 600)
    param('cool_c', '允许拆卸温度上限', '℃', 30, 40)
    nodes, phases = [], []
    phase = None

    def group(key, label, control=False):
        nonlocal phase
        phase = key
        number = sum(not p.get('control') and not p.get('exception') for p in phases) + 1
        phases.append({'id': key, 'label': label if control else f'{number}. {label}', 'control': control})

    def node(key, label, kind='guard', **kw):
        if nodes and nodes[-1]['kind'] != 'end':
            nodes[-1]['next'] = key
        n = {'id': key, 'kind': kind, 'label': label, 'phase_id': phase, 'requires': [], **kw}
        if kind not in {'start', 'end'}:
            n.setdefault('on_error', 'safe_heat_stop')
            n.setdefault('on_timeout', 'safe_heat_stop')
        nodes.append(n)
        return n

    def call(key, oid, label, bindings=None, **kw):
        op = ops[oid]
        args = {k: {'resource_ref': f'soxhlet_bench.{key}.{k}'} for k in op['inputs']['required']}
        args.update(bindings or {})
        return node(key, label, 'action', operation_id=oid, input_bindings=args,
                    requires=[v['parameter_ref'] for v in args.values() if 'parameter_ref' in v],
                    outputs=list(op['outputs']['properties']), display={'title': label}, **kw)

    def guard(key, label, check, refs=(), requires=()):
        return node(key, label, check=check, data_refs=list(refs), requires=['timeout_s', *requires])

    val = lambda value: {'value': value}
    ref = lambda key: {'parameter_ref': key}
    result = lambda key: {'result_ref': key}

    def pick(key, obj):
        call(key, 'robot.meta.envelop_grasp', '夹取' + obj, {'object_id': val(obj)})

    def move(key, obj, dest):
        call(key, 'robot.meta.move_grasped_object', '将' + obj + '移到' + dest,
             {'object_id': val(obj), 'target_location_id': val(dest)})

    def release(key, obj, dest):
        call(key, 'robot.meta.release_object', '将' + obj + '放稳在' + dest,
             {'object_id': val(obj), 'target_location_id': val(dest), 'purpose': val('place')})

    def transfer(key, obj, dest):
        pick(key + '_pick', obj)
        move(key + '_move', obj, dest)
        release(key + '_place', obj, dest)

    def weighing(key, obj, label=None):
        transfer(key, obj, '自动称量台秤')
        call(key + '_mass', 'robot.meta.read_balance_mass', '读取' + (label or obj) + '质量', {'object_id': val(obj)})
        guard(key + '_stable', '确认' + (label or obj) + '称量稳定', 'balance_stable', [key + '_mass.stable'])

    def hold(key, label, duration, check):
        node(key, label, 'wait', duration_ref=duration, interval_ref='interval_s',
             requires=[duration, 'interval_s', 'timeout_s'], check=check)

    group('prepare', '本次模拟任务入口', control=True)
    node('start', '开始模拟油脂抽提任务', 'start')
    guard('bench_ready', '确认清水、装填小块及无加热测试条件', 'water_only_no_live_heating_and_bench_ready')
    group('empty_weigh', '空提取瓶称量')
    weighing('empty_flask', '提取瓶', '空提取瓶')
    group('dose_liquid', '烧瓶加入模拟萃取液（清水）')
    transfer('flask_dose', '提取瓶', '电控加液装置下方')
    call('dose', 'liquid_dispenser.meta.dispense', '向提取瓶加入清水作为模拟萃取液',
         {'target_object_id': val('提取瓶'), 'volume_ml': ref('volume_ml')})
    guard('dose_ok', '确认模拟液加液完成且无溢出', 'dispensed_without_spill', ['dose.dispensed'])
    group('sample_weigh', '样品称量')
    weighing('sample', '待装填样品')
    transfer('sample_ready', '待装填样品', '滤纸筒装填位置')
    guard('sample_mass_valid', '确认样品质量为正、称量对象与干样基准一致', 'positive_dry_sample_mass', ['sample_mass.mass_g'])
    group('load_thimble', '装入滤纸筒')
    call('load_sample', 'robot.meta.insert_extraction_sample', '将装填小块装入滤纸筒',
         {'sample_id': val('待装填样品'), 'thimble_id': val('滤纸筒')})
    guard('sample_loaded', '确认小块已装入滤纸筒', 'sample_loaded', ['load_sample.sample_loaded'])
    group('sample_dry', '模拟烘干除水')
    transfer('thimble_dry', '滤纸筒', '模拟烘干箱')
    hold('dry_sample', '模拟烘干除水等待（不启动加热）', 'dry_s', 'simulated_drying_complete')
    transfer('thimble_ready', '滤纸筒', '索氏提取器装配区')
    group('place_flask', '放置提取瓶')
    transfer('flask_base', '提取瓶', '模拟加热工位支撑底座')
    group('install_tube', '安装索氏提取管')
    pick('tube_pick', '索氏提取管')
    move('tube_align', '索氏提取管', '提取瓶上方对接位置')
    call('tube_joint', 'robot.meta.connect_glass_joint', '连接索氏提取管下口与提取瓶口',
         {'source_joint_id': val('索氏提取管下口'), 'target_joint_id': val('提取瓶口')})
    call('tube_fix', 'robot.meta.fasten_clamp', '固定支架上的索氏提取管',
         {'object_id': val('索氏提取管'), 'clamp_id': val('提取管固定夹')})
    release('tube_release', '索氏提取管', '提取管支架')
    group('insert_thimble', '将滤纸筒放入索氏提取管')
    transfer('thimble_insert', '滤纸筒', '索氏提取管内部抽提室')
    group('install_condenser', '安装冷凝管')
    pick('condenser_pick', '冷凝管')
    move('condenser_align', '冷凝管', '索氏提取管上口对接位置')
    call('condenser_joint', 'robot.meta.connect_glass_joint', '连接冷凝管下口与索氏提取管上口',
         {'source_joint_id': val('冷凝管下口'), 'target_joint_id': val('索氏提取管上口')})
    call('condenser_fix', 'robot.meta.fasten_clamp', '固定支架上的冷凝管',
         {'object_id': val('冷凝管'), 'clamp_id': val('冷凝管固定夹')})
    release('condenser_release', '冷凝管', '冷凝管支架')
    group('check_assembly', '检查索氏提取器装配')
    call('assembly_inspect', 'robot.meta.inspect_extraction_assembly', '检查索氏提取器装配状态', {})
    guard('assembly_ready', '确认装置稳固且冷却水管下进上出', 'assembly_ready_and_water_connections_correct', ['assembly_inspect.assembly_ready'])
    group('cooling_water', '接通冷凝水（下进上出）')
    call('water_on', 'condenser.meta.open_water', '接通冷凝水循环', {})
    call('water_flow', 'condenser.meta.read_flow', '读取冷凝水流量', {})
    guard('water_ok', '确认冷凝水流量与管路连接正常', 'positive_flow_and_no_leak', ['water_on.water_enabled', 'water_flow.flow_rate'])
    group('simulate_reflux', '模拟回流抽提（不加热）')
    hold('reflux', '模拟回流抽提状态等待（不启动加热，不声称自然虹吸）', 'reflux_s', 'simulated_reflux_state_complete')
    guard('reflux_done', '等待测试端报告本轮模拟抽提完成', 'simulated_extraction_complete')
    group('cool_disassemble', '温度确认与分件拆卸')
    call('temperature', 'robot.meta.check_temperature', '读取装置温度', {'object_id': val('索氏提取器装置')})
    guard('cool_safe', '确认温度低于拆卸上限且装置无压力', 'temperature_below_limit_and_no_pressure',
          ['temperature.temperature_c'], ['cool_c'])
    call('water_off', 'condenser.meta.close_water', '关闭冷凝水循环', {})
    for prefix, obj, clamp, source_joint, target_joint in [
        ('condenser', '冷凝管', '冷凝管固定夹', '冷凝管下口', '索氏提取管上口'),
        ('tube', '索氏提取管', '提取管固定夹', '索氏提取管下口', '提取瓶口')]:
        pick(prefix + '_remove_pick', obj)
        call(prefix + '_unfix', 'robot.meta.release_clamp', '松开' + obj + '固定夹',
             {'clamp_id': val(clamp), 'object_id': val(obj)})
        call(prefix + '_disconnect', 'robot.meta.disconnect_glass_joint', '分离' + obj + '玻璃接口',
             {'source_joint_id': val(source_joint), 'target_joint_id': val(target_joint)})
        move(prefix + '_return_move', obj, '器件归位区')
        release(prefix + '_return_place', obj, '器件归位区')
    group('recover_liquid', '回收模拟液（清水转移）')
    pick('flask_recovery_pick', '提取瓶')
    move('flask_recovery_move', '提取瓶', '模拟液回收杯上方')
    guard('pour_ready', '确认仅含清水、回收杯有余量且倾倒姿态已配置', 'water_only_pour_pose_and_capacity_ready')
    call('recover_water', 'robot.meta.pour_liquid', '将提取瓶内清水转移到模拟液回收杯',
         {'source_object_id': val('提取瓶'), 'target_object_id': val('模拟液回收杯')})
    move('flask_after_pour_move', '提取瓶', '模拟烘干箱')
    release('flask_after_pour_place', '提取瓶', '模拟烘干箱')
    group('remove_sample', '取下样品包')
    transfer('sample_remove', '滤纸筒', '样品包收集托盘')
    group('flask_dry', '模拟烘干提取瓶')
    hold('dry_flask', '模拟提取瓶烘干等待（不启动加热）', 'flask_dry_s', 'simulated_flask_drying_complete')
    group('cool_weigh', '冷却称重')
    transfer('flask_cool', '提取瓶', '冷却区')
    guard('weigh_ready', '确认提取瓶状态允许复称', 'flask_cooled_and_weighing_ready')
    weighing('final_flask', '提取瓶')
    guard('mass_valid', '核对空瓶、样品及复称记录一致，质量差非负', 'sample_identity_and_mass_basis_valid',
          ['empty_flask_mass.mass_g', 'sample_mass.mass_g', 'final_flask_mass.mass_g'])
    group('calculate_content', '计算演示含量')
    refs = ['empty_flask_mass.mass_g', 'sample_mass.mass_g', 'final_flask_mass.mass_g']
    call('calculate', 'soxhlet.meta.calculate_content', '用本次称量记录计算演示含量（非检测结果）',
         {'empty_flask_mass_g': result(refs[0]), 'dry_sample_mass_g': result(refs[1]), 'final_flask_mass_g': result(refs[2])},
         data_refs=refs)
    group('finish', '本次模拟任务结束', control=True)
    node('complete', '模拟任务结束，记录仅用于系统验证', 'end')
    group('exception', '异常停止与人工复核', control=True)
    phases[-1]['exception'] = True
    call('safe_heat_stop', 'water_bath.meta.stop', '请求停止模拟加热工位', on_error='review', on_timeout='review')
    call('safe_water_stop', 'condenser.meta.close_water', '请求停止测试水循环', on_error='review', on_timeout='review')
    node('review', '停止下发并由人员检查，不自动重试', 'end')
    scene = {'scenario_id': SID, 'name': NAME, 'knowledge_id': 'autolab.planner.' + SID,
             'version': '0.2.0', 'review_status': 'draft', 'source': '用户提供的索氏提取器功能表及模拟油脂抽提说明',
             'scope': '完整的简化模拟流程，单套索氏提取器、清水和可装填小块；不加热、不用有机溶剂，不实施真实萃取或给出真实检测结果。需要实际实验室检测、局部流程或改变装置时，应重新明确场景，不自动套用本流程。',
             'entry': 'start', 'resource_file': 'data/soxhlet-simulation-resources.json',
             'phases': phases, 'nodes': nodes, 'parameters': params,
             'blocked_request_patterns': [{'pattern': '真实加热|使用二氯甲烷|真实检测|只(?:做|进行|计算)|仅(?:做|进行|计算)',
                                           'message': '本场景仅支持完整的清水无加热模拟任务；请明确选择相应实验室流程或重新登记局部任务。'}],
             'limits': {'on_error': 'stop_and_request_review', 'on_timeout': 'stop_and_request_review'}}
    write('knowledge/planner_scenarios/soxhlet_simulation.json', apply_extraction_policy(scene))
    write('data/soxhlet-simulation-resources.json', {'resources': [
        {'id': 'soxhlet_bench', 'name': '模拟油脂抽提台架（清水、无加热）', 'device_id': None,
         'notice': '设备、夹具、RFID标识、坐标、互锁与反馈均待现场绑定；模拟液转移不是实验室溶剂回收。',
         'equipment': ['提取瓶', '索氏提取管', '冷凝管（冷却水下进上出）', '支撑底座及支架固定夹',
                       '电控加液装置', '自动称量台秤', '模拟烘干箱', '模拟加热工位', '水泵及水管', '夹具']} ]})
    registry = read('knowledge/planner_scenarios/registry.json')
    old_pattern = '(?:模拟油脂抽提|索氏提取器模拟|索氏模拟|模拟索氏)'
    pattern = '(?:模拟(?:的)?(?:油脂(?:提取|抽提)|索[氏式](?:提取|抽提)器?)|(?:油脂(?:提取|抽提)|索[氏式](?:提取|抽提)器?)(?:的)?模拟|索[氏式]模拟|模拟索[氏式])'
    for entry in registry['scenarios']:
        if entry['id'] == 'leather_fat_extraction':
            entry['name'] = '实验室皮革油脂抽提'
            entry['routing_exclusions'] = [p for p in entry.get('routing_exclusions', []) if p != old_pattern]
            if pattern not in entry.setdefault('routing_exclusions', []):
                entry['routing_exclusions'].append(pattern)
        elif entry['id'] == SID:
            entry['routing_patterns'] = [pattern]
    if not any(e['id'] == SID for e in registry['scenarios']):
        registry['scenarios'].append({'id': SID, 'name': NAME, 'engine': 'conditional', 'enabled': True,
            'file': 'knowledge/planner_scenarios/soxhlet_simulation.json', 'routing_patterns': [pattern],
            'ui': {'handoff_required': False, 'parameter_mode': 'process'}})
    write('knowledge/planner_scenarios/registry.json', registry)
    templates = read('data/robot-action-templates.json')
    templates['library_version'] = lib['schema_version']
    write('data/robot-action-templates.json', templates)
    package = read('PACKAGE_INFO.json')
    counts = package['source_data']
    for key, cat in [('instrument_meta_operations', 'instrument'), ('robot_meta_operations', 'robot'), ('laboratory_meta_operations', 'lab')]:
        counts[key] = sum(o['category'] == cat for o in lib['meta_operations'])
    counts.update(instrument_groups=len(lib['instruments']), total_meta_operations=len(lib['meta_operations']),
                  single_action_operations=sum(o.get('extensions', {}).get('operation_granularity') == 'single_action' for o in lib['meta_operations']))
    write('PACKAGE_INFO.json', package)


if __name__ == '__main__':
    build()
