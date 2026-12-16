import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.workflow_docs.knowledge import DIRECTORY, MatchingKnowledge
from backend.workflow_docs.matching import KB, active_operations, options_for


class MatchingKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.operations = active_operations()
        self.names = {k:v['name'] for k,v in self.operations.items()}

    def match(self, name, verb, text):
        row = dict(verb=verb,context=text,tools='',kind='动作')
        _,ids = options_for(row,self.names,self.operations,KB.scenario(name))
        return row,ids

    def test_shared_instruments_and_scope(self):
        for scene in ['花椒麻度检测','油脂抽提','模拟油脂抽提','其他实验']:
            row,ids = self.match(scene,'称量','称量样品')
            self.assertEqual(ids,['robot.meta.read_balance_mass'])
            self.assertTrue(row['rule_ids'][0].startswith('balance.'))
            _,ids = self.match(scene,'水浴加热','水浴加热至40℃')
            self.assertEqual(ids,['water_bath.meta.set_temperature','water_bath.meta.start'])
        _,ids = self.match('油脂抽提','装入','干样装入滤纸筒')
        self.assertEqual(ids,['robot.meta.insert_extraction_sample'])
        for scene in ['模拟油脂抽提','花椒麻度检测','油脂抽提其他']:
            self.assertFalse(self.match(scene,'装入','干样装入滤纸筒')[1])

    def test_same_capability_different_destinations(self):
        first,ids = self.match('花椒麻度检测','弃去','弃去初滤液')
        second,other = self.match('花椒麻度检测','收集','收集后续滤液')
        self.assertEqual(ids,['filtration_station.meta.collect_volume'])
        self.assertEqual(ids,other)
        self.assertNotEqual(first['purpose'],second['purpose'])
        self.assertFalse(self.match('其他实验','弃去','弃去初滤液')[1])
        del self.names['filtration_station.meta.collect_volume']
        self.assertFalse(self.match('花椒麻度检测','弃去','弃去初滤液')[1])

    def test_pending_isolation_and_invalid_rules(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)/'kb'
            shutil.copytree(DIRECTORY,root)
            (root/'pending').mkdir(exist_ok=True)
            (root/'pending/test.json').write_text('not valid',encoding='utf8')
            self.assertEqual(MatchingKnowledge(root).digest,KB.digest)
            path = root/'general/instruments/balance.json'
            source = json.loads(path.read_bytes())
            for key,value in [('operations',['unknown.meta.test']),('pattern','['),('unexpected',True)]:
                changed = dict(source,rules=[dict(source['rules'][0],**{key:value})])
                path.write_text(json.dumps(changed),encoding='utf8')
                with self.assertRaises(ValueError):
                    MatchingKnowledge(root)
            path.write_text(json.dumps(dict(source,status='pending')),encoding='utf8')
            with self.assertRaises(ValueError):
                MatchingKnowledge(root)
