from copy import deepcopy
import unittest

from pydantic import ValidationError

from backend.planner.conditional import plan_conditional
from backend.planner.editor import EditorValidationRequest, validate_editor
from backend.planner.types import PlannerRequest


class EditorValidationTests(unittest.TestCase):
    def reference(self, scenario='vd10_screen_robot_quality'):
        return plan_conditional(PlannerRequest(scenario_id=scenario, text='执行完整流程',
            knowledge_mode='demo', model_mode='deterministic'), None)['workflow_definition']

    def request(self, reference):
        return {'revision': 1, 'reference': reference, 'steps': [
            {'step_id': n['id'], 'operation_id': n['operation_id'], 'operation_version': n['operation_version'],
             'arguments': deepcopy(n['arguments'])} for n in reference['nodes'] if n.get('operation_id')]}

    def evaluate(self, body):
        return validate_editor(EditorValidationRequest(**body))

    def test_unchanged_projection_passes_local_checks_without_execution_permission(self):
        body = self.request(self.reference())
        original = deepcopy(body)
        result = self.evaluate(body)
        self.assertEqual(result['status'], 'valid', result['issues'])
        self.assertFalse(result['execution_allowed'])
        self.assertFalse(result['physical_ready'])
        self.assertEqual(body, original)

    def test_reorder_across_feedback_boundary_is_reported(self):
        body = self.request(self.reference())
        body['steps'][0], body['steps'][1] = body['steps'][1], body['steps'][0]
        result = self.evaluate(body)
        self.assertEqual(result['status'], 'invalid')
        self.assertTrue(any(i['code'] == 'ORDER_CONFLICT' for i in result['issues']))

    def test_deletion_reports_consumers_not_a_generic_dirty_state(self):
        body = self.request(self.reference())
        del body['steps'][0]
        result = self.evaluate(body)
        self.assertEqual(result['status'], 'invalid')
        self.assertTrue(any(i['code'] == 'MISSING_DEPENDENCY' and i['step_id'] for i in result['issues']))

    def test_new_card_reports_missing_arguments(self):
        body = self.request(self.reference())
        body['steps'].append({'step_id': 'manual_grasp', 'operation_id': 'robot.meta.envelop_grasp',
                              'operation_version': '1.0.0', 'arguments': {}})
        result = self.evaluate(body)
        self.assertEqual(result['status'], 'needs_input')
        self.assertTrue(any(i['code'] == 'MISSING_INPUT' and i['step_id'] == 'manual_grasp' for i in result['issues']))

    def test_same_operation_can_be_reused_with_unique_calls(self):
        body = self.request(self.reference())
        added = deepcopy(body['steps'][-1])
        added['step_id'] = 'another_read'
        body['steps'].append(added)
        self.assertEqual(self.evaluate(body)['status'], 'valid')
        body['steps'][-1]['step_id'] = body['steps'][0]['step_id']
        self.assertEqual(self.evaluate(body)['status'], 'invalid')

    def test_schema_and_result_reference_errors_are_precise(self):
        body = self.request(self.reference())
        body['steps'][0]['arguments']['target_control'] = 123
        self.assertTrue(any(i['code'] == 'INVALID_INPUT' for i in self.evaluate(body)['issues']))
        body['steps'][0]['arguments']['target_control'] = {'result_ref': 'unknown.missing'}
        self.assertTrue(any(i['code'] == 'UNKNOWN_RESULT' for i in self.evaluate(body)['issues']))
        body['steps'][0]['operation_version'] = 'wrong'
        self.assertTrue(any(i['code'] == 'VERSION_MISMATCH' for i in self.evaluate(body)['issues']))

    def test_incompatible_result_type_is_not_accepted_as_an_input(self):
        body = self.request(self.reference())
        body['steps'].append({'step_id': 'manual_grasp', 'operation_id': 'robot.meta.envelop_grasp',
            'operation_version': '1.0.0', 'arguments': {'object_id': {'result_ref': body['steps'][0]['step_id'] + '.action_verified'},
                                                     'control_profile_id': {'resource_ref': 'adapter.profile'}}})
        result = self.evaluate(body)
        self.assertEqual(result['status'], 'invalid')
        self.assertTrue(any(i['code'] == 'RESULT_TYPE_MISMATCH' for i in result['issues']))

    def test_existing_bounded_loops_are_not_reported_as_reverse_order(self):
        body = self.request(self.reference('leather_fat_extraction'))
        result = self.evaluate(body)
        self.assertEqual(result['error_count'], 0, [i for i in result['issues'] if i['severity'] == 'error'])

    def test_external_pending_fields_remain_distinct_from_editor_errors(self):
        wf = plan_conditional(PlannerRequest(scenario_id='huajiao_madu_detection', text='执行花椒麻度检测；本次目标取样质量：0.1g；首次甲醇加入量：50mL',
            knowledge_mode='demo', model_mode='deterministic'), None)['workflow_definition']
        result = self.evaluate(self.request(wf))
        self.assertEqual(result['status'], 'valid', result['issues'])
        self.assertTrue(any(i['severity'] == 'warning' for i in result['issues']))
        self.assertFalse(result['execution_allowed'])

    def test_empty_and_malformed_requests(self):
        self.assertEqual(self.evaluate({'revision': 3, 'steps': []})['status'], 'invalid')
        with self.assertRaises(ValidationError):
            EditorValidationRequest(revision=1, steps=[], reference={'nodes': None})
        with self.assertRaises(ValidationError):
            EditorValidationRequest(revision=1, steps=[], execution_allowed=True)


if __name__ == '__main__':
    unittest.main()
