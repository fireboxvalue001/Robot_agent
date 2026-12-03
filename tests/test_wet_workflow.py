import json
import unittest
from backend.planner.conditional import plan_conditional
from backend.planner.scenarios import ROOT, resolve
from backend.planner.types import PlannerRequest


class WetTests(unittest.TestCase):
    def plan(self, sid, complete=False, model=None):
        config = json.loads((ROOT / ('knowledge/planner_scenarios/'+sid+'.json')).read_text(encoding='utf-8'))
        text = '湿式检测清水测试'
        if complete:
            text += '；' + '；'.join(f"{p['label']}：{p['draft_default']}{p['unit']}" for p in config['parameters'].values())
        return plan_conditional(PlannerRequest(scenario_id=sid, text=text, knowledge_mode='demo',
                                             model_mode='deepseek' if model else 'deterministic'), model)

    def test_routing_and_missing_parameters(self):
        self.assertEqual(resolve('进行湿式检测清水测试')['scenario_id'], 'wet_detection_demo')
        self.assertEqual(resolve('湿式检测独立定量加料')['scenario_id'], 'wet_powder_demo')
        self.assertEqual(self.plan('wet_detection_demo')['status'], 'needs_input')

    def test_main_and_powder_remain_independent_and_safe(self):
        for sid in ('wet_detection_demo', 'wet_powder_demo'):
            result = self.plan(sid, True)
            self.assertEqual(result['status'], 'logical_pass', result['issues'])
            self.assertFalse(result['execution_allowed'])
            wf = result['workflow_definition']
            self.assertTrue(all(n['status'] == 'covered' for n in wf['nodes']))
            if sid == 'wet_detection_demo':
                self.assertFalse(any(n.get('operation_id', '').startswith('vibration_feeder') for n in wf['nodes']))
                self.assertTrue(any(n.get('check') == 'human_seal_confirmation' for n in wf['nodes']))
                self.assertFalse(any('read_result' in n.get('operation_id', '') for n in wf['nodes']))

    def test_ai_uses_same_registered_scene(self):
        class FakeModel:
            def generate(self, messages, **kwargs):
                return '{"parameters":{},"unresolved_requests":[]}', {'used':True,'runtime':'test'}
        self.assertEqual(self.plan('wet_detection_demo', True, FakeModel())['status'], 'logical_pass')
