import copy
import json
import unittest

from backend.planner.conditional import plan_conditional, validate_scenario
from backend.planner.extraction_policy import apply_extraction_policy
from backend.planner.scenarios import load_config
from backend.planner.types import PlannerRequest


class ExtractionParameterOwnershipTests(unittest.TestCase):
    def plan(self, sid='leather_fat_extraction', extra='', model=None, text='完整油脂提取流程'):
        return plan_conditional(PlannerRequest(scenario_id=sid, text=text + extra,
            model_mode='deepseek' if model else 'deterministic', knowledge_mode='demo'), model)

    def test_laboratory_only_requests_experimental_target(self):
        wf = self.plan()['workflow_definition']
        self.assertEqual({f['field'] for f in wf['clarifications']}, {'sample_target_g'})
        self.assertEqual(len(wf['pending_requirements']), 15)
        self.assertEqual(wf['clarifications'][0]['draft_default'], 5)
        self.assertNotIn('sample_target_g', wf['parameters'])
        for field in wf['pending_requirements']:
            self.assertEqual(field['source_policy'], 'external_module')
            self.assertNotIn('draft_default', field)
        self.assertEqual(wf['parameters']['minimum_reflux_cycles']['value'], 30)
        self.assertEqual(wf['parameters']['sample_dry_minutes']['value'], 360)
        self.assertEqual(wf['parameters']['sample_repeat_dry_minutes']['value'], 60)

    def test_module_text_cannot_bind_equipment_settings(self):
        result = self.plan(extra='；抽提取样目标质量：5g；回流检查间隔：0.2min；恒重最大循环次数：19次；'
                                '二氯甲烷单次加液量：99mL；空抽提瓶重复干燥时长：10min')
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        wf = result['workflow_definition']
        for key in ['monitor_minutes','max_cycles','solvent_ml','empty_repeat_dry_minutes']:
            self.assertNotIn(key, wf['parameters'])
        self.assertFalse(wf['readiness']['execution_ready'])
        self.assertFalse(wf['readiness']['external_modules_ready'])
        self.assertFalse(wf['execution_allowed'])

    def test_ai_cannot_supply_internal_controls_or_wait_times(self):
        test = self
        class Model:
            def generate(self, messages, **kwargs):
                prompt = json.loads(messages[-1]['content'])
                for field in ['monitor_minutes','bath_temperature_c','solvent_ml','max_doses','cool_timeout_minutes']:
                    test.assertNotIn(field, prompt['parameters'])
                    test.assertNotIn(field, prompt['verified_parameters'])
                return json.dumps({'parameters': {'solvent_ml': {'value': 99}, 'monitor_minutes': {'value': 1}},
                                   'unresolved_requests': []}), {'used': True}
        result = self.plan(extra='；抽提取样目标质量：5g', model=Model())
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertEqual(set(result['generation']['external_module_fields_not_bound']), {'solvent_ml','monitor_minutes'})

    def test_simulation_waits_belong_to_test_module(self):
        wf = self.plan('soxhlet_simulation', text='完整模拟油脂提取流程')['workflow_definition']
        self.assertEqual({f['field'] for f in wf['clarifications']}, {'volume_ml'})
        self.assertEqual(len(wf['pending_requirements']), 6)
        result = self.plan('soxhlet_simulation', extra='；模拟液加液量：20mL；模拟回流观察时长：50秒', text='完整模拟油脂提取流程')
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertNotIn('reflux_s', result['workflow_definition']['parameters'])
        self.assertFalse(result['execution_allowed'])

    def test_partial_controls_not_user_confirmation(self):
        wf = self.plan(text='皮革抽提；本次操作范围：抽提后恒重')['workflow_definition']
        self.assertEqual(wf['clarifications'], [])
        pending = {f['field']:f for f in wf['pending_requirements']}
        self.assertEqual(pending['scope_ready_final']['provider'], 'process_state')
        self.assertNotIn('solvent_ml', pending)
        specs = load_config('leather_fat_extraction')['parameters']
        self.assertTrue(all(field in specs or field.startswith('scope_ready_') for field in pending))

    def test_calculation_only_keeps_real_mass_inputs_not_hardware_fields(self):
        result = self.plan(text='皮革抽提；本次操作范围：含量计算')
        wf = result['workflow_definition']
        self.assertEqual({f['field'] for f in wf['clarifications']},
            {'scope_empty_check_constant_mass_g','scope_final_check_constant_mass_g','scope_sample_loaded_mass_mass_g'})
        self.assertTrue(any(n.get('formula') == 'extractable_content_from_dry_sample' for n in wf['nodes']))
        self.assertFalse(wf['execution_allowed'])

    def test_policy_is_idempotent_and_never_rewrites_nodes(self):
        for sid in ['leather_fat_extraction','soxhlet_simulation']:
            scene = load_config(sid)
            before = copy.deepcopy(scene)
            apply_extraction_policy(scene)
            self.assertEqual(scene, before)
            self.assertEqual(scene['nodes'], before['nodes'])
            validate_scenario(scene)


if __name__ == '__main__':
    unittest.main()
