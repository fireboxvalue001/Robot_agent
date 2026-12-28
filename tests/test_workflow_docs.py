import io
import json
import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace

from docx import Document
from fastapi import HTTPException, UploadFile

from backend.workflow_docs import router as api
from backend.workflow_docs.files import equipment_function
from backend.workflow_docs.skills import decide
from backend.workflow_docs.research import research, bing_results, public_link


class DocumentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, MANUAL_IMPORT_DB=tmp.name+'/manual.db',
                         WORKFLOW_DOCUMENTS_DIR=tmp.name+'/docs')
        env.start()
        self.addCleanup(env.stop)

    def create(self, text):
        return api.create('花椒麻度检测',[UploadFile(io.BytesIO(text.encode()),filename='材料.txt')],'',False,'')

    def plan(self, flow, profile=''):
        order = [p['id'] for p in flow['phases']]
        return api.compose_document(flow['name'],flow['version'],api.DocumentPlan(order=order,profile=profile))

    def match_text(self, text):
        blocks={f'S1-段落{i}':line for i,line in enumerate(text.splitlines(),1)}
        flow=api.analyze('其他检测','V101',blocks,[])
        return api.match_document(flow)

    def test_preparation_amounts_are_optional_suggestions_only(self):
        def draft(extra=''):
            blocks={'a':'P01 准备','b':'操作：明确本次目标取样质量与首次纯水加入量。资料中的约0.2 g和约35 mL仅为参考量。',
                    'c':'P02 处理','d':'操作：按本次目标质量将均匀样品加入锥形瓶。','e':'加入纯水。'}
            if extra:
                blocks['f']=extra
            flow=api.analyze('其他检测','V001',blocks,[])
            return api.compose(flow,[p['id'] for p in flow['phases']])
        plan=draft()
        fields=list(plan['parameters'].values())
        self.assertEqual([v['reference'] for v in fields],[0.2,35])
        self.assertTrue(all(v['value'] is None and v['source']=='reference' and not v['binding_allowed'] for v in fields))
        self.assertFalse(plan['clarifications'])
        conflict=draft('目标取样质量参考值约2 g。')
        self.assertIsNone(next(v for v in conflict['parameters'].values() if v['unit']=='g')['reference'])
        self.assertEqual([c['label'] for c in conflict['clarifications']],['目标取样质量'])

    def test_shared_projection_and_bounded_review(self):
        from tests.test_agent_harness import fake_model
        blocks={'S1-段落1':'P01 核对质量','S1-段落2':'操作：计算实际样品质量m＝m₁－m₀，并确认结果大于零。'
                '两次称量须保持可比较条件。将质量和样品标识关联保存。不得虚构记录。'
                '等待样品冷却至室温，不用固定时间替代实际冷却状态。'}
        flow=api.analyze('原料质量复核','V101',blocks,[])
        lines=[p.text for p in Document(io.BytesIO(api.word(flow))).paragraphs]
        self.assertTrue(any(line.startswith('记录要求') and '关联保存' in line for line in lines))
        self.assertFalse(any(line[:1].isdigit() and ('可比较' in line or '固定时间' in line) for line in lines))
        plan=api.compose(flow,['P01'])
        graph=[step['subtitle'] for step in plan['phases']]
        self.assertTrue(any('计算' in t and '大于零' in t for t in graph))
        self.assertFalse(any('可比较' in t or '固定时间' in t or '关联保存' in t for t in graph))
        self.assertTrue(any(n.get('control',{}).get('type')=='record' for n in plan['nodes']))
        config=SimpleNamespace(profiles={'default':{'model':'stub'}})
        with patch('backend.workflow_docs.compose.gateway_config',return_value=config), patch(
                'backend.workflow_docs.compose.generate',side_effect=fake_model):
            assisted=api.compose(flow,['P01'],'default')
        for key in ('phases','nodes','parameters'):
            self.assertEqual(plan[key],assisted[key])
        self.assertTrue(all(a['status']=='completed' for a in assisted['agents'].values()))

    def test_destination_and_additional_reagent_have_different_owners(self):
        def plan(line):
            flow=api.analyze('水质检测','V101',{'S1-段落1':'P01 移液','S1-段落2':'操作：'+line},[])
            return api.compose(flow,['P01'])
        result=plan('另行收集后续滤液，从中准确移取2 mL，加入50 mL容量瓶。')
        self.assertEqual([n['operation_id'] for n in result['nodes'] if n['kind']=='action'],
                         ['robot.meta.transfer_liquid'])
        self.assertIn('收集体积',result['nodes'][0]['prerequisite']['text'])
        self.assertEqual([p['value'] for p in result['parameters'].values()],[2])
        self.assertEqual(len(result['phases']),1)
        separate=plan('移取2 mL，加入3 mL水。')
        self.assertEqual([p['value'] for p in separate['parameters'].values()],[2,3])

    def test_duplicate_model_keys_cannot_override_review_choices(self):
        config=SimpleNamespace(profiles={'default':{'model':'stub'}})
        flow=api.analyze('清洗','V101',{'S1-段落1':'P01 清洗','S1-段落2':'操作：将称量瓶清洗干净。'},[])
        with patch('backend.workflow_docs.compose.gateway_config',return_value=config), patch(
                'backend.workflow_docs.compose.generate',return_value=('{"views":[],"views":[]}',{})), patch(
                'backend.workflow_docs.compose.materialize') as materialize:
            plan=api.compose(flow,['P01'],'default')
            materialize.assert_not_called()
        self.assertFalse(plan['execution_allowed'])
        self.assertTrue(all(a['status']=='failed' for a in plan['agents'].values()))

    def test_missing_method_never_becomes_a_model_choice(self):
        text='准备不加样品、用于检测对照的空白液。'
        row=self.match_text('P01 试剂准备\n操作：'+text)['requirements'][0]
        self.assertTrue(row['method_gap'])
        self.assertEqual(row['resolution'],'internal')
        row['candidates']=['test']
        with patch('backend.workflow_docs.skills.gateway_config',return_value=SimpleNamespace(profiles={'m':{}})), patch(
                'backend.workflow_docs.skills.generate') as model:
            self.assertEqual(decide([row],{'test':{}},'m'),[])
            model.assert_not_called()

    def test_text_and_upload_share_composition(self):
        text = '称取约2 g样品。\n加入约50 mL甲醇。\n搅拌均匀。\n搅拌均匀。\n使用无法识别的装置处理样品。'
        upload = self.plan(self.create(text))
        typed = api.compose_text(api.TextTask(name='花椒麻度检测', text=text))
        for key in ('phases','nodes','parameters','clarifications','ordering','internal_reviews',
                    'capability','questions','sentence_parts','execution_allowed','physical_ready'):
            self.assertEqual(upload[key], typed[key], key)
        self.assertFalse(typed['execution_allowed'])
        self.assertTrue(typed['nodes'])
        self.assertEqual(api.current(typed['name'],typed['version'])['sources'][0]['name'],'输入框.txt')

    def test_input_reuses_active_document_by_name_or_alias_without_reparsing(self):
        from tests.test_agent_harness import fake_model
        from backend.planner.scenarios import catalog
        gateway=SimpleNamespace(api_key='stub',profiles={'default':{'model':'stub'}})
        entries=[e for e in catalog() if e['enabled'] and not e.get('input_method')]
        cases=[(e['aliases'][0],e['name']) for e in entries]+[('自定义流程甲','自定义流程甲')]
        for title,query in cases:
            with self.subTest(title=title):
                flow=api._generate(title,[('method.txt','称量样品。\n搅拌均匀。\n搅拌均匀。'.encode())],1,'',False,'')
                with patch.object(api,'_generate',side_effect=AssertionError('unexpected reparse')), \
                     patch.object(api,'gateway_config',return_value=gateway), \
                     patch('backend.workflow_docs.compose.gateway_config',return_value=gateway), \
                     patch('backend.workflow_docs.compose.generate',side_effect=fake_model):
                    for profile in ('','default'):
                        expected=self.plan(flow,profile)
                        typed=api.compose_text(api.TextTask(text='执行一次完整的'+query+'实验',profile=profile))
                        for key in ('name','version','source_digest','phases','nodes','parameters',
                                    'sentence_parts','ordering','review_snapshot','capability'):
                            self.assertEqual(typed[key],expected[key],key)
                        self.assertFalse(typed['execution_allowed'])
                        if profile:
                            self.assertTrue(all(v['status']=='completed' for v in typed['agents'].values()))
                        else:
                            self.assertNotIn('agents',typed)
                self.assertEqual(api.versions(title),[flow['version']])

    def test_named_input_ignores_removed_and_generated_versions(self):
        title='油脂抽提'
        first=api._generate(title,[('一.txt','称量样品。'.encode())],1,'',False,'')
        second=api._generate(title,[('二.txt','搅拌均匀。'.encode())],1,'',False,'')
        api._generate(title,[('输入框.txt','非方法。'.encode())],1,'',False,'')
        task=api.TextTask(text='油脂提取')
        self.assertEqual(api.compose_text(task)['source_digest'],api.digest(second))
        api.remove_version(title,second['version'])
        self.assertEqual(api.compose_text(task)['source_digest'],api.digest(first))
        self.assertEqual(api.compose_text(api.TextTask(text='模拟油脂提取'))['scenario_id'],'soxhlet_simulation')
        custom=api.compose_text(api.TextTask(text='油脂提取，只做称量。'))
        self.assertNotEqual(custom['source_digest'],api.digest(first))

    def test_registered_name_bypasses_document_parsing(self):
        with patch.object(api,'_generate',side_effect=AssertionError('unexpected reparse')):
            plan=api.compose_text(api.TextTask(text='进行花椒麻度检测'))
        from collections import Counter
        self.assertEqual(plan['version'],'V017')
        self.assertEqual([p['source_title'] for p in plan['phases'] if p['id'].endswith('.01') or '.' not in p['id']],
                         ['配制标准液和空白对照液','处理样品、取样并补足体积','过滤并移取滤液',
                          '设置检测波长并测量样品','建立浓度与吸光度的对应关系','根据测量结果换算含量'])
        self.assertEqual(list(Counter(p['source_phase'] for p in plan['phases']).values()),[3,6,4,2,1,1])
        self.assertEqual(plan['phases'][9]['subtitle'],'用滤纸过滤已补足体积的溶液')
        self.assertEqual(sum(n['kind']=='action' for n in plan['nodes']),29)
        self.assertFalse(any(n['kind']=='gap' for n in plan['nodes']))

    def test_registered_names_use_complete_definitions_in_both_modes(self):
        from backend.planner.scenarios import catalog, load_config
        from backend.workflow_docs.compose import review_context
        from backend.workflow_docs.scenario_reference import resolve_name
        from tests.test_agent_harness import decision_for

        gateway=SimpleNamespace(api_key='stub',profiles={'default':{}})
        for entry in catalog():
            if not entry['enabled']:
                continue
            self.assertEqual(resolve_name(entry['name'],'文字任务')['id'],entry['id'])
            for alias in entry.get('aliases',[]):
                self.assertEqual(resolve_name('执行一次完整的'+alias+'实验','文字任务')['id'],entry['id'])
            with self.subTest(scene=entry['id']):
                config=load_config(entry['id'])
                expected=config.get('nodes',config.get('operations'))
                with patch('backend.agent_harness.models.chat') as chat:
                    offline=api.compose_text(api.TextTask(text=entry['name']))
                    chat.assert_not_called()
                with patch.object(api,'gateway_config',return_value=gateway), \
                     patch('backend.workflow_docs.compose.gateway_config',return_value=gateway), \
                     patch('backend.workflow_docs.compose.generate',
                           side_effect=lambda g,p,msg:(json.dumps(decision_for(msg)),{})) as generate:
                    ai=api.compose_text(api.TextTask(text=entry['name'],profile='default'))
                self.assertEqual(generate.call_count,4)
                self.assertTrue(all(a['status']=='completed' for a in ai['agents'].values()))
                for role in ('decomposition','capability','ordering'):
                    self.assertFalse(ai['agents'][role]['output']['findings'])
                self.assertNotIn('agents',offline)
                self.assertEqual(ai['phases'],offline['phases'])
                self.assertEqual(ai['nodes'],offline['nodes'])
                if entry.get('input_method'):
                    method=json.loads((api.ROOT/entry['input_method']).read_bytes())
                    document=api.compose(method,[p['id'] for p in method['phases']])
                    for key in ('phases','nodes','parameters','review_snapshot'):
                        self.assertEqual(offline[key],document[key])
                    self.assertFalse(ai['execution_allowed'])
                    continue
                self.assertEqual(len(ai['phases']),len(config.get('phases',expected)))
                self.assertTrue(all(n['phase_id'] in {p['id'] for p in ai['phases']} for n in ai['nodes']))
                self.assertFalse(any('超时或异常 →' in p['subtitle'] or '{{' in p['subtitle']
                                     for p in ai['phases']))
                self.assertEqual([n.get('operation_id') for n in expected],
                                 [n.get('operation_id') for n in ai['nodes']])
                for original,node in zip(expected,ai['nodes']):
                    for key in original:
                        if key=='next' or key.startswith('on_'):
                            self.assertEqual(node['routes'][key],original[key])
                self.assertFalse(ai['execution_allowed'])
                self.assertFalse(offline['execution_allowed'])
                self.assertTrue(review_context(ai['review_snapshot'])['hard_checks']['passed'])

    def test_registered_steps_cannot_restore_disabled_operations_or_change_routes(self):
        from backend.workflow_docs import scenario_reference
        from backend.workflow_docs.compose import review_context
        library=scenario_reference.active_operations()
        library.pop('robot.meta.envelop_grasp')
        with patch.object(scenario_reference,'active_operations',return_value=library):
            plan=api.compose_text(api.TextTask(text='样品定时静置'))
        gap=next(n for n in plan['nodes'] if n['id']=='pick')
        self.assertEqual(gap['kind'],'gap')
        self.assertNotIn('operation_id',gap)
        snapshot=plan['review_snapshot']
        snapshot['nodes'][0]['routes']['next']='complete'
        with self.assertRaises(ValueError):
            review_context(snapshot)

    def test_registered_audits_detect_changed_operations_and_routes(self):
        from backend.agent_harness import decomposition, document_audit
        plan=api.compose_text(api.TextTask(text='样品定时静置'))
        pick=next(n for n in plan['nodes'] if n['id']=='pick')
        pick['operation_id']='other'
        pick['routes']['next']='complete'
        questions=decomposition.contract({'workflow':plan})['questions']
        self.assertTrue(any(q['errors'] for q in questions if 'pick' in q['node_ids']))
        errors,_=document_audit.review(plan,'ordering',{})
        self.assertTrue(any('pick' in error['step_ids'] for error in errors))

    def test_registered_parameter_edits_must_respect_definition(self):
        from copy import deepcopy
        from backend.workflow_docs.compose import review_context
        plan=api.compose_text(api.TextTask(text='样品定时静置'))
        snapshot=plan['review_snapshot']
        snapshot['parameters']['sample_name']['value']='测试样品'
        snapshot['parameters']['hold_seconds']['value']=30
        review_context(deepcopy(snapshot))
        for key,value in [('hold_seconds',0.5),('hold_seconds',86401),('storage_mode','未知方式')]:
            bad=deepcopy(snapshot)
            bad['parameters'][key]['value']=value
            with self.assertRaises(ValueError):
                review_context(bad)

    def test_partial_registered_task_is_not_a_full_run(self):
        from backend.workflow_docs.scenario_reference import resolve_name
        for text in ['不进行油脂提取','模拟油脂提取，只做前处理','样品定时静置 5 分钟','VD10检测并称量']:
            self.assertIsNone(resolve_name(text,'文字任务'))
        self.assertEqual(resolve_name('油脂提取','文字任务')['id'],'leather_fat_extraction')
        self.assertEqual(resolve_name('模拟油脂提取','文字任务')['id'],'soxhlet_simulation')

    def test_pepper_partial_and_custom_requests_do_not_expand(self):
        for text in ['花椒麻度检测，只完成样品前处理','花椒麻度检测\n称量样品。','不进行花椒麻度检测']:
            with self.subTest(text=text):
                plan=api.compose_text(api.TextTask(text=text))
                self.assertNotIn('scenario_id',plan)
                self.assertEqual(api.current(plan['name'],plan['version'])['sources'][0]['name'],'输入框.txt')

    def test_reuse_requires_unchanged_evidence_and_complete_order(self):
        flow = self.create('称量样品。\n加入约50 mL甲醇。')
        order = [p['id'] for p in flow['phases']]
        args = (flow['name'],flow['version'])
        signature = api.draft(*args,order)['source_digest']
        plan = api.compose_document(*args,api.DocumentPlan(order=order,expected_digest=signature))
        self.assertEqual(plan['source_digest'],signature)
        for keys, expected, status in [(order,'0'*64,409), (order+order,signature,422)]:
            with self.assertRaises(HTTPException) as caught:
                api.compose_document(*args,api.DocumentPlan(order=keys,expected_digest=expected))
            self.assertEqual(caught.exception.status_code,status)

    def test_scoped_reuse_requires_its_dependencies_and_preserves_archive(self):
        flow = self.create('P01 准备\n操作：称量样品。\nP02 混合\n前序步骤：P01。\n操作：搅拌均匀。\n'
                           'P03 观察\n前序步骤：P02。\n操作：观察颜色。')
        order = [p['id'] for p in flow['phases']]
        args = (flow['name'], flow['version'])
        def scoped(ids, signature=api.digest(flow)):
            return api.compose_document(*args,api.DocumentPlan(
                order=order,expected_digest=signature,selected_phases=ids))
        plan = scoped(['P01','P02'])
        self.assertEqual({p['source_phase'] for p in plan['phases']},{'P01','P02'})
        self.assertFalse(plan['execution_allowed'])
        self.assertEqual(api.current(*args),flow)
        for ids in [['P02'],['P01','P01'],['P99']]:
            with self.assertRaises(HTTPException):
                scoped(ids)
        with self.assertRaises(HTTPException):
            scoped(['P01'],None)

    def test_text_task_rejects_empty_or_privileged_fields(self):
        for payload in [dict(text='  '), dict(text='称量样品',execution_allowed=True),
                        dict(text='称量样品',nodes=[]), dict(text='a'*60001)]:
            with self.assertRaises(ValueError):
                api.TextTask(**payload)
        with self.assertRaises(HTTPException):
            api.compose_text(api.TextTask(text='称量样品。',name='../escape'))
        with patch.object(api,'gateway_config',return_value=SimpleNamespace(api_key='')):
            with self.assertRaisesRegex(HTTPException,'统一 API 配置'):
                api.compose_text(api.TextTask(text='称量样品。',profile='default'))
        with patch.object(api,'gateway_config',return_value=SimpleNamespace(api_key='test',profiles={'default':{}})), \
             patch.object(api,'analyze',side_effect=ValueError('模型结果未通过校验')):
            with self.assertRaises(HTTPException):
                api.compose_text(api.TextTask(text='称量样品。',profile='default'))
        self.assertEqual(api.versions('文字任务'),[])

    def test_instrument_nouns_and_prior_results_are_not_actions(self):
        result=self.match_text('使用称量设备称量并记录所取样品的重量。')
        self.assertEqual([c['operation_id'] for c in result['calls']],['robot.meta.read_balance_mass'])
        self.assertEqual([r['status'] for r in result['requirements']],['直接匹配','数据记录'])
        result=self.match_text('仅当【浓度已读取并记录】时：加入5 mL水。')
        self.assertEqual([c['operation_id'] for c in result['calls']],['liquid_dispenser.meta.dispense'])
        self.assertIn('流程控制',[r['kind'] for r in result['requirements']])
        self.assertIn('固定',[r['verb'] for r in self.match_text('固定试管。')['requirements']])

    def test_explicit_transfer_and_repeated_stirring(self):
        result=self.match_text('将试管放入60℃水浴。')
        self.assertEqual([c['operation_id'] for c in result['calls']],['robot.meta.transfer_object'])
        result=self.match_text('用磁力搅拌器搅拌5分钟，再搅拌10分钟。')
        self.assertEqual([c['operation_id'] for c in result['calls']],
                         ['magnetic_stirrer.meta.start','magnetic_stirrer.meta.stop']*2)

    def test_reference_before_read_preserves_evidence(self):
        def plan(text):
            flow=api.analyze('其他检测','V101',{'S1-段落1':'P01 光度测量','S1-段落2':'操作：'+text},[])
            return api.compose(flow,[p['id'] for p in flow['phases']])
        reading='用紫外分光光度计读取样品吸光度。'
        draft=plan(reading+'用水作空白对照。')
        nodes=[n for n in draft['nodes'] if n['kind']=='action']
        self.assertEqual([n['operation_id'].split('.')[-1] for n in nodes],['set_blank','read_absorbance'])
        self.assertEqual([n['step_id'] for n in nodes],['P01.02','P01.01'])
        self.assertEqual(draft['phases'][0]['document_step_id'],'P01.02')
        later=plan(reading+'用下次测量的溶液作空白对照。')
        self.assertEqual(later['nodes'][0]['operation_id'].split('.')[-1],'read_absorbance')
        self.assertFalse(draft['execution_allowed'])

    def test_control_scopes_and_level_feedback_are_not_equipment_commands(self):
        result=self.match_text('每个样品准备三份独立平行样。依次完成四个工位的安装。保持试管竖直，避免污染。')
        controls=[r['control'] for r in result['requirements'] if r.get('control')]
        self.assertEqual([c['type'] for c in controls],['parallel','repeat','constraint'])
        self.assertEqual([c['count'] for c in controls[:2]],['三','四'])
        self.assertFalse(result['calls'])
        level=self.match_text('向抽提室加入水至高度的三分之一。')
        self.assertEqual([c['operation_id'] for c in level['calls']],
                         ['liquid_dispenser.meta.dispense','robot.meta.inspect_liquid_level'])
        self.assertTrue(any(r.get('requires_feedback') for r in level['requirements']))
        other=self.match_text('向烧杯加入水至高度的三分之一。')
        self.assertNotIn('robot.meta.inspect_liquid_level',[c['operation_id'] for c in other['calls']])
        check=self.match_text('检查接头是否完整、支架是否牢固。')
        self.assertEqual([p['criterion'] for p in check['sentence_parts']['P01.01']['actions']],
                         ['接头是否完整','支架是否牢固'])

    def test_preview_preserves_prohibitions_and_stop_actions(self):
        flow=api.analyze('通用处理','V101',{'S1-段落1':'P01 样品处理',
            'S1-段落2':'操作：将称量瓶清洗干净。不得超过设备容量。停止搅拌。'},[])
        draft=api.compose(flow,[p['id'] for p in flow['phases']])
        self.assertEqual(draft['phases'][0]['label'],'清洗称量瓶')
        self.assertEqual(draft['phases'][-1]['label'],'停止搅拌')
        self.assertTrue(any('不得超过设备容量' in p['subtitle'] for p in draft['phases']))

    def test_optical_blank_precedes_series_and_metric_requires_evidence(self):
        text='P01 对照液测量\n操作：用分光光度计检测系列标准液，检测时使用溶剂空白对照；'
        result=self.match_text(text+'\nP02 拟合\n前序步骤：P01。\n操作：以吸光度为纵坐标、浓度为横坐标绘制标准曲线。')
        self.assertEqual([c['operation_id'].split('.')[-1] for c in result['calls']],
                         ['set_blank','read_absorbance','fit_standard_curve'])
        self.assertNotIn('uv_spectrophotometer.meta.read_absorbance',
                         [c['operation_id'] for c in self.match_text(text)['calls']])

    def test_method_uncertainty_is_not_a_capability_or_a_user_field(self):
        flow=self.create('将样品搅拌均匀。\n用溶剂制备空白对照。\n加入水。')
        plan=self.plan(flow)
        self.assertFalse(plan['capability']['missing_operations'])
        self.assertEqual(plan['capability']['verdict'],'unknown')
        self.assertFalse(any(n['kind']=='gap' for n in plan['nodes']))
        self.assertTrue(all(r['execution_blocked'] for r in plan['internal_reviews']))
        self.assertEqual(len(plan['internal_reviews']),2)
        self.assertFalse(plan['execution_allowed'] or plan['physical_ready'])
        self.assertEqual([c['label'] for c in plan['clarifications']],['加液量'])
        with self.assertRaises(HTTPException):
            api.approve(flow['name'],flow['version'],api.Approval(action=plan['internal_reviews'][0]['requirement_id'],
                device='generic',title='另建搅拌',inputs='样品',outcome='结果',approve=True))

    def test_sample_reference_links_to_only_one_dose(self):
        flow=self.create('P01 样品处理\n操作：搅拌使其均匀后取样。取合适(1g)样品于瓶中。')
        nodes=self.plan(flow)['nodes']
        self.assertEqual([(n['step_id'],n['sample_step_id']) for n in nodes if 'sample_step_id' in n],
                         [('P01.01','P01.02')])
        self.assertEqual([n['step_id'] for n in nodes
                          if n.get('operation_id')=='gravimetric_doser.meta.dispense'],['P01.02'])

    def test_local_equipment_evidence_does_not_override_explicit_method(self):
        result=self.match_text('使用磁力搅拌器。搅拌5分钟。')
        self.assertEqual([c['operation_id'] for c in result['calls']],['magnetic_stirrer.meta.start','magnetic_stirrer.meta.stop'])
        self.assertFalse(self.match_text('使用磁力搅拌器。改用玻璃棒搅拌。')['calls'])
        self.assertFalse(self.match_text('使用磁力搅拌器。\n搅拌5分钟。')['calls'])

    def test_reparse_archive_uses_original_inputs_and_keeps_old_steps(self):
        name='独立样品处理'
        files=[UploadFile(io.BytesIO(text.encode()),filename='资料.txt')
               for text in ('加入20 mL水。','移取1 mL样品。')]
        first=api.create(name,files,'',False,'观察至清澈透明。')
        self.assertEqual(first['matching_version'],api.MATCH_VERSION)
        self.assertEqual(first['parsing_version'],api.PARSING_VERSION)
        legacy={k:v for k,v in first.items() if k not in ('document_count','matching_version','parsing_version')}
        legacy['phases'][0]['title']='旧拆解标题'
        path=api.output(name,'V001')/'workflow.json'
        path.write_text(json.dumps(legacy),encoding='utf8')
        order=[p['id'] for p in legacy['phases']]
        matched=api.draft(name,'V001',order)
        self.assertEqual(matched['phases'][0]['title'],'旧拆解标题')
        self.assertEqual(api.versions(name),['V001'])
        result=api.reparse(name,'V001',api.ReparseRequest())
        flow=result['flow']
        self.assertNotEqual(flow['phases'][0]['title'],'旧拆解标题')
        self.assertEqual(flow['blocks'],first['blocks'])
        self.assertEqual(flow['document_count'],2)
        self.assertEqual(flow['reparsed_from'],'V001')
        self.assertEqual(result['check']['mapping']['version'],'V002')
        self.assertEqual(result['check']['mapping']['matching_version'],flow['matching_version'])
        self.assertEqual(api.current(name,'V001'),legacy)
        self.assertEqual(api.current(name,'V002'),flow)
        self.assertTrue((api.output(name,'V002')/'workflow.docx').is_file())
        api.remove_version(name,'V001')
        self.assertEqual(api.reparse(name,'V002',api.ReparseRequest())['flow']['blocks'],first['blocks'])

    def test_reparse_rejects_changed_or_missing_input_without_new_version(self):
        name=self.create('加入20 mL水。')['name']
        path=api.folder(name)/'用户输入'/'V001'/'1-材料.txt'
        path.write_bytes(b'changed')
        with self.assertRaises(HTTPException) as err:
            api.reparse(name,'V001',api.ReparseRequest())
        self.assertEqual(err.exception.status_code,409)
        path.unlink()
        with self.assertRaises(HTTPException) as err:
            api.reparse(name,'V001',api.ReparseRequest())
        self.assertEqual(err.exception.status_code,422)
        self.assertEqual(api.versions(name),['V001'])

    def test_reparse_partial_history_appends_after_highest_version(self):
        name='样品处理'
        root=api.folder(name)
        for version in ('V002','V017'):
            folder=root/'用户输入'/version
            folder.mkdir(parents=True)
            data='加入20 mL水。'.encode()
            (folder/'1-材料.txt').write_bytes(data)
            dest=api.output(name,version)
            dest.mkdir(parents=True)
            source=dict(name='材料.txt',sha256=api.hashlib.sha256(data).hexdigest())
            (dest/'workflow.json').write_text(json.dumps(dict(sources=[source],blocks={})),encoding='utf8')
        self.assertEqual(api.reparse(name,'V002',api.ReparseRequest())['flow']['version'],'V018')

    def test_document_to_editor(self):
        flow = self.create('水浴加热（70℃）至样品清澈透明。\n加入甲醇。\n加入甲醇。\n检查无法识别的装置。')
        plan = self.plan(flow)
        self.assertEqual(plan['source_type'],'workflow_document')
        self.assertFalse(plan['execution_allowed'])
        self.assertFalse(plan['physical_ready'])
        self.assertEqual(api.current(flow['name'],flow['version']),flow)
        from backend.workflow_docs.matching import active_operations
        library=active_operations()
        actions=[n for n in plan['nodes'] if n['kind']=='action']
        self.assertEqual(len(actions),5)
        for n in actions:
            self.assertEqual(n['operation_version'],library[n['operation_id']]['version'])
        self.assertEqual(len({n['id'] for n in actions}),5)
        self.assertTrue(any(n['kind']=='gap' and 'operation_id' not in n for n in plan['nodes']))
        self.assertTrue(any(n.get('requires_feedback') for n in plan['nodes']))
        self.assertEqual(len(plan['clarifications']),2)
        self.assertEqual([p['value'] for p in plan['parameters'].values()],[70,None,None])
        self.assertEqual([c['label'] for c in plan['clarifications']],['加液量','加液量'])
        with self.assertRaises(HTTPException):
            api.compose_document(flow['name'],flow['version'],api.DocumentPlan(order=['P01']))
        with self.assertRaises(ValueError):
            api.DocumentPlan(order=['P01'],execution_allowed=True)

    def test_wavelength_and_detection_have_distinct_descriptions(self):
        for value, target in [('254','样品'), ('280','对照液')]:
            text=f'将检测波长调整至{value}nm对{target}进行检测。'
            rows=self.match(text)['mapping']['requirements']
            actions=[r for r in rows if 'operation_summary' in r]
            self.assertEqual([r['operation_summary'] for r in actions],
                             [f'将检测波长设为{value} nm', f'在{value} nm波长下检测{target}'])
            self.assertEqual(len({r['id'] for r in actions}),2)
            self.assertEqual({r['context'] for r in actions},{text})
            self.assertEqual(actions[0]['operation_ids'],['uv_spectrophotometer.meta.set_wavelength'])
            self.assertEqual(actions[1]['candidates'],['uv_spectrophotometer.meta.read_absorbance'])
            self.assertEqual(actions[1]['status'],'需要确认')

    def test_instrument_readouts_and_explicit_settings(self):
        cases=[
            ('将检测波长调整至254nm对样品进行检测（保证测定吸光度在0.3~0.7范围内）。',
             ['uv_spectrophotometer.meta.set_wavelength','uv_spectrophotometer.meta.read_absorbance']),
            ('P01 检测\n操作：将波长调至320 nm，对样品进行检测。保证测定吸光度在0.3~0.7范围内。',
             ['uv_spectrophotometer.meta.set_wavelength','uv_spectrophotometer.meta.read_absorbance']),
            ('用紫外分光光度计检测样品的吸光度。',['uv_spectrophotometer.meta.read_absorbance']),
            ('读取天平质量，测量吸光度。',['robot.meta.read_balance_mass','uv_spectrophotometer.meta.read_absorbance']),
            ('测定样品吸光度，再测量吸光度。',['uv_spectrophotometer.meta.read_absorbance']*2),
            ('将水浴温度调至40℃并加热。',['water_bath.meta.set_temperature','water_bath.meta.start']),
            ('将烘箱温度设为90℃。',['drying_oven.meta.set_temperature']),
            ('将磁力搅拌器转速调至200 rpm。',['magnetic_stirrer.meta.set_speed']),
        ]
        for text,expected in cases:
            with self.subTest(text=text):
                review=self.match(text)
                self.assertEqual([c['operation_id'] for c in review['mapping']['calls']],expected)
                self.assertFalse(review['unconfirmed'])

    def test_distinct_or_negated_measurements_do_not_trigger_uv(self):
        for text in ('将荧光激发波长调整至350nm对样品进行检测。','禁止将检测波长调整至254nm对样品进行检测。',
                     '对样品进行检测。','将压力调整至100 kPa。'):
            with self.subTest(text=text):
                self.assertFalse(self.match(text)['mapping']['calls'])

    def test_unfamiliar_scene_requires_confirmation_for_unspecified_readout(self):
        flow=self.create('将波长调整至310 nm对溶液进行检测。')
        flow['name']='未登记的检测方法'
        read='uv_spectrophotometer.meta.read_absorbance'
        flow['actions'][-1]['selected']=read
        with patch('backend.workflow_docs.matching.decide') as decide_model:
            mapping=api.match_document(flow,'p')
            decide_model.assert_not_called()
        self.assertEqual([c['operation_id'] for c in mapping['calls']],['uv_spectrophotometer.meta.set_wavelength'])
        self.assertEqual(mapping['requirements'][-1]['candidates'],[read])
        self.assertFalse(mapping['execution_allowed'])
        with patch('backend.workflow_docs.matching.active_operations',return_value={}):
            missing=api.match_document(flow)
        self.assertFalse(missing['calls'])
        self.assertFalse(any(r['candidates'] for r in missing['requirements']))

    def test_reader_separates_purposes_without_changing_source_or_calls(self):
        from backend.workflow_docs.compose import clauses, presentation_steps
        text='取色素标准品，用乙醇（分析纯）配制不同浓度的标准溶液，用纯水作为空白对照。'
        flow=api.analyze('色素测定','V001',{'S1-段落1':text},[])
        phase=flow['phases'][0]
        self.assertEqual(phase['title'],'配制标准液和空白对照液')
        phase['title']='准备已知浓度的对照液和空白对照'
        views,_,_=presentation_steps([phase],[])
        self.assertEqual([v['subtitle'] for v in views],[
            '用符合分析实验纯度要求的乙醇溶解色素标准品，配制一系列已知浓度的标准液',
            '用纯水准备不含样品的空白对照液'])
        self.assertEqual({v['source_title'] for v in views},{'配制标准液和空白对照液'})
        self.assertEqual(phase['instructions'][0]['text'],text)
        wash='用清水冲洗烧杯（内壁，外壁），用纯水漂洗试管，用纯水漂洗试管。'
        parts=list(clauses(wash))
        self.assertEqual([s for _,s in parts],['用清水冲洗烧杯（内壁，外壁）','用纯水漂洗试管','用纯水漂洗试管。'])
        for start,line in parts:
            self.assertTrue(wash.startswith(line,start))
        for sentence in ('若需要清洗，用水冲洗烧杯。','清洗前，用水冲洗烧杯。','用水冲洗烧杯（用纯水漂洗，另用水清洗）。'):
            self.assertEqual(list(clauses(sentence)),[(0,sentence)])

    def test_document_reader_steps_keep_sentences_and_reference_amounts(self):
        flow=self.create('取花椒酰胺类物质标准品，用甲醇（分析纯）制备不同浓度的标准液，用甲醇做空白对照，用紫外分光光度计进行检测。\n'
                         '取样前需70℃水浴加热至清澈透明状态，搅拌使其均匀后取样，取合适(0.1g左右)样品于100ml的锥形瓶中，加入甲醇50ml左右，用磁力搅拌器搅拌20分钟（搅拌时保持40℃水浴加热，锥形瓶加塞密封），静置（保证样品冷却至室温），用甲醇（分析纯）定容至100ml。')
        flow['phases'][1]['conditions']=['取合适','0.1g左右','样品','分析纯','设备就绪待确认']
        plan=api.compose(flow,['P01','P02'])
        review=api.draft(flow['name'],flow['version'],['P01','P02'])
        self.assertEqual([v['label'] for v in plan['phases'][:2]],['配制标准液','准备空白对照液'])
        self.assertEqual([n['operation_id'] for n in plan['nodes'] if n['kind']=='action'],
                         [c['operation_id'] for c in review['mapping']['calls']])
        first=[n for n in plan['nodes'] if n['step_id']=='P02.01']
        self.assertEqual([n['arguments']['inspection_item']['value'] for n in first
                          if n.get('operation_id')=='robot.meta.inspect_sample_appearance'],
                         ['样品是否清澈透明','样品外观是否均匀'])
        self.assertEqual([n['step_id'] for n in plan['nodes']
                          if n.get('operation_id')=='gravimetric_doser.meta.dispense'],['P02.01'])
        summaries=[r['operation_summary'] for r in review['mapping']['requirements'] if 'operation_summary' in r]
        self.assertEqual(summaries[:2],['取用花椒酰胺类物质标准品','配制标准液：加入甲醇'])
        self.assertTrue(any('制备不同浓度的对照液' in s for s in summaries))
        self.assertNotIn('检测',summaries[0])
        self.assertIn('用甲醇做空白对照',summaries)
        self.assertIn('用紫外分光光度计检测不同浓度的标准液',summaries)
        self.assertIn('给锥形瓶加塞密封',summaries)
        self.assertIn('用磁力搅拌器搅拌锥形瓶中的液体20分钟',summaries)
        self.assertIn('搅拌时，将锥形瓶保持在40℃水浴中',summaries)
        steps=[p for p in plan['phases'] if p['source_phase']=='P02']
        self.assertEqual(len(steps),6)
        self.assertEqual({p['source_title'] for p in steps},{flow['phases'][1]['title']})
        for view,parts in zip(steps,[('70℃','清澈透明'),('约 0.1 g','100 mL'),('约 50 mL',),
                                    ('40℃','20分钟','加塞'),('冷却到室温',),('总体积','100 mL')]):
            for part in parts:
                self.assertIn(part,view['subtitle'])
            self.assertNotRegex(view['subtitle'],'分析纯|取合适|待确认')
        self.assertFalse(plan['clarifications'])
        self.assertEqual([v['label'] for v in plan['parameters'].values() if v['editable']],['目标取样质量','加液量'])
        self.assertEqual([f['reference'] for f in plan['parameters'].values() if f['source']=='reference'],[0.1,50])
        self.assertFalse(any(n['kind']=='gap' for n in plan['nodes'] if n['phase_id'].startswith('P02')))
        calls=[n['operation_id'] for n in plan['nodes'] if n['kind']=='action']
        self.assertEqual(calls.count('magnetic_stirrer.meta.start'),2)
        self.assertEqual(calls.count('gravimetric_doser.meta.dispense'),1)
        self.assertEqual(calls.count('robot.meta.insert_tip_or_stopper'),1)
        gaps=[n for n in plan['nodes'] if n['kind']=='gap']
        self.assertFalse(gaps)
        self.assertTrue(any('检测指标' in r['reason'] for r in plan['internal_reviews']))
        self.assertTrue(any(n['kind']=='guard' and '配制记录' in n['label'] for n in plan['nodes']))
        self.assertFalse(any('operation_id' in n for n in gaps))

    def test_context_and_dependencies_are_local_to_source(self):
        flow=self.create('P01 对照液\n操作：用分光光度计对系列标准液进行检测。\n'
                         'P02 拟合\n前序步骤：P01。\n操作：以吸光度为纵坐标、浓度为横坐标绘制标准曲线。')
        flow['name']='其他光度测量'
        read='uv_spectrophotometer.meta.read_absorbance'
        self.assertEqual(api.match_document(flow)['calls'][0]['operation_id'],read)
        flow['phases'][1]['requires']=[]
        self.assertNotIn(read,[c['operation_id'] for c in api.match_document(flow)['calls']])
        flow['phases'][0]['notes']=['待测样品的吸光度范围']
        self.assertNotIn(read,[c['operation_id'] for c in api.match_document(flow)['calls']])
        flow['phases'][0]['notes']=['标准液的吸光度范围']
        self.assertEqual(api.match_document(flow)['calls'][0]['operation_id'],read)

    def test_unique_standard_series_and_curve_share_source(self):
        flow=self.create('P01 对照液\n操作：制备不同浓度的标准液，用分光光度计进行检测。\n'
                         'P02 拟合\n操作：以吸光度为纵坐标、浓度为横坐标绘制标准曲线。')
        flow['phases'][1]['requires']=[]
        read='uv_spectrophotometer.meta.read_absorbance'
        self.assertIn(read,[c['operation_id'] for c in api.match_document(flow)['calls']])
        preview=api.compose(flow,['P01','P02'])
        self.assertIn('用分光光度计测量各浓度标准液的吸光度',[p['subtitle'] for p in preview['phases']])
        for step in flow['phases'][1]['instructions']:
            step['source']='S2-段1'
        self.assertNotIn(read,[c['operation_id'] for c in api.match_document(flow)['calls']])

    def test_one_sentence_separates_preparations_reference_and_series(self):
        flow=api.analyze('其他检测','V001',{
            'S1-段1':'P01 配制对照液',
            'S1-段2':'操作：取标准品，用水制备不同浓度的标准液，用水做空白对照，用分光光度计进行检测。',
            'S1-段3':'P02 拟合',
            'S1-段4':'操作：以吸光度为纵坐标、浓度为横坐标绘制标准曲线。'},[])
        plan=api.compose(flow,['P01','P02'])
        nodes=[n for n in plan['nodes'] if n['phase_id'].startswith('P01')]
        self.assertEqual({n['step_id'] for n in nodes},{'P01.01'})
        self.assertEqual([(n['phase_id'],n.get('control',{}).get('type') or n.get('operation_id'))
                          for n in nodes],[('P01.01','robot.meta.take_reference_material'),('P01.01','for_each'),('P01.01','preparation'),
                                          ('P01.02','liquid_dispenser.meta.dispense'),
                                          ('P01.02','uv_spectrophotometer.meta.set_blank'),('P01.03','for_each')])
        self.assertEqual(nodes[-1]['operation_id'],'uv_spectrophotometer.meta.read_absorbance')
        self.assertEqual(len(plan['sentence_parts']['P01.01']['prerequisites']),1)
        self.assertEqual(nodes[0]['label'],'取用标准品')
        self.assertEqual(nodes[0]['kind'],'action')
        self.assertEqual(nodes[1]['operation_id'],'liquid_dispenser.meta.dispense')
        for n in (nodes[1],nodes[3]):
            self.assertEqual(n['prerequisite']['owner'],'method')
            self.assertFalse(n['prerequisite']['confirmed'])
            self.assertNotIn('volume_ml',n['arguments'])
        self.assertFalse(plan['parameters'])
        self.assertFalse(plan['clarifications'])

    def test_preparation_does_not_borrow_other_amounts_or_duplicate_actions(self):
        def draft(text):
            flow=api.analyze('其他检测','V001',{'S1-段1':text},[])
            return api.compose(flow,[p['id'] for p in flow['phases']])
        p=draft('取5 mL母液，用乙醇配制标准液。')
        self.assertEqual([v['value'] for v in p['parameters'].values()],[5])
        self.assertFalse(p['clarifications'])
        for text in ('取用色素标准品。','取标准品。'):
            self.assertEqual([n['operation_id'] for n in draft(text)['nodes'] if n['kind']=='action'],
                             ['robot.meta.take_reference_material'])
        p=draft('取0.2 g标准品，用10 mL乙醇配制标准液。')
        self.assertEqual([v['value'] for v in p['parameters'].values()],[0.2,10])
        self.assertFalse(p['clarifications'])
        p=draft('用水配制标准液：移取2 mL原液，加入溶剂，定容至100 mL。')
        self.assertEqual(sum(n.get('operation_id')=='liquid_dispenser.meta.dispense' for n in p['nodes']),1)
        for t in ('用上述处理甲醇做空白对照。','用分光光度计测量标准液。','禁止用水配制标准液。'):
            self.assertFalse(any(n.get('operation_id')=='liquid_dispenser.meta.dispense' for n in draft(t)['nodes']))

    def test_measurement_uses_local_object_and_only_supported_metric(self):
        from backend.workflow_docs.compose import presentation_steps
        def show(text):
            phase=dict(id='P01',title='试验',instructions=[dict(id='P01.01',text=text)],requires=[],output='')
            return presentation_steps([phase],[])[0][-1]['subtitle']
        self.assertEqual(show('收集滤液，用浊度计进行测量。'),'用浊度计测量滤液')
        self.assertEqual(show('取试片，用天平称量。'),'用天平称量试片')
        self.assertEqual(show('配制标准溶液，用水作为空白对照，用仪器进行检测。'),'用仪器检测标准溶液')
        self.assertEqual(show('配制试样，用仪器对滤液进行检测。'),'用仪器对滤液进行检测')
        self.assertIn('对象未注明',show('取样品和试样，用仪器进行检测。'))
        self.assertIn('对象未注明',show('用仪器进行测定。'))

    def test_heat_stir_and_separate_visual_checks(self):
        def draft(text):
            flow=api.analyze('其他检测','V101',{'S1-段落1':text},[])
            return api.compose(flow,[p['id'] for p in flow['phases']])
        vision='robot.meta.inspect_sample_appearance'
        plan=draft('水浴加热到65度，观察至清澈透明，再用磁力搅拌器搅拌均匀。')
        actions=[n for n in plan['nodes'] if n.get('operation_id')]
        self.assertEqual([n['operation_id'] for n in actions],[
            'water_bath.meta.set_temperature','water_bath.meta.start',vision,'magnetic_stirrer.meta.start',vision])
        key=actions[0]['arguments']['temperature_c']['parameter_ref']
        self.assertEqual(plan['parameters'][key]['value'],65)
        self.assertEqual([a['action'] for s in plan['sentence_parts'].values() for a in s['actions']],
                         ['设置水浴温度为65℃','启动水浴加热','观察样品是否清澈透明','搅拌','观察样品外观是否均匀'])
        explicit=draft('将水浴温度设定为45℃，启动水浴加热。')
        self.assertEqual(sum(a['verb']=='设置水浴温度' for s in explicit['sentence_parts'].values()
                             for a in s['actions']),1)
        for text,expected in [('观察样品是否清澈、是否均匀。',2),('搅拌试样至均匀。',1),
                              ('检查温度是否均匀。',0),('将混匀皮样放入称量瓶。',0)]:
            self.assertEqual(sum(n.get('operation_id')==vision for n in draft(text)['nodes']),expected,text)

    def test_preview_resolves_objects_only_with_local_evidence(self):
        from backend.workflow_docs.compose import presentation_steps
        def phase(pid,lines,output='',requires=()):
            return dict(id=pid,title='试验',output=output,requires=requires,
                        instructions=[dict(id=f'{pid}.{i:02d}',text=t) for i,t in enumerate(lines,1)])
        phases=[phase('P01',['将盖子打开或错开放置，与坩埚一同放入80℃烘箱。','首次烘干 2 h。','取出后盖好瓶盖。']),
                phase('P02',['烘干 1 h。','收集碎屑。','与试片充分混匀。'],'提取液'),
                phase('P03',['用滤膜过滤。'],'原液、溶液',['P02']),
                phase('P04',['用滤纸过滤。'],'',['P03'])]
        lines=[v['subtitle'] for v in presentation_steps(phases,[])[0]]
        self.assertEqual(lines[1:4],['首次烘干坩埚和盖子 2 h','取出坩埚和盖子后，盖好瓶盖','烘干 1 h'])
        self.assertEqual(lines[5:],['将碎屑与试片充分混匀','用滤膜过滤上一步得到的提取液','用滤纸过滤'])

    def test_method_controls_are_checked_in_split_and_in_actual_order(self):
        from backend.agent_harness import document_audit, decomposition
        def draft(text):
            flow=api.analyze('其他检测','V101',{'S1-段落1':text},[])
            return api.compose(flow,[p['id'] for p in flow['phases']])
        def errors(plan):
            return document_audit.review(plan,'ordering',{})[0]
        for text,key,bad in [('用磁力搅拌器搅拌7分钟。','value','8'),
                             ('各通道分别完成至少8次完整回流循环。','operator','='),
                             ('弃去初滤液12mL。','role','sample')]:
            plan=draft(text)
            self.assertFalse(errors(plan))
            split=plan['sentence_parts']['P01.01']['actions']
            item=next(a for a in split if a.get('control'))
            item['control']={**item['control'],key:bad}
            self.assertTrue(decomposition.contract({'workflow':plan})['questions'][0]['errors'])
            self.assertFalse(errors(plan))
            node=next(n for n in plan['nodes'] if n.get('control'))
            node['control']={**node['control'],key:bad}
            self.assertTrue(errors(plan))
        plan=draft('用磁力搅拌器搅拌7分钟。停止搅拌。')
        self.assertEqual([n['kind'] for n in plan['nodes']],['action','guard','action'])
        plan['nodes'][1:]=reversed(plan['nodes'][1:])
        self.assertTrue(errors(plan))
        plan=draft('用水配制不同浓度的标准液。')
        q=decomposition.contract({'workflow':plan})['questions'][0]
        self.assertIn('pass',[item['id'] for item in q['choices']])
        self.assertFalse(q['errors'])
        plan=draft('取色素标准品，用乙醇配制系列标准溶液。')
        parts=plan['sentence_parts']['P01.01']
        actions=parts['actions']
        self.assertEqual(actions[0]['action'],'取用色素标准品')
        for subset,missing in [(actions[1:],'取用'),(actions[:1],'加入乙醇'),
                               ([actions[0],dict(actions[1],control={})],'各浓度')]:
            parts['actions']=subset
            errors=decomposition.contract({'workflow':plan})['questions'][0]['errors']
            self.assertIn(missing,''.join(errors))

    def test_reference_and_actual_repeat_are_distinct(self):
        for prefix,count in [('',0),('再',1)]:
            flow=self.create('P01 样品\n操作：搅拌均匀后取样。'+prefix+'取合适(1g)样品于瓶中。')
            rows=api.match_document(flow)['requirements']
            self.assertEqual(len([r for r in rows if r['verb']=='取样' and r['kind']!='非操作内容']),count)
            self.assertEqual(len([r for r in rows if r.get('reference_to')]),1-count)

    def test_source_only_preparation_and_quantity_roles(self):
        plan=self.plan(self.create('配制标准液：移取2 mL原液，加入溶剂，定容至100 mL。'))
        self.assertEqual([n['operation_id'] for n in plan['nodes'] if n['kind']=='action'],
                         ['robot.meta.transfer_liquid','liquid_dispenser.meta.dispense','volumetric_station.meta.fill_to_mark'])
        self.assertFalse(any('配制记录' in item['message'] for item in plan['integrity']))
        self.assertEqual([v['value'] for v in plan['parameters'].values()],[2,None,100])
        self.assertFalse(any(n['kind']=='gap' for n in plan['nodes']))
        plan=self.plan(self.create('过滤，收集10mL滤液。\n移取1 mL滤液于50 mL容量瓶中。'))
        self.assertEqual([v['value'] for v in plan['parameters'].values()],[10,1])
        flow=self.create('用甲醇制备不同浓度的标准液。')
        review=api.match_document(flow)
        self.assertEqual([c['operation_id'] for c in review['calls']],['liquid_dispenser.meta.dispense'])
        guard=next(r for r in review['requirements'] if r['kind']=='流程控制')
        self.assertTrue(guard['method_gap'])
        self.assertFalse(guard['prerequisite']['confirmed'])
        with self.assertRaises(HTTPException):
            api.unresolved(flow,guard['id'])

    def test_standard_preparation_goal_is_not_a_missing_operation(self):
        for goal in ('制备不同浓度的标准液','配制系列标准溶液','配制已知浓度的对照液'):
            flow=self.create(goal+'。用分光光度计测量样品吸光度。')
            flow['name']='其他检测流程'
            plan=api.compose(flow,[p['id'] for p in flow['phases']])
            self.assertFalse(plan['capability']['missing_operations'])
            self.assertTrue(any('配制记录' in item['message'] for item in plan['integrity']))
            self.assertEqual(plan['nodes'][0]['kind'],'guard')
            self.assertFalse(plan['nodes'][0]['prerequisite']['confirmed'])
            self.assertEqual([n['operation_id'] for n in plan['nodes'] if n['kind']=='action'],
                             ['uv_spectrophotometer.meta.read_absorbance'])
            self.assertFalse(plan['execution_allowed'])

    def test_composition_preserves_data_dependencies_without_extra_operations(self):
        expected=['uv_spectrophotometer.meta.calculate_concentration','uv_spectrophotometer.meta.convert_sample_content']
        for text in ['将吸光值带入标准曲线回归方程中，得出样品含量。','将吸光度代入回归方程，计算样品含量。']:
            flow=self.create(text)
            flow['name']='其他分析方法'
            plan=api.compose(flow,['P01'])
            self.assertEqual([n['operation_id'] for n in plan['nodes'] if n['kind']=='action'],expected)
            self.assertTrue(any('实际样品质量' in i['message'] for i in plan['integrity']))
            self.assertFalse(plan['execution_allowed'])
        self.assertFalse(self.match('不得将吸光值代入标准曲线计算含量。')['mapping']['calls'])

    def test_missing_end_is_reported_not_inserted(self):
        text='将水浴温度设定为45℃，启动水浴加热'
        start=self.match(text+'。')
        self.assertEqual([c['operation_id'] for c in start['mapping']['calls']],
                         ['water_bath.meta.set_temperature','water_bath.meta.start'])
        self.assertTrue(any('停止' in i['message'] for i in start['integrity']))
        self.assertFalse(self.match(text+'，保持5分钟后停止水浴。')['integrity'])

    def test_document_quantities_exclude_internal_and_reference_values(self):
        flow=self.create('加入约50 mL甲醇。\n加入20 mL甲醇。\n水浴加热至70℃，超时30秒。')
        values=list(self.plan(flow)['parameters'].values())
        self.assertNotIn(50,[v['value'] for v in values])
        self.assertIn(20,[v['value'] for v in values])
        self.assertFalse(any('超时' in v['label'] for v in values))

    def test_reference_targets_optional_and_level_is_not_a_volume(self):
        plan=self.plan(self.create('称取约5 g样品。\n加入约50 mL甲醇。\n补加二氯甲烷，至抽提室高度约二分之一处。'))
        self.assertFalse(plan['clarifications'])
        targets=[f for f in plan['parameters'].values() if f['editable']]
        self.assertEqual([f['reference'] for f in targets],[5,50])
        self.assertTrue(all(f['value'] is None for f in targets))
        for n in plan['nodes']:
            if n.get('operation_id')=='robot.meta.read_balance_mass':
                self.assertNotIn('target_mass_g',n['arguments'])

    def test_document_independent_agent_contracts(self):
        flow=self.create('加入甲醇。\n确认无泄漏。')
        roles=[]
        def reply(g,profile,messages):
            role=messages[0]['content'].split('当前职责：')[-1]
            roles.append(role)
            packet=json.loads(messages[-1]['content'])
            contract=packet['decision_contract']
            if role=='ordering':
                return '{"decisions":[],"views":[]}',{}
            result=dict(decisions=[dict(question_id=q['id'],choice_id=q['choices'][0]['id'],
                            issue_ids=q['allowed_issue_ids'] if q['choices'][0]['id']=='fail' else [])
                            for q in contract['questions']],
                        views=[dict(phase_id=v['phase_id'],title_choice='registered',subtitle_choice='registered')
                            for v in contract['views']])
            return json.dumps(result),{}
        gateway=SimpleNamespace(profiles={'test':{}})
        with patch('backend.workflow_docs.compose.gateway_config',return_value=gateway), \
                patch('backend.workflow_docs.compose.generate',side_effect=reply):
            plan=self.plan(flow,'test')
        self.assertEqual(roles,['decomposition','capability','ordering','visualization'])
        self.assertEqual(plan['agents']['capability']['output']['verdict'],'fail')
        self.assertEqual(plan['agents']['ordering']['status'],'failed')
        views=plan['agents']['visualization']['output']['phases']
        self.assertEqual(len(views),len(plan['phases']))
        self.assertTrue(views[0]['parameter_fields'])
        with patch('backend.workflow_docs.compose.gateway_config',return_value=gateway), \
                patch('backend.workflow_docs.compose.generate',side_effect=ValueError('offline')):
            failed=self.plan(flow,'test')
        self.assertTrue(all(s['output'] is None for s in failed['agents'].values()))
        self.assertEqual(plan['nodes'],failed['nodes'])

    def test_versions_and_archive(self):
        flow = self.create('加入样品（事先称量空瓶质量）。\n水浴加热（40℃，20 min）至清澈透明。')
        steps = flow['phases'][0]['instructions']
        self.assertEqual(steps[0]['kind'],'prerequisite')
        self.assertEqual(steps[1]['requires'],[steps[0]['id']])
        self.assertEqual(flow['phases'][1]['instructions'][0]['quantities'],['40℃','20 min'])
        self.assertTrue(any(a['kind']=='视觉观察' for a in flow['actions']))
        self.create('搅拌均匀。')
        self.assertEqual(api.versions(flow['name']),['V002','V001'])
        self.assertEqual(api.current(flow['name'],'V001'),flow)
        doc = Document(api.output(flow['name'],'V001')/'workflow.docx')
        self.assertIn('事先称量空瓶质量',''.join(p.text for p in doc.paragraphs))
        self.assertFalse(flow['execution_allowed'])

    def test_remove_single_version(self):
        first=self.create('称量样品。')
        name=first['name']
        self.create('称重。')
        for invalid in ('../V001','V003'):
            with self.assertRaises(HTTPException):
                api.remove_version(name,invalid)
        api.remove_version(name,'V002')
        self.assertEqual(api.versions(name),['V001'])
        self.assertEqual(api.current(name,'V001'),first)
        with self.assertRaises(HTTPException):
            api.current(name,'V002')
        archived=api.folder(name)/'已移除'/'V002'
        self.assertTrue((archived/'智能体输出'/'workflow.docx').is_file())
        self.assertTrue(any((archived/'用户输入').iterdir()))
        self.assertEqual(self.create('称量。')['version'],'V003')

    def test_permanent_deletion_is_version_and_experiment_scoped(self):
        for name in ('样品批次甲','完全不同的新流程'):
            for text in ('称量。','加入甲醇。','移液。'):
                api.create(name,[UploadFile(io.BytesIO(text.encode()),filename='来源.txt')],'',False,'')
        request=api.PurgeVersion(removed=False,confirmation='V001')
        for invalid in ('../V001','V002'):
            with self.assertRaises(HTTPException):
                api.purge_version(name,invalid,request)
        api.purge_version(name,'V001',request)
        api.remove_version(name,'V002')
        self.assertEqual(api.removed_versions(name),['V002'])
        with self.assertRaises(HTTPException):
            api.purge_version(name,'V002',api.PurgeVersion(removed=False,confirmation='V002'))
        api.purge_version(name,'V002',api.PurgeVersion(removed=True,confirmation='V002'))
        for folder in ('已移除','用户输入','智能体输出'):
            for version in ('V001','V002'):
                self.assertFalse((api.folder(name)/folder/version).exists())
        self.assertEqual(api.versions(name),['V003'])
        self.assertEqual(len(api.versions('样品批次甲')),3)
        self.assertEqual(api.create(name,[UploadFile(io.BytesIO('称量。'.encode()),filename='a.txt')],'',False,'')['version'],'V004')

    def test_vessel_transfers_records_and_unavailable_observation(self):
        plan=self.plan(self.create('将抽提瓶清洗干净。充分漂洗、沥干并编号。将空抽提瓶放入105℃烘箱。'
                                   '烘干6 h。转入干燥器冷却至室温后称量。记录溶剂总加入量。确认无泄漏。'))
        ids=[n['operation_id'] for n in plan['nodes'] if n['kind']=='action']
        self.assertEqual(ids.count('robot.meta.rinse_vessel'),2)
        self.assertEqual(ids.count('robot.meta.transfer_object'),2)
        self.assertNotIn('robot.meta.inspect_sample_appearance',ids)
        self.assertTrue(any(n['kind']=='gap' and '泄漏' in n['context'] for n in plan['nodes']))
        self.assertFalse(any(n['kind']=='gap' and n['label']=='记录' for n in plan['nodes']))

    def test_inventory_and_points(self):
        flow=self.create('D01 | 100 mL锥形瓶 | 盛装样品 | 轻放\nD02 | 100mL锥形瓶 | 盛装样品 | 轻放\n'
                         'P01 样品准备\n设备与器具：标准品、锥形瓶及适配的取样装置。\n操作：\n'
                         '核对样品。资料中的约0.1 g仅为参考量。')
        doc=Document(io.BytesIO(api.word(flow)))
        self.assertEqual(len(doc.tables[0].rows),2)
        lines=[p.text for p in doc.paragraphs]
        self.assertIn('1. 核对样品。',lines)
        self.assertEqual(lines[lines.index('注意要点：')+1],'资料中的约0.1 g仅为参考量。')

    def test_word_layout(self):
        flow=self.create('将样品加入锥形瓶。')
        doc=Document(api.output(flow['name'],flow['version'])/'workflow.docx')
        self.assertEqual(doc.tables[0].cell(1,1).text,'锥形瓶')
        self.assertEqual(doc.tables[0].cell(0,2).text,'主要用途')
        self.assertEqual(doc.tables[0].cell(1,2).text,'盛装样品')
        self.assertTrue(doc.styles['Heading 2'].font.bold)
        self.assertEqual(str(doc.styles['Heading 2'].font.color.rgb),'000000')
        self.assertEqual([doc.styles[k].font.size.pt for k in ('Title','Heading 1','Heading 2','Normal')],
                         [20,16,13,11])
        flow['equipment']=[['D01','锥形瓶','盛装样品','核对规格']]
        table=Document(io.BytesIO(api.word(flow))).tables[0]
        self.assertEqual([c.text for c in table.rows[1].cells],flow['equipment'][0])

    def test_equipment_functions_are_distinct(self):
        flow=self.create('用滤纸过滤，弃去初滤液，用移液管移取滤液至容量瓶中，定容。')
        table=Document(io.BytesIO(api.word(flow))).tables[0]
        purposes={r.cells[1].text:r.cells[2].text for r in table.rows[1:]}
        for name,verb in [('滤纸','过滤'),('移液管','移取'),('容量瓶','稀释')]:
            self.assertIn(verb,purposes[name])
            self.assertNotRegex(purposes[name],r'P\d+')
        self.assertEqual(equipment_function('扫码器',[dict(tools='',instructions=[dict(text='使用扫码器读取标签。')])]),'读取标签')

    def test_numbered_equipment_and_actions(self):
        flow=self.create(
            '1．称量瓶清洗与恒重\n将称量瓶及瓶盖清洗干净，充分漂洗、沥干并编号。将称量瓶放入105℃烘箱，首次烘干 6 h。\n'
            '取出后盖好瓶盖，放入干燥器冷却 30 min，称量。\n'
            '2．抽提\n将滤纸筒放入索氏抽提器的抽提室。将抽提瓶和冷凝管连接、固定。\n'
            '先开启冷凝水，确认冷却水流通正常，再开启加热装置。装置不得密闭加热。\n'
            '注意：首次虹吸不计入抽提循环次数。\n停止加热。')
        tools={row[1]:row[2] for row in flow['equipment']}
        self.assertTrue({'称量瓶','瓶盖','烘箱','干燥器','滤纸筒','索氏抽提器','抽提瓶','冷凝管','天平（推定）'}<=tools.keys())
        self.assertNotIn('滤纸',tools)
        self.assertIn('冷却',tools['干燥器'])
        steps=flow['phases'][0]['instructions']
        self.assertEqual(steps[0]['text'],'将称量瓶及瓶盖清洗干净。')
        self.assertEqual(steps[-1]['text'],'称量。')
        self.assertNotEqual(steps[0]['source'],steps[-1]['source'])
        self.assertIn('6 h',[q for step in steps for q in step['quantities']])
        verbs=[a['verb'] for a in flow['actions'] if a['phase']=='P02']
        self.assertEqual(verbs,['放入','连接','固定','开启冷凝水','确认','开启加热装置','停止加热'])
        doc=Document(io.BytesIO(api.word(flow)))
        lines=[p.text for p in doc.paragraphs]
        self.assertIn('注意：装置不得密闭加热。',lines)
        self.assertLess(lines.index('注意：首次虹吸不计入抽提循环次数。'),lines.index('6. 停止加热。'))
        self.assertFalse(flow['execution_allowed'])

    def test_split_keeps_guards_and_parentheses(self):
        flow=self.create('P01 试验\n操作：若温度异常，停止加热，检查装置。加入液体（缓慢加入，避免溅出），静置。')
        self.assertEqual([s['text'] for s in flow['phases'][0]['instructions']],
                         ['若温度异常，停止加热，检查装置。','加入液体（缓慢加入，避免溅出）。','静置。'])

    def test_order(self):
        flow = self.create('P01 准备\n核对通风。\n前序步骤：起始步骤。\nP03 测量\n前序步骤：P01。\n测量样品。\nP04 加热\n前序步骤：P01；总体展示顺序接P03。\n水浴加热。')
        self.assertFalse(api.draft(flow['name'],'V001',['P01','P04','P03'])['ordering'])
        self.assertTrue(api.draft(flow['name'],'V001',['P04','P01','P03'])['ordering'])
        with self.assertRaises(HTTPException):
            api.draft(flow['name'],'V001',['P01'])

    def test_approval(self):
        flow = self.create('确认无泄漏。')
        req = api.Approval(action='A1',device='generic',title='测试图像观察',inputs='图像',outcome='观察结果',approve=False)
        with self.assertRaises(HTTPException):
            api.approve(flow['name'],'V001',req)
        req.approve=True
        oid=api.approve(flow['name'],'V001',req)['id']
        self.assertIn(oid,api.inventory())
        review=api.draft(flow['name'],'V001',['P01'])
        self.assertEqual(review['capability']['verdict'],'pass')
        self.assertEqual(review['mapping']['calls'][0]['operation_id'],oid)
        self.assertEqual(api.current(flow['name'],'V001'),flow)
        self.assertFalse(review['execution_allowed'])
        with self.assertRaises(HTTPException):
            api.approve(flow['name'],'V001',req)

    def match(self,text):
        flow=self.create(text)
        return api.draft(flow['name'],flow['version'],[p['id'] for p in flow['phases']])

    def test_visual_requirement_and_combination(self):
        report=self.match('水浴加热（70℃）至样品清澈透明。')
        self.assertEqual(report['capability']['verdict'],'pass')
        rows=report['mapping']['requirements']
        self.assertEqual([r['status'] for r in rows],['组合匹配','直接匹配','流程控制'])
        self.assertEqual([c['operation_id'] for c in report['mapping']['calls']],
                         ['water_bath.meta.set_temperature','water_bath.meta.start','robot.meta.inspect_sample_appearance'])
        self.assertEqual(rows[1]['feedback']['provider'],'vision')
        self.assertIsNone(rows[1]['feedback']['result'])
        self.assertEqual(rows[2]['requires_feedback'],[rows[1]['id']])
        self.assertFalse(report['execution_allowed'])
        with self.assertRaises(HTTPException):
            api.approve(report['mapping']['name'],'V001',api.Approval(action=rows[1]['id'],device='generic',
                title='再次识别',inputs='图像',outcome='结果',approve=True))

    def test_unmapped_requirements_cannot_pass(self):
        report=self.match('水浴加热至清澈。\n确认无泄漏。\n扫描运单。')
        self.assertEqual(report['capability']['verdict'],'fail')
        self.assertEqual(len(report['unconfirmed']),2)
        self.assertEqual(report['unclassified'],['P03.01'])
        self.assertEqual(report['capability']['missing_operations'][0]['name'],'无泄漏')
        self.assertEqual(report['mapping']['calls'][1]['operation_id'],'robot.meta.inspect_sample_appearance')

    def test_confirm_existing_and_recheck(self):
        report=self.match('水浴加热至清澈且无明显沉淀。')
        self.assertEqual(report['capability']['verdict'],'unknown')
        name=report['mapping']['name']
        req=api.Reuse(action=report['unconfirmed'][0],operation_id='water_bath.meta.stop',approve=True)
        with self.assertRaises(HTTPException):
            api.reuse(name,'V001',req)
        req.operation_id='robot.meta.inspect_sample_appearance'
        req.approve=False
        with self.assertRaises(HTTPException):
            api.reuse(name,'V001',req)
        req.approve=True
        api.reuse(name,'V001',req)
        review=api.draft(name,'V001',['P01'])
        self.assertEqual(review['capability']['verdict'],'pass')
        self.assertEqual(len(set(c['id'] for c in review['mapping']['calls'])),3)
        self.assertEqual(self.match('水浴加热至清澈且无明显沉淀。')['capability']['verdict'],'unknown')

    def test_directions_negation_and_temperature(self):
        report=self.match('水浴加热。\n停止水浴加热。\n禁止加热。\n冷却至室温。')
        self.assertEqual([a['operation_id'] for a in report['mapping']['calls']],
                         ['water_bath.meta.start','water_bath.meta.stop','robot.meta.check_temperature'])
        self.assertEqual(report['mapping']['requirements'][0]['candidates'],['water_bath.meta.start'])

    def test_unavailable_visual_ability(self):
        flow=self.create('观察至清澈。')
        with patch('backend.workflow_docs.matching.active_operations',return_value={}):
            report=api.draft(flow['name'],'V001',['P01'])
        self.assertEqual(report['capability']['verdict'],'fail')
        self.assertFalse(report['mapping']['calls'])

    def test_observations_keep_independent_feedback(self):
        report=self.match('观察至清澈透明，再搅拌均匀。\n确认加样已结束、天平读数稳定。')
        rows=report['mapping']['requirements']
        visual=[r for r in rows if r['kind']=='视觉观察']
        self.assertEqual([r['feedback']['criterion'] for r in visual],
                         ['样品是否清澈透明','样品外观是否均匀','是否已停止加样'])
        self.assertTrue(all(r['operation_ids']==['robot.meta.inspect_sample_appearance']
                            and r['feedback']['result'] is None for r in visual))
        self.assertEqual(rows[1]['requires_feedback'],[visual[0]['id']])
        self.assertEqual(rows[-2]['operation_ids'],['robot.meta.read_balance_mass'])
        self.assertEqual(rows[-2]['feedback']['provider'],'external')
        self.assertEqual([r['verb'] for r in rows if r['id'] in report['unconfirmed']],['搅拌均匀'])
        equipped=self.match('P04 取样\n设备与器具：磁力搅拌器。\n操作：观察至清澈透明，再搅拌均匀。')
        self.assertFalse(equipped['unconfirmed'])

    def test_bath_clause_has_one_requirement_per_action(self):
        text='按确认方法设置容器封闭状态，在40 ℃水浴条件下搅拌20 min。'
        flow=self.create('P06 提取\n设备与器具：磁力搅拌器、水浴装置。\n操作：'+text)
        step=flow['phases'][0]['instructions'][0]
        self.assertEqual(step['text'],text)
        self.assertEqual(len(step['actions']),3)
        report=api.draft(flow['name'],flow['version'],['P06'])
        rows=report['mapping']['requirements']
        self.assertEqual([r['quantities'] for r in rows],[[],[],['40 ℃'],['20 min']])
        self.assertEqual(rows[1]['requires_feedback'],[rows[0]['id']])
        self.assertFalse(rows[0]['prerequisite']['confirmed'])
        self.assertEqual([c['operation_id'] for c in report['mapping']['calls']],
                         ['robot.meta.inspect_sample_appearance','water_bath.meta.set_temperature',
                          'water_bath.meta.start','magnetic_stirrer.meta.start','magnetic_stirrer.meta.stop'])
        doc=Document(io.BytesIO(api.word(flow)))
        for i,line in enumerate(step['display_lines'][1:],1):
            self.assertIn(f'{i}. '+line,[p.text for p in doc.paragraphs])
        from backend.workflow_docs.wording import reading
        alternate=reading(text.replace('40 ℃','35°C').replace('20 min','12分钟'))
        self.assertIn('35°C',alternate['水浴加热'])
        self.assertIn('12分钟',alternate['搅拌'])
        self.assertIn('原文',reading(text[:-1]+'，如有异常则停止。'))

    def test_optical_loads_are_unconfirmed_external_checks_in_both_modes(self):
        from tests.test_agent_harness import fake_model
        config=SimpleNamespace(profiles={'default':{'model':'stub'}})
        for blank in ('装入规定的处理甲醇空白，设置空白参比。','装入空白对照液，设置参比。'):
            flow=api.analyze('水质测量','V101',{'a':'P01 光度测量',
                'b':'操作：'+blank+'再按仪器方法装入样液，读取并记录吸光度A。'},[])
            with patch('backend.workflow_docs.compose.gateway_config',return_value=config), patch(
                    'backend.workflow_docs.compose.generate',side_effect=fake_model):
                offline=api.compose(flow,['P01'])
                assisted=api.compose(flow,['P01'],'default')
            self.assertEqual(offline['nodes'],assisted['nodes'])
            self.assertEqual(assisted['agents']['capability']['output']['verdict'],'pass')
            self.assertFalse(offline['execution_allowed'])
            self.assertFalse(offline['physical_ready'])
            self.assertFalse(offline['capability']['missing_operations'])
            active=[n for n in offline['nodes'] if n['kind']!='note']
            self.assertEqual([n.get('check') or n.get('operation_id') for n in active],[
                'external_blank_cuvette_loaded','uv_spectrophotometer.meta.set_blank',
                'external_sample_cuvette_loaded','uv_spectrophotometer.meta.read_absorbance'])
            for guard,call in zip(active[::2],active[1::2]):
                self.assertEqual(guard['phase_id'],call['phase_id'])
                self.assertEqual(guard['kind'],'guard')
                self.assertEqual(guard['prerequisite']['owner'],'external')
                self.assertIs(guard['prerequisite']['confirmed'],False)

    def test_non_parameter_requirements_stay_in_signed_review(self):
        from backend.workflow_docs.compose import review_context
        flow=api.analyze('材料检测','V101',{'a':'P01 准备',
            'b':'操作：核对材料和批号，明确样品标识。准备不加样品、用于检测对照的空白液。',
            'c':'P02 测量','d':'操作：装入样液，读取吸光度。'},[])
        plan=api.compose(flow,['P01','P02'])
        snapshot=plan['review_snapshot']
        prerequisites=[n['prerequisite'] for n in snapshot['nodes'] if n.get('prerequisite')]
        self.assertEqual([p['owner'] for p in prerequisites],['preparation','method','external'])
        self.assertFalse(any(p['confirmed'] for p in prerequisites))
        self.assertEqual(plan['clarifications'],[])
        self.assertFalse(plan['execution_allowed'])
        prerequisites[-1]['confirmed']=True
        with self.assertRaisesRegex(ValueError,'草案已变化'):
            review_context(snapshot)

    def test_loading_requires_an_unambiguous_matching_call(self):
        for text in ('机械臂装入样液，读取吸光度。','装入2 mL样液，读取吸光度。',
                     '装入样液，设置空白参比。','装入空白液，读取吸光度。','装入样液。',
                     '装入样液。读取吸光度。','装入样液，读取荧光强度。'):
            with self.subTest(text=text):
                mapping=self.match_text('P01 测量\n操作：'+text)
                load=next(r for r in mapping['requirements'] if r['verb']=='装入')
                self.assertNotIn('check',load)
                self.assertEqual(load['status'],'能力缺失')

    def test_measurement_note_and_blank_are_reader_facing(self):
        note='结果换算使用这个实际质量，不使用目标质量或“约0.1 g”替代。'
        flow=self.create('P01 结果\n操作：'+note+'\nP02 参比\n操作：装入规定的处理甲醇空白，设置空白参比。')
        report=api.draft(flow['name'],flow['version'],['P01','P02'])
        first=report['mapping']['requirements'][0]
        self.assertEqual((first['kind'],first['operation_ids'],first['quantities']),('流程控制',[],[]))
        self.assertIn(note,''.join(flow['blocks'].values()))
        doc=Document(io.BytesIO(api.word(flow)))
        lines=[p.text for p in doc.paragraphs]
        self.assertIn('注意要点：',lines)
        self.assertIn(first['display_text'],lines)
        self.assertNotIn('甲醇空白',doc._element.xml)
        self.assertIn('按规定处理、不含样品的甲醇对照液',doc._element.xml)

    def test_visual_calls_reuse_one_operation_with_distinct_criteria(self):
        report=self.match('观察至清澈透明，再搅拌均匀。\n确认加样已结束、天平读数稳定。\n确认封闭部件是否就位。')
        calls=[c for c in report['mapping']['calls'] if c['operation_id']=='robot.meta.inspect_sample_appearance']
        self.assertEqual(len({c['id'] for c in calls}),4)
        self.assertEqual([c['arguments']['inspection_item'] for c in calls],
                         ['样品是否清澈透明','样品外观是否均匀','是否已停止加样','容器的封闭部件是否就位'])
        self.assertFalse(report['execution_allowed'])

    def test_visual_checks_cannot_replace_closure_or_unsupported_hardware(self):
        report=self.match('加塞密封。\n确认容器是否密封。')
        self.assertIn('robot.meta.insert_tip_or_stopper',[c['operation_id'] for c in report['mapping']['calls']])
        with patch('backend.workflow_docs.matching.active_operations',return_value={}):
            report=self.match('确认加样已结束、天平读数稳定。\n确认容器是否密封。')
        self.assertFalse(report['mapping']['calls'])
        self.assertEqual(len(report['unconfirmed']),3)

    def test_phrase_direction_and_explanations(self):
        report=self.match('将样品在70 ℃水浴中预热。\n观察至清澈透明，再搅拌均匀。\n取样前停止取样阶段的搅拌和水浴。\n这里的“搅拌均匀”对应资料中的“均质”。')
        calls=report['mapping']['calls']
        self.assertEqual([c['operation_id'] for c in calls if c['phase_id']=='P03'],
                         ['magnetic_stirrer.meta.stop','water_bath.meta.stop'])
        self.assertFalse(any(c['phase_id']=='P04' for c in calls))
        self.assertEqual(calls[2]['operation_id'],'robot.meta.inspect_sample_appearance')

    def test_decision_stays_within_scoped_candidates(self):
        from backend.workflow_docs.matching import match_document
        flow=self.create('放入试管。')
        with patch('backend.workflow_docs.skills.gateway_config',return_value=SimpleNamespace(profiles={'p':{}})), \
             patch('backend.workflow_docs.skills.generate') as call:
            call.return_value=('{"A1":"water_bath.meta.start"}',{})
            with self.assertRaises(ValueError):
                match_document(flow,'p')
            call.return_value=('{"A1":"robot.meta.transfer_object"}',{})
            mapping=match_document(flow,'p')
            self.assertEqual(mapping['requirements'][0]['decision'],'model')
            self.assertFalse(mapping['execution_allowed'])

    def test_lid_position_is_one_operation_and_keeps_transfer(self):
        calls=self.match('将瓶盖打开或错开放置，与称量瓶一同放入105℃烘箱。')['mapping']['calls']
        self.assertEqual([c['operation_id'] for c in calls],['robot.meta.place_vessel_lid','robot.meta.transfer_object'])
        self.assertEqual(calls[0]['arguments'],{'placement_state':'open_offset'})
        calls=self.match('将样品瓶瓶盖打开或错开放置。')['mapping']['calls']
        self.assertNotIn('robot.meta.place_vessel_lid',[c['operation_id'] for c in calls])

    def test_solid_placement_requires_identified_object_and_destination(self):
        for text,expected in [('将混匀皮样放入已恒重的称量瓶。','robot.meta.transfer_solid_piece'),
                             ('将试片放入洁净的烧杯。','robot.meta.transfer_object'),
                             ('将粉末放入烧杯。',None)]:
            flow=self.create(text)
            flow['name']='通用样品处理'
            ids=[c['operation_id'] for c in api.match_document(flow)['calls']]
            self.assertEqual(ids,[expected] if expected else [])

    def test_drying_cycle_requires_same_source_vessel_and_temperature(self):
        flow=self.create('P01 准备器具\n操作：将烧杯放入85℃烘箱。\n'
                         'P02 样品干燥\n操作：将试片放入烧杯。在85℃条件下首次干燥2 h。随后每次复烘1 h。')
        def oven_calls():
            return [c['operation_id'] for c in api.match_document(flow)['calls']
                    if c['phase_id']=='P02' and c['operation_id'].startswith('drying_oven.')]
        self.assertEqual(oven_calls(),['drying_oven.meta.set_temperature']+
                         ['drying_oven.meta.start','drying_oven.meta.stop']*2)
        first=flow['phases'][0]['instructions'][0]
        original=first['text']
        for replacement in ('将烧杯放入95℃烘箱。','将坩埚放入85℃烘箱。'):
            first['text']=replacement
            self.assertEqual(oven_calls(),[])
        first.update(text=original,source='S2-段1')
        self.assertEqual(oven_calls(),[])

    def test_archived_model_choice_does_not_bind_current_catalog(self):
        flow=self.create('放入试管。')
        before=api.match_document(flow)
        flow['actions'][0]['selected']='robot.meta.transfer_object'
        self.assertFalse(before['calls'])
        self.assertEqual(before['requirements'],api.match_document(flow)['requirements'])

    def test_six_visual_checks_share_one_interface(self):
        mapping=self.match('确认冷却水流通正常、无泄漏。\n确认装置没有泄漏、堵塞、滤纸筒漂浮或异常暴沸。\n观察瓶内液量。')['mapping']
        calls=[c for c in mapping['calls'] if c['operation_id']=='robot.meta.inspect_sample_appearance']
        self.assertEqual([c['arguments']['inspection_item'] for c in calls],[
            '冷却水管路是否可见泄漏','装置是否可见泄漏','是否可见堵塞迹象',
            '滤纸筒是否漂浮','是否出现异常暴沸','瓶内液量及液面变化'])
        self.assertFalse(mapping['execution_allowed'])

    def test_document_numbering_and_drain(self):
        mapping=self.match('将试管漂洗、沥干并编号。\n核对编号。')['mapping']
        ids=[c['operation_id'] for c in mapping['calls']]
        self.assertEqual(ids[-3:],['robot.meta.drain_vessel','robot.meta.assign_identifier','robot.meta.verify_identifier'])

    def test_approval_withdrawal_and_version_scope(self):
        flow=self.create('确认无泄漏。')
        check=api.draft(flow['name'],'V001',['P01'])
        req=api.Approval(action=check['unconfirmed'][0],device='generic',title='核对泄漏状态',
                         inputs='工位',outcome='状态',approve=True)
        api.approve(flow['name'],'V001',req)
        self.assertEqual(api.draft(flow['name'],'V001',['P01'])['capability']['verdict'],'pass')
        with patch('backend.workflow_docs.matching.registry.published',return_value={'meta_operations':[]}):
            self.assertNotEqual(api.draft(flow['name'],'V001',['P01'])['capability']['verdict'],'pass')
        self.assertNotEqual(self.match('确认无泄漏。')['capability']['verdict'],'pass')

    def test_choice_contract(self):
        job=dict(id='A1',context='称量样品',verb='称量',candidates=['x'])
        with patch('backend.workflow_docs.skills.gateway_config',return_value=SimpleNamespace(profiles={'p':{}})), \
             patch('backend.workflow_docs.skills.generate') as call:
            for invalid in ['{}','{"A1":"y"}','{"A1":"x","A1":null}','{"A1":"x","extra":1}']:
                call.return_value=(invalid,{})
                with self.assertRaises(ValueError):
                    decide([job],{'x':'称量'},'p')
            call.side_effect=TimeoutError()
            with self.assertRaises(ValueError):
                decide([job],{'x':'称量'},'p')
            call.side_effect=None
            call.return_value=('{"A1":"x"}',{})
            decide([job],{'x':'称量'},'p')
            self.assertEqual(job['selected'],'x')

    def test_invalid_input(self):
        for name in ['../','CON','a/b']:
            with self.assertRaises(HTTPException):
                api.folder(name)
        with self.assertRaises(HTTPException):
            self.create('无具体操作')

    def test_legacy_embedded_zip(self):
        with patch('backend.workflow_docs.files.legacy_body',return_value='水浴加热。用滤纸过滤。\r\x01'), \
             patch('backend.workflow_docs.files.zipfile.is_zipfile',return_value=True):
            from backend.workflow_docs.files import read_blocks
            lines=list(read_blocks('test.doc',b'\xd0\xcf\x11\xe0'))
            self.assertIn('核对',lines[-1][1])
            self.assertEqual(len(self.create(lines[0][1])['phases']),2)

    def test_search(self):
        row={'url':'https://doi.org/10.1000/demo','title':'公开测试','provider':'Crossref'}
        with patch('backend.workflow_docs.research.query_index',return_value=[row]) as search, \
             patch('backend.workflow_docs.research.gateway_config',return_value=SimpleNamespace(profiles={'p':{}})), \
             patch('backend.workflow_docs.research.generate',return_value=('{"ids":["9"]}',{})):
            report=research('私有项目','内部文字','公开测试','p')
            self.assertEqual(len(report['results']),1)
            self.assertTrue(all(call.args[1]=='公开测试' for call in search.call_args_list))
            self.assertIn('失败',report['selection'])
            self.assertFalse(report['approved'])
            search.side_effect=TimeoutError()
            self.assertFalse(research('测试','','','')['results'])

    def test_unfamiliar_steps_and_conditions(self):
        flow=api.create('入库验收',[UploadFile(io.BytesIO(
            '接收送货清单。\n核对库存。\n打印签收单。'.encode()), filename='作业流程.txt')],'',False,'')
        self.assertEqual([p['title'] for p in flow['phases']],['接收送货清单','核对库存','打印签收单'])
        self.assertFalse(flow['questions'])
        self.assertFalse(any('huajiao' in k for k in flow['rules']))
        doc=Document(api.output(flow['name'],flow['version'])/'workflow.docx')
        self.assertNotIn('待核对',''.join(p.text for p in doc.paragraphs))
        self.assertNotIn('需要确认的问题',''.join(p.text for p in doc.paragraphs))
        flow=self.create('1. 将成品送入检验台\n输入：成品\n输出：检验记录\n2. 复核\n输入：检验记录\n完成条件：复核员签字\n输出：放行单')
        self.assertEqual(flow['phases'][1]['requires'],['P01'])
        self.assertEqual(flow['phases'][1]['conditions'],['复核员签字'])

    def test_trailing_phase_ids_in_paragraphs_and_multiline_table_cells(self):
        steps = [
            ['1 接收包裹（P03）','前序步骤：无','操作：扫描运单。','完成确认：条码清晰','产出：收货单','资料依据：资料一'],
            ['2. 文件归档 (P08)','前序步骤：P03','输入：收货单','操作：存入档案柜。','产出：归档凭证']]
        results=[]
        for tabular in (False,True):
            doc=Document()
            doc.add_paragraph('2流程步骤')
            if tabular:
                table=doc.add_table(rows=1,cols=3)
                for c,text in zip(table.rows[0].cells,['备注','详细步骤','补充要求']):
                    c.text=text
                for lines in steps:
                    cells=table.add_row().cells
                    cells[0].text='不要重复扫描'
                    cells[1].text='\n'.join(lines)
                    cells[2].text='复核要求另列'
            else:
                for lines in steps:
                    for text in lines:
                        doc.add_paragraph(text)
            doc.add_paragraph('资料索引')
            doc.add_paragraph('附录：其他内容')
            stream=io.BytesIO()
            doc.save(stream)
            stream.seek(0)
            flow=api.create('文件处理',[UploadFile(stream,filename='steps.docx')],'',False,'')
            first,last=flow['phases']
            self.assertEqual([first['id'],last['id']],['P03','P08'])
            self.assertEqual([first['title'],last['title']],['接收包裹','文件归档'])
            self.assertEqual(last['requires'],['P03'])
            self.assertEqual(first['output'],'收货单')
            self.assertIn('完成确认：条码清晰',first['notes'])
            if tabular:
                self.assertIn('备注：不要重复扫描',first['notes'])
                self.assertIn('补充要求：复核要求另列',first['notes'])
            results.append([s['text'].rstrip('。') for p in flow['phases'] for s in p['instructions']])
        self.assertEqual(results,[['扫描运单','存入档案柜']]*2)

    def test_table_without_domain_dictionary(self):
        doc=Document()
        table=doc.add_table(rows=0,cols=5)
        for row in [['步骤','操作内容','输入','完成条件','输出'],
                    ['接收','扫描运单','包裹','条码清晰','收货单'],
                    ['归档','存入档案柜','收货单','签收完毕','归档凭证']]:
            for cell,value in zip(table.add_row().cells,row):
                cell.text=value
        stream=io.BytesIO()
        doc.save(stream)
        stream.seek(0)
        flow=api.create('归档',[UploadFile(stream,filename='process.docx')],'',False,'')
        self.assertEqual(flow['phases'][1]['input_links'],[dict(phase='P01',output='收货单')])
        self.assertEqual(flow['phases'][0]['instructions'][0]['text'],'扫描运单')
        self.assertFalse(flow['questions'])

    def test_decision_links_and_order(self):
        def reply(gateway,profile,messages):
            options=json.loads(messages[1]['content'])
            idx=next(i for i,text in options['P02']['outputs'] if text=='签收单')
            return json.dumps({
                'P01':dict(prior=['P02'],inputs=[],conditions=[],outputs=[],links=[['P02',idx]]),
                'P02':dict(prior=[],inputs=[],conditions=[],outputs=[idx],links=[])
            }),{}
        with patch('backend.workflow_docs.structure.gateway_config',return_value=SimpleNamespace(profiles={'p':{}})), \
             patch('backend.workflow_docs.structure.generate',side_effect=reply):
            flow=api.create('签收',[UploadFile(io.BytesIO('归档签收单。\n生成签收单。'.encode()),
                                          filename='方法.txt')],'p',False,'')
        self.assertEqual(flow['phases'][0]['title'],'生成签收单')
        self.assertEqual(flow['phases'][1]['inputs'],['签收单'])
        self.assertEqual(flow['phases'][1]['input_links'],[dict(phase='P01',output='签收单')])
        self.assertTrue(api.draft(flow['name'],'V001',['P02','P01'])['ordering'])
        self.assertFalse(flow['questions'])
        self.assertFalse(flow['execution_allowed'])

    def test_cycle_and_invalid_choice(self):
        choices={k:dict(prior=[v],inputs=[],conditions=[],outputs=[],links=[]) for k,v in [('P01','P02'),('P02','P01')]}
        def create():
            return api.create('签收',[UploadFile(io.BytesIO('归档签收单。\n生成签收单。'.encode()),
                                            filename='方法.txt')],'p',False,'')
        with patch('backend.workflow_docs.structure.gateway_config',return_value=SimpleNamespace(profiles={'p':{}})), \
             patch('backend.workflow_docs.structure.generate') as call:
            call.return_value=(json.dumps(choices),{})
            flow=create()
            self.assertEqual(len(flow['questions']),1)
            self.assertTrue(all(not p['requires'] for p in flow['phases']))
            choices['P02']['outputs']=[9999]
            call.return_value=(json.dumps(choices),{})
            call.reset_mock()
            with self.assertRaises(HTTPException) as error:
                create()
            self.assertIn('P02 的产出编号',error.exception.detail)
            self.assertEqual(call.call_count,2)

    def test_retry_only_invalid_structure(self):
        def create():
            return api.create('签收',[UploadFile(io.BytesIO('生成签收单。\n归档签收单。'.encode()),
                                             filename='方法.txt')],'p',False,'')
        choices = {k:dict(prior=[],inputs=[],conditions=[],outputs=[],links=[]) for k in ('P01','P02')}
        choices['P02'].update(prior=['P01'],links=[['P01',0]])
        bad = json.dumps(choices)
        choices['P01']['outputs']=[0]
        with patch('backend.workflow_docs.structure.gateway_config',return_value=SimpleNamespace(profiles={'p':{}})), \
             patch('backend.workflow_docs.structure.generate') as call:
            call.side_effect=[(bad,{}),(json.dumps(choices),{})]
            flow=create()
            self.assertIn('P02 引用的产出不在 P01',call.call_args.args[2][0]['content'])
            self.assertEqual([a['accepted'] for a in flow['model_checks'][0]['attempts']],[False,True])
            self.assertEqual(flow['phases'][1]['inputs'],['签收单'])
            self.assertFalse(flow['execution_allowed'])
            call.reset_mock()
            call.side_effect=TimeoutError()
            with self.assertRaises(HTTPException) as error:
                create()
            self.assertIn('模型连接失败',error.exception.detail)
            self.assertEqual(call.call_count,1)

    def test_generic_web_and_missing(self):
        rows=list(bing_results(b'<rss><channel><item><title>Manual</title><link>https://maker.example/manual.pdf</link></item></channel></rss>'))
        self.assertEqual(public_link(rows[0][1]),'https://maker.example/manual.pdf')
        self.assertIsNone(public_link('javascript:alert(1)'))
        self.assertIsNone(public_link('http://localhost/'))
        flow=self.create('夹紧工件。\n保压时间待填写。\n移交工件。')
        self.assertEqual(len(flow['questions']),1)
        self.assertIn('保压时间',flow['questions'][0][1])
        doc=Document(api.output(flow['name'],flow['version'])/'workflow.docx')
        self.assertTrue(doc.paragraphs[-1].text.endswith('需要确认的问题'))

