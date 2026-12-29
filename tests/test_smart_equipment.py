import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import server
from backend.workflow_docs import matching


class SmartEquipmentTests(unittest.TestCase):
    def test_catalog_is_not_a_planner_source(self):
        catalog = server.get_smart_equipment()
        self.assertEqual(catalog["status"], "interface_only")
        for flag in ("planning_allowed", "execution_allowed", "adapter_implemented"):
            self.assertIs(catalog[flag], False)
        with patch.object(matching.registry, "published", return_value={"meta_operations": []}):
            operations = matching.active_operations()
        self.assertTrue(catalog["devices"])
        device_ids, signals = set(), set()
        for device in catalog["devices"]:
            self.assertNotIn(device["id"], device_ids)
            device_ids.add(device["id"])
            self.assertTrue(device["interfaces"])
            for row in device["interfaces"]:
                self.assertTrue(row["inputs"] and row["outputs"])
                if "reference" in row:
                    op = operations[row["reference"]]
                    self.assertEqual(row["inputs"], op["inputs"]["required"])
                    self.assertEqual(row["outputs"], list(op["outputs"]["properties"]))
                else:
                    self.assertTrue(row["id"].startswith("reserved."))
                    self.assertNotIn(row["id"], signals)
                    self.assertNotIn(row["id"], operations)
                    signals.add(row["id"])

    def test_removing_optional_catalog_keeps_base_snapshot(self):
        original = server.get_meta_operation_capabilities()
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, "FRONTEND_DIR", Path(tmp)):
            self.assertEqual(server.get_smart_equipment()["devices"], [])
            self.assertEqual(server.get_meta_operation_capabilities(), original)
