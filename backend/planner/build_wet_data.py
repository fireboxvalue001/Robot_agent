"""Build registered wet-test scenes without changing hardware permissions."""
import copy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read(path):
    return json.loads((ROOT / path).read_text(encoding='utf-8'))


def write(path, data):
    (ROOT / path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def build():
    lib = read('data/meta-operations.json')
    additions = [
        ('capper', '样品瓶开盖机', 'open', '开盖机旋开瓶盖', {'object_id': 'string'}, {'opened': 'boolean'}),
        ('tube_mixer', '试管摇匀器', 'start', '启动试管摇匀', {'object_id': 'string', 'duration_seconds': 'number'}, {'started': 'boolean'}),
        ('tube_mixer', '试管摇匀器', 'stop', '停止试管摇匀', {}, {'stopped': 'boolean'}),
        ('tube_mixer', '试管摇匀器', 'read_status', '读取摇匀完成状态', {'object_id': 'string'}, {'completed': 'boolean'}),
        ('linear_slide', '机械臂直线滑台', 'move', '滑台移动至指定工位', {'target_location_id': 'string'}, {'arrived': 'boolean'}),
        ('panel_clicker', '固定式面板点击器', 'click', '固定式点击器单次点击', {'target_control': 'string'}, {'clicked': 'boolean'}),
        ('vibration_feeder', '振动送料装置', 'feed', '执行一次定量送料脉冲', {'duration_seconds': 'number'}, {'fed': 'boolean'}),
        ('vibration_feeder', '振动送料装置', 'stop', '停止振动送料', {}, {'stopped': 'boolean'}),
    ]
    template = next(op for op in lib['meta_operations'] if op['id'] == 'extraction_heater.meta.stop')
    for device, device_name, action, name, fields, outputs in additions:
        if not any(i['id'] == device for i in lib['instruments']):
            lib['instruments'].append({'id': device, 'name': device_name, 'status': 'interface_only'})
        op_id = f'{device}.meta.{action}'
        if any(o['id'] == op_id for o in lib['meta_operations']):
            continue
        op = copy.deepcopy(template)
        op.update(id=op_id, name=name, instrument_id=device,
                  description=f'只执行{name}这一项动作；定位、等待和完成判断由流程独立安排。',
                  source={'type': 'system_requirement', 'reference': '湿式检测最小实物测试方案（文字修订版）.docx', 'sections': ['五项操作及验收条件']})
        props = {k: {'type': v, **({'minLength': 1} if v == 'string' else {'exclusiveMinimum': 0})}
                 for k, v in {'device_id': 'string', 'control_profile_id': 'string', **fields}.items()}
        op['inputs'] = {'type': 'object', 'additionalProperties': False, 'required': list(props), 'properties': props}
        op['outputs'] = {'type': 'object', 'required': list(outputs), 'properties': {k: {'type': v} for k, v in outputs.items()}}
        atom = op['operation_tree']['children'][0]
        atom.update(node_ref=op_id.replace('.meta.', '.action.'), name=name,
                    parameter_bindings={k: 'inputs.'+k for k in props})
        op['extensions'].update(scenario='wet_detection_demo', hardware_binding='pending')
        lib['meta_operations'].append(op)
    lib.update(schema_version='1.10.0', updated_at='2026-12-03T00:00:00Z')
    write('data/meta-operations.json', lib)
    ops = {o['id']: o for o in lib['meta_operations']}
    resources = {'resources': [{'id': 'wet_test', 'name': '湿式检测台架', 'device_id': None,
        'notice': '清水演示；夹具、坐标、滑台互锁和完成反馈未绑定，禁止下发实机。'}]}
    write('data/wet-test-resources.json', resources)

    def scene(sid, name, powder=False):
        params = {}
        def param(key, label, unit, value, maximum):
            params[key] = {'type': 'number', 'label': label, 'unit': unit, 'minimum': 0.01, 'maximum': maximum,
                           'anchors': [label], 'draft_default': value, 'draft_default_note': '台架编排示例值，按附件量程和容器容量核对；非实测数据。'}
        param('timeout_s', '单步等待上限', '秒', 30, 600)
        if powder:
            param('target_g', '目标加料质量', 'g', 1, 100)
            param('tolerance_g', '加料允许误差', 'g', 0.1, 10)
            param('pulse_s', '单次送料时长', '秒', 0.5, 10)
        else:
            param('sample_ml', '样品加液量', 'mL', 1, 100)
            param('diluent_ml', '稀释液加液量', 'mL', 1, 100)
            param('mix_s', '摇匀时长', '秒', 10, 600)
        nodes, phases = [], []
        phase = None
        def group(key, label):
            nonlocal phase
            phase = key
            phases.append({'id': key, 'label': label})
        def node(key, label, kind='guard', **kw):
            if nodes and nodes[-1]['kind'] != 'end':
                nodes[-1]['next'] = key
            n = {'id': key, 'label': label, 'kind': kind, 'phase_id': phase, 'requires': [], **kw}
            if kind not in {'start', 'end'}:
                n.setdefault('on_error', 'review')
                n.setdefault('on_timeout', 'review')
            nodes.append(n)
            return n
        def guard(key, label, check, refs=()):
            return node(key, label, check=check, data_refs=list(refs), requires=['timeout_s'])
        def call(key, op_id, label, bindings):
            op = ops[op_id]
            args = {k: {'resource_ref': f'wet_test.{key}.{k}'} for k in op['inputs']['required']}
            args.update(bindings)
            return node(key, label, 'action', operation_id=op_id, input_bindings=args,
                        requires=[v['parameter_ref'] for v in args.values() if 'parameter_ref' in v],
                        outputs=list(op['outputs']['properties']))
        val = lambda v: {'value': v}
        ref = lambda v: {'parameter_ref': v}
        def transfer(key, obj, dest):
            call(key+'_pick', 'robot.meta.envelop_grasp', '夹取'+obj, {'object_id': val(obj)})
            call(key+'_move', 'robot.meta.move_grasped_object', '将'+obj+'移到'+dest, {'object_id': val(obj), 'target_location_id': val(dest)})
            call(key+'_place', 'robot.meta.release_object', '将'+obj+'放稳在'+dest, {'object_id': val(obj), 'target_location_id': val(dest), 'purpose': val('place')})
        group('prepare', '任务准备')
        node('start', '接收清水台架测试任务', 'start')
        guard('ready', '确认容器、附件、防护和物品编号', 'wet_test_setup_ready')
        if powder:
            group('powder', '独立定量加料测试')
            transfer('cup', '接料杯', 'C复称区电子秤')
            call('empty_mass', 'robot.meta.read_balance_mass', '记录空接料杯质量', {'object_id': val('接料杯')})
            call('feed', 'vibration_feeder.meta.feed', '执行一次送料脉冲', {'duration_seconds': ref('pulse_s')})
            call('feed_stop', 'vibration_feeder.meta.stop', '停止送料', {})
            call('full_mass', 'robot.meta.read_balance_mass', '读取加料后质量', {'object_id': val('接料杯')})
            guard('mass_check', '核对实际加入量是否在目标误差范围内',
                  {'type': 'mass_difference_within_tolerance', 'target_ref': 'target_g', 'tolerance_ref': 'tolerance_g'},
                  ['empty_mass.mass_g', 'full_mass.mass_g'])['requires'] += ['target_g', 'tolerance_g']
            transfer('cup_return', '接料杯', 'D归位区')
        else:
            group('open', '1. 样品瓶开盖与试管准备')
            transfer('bottle', '样品瓶', 'A备料区开盖机瓶座')
            call('cap_open', 'capper.meta.open', '开盖机旋开样品瓶盖', {'object_id': val('样品瓶')})
            guard('open_ok', '确认开盖成功，T01和稀释液瓶已准备好', 'cap_open_and_tube_ready', ['cap_open.opened'])
            group('liquid', '2. 样品与稀释液加入T01')
            call('pipette_pick', 'robot.meta.envelop_grasp', '夹取移液枪', {'object_id': val('移液枪')})
            for prefix, source, volume in [('sample', '样品瓶', 'sample_ml'), ('diluent', '稀释液瓶', 'diluent_ml')]:
                call(prefix+'_position', 'robot.meta.move_grasped_object', '移液枪对准'+source, {'object_id': val('移液枪'), 'target_location_id': val('A备料区'+source+'口')})
                call(prefix+'_aspirate', 'robot.meta.aspirate_liquid', '从'+source+'吸液', {'tool_id': val('移液枪'), 'source_object_id': val(source), 'volume_ml': ref(volume)})
                call(prefix+'_tube', 'robot.meta.move_grasped_object', '移液枪对准T01', {'object_id': val('移液枪'), 'target_location_id': val('A备料区T01管口')})
                call(prefix+'_dispense', 'robot.meta.dispense_liquid', '向T01加入'+source+'中的清水', {'tool_id': val('移液枪'), 'target_object_id': val('T01'), 'volume_ml': ref(volume)})
            call('pipette_home', 'robot.meta.move_grasped_object', '移液枪回到固定座', {'object_id': val('移液枪'), 'target_location_id': val('A备料区移液枪座')})
            call('pipette_release', 'robot.meta.release_object', '放回移液枪', {'object_id': val('移液枪'), 'target_location_id': val('A备料区移液枪座'), 'purpose': val('place')})
            group('mix', '3. 试管摇匀')
            guard('sealed', '等待人员安全停机后确认T01封盖，复位后继续', 'human_seal_confirmation')
            transfer('tube_mix', 'T01', 'A备料区摇匀器')
            call('mix_start', 'tube_mixer.meta.start', '启动T01摇匀', {'object_id': val('T01'), 'duration_seconds': ref('mix_s')})
            call('mix_status', 'tube_mixer.meta.read_status', '读取T01摇匀完成状态', {'object_id': val('T01')})
            guard('mix_done', '摇匀未完成则等待，超时停止复核', 'mixer_completed', ['mix_status.completed'])
            call('mix_stop', 'tube_mixer.meta.stop', '停止摇匀器', {})
            group('send', '4. 机械臂与滑台送样')
            call('tube_pick', 'robot.meta.envelop_grasp', '三爪夹夹取T01', {'object_id': val('T01')})
            call('slide', 'linear_slide.meta.move', '滑台移动到B组装区', {'target_location_id': val('B组装区')})
            guard('slide_ready', '滑台到位且试管夹持稳定才允许放样', 'slide_arrived_and_grip_ok', ['slide.arrived'])
            call('tube_move', 'robot.meta.move_grasped_object', 'T01移到模拟进样座', {'object_id': val('T01'), 'target_location_id': val('B组装区模拟进样座')})
            call('tube_place', 'robot.meta.release_object', 'T01放入模拟进样座', {'object_id': val('T01'), 'target_location_id': val('B组装区模拟进样座'), 'purpose': val('place')})
            group('panel', '5. 点击面板并显示预设结果')
            guard('panel_safe', '确认T01放稳、机械臂退到已示教安全位', 'tube_seated_and_arm_clear')
            call('click', 'panel_clicker.meta.click', '固定式点击器点击面板指定位置', {'target_control': val('模拟面板开始按钮')})
            guard('shown', '确认模拟面板显示T01预设结果，不自动读取实测值', 'simulated_result_page_shown', ['click.clicked'])
        node('complete', '本轮测试流程结束，尚未执行实机', 'end')
        group('exception', '异常停止与人工复核')
        phases[-1]['exception'] = True
        node('review', '停止下发，人工检查后决定是否重新编排', 'end')
        return {'scenario_id': sid, 'name': name, 'knowledge_id': 'autolab.planner.'+sid, 'version': '0.1.0',
                'review_status': 'draft', 'scope': '单瓶单管清水台架测试。粉末量取独立；不含真实检测、自动排管打码或自动纠错。',
                'source': '湿式检测最小实物测试方案（文字修订版）.docx', 'entry': 'start',
                'resource_file': 'data/wet-test-resources.json', 'phases': phases, 'parameters': params, 'nodes': nodes,
                'limits': {'on_error': 'stop_and_request_review', 'on_timeout': 'stop_and_request_review'}}
    registry = read('knowledge/planner_scenarios/registry.json')
    for sid, name, powder in [('wet_detection_demo', '湿式检测清水测试', False), ('wet_powder_demo', '湿式检测独立定量加料', True)]:
        write('knowledge/planner_scenarios/'+sid+'.json', scene(sid, name, powder))
        if not any(e['id'] == sid for e in registry['scenarios']):
            registry['scenarios'].append({'id': sid, 'name': name, 'engine': 'conditional', 'enabled': True,
                'file': 'knowledge/planner_scenarios/'+sid+'.json',
                'routing_patterns': ['湿式检测.*(?:粉末|颗粒|定量加料)', '独立定量加料'] if powder else ['湿式检测', '清水前处理'],
                'routing_exclusions': [] if powder else ['粉末|颗粒|定量加料'],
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
