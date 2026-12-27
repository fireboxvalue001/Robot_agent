"""Device-free harness contracts; fake models are confined to tests."""
import asyncio
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import BackgroundTasks, HTTPException

from backend.agent_harness import router
from backend.agent_harness.checks import prompt_context, validate_agent_output
from backend.agent_harness.contracts import AgentResponse, ComparisonRequest, ModelSelection, RunRequest
from backend.agent_harness.decisions import DecisionOutput, ReportAssemblyError, materialize, response_schema
from backend.agent_harness.knowledge import assigned_rules, runtime_rules
from backend.agent_harness.models import Gateway, Profile, gateway_config, generate
from backend.agent_harness.service import HarnessService, redact
from backend.agent_harness.store import RunStore, run_item
from backend.planner.conditional import plan_conditional
from backend.planner.scenarios import ROOT
from backend.planner.types import PlannerRequest


def workflow(scene='vd10_screen_robot_quality', text='VD10机械臂触屏查看质量状态'):
    return plan_conditional(PlannerRequest(scenario_id=scene, text=text,
        knowledge_mode='demo', model_mode='deterministic'), None)['workflow_definition']


def response_for(messages):
    prompt = json.loads(messages[1]['content'])
    role = messages[0]['content'].rsplit('：', 1)[-1]
    wf = prompt['workflow']
    output = {'verdict': 'unknown', 'summary': '测试输出：方法依据仍有缺口。',
              'checks': [{'rule_id': r['id'], 'verdict': 'unknown', 'step_ids': [],
                          'note': '测试保留不确定性。'} for r in prompt['rules']],
              'recommendations': [], 'coverage': [], 'phases': []}
    for phase in wf['phases']:
        nodes = [n for n in wf['nodes'] if n['phase_id'] == phase['id']]
        if role == 'capability' and nodes:
            output['coverage'].append({'phase_id': phase['id'], 'step_ids': [n['id'] for n in nodes],
                'operation_ids': sorted({n['operation_id'] for n in nodes if n.get('operation_id')}),
                'verdict': 'unknown', 'note': '测试映射，不声称实验方法已通过。'})
        if role == 'visualization':
            required = {k for n in nodes for k in n.get('requires', [])}
            fields = [c['field'] for c in wf['clarifications'] if c['kind'] == 'parameter' and c['field'] in required]
            output['phases'].append({'phase_id': phase['id'], 'title': '检查样品与仪器',
                                    'subtitle': '按既定操作处理样品，异常时停止并复核。', 'parameter_fields': fields})
    if role == 'capability':
        output['verdict'] = prompt['capability_inventory']['verdict']
        for check in output['checks']: check['verdict'] = output['verdict']
        for row in output['coverage']: row['verdict'] = 'matched'
    return output


def decision_for(messages):
    contract = json.loads(messages[1]['content'])['decision_contract']
    decisions = []
    for question in contract['questions']:
        choices = [c['id'] for c in question['choices']]
        choice = 'pass' if 'pass' in choices else choices[0]
        decisions.append({'question_id': question['id'], 'choice_id': choice,
                          'issue_ids': question['allowed_issue_ids'] if choice == 'fail' else []})
    return {'decisions': decisions, 'views': [{'phase_id': v['phase_id'],
        'title_choice': v['titles'][0]['id'], 'subtitle_choice': v['subtitles'][0]['id']} for v in contract['views']]}


def fake_model(gateway, profile, messages):
    return json.dumps(decision_for(messages), ensure_ascii=False), {
        'model': profile['model'], 'prompt_tokens': 100, 'completion_tokens': 50}


class AgentHarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = workflow()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = RunStore(Path(self.temp.name) / 'runs.sqlite3')
        self.gateway = Gateway('https://model.invalid/v1', 'test-shared-key-not-real', {
            'default': Profile(model='test-A').model_dump(),
            'alternate': Profile(model='test-B', json_mode=False).model_dump()})
        self.service = HarnessService(store=self.store, config_loader=lambda: self.gateway, model_call=fake_model)
        self.request = RunRequest(task='检查触屏流程', workflow=copy.deepcopy(self.base))

    def run_job(self, request=None, model=None):
        if model:
            self.service.model_call = model
        item, job = self.service.prepare(request or self.request)
        self.store.reserve([item])
        self.service.execute(*job)
        return self.store.get(item['id'])

    def context(self, wf=None):
        return self.service.context(RunRequest(task='test', workflow=wf or self.request.workflow))

    def test_sentence_check_precedes_and_is_independent_of_c2(self):
        from backend.workflow_docs import router as docs
        from backend.workflow_docs.compose import review_snapshot
        text='取样前需70℃水浴加热至清澈透明状态，搅拌使其均匀后取样。取合适(1g)样品于瓶中。'
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db'):
            flow=docs.analyze('样品处理','V001',{'S1-段1':'P01 取样','S1-段2':'操作：'+text},[])
            plan=docs.compose(flow,[p['id'] for p in flow['phases']])
            split=plan['sentence_parts']['P01.01']
            self.assertEqual(len(split['actions']),5)
            self.assertEqual(split['actions'][0]['verb'],'设置水浴温度')
            self.assertEqual(split['sample_reference'],'P01.02')
            def run():
                snapshot=review_snapshot(plan,None)
                return self.run_job(RunRequest(task='逐句核对',workflow=snapshot))['result']['stages']
            stages=run()
            self.assertEqual(stages['decomposition']['output']['verdict'],'pass')
            actions=split['actions']
            for change,fragment in [(lambda rows:rows.pop(),'均匀'),
                    (lambda rows:rows[0].update(temperatures=['60℃']),'70℃'),
                    (lambda rows:rows.append(dict(verb='取样',action='取样',kind='动作')),'同一次')]:
                split['actions']=copy.deepcopy(actions)
                change(split['actions'])
                stages=run()
                result=stages['decomposition']['output']
                self.assertEqual(result['verdict'],'fail')
                self.assertIn(fragment,result['findings'][0]['description'])
                if fragment=='同一次':
                    self.assertEqual(stages['capability']['output']['verdict'],'fail')
                self.assertEqual(stages['visualization']['status'],'completed')
            forged=copy.deepcopy(plan['review_snapshot'])
            forged['sentence_parts']['P01.01']['source']='替换原句'
            with self.assertRaises(ValueError):
                self.context(forged)

    def test_decomposition_cannot_invent_choices_or_block_other_agents(self):
        def invalid(g,profile,messages):
            if messages[0]['content'].endswith('：decomposition'):
                decision=decision_for(messages)
                decision['decisions'][0]['choice_id']='invent'
                return json.dumps(decision),{}
            return fake_model(g,profile,messages)
        record=self.run_job(model=invalid)
        stages=record['result']['stages']
        self.assertEqual(stages['decomposition']['status'],'failed')
        self.assertEqual(stages['capability']['status'],'completed')
        self.assertEqual(stages['visualization']['status'],'completed')
        self.assertFalse(record['execution_allowed'])

    def test_document_coverage_requires_each_occurrence_not_just_registered_calls(self):
        from backend.workflow_docs import router as docs
        from backend.workflow_docs.compose import review_snapshot
        from backend.agent_harness.checks import capability_report
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db'):
            def draft(text):
                flow=docs.analyze('通用测试','V001',{'S1-段1':text},[])
                return docs.compose(flow,[p['id'] for p in flow['phases']])
            plan=draft('取色素标准品，用水配制不同浓度的标准液。')
            self.assertEqual(self.context(plan['review_snapshot'])['decision_contracts']['capability']['issues'],[])
            plan['nodes'].remove(next(n for n in plan['nodes'] if n.get('operation_id')=='robot.meta.take_reference_material'))
            result=self.run_job(RunRequest(task='检查',workflow=review_snapshot(plan,None)))['result']
            check=result['capability_check']
            self.assertEqual(check['missing_operations'],[])
            self.assertEqual([a['name'] for a in check['uncovered_actions']],['取用色素标准品'])
            self.assertEqual(result['stages']['capability']['output']['verdict'],'fail')
            self.assertEqual(result['stages']['visualization']['status'],'completed')
            plan=draft('加入水。加入水。水浴加热至60℃。')
            def report():
                return capability_report(self.context(review_snapshot(plan,None)))
            self.assertEqual(report()['verdict'],'pass')
            plan['nodes'].remove(next(n for n in plan['nodes'] if n.get('operation_id')=='water_bath.meta.set_temperature'))
            plan['nodes'].remove(next(n for n in plan['nodes'] if n.get('operation_id')=='liquid_dispenser.meta.dispense'))
            self.assertEqual([a['name'] for a in report()['uncovered_actions']],['加入','设置水浴温度为60℃'])

    def test_text_task_uses_document_review_contracts(self):
        from backend.workflow_docs import router as docs
        from types import SimpleNamespace
        gateway = SimpleNamespace(profiles={'p':{'model':'test'}})
        task = docs.TextTask(text='花椒麻度检测\nP01 加液\n操作：加入甲醇。',profile='p')
        decision = dict(prior=[],inputs=[],conditions=[],outputs=[],links=[])
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db',
                        WORKFLOW_DOCUMENTS_DIR=self.temp.name+'/docs'), \
             patch('backend.workflow_docs.structure.gateway_config',return_value=gateway), \
             patch('backend.workflow_docs.structure.generate',return_value=(json.dumps({'P01':decision}),{})), \
             patch('backend.workflow_docs.compose.gateway_config',return_value=gateway), \
             patch('backend.workflow_docs.compose.generate',side_effect=fake_model) as model:
            plan = docs.compose_text(task)
            self.assertEqual(plan['name'],'花椒麻度检测')
            self.assertEqual(len(plan['agents']),4)
            self.assertTrue(all(s['status']=='completed' for s in plan['agents'].values()),plan['agents'])
            self.assertFalse(plan['execution_allowed'])
            model.side_effect = lambda *_: ('{"execution_allowed":true}',{})
            rejected = docs.compose_text(task)
            self.assertTrue(all(s['status']=='failed' for s in rejected['agents'].values()))
            self.assertFalse(rejected['execution_allowed'])

    def test_document_harness_uses_applied_plan_and_current_amounts(self):
        from backend.workflow_docs import router as docs
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db'):
            flow=docs.analyze('新文档','V001',{'S1-段1':'加入甲醇。确认无泄漏。'},[])
            plan=docs.compose(flow,[p['id'] for p in flow['phases']])
            snapshot=plan['review_snapshot']
            request=RunRequest(task='文档测试',workflow=snapshot)
            result=self.run_job(request)
            self.assertEqual(result['status'],'completed',result['result'])
            self.assertEqual(result['result']['stages']['capability']['output']['verdict'],'fail')
            self.assertEqual(result['result']['stages']['decomposition']['output']['verdict'],'pass')
            self.assertEqual(result['result']['stages']['ordering']['status'],'completed')
            views=result['result']['stages']['visualization']['output']['phases']
            self.assertTrue(views[0]['parameter_fields'])
            self.assertNotIn('source_steps',snapshot)
            key=views[0]['parameter_fields'][0]
            snapshot['parameters'][key]['value']=12
            self.assertFalse(self.context(snapshot)['workflow']['clarifications'])
            self.assertFalse(plan['execution_allowed'])
            snapshot['parameters'][key]['value']=-1
            with self.assertRaises(ValueError):
                self.context(snapshot)
            snapshot['parameters'][key]['value']=None
            snapshot['nodes'][0]['operation_id']='fabricated'
            with self.assertRaises(ValueError):
                self.context(snapshot)

    def test_document_review_supports_many_substeps_without_truncation(self):
        from backend.workflow_docs import router as docs
        from backend.agent_harness.contracts import MAX_DOCUMENT_STEPS
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db'):
            for count in (111,MAX_DOCUMENT_STEPS,MAX_DOCUMENT_STEPS+1):
                blocks={'title':'P01 分批加液','prior':'前序步骤：无'}
                blocks.update({str(i):'操作：加入1 mL水。' for i in range(count)})
                flow=docs.analyze('分批处理','V001',blocks,[])
                plan=docs.compose(flow,['P01'])
                self.assertEqual(len(plan['phases']),count)
                request=RunRequest(task='验证完整性',workflow=plan['review_snapshot'])
                if count>MAX_DOCUMENT_STEPS:
                    with self.assertRaisesRegex(ValueError,'超过审查上限'):
                        self.service.context(request)
                    continue
                result=self.run_job(request)
                self.assertEqual(result['status'],'completed')
                views=result['result']['stages']['visualization']['output']['phases']
                self.assertEqual([v['phase_id'] for v in views],[p['id'] for p in plan['phases']])

    def order_fixture(self):
        from backend.workflow_docs import router as docs
        return docs.analyze('通用流程','V001',{'S1-段1':'P01 准备材料','S1-段2':'操作：加入20 mL水。',
                                           'S1-段3':'P02 处理材料','S1-段4':'操作：移取1 mL液体。'},[])

    def test_document_inferred_order_is_bounded_and_not_a_hard_error(self):
        from backend.workflow_docs import router as docs
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db'):
            flow=self.order_fixture()
            plan=docs.compose(flow,['P01','P02'])
            request=RunRequest(task='检查先后顺序',workflow=plan['review_snapshot'])
            result=self.run_job(request)['result']
            self.assertEqual(result['conclusion'],'unknown')
            stage=result['stages']['ordering']['output']
            self.assertEqual(stage['verdict'],'unknown')
            self.assertIn('P02',stage['findings'][-1]['description'])
            context=self.context(plan['review_snapshot'])
            contract=context['decision_contracts']['ordering']
            raw=decision_for([{},dict(content=json.dumps(dict(decision_contract=contract)))])
            choices={d['question_id']:d for d in raw['decisions']}
            choices['prior:P01'].update(choice_id='independent')
            choices['prior:P02'].update(choice_id='depends',issue_ids=['P01'])
            output=materialize(raw,contract,'ordering',context)
            validate_agent_output('ordering',output,context)
            self.assertEqual(output.verdict,'pass')
            self.assertIn('P02 需要先完成 P01',output.summary)
            choices['prior:P01'].update(choice_id='depends',issue_ids=['P02'])
            self.assertEqual(materialize(raw,contract,'ordering',context).verdict,'unknown')
            for refs in ([],['P01'],['P99'],['P02','P02']):
                choices['prior:P01']['issue_ids']=refs
                with self.assertRaises(ValueError):
                    materialize(raw,contract,'ordering',context)
            self.assertFalse(plan['execution_allowed'])

    def test_general_split_checks_scope_endpoint_and_observation(self):
        from backend.agent_harness.decomposition import contract
        parts = {
            'S1': dict(source='分装三个样品。', actions=[], notes=['分装']),
            'S2': dict(source='注入水至刻度线。', actions=[dict(verb='注入',action='注入水',kind='动作')]),
            'S3': dict(source='检查接口是否完好、托架是否牢固。', actions=[dict(verb='检查',action='检查',kind='状态反馈')]),
            'S4': dict(source='重复测量直至稳定。', actions=[dict(verb='测量',action='测量',kind='动作')]),
        }
        context = dict(workflow=dict(source_type='workflow_document',nodes=[],sentence_parts=parts))
        self.assertTrue(all(q['errors'] for q in contract(context)['questions']))
        parts['S1']['actions']=[dict(verb='分装',action='分装三个样品',kind='动作')]
        parts['S2']['actions'].append(dict(verb='观察',action='查看液位',kind='视觉观察'))
        parts['S3']['actions'][0]['criterion']='接口完好、托架牢固'
        parts['S4']['feedback_required']=True
        self.assertFalse(any(q['errors'] for q in contract(context)['questions']))
        parts['S5']=dict(source='保持容器竖直。',actions=[],notes=['待识别操作'])
        self.assertEqual([c['id'] for c in contract(context)['questions'][-1]['choices']],['unknown'])

    def test_document_audit_rejects_invalid_pairs_and_keeps_model_suspicions_separate(self):
        from backend.workflow_docs import router as docs
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db'):
            plan=docs.compose(self.order_fixture(),['P01','P02'])
            context=self.context(plan['review_snapshot'])
            contract=context['decision_contracts']['ordering']
            raw=decision_for([{},dict(content=json.dumps(dict(decision_contract=contract)))])
            decisions={d['question_id']:d for d in raw['decisions']}
            for key in ('prior:P01','prior:P02'):
                decisions[key].update(choice_id='independent')
            pair=decisions['audit:reverse']
            pair.update(choice_id='review',issue_ids=['P01','P02'])
            output=materialize(raw,contract,'ordering',context)
            self.assertEqual(output.verdict,'unknown')
            self.assertIn('P02',output.findings[0].title)
            for refs in ([],['P01'],['P02','P01'],['P01','X'],['P01','P01']):
                pair.update(issue_ids=refs)
                with self.assertRaises(ValueError):
                    materialize(raw,contract,'ordering',context)

    def test_document_checks_ignore_model_pass_and_preserve_preview(self):
        from backend.agent_harness.document_audit import review
        plan=dict(phases=[dict(id='A',source_phase='X',label='搅拌样品',subtitle='停止搅拌',source_title='处理'),
                          dict(id='B',source_phase='X',label='设置参比',subtitle='设置参比',source_title='处理')],
                  nodes=[dict(id='a',phase_id='A',operation_id='reader.read_absorbance'),
                         dict(id='b',phase_id='B',operation_id='reader.set_blank')],
                  sentence_parts={'X.03':dict(source='容器不得超装。',actions=[])})
        before=copy.deepcopy(plan)
        errors, pending=review(plan,'ordering',{'reverse':['A','B']})
        self.assertEqual(len(errors),1)
        self.assertFalse(pending)
        self.assertEqual(errors[0]['step_ids'],['a','b'])
        errors, pending=review(plan,'visualization',{'title':['A']})
        self.assertEqual(len(errors),2)
        self.assertFalse(pending)
        self.assertEqual(plan,before)
        plan['phases'].reverse()
        self.assertFalse(review(plan,'ordering',{})[0])
        for phase in plan['phases']:
            phase['label']='操作容器'
        pending=review(plan,'visualization',{'title':['A','B']})[1]
        self.assertEqual(len(pending),1)
        self.assertIn('A、B',pending[0]['description'])

    def test_document_identical_product_and_explicit_order_conflict(self):
        from backend.workflow_docs import router as docs
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db'):
            flow=self.order_fixture()
            first,second=flow['phases']
            first.update(output='待处理混合液',dependency_source='document',prior_note='无必要前序')
            second.update(inputs=['待处理混合液'])
            for declared in (False,True):
                if declared:
                    second.update(requires=['P01'],dependency_source='document',prior_note='P01')
                for order,expected in [(['P01','P02'],'pass'),(['P02','P01'],'fail')]:
                    plan=docs.compose(flow,order)
                    result=self.run_job(RunRequest(task='检查顺序',workflow=plan['review_snapshot']))['result']
                    stage=result['stages']['ordering']['output']
                    self.assertEqual(stage['verdict'],expected)
                    self.assertEqual(result['conclusion'],expected)
                    if expected=='fail':
                        item=stage['findings'][0]
                        self.assertEqual(item['title'],'P01 应在 P02 之前')
                        self.assertTrue(item['step_ids'])
                        if not declared:
                            self.assertIn('待处理混合液',item['description'])

    def valid_output(self, role, context=None):
        c = context or self.context()
        return response_for([{'content': '职责：' + role}, {'content': json.dumps(prompt_context(c, role, {}))}])

    def test_four_stages_are_persisted_and_source_is_immutable(self):
        before = copy.deepcopy(self.request.workflow)
        record = self.run_job()
        self.assertEqual(record['status'], 'completed')
        self.assertEqual(record['result']['conclusion'], 'pass')
        self.assertEqual(record['result']['metrics']['model_calls'], 4)
        self.assertEqual(record['result']['metrics']['completion_tokens'], 200)
        self.assertIsNone(record['result']['metrics']['accuracy'])
        self.assertFalse(record['execution_allowed'])
        self.assertEqual(before, self.request.workflow)
        self.assertNotIn(self.gateway.api_key, json.dumps(record))
        self.assertEqual(RunStore(self.store.path).get(record['id']), record)

    def test_profiles_use_same_credential_without_mutating_environment(self):
        calls = []
        def model(g, profile, messages):
            calls.append((g.api_key, profile['model']))
            return fake_model(g, profile, messages)
        request = self.request.model_copy(update={'models': ModelSelection(ordering='alternate')})
        env = dict(os.environ)
        self.run_job(request, model)
        self.assertEqual(calls, [(self.gateway.api_key, name) for name in ['test-A','test-A','test-B','test-A']])
        self.assertEqual(dict(os.environ), env)

    def test_no_key_or_unregistered_model_fails_before_reservation(self):
        self.service.config_loader = lambda: Gateway('https://model.invalid', '', self.gateway.profiles)
        with self.assertRaises(ValueError):
            self.service.prepare(self.request)
        self.service.config_loader = lambda: self.gateway
        with self.assertRaises(ValueError):
            self.service.prepare(self.request.model_copy(update={'models': ModelSelection(ordering='unregistered')}))
        self.assertEqual(self.store.recent(), [])

    def test_runtime_knowledge_is_applicable_and_approval_scoped(self):
        hua = runtime_rules(ROOT, 'huajiao_madu_detection')
        oil = runtime_rules(ROOT, 'leather_fat_extraction')
        self.assertIn('DOMAIN.HUAJIAO_PRESENTATION', {r['id'] for r in hua['rules']})
        self.assertNotIn('DOMAIN.HUAJIAO_PRESENTATION', {r['id'] for r in oil['rules']})
        self.assertIn('DOMAIN.EXTRACTION_OWNERSHIP', {r['id'] for r in oil['rules']})
        self.assertTrue(hua['knowledge_gaps'])
        self.assertTrue(all('pending/' not in s['path'] for s in hua['sources']))
        self.assertEqual({r['id'] for r in assigned_rules(hua, 'capability')},
                         {'PROJECT.2.2', 'PROJECT.2.4', 'PROJECT.2.7'})
        self.assertIn('PROJECT.5.5', {r['id'] for r in assigned_rules(hua, 'visualization')})

    def test_large_scenarios_retain_existing_graph_and_parameter_ownership(self):
        for scene, text in [('huajiao_madu_detection', '花椒麻度检测'),
                            ('leather_fat_extraction', '执行完整油脂提取实验'),
                            ('soxhlet_simulation', '执行完整模拟油脂提取实验')]:
            c = self.context(workflow(scene, text))
            self.assertTrue(c['hard_checks']['passed'], c['hard_checks']['issues'])
            for role in ('capability', 'ordering', 'visualization'):
                validate_agent_output(role, AgentResponse.model_validate(self.valid_output(role, c)), c)
            prompt = prompt_context(c, 'ordering', {})
            self.assertLess(len(json.dumps(prompt).encode()), 650000)
            self.assertEqual(len(prompt['workflow']['nodes']), len(c['workflow']['nodes']))

    def test_program_gate_rejects_unknown_capability_and_wrong_bindings(self):
        wf = copy.deepcopy(self.base)
        action = next(n for n in wf['nodes'] if n.get('operation_id'))
        action['operation_id'] = 'invented.operation'
        self.assertFalse(self.context(wf)['hard_checks']['passed'])
        wf = copy.deepcopy(self.base)
        action = next(n for n in wf['nodes'] if n.get('operation_id'))
        action['arguments']['target_control'] = {'value': 'different.control'}
        codes = {i['code'] for i in self.context(wf)['hard_checks']['issues']}
        self.assertIn('INPUT_BINDING_DIFFERENCE', codes)

    def test_program_gate_detects_branch_and_document_value_changes(self):
        wf = copy.deepcopy(self.base)
        wf['entry'] = next(n['id'] for n in wf['nodes'] if n.get('operation_id'))
        self.assertIn('ENTRY_DIFFERENCE', {i['code'] for i in self.context(wf)['hard_checks']['issues']})
        wf = workflow('huajiao_madu_detection', '花椒麻度检测')
        wf['parameters']['sample_nm']['value'] = 999
        self.assertIn('METHOD_VALUE_DIFFERENCE', {i['code'] for i in self.context(wf)['hard_checks']['issues']})
        wf['parameters']['speed_rpm'] = {'value': 200, 'source': 'user_text', 'quote': '200rpm'}
        self.assertIn('MODULE_VALUE_NOT_VERIFIED', {i['code'] for i in self.context(wf)['hard_checks']['issues']})

    def test_invalid_outputs_retry_bounded_without_baseline_fallback(self):
        record = self.run_job(model=lambda *args: ('not JSON', {}))
        self.assertEqual(record['status'], 'partial_failed')
        self.assertEqual(record['result']['metrics']['model_calls'], 8)
        self.assertTrue(all(s['output'] is None for s in record['result']['stages'].values()))
        self.assertEqual(record['snapshot']['context']['workflow'], self.base)

    def test_retry_can_recover_and_accidental_key_echo_is_redacted(self):
        calls = []
        def model(g, profile, messages):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError(g.api_key)
            return json.dumps(decision_for(messages)), {'provider_note': g.api_key}
        record = self.run_job(model=model)
        self.assertEqual(record['status'], 'completed')
        self.assertEqual(record['result']['metrics']['model_calls'], 5)
        self.assertNotIn(self.gateway.api_key, json.dumps(record))
        self.assertIsNone(record['result']['metrics']['completion_tokens'])

    def test_escaped_credential_echo_does_not_break_or_leak_json(self):
        secret = 'test-"quoted"-credential'
        value = {'summary': secret, 'raw': json.dumps({'summary': secret})}
        safe = redact(value, secret)
        self.assertEqual(safe['summary'], '[REDACTED]')
        self.assertNotIn('credential', safe['raw'])
        self.assertEqual(json.loads(safe['raw'])['summary'], '[REDACTED]')

    def test_rule_coverage_and_capability_coverage_cannot_be_faked(self):
        c = self.context()
        for mutation in ('rules', 'steps', 'coverage', 'operation'):
            out = self.valid_output('capability', c)
            if mutation == 'rules': out['checks'].pop()
            if mutation == 'steps': out['checks'][0]['step_ids'] = ['unknown-step']
            if mutation == 'coverage': out['coverage'] = []
            if mutation == 'operation': out['coverage'][0]['operation_ids'] = ['invented.operation']
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate_agent_output('capability', AgentResponse.model_validate(out), c)

    def test_visualization_rejects_dropped_phases_internal_terms_and_new_values(self):
        c = self.context()
        for mutation in ('phases', 'internal', 'number', 'html', 'url', 'fields'):
            out = self.valid_output('visualization', c)
            if mutation == 'phases': out['phases'].pop()
            if mutation == 'internal': out['phases'][0]['subtitle'] = '3次能力调用，定义已匹配'
            if mutation == 'number': out['phases'][0]['subtitle'] = '加热至999度'
            if mutation == 'html': out['phases'][0]['subtitle'] = '<script>alert()</script>'
            if mutation == 'url': out['phases'][0]['subtitle'] = 'https://example.com'
            if mutation == 'fields': out['phases'][0]['parameter_fields'] = ['speed_rpm']
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate_agent_output('visualization', AgentResponse.model_validate(out), c)

    def test_disabling_an_agent_is_not_model_failure_or_a_pass(self):
        request = self.request.model_copy(update={'disabled_agents': ['ordering']})
        record = self.run_job(request)
        self.assertEqual(record['result']['stages']['ordering']['status'], 'disabled')
        self.assertEqual(record['result']['metrics']['model_calls'], 3)
        self.assertEqual(record['result']['conclusion'], 'unknown')

    def test_instrument_model_name_is_not_an_experimental_number(self):
        c = self.context()
        out = self.valid_output('visualization', c)
        out['phases'][0]['title'] = '检查VD10屏幕'
        validate_agent_output('visualization', AgentResponse.model_validate(out), c)
        out['phases'][0]['title'] = '检查VD999屏幕'
        with self.assertRaises(ValueError):
            validate_agent_output('visualization', AgentResponse.model_validate(out), c)

    def test_rule_failure_cannot_be_hidden_by_unknown_summary(self):
        out = self.valid_output('ordering')
        out['checks'][0]['verdict'] = 'fail'
        with self.assertRaises(ValueError): AgentResponse.model_validate(out)

    def test_finite_choices_reject_free_text_unknown_ids_and_missing_phases(self):
        c = self.context()
        for role in ('capability', 'ordering', 'visualization'):
            contract = c['decision_contracts'][role]
            messages = [{}, {'content': json.dumps({'decision_contract': contract})}]
            valid = decision_for(messages)
            output = materialize(valid, contract, role, c)
            validate_agent_output(role, output, c)
            self.assertEqual(output.verdict, 'pass')
            for change in ('free_text', 'unknown_question', 'unknown_choice', 'invented_issue', 'duplicate'):
                bad = copy.deepcopy(valid)
                if change == 'free_text': bad['summary'] = 'unbounded model text'
                if change == 'unknown_question': bad['decisions'][0]['question_id'] = 'invented'
                if change == 'unknown_choice': bad['decisions'][0]['choice_id'] = 'invented'
                if change == 'invented_issue': bad['decisions'][0]['issue_ids'] = ['invented']
                if change == 'duplicate': bad['decisions'].append(bad['decisions'][0])
                with self.subTest(role=role, change=change), self.assertRaises(ValueError):
                    materialize(bad, contract, role, c)
            if valid['views']:
                valid['views'].pop()
                with self.assertRaises(ValueError): materialize(valid, contract, role, c)

    def test_huajiao_missing_parameters_do_not_prevent_visualization_or_capability_pass(self):
        wf = workflow('huajiao_madu_detection', '花椒麻度检测')
        before = copy.deepcopy(wf)
        record = self.run_job(RunRequest(task='花椒麻度检测', workflow=wf))
        result = record['result']
        self.assertEqual(result['stages']['capability']['output']['verdict'], 'pass')
        self.assertEqual(result['stages']['visualization']['status'], 'completed', result)
        phases = {p['phase_id']: p for p in result['stages']['visualization']['output']['phases']}
        self.assertIn('sample_target_g', phases['P04']['parameter_fields'])
        self.assertIn('methanol_ml', phases['P06']['parameter_fields'])
        self.assertEqual(wf, before)
        self.assertFalse(record['execution_allowed'])

    def test_visualization_continues_when_previous_agents_fail(self):
        def model(gateway, profile, messages):
            if not messages[0]['content'].endswith('visualization'):
                return '{"unbounded":"not allowed"}', {}
            return fake_model(gateway, profile, messages)
        record = self.run_job(model=model)
        stages = record['result']['stages']
        self.assertEqual(stages['capability']['status'], 'failed')
        self.assertEqual(stages['ordering']['status'], 'failed')
        self.assertEqual(stages['visualization']['status'], 'completed')

    def test_full_oil_extraction_accepts_199_program_generated_coverage_rows(self):
        wf = workflow('leather_fat_extraction', '执行一次完整的油脂提取实验')
        record = self.run_job(RunRequest(task='完整油脂提取', workflow=wf,
            disabled_agents=['ordering', 'visualization']))
        stage = record['result']['stages']['capability']
        self.assertEqual(stage['status'], 'completed', stage)
        self.assertEqual(stage['output']['verdict'], 'pass')
        self.assertEqual(len(stage['output']['coverage']), 199)
        self.assertEqual(len(stage['attempts']), 1)
        self.assertTrue(stage['attempts'][0]['accepted'])
        self.assertEqual(record['result']['capability_check']['missing_operations'], [])
        self.assertEqual(record['snapshot']['context']['workflow'], wf)

    def test_missing_capability_has_explicit_name_location_and_reason(self):
        wf = copy.deepcopy(self.base)
        action = next(n for n in wf['nodes'] if n.get('operation_id'))
        action['operation_id'] = 'not.registered'
        record = self.run_job(RunRequest(task='test', workflow=wf))
        check = record['result']['capability_check']
        self.assertEqual(check['verdict'], 'fail')
        item = check['missing_operations'][0]
        self.assertEqual(item['operation_id'], 'not.registered')
        self.assertEqual(item['name'], action['label'])
        self.assertIn(action['id'], item['step_ids'])
        self.assertIn('没有对应操作', item['reason'])
        self.assertEqual(record['result']['stages']['capability']['output']['verdict'], 'fail')

    def test_capability_report_preserves_more_than_twenty_missing_actions(self):
        wf = copy.deepcopy(self.base)
        action = next(n for n in wf['nodes'] if n.get('operation_id'))
        wf['nodes'].extend(dict(action, id=f'gap{i}', operation_id=f'missing.{i}') for i in range(32))
        stage = self.run_job(RunRequest(task='test', workflow=wf))['result']['stages']['capability']
        self.assertEqual(stage['status'], 'completed')
        self.assertEqual(stage['output']['verdict'], 'fail')
        self.assertEqual(len(stage['output']['findings']), 32)

    def test_internal_report_failure_is_not_retried_as_bad_model_output(self):
        from backend.agent_harness import service as module
        original = module.materialize
        def assemble(raw, contract, role, context):
            if role == 'capability':
                raise ReportAssemblyError([{'field': 'coverage', 'type': 'too_long', 'message': 'test internal limit'}])
            return original(raw, contract, role, context)
        with patch.object(module, 'materialize', side_effect=assemble):
            record = self.run_job()
        stage = record['result']['stages']['capability']
        self.assertEqual(stage['error_code'], 'REPORT_ASSEMBLY')
        self.assertEqual(len(stage['attempts']), 1)
        self.assertEqual(stage['attempts'][0]['error_details'][0]['field'], 'coverage')
        self.assertEqual(record['result']['capability_check']['verdict'], 'pass')
        self.assertEqual(record['result']['stages']['visualization']['status'], 'completed')
        self.assertEqual(record['result']['metrics']['model_calls'], 4)

    def test_restart_marks_incomplete_runs_interrupted_and_capacity_is_atomic(self):
        items = [run_item({}, {}) for _ in range(6)]
        self.store.reserve(items)
        with self.assertRaises(ValueError): self.store.reserve([run_item({}, {})])
        self.assertEqual(len(self.store.recent()), 6)
        self.store.recover()
        self.assertEqual({r['status'] for r in self.store.recent()}, {'interrupted'})
        self.store.reserve([run_item({}, {})])

    def test_comparison_freezes_context_and_keeps_original_request(self):
        request = ComparisonRequest(task=self.request.task, workflow=self.base, variants=[
            {'label': 'full'}, {'label': 'without-order', 'disabled_agents': ['ordering']}])
        tasks = BackgroundTasks()
        with patch.object(router, 'harness_service', self.service):
            response = router.create_comparison(request, tasks)
            asyncio.run(tasks())
            report = router.get_comparison(response['comparison_id'])
            self.assertEqual(report['status'], 'completed')
            self.assertEqual(len({r['context_sha256'] for r in report['rows']}), 1)
            self.assertEqual([r['metrics']['model_calls'] for r in report['rows']], [4, 3])
            parent = next(r for r in router.recent_runs()['items'] if r['kind'] == 'comparison')
            self.assertEqual(parent['status'], 'completed')
            self.assertFalse(router.status()['execution_allowed'])
            self.assertNotIn(self.gateway.api_key, json.dumps(router.status()))
            with self.assertRaises(HTTPException) as exc: router.get_run('missing')
            self.assertEqual(exc.exception.status_code, 404)

    def test_bounded_requests_reject_execution_duplicate_nodes_and_large_comparisons(self):
        wf = copy.deepcopy(self.base)
        wf['execution_allowed'] = True
        with self.assertRaises(ValueError): RunRequest(task='test', workflow=wf)
        wf = copy.deepcopy(self.base)
        wf['nodes'].append(wf['nodes'][0])
        with self.assertRaises(ValueError): RunRequest(task='test', workflow=wf)
        with self.assertRaises(ValueError):
            ComparisonRequest(task='test', workflow=self.base, repetitions=3,
                variants=[{'label': str(i)} for i in range(3)])


class GatewayTests(unittest.TestCase):
    def test_https_and_shared_key_profiles(self):
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': '', 'AGENT_HARNESS_API_KEY': 'shared', 'AGENT_HARNESS_BASE_URL': 'https://gateway.invalid/v1',
            'AGENT_HARNESS_MODEL_PROFILES': '{"first":{"model":"A"},"second":{"model":"B","json_mode":false}}'}):
            gateway = gateway_config()
            self.assertTrue(gateway.api_key == 'shared', 'gateway must use the isolated test credential')
            self.assertFalse(gateway.profiles['second']['json_mode'])
        for url in ('http://public.invalid', 'https://user:password@host.invalid', 'https://host.invalid?key=secret'):
            with patch.dict(os.environ, {'DEEPSEEK_API_KEY': '', 'AGENT_HARNESS_API_KEY': 'shared', 'AGENT_HARNESS_BASE_URL': url}), self.assertRaises(ValueError):
                gateway_config()

    def test_transport_sends_shared_key_and_honors_json_mode(self):
        captured = []
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, maximum):
                return json.dumps({'choices': [{'message': {'content': '{}'}, 'finish_reason': 'stop'}]}).encode()
        class Opener:
            def open(self, request, timeout):
                captured.append(request)
                return Response()
        gateway = Gateway('https://gateway.invalid/v1', 'test-key', {})
        with patch('urllib.request.build_opener', return_value=Opener()):
            generate(gateway, Profile(model='A').model_dump(), [])
            generate(gateway, Profile(model='B', json_mode=False).model_dump(), [])
        self.assertEqual(captured[0].get_header('Authorization'), 'Bearer test-key')
        self.assertIn('response_format', json.loads(captured[0].data))
        self.assertNotIn('response_format', json.loads(captured[1].data))


if __name__ == '__main__':
    unittest.main()
