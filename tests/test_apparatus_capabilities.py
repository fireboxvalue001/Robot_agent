import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from backend.planner.build_apparatus_data import extend_library
from backend.server import get_meta_operation_capabilities, get_robot_action_templates

ROOT = Path(__file__).resolve().parents[1]


class ApparatusCapabilitiesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = json.loads((ROOT / 'data/meta-operations.json').read_text(encoding='utf-8'))
        cls.operations = {op['id']: op for op in cls.library['meta_operations']}
        cls.additions = [op for op in cls.operations.values() if op.get('extensions', {}).get('apparatus_interface')]

    def test_schema_unique_ids_and_idempotent_registration(self):
        schema = json.loads((ROOT / 'schemas/meta-operation-library.schema.json').read_text(encoding='utf-8'))
        Draft202012Validator(schema).validate(self.library)
        self.assertEqual(len(self.operations), len(self.library['meta_operations']))
        device_ids = [device['id'] for device in self.library['instruments']]
        self.assertEqual(len(set(device_ids)), len(device_ids))
        self.assertTrue({'mortar', 'water_pump', 'microwave', 'touchscreen'} <= set(device_ids))
        self.assertEqual(extend_library(self.library), self.library)

    def test_new_actions_are_single_interface_only_steps_without_execution_defaults(self):
        self.assertEqual(len(self.additions), 8)
        for operation in self.additions:
            with self.subTest(operation=operation['id']):
                self.assertEqual(operation['status'], 'interface_only')
                self.assertEqual(operation['execution_policy'], 'interface_only')
                self.assertEqual(operation['failure_policy'], {'default_action': 'stop', 'max_retries': 0})
                children = operation['operation_tree']['children']
                self.assertEqual(len(children), 1)
                self.assertEqual(children[0]['execution_policy'], 'interface_only')
                inputs = operation['inputs']
                self.assertIn('control_profile_id', inputs['required'])
                values = {key: 'registered-object-or-profile' for key in inputs['required']}
                validator = Draft202012Validator(inputs)
                self.assertTrue(validator.is_valid(values))
                self.assertFalse(validator.is_valid({**values, 'safety_confirmed': True}))
                self.assertFalse(validator.is_valid({**values, 'control_profile_id': ''}))
                self.assertTrue(all('default' not in value for value in inputs['properties'].values()))
                self.assertEqual(set(children[0]['parameter_bindings']), set(inputs['properties']))

    def test_mortar_is_manual_pestle_and_no_repeated_or_motor_operation(self):
        pound = self.operations['robot.meta.pound_sample_once']
        self.assertEqual(pound['category'], 'robot')
        self.assertIn('tool_id', pound['inputs']['required'])
        self.assertIn('vessel_id', pound['inputs']['required'])
        self.assertNotIn('device_id', pound['inputs']['properties'])
        self.assertNotIn('repeat_count', pound['inputs']['properties'])
        for name in ['envelop_grasp', 'move_grasped_object', 'release_object']:
            operation = self.operations['robot.meta.' + name]
            self.assertIn('mortar', operation['extensions']['related_instrument_ids'])
            self.assertIn('捣棒', operation['extensions']['supported_objects'])
        self.assertFalse(any(op['id'].startswith('mortar.meta.start') for op in self.additions))

    def test_pump_microwave_and_touchscreen_do_not_relabel_existing_capabilities(self):
        self.assertEqual(self.operations['condenser.meta.open_water']['instrument_id'], 'condenser')
        self.assertEqual(self.operations['panel_clicker.meta.click']['instrument_id'], 'panel_clicker')
        self.assertEqual(len(self.operations['robot.meta.operate_touchscreen']['operation_tree']['children']), 3)
        self.assertEqual(len(self.operations['robot.meta.read_result_from_screen']['operation_tree']['children']), 2)
        self.assertEqual(self.operations['robot.meta.tap_touchscreen']['category'], 'robot')
        for name in ['operate_touchscreen', 'tap_touchscreen', 'read_result_from_screen']:
            self.assertIn('touchscreen', self.operations['robot.meta.' + name]['extensions']['related_instrument_ids'])
        for name in ['open_device_door', 'close_device_door']:
            self.assertIn('microwave', self.operations['robot.meta.' + name]['extensions']['related_instrument_ids'])
        self.assertIn('method_id', self.operations['microwave.meta.start']['inputs']['required'])
        self.assertNotIn('volume_ml', self.operations['water_pump.meta.start']['inputs']['properties'])

    def test_backend_capability_snapshot_and_recipe_version_are_consistent(self):
        snapshot = get_meta_operation_capabilities()
        recipes = get_robot_action_templates()
        self.assertEqual(snapshot['libraryVersion'], self.library['schema_version'])
        self.assertEqual(recipes['libraryVersion'], self.library['schema_version'])
        self.assertEqual(len(snapshot['metaOperations']), len(self.operations))


if __name__ == '__main__':
    unittest.main()
