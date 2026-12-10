"""Register a source-grounded pepper UV workflow; never authorize hardware."""
import copy
import hashlib
from pathlib import Path

from .build_soxhlet_demo import ROOT, read, write

SID = 'huajiao_madu_detection'
NAME = '花椒麻度检测（紫外分光光度法）'
SOURCE = '花椒麻度检测方法.doc（原始方法）；workflow.docx（doc_agent辅助拆解，非执行授权）'


def build():
    lib = read('data/meta-operations.json')
    template = next(o for o in lib['meta_operations'] if o['id'] == 'extraction_heater.meta.stop')
    additions = [
        ('magnetic_stirrer', '磁力搅拌器', 'set_speed', '设置磁力搅拌转速', {'speed_rpm': 'positive'}, {'speed_set': 'boolean'}),
        ('magnetic_stirrer', '磁力搅拌器', 'start', '启动磁力搅拌', {'object_id': 'string'}, {'running': 'boolean'}),
        ('magnetic_stirrer', '磁力搅拌器', 'stop', '停止磁力搅拌', {}, {'stopped': 'boolean'}),
        ('uv_spectrophotometer', '紫外分光光度计', 'set_wavelength', '设置紫外检测波长', {'wavelength_nm': 'positive'}, {'wavelength_set': 'boolean'}),
        ('uv_spectrophotometer', '紫外分光光度计', 'set_blank', '使用指定空白液设置参比', {'blank_id': 'string'}, {'blank_set': 'boolean'}),
        ('uv_spectrophotometer', '紫外分光光度计', 'read_absorbance', '读取指定样品吸光度', {'object_id': 'string'}, {'absorbance': 'number', 'valid': 'boolean'}),
        ('uv_spectrophotometer', '紫外分光光度计', 'fit_standard_curve', '根据标准点数据拟合回归方程', {'points': 'points', 'concentration_unit': 'string'}, {'slope': 'number', 'intercept': 'number', 'r_squared': 'number'}),
        ('uv_spectrophotometer', '紫外分光光度计', 'calculate_concentration', '根据吸光度和回归方程计算浓度', {'absorbance': 'number', 'slope': 'positive', 'intercept': 'number'}, {'concentration': 'number'}),
        ('uv_spectrophotometer', '紫外分光光度计', 'convert_sample_content', '按登记的换算方法计算样品含量', {'concentration': 'number', 'concentration_unit': 'string', 'sample_mass_g': 'positive', 'primary_volume_ml': 'positive', 'aliquot_ml': 'positive', 'secondary_volume_ml': 'positive', 'method_profile_id': 'string'}, {'content': 'number', 'unit': 'string'}),
        ('volumetric_station', '定容装置', 'fill_to_mark', '用指定溶剂定容至目标刻度', {'object_id': 'string', 'solvent_id': 'string', 'target_volume_ml': 'positive', 'method_profile_id': 'string'}, {'volume_verified': 'boolean'}),
        ('filtration_station', '过滤收集装置', 'collect_volume', '收集指定体积滤液', {'source_object_id': 'string', 'target_object_id': 'string', 'volume_ml': 'positive'}, {'volume_verified': 'boolean'}),
        ('balance', '分析天平', 'calculate_net_mass', '用加样前后质量计算样品净质量', {'empty_mass_g': 'number', 'loaded_mass_g': 'number'}, {'net_mass_g': 'number'}),
        ('gravimetric_doser', '按质量加样装置（待适配）', 'dispense', '按目标质量加入一次样品', {'source_object_id': 'string', 'target_object_id': 'string', 'target_mass_g': 'positive'}, {'dose_complete': 'boolean'}),
    ]
    for device, device_name, action, label, inputs, outputs in additions:
        if not any(d['id'] == device for d in lib['instruments']):
            lib['instruments'].append({'id': device, 'name': device_name, 'status': 'interface_only'})
        oid = f'{device}.meta.{action}'
        existing = next((o for o in lib['meta_operations'] if o['id'] == oid), None)
        if existing and existing.get('extensions', {}).get('scenario') != SID:
            raise ValueError('Capability ID already belongs to another source: ' + oid)
        op = copy.deepcopy(template)
        props = {'device_id': {'type': 'string', 'minLength': 1}, 'control_profile_id': {'type': 'string', 'minLength': 1}}
        for key, kind in inputs.items():
            if kind == 'points':
                props[key] = {'type': 'array', 'minItems': 2, 'items': {'type': 'object', 'required': ['concentration', 'absorbance'],
                    'additionalProperties': False, 'properties': {'concentration': {'type': 'number', 'minimum': 0}, 'absorbance': {'type': 'number'}}}}
            else:
                props[key] = {'type': 'number' if kind == 'positive' else kind,
                              **({'exclusiveMinimum': 0} if kind == 'positive' else {'minLength': 1} if kind == 'string' else {})}
        op.update(id=oid, name=label, instrument_id=device, description='只完成“' + label + '”这一项操作；搬运、等待、状态检查与异常处理独立编排。',
                  source={'type': 'system_requirement', 'reference': SOURCE, 'sections': [label]})
        op['inputs'] = {'type': 'object', 'additionalProperties': False, 'required': list(props), 'properties': props}
        op['outputs'] = {'type': 'object', 'required': list(outputs), 'properties': {k: {'type': v} for k, v in outputs.items()}}
        op['operation_tree']['children'][0].update(node_ref=oid.replace('.meta.', '.action.'), name=label,
            parameter_bindings={k: 'inputs.' + k for k in props})
        op['extensions'].update(scenario=SID, hardware_binding='pending')
        op['physical_requirements'] = ['设备、容器、方法配置、有效数据与反馈接口需绑定和核对；库中登记不等于设备已可执行。',
                                       '甲醇处理的设备适用性、通风、密封与加热安全须经现场确认；不自动批准实机。']
        if action == 'convert_sample_content':
            op['description'] = '只按登记的换算方法换算样品含量及单位；不得默认套用原文另列公式或自动宣称两条计算路线等价。'
        if existing:
            lib['meta_operations'][lib['meta_operations'].index(existing)] = op
        else:
            lib['meta_operations'].append(op)
    lib.update(schema_version='1.12.0', updated_at='2026-12-07T00:00:00Z')
    write('data/meta-operations.json', lib)
    ops = {o['id']: o for o in lib['meta_operations']}
    specs = {}

    def number(key, label, unit, value=None, quote=None, draft=False):
        spec = {'type': 'number', 'label': label, 'unit': unit, 'minimum': 0.000001, 'anchors': [label]}
        if value is not None:
            if draft:
                spec.update(draft_default=value, draft_default_note='原文为约数或示例量，需按样品与方法核对；不代表实测值。')
            else:
                spec.update(default=value, document_quote=quote, default_source='provided_document', enum=[value])
        specs[key] = spec

    def text(key, label, instruction):
        specs[key] = {'type': 'string', 'label': label, 'anchors': [label], 'instruction': instruction}

    number('preheat_c', '取样前水浴温度', '℃', 70, '取样前需70℃水浴加热至清澈透明状态')
    number('extract_c', '甲醇提取水浴温度', '℃', 40, '搅拌时保持40℃水浴加热')
    number('extract_s', '甲醇提取搅拌时长', '秒', 1200, '用磁力搅拌器搅拌20分钟')
    specs['extract_s']['source_units'] = {'秒': 1, '分钟': 60, 's': 1, 'min': 60}
    specs['extract_s']['natural_duration'] = True
    number('sample_target_g', '本次目标取样质量', 'g', 0.1, draft=True)
    number('methanol_ml', '首次甲醇加入量', 'mL', 50, draft=True)
    number('primary_ml', '首次定容体积', 'mL', 100, '用甲醇（分析纯）定容至100ml')
    number('discard_ml', '初滤液弃去体积', 'mL', 25, '弃去初滤液25ml')
    number('aliquot_ml', '滤液移取体积', 'mL', 1, '用移液管移取1ml滤液')
    number('secondary_ml', '二次定容体积', 'mL', 100, '移取1ml滤液于100ml容量瓶中，用甲醇定容')
    number('sample_nm', '样品检测波长', 'nm', 254, '将检测波长调整至254nm对样品进行检测')
    number('abs_min', '吸光度下限', '', 0.3, '保证测定吸光度在0.3~0.7范围内')
    number('abs_max', '吸光度上限', '', 0.7, '保证测定吸光度在0.3~0.7范围内')
    number('standard_nm', '标准液检测波长（需单独确认）', 'nm')
    number('speed_rpm', '磁力搅拌转速', 'rpm')
    number('warmup_s', '预热与透明状态最长等待', '秒')
    number('cooldown_s', '冷却至室温最长等待', '秒')
    number('timeout_s', '单步反馈最长等待', '秒')
    number('interval_s', '状态检查间隔', '秒')
    number('retained_ml', '初滤液后需要收集的滤液体积', 'mL')
    specs['retained_ml']['minimum'] = 1
    text('series_profile', '标准液配制方法（浓度点及体积）', '直接说明标准品、各浓度点、配制体积和操作方法，不需要编造方案编号。')
    text('dataset_id', '标准点实测数据', '执行时由标准液测量或有效数据导入提供，不要求生成流程前填写记录编号。')
    text('concentration_unit', '标准液浓度单位', '按标准品和配制方案确认，不从原文猜测单位。')
    text('blank_profile', '甲醇空白如何处理', '说明甲醇空白是否经过与样品相同的提取、过滤、稀释，不需要填写内部编号。')
    text('primary_profile', '首次定容器具与转移方法', '说明使用哪种定容器具及是否转移，不默认锥形瓶具有定容刻度。')
    text('content_profile', '含量换算方法与结果单位', '说明回归结果如何结合样品净质量和稀释体积换算。另列y公式关系及单位未明确，不自动启用。')
    modules = [
        {'id': 'sample_preparation', 'label': '样品前处理模块', 'status': 'pending',
         'parameter_fields': ['series_profile', 'blank_profile', 'primary_profile', 'retained_ml'],
         'responsibilities': ['标准液与空白制备', '定容器具、转移与滤液收集', '返回制备记录与样品就绪状态']},
        {'id': 'device_control', 'label': '设备控制模块', 'status': 'pending',
         'parameter_fields': ['speed_rpm', 'warmup_s', 'cooldown_s', 'timeout_s', 'interval_s'],
         'responsibilities': ['搅拌转速、设备等待与轮询策略', '按流程要求控温和搅拌', '返回设备状态、完成信号和异常反馈']},
        {'id': 'uv_detection', 'label': '紫外检测模块', 'status': 'pending',
         'parameter_fields': ['standard_nm', 'dataset_id'],
         'responsibilities': ['标准液及样品检测条件的一致性', '空白参比、标准点与样品测量', '返回有来源的吸光度数据及有效性标记']},
        {'id': 'result_processing', 'label': '数据处理模块', 'status': 'pending',
         'parameter_fields': ['concentration_unit', 'content_profile'],
         'responsibilities': ['标准曲线、单位及含量换算规则', '结合实测质量和稀释关系计算', '返回结果、单位与计算依据，不默认启用关系不明的公式']},
    ]
    for module in modules:
        for key in module['parameter_fields']:
            specs[key].update(stage='runtime' if key == 'dataset_id' else 'execution',
                              provider=module['id'], source_policy='external_module',
                              instruction='由' + module['label'] + '提供并核验，不由操作者填写，不接受文本作为模块就绪证明。')
    nodes, phases = [], []
    phase = None
    document_steps = {
        'P01': '准备标准品、甲醇与待测样品',
        'P02': '制备系列标准液与甲醇空白对照',
        'P03': '使用甲醇空白建立标准曲线及回归方程',
        'P04': '样品预热、均质与示例量取样',
        'P05': '称量并记录样品实际重量m',
        'P06': '甲醇提取、搅拌、冷却与定容',
        'P07': '过滤、弃初滤液与二次定容',
        'P08': '紫外检测并读取样品吸光度',
        'P09': '吸光度范围判断与含量计算',
    }
    # Approved presentation only; the source stages and executable bindings stay unchanged.
    phase_displays = {
        'P01': ('准备样品、甲醇和检测对照材料',
                '核对物料，并确认甲醇操作工位通风正常', '等待通风与现场安全条件确认'),
        'P02': ('配制已知浓度的对照液，准备空白对照',
                '标准液用于浓度对照；空白对照不加样品', '等待对照液配方和空白处理方法确认'),
        'P03': ('测量对照液，建立浓度换算关系',
                '测量不同浓度标准液的吸光度，绘制标准曲线并得到回归方程\n这一步建立换算依据，后续再代入样品读数计算含量', '等待对照液实测数据和检测条件确认'),
        'P04': ('加热并搅拌均匀后取样',
                '将原样在{{preheat_c}}℃水浴中加热至清澈透明\n搅拌均匀后，按目标质量{{sample_target_g}}g取样，放入100mL锥形瓶', '等待加热和搅拌状态反馈'),
        'P05': ('称量并记录实际样品质量',
                '加样后总质量减去空瓶质量，得到实际取样质量', '等待称量设备反馈'),
        'P06': ('加入甲醇提取，冷却后补足体积',
                '向装有样品的100mL锥形瓶加入{{methanol_ml}}mL甲醇，加塞密封\n在{{extract_c}}℃水浴中用磁力搅拌器及搅拌棒搅拌20分钟\n停止加热和搅拌，静置冷却至室温，再用甲醇定容至{{primary_ml}}mL',
                '等待控温、搅拌反馈及首次补足体积的方法确认'),
        'P07': ('过滤提取液，取少量滤液稀释',
                '用滤纸过滤提取液，弃去最先流出的{{discard_ml}}mL滤液\n用移液管移取后续{{aliquot_ml}}mL滤液至100mL容量瓶，用甲醇定容至{{secondary_ml}}mL',
                '等待过滤接液和移液操作就绪'),
        'P08': ('用紫外分光光度计测量样品',
                '先用空白对照设置参比，再在{{sample_nm}}nm读取样品吸光度', '等待空白处理方法和仪器测量就绪'),
        'P09': ('判断读数范围并计算麻味素含量',
                '样品吸光度在{{abs_min}}～{{abs_max}}且读数有效，才进入含量计算\n代入前面标准液建立的回归方程，并结合实际样品质量与确认的换算方法计算', '等待实测读数和含量换算方法确认'),
    }
    stage_map = {
        'prepare': 'P01', 'sample_blank': 'P02', 'standard_preparation': 'P02',
        'standard_measurements': 'P03', 'fit_curve': 'P03',
        'preheat': 'P04', 'homogenize': 'P04', 'sample_weigh': 'P04',
        'actual_sample_weigh': 'P05', 'methanol_addition': 'P06', 'extraction': 'P06',
        'cooling': 'P06', 'primary_volume': 'P06', 'filter_setup': 'P07',
        'discard_filtrate': 'P07', 'collect_filtrate': 'P07', 'aliquot': 'P07',
        'secondary_volume': 'P07', 'uv_blank': 'P08', 'uv_measure': 'P08',
        'range_check': 'P09', 'concentration': 'P09', 'content': 'P09',
    }

    def group(key, label, control=False, **extra):
        nonlocal phase
        phase = stage_map.get(key, key)
        existing = next((p for p in phases if p['id'] == phase), None)
        if existing:
            if extra.get('diagram'):
                existing['diagram'].update(extra['diagram'])
                existing['diagram']['subtitle'] = phase_displays[phase][1]
            return
        if phase in document_steps:
            title, subtitle, pending_note = phase_displays[phase]
            phases.append({'id': phase, 'label': phase + ' ' + title,
                           'document_label': document_steps[phase],
                           'document_step_id': phase, 'control': False,
                           'diagram': {**extra.get('diagram', {}), 'preserve_title': True,
                                       'user_facing': True, 'subtitle': subtitle, 'pending_note': pending_note}})
            if phase == 'P04':
                phases[-1]['diagram']['subtitle_without_parameters'] = '将原样在{{preheat_c}}℃水浴中加热至清澈透明\n搅拌均匀后取样，放入100mL锥形瓶；目标取样质量待填写'
            if phase == 'P06':
                phases[-1]['diagram']['subtitle_without_parameters'] = '向装有样品的100mL锥形瓶加入甲醇，加塞密封；加液量待填写\n在{{extract_c}}℃水浴中用磁力搅拌器及搅拌棒搅拌20分钟\n停止加热和搅拌，静置冷却至室温，再用甲醇定容至{{primary_ml}}mL'
        else:
            phases.append({'id': phase, 'label': label, 'control': control, **extra,
                           'diagram': {'user_facing': True, 'preserve_title': True,
                                       'subtitle': '保留检测结果、单位和测量记录' if key == 'finish'
                                       else '停止计算，由人员确认取样和复测方法' if key == 'range_review'
                                       else '停止搅拌与加热，保留记录并人工检查'}})

    def node(key, label, kind='guard', **extra):
        if nodes and nodes[-1]['kind'] != 'end':
            nodes[-1]['next'] = key
        n = {'id': key, 'label': label, 'kind': kind, 'phase_id': phase, 'requires': [], **extra}
        if kind not in {'start', 'end'}:
            n.setdefault('on_error', 'stop_stirrer')
            n.setdefault('on_timeout', 'stop_stirrer')
        nodes.append(n)
        return n

    val = lambda v: {'value': v}
    par = lambda k: {'parameter_ref': k}
    res = lambda k: {'result_ref': k}

    def call(key, oid, label, bindings=None, **extra):
        op = ops[oid]
        args = {k: {'resource_ref': f'huajiao_bench.{key}.{k}'} for k in op['inputs']['required']}
        if 'device_id' in args:
            device = 'balance' if oid == 'robot.meta.read_balance_mass' else oid.split('.')[0]
            args['device_id'] = {'resource_ref': f'huajiao_bench.devices.{device}.device_id'}
        args.update(bindings or {})
        return node(key, label, 'action', operation_id=oid, input_bindings=args,
                    requires=list(dict.fromkeys(v['parameter_ref'] for v in args.values() if 'parameter_ref' in v)),
                    outputs=list(op['outputs']['properties']), display={'title': label}, **extra)

    def guard(key, label, check, refs=(), requires=(), **extra):
        return node(key, label, check=check, data_refs=list(refs), requires=['timeout_s', *requires], **extra)

    def transfer(key, obj, dest):
        call(key + '_pick', 'robot.meta.envelop_grasp', '夹取' + obj, {'object_id': val(obj)})
        call(key + '_move', 'robot.meta.move_grasped_object', '将' + obj + '移到' + dest, {'object_id': val(obj), 'target_location_id': val(dest)})
        call(key + '_place', 'robot.meta.release_object', '将' + obj + '放稳在' + dest, {'object_id': val(obj), 'target_location_id': val(dest), 'purpose': val('place')})

    def wait(key, label, duration, check, refs=()):
        return node(key, label, 'wait', duration_ref=duration, interval_ref='interval_s', check=check,
                    data_refs=list(refs), requires=[duration, 'interval_s'])

    group('prepare', '花椒麻度检测任务入口', control=True)
    node('start', '接收花椒麻度检测任务', 'start')
    call('ventilation', 'lab.meta.verify_ventilation', '核对甲醇操作工位通风状态')
    guard('safety', '确认物料身份、甲醇适用设备与加热安全条件', 'huajiao_materials_and_methanol_safety_ready', ['ventilation.ventilation_ok'])
    group('sample_blank', '准备样品检测用甲醇空白')
    guard('blank_ready', '按确认方案准备处理甲醇空白，不默认等同未经处理甲醇',
          'external_processed_blank_record', requires=['blank_profile'])
    group('standard_preparation', '确认系列标准液配制方案与制备记录')
    guard('standards_ready', '等待按已确认浓度点配制的系列标准液，不自动补写配方',
          'external_standard_preparation_record', requires=['series_profile'])
    group('standard_measurements', '取得标准液测量数据')
    call('standard_wavelength', 'uv_spectrophotometer.meta.set_wavelength', '设置经单独确认的标准液检测波长', {'wavelength_nm': par('standard_nm')})
    guard('standard_points', '等待有来源的标准点测量记录（非虚构测量）',
          {'type': 'external_standard_dataset', 'dataset_parameter': 'dataset_id', 'validate': ['series_identity', 'wavelength', 'blank_identity', 'concentration_units', 'distinct_concentrations', 'finite_observations']},
          ['standard_wavelength.wavelength_set'], ['dataset_id', 'series_profile', 'concentration_unit'], outputs=['points'])
    group('fit_curve', '建立标准曲线与回归方程')
    call('fit', 'uv_spectrophotometer.meta.fit_standard_curve', '以浓度为横坐标、吸光度为纵坐标拟合',
         {'points': res('standard_points.points'), 'concentration_unit': par('concentration_unit')}, data_refs=['standard_points.points'])
    guard('curve_valid', '核验曲线适用范围、正斜率、质量判据及与样品波长一致性',
          'external_curve_quality_and_sample_method_compatibility', ['fit.slope', 'fit.intercept', 'fit.r_squared'], ['standard_nm', 'sample_nm'])
    group('preheat', '70℃水浴预热至清澈透明')
    transfer('sample_bath', '原样容器', '取样前水浴工位')
    call('preheat_set', 'water_bath.meta.set_temperature', '设置取样前水浴温度', {'temperature_c': par('preheat_c')})
    call('preheat_start', 'water_bath.meta.start', '启动取样前水浴')
    wait('sample_clear', '等待实际温度到位并观察样品清澈透明，超时复核', 'warmup_s',
         'temperature_and_clarity_feedback', ['preheat_start.running'])
    group('homogenize', '搅拌均匀后准备取样')
    call('homogenize_speed', 'magnetic_stirrer.meta.set_speed', '设置取样前搅拌转速', {'speed_rpm': par('speed_rpm')})
    call('homogenize_start', 'magnetic_stirrer.meta.start', '搅拌原样，使样品均匀', {'object_id': val('原样容器')})
    guard('homogeneous', '等待均匀状态反馈，未满足则不取样', 'sample_homogeneous', ['homogenize_start.running'])
    call('homogenize_stop', 'magnetic_stirrer.meta.stop', '停止取样前搅拌')
    call('preheat_stop', 'water_bath.meta.stop', '停止取样前水浴')
    group('sample_weigh', '称量并记录实际取样质量')
    transfer('empty_flask', '100mL锥形瓶', '分析天平')
    call('empty_mass', 'robot.meta.read_balance_mass', '记录空锥形瓶质量', {'object_id': val('100mL锥形瓶')})
    guard('empty_stable', '确认空锥形瓶称量稳定', 'balance_stable', ['empty_mass.stable'])
    call('sample_dose', 'gravimetric_doser.meta.dispense', '按质量加入本次样品，不将0.1g换成0.1mL',
         {'source_object_id': val('原样容器'), 'target_object_id': val('100mL锥形瓶'), 'target_mass_g': par('sample_target_g')})
    guard('dosed', '确认加样结束且天平可稳定读数', 'mass_dose_finished', ['sample_dose.dose_complete'])
    group('actual_sample_weigh', '称量并记录样品实际重量m')
    call('loaded_mass', 'robot.meta.read_balance_mass', '记录锥形瓶与样品总质量', {'object_id': val('100mL锥形瓶')})
    guard('loaded_stable', '确认加样后称量稳定', 'balance_stable', ['loaded_mass.stable'])
    call('sample_mass', 'balance.meta.calculate_net_mass', '从两次称量计算实际样品净质量m',
         {'empty_mass_g': res('empty_mass.mass_g'), 'loaded_mass_g': res('loaded_mass.mass_g')}, data_refs=['empty_mass.mass_g', 'loaded_mass.mass_g'])
    guard('mass_valid', '确认实际样品净质量大于零', 'positive_sample_net_mass', ['sample_mass.net_mass_g'])
    group('methanol_addition', '向样品加入约50mL甲醇')
    transfer('flask_dose', '100mL锥形瓶', '甲醇加液工位')
    call('methanol', 'liquid_dispenser.meta.dispense', '向样品加入本次确认体积的分析纯甲醇',
         {'target_object_id': val('100mL锥形瓶'), 'volume_ml': par('methanol_ml')})
    guard('methanol_ok', '确认加液完成，容器余量与密封方式适用', 'methanol_dosed_and_capacity_safe', ['methanol.dispensed'])
    call('seal', 'robot.meta.place_vessel_lid', '锥形瓶加塞密封',
         {'lid_id': val('锥形瓶塞'), 'vessel_id': val('100mL锥形瓶'), 'placement_state': val('closed')})
    group('extraction', '40℃水浴磁力搅拌20分钟')
    transfer('flask_extract', '100mL锥形瓶', '甲醇提取水浴与磁力搅拌工位')
    call('extract_set', 'water_bath.meta.set_temperature', '设置甲醇提取水浴温度', {'temperature_c': par('extract_c')})
    call('extract_start', 'water_bath.meta.start', '启动甲醇提取水浴')
    guard('bath_ready', '等待40℃水浴到位且密封与安全条件满足', 'extraction_bath_temperature_and_seal_ready', ['extract_start.running', 'seal.lid_placed'], ['extract_c'])
    call('extract_speed', 'magnetic_stirrer.meta.set_speed', '设置提取搅拌转速', {'speed_rpm': par('speed_rpm')})
    call('extract_mix', 'magnetic_stirrer.meta.start', '启动样品甲醇提取搅拌', {'object_id': val('100mL锥形瓶')})
    wait('extract_hold', '搅拌20分钟并持续核对40℃水浴及密封反馈', 'extract_s',
         'temperature_stirring_and_seal_maintained', ['extract_mix.running'])
    call('extract_mix_stop', 'magnetic_stirrer.meta.stop', '停止甲醇提取搅拌')
    call('extract_heat_stop', 'water_bath.meta.stop', '停止甲醇提取水浴')
    group('cooling', '静置冷却至室温')
    transfer('flask_cool', '100mL锥形瓶', '静置冷却工位')
    wait('cool', '等待样品冷却至现场室温，不以等待时长代替温度反馈', 'cooldown_s', 'sample_at_measured_room_temperature')
    group('primary_volume', '用甲醇首次定容至100mL')
    guard('volume_method', '确认首次定容器具、开启容器及可能的转移方法', 'external_primary_volume_method', requires=['primary_profile'])
    primary = call('primary_volume', 'volumetric_station.meta.fill_to_mark', '按登记方法完成首次甲醇定容',
         {'solvent_id': val('分析纯甲醇'), 'target_volume_ml': par('primary_ml')})
    primary['requires'].append('primary_profile')
    guard('primary_valid', '确认首次定容完成且样液已按方法混匀', 'primary_volume_and_mix_verified', ['primary_volume.volume_verified'])
    group('filter_setup', '准备滤纸与过滤接液装置')
    guard('filter_ready', '确认滤纸规格、过滤供液、废液容器与接液切换配置', 'external_filtration_setup_ready')
    group('discard_filtrate', '弃去初滤液25mL')
    call('discard', 'filtration_station.meta.collect_volume', '将初滤液25mL收集到甲醇废液容器',
         {'source_object_id': val('首次定容提取液'), 'target_object_id': val('甲醇废液容器'), 'volume_ml': par('discard_ml')})
    guard('discard_ok', '确认已弃去初滤液25mL，之后才切换保留滤液', 'discarded_volume_verified', ['discard.volume_verified'])
    group('collect_filtrate', '收集后续滤液')
    call('collect', 'filtration_station.meta.collect_volume', '收集后续滤液到洁净接液容器',
         {'source_object_id': val('首次定容提取液'), 'target_object_id': val('保留滤液容器'), 'volume_ml': par('retained_ml')})
    guard('collect_ok', '确认滤液体积足够后续移取且无污染', 'retained_volume_and_dead_volume_verified', ['collect.volume_verified'], ['retained_ml', 'aliquot_ml'])
    group('aliquot', '移取1mL滤液至100mL容量瓶')
    call('pipette_pick', 'robot.meta.envelop_grasp', '夹取经确认规格的移液管或适配工具', {'object_id': val('滤液移液工具')})
    call('pipette_source', 'robot.meta.move_grasped_object', '移液工具对准保留滤液容器', {'object_id': val('滤液移液工具'), 'target_location_id': val('保留滤液容器液面')})
    call('aspirate', 'robot.meta.aspirate_liquid', '吸取1mL保留滤液', {'tool_id': val('滤液移液工具'), 'source_object_id': val('保留滤液容器'), 'volume_ml': par('aliquot_ml')})
    call('pipette_target', 'robot.meta.move_grasped_object', '移液工具对准100mL容量瓶', {'object_id': val('滤液移液工具'), 'target_location_id': val('100mL容量瓶口')})
    call('dispense', 'robot.meta.dispense_liquid', '将1mL滤液加入100mL容量瓶', {'tool_id': val('滤液移液工具'), 'target_object_id': val('100mL容量瓶'), 'volume_ml': par('aliquot_ml')})
    guard('aliquot_ok', '确认滤液移取完成', 'aliquot_verified', ['aspirate.aspiration_verified', 'dispense.dispense_verified'])
    call('pipette_return_move', 'robot.meta.move_grasped_object', '将滤液移液工具移回工具座',
         {'object_id': val('滤液移液工具'), 'target_location_id': val('移液工具座')})
    call('pipette_return_place', 'robot.meta.release_object', '放回滤液移液工具',
         {'object_id': val('滤液移液工具'), 'target_location_id': val('移液工具座'), 'purpose': val('place')})
    group('secondary_volume', '用甲醇二次定容至100mL')
    call('secondary_volume', 'volumetric_station.meta.fill_to_mark', '用甲醇定容100mL容量瓶至刻度',
         {'object_id': val('100mL容量瓶'), 'solvent_id': val('分析纯甲醇'), 'target_volume_ml': par('secondary_ml')})
    guard('secondary_valid', '确认二次定容及混匀完成', 'secondary_volume_and_mix_verified', ['secondary_volume.volume_verified'])
    group('uv_blank', '254nm设置处理甲醇空白参比')
    call('sample_wavelength', 'uv_spectrophotometer.meta.set_wavelength', '设置样品检测波长254nm', {'wavelength_nm': par('sample_nm')})
    guard('cuvette_blank', '按仪器方法装入处理甲醇空白并确认比色皿状态', 'external_blank_cuvette_loaded', requires=['blank_profile'])
    call('blank', 'uv_spectrophotometer.meta.set_blank', '使用本次处理甲醇空白设置参比', {'blank_id': val('处理甲醇空白')})
    group('uv_measure', '检测样品并读取吸光度')
    guard('cuvette_sample', '按仪器方法装入样品比色皿并确认测量就绪', 'external_sample_cuvette_loaded', ['blank.blank_set'])
    call('absorbance', 'uv_spectrophotometer.meta.read_absorbance', '读取二次定容样液吸光度', {'object_id': val('二次定容样液')})
    group('range_check', '吸光度是否在0.3～0.7之间？', diagram={'shape': 'condition', 'subtitle': '范围内：计算；超范围：人工处理', 'next_label': '是'})
    range_node = guard('range', '吸光度在规定范围内且读数有效？',
          {'type': 'absorbance_within_range', 'minimum_ref': 'abs_min', 'maximum_ref': 'abs_max', 'inclusive': True},
          ['absorbance.absorbance', 'absorbance.valid'], ['abs_min', 'abs_max'],
          display={'branch_labels': {'on_pass': '是，按回归方程计算', 'on_fail': '否，停止计算并人工确认'}})
    group('concentration', '按回归方程计算待测液浓度')
    call('concentration', 'uv_spectrophotometer.meta.calculate_concentration', '由吸光度和本次回归方程反算浓度',
         {'absorbance': res('absorbance.absorbance'), 'slope': res('fit.slope'), 'intercept': res('fit.intercept')},
         data_refs=['absorbance.absorbance', 'fit.slope', 'fit.intercept'])
    range_node.pop('next')
    range_node.update(on_pass='concentration', on_fail='range_review')
    group('content', '按确认方法换算含量与结果单位')
    call('content', 'uv_spectrophotometer.meta.convert_sample_content', '计算花椒麻味素含量与结果单位',
         {'concentration': res('concentration.concentration'), 'concentration_unit': par('concentration_unit'), 'sample_mass_g': res('sample_mass.net_mass_g'),
          'primary_volume_ml': par('primary_ml'), 'aliquot_ml': par('aliquot_ml'), 'secondary_volume_ml': par('secondary_ml')},
         data_refs=['concentration.concentration', 'sample_mass.net_mass_g'])
    nodes[-1]['requires'].append('content_profile')
    group('finish', '检测流程结束，结果待核验', control=True)
    node('complete', '记录结果、单位和数据来源，不代表已执行设备', 'end')
    group('range_review', '吸光度超范围：人工确认取样与复测方案', control=True)
    node('range_review', '停止计算，调整取样量及复测方法需人工确认，不自动重试', 'end')
    group('exception', '异常停机与人工复核', control=True, exception=True)
    call('stop_stirrer', 'magnetic_stirrer.meta.stop', '异常时请求停止磁力搅拌', on_error='review', on_timeout='review')
    call('stop_bath', 'water_bath.meta.stop', '异常时请求停止水浴加热', on_error='review', on_timeout='review')
    node('review', '停止下发，保留记录并人工复核', 'end')
    config = {'scenario_id': SID, 'name': NAME, 'knowledge_id': 'autolab.planner.' + SID, 'version': '0.4.2',
              'review_status': 'draft', 'source': SOURCE, 'entry': 'start', 'parameters': specs, 'nodes': nodes, 'phases': phases,
              'resource_file': 'data/huajiao-resources.json', 'external_modules': modules,
              'scope': '仅本次提供方法的完整花椒麻度检测编排草案。标准液配方、标准测量记录、处理甲醇空白、首次定容器具、含量换算方法和结果单位未由原文明确，必须分别补充并等待实际记录。不将约0.1g或约50mL当作实测值，不将样品254nm自动赋给标准液；不自动启用y=(x-0.0017)/(0.022m)，不自动调整超范围样品。外部制备、标准测量、装载比色皿等只登记等待接口，非已自动实现。',
              'blocked_request_patterns': [{'pattern': '跳过(?:空白|标准曲线|范围检查)|直接(?:套用|使用).*0\\.022', 'message': '本场景不能跳过空白、标准曲线或范围检查，也不能在单位与关系不明确时直接套用另列公式。'}],
              'limits': {'on_error': 'stop_and_request_review', 'on_timeout': 'stop_and_request_review'}}
    write('knowledge/planner_scenarios/huajiao_madu_detection.json', config)
    sources = []
    for path in [Path('D:/ResearchGroupProject/2026.11/花椒检测/花椒麻度检测方法.doc'),
                 ROOT.parent / 'doc_agent/output/花椒麻度检测-20261206-原生分解01/workflow.docx']:
        if path.exists():
            sources.append({'name': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    write('data/huajiao-resources.json', {'resources': [
        {'id': 'huajiao_bench', 'name': '花椒麻度检测工位（待绑定）', 'device_id': None,
         'notice': '标准液制备和测量数据、处理甲醇空白、比色皿装载及各方法配置需接入；现场安全与硬件校验未完成，不授权实机。',
         'equipment': ['紫外分光光度计', '水浴装置', '磁力搅拌器', '分析天平', '100mL锥形瓶', '滤纸及过滤装置', '移液管', '100mL容量瓶', '比色皿（规格需确认）'],
         'source_documents': sources}]})
    registry = read('knowledge/planner_scenarios/registry.json')
    entry = {'id': SID, 'name': NAME, 'engine': 'conditional', 'enabled': True,
             'file': 'knowledge/planner_scenarios/huajiao_madu_detection.json',
             'routing_patterns': ['花椒.*(?:麻度|麻味素|酰胺).*?(?:检测|测定|分析)?', '花椒麻味素含量'],
             'ui': {'handoff_required': False, 'parameter_mode': 'process'}}
    existing = next((e for e in registry['scenarios'] if e['id'] == SID), None)
    if existing is None:
        registry['scenarios'].append(entry)
    else:
        existing.update(entry)
    write('knowledge/planner_scenarios/registry.json', registry)
    templates = read('data/robot-action-templates.json')
    templates['library_version'] = lib['schema_version']
    write('data/robot-action-templates.json', templates)
    package = read('PACKAGE_INFO.json')
    for key, category in [('instrument_meta_operations', 'instrument'), ('robot_meta_operations', 'robot'), ('laboratory_meta_operations', 'lab')]:
        package['source_data'][key] = sum(o['category'] == category for o in lib['meta_operations'])
    package['source_data'].update(instrument_groups=len(lib['instruments']), total_meta_operations=len(lib['meta_operations']),
        single_action_operations=sum(o.get('extensions', {}).get('operation_granularity') == 'single_action' for o in lib['meta_operations']))
    write('PACKAGE_INFO.json', package)


if __name__ == '__main__':
    build()
