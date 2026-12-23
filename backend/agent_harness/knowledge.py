"""Versioned runtime evidence, separate from developer AGENTS instructions."""
import hashlib
import json
import re
from pathlib import Path

from ..planner.scenarios import ROOT, load_config, local_json


def digest(value):
    raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def runtime_rules(root=ROOT, scenario_id=None):
    root = Path(root).resolve()
    manifest = local_json(root, 'knowledge/agent_harness/references.json', 'knowledge')
    rules, sources = [], []
    for entry in manifest['references']:
        if entry.get('scenarios') and scenario_id not in entry['scenarios']:
            continue
        path = (root / entry['path']).resolve()
        if not path.is_relative_to(root) or 'pending' in path.parts or entry['status'] != 'approved':
            raise ValueError('运行时知识只能来自登记的已批准条目')
        raw = path.read_bytes()
        source = {**entry, 'sha256': digest(raw), 'content': raw.decode('utf-8')}
        sources.append(source)
        if entry['id'] == 'PROJECT':
            section = None
            for line in source['content'].splitlines():
                heading = re.match(r'^#{2,3} (\d+(?:\.\d+)?)\.?\s', line)
                if heading:
                    section = heading[1]
                item = re.match(r'^(\d+)\. (.+)', line)
                if section in {'2', '3', '3.1', '3.2', '4', '5'} and item:
                    rules.append({'id': f'PROJECT.{section}.{item[1]}', 'text': item[2],
                                  'source_id': entry['id'], 'scope': 'project'})
        else:
            rules.append({'id': entry['id'], 'text': source['content'], 'source_id': entry['id'],
                          'scope': entry['approval_scope']})
    return {'rules': rules, 'sources': sources, 'manifest_sha256': digest(manifest),
            'knowledge_gaps': manifest['knowledge_gaps']}


def assigned_rules(bundle, role):
    def relevant(rule):
        key = rule['id']
        if role == 'decomposition':
            return key in {'PROJECT.2.3','PROJECT.2.8','PROJECT.3.5','PROJECT.3.10'}
        if role == 'capability':
            return key in {'PROJECT.2.2', 'PROJECT.2.4', 'PROJECT.2.7'}
        if role == 'ordering':
            return key in {'PROJECT.2.6', 'PROJECT.3.9', 'PROJECT.4.1', 'PROJECT.4.7'} or not key.startswith('PROJECT.')
        if not key.startswith('PROJECT.'):
            return True
        if key.startswith('PROJECT.5.'):
            return True
        return key.startswith('PROJECT.3.') or key == 'PROJECT.4.6'
    return [rule for rule in bundle['rules'] if relevant(rule)]


def source_scenario(workflow, root=ROOT):
    scenario = load_config(workflow['scenario_id'], root)
    if workflow.get('task_scope', {}).get('mode') == 'partial':
        from ..planner.process_scope import _instantiate
        catalog = local_json(root, 'knowledge/planner_scenarios/leather_scope.json', 'knowledge')
        if scenario['scenario_id'] != catalog['source_scenario_id']:
            raise ValueError('场景没有登记局部参考规则')
        selected = [s['id'] for s in workflow['task_scope']['selected_segments']]
        if not selected or not set(selected) <= {s['id'] for s in catalog['segments']}:
            raise ValueError('局部范围未登记')
        scenario = _instantiate(scenario, catalog, selected, {})
    elif workflow.get('task_scope', {}).get('mode') == 'needs_selection':
        raise ValueError('请先确定本次操作范围，再进行智能体审查')
    return scenario
