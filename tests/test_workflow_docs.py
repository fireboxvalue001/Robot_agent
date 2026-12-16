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
        flow = self.create('观察样品是否有颜色变化。')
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
                          'water_bath.meta.start','magnetic_stirrer.meta.start'])
        doc=Document(io.BytesIO(api.word(flow)))
        for i,line in enumerate(step['display_lines'][1:],1):
            self.assertIn(f'{i}. '+line,[p.text for p in doc.paragraphs])
        from backend.workflow_docs.wording import reading
        alternate=reading(text.replace('40 ℃','35°C').replace('20 min','12分钟'))
        self.assertIn('35°C',alternate['水浴加热'])
        self.assertIn('12分钟',alternate['搅拌'])
        self.assertIn('原文',reading(text[:-1]+'，如有异常则停止。'))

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

