"""Source-bounded interpretation of document requirements, independent of experiment names."""
import re
from collections import defaultdict


UV = 'uv_spectrophotometer.meta.'
READ = UV+'read_absorbance'
BLANK = UV+'set_blank'
FIT = UV+'fit_standard_curve'
CONCENTRATION = UV+'calculate_concentration'
CONTENT = UV+'convert_sample_content'
STANDARD = re.compile(r'标准(?:溶)?液|(?:已知|不同)浓度的?对照液')
ABS = re.compile('吸光度|吸光值')
CURVE = re.compile('标准曲线|校准曲线|回归方程')
BLANK_USE = re.compile(r'(?:使用|以|用)[^，,。；;]{1,28}?(?:做|作|作为|用作)空白(?:对照|参比)')
REGRESSION = re.compile(r'吸光(?:度|值)(?:数据)?(?:代入|带入)[^，。；;]{0,16}(?:标准曲线|校准曲线|回归方程)')
REPEAT = re.compile('再次|重新|另取|第二次|重复|分别|平行|再取')
VESSEL = re.compile('称量瓶|抽提瓶|烧瓶|试管|样品瓶|烧杯|容量瓶|滤纸筒|坩埚')
STATION = re.compile('烘箱|干燥器|水浴锅|加热工位|抽提室|密闭容器|试管架|托盘')


def merge_lid_positions(rows, text, tools):
    """Open/offset describes one registered lid position, not two successive moves."""
    vessels=set(VESSEL.findall(text)) or set(VESSEL.findall(tools))
    if vessels!={'称量瓶'} or re.search('螺纹|旋盖|拧开|旋开',text):
        return
    for match in re.finditer(r'瓶盖(?:子)?(?:打开(?:或|或者))?错开(?:后)?放置',text):
        parts=[r for r in rows if r['verb'] in ('打开','放置')
               and match.start()<=r['position']<match.end()]
        if not parts or parts[-1]['verb']!='放置':
            continue
        parts[0].update(verb='错开放置瓶盖',target='robot.meta.place_vessel_lid',
                        placement_state='open_offset',display_verb='将称量瓶瓶盖错开放置',
                        origin_ids=[oid for part in parts for oid in part['origin_ids']])
        for duplicate in parts[1:]:
            rows.remove(duplicate)


def link_drying_equipment(phases, by_step):
    """Resolve equipment only; never inherit temperature, duration or completion."""
    ovens={}
    for phase in phases:
        steps=phase['instructions']
        body=' '.join(s['text'] for s in steps)
        if re.search('真空|冷冻|风干|自然干燥|水浴|红外|微波|干燥箱|不用烘箱|不使用烘箱',body):
            continue
        for i,step in enumerate(steps):
            text=step['text']
            source=step['source'].split('-',1)[0]
            vessels=set(VESSEL.findall(text))
            temps=re.findall(r'(\d+(?:\.\d+)?)\s*(?:℃|°C)',text)
            if (len(vessels)==len(temps)==1 and re.search(r'(?:放入|置于|转入)[^，。；]*烘箱',text)
                    and any(r.get('verb') in ('放入','置于','转入') for r in by_step[step['id']])
                    and not re.search('禁止|不得|无需|不放入|避免',text)):
                ovens[source,next(iter(vessels)),temps[0]]=text
            if '烘箱' in body or len(temps)!=1 or not re.search('干燥|烘干',text):
                continue
            # Require the same vessel, a matching explicit temperature AND a
            # later repeat in this drying cycle. A temperature alone is ambiguous.
            vessels=set(VESSEL.findall(' '.join(s['text'] for s in steps[:i+1]
                                                if s['source'].split('-',1)[0]==source)))
            if len(vessels)!=1:
                continue
            evidence=ovens.get((source,next(iter(vessels)),temps[0]))
            if not evidence:
                continue
            cycle=[]
            for item in steps[i:]:
                if item['source'].split('-',1)[0]!=source or (item!=step and re.search('首次|转入其他|更换',item['text'])):
                    break
                if set(VESSEL.findall(item['text']))-vessels:
                    break
                cycle.extend(r for r in by_step[item['id']] if r['verb'] in ('干燥','烘干','复烘'))
            if cycle and cycle[0]['step_id']==step['id'] and any(r['verb']=='复烘' for r in cycle[1:]):
                for row in cycle:
                    row.update(target='drying_oven.meta.start',evidence=evidence,purpose='按原文干燥或复烘')


# Only an unqualified loading instruction paired with its own optical call
# can use the external readiness checks already defined by the workflow.
OPTICAL_LOAD = re.compile(
    r'^(?:再|随后|先)?(?:按(?:仪器|规定|确认的)方法)?装入'
    r'(?P<object>[^，,。；;]+)[，,]\s*(?:再|并|然后)?'
    r'(?P<action>设置(?:空白)?参比|(?:读取|测量|测定)(?:并记录)?(?:样品|样液)?吸光度)'
    r'(?:[AＡ])?[。；;]?$')
BLANK_OBJECT = re.compile(
    r'(?!.*(?:机械|机器人|自动|手动|移液|定量|泵|注射|无需|不必|不得|禁止|样液|样品|毫升|微升))'
    r'(?:规定的|按规定)?(?:处理过的|处理)?(?:[\u4e00-\u9fff]{1,6})?空白(?:对照)?(?:溶液|液)?')
SAMPLE_OBJECT = re.compile(r'(?:待测|稀释后的)?(?:样液|样品液|样品溶液|样品|稀释液)')


def optical_readiness(rows, excluded):
    for load,call in zip(rows,rows[1:]):
        if (load['verb']!='装入' or load['step_id']!=call['step_id']
                or load['operation_ids'] or load['candidates'] or load.get('method_gap')
                or excluded.search(load['context']+' '+load['tools'])):
            continue
        pair=OPTICAL_LOAD.fullmatch(load['context'].strip())
        if not pair:
            continue
        if (call['operation_ids']==[BLANK] and pair['action'].startswith('设置')
                and BLANK_OBJECT.fullmatch(pair['object'])):
            check='external_blank_cuvette_loaded'
            text='设置参比前，确认空白对照液已装入并就绪'
        elif (call['operation_ids']==[READ] and '吸光度' in pair['action']
              and SAMPLE_OBJECT.fullmatch(pair['object'])):
            check='external_sample_cuvette_loaded'
            text='读取吸光度前，确认样液已装入并就绪'
        else:
            continue
        load.update(kind='流程控制',status='流程控制',check=check,
                    prerequisite=dict(owner='external',confirmed=False,text=text))


def supplement_optics(rows,base,negated):
    """A blank specified as a measurement condition precedes that reading."""
    text = base['context']
    pair=OPTICAL_LOAD.fullmatch(text.strip())
    if (pair and pair['action']=='设置参比' and BLANK_OBJECT.fullmatch(pair['object'])
            and not any(r.get('target')==BLANK for r in rows)):
        rows.append(dict(base,id=base['step_id']+':blank',verb='设置空白参比',kind='动作',
                         position=pair.start('action'),target=BLANK))
    measurement = re.search(r'分光光度计(检测)(?!时|波长|条件|方法)([^，。；]+)',text)
    if not measurement or negated.search(text[:measurement.start()]):
        return
    pos = measurement.start(1)
    if not any(r['verb'] in ('读取','测量','测定','检测','进行检测') for r in rows):
        rows.append(dict(base,id=base['step_id']+':optical',verb='进行检测',kind='动作',position=pos))
    if (re.search(r'(?:检测|测量|测定)时使用[^，。；]{0,20}空白(?:对照|参比)',text[pos:])
            and not any(r['verb'] in ('使用空白对照','设置空白参比') for r in rows)):
        rows.append(dict(base,id=base['step_id']+':blank',verb='使用空白对照',kind='动作',position=pos-1))


def control_detail(row):
    """Keep explicit scopes and constraints separate from equipment calls."""
    text=row['context'].strip('。； ')
    count=r'([一二三四五六七八九十百两\d]+)'
    parallel=re.fullmatch(r'(?:每[个份种]样品)?(?:各|分别)?准备'+count+r'份(独立)?平行样',text)
    stations=re.fullmatch(r'(?:依次|逐一|分别)?完成'+count+r'个(工位|通道)的?(安装|组装)',text)
    if parallel and row['verb'] in ('准备','待识别操作'):
        row.update(kind='流程控制',verb='平行样分组',control=dict(type='parallel',count=parallel[1],
                   independent=bool(parallel[2]),text=text))
    elif stations and row['verb'] in ('安装','组装','完成','待识别操作'):
        row.update(kind='流程控制',verb='分组重复',control=dict(type='repeat',count=stations[1],
                   unit=stations[2],action=stations[3],text=text))
    elif row['verb'] in ('保持','待识别操作','原文说明') and re.fullmatch(
            r'保持[^，；。]{1,30}(?:直立|竖直|水平|平放|垂直)(?:[，,]避免[^。；]+)?',text):
        row.update(kind='流程控制',verb='保持指定姿态',control=dict(type='constraint',text=text))
    elif row['verb'] in ('原文说明','非操作内容','待识别操作') and re.search('不得|严禁|禁止|不允许|不可超过',text):
        row.update(kind='流程控制',verb='操作限制',control=dict(type='constraint',text=text))
    elif row['verb'] in ('检查','核对','确认') and text.count('是否')>=2:
        items=[s for s in re.split('[、，,；]|以及',text[len(row['verb']):]) if '是否' in s]
        if len(items)>1:
            row.update(criteria=items,display_verb=row['verb']+'、'.join(items))


def level_endpoint(rows,base):
    text=base['context']
    end=re.search(r'(?:直至|加至|至|达到)((?:[^，；。]{0,12}高度(?:的)?|液位|液面)\s*约?\s*'
                  r'(?:[一二三四五六七八九十]+分之[一二三四五六七八九十]+|一半|\d+/\d+|\d+(?:\.\d+)?[%％])|半高)',text)
    if not end or not any(r['verb'] in ('加入','加液','注入','补加','灌入') for r in rows):
        return
    if re.search('不得|禁止|无需|不必|如果|若',text) or any(r.get('field')=='level_ratio' for r in rows):
        return
    # A level reader for one vessel must never stand in for an unrelated sensor.
    target='robot.meta.inspect_liquid_level' if '抽提室' in text else None
    rows.append(dict(base,id=base['step_id']+':level',kind='状态反馈',verb='判断液位',
                     display_verb='检查液面是否达到'+end[1],criterion='液面达到'+end[1],
                     field='level_ratio',target=target,position=end.start()))


def order_references(flow, rows):
    """Move only an unambiguous trailing reference specification before its reading."""
    groups=defaultdict(list)
    for r in rows:
        groups[r['phase']].append(r)
    for phase in flow['phases']:
        group=groups[phase['id']]
        reads=[r for r in group if r['operation_ids']==[READ]]
        blanks=[r for r in group if r['operation_ids']==[BLANK]]
        if len(reads)!=1 or len(blanks)!=1:
            continue
        read,blank=reads[0],blanks[0]
        steps=phase['instructions']
        if not any(a['id']==read['step_id'] and b['id']==blank['step_id'] and not b.get('requires')
                   for a,b in zip(steps,steps[1:])):
            continue
        same=[r for r in group if r['step_id']==read['step_id']]
        if len(same)>1 and not (len(same)==2 and same[0]['operation_ids']==[UV+'set_wavelength']
                and re.search(r'\d\s*nm\b',read['context'],re.I|re.ASCII)):
            continue
        if (not BLANK_USE.fullmatch(blank['context'].strip('。； ')) or
                re.search('下次|下一|另一次|测量后|检测后|随后|重新|复测|之后|完成后',blank['context']) or
                any(r is not blank and r['step_id']==blank['step_id'] for r in group) or
                rows.index(blank)!=rows.index(read)+1):
            continue
        blank['before_read']=read['id']
        read['display_verb']='读取吸光度'
        if len(same)==2:
            same[0]['display_verb']='设置检测波长'
        rows.remove(blank)
        rows.insert(rows.index(read),blank)


def handling(row, previous):
    text,verb=row['context'],row['verb']
    if verb=='记录' and re.search('加入量|抽提时间|总量|循环次数|加热设定',text):
        row.update(kind='数据记录',owner='data_management')
    elif verb=='编号' and re.search('编号与.+一致',text):
        row.update(kind='流程控制')
    elif verb=='准备' and re.search('准备.+平行样',text):
        row.update(kind='流程控制')
    elif verb=='安装' and re.fullmatch(r'依次完成.+工位的安装。?',text):
        row.update(kind='流程控制')
    elif verb=='冷却' and re.search('冷却[、和]|冷却后',text):
        row.update(kind='流程控制')
    elif verb=='暂存' and re.search('置于.+中暂存',text):
        row.update(kind='流程控制')
    elif verb=='平铺' and re.search('皮样|皮革|固体',previous):
        row.update(target='robot.meta.spread_solid_sample',evidence=previous)
    elif verb=='漂洗' and (VESSEL.search(row['tools']+text) or
                         ('清洗' in previous and VESSEL.search(previous) and re.fullmatch(r'(?:充分)?漂洗[、，。]?.*',text))):
        row.update(target='robot.meta.rinse_vessel',purpose='按原文执行漂洗，与前一次清洗分开')
    elif verb in ('放入','转入','置于','放回','放置','取出','移至','放到'):
        before=text[:row['offset']]
        after=text[row['offset']+len(verb):]
        if (verb!='取出' and re.search(r'(?:样品|试样|样本|样品瓶|试管|烧杯|烧瓶)$',before)
                and re.match(r'\s*(?:\d+(?:\.\d+)?\s*(?:℃|°C)\s*)?水浴',after)
                and not re.search('液体|溶液|粉末|倒入',before)):
            row.update(target='robot.meta.transfer_object',purpose='将指定对象转移到水浴位置')
            return
        if (verb!='取出' and re.match(r'(?:到|在)?(?:已恒重的?|洁净的?|干燥的?)?(?:称量瓶|烧杯|试管|样品瓶|坩埚)',after)
                and not re.search('溶液|粉末|液体|提取液',before)):
            if re.search(r'(?:皮样|皮块|皮革(?:样品|试样|样块|碎片)?)$',before):
                row.update(target='robot.meta.transfer_solid_piece',purpose='将皮革样品放入指定容器')
                return
            if re.search(r'(?:试片|样片|试块|样块|样品块|固体小块)$',before):
                row.update(target='robot.meta.transfer_object',purpose='将整块试样转移到指定容器')
                return
        if verb=='取出':
            identified=VESSEL.search(after) or (VESSEL.search(row['tools']) and re.search('烘干|干燥|复烘',previous))
        else:
            identified=(STATION.search(after) and (VESSEL.search(before) or
                        (not before and VESSEL.search(row['tools']) and
                         (VESSEL.search(previous) or re.search('盖好瓶盖|烘干|复烘',previous)))))
            before=re.split('[，,]',before)[-1]
        if identified and not re.search('液体|溶液|粉末|倒入|或错开',before):
            row.update(target='robot.meta.transfer_object',purpose='按文档指定的位置转移器具')
    elif verb=='取样' and re.search('再次|重新|再取',text):
        row['candidate_reason']='原文要求再次取样，请核对取样方式'


def link_references(steps, by_step):
    """An introductory ending can point to the next instruction, not another dose."""
    for first, second in zip(steps,steps[1:]):
        text, detail = first['text'], second['text']
        if (not re.search(r'均匀后取样[。；\s]*$',text) or REPEAT.search(text+detail)
                or not re.match(r'取(?:合适|适量|约|样|\d)',detail)
                or not re.search(r'\d+(?:\.\d+)?\s*g(?:左右)?[）)]?\s*(?:的)?样品',detail,re.I)):
            continue
        targets=[a for a in by_step[second['id']] if a['verb'] in ('取合适','取适量','取样')]
        if len(targets)!=1:
            continue
        for row in by_step[first['id']]:
            if row['verb']=='取样' and row['offset']==text.rfind('取样'):
                row.update(kind='非操作内容',reference_to=targets[0]['id'])


def interpret(flow, rows, excluded_optics, negated):
    by_step=defaultdict(list)
    for row in rows:
        by_step[row['step_id']].append(row)
    link_drying_equipment(flow['phases'],by_step)
    # Only authored instructions and notes count. Never use web hits or example recipes.
    curves=[r for r in rows if CURVE.search(r['context']) and ABS.search(r['context'])
            and '浓度' in r['context'] and r['verb'] in ('绘制标准曲线','建立标准曲线')]
    curve_inputs=set()
    series_reading=None
    if len(curves)==1 and not excluded_optics.search(curves[0]['context']):
        curve_phase=next(p for p in flow['phases'] if p['id']==curves[0]['phase'])
        curve_inputs.update([curve_phase['id'],*curve_phase.get('requires',[])])
        # A unique concentration series and curve in one source can supply the
        # measured quantity even when the document has no explicit phase links.
        series = [r for r in rows if r['verb']=='进行检测'
                  and r['source'].split('-',1)[0]==curves[0]['source'].split('-',1)[0]
                  and re.search(r'不同浓度的?标准(?:溶)?液',r['context'])
                  and '分光光度计' in r['context'] and not excluded_optics.search(r['context'])]
        if len(series)==1 and rows.index(series[0]) < rows.index(curves[0]):
            series_reading=series[0]
    recent=[]
    for phase in flow['phases']:
        steps=phase['instructions']
        link_references(steps,by_step)
        group=[r for step in steps for r in by_step[step['id']]]
        notes=[s for s in phase.get('notes',[]) if ABS.search(s) and not negated.search(ABS.split(s)[0])
               and not re.search('例如|参考|示例|不测|无需|不适用|不使用',s)]
        optics=phase.get('tools','')+' '+' '.join(s['text'] for s in steps)
        uv=bool(re.search('分光光度计|检测波长',optics)) and not excluded_optics.search(optics)
        readings=[r for r in group if r['verb']=='进行检测']
        preceding={}
        for step in steps:
            if recent and recent[-1]['source']!=step['source']:
                recent.clear()
            preceding[step['id']]=recent[-1]['text'] if recent else ''
            if (len(recent)==2 and re.match('转入干燥器',step['text'])
                    and re.match('烘干',recent[-1]['text']) and '烘箱' in recent[0]['text']
                    and VESSEL.search(recent[0]['text'])):
                for item in by_step[step['id']]:
                    if item['verb']=='转入':
                        item.update(target='robot.meta.transfer_object',evidence=recent[0]['text'])
            recent=(recent+[step])[-2:]
        for i,step in enumerate(steps[1:],1):
            preceding[step['id']]=steps[i-1]['text']
        for index,row in enumerate(group):
            text,verb=row['context'],row['verb']
            if row['kind'] in ('非操作内容','数据记录','流程控制'):
                continue
            handling(row,preceding[row['step_id']])
            if verb=='待识别操作' and re.fullmatch(r'取(?:用)?\s*[^\d，,。；;]{0,20}标准品[。；;]?',text) and not re.search('无需|禁止|不得|不必',text):
                row.update(kind='动作',verb='取用',display_verb='取用'+re.sub(r'^取(?:用)?\s*','',text).rstrip('。；;'),
                           target='robot.meta.take_reference_material')
            elif verb=='待识别操作' and text.startswith('取用'):
                row.update(display_verb=text.split('，')[0],method_gap='请说明是搬运整份物料，还是从中量取一部分。')
            if verb=='准备' and re.search('空白(?:液|溶液|对照)',text) and re.search('不加样品|不含样品|用于对照',text):
                row.update(display_verb='准备空白对照液',method_gap='请核对空白液的组成、处理方式和配制依据。')
            if verb=='收集' and '滤液' in text:
                collection,sep,_=text[row['offset']:].partition('移取')
                if sep and not re.search(r'\d\s*(?:mL|毫升|升)',collection,re.I):
                    row.update(display_verb='收集滤液',method_gap='请核对收集体积或收集终点，不能用后续移取量代替。')
            if verb=='装入':
                row['display_verb']=re.split('[，,；;。]',text[row['offset']:])[0]
            if verb in ('测量','测定','读取') and re.search(r'逐(?:一|份|个)(?:测量|测定|读取)[^，。；]*吸光度',text):
                row['series']=dict(type='for_each',unit='待测液',text='逐份测量，每份读数与对应的待测液关联保存')
            if verb in ('制备','配制') and re.search(r'(?:制备|配制)空白(?:对照|液)',text):
                row.update(display_verb='配制不含样品的对照液',method_gap='请明确不含样品的对照液如何配制。')
            if verb=='计算' and re.search(r'未说明.*核验通过后.*计算',text):
                row.update(display_verb='按另列的公式计算结果',method_gap='请核对公式的适用条件、变量含义和单位。')
            if verb in ('搅拌','搅拌均匀'):
                previous = preceding[row['step_id']]
                if re.search('手动搅拌|手工搅拌|玻璃棒搅拌|机械搅拌|不用磁力|不使用磁力',text):
                    row['method_gap']='指定的搅拌方式不能直接替换为磁力搅拌。'
                elif '磁力' not in text+row['tools']:
                    if re.fullmatch(r'(?:本步|下步|接下来)?(?:使用|采用|选用)磁力搅拌器[。；]?',previous):
                        row.update(target='magnetic_stirrer.meta.start',evidence=previous)
                    else:
                        row['candidate_reason']='当前步骤未说明搅拌方式，不能直接选用磁力搅拌器。'
                        if '搅拌使其均匀' in text:
                            row['display_verb']='将样品搅拌均匀' if '样品' in text else '搅拌至均匀'
            if verb=='虹吸回' and re.search('抽提室|抽提瓶',text):
                row.update(target='robot.meta.monitor_reflux',field='siphon_completed',kind='状态反馈',
                           display_verb='检查虹吸回流是否完成')
            following=group[index+1] if index+1<len(group) else None
            if (verb in ('启动','开启') and following and following['step_id']==row['step_id']
                    and following['verb'] in ('水浴加热','搅拌','加热')
                    and not text[row['offset']+len(verb):following['offset']].strip()):
                row.update(kind='非操作内容',reference_to=following['id'])
                continue
            if verb=='进行检测' and uv and not excluded_optics.search(text):
                if (len(readings)==1 and len(notes)==1 and not excluded_optics.search(notes[0])
                        and bool(STANDARD.search(notes[0]))==bool(STANDARD.search(text))):
                    row.update(measurement_limit=notes[0],evidence=notes[0])
                elif STANDARD.search(text) and (phase['id'] in curve_inputs or row is series_reading):
                    row.update(measurement_limit='吸光度',evidence=curves[0]['step_id']+'：'+curves[0]['context'])
                    if re.search(r'(?:不同浓度的?|系列)标准(?:溶)?液',text[:row['offset']]):
                        row['series']=dict(type='for_each',unit='标准液浓度点',
                                           text='按浓度逐份测量标准液的吸光度，每份读数与对应浓度配对')
            if verb in ('制备','配制') and STANDARD.search(re.split('[，,；;。：:]',text[row['offset']:])[0]):
                explicit=[]
                for detail in group[index+1:]:
                    if (detail['source']!=row['source'] or detail['verb'] in ('制备','配制','进行检测','使用空白对照','测量')
                            or detail['kind']=='流程控制'):
                        break
                    if detail['verb'] in ('移取','加入','定容','补足至','称取','补加'):
                        explicit.append(detail)
                if (len(explicit)>=2 and any(d['verb'] in ('移取','称取','加入') for d in explicit)
                        and re.search(r'(?:配制|制备)[^：:。；]*[：:]',text)):
                    row.update(kind='非操作内容',reference_to=explicit[0]['id'])
                else:
                    # A requested reagent is not a recipe. Shown as a prerequisite,
                    # never as a fabricated dispense sequence or a missing C2 action.
                    message='对照液的配制步骤不完整。请核对各份对照液的浓度、体积和配制方法，使用前核实配制记录。'
                    row.update(kind='流程控制',method_gap=message,unresolved_preparation=True,
                               preparation=dict(type='preparation',confirmed=False,
                                   text='原文缺少各份对照液的浓度、体积或具体配法，当前仅要求核对配制记录'),
                               prerequisite=dict(owner='external',confirmed=False,
                                                 text='核对已知浓度对照液的配制记录'))
            if verb=='带入标准曲线' and REGRESSION.search(text):
                explicit_calc=any(a['verb']=='计算' and a['offset']>row['offset'] for a in by_step[row['step_id']])
                if explicit_calc and '含量' in text:
                    row.update(sequence=[CONCENTRATION],display_verb='根据吸光度和回归方程计算浓度')
                elif re.search('(?:得出|得到|求出|计算|换算)[^，；。]{0,16}含量',text):
                    row.update(sequence=[CONCENTRATION,CONTENT],display_verb='根据吸光度反算浓度，再按方法换算含量')
                elif '浓度' in text:
                    row.update(sequence=[CONCENTRATION],display_verb='根据吸光度和回归方程计算浓度')
            if verb=='使用空白对照':
                if uv:
                    row.update(target=BLANK,display_verb='用空白对照液设置参比')
                    if re.search(r'(?:制备|配制)[^，,；。]*标准(?:溶)?液[，,]\s*(?:再|另)?(?:用|以|使用)[^，,；。]+?(?:做|作为?|用作)空白对照',text):
                        row['preparation']=dict(type='preparation',confirmed=False,
                            text='先备好不含样品的空白对照液。设置参比只使用这份液体，不包含配液操作')
                else:
                    row['method_gap']='原文未说明这份空白对照用于哪项检测。'


SOLVENT_PREPARATION = re.compile(
    r'(?:^|[，,；;。])\s*(?:另|再|随后|然后|并)?(?:使用|采用|用|以)\s*'
    r'(?P<amount>(?:约\s*)?\d+(?:\.\d+)?\s*mL)?\s*(?:的)?(?:分析纯)?'
    r'(?P<solvent>(?:蒸馏|去离子|超纯|纯)?水|甲醇|乙醇|二氯甲烷|溶剂|[\u4e00-\u9fff]{1,10}(?:溶液|缓冲液))'
    r'(?:[（(]分析纯[）)])?\s*(?P<verb>制备|配制|做|作为?|用作)'
    r'(?P<product>[^，,；;。：:]{0,24}?(?:标准溶?液|对照液|空白对照液?|空白液|溶液|缓冲液))(?=[，,；;。]|$)',re.I)


def preparation_actions(rows):
    """Expand documented material transfers, keeping unresolved methods separate."""
    result=[]
    for row in rows:
        text=row['context']
        pos=row.get('offset',0)
        if (row['verb'] not in ('配制','制备','使用空白对照') or row.get('reference_to')
                or re.search('禁止|不得|无需|不必|如果|除非|例如',text)):
            result.append(row)
            continue
        match=next((m for m in SOLVENT_PREPARATION.finditer(text) if m.start()<=pos<m.end()),None)
        if (not match or (match['verb'] not in ('制备','配制') and not row.get('preparation'))
                or re.match(r'[，,]\s*(?:加入|移取|取用|称取|补加|量取)',text[match.end():])):
            result.append(row)
            continue
        product=match['product']
        series=bool(re.search('系列|不同浓度|各浓度',product))
        label=('空白对照液' if '空白' in product else '标准液' if '标准' in product else product)
        solvent=match['solvent']
        base={k:row[k] for k in ('phase','step_id','context','source','tools','offset')}
        def transfer(suffix,verb,oid,description,quantity,field):
            action=dict(base,id=row['id']+suffix,kind='动作',target=oid,verb=verb,
                        display_verb=description,quantities=[quantity] if quantity else [],
                        preparation_input=dict(quantity=quantity,label=field))
            # A named reagent establishes the operation, not its recipe.
            if not quantity:
                action['prerequisite']=dict(owner='method',confirmed=False,
                                            text=field+'由已登记的配制方法提供')
            result.append(action)
        material=re.search(r'(?:^|[，,；;])\s*取(?:用)?\s*(?:(\d+(?:\.\d+)?\s*(mL|g))\s*(?:的)?)?'
                           r'([^\d，,；;。]{0,20}(?:标准品|母液|原液))\s*$',text[:match.start()],re.I)
        if material and not any(r['step_id']==row['step_id'] and r['verb'] in ('取','取用','移取','称取')
                                and material.start()<=r.get('offset',0)<match.start() for r in rows):
            name=material[3]
            if material[2] or name.endswith(('母液','原液')):
                mass=(material[2] or '').lower()=='g'
                transfer(':material','加入' if mass else '移取',
                         'gravimetric_doser.meta.dispense' if mass else 'robot.meta.transfer_liquid',
                         ('按质量加入' if mass else '移取')+name,material[1] or '',name+'用量')
            else:
                # Retain the instruction without guessing the standard's physical form.
                result.append(dict(base,id=row['id']+':material',kind='动作',verb='取用',offset=material.start(),
                                   display_verb='取用'+name,quantities=[],
                                   target='robot.meta.take_reference_material'))
        transfer(':solvent','加入','liquid_dispenser.meta.dispense',
                 '配制'+label+'：加入'+solvent,match['amount'] or '',label+'的'+solvent+'加入量'+('（单份）' if series else ''))
        if series:
            result[-1]['series']=dict(type='for_each',unit='浓度点',
                text='按各浓度点分别配制'+label+'：加入'+solvent)
        if row.get('unresolved_preparation'):
            row['preparation']['text']='使用前核实配制方法和配制记录'
        elif row['verb']=='使用空白对照':
            row.pop('preparation',None)
        else:
            row.update(kind='流程控制',verb='核对配制方法',method_gap='已安排加液，其他配制步骤仍需方法依据。')
        result.append(row)
    return result


def audit(rows, calls, flow):
    """Advisory only: never infer an extra call, measured value or termination event."""
    findings=[]
    running={}
    produced=set()
    measured=set()
    standard_read=False
    sources={r['id']:r for r in rows}
    pairs={'water_bath.meta':'水浴加热','magnetic_stirrer.meta':'磁力搅拌','drying_oven.meta':'烘箱加热'}
    def note(row,message):
        findings.append(dict(step_id=row['step_id'],requirement_id=row['id'],message=message))
    for row in rows:
        if row.get('method_gap') and row.get('prerequisite'):
            note(row,row['method_gap'])
    for call in calls:
        row=sources[call['id'].rsplit('.',1)[0]]
        oid=call['operation_id']
        if oid==BLANK and row['phase'] in measured:
            note(row,'原文先写检测、后写空白对照，请核对设置参比与读取吸光度的顺序。')
        if oid==READ:
            measured.add(row['phase'])
            standard_read |= bool(STANDARD.search(row['context']))
            if '不同浓度' in row['context'] or '系列标准' in row['context']:
                note(row,'各浓度应分别对应实测读数。原文未列明次数时，只展示一次测量操作，不代表已测完整个系列。')
        device,_,action=oid.rpartition('.')
        if device in pairs:
            if action=='start':
                running.setdefault(device,row)
            elif action=='stop':
                running.pop(device,None)
        if oid==CONTENT:
            if any(re.match(r'\s*[a-zA-Z]\s*=',s) for s in flow.get('blocks',{}).values()):
                note(row,'原文另列计算公式，请核对它与回归换算的关系。此处仅匹配能力，未选用公式。')
            if CONCENTRATION not in produced:
                note(row,'换算含量需要浓度，核对浓度数据来源。')
            if not {'balance.meta.calculate_net_mass','robot.meta.read_balance_mass'} & produced:
                note(row,'换算含量需要实际样品质量，目标取样量不能代替实测值。')
        if oid==CONCENTRATION and FIT not in produced:
            note(row,'反算浓度需要回归方程，核对方程来源。')
        if oid==FIT and not standard_read:
            note(row,'拟合曲线需要各浓度对应的实测读数，核对数据来源。')
        produced.add(oid)
    for device,row in running.items():
        note(row,'原文未明确'+pairs[device]+'的停止操作，未自动添加。')
    rank={row['id']:i for i,row in enumerate(rows)}
    return sorted(findings,key=lambda f:rank[f['requirement_id']])
