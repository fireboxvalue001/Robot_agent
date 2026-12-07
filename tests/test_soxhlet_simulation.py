import json
import unittest

from backend.planner.conditional import plan_conditional
from backend.planner.scenarios import ROOT, get_entry, load_config, resolve
from backend.planner.types import PlannerRequest


class SoxhletSimulationTests(unittest.TestCase):
    def plan(self, complete=False, model=None, text='进行模拟油脂抽提完整流程'):
        config = load_config('soxhlet_simulation')
        if complete:
            text += '；' + '；'.join(f"{p['label']}：{p['draft_default']}{p['unit']}" for p in config['parameters'].values() if 'draft_default' in p)
        return plan_conditional(PlannerRequest(scenario_id='soxhlet_simulation', text=text,
            knowledge_mode='demo', model_mode='deepseek' if model else 'deterministic'), model)

    def test_scene_routing_is_independent(self):
        for text in ('模拟油脂抽提', '索氏提取器模拟', '模拟索氏提取器',
                     '执行一次完整的模拟油脂提取实验', '执行一次完整的模拟油脂抽提实验',
                     '模拟的油脂提取实验', '油脂提取模拟', '模拟索式提取器'):
            self.assertEqual(resolve(text)['scenario_id'], 'soxhlet_simulation')
        for text in ('执行一次完整的油脂提取实验', '实验室皮革油脂抽提', '索氏提取器抽提皮革'):
            self.assertEqual(resolve(text)['scenario_id'], 'leather_fat_extraction')
        self.assertEqual(resolve('皮革油脂抽提')['scenario_id'], 'leather_fat_extraction')
        self.assertEqual(resolve('湿式检测清水测试')['scenario_id'], 'wet_detection_demo')
        self.assertIn('实验室', get_entry('leather_fat_extraction')['name'])

    def test_missing_parameters_do_not_hide_matched_nodes(self):
        result = self.plan()
        self.assertEqual(result['status'], 'needs_input', result['issues'])
        nodes = result['workflow_definition']['nodes']
        self.assertTrue(any(n['status'] == 'covered' for n in nodes))
        self.assertTrue(any(n['status'] == 'needs_input' for n in nodes))
        fields = result['workflow_definition']['clarifications']
        self.assertTrue(all('draft_default' in f for f in fields if f['kind'] == 'parameter'))

    def test_complete_plan_uses_only_registered_single_calls(self):
        result = self.plan(True)
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertFalse(result['execution_allowed'])
        workflow = result['workflow_definition']
        nodes = {n['id']: n for n in workflow['nodes']}
        lib = json.loads((ROOT / 'data/meta-operations.json').read_text(encoding='utf-8'))
        ops = {op['id']: op for op in lib['meta_operations']}
        for node in nodes.values():
            if node.get('operation_id'):
                self.assertIn(node['operation_id'], ops)
                self.assertEqual(ops[node['operation_id']]['extensions']['operation_granularity'], 'single_action')
        self.assertEqual(nodes['calculate']['data_refs'],
                         ['empty_flask_mass.mass_g', 'sample_mass.mass_g', 'final_flask_mass.mass_g'])
        self.assertEqual(nodes['empty_flask_mass']['arguments']['object_id'], nodes['final_flask_mass']['arguments']['object_id'])
        phases = [p for p in workflow['phases'] if not p.get('control') and not p.get('exception')]
        self.assertEqual(len(phases), 18)
        self.assertEqual([p['label'].split('. ')[0] for p in phases], [str(i) for i in range(1, 19)])
        self.assertFalse(any(p.get('diagram', {}).get('functions') for p in phases))
        self.assertNotEqual(nodes['dose']['phase_id'], nodes['sample_mass']['phase_id'])
        self.assertNotEqual(nodes['tube_joint']['phase_id'], nodes['condenser_joint']['phase_id'])
        self.assertFalse(any('丝杆夹爪' in n['label'] for n in nodes.values()))
        self.assertFalse(any(n.get('operation_id', '').endswith('.start') for n in nodes.values()))
        self.assertNotIn('leather', json.dumps(workflow['resources']))
        self.assertFalse(any('mass' in k for k in workflow['parameters']))

    def test_out_of_scope_is_not_accepted_as_simulation(self):
        result = self.plan(True, text='使用二氯甲烷进行真实加热和真实检测')
        self.assertEqual(result['status'], 'unsupported')
        self.assertFalse(result['execution_allowed'])

    def test_ai_preserves_the_same_scene_and_capabilities(self):
        class Model:
            def generate(self, messages, **kwargs):
                return '{"parameters":{},"unresolved_requests":[]}', {'used': True, 'runtime': 'test'}
        result = self.plan(True, Model())
        self.assertEqual(result['status'], 'logical_pass', result['issues'])
        self.assertEqual(result['scenario_id'], 'soxhlet_simulation')
        self.assertTrue(result['generation']['used'])


if __name__ == '__main__':
    unittest.main()
