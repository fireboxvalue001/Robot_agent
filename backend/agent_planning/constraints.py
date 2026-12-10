"""Executable option catalogs; prose references never authorize semantic claims."""
import copy

from ..agent_harness.knowledge import digest


def dependency_options(seed, slots):
    nodes = {n['id']: n for n in seed['nodes']}
    result = []

    def refs(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {'data_ref', 'result_ref'} and isinstance(child, str):
                    yield child
                else:
                    yield from refs(child)
        elif isinstance(value, list):
            for child in value:
                yield from refs(child)

    for after, slot in slots.items():
        for ref in sorted(set(slot['data_refs']) | set(refs(slot['bindings']))):
            before, _, field = ref.partition('.')
            if before == after or before not in slots or field not in nodes[before].get('outputs', []):
                continue
            result.append({'before': before, 'after': after,
                'evidence_ref': 'DATA.' + digest([before, after, ref])[:20],
                'source': {'kind': 'registered_data_binding', 'node_id': after, 'data_ref': ref},
                'requirement': slot['label'] + '使用“' + slots[before]['label'] + '”产生的结果。',
                'scope': '登记数据依赖，不代表完整实验方法已批准'})
    return result


def issue_options(candidate):
    result, seen = [], set()
    for issue in candidate['issues']:
        item = copy.deepcopy(issue)
        item.update(issue_id='ISSUE.' + digest([candidate['id'], issue])[:24],
                    candidate_id=candidate['id'], status='program_verified',
                    evidence_ref=issue.get('evidence_ref', 'CHECK.' + issue['type']),
                    source=issue.get('source', {'kind': 'candidate_validation', 'candidate_id': candidate['id']}))
        if item['issue_id'] not in seen:
            result.append(item)
            seen.add(item['issue_id'])
    return result


def patch_options(candidate, context):
    calls = {c['template_id']: c for c in candidate['proposal']['calls']}
    result = []
    for issue in issue_options(candidate):
        for target in issue['step_ids']:
            slot = context['slots'].get(target)
            if not slot:
                continue
            if issue['type'] == 'missing_step' and target not in calls:
                result.append({'kind': 'include_action', 'target_id': target, 'anchor_id': None,
                    'operation_id': slot['registered_operation'], 'evidence_ref': issue['issue_id']})
            if issue['type'] == 'capability_gap' and target in calls:
                result.append({'kind': 'replace_operation', 'target_id': target, 'anchor_id': None,
                    'operation_id': slot['registered_operation'], 'evidence_ref': issue['issue_id']})
        if issue['type'] == 'wrong_order':
            relation = next((r for r in context['dependency_options'] if r['evidence_ref'] == issue['evidence_ref']), None)
            if relation and {relation['before'], relation['after']} <= calls.keys() and any(
                    relation['before'] in run and relation['after'] in run for run in context['reorder_groups']):
                result.append({'kind': 'move_before', 'target_id': relation['before'], 'anchor_id': relation['after'],
                    'operation_id': None, 'evidence_ref': issue['issue_id']})
    return result


def presentation_options(candidate):
    phases = candidate['definition']['phases']
    nodes = candidate['definition']['nodes']
    protected = {p['id'] for p in phases if p.get('control') or p.get('exception')}
    protected.update(n['phase_id'] for n in nodes if n['kind'] in {'guard', 'decision', 'loop_check', 'monitored_hold', 'wait'})
    options = []
    for start in range(len(phases)):
        for size in range(1, min(3, len(phases) - start) + 1):
            ids = [p['id'] for p in phases[start:start + size]]
            if size > 1 and set(ids) & protected:
                continue
            options.extend({'phase_ids': ids, 'wording': wording} for wording in ('requirements', 'brief'))
    return options
