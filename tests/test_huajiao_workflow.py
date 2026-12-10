import json
import unittest
from copy import deepcopy

from backend.planner.conditional import plan_conditional, validate_scenario
from backend.planner.scenarios import ROOT, load_config, resolve
from backend.planner.types import PlannerRequest


class HuajiaoWorkflowTests(unittest.TestCase):
    def plan(self, complete=False, model=None, extra=''):
        config = load_config('huajiao_madu_detection')
        text = '执行一次完整的花椒麻度检测实验'
        if complete:
            # Test-only declarations; these IDs do not assert that real records exist.
            values = {'sample_target_g': 0.1, 'methanol_ml': 50, 'standard_nm': 254,
                      'speed_rpm': 200, 'warmup_s': 600, 'cooldown_s': 600,
                      'timeout_s': 30, 'interval_s': 1, 'retained_ml': 5}
            for key, spec in config['parameters'].items():
                if 'default' in spec:
                    continue
                value = 'test_record_' + key if spec['type'] == 'string' else values[key]
                text += f"；{spec['label']}：{value}{spec.get('unit', '')}"
        return plan_conditional(PlannerRequest(scenario_id='huajiao_madu_detection', text=text + extra,
            knowledge_mode='demo', model_mode='deepseek' if model else 'deterministic'), model)

    def test_routes_are_separate(self):
        for text in ('执行一次完整的花椒麻度检测实验', '花椒麻味素含量检测', '花椒酰胺测定'):
            self.assertEqual(resolve(text)['scenario_id'], 'huajiao_madu_detection')
        self.assertEqual(resolve('模拟油脂提取实验')['scenario_id'], 'soxhlet_simulation')
        self.assertEqual(resolve('油脂提取实验')['scenario_id'], 'leather_fat_extraction')

    def test_document_values_and_unknowns_are_not_mixed(self):
        result = self.plan()
        self.assertEqual(result['status'], 'needs_input', result['issues'])
        definition = result['workflow_definition']
        params = definition['parameters']
        for key, value in [('preheat_c', 70), ('extract_c', 40), ('extract_s', 1200), ('primary_ml', 100),
                           ('discard_ml', 25), ('aliquot_ml', 1), ('secondary_ml', 100), ('sample_nm', 254)]:
            self.assertEqual(params[key]['value'], value)
            self.assertEqual(params[key]['source'], 'provided_document')
        for key in ('sample_target_g', 'methanol_ml', 'standard_nm', 'series_profile', 'dataset_id', 'content_profile'):
            self.assertNotIn(key, params)
        self.assertEqual({c['field'] for c in definition['clarifications']}, {'sample_target_g', 'methanol_ml'})
        missing = {c['field']: c for c in [*definition['clarifications'], *definition['pending_requirements']]}
        self.assertEqual(missing['sample_target_g']['draft_default'], 0.1)
        self.assertEqual(missing['methanol_ml']['draft_default'], 50)
        self.assertNotIn('draft_default', missing['standard_nm'])
        self.assertFalse(any(i['code'] == 'INVALID_WORKFLOW' for i in result['issues']))
        self.assertTrue(any(n['status'] == 'covered' for n in definition['nodes']))

    def test_task_inputs_allow_draft_without_device_settings_or_runtime_data(self):
        result = self.plan(extra='；本次目标取样质量：0.1g；首次甲醇加入量：50mL')
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        wf = result['workflow_definition']
        self.assertTrue(wf['readiness']['draft_ready'])
        self.assertFalse(wf['readiness']['execution_ready'])
        self.assertEqual(wf['method_fields'], [])
        self.assertFalse(wf['readiness']['external_modules_ready'])
        self.assertEqual(len(wf['external_modules']), 4)
        self.assertEqual(wf['clarifications'], [])
        self.assertEqual(len(wf['pending_requirements']), 13)
        nodes = {n['id']: n for n in wf['nodes']}
        self.assertEqual(nodes['standard_points']['status'], 'needs_input')
        self.assertFalse(nodes['standard_points']['planning_blocked'])
        self.assertNotIn('timeout_s', wf['parameters'])
        self.assertFalse(result['reasoning_trace']['validation']['parameters_complete'])
        self.assertFalse(result['execution_allowed'])

    def test_method_description_is_not_treated_as_an_executable_profile_id(self):
        result = self.plan(True)
        nodes = {n['id']: n for n in result['workflow_definition']['nodes']}
        self.assertIn('resource_ref', nodes['primary_volume']['arguments']['method_profile_id'])
        self.assertIn('resource_ref', nodes['content']['arguments']['method_profile_id'])
        self.assertTrue(result['workflow_definition']['physical_requirements'])

    def test_verified_source_values_are_not_reextracted_by_model(self):
        class Model:
            def generate(self, messages, **kwargs):
                prompt = json.loads(messages[-1]['content'])
                self_test.assertNotIn('sample_nm', prompt['parameters'])
                self_test.assertNotIn('timeout_s', prompt['parameters'])
                self_test.assertNotIn('dataset_id', prompt['parameters'])
                self_test.assertEqual(prompt['verified_parameters']['sample_nm']['value'], 254)
                return json.dumps({'parameters': {'sample_nm': {'value': 999, 'quote': 'incorrect', 'token': '999'}},
                                   'unresolved_requests': []}), {'used': True}
        self_test = self
        result = self.plan(model=Model(), extra='；本次目标取样质量：0.1g；首次甲醇加入量：50mL')
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertEqual(result['workflow_definition']['parameters']['sample_nm']['value'], 254)

    def test_operator_text_does_not_replace_external_module_configuration(self):
        result = self.plan(extra='；本次目标取样质量：0.1g；首次甲醇加入量：50mL；'
                          '甲醇空白如何处理：使用甲醇作为空白。具体处理步骤需现场确认。')
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertNotIn('blank_profile', result['workflow_definition']['parameters'])
        self.assertTrue(any(f['field'] == 'blank_profile' and f['provider'] == 'sample_preparation'
                            for f in result['workflow_definition']['pending_requirements']))
        self.assertFalse(result['workflow_definition']['readiness']['execution_ready'])

    def test_external_controls_are_not_user_or_model_parameters(self):
        class Model:
            def generate(self, messages, **kwargs):
                data = json.loads(messages[-1]['content'])
                for key in ('speed_rpm', 'standard_nm', 'series_profile', 'blank_profile', 'content_profile'):
                    self_test.assertNotIn(key, data['parameters'])
                return json.dumps({'parameters': {'speed_rpm': {'value': 30}, 'standard_nm': {'value': 0.5}},
                                   'unresolved_requests': []}), {'used': True}
        self_test = self
        result = self.plan(model=Model(), extra='；本次目标取样质量：0.1g；首次甲醇加入量：50mL；'
                          '磁力搅拌转速：30rpm；标准液检测波长（需单独确认）：0.5nm')
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertNotIn('speed_rpm', result['workflow_definition']['parameters'])
        self.assertNotIn('standard_nm', result['workflow_definition']['parameters'])
        self.assertEqual(result['generation']['external_module_fields_not_bound'], ['speed_rpm', 'standard_nm'])
        self.assertFalse(result['workflow_definition']['readiness']['external_modules_ready'])
        self.assertFalse(result['execution_allowed'])

    def test_external_ownership_cannot_be_replaced_by_defaults_or_ready_claims(self):
        config = load_config('huajiao_madu_detection')
        bad = deepcopy(config)
        bad['parameters']['speed_rpm'].update(default=200, document_quote='not a module response')
        with self.assertRaises(ValueError):
            validate_scenario(bad)
        bad = deepcopy(config)
        bad['external_modules'][0]['status'] = 'ready'
        with self.assertRaises(ValueError):
            validate_scenario(bad)
        bad = deepcopy(config)
        bad['parameters']['speed_rpm']['provider'] = 'uv_detection'
        with self.assertRaises(ValueError):
            validate_scenario(bad)

    def test_unfilled_suggestions_and_execution_fields_are_not_sent_for_ai_extraction(self):
        class Model:
            def generate(self, messages, **kwargs):
                data = json.loads(messages[-1]['content'])
                self_test.assertNotIn('draft_default', data['parameters']['sample_target_g'])
                self_test.assertNotIn('draft_default', data['parameters']['methanol_ml'])
                self_test.assertNotIn('dataset_id', data['parameters'])
                self_test.assertNotIn('timeout_s', data['parameters'])
                return '{"parameters":{},"unresolved_requests":[]}', {'used': True}
        self_test = self
        self.assertEqual(self.plan(model=Model())['status'], 'needs_input')

    def test_complete_definition_retains_single_action_cards_and_data_lineage(self):
        result = self.plan(True)
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertFalse(result['execution_allowed'])
        nodes = {n['id']: n for n in result['workflow_definition']['nodes']}
        lib = json.loads((ROOT / 'data/meta-operations.json').read_text(encoding='utf-8'))
        ops = {o['id']: o for o in lib['meta_operations']}
        for n in nodes.values():
            if n.get('operation_id'):
                self.assertIn(n['operation_id'], ops)
                self.assertEqual(ops[n['operation_id']]['extensions']['operation_granularity'], 'single_action')
        self.assertEqual(nodes['sample_mass']['arguments']['empty_mass_g'], {'result_ref': 'empty_mass.mass_g'})
        self.assertEqual(nodes['content']['arguments']['sample_mass_g'], {'result_ref': 'sample_mass.net_mass_g'})
        self.assertEqual(nodes['concentration']['arguments']['absorbance'], {'result_ref': 'absorbance.absorbance'})
        self.assertEqual(nodes['fit']['arguments']['points'], {'result_ref': 'standard_points.points'})
        self.assertEqual(nodes['standard_points']['check']['type'], 'external_standard_dataset')
        self.assertNotIn('aspirate_liquid', nodes['sample_dose']['operation_id'])
        self.assertIn('series_profile', nodes['standards_ready']['requires'])
        self.assertNotIn('series_profile', nodes['blank_ready']['requires'])

    def test_out_of_range_goes_to_human_not_automatic_retry_or_calculation(self):
        nodes = {n['id']: n for n in self.plan(True)['workflow_definition']['nodes']}
        self.assertEqual(nodes['range']['on_pass'], 'concentration')
        self.assertEqual(nodes['range']['on_fail'], 'range_review')
        self.assertNotIn('next', nodes['range'])
        self.assertEqual(nodes['range_review']['kind'], 'end')
        self.assertNotIn('on_fail', nodes['range_review'])
        self.assertNotIn('0.022', json.dumps([n.get('input_bindings', {}) for n in nodes.values()]))

    def test_document_stage_numbers_match_p01_through_p09(self):
        wf = self.plan(True)['workflow_definition']
        phases = [p for p in wf['phases'] if p.get('document_step_id')]
        self.assertEqual([p['id'] for p in phases], [f'P{i:02}' for i in range(1, 10)])
        self.assertTrue(all(p['label'].startswith(p['id'] + ' ') for p in phases))
        nodes = {n['id']: n for n in wf['nodes']}
        for key, stage in [('ventilation','P01'), ('blank_ready','P02'), ('fit','P03'),
                           ('sample_dose','P04'), ('loaded_mass','P05'), ('sample_mass','P05'),
                           ('extract_mix','P06'), ('primary_volume','P06'), ('discard','P07'),
                           ('secondary_volume','P07'), ('absorbance','P08'), ('range','P09'), ('content','P09')]:
            self.assertEqual(nodes[key]['phase_id'],stage,key)
        self.assertTrue(all(n['phase_id'] in {p['id'] for p in wf['phases']} for n in nodes.values()))

    def test_source_threshold_is_not_silently_replaced(self):
        self.assertEqual(self.plan(extra='；吸光度下限：0.8')['status'], 'conflict')
        self.assertEqual(self.plan(extra='；甲醇提取搅拌时长：20分钟')['workflow_definition']['parameters']['extract_s']['value'], 1200)

    def test_user_facing_phases_keep_source_titles_and_registered_capabilities(self):
        wf = self.plan()['workflow_definition']
        for phase in wf['phases']:
            self.assertTrue(phase['diagram']['user_facing'])
            self.assertTrue(phase['diagram']['subtitle'])
            if phase.get('document_step_id'):
                self.assertTrue(phase['document_label'])
                self.assertTrue(phase['diagram']['pending_note'])
        phases = {p['id']: p for p in wf['phases']}
        self.assertIn('搅拌均匀', phases['P04']['label'])
        self.assertIn('均质', phases['P04']['document_label'])
        self.assertIn('静置冷却至室温', phases['P06']['diagram']['subtitle'])
        self.assertIn('100mL锥形瓶', phases['P04']['diagram']['subtitle'])
        self.assertIn('{{sample_target_g}}', phases['P04']['diagram']['subtitle'])
        self.assertIn('{{methanol_ml}}', phases['P06']['diagram']['subtitle'])
        self.assertIn('磁力搅拌器及搅拌棒', phases['P06']['diagram']['subtitle'])
        self.assertIn('加塞密封', phases['P06']['diagram']['subtitle'])
        self.assertEqual(phases['P09']['diagram']['shape'], 'condition')
        with (ROOT / 'data/meta-operations.json').open(encoding='utf-8') as stream:
            operations = {o['id']: o for o in json.load(stream)['meta_operations']}
        for node in wf['nodes']:
            if node.get('operation_id'):
                self.assertIn(node['operation_id'], operations)
                self.assertEqual(node['operation_version'], operations[node['operation_id']]['version'])
        self.assertFalse(wf['execution_allowed'])

    def test_ai_uses_same_registered_definition(self):
        class Model:
            def generate(self, messages, **kwargs):
                return '{"parameters":{},"unresolved_requests":[]}', {'used': True, 'runtime': 'test'}
        result = self.plan(True, Model())
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertTrue(result['generation']['used'])

    def test_model_unit_error_identifies_the_field_without_bypassing_validation(self):
        class Model:
            def generate(self, messages, **kwargs):
                return json.dumps({'parameters': {'sample_target_g': {'value': 0.1, 'token': '0.1',
                    'quote': '本次目标取样质量0.1毫克'}}, 'unresolved_requests': []}), {'used': True}
        result = self.plan(model=Model(), extra='；本次目标取样质量0.1毫克')
        self.assertEqual(result['status'], 'model_error')
        issue = next(i for i in result['issues'] if i['code'] == 'EXTRACTION_MODEL_ERROR')
        self.assertIn('本次目标取样质量', issue['message'])
        self.assertIn('数值或单位与原文不一致', issue['message'])
        self.assertFalse(result['execution_allowed'])


if __name__ == '__main__':
    unittest.main()
