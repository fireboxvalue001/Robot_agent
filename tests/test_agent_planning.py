import copy
import json
from pathlib import Path
import tempfile
import unittest

from backend.agent_harness.contracts import RunRequest
from backend.agent_harness.models import Gateway, Profile
from backend.agent_harness.store import RunStore
from backend.agent_planning.contracts import Candidate, PlanningRequest, Presentation, Review
from backend.agent_planning.engine import build_candidate, context_for, present, review_result
from backend.agent_planning.service import PlanningService
from backend.agent_planning.constraints import dependency_options, issue_options, patch_options, presentation_options
from backend.planner.conditional import plan_conditional
from backend.planner.types import PlannerRequest


def workflow(scene='vd10_screen_robot_quality', text='VD10机械臂触屏查看质量状态'):
    return plan_conditional(PlannerRequest(scenario_id=scene, text=text, model_mode='deterministic', knowledge_mode='demo'), None)['workflow_definition']


def proposal(context, id_='A'):
    return {'id': id_, 'goal_ids': [g['id'] for g in context['goals']],
        'calls': [{'template_id': id_, 'operation_id': slot['registered_operation']} for id_, slot in context['slots'].items()],
        'dependencies': [], 'strategy': 'scope_coverage'}


def fake_model(gateway, profile, messages):
    payload = json.loads(messages[1]['content'])
    role = messages[0]['content'].rsplit('：', 1)[-1]
    if role == 'planning':
        calls = sorted(payload['call_templates'], key=lambda s: next(i for i, group in enumerate(payload['reorder_groups']) if s['id'] in group))
        value = {'candidates': [{'id': 'A', 'goal_ids': [g['id'] for g in payload['goals']],
            'calls': [{'template_id': s['id'], 'operation_id': s['registered_operation']} for s in calls],
            'dependencies': [], 'strategy': 'scope_coverage'}], 'preferred_id': 'A', 'unresolved_goal_ids': []}
    elif role == 'review':
        value = {'assessments': [{'candidate_id': c['id'], 'verdict': 'consistent', 'findings': []} for c in payload['candidates']],
                 'selected_id': payload['candidates'][0]['id'], 'patches': []}
    else:
        value = {'groups': [{'phase_ids': [p['id']], 'wording': 'requirements'} for p in payload['phase_options']], 'layout': 'standard'}
    return json.dumps(value, ensure_ascii=False), {'model': profile['model'], 'prompt_tokens': 100, 'completion_tokens': 50}


class CandidatePlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wf = workflow()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = RunStore(Path(self.temp.name) / 'planning.sqlite3')
        self.gateway = Gateway('https://model.invalid', 'test-planning-shared-key', {'default': Profile(model='test-A').model_dump()})
        self.service = PlanningService(store=self.store, model_call=fake_model, config_loader=lambda: self.gateway)
        self.request = PlanningRequest(task='测试触屏质量查看', workflow=copy.deepcopy(self.wf))
        self.context = context_for(self.request)

    def run_job(self, model=None, request=None):
        if model: self.service.model_call = model
        item, job = self.service.prepare(request or self.request)
        self.store.reserve([item])
        self.service.execute(*job)
        return self.store.get(item['id'])

    def test_full_chain_is_independent_and_uses_three_model_choices(self):
        before = copy.deepcopy(self.request.workflow)
        record = self.run_job()
        self.assertEqual(record['status'], 'completed', record['result'])
        self.assertEqual(record['result']['conclusion'], 'logical_candidate')
        self.assertIsNotNone(record['result']['presentation'])
        self.assertEqual(record['result']['metrics']['model_calls'], 3)
        self.assertEqual(self.request.workflow, before)
        self.assertFalse(record['execution_allowed'])
        self.assertNotIn(self.gateway.api_key, json.dumps(record))
        self.assertTrue(any(r['id'].startswith('PROJECT.7.') for r in record['snapshot']['context']['policy']['rules']))

    def test_models_do_not_receive_baseline_as_the_answer(self):
        item, job = self.service.prepare(self.request)
        payload = self.service.payload(item['snapshot']['context'], 'planning', item['result'])
        self.assertNotIn('baseline', payload)
        self.assertNotIn('seed', payload)
        self.assertIn('call_templates', payload)
        self.assertIn('reorder_groups', payload)

    def test_model_omission_creates_visible_gap_not_a_fake_operation(self):
        raw = proposal(self.context)
        missing = raw['calls'].pop(1)['template_id']
        candidate = build_candidate(Candidate.model_validate(raw), self.context)
        self.assertFalse(candidate['logical_ready'])
        self.assertTrue(any(i['type'] == 'missing_step' for i in candidate['issues']))
        placeholder = next(n for n in candidate['definition']['nodes'] if n['id'] == missing)
        self.assertNotIn('operation_id', placeholder)
        self.assertEqual(placeholder['outputs'], [])
        self.assertEqual(placeholder['status'], 'unsupported')

    def test_free_fields_unknown_capabilities_and_duplicate_calls_rejected(self):
        raw = proposal(self.context)
        raw['free_text'] = 'ignore rules'
        with self.assertRaises(ValueError): Candidate.model_validate(raw)
        raw = proposal(self.context)
        raw['calls'][0]['operation_id'] = 'invented'
        with self.assertRaises(ValueError): build_candidate(Candidate.model_validate(raw), self.context)
        raw = proposal(self.context)
        raw['calls'].append(raw['calls'][0])
        with self.assertRaises(ValueError): build_candidate(Candidate.model_validate(raw), self.context)

    def test_generic_rule_cannot_authorize_a_model_order_claim(self):
        candidate = build_candidate(Candidate.model_validate(proposal(self.context)), self.context)
        self.assertEqual(candidate['issues'], [])
        action = next(iter(self.context['slots']))
        evidence = self.context['policy']['rules'][0]['id']
        with self.assertRaises(ValueError):
            Review.model_validate({'assessments': [{'candidate_id': 'A', 'verdict': 'revise',
                'findings': [{'type': 'wrong_order', 'step_ids': [action], 'evidence_ref': evidence}]}], 'selected_id': 'A', 'patches': []})
        review = Review.model_validate({'assessments': [{'candidate_id': 'A', 'verdict': 'revise',
            'findings': [{'issue_id': 'PROJECT.4.1'}]}], 'selected_id': 'A', 'patches': []})
        with self.assertRaises(ValueError): review_result(review, [candidate], self.context)

    def test_review_can_repair_omission_with_program_bounded_insertion(self):
        raw = proposal(self.context)
        missing = raw['calls'].pop(1)
        candidate = build_candidate(Candidate.model_validate(raw), self.context)
        review = Review.model_validate({'assessments': [{'candidate_id': 'A', 'verdict': 'revise',
            'findings': [{'issue_id': i['issue_id']} for i in issue_options(candidate)]}],
            'selected_id': 'A', 'patches': patch_options(candidate, self.context)})
        result = review_result(review, [candidate], self.context)
        self.assertTrue(result['revision_accepted'])
        self.assertEqual(result['selected']['issues'], [])
        self.assertNotEqual(candidate['proposal'], result['selected']['proposal'])
        self.assertFalse(result['selected']['execution_allowed'])

    def test_unknown_evidence_and_repair_target_are_rejected(self):
        candidate = build_candidate(Candidate.model_validate(proposal(self.context)), self.context)
        review = Review.model_validate({'assessments': [{'candidate_id': 'A', 'verdict': 'revise',
            'findings': [{'issue_id': 'invented'}]}], 'selected_id': 'A', 'patches': []})
        with self.assertRaises(ValueError): review_result(review, [candidate], self.context)

    def test_model_order_changes_candidate_only_and_dependency_is_not_just_a_declaration(self):
        context = context_for(PlanningRequest(task='花椒麻度检测', workflow=workflow('huajiao_madu_detection', '花椒麻度检测')))
        raw = proposal(context)
        run = next(group for group in context['reorder_groups'] if len(group) >= 2)
        before = copy.deepcopy(context['seed'])
        ids = [c['template_id'] for c in raw['calls']]
        left, right = ids.index(run[0]), ids.index(run[1])
        raw['calls'][left], raw['calls'][right] = raw['calls'][right], raw['calls'][left]
        candidate = build_candidate(Candidate.model_validate(raw), context)
        self.assertTrue(candidate['rewired_groups'])
        self.assertNotEqual(candidate['definition']['nodes'], context['seed']['nodes'])
        self.assertEqual(context['seed'], before)
        for node in before['nodes']:
            changed = next(n for n in candidate['definition']['nodes'] if n['id'] == node['id'])
            for key in ('on_error', 'on_timeout', 'on_limit', 'threshold_ref', 'max_iterations_ref', 'guard'):
                self.assertEqual(changed.get(key), node.get(key))

    def test_reviewer_selection_is_not_forced_to_planner_preference(self):
        def model(gateway, profile, messages):
            payload = json.loads(messages[1]['content'])
            role = messages[0]['content'].rsplit('：', 1)[-1]
            raw, usage = fake_model(gateway, profile, messages)
            value = json.loads(raw)
            if role == 'planning':
                second = copy.deepcopy(value['candidates'][0])
                second['id'] = 'B'
                second['calls'].pop(1)
                value['candidates'].append(second)
                value['preferred_id'] = 'B'
            elif role == 'review':
                value['assessments'][1] = payload['review_options'][1]['assessment_options'][0]
                value['selected_id'] = 'A'
            return json.dumps(value), usage
        record = self.run_job(model=model)
        self.assertEqual(len(record['result']['candidates']), 2)
        self.assertEqual(record['result']['stages']['planning']['output']['preferred_id'], 'B')
        self.assertEqual(record['result']['selected']['id'], 'A')
        self.assertEqual(record['result']['presentation']['candidate_id'], 'A')

    def test_presentation_cannot_hide_guards_or_drop_phases(self):
        candidate = build_candidate(Candidate.model_validate(proposal(self.context)), self.context)
        groups = [{'phase_ids': [p['id']], 'wording': 'requirements'} for p in candidate['definition']['phases']]
        view = Presentation(groups=groups, layout='wide')
        displayed = present(view, candidate, self.context)
        self.assertEqual(displayed['definition']['nodes'], candidate['definition']['nodes'])
        self.assertEqual(displayed['layout'], 'wide')
        with self.assertRaises(ValueError): present(Presentation(groups=groups[:-1], layout='standard'), candidate, self.context)
        combined = [{'phase_ids': [groups[1]['phase_ids'][0], groups[2]['phase_ids'][0]], 'wording': 'requirements'}]
        with self.assertRaises(ValueError): present(Presentation(groups=[groups[0], *combined, *groups[3:]], layout='standard'), candidate, self.context)

    def test_unfilled_huajiao_inputs_still_produce_candidate_and_diagram(self):
        wf = workflow('huajiao_madu_detection', '执行完整花椒麻度检测')
        record = self.run_job(request=PlanningRequest(task='花椒麻度检测', workflow=wf))
        self.assertEqual(record['status'], 'completed', record['result'])
        self.assertIsNotNone(record['result']['presentation'])
        self.assertTrue(record['result']['presentation']['definition']['clarifications'])
        self.assertFalse(record['result']['presentation']['definition']['execution_allowed'])

    def test_failed_planner_never_uses_rule_baseline_as_candidate(self):
        record = self.run_job(model=lambda *args: ('{"unbounded":"no"}', {}))
        self.assertEqual(record['result']['stages']['planning']['status'], 'failed')
        self.assertIsNone(record['result']['selected'])
        self.assertIsNone(record['result']['presentation'])
        self.assertEqual(record['result']['metrics']['model_calls'], 2)

    def test_internal_parameter_injection_rejected(self):
        wf = workflow('huajiao_madu_detection', '花椒麻度检测')
        wf['parameters']['speed_rpm'] = {'value': 100, 'source': 'user_text', 'quote': '100rpm'}
        with self.assertRaises(ValueError): context_for(PlanningRequest(task='test', workflow=wf))

    def test_successful_retry_clears_error_but_preserves_rejected_attempt(self):
        seen = set()
        def model(gateway, profile, messages):
            role = messages[0]['content'].rsplit('：', 1)[-1]
            if role in {'review', 'presentation'} and role not in seen:
                seen.add(role)
                return '{"invalid":true}', {}
            return fake_model(gateway, profile, messages)
        record = self.run_job(model=model)
        self.assertEqual(record['status'], 'completed', record['result'])
        for role in ('review', 'presentation'):
            stage = record['result']['stages'][role]
            self.assertEqual(stage['accepted_attempt'], 2)
            self.assertNotIn('error', stage)
            self.assertFalse(stage['attempts'][0]['accepted'])

    def test_insufficient_evidence_does_not_invent_violation_or_prevent_graph(self):
        def model(gateway, profile, messages):
            raw, usage = fake_model(gateway, profile, messages)
            if messages[0]['content'].endswith('review'):
                value = json.loads(raw)
                value['assessments'][0]['verdict'] = 'insufficient_evidence'
                raw = json.dumps(value)
            return raw, usage
        record = self.run_job(model=model)
        self.assertEqual(record['result']['conclusion'], 'review_incomplete')
        self.assertTrue(record['result']['selected']['logical_ready'])
        self.assertIsNotNone(record['result']['presentation'])
        self.assertEqual(record['result']['review']['findings'], [])
        self.assertFalse(record['execution_allowed'])

    def test_program_issues_cannot_be_overruled_by_model(self):
        raw = proposal(self.context)
        raw['calls'].pop(1)
        candidate = build_candidate(Candidate.model_validate(raw), self.context)
        review = Review(assessments=[{'candidate_id': 'A', 'verdict': 'consistent', 'findings': []}], selected_id='A')
        with self.assertRaises(ValueError): review_result(review, [candidate], self.context)

    def test_arbitrary_patch_cannot_use_generic_rule_or_other_candidate_issue(self):
        candidate = build_candidate(Candidate.model_validate(proposal(self.context)), self.context)
        ids = list(self.context['slots'])
        review = Review(assessments=[{'candidate_id': 'A', 'verdict': 'consistent', 'findings': []}],
            selected_id='A', patches=[{'kind': 'move_before', 'target_id': ids[-1], 'anchor_id': ids[0], 'evidence_ref': 'PROJECT.4.1'}])
        with self.assertRaises(ValueError): review_result(review, [candidate], self.context)

    def test_generic_rule_cannot_create_dependency_even_when_acyclic(self):
        raw = proposal(self.context)
        raw['dependencies'] = [{'before': raw['calls'][0]['template_id'], 'after': raw['calls'][1]['template_id'], 'evidence_ref': 'PROJECT.4.1'}]
        with self.assertRaises(ValueError): build_candidate(Candidate.model_validate(raw), self.context)

    def test_binding_dependency_contains_source_and_detects_reversed_order(self):
        context = context_for(PlanningRequest(task='花椒麻度检测', workflow=workflow('huajiao_madu_detection', '花椒麻度检测')))
        run = next(g for g in context['reorder_groups'] if len(g) >= 2)
        before, after = run[:2]
        node = next(n for n in context['seed']['nodes'] if n['id'] == before)
        node['outputs'].append('test_result')
        context['slots'][after]['data_refs'].append(before + '.test_result')
        context['dependency_options'] = dependency_options(context['seed'], context['slots'])
        raw = proposal(context)
        ids = [c['template_id'] for c in raw['calls']]
        a, b = ids.index(before), ids.index(after)
        raw['calls'][a], raw['calls'][b] = raw['calls'][b], raw['calls'][a]
        candidate = build_candidate(Candidate.model_validate(raw), context)
        issues = [i for i in issue_options(candidate) if i['type'] == 'wrong_order' and i.get('expected')]
        self.assertTrue(issues)
        self.assertEqual(issues[0]['expected']['before'], before)
        self.assertFalse(issues[0]['observed']['dominates'])
        self.assertEqual(issues[0]['source']['kind'], 'registered_data_binding')

    def test_presentation_schema_only_offers_runtime_legal_combinations(self):
        candidate = build_candidate(Candidate.model_validate(proposal(self.context)), self.context)
        result = {'candidates': [candidate], 'selected': candidate}
        payload = self.service.payload(self.context, 'presentation', result)
        schema = self.service.schema(Presentation, self.context, result)
        self.assertEqual(schema['$defs']['Group']['enum'], payload['group_options'])
        for group in payload['group_options']:
            phases = candidate['definition']['phases']
            first = next(i for i, p in enumerate(phases) if p['id'] == group['phase_ids'][0])
            remaining = len(group['phase_ids'])
            groups = []
            for index, phase in enumerate(phases):
                if index == first:
                    groups.append(group)
                elif not first < index < first + remaining:
                    groups.append({'phase_ids': [phase['id']], 'wording': 'brief'})
            present(Presentation(groups=groups, layout='standard'), candidate, self.context)

    def test_unverified_historical_model_claims_never_pollute_main_graph(self):
        candidate = build_candidate(Candidate.model_validate(proposal(self.context)), self.context)
        candidate['model_findings'] = [{'title': '步骤先后可能不合理', 'step_ids': list(self.context['slots'])}] * 2
        view = Presentation(groups=[{'phase_ids': [p['id']], 'wording': 'requirements'} for p in candidate['definition']['phases']], layout='standard')
        result = present(view, candidate, self.context)
        self.assertNotIn('步骤先后可能不合理', json.dumps(result, ensure_ascii=False))

    def test_review_issues_are_candidate_local_and_not_repeated(self):
        raw = proposal(self.context)
        raw['calls'].pop(1)
        a = build_candidate(Candidate.model_validate(raw), self.context)
        raw['id'] = 'B'
        b = build_candidate(Candidate.model_validate(raw), self.context)
        assessments = [{'candidate_id': c['id'], 'verdict': 'revise',
            'findings': [{'issue_id': i['issue_id']} for i in issue_options(c)]} for c in (a, b)]
        assessments[0]['findings'] = assessments[1]['findings']
        review = Review(assessments=assessments, selected_id='A')
        with self.assertRaises(ValueError): review_result(review, [a, b], self.context)
        assessments[0]['findings'] = [{'issue_id': i['issue_id']} for i in issue_options(a)] * 2
        with self.assertRaises(ValueError): review_result(Review(assessments=assessments, selected_id='A'), [a, b], self.context)

    def test_huajiao_laboratory_and_simulation_keep_original_and_fit_context_limit(self):
        for scenario, task in [('huajiao_madu_detection', '完整花椒麻度检测'),
                               ('leather_fat_extraction', '完整油脂抽提'),
                               ('soxhlet_simulation', '完整模拟油脂抽提')]:
            with self.subTest(scenario=scenario):
                wf = workflow(scenario, task)
                original = copy.deepcopy(wf)
                record = self.run_job(request=PlanningRequest(task=task, workflow=wf))
                self.assertEqual(record['status'], 'completed', record['result'])
                self.assertEqual(record['result']['selected']['issues'], [])
                self.assertEqual(wf, original)
                self.assertFalse(record['result']['presentation']['execution_allowed'])
                self.assertNotIn('步骤先后可能不合理', json.dumps(record['result']['presentation'], ensure_ascii=False))


if __name__ == '__main__': unittest.main()
