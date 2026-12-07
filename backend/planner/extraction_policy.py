"""Parameter ownership and source-preserving presentation for extraction scenes."""
import json


def _module(scene, key, label, fields, responsibilities):
    for field in fields:
        spec = scene['parameters'][field]
        for name in ('default', 'draft_default', 'draft_default_note'):
            spec.pop(name, None)
        spec.update(stage='execution', provider=key, source_policy='external_module',
                    instruction='由' + label + '按确认的方法和设备配置提供，不由用户或AI填入。')
    return {'id': key, 'label': label, 'status': 'pending', 'parameter_fields': fields,
            'responsibilities': responsibilities}


def apply_extraction_policy(scene):
    """Do not modify nodes, bindings, methods, branches, or the C2 library."""
    sid = scene['scenario_id']
    if sid == 'leather_fat_extraction':
        target = scene['parameters']['sample_target_g']
        target.update(type='number', stage='planning', parameter_role='experiment_input',
                      draft_default=target.pop('default', target.get('draft_default', 5)),
                      draft_default_note='原文为约5g的目标取样量；由用户核对后选择，不是实际投入质量。')
        scene['parameters']['minimum_reflux_cycles']['parameter_role'] = 'experiment_requirement'
        scene['external_modules'] = [
            _module(scene, 'motion_control', '机器人动作控制模块',
                    ['max_cut_actions', 'max_collection_actions'], ['剪切和碎屑收集次数保护', '返回完成或停止反馈']),
            _module(scene, 'liquid_control', '加液与液位控制模块',
                    ['solvent_ml', 'max_doses', 'siphon_timeout_minutes'],
                    ['单次计量剂量、容量及加液上限', '由实际液位和虹吸反馈判断加液完成']),
            _module(scene, 'thermal_control', '温控与设备安全模块',
                    ['bath_temperature_c', 'evaporation_temperature_c', 'cool_limit_c'],
                    ['抽提和挥发工位的控温配置', '安全拆卸温度、互锁及停止反馈']),
            _module(scene, 'process_control', '过程监测模块',
                    ['extraction_timeout_hours', 'monitor_minutes', 'max_cycles',
                     'cool_timeout_minutes', 'solvent_timeout_minutes'],
                    ['轮询间隔、安全超时与重复保护', '实际循环计数、状态反馈和异常停止，不用时间推算回流次数']),
            _module(scene, 'drying_method', '干燥方法模块',
                    ['empty_repeat_dry_minutes', 'residue_repeat_cool_minutes'],
                    ['按确认方法提供原文未明确的复烘或冷却条件', '不得从其他阶段借用时长']),
        ]
        subtitles = {
            'task_entry': '检查通风，核对样品与器具',
            'weighing': '相邻两次质量差≤{{weighing_threshold_mg}} mg？',
            'preparation': '切成边长约{{cut_size_cm}}cm的小块并混匀；每样两份独立平行样',
            'sample_drying': '相邻两次质量差≤{{sample_threshold_mg}} mg？',
            'sample': '称取本次目标量的干样装入滤纸筒，上下覆盖薄层脱脂棉',
            'empty': '相邻两次质量差≤{{empty_threshold_mg}} mg？',
            'assembly': '从索氏抽提器的抽提室上口加液；首次虹吸后补至约半高',
            'startup': '先确认冷凝水正常流通，再启动抽提加热',
            'extraction': '每份试样完成至少{{minimum_reflux_cycles}}次完整回流；加液虹吸不计数',
            'disassembly': '萃取液回原瓶后停热、冷却拆卸，再在通风橱内原工位挥发除溶剂\n无可见游离溶剂仅为停止参考，保留后续残留检查',
            'solvent_removal': '在通风橱内按既定方法挥发除去二氯甲烷，保留残留检查',
            'final': '相邻两次质量差≤{{final_threshold_mg}} mg？',
            'result': '由空瓶、抽提后总质量和实际投入干样质量计算含量',
            'exceptions': '停止相关设备，保留记录并人工检查',
        }
        for phase in scene['phases']:
            diagram = phase.setdefault('diagram', {})
            diagram.update(user_facing=True, preserve_title=True, subtitle=subtitles[phase['id']])
            if phase['id'] in {'assembly', 'extraction'}:
                phase.setdefault('document_label', phase['label'])
                phase['label'] = '6. 索氏抽提器加液与安装' if phase['id'] == 'assembly' else '8. 索氏抽提与回流计数'
        scene['version'] = '0.5.0'
    elif sid == 'soxhlet_simulation':
        scene['parameters']['volume_ml'].update(stage='planning', parameter_role='experiment_input')
        scene['external_modules'] = [
            _module(scene, 'simulation_control', '模拟流程控制模块',
                    ['dry_s', 'flask_dry_s', 'reflux_s', 'interval_s', 'timeout_s'],
                    ['模拟步骤等待、检查间隔和安全超时', '返回测试完成反馈，不表示真实烘干或回流']),
            _module(scene, 'equipment_safety', '台架设备安全模块', ['cool_c'],
                    ['按测试台架配置提供拆卸条件', '保留温度和无压力检查，不从用户文字判定可拆卸']),
        ]
        subtitles = {
            'prepare': '使用清水和可装填小块，不启动真实加热',
            'empty_weigh': '称量空提取瓶，并保存本次读数',
            'dose_liquid': '按本次加液量向提取瓶加入清水，检查有无溢出',
            'sample_weigh': '称量待装填样品，并保存实际质量',
            'load_thimble': '将小块装入滤纸筒，确认装填完成',
            'sample_dry': '将滤纸筒放入模拟烘干箱，不启动加热',
            'place_flask': '将提取瓶放稳在支撑底座上',
            'install_tube': '将索氏提取管连接到提取瓶，并固定稳妥',
            'insert_thimble': '把滤纸筒放入索氏提取管的抽提室',
            'install_condenser': '连接冷凝管与索氏提取管，并固定稳妥',
            'check_assembly': '检查玻璃接口、固定夹和冷却水管连接',
            'cooling_water': '冷却水下口进入、上口流出，检查流通和泄漏',
            'simulate_reflux': '仅验证模拟抽提状态，不启动加热或声称真实萃取',
            'cool_disassemble': '确认可安全拆卸后，依次拆下冷凝管和提取管',
            'recover_liquid': '把提取瓶中的清水倒入回收杯，不代表溶剂回收',
            'remove_sample': '取下样品包，移至指定位置',
            'flask_dry': '将提取瓶放入模拟烘干箱，不启动加热',
            'cool_weigh': '确认取放安全后称量提取瓶，保留实际读数',
            'calculate_content': '使用本次称量数据作计算演示，不作为检测结果',
            'finish': '保存本次系统验证记录',
            'exception': '停止测试并保留记录，由人员检查',
        }
        for phase in scene['phases']:
            phase['diagram'] = {'user_facing': True, 'preserve_title': True,
                                'subtitle': subtitles[phase['id']]}
        scene['version'] = '0.3.0'
    return scene


def scope_module_projection(scenario):
    """Keep only relevant contracts after partial-scope parameter pruning."""
    if not scenario.get('external_modules'):
        return
    modules = []
    for module in scenario['external_modules']:
        fields = [field for field in module['parameter_fields'] if field in scenario['parameters']]
        if fields:
            modules.append({**module, 'parameter_fields': fields})
    gates = []
    for field, spec in scenario['parameters'].items():
        if not field.startswith('scope_ready_'):
            continue
        spec.update(stage='execution', source_policy='external_module', provider='process_state',
                    instruction='由过程状态模块核对实际前置状态；不要求用户勾选设备就绪，不接受文字作为设备执行授权。')
        gates.append(field)
    if gates:
        modules.append({'id': 'process_state', 'label': '过程状态模块', 'status': 'pending',
                        'parameter_fields': gates, 'responsibilities': ['提供局部任务实际入口状态及已有过程记录']})
    scenario['external_modules'] = modules
    for phase in scenario['phases']:
        if phase.get('diagram', {}).get('user_facing'):
            continue
        subtitle = '仅编排本次选择的操作'
        if phase['id'] == 'scope_inputs':
            subtitle = '使用同一试样已有的真实质量数据，不生成虚构测量值'
        elif phase['id'] == 'scope_safety':
            subtitle = '检查通风与必要环境条件'
        elif phase['id'].startswith('scope_after_'):
            subtitle = '确认加热停止并安全冷却'
        elif phase['id'] == 'scope_end':
            subtitle = '保存本次操作记录'
        phase['diagram'] = {'user_facing': True, 'preserve_title': True, 'subtitle': subtitle}


if __name__ == '__main__':
    from .scenarios import ROOT
    for filename in ('leather_extraction.json', 'soxhlet_simulation.json'):
        path = ROOT / 'knowledge/planner_scenarios' / filename
        scene = apply_extraction_policy(json.loads(path.read_text(encoding='utf-8')))
        path.write_text(json.dumps(scene, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
