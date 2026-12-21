"""Register approved apparatus interfaces without changing scenario workflows."""
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = '1.14.0'
REFERENCE = 'docs/APPARATUS_CAPABILITIES.md'


def extend_library(original):
    library = copy.deepcopy(original)
    devices = [
        ('mortar', '捣碎罐（配捣棒）', '罐体与捣棒配合使用；复用夹取、搬运及取放样品能力，捣压按一次动作登记，不按电动粉碎机处理。'),
        ('water_pump', '抽水泵', '独立抽水设备接口，不等同于冷凝水装置；不假定计量、调速或流量反馈能力。'),
        ('microwave', '微波炉', '只登记已确认程序的启停和状态读取接口；开关门复用机器人能力。型号、样品适用性及安全互锁尚待核对。'),
        ('touchscreen', '触控屏', '复用已有触摸屏历史组合与屏幕读取能力，新增单次点击；不等同于固定式面板点击器。'),
    ]
    known = {device['id'] for device in library['instruments']}
    for identifier, name, description in devices:
        if identifier not in known:
            library['instruments'].append({'id': identifier, 'name': name,
                'description': description, 'status': 'interface_only'})
    actions = [
        ('water_pump.meta.start', '启动抽水泵', 'water_pump', [], 'start_accepted'),
        ('water_pump.meta.stop', '停止抽水泵', 'water_pump', [], 'stop_accepted'),
        ('water_pump.meta.read_status', '读取抽水泵运行状态', 'water_pump', [], 'state'),
        ('microwave.meta.start', '启动微波炉已登记加热程序', 'microwave', ['load_id', 'method_id'], 'start_accepted'),
        ('microwave.meta.stop', '停止微波炉加热', 'microwave', [], 'stop_accepted'),
        ('microwave.meta.read_status', '读取微波炉运行状态', 'microwave', [], 'state'),
        ('robot.meta.tap_touchscreen', '机械臂单次点击触控屏', None, ['target_control'], 'contact_completed'),
        ('robot.meta.pound_sample_once', '持捣棒单次捣压样品', None, ['tool_id', 'vessel_id', 'sample_id'], 'stroke_completed'),
    ]
    document_actions = {
        'robot.meta.drain_vessel': ('沥干容器残液', ['target_id'], 'drained', '只沥去清洗后残液，不代表已烘干或达到恒重。'),
        'robot.meta.assign_identifier': ('为指定对象登记编号', ['target_id','identifier'], 'assigned', '只登记对象与编号的对应关系，不打印或粘贴标签。'),
        'robot.meta.verify_identifier': ('核对指定对象的编号', ['target_id','expected_identifier'], 'matches', '比对实际编号与预期编号，无法读取时停止核对。'),
    }
    actions.extend((oid, name, None, fields, output)
                   for oid,(name,fields,output,_) in document_actions.items())
    known_operations = {operation['id'] for operation in library['meta_operations']}
    for identifier, name, device, fields, output in actions:
        if identifier in known_operations:
            continue
        inputs = {key: {'type': 'string', 'minLength': 1}
                  for key in ['device_id', 'control_profile_id', *fields]}
        if identifier == 'robot.meta.pound_sample_once' or identifier in document_actions:
            inputs.pop('device_id')
        output_schema = ({'type': 'string', 'enum': ['idle', 'running', 'fault', 'unknown']}
                         if output == 'state' else {'type': 'boolean'})
        requirements = ['对象、控制配置及反馈接口须由对应模块登记和验证；不使用猜测参数。']
        forbidden = ['接口入库视为实机已就绪或允许执行', '从通用加热或冷凝水能力推断本设备已绑定']
        if identifier in document_actions:
            requirements.append(document_actions[identifier][3])
            forbidden = [forbidden[0], '将缺失的对象、编号或反馈视作已核实']
        elif device == 'microwave':
            requirements += ['启停前核对设备说明书、样品与容器适用性、门状态及设备互锁；停止请求不代表已可开门取样。']
            forbidden += ['将烘箱、水浴或油脂抽提条件直接套用于微波炉', '根据开始或停止请求的回执判断加热完成']
        elif device == 'water_pump':
            requirements += ['适用介质、水源、管路连接、供电及设备保护由适配模块核对；不假定水泵具有计量功能。']
        elif identifier == 'robot.meta.tap_touchscreen':
            requirements += ['末端触头、控件位置、接触力及接触行程已标定；页面变化另行读取和判断。']
            forbidden += ['一次点击内隐含控件搜索、多次点击或页面验证']
        else:
            requirements += ['捣棒已夹持并对准罐内目标；罐体已固定，接触力、行程及撤离路径由适配模块标定。']
            forbidden += ['一次捣压内隐含重复捣压、研磨循环或粉碎程度判断', '未固定罐体或未标定接触力时执行捣压']
        operation = {
            'id': identifier, 'version': '1.0.0', 'name': name,
            'category': 'instrument' if device else 'robot',
            'description': '仅执行“' + name + '”这一项动作；准备、搬运、等待、重复次数及结果判断分别编排。',
            'status': 'interface_only', 'execution_policy': 'interface_only',
            'source': {'type': 'system_requirement', 'reference': REFERENCE,
                       'sections': ['2026-12-14用户器具补充要求及捣碎罐实物照片']},
            'inputs': {'type': 'object', 'additionalProperties': False,
                       'required': list(inputs), 'properties': inputs},
            'outputs': {'type': 'object', 'additionalProperties': False,
                        'required': [output], 'properties': {output: output_schema}},
            'operation_tree': {'type': 'sequence', 'children': [{
                'instance_id': 'action_01', 'type': 'atomic_node',
                'node_ref': identifier.replace('.meta.', '.action.'), 'name': name,
                'source_type': 'reserved_interface', 'execution_policy': 'interface_only',
                'parameter_bindings': {key: 'inputs.' + key for key in inputs}}]},
            'precondition_refs': ['instrument.basic_operation.ready'],
            'physical_requirements': requirements,
            'capability_boundary': {'allowed': ['作为流程中的单步待适配接口'], 'forbidden': forbidden},
            'failure_policy': {'default_action': 'stop', 'max_retries': 0},
            'extensions': {'operation_granularity': 'single_action', 'hardware_binding': 'pending',
                           'apparatus_interface': True},
        }
        if identifier in document_actions:
            operation['source'].update(reference='knowledge/operation_matching/README.md', sections=['文档操作补充'])
            operation['description'] = name + '。' + document_actions[identifier][3]
            operation['extensions'].pop('apparatus_interface')
        if device:
            operation['instrument_id'] = device
        library['meta_operations'].append(operation)
    related = {
        'mortar': ['envelop_grasp', 'move_grasped_object', 'release_object', 'scoop_sample',
                   'deposit_solid_sample', 'pound_sample_once'],
        'microwave': ['open_device_door', 'close_device_door', 'envelop_grasp',
                      'move_grasped_object', 'release_object'],
        'touchscreen': ['operate_touchscreen', 'tap_touchscreen', 'read_result_from_screen'],
    }
    for operation in library['meta_operations']:
        for device, names in related.items():
            if operation['id'] in {'robot.meta.' + name for name in names}:
                extensions = operation.setdefault('extensions', {})
                links = extensions.setdefault('related_instrument_ids', [])
                if device not in links:
                    links.append(device)
        if operation['id'] in {'robot.meta.envelop_grasp', 'robot.meta.move_grasped_object', 'robot.meta.release_object'}:
            objects = operation.setdefault('extensions', {}).setdefault('supported_objects', [])
            for name in ['捣碎罐', '捣棒']:
                if name not in objects:
                    objects.append(name)
    library.update(schema_version=VERSION, updated_at='2026-12-18T00:00:00Z')
    return library


def build():
    path = ROOT / 'data/meta-operations.json'
    library = extend_library(json.loads(path.read_text(encoding='utf-8')))
    path.write_text(json.dumps(library, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    path = ROOT / 'data/robot-action-templates.json'
    recipes = json.loads(path.read_text(encoding='utf-8'))
    recipes['library_version'] = VERSION
    path.write_text(json.dumps(recipes, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    build()
