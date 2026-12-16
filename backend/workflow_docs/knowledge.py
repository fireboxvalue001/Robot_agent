"""Trusted, versioned matching data. User documents never supply rules or regexes."""
import hashlib
import json
import re

from jsonschema import Draft202012Validator

from ..planner.scenarios import ROOT

DIRECTORY = ROOT / 'knowledge/operation_matching'
GENERAL = ('semantics','perception','compositions','reuse','responsibilities','exclusions')


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError('元操作匹配知识存在重复字段')
    return dict(pairs)


class MatchingKnowledge:
    def __init__(self, directory=DIRECTORY):
        schema = json.loads((directory/'schemas/catalog.json').read_bytes(),object_pairs_hook=unique)
        catalog = json.loads((ROOT/'data/meta-operations.json').read_bytes())
        known = {o['id'] for o in catalog['meta_operations']}
        self.sources, self.scenarios, self.rules = {}, {}, {}
        self.patterns = {}
        paths = [directory/'general'/f'{name}.json' for name in GENERAL]
        paths.extend(sorted((directory/'general/instruments').glob('*.json')))
        paths.extend(sorted((directory/'scenarios').glob('*.json')))
        for path in paths:
            scope = path.parent.name
            kind = 'scenario' if scope in ('scenarios','instruments') else path.stem
            raw = path.read_bytes()
            doc = json.loads(raw,object_pairs_hook=unique)
            validator = Draft202012Validator({**schema,'properties':{
                **schema['properties'],'rules':{'type':'array','items':schema['$defs'][kind]}}})
            error = next(validator.iter_errors(doc),None)
            if error or ('names' in doc)!=(scope=='scenarios'):
                raise ValueError(f'匹配知识结构不符合约束：{path.name} {error.json_path if error else "names"}')
            key = path.relative_to(directory).as_posix()
            self.sources[key] = dict(version=doc['version'],source=doc['source'],approval=doc['approval'],
                                     sha256=hashlib.sha256(raw).hexdigest())
            for name in doc.get('names',[]):
                if name in self.scenarios:
                    raise ValueError('重复的场景名称：'+name)
                self.scenarios[name] = key
            for rule in doc['rules']:
                rid = rule['id']
                if rid in self.rules or not rid.startswith(path.stem+'.'):
                    raise ValueError('重复或不符合命名空间的规则：'+rid)
                refs = [rule.get('operation'),rule.get('trigger')]
                for field in ('candidates','before','operations'):
                    refs.extend(rule.get(field,[]))
                if any(ref is not None and ref not in known for ref in refs):
                    raise ValueError('规则引用未知 C2 能力：'+rid)
                if 'pattern' in rule:
                    try:
                        re.compile(rule['pattern'])
                    except re.error as exc:
                        raise ValueError('匹配表达式无效：'+rid) from exc
                if 'type' in rule:
                    if rule['type'] in self.patterns:
                        raise ValueError('重复的分类规则：'+rid)
                    self.patterns[rule['type']] = re.compile(rule['pattern'])
                self.rules[rid] = dict(rule,file=key)
        if set(self.patterns) != {'CONTROL','NOTICE','EXPLANATION','LOGIC','RECORD','STOP','START','NEGATED'}:
            raise ValueError('缺少必要的操作分类或排除规则')
        self.digest = hashlib.sha256(json.dumps(self.sources,sort_keys=True).encode()).hexdigest()

    def general(self, name):
        return [r for r in self.rules.values() if r['file']==f'general/{name}.json']

    def scenario(self, name):
        key = self.scenarios.get(name)
        return [r for r in self.rules.values() if r['file']==key] if key else []

    def instruments(self):
        return [r for r in self.rules.values() if r['file'].startswith('general/instruments/')]


if __name__ == '__main__':
    kb = MatchingKnowledge()
    print(f'校验通过：{len(kb.sources)} 份规则文件，{len(kb.rules)} 条规则。SHA256: {kb.digest}')
