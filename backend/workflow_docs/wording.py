"""Reader-facing wording only. Source clauses and C2 identifiers stay intact."""
import re


BATH = re.compile(
    r'(?:按(?:已)?确认(?:的)?方法)?设置容器封闭状态[，,]\s*在\s*'
    r'(\d+(?:\.\d+)?\s*(?:℃|°C))\s*水浴条件下搅拌\s*'
    r'(\d+(?:\.\d+)?\s*(?:min|分钟|秒|小时|h))[。；;]?')
MASS = re.compile(r'结果换算使用(?:这个|本次)?实际质量[，,]不使用目标质量或(.+?)替代[。；;]?')


def prepares_controls(text):
    return bool(re.search(r'(?:制备|配制|配备)[^，,；;。]*标准(?:溶)?液',text)
                and re.search(r'(?:做|作为?|用作|准备|配制|制备)空白对照',text))


def plain(text):
    text = re.sub(r'(?:规定的处理|处理后的|处理)甲醇空白(?:对照)?(?:液)?',
                  '按规定处理、不含样品的甲醇对照液', text)
    return (re.sub(r'甲醇空白(?:对照)?(?:液)?', '不加样品的甲醇对照液', text)
            .replace('甲醇对照液，设置空白参比', '甲醇对照液，用这份对照液设置仪器参比')
            .replace('设置空白参比', '用不含样品的对照液设置仪器参比')
            .replace('设置仪器及空白参比', '设置仪器，并用不含样品的对照液设置参比')
            .replace('建立标准曲线，', '建立浓度与吸光度的对应关系（标准曲线），')
            .replace('空白是否需要与样品相同的处理', '不加样品的对照液是否需要与样品做相同处理'))


def clarify_steps(steps, phase, previous_output):
    """Resolve local references in the preview, never in archived text or bindings."""
    drying = ''
    previous = ''
    for i, step in enumerate(steps):
        text = step['subtitle']
        following = steps[i+1]['subtitle'] if i+1 < len(steps) else ''
        text = re.sub(r'严格按照([^，。]+?)仪器说明操作仪器',r'按\1的使用说明操作',text)
        text = re.sub(r'用上述处理([^，。]{1,10})做空白对照',r'将按上述方法处理的\1作为空白对照',text)
        text = re.sub(r'加入分析纯([^，。；]+)',r'加入符合分析实验纯度要求的\1',text)
        if text.endswith('搅拌均匀后取样') and following.startswith('称取') and '样品' in following:
            text = text.removesuffix('后取样')
        vessel = re.search(r'放入(?:[\d.]+\s*mL的?)?(锥形瓶|试管|烧杯|烧瓶)中$',previous)
        if vessel and text.startswith('加入'):
            text = '向'+vessel[1]+'中'+text
        if not i and re.fullmatch('用[^，。]+过滤',text):
            liquids = [x.strip() for x in re.split('[、，,；;和与或及]',previous_output) if x.strip().endswith('液')]
            if len(liquids)==1 and liquids[0].endswith(('溶液','提取液','混合液','原液')):
                text += liquids[0] if liquids[0].startswith('已') else '上一步得到的'+liquids[0]
        text = re.sub(r'^弃去初滤液([\d.]+ mL)$',r'弃去最先流出的\1滤液',text)
        text = re.sub(r'^用([^，]+)移取([\d.]+ mL滤液)于',r'用\1移取\2，转入',text)
        if re.fullmatch('用[^，。]+定容',text) and re.search(r'[\d.]+ mL容量瓶中$',previous):
            text = text[:-2]+'将溶液补至容量瓶刻度线'
        if text.endswith('读取样品的吸光度'):
            for note in phase.get('notes',[]):
                limit = re.fullmatch(r'待测样品?的?检测吸光度控制在([\d.]+\s*[—~～至-]\s*[\d.]+)',note.strip('（()）。'))
                if limit:
                    text += '（要求范围：'+limit[1]+'）'
                    break
        if '标准曲线' in text:
            text = text.replace('线性回归得回归方程','用线性回归求出方程')
            text = re.sub('将吸光值带入标准曲线回归方程中','将样品的吸光度代入标准曲线的回归方程',text)

        washed = re.fullmatch(r'将([^，。]+)清洗干净',previous)
        if washed and text.startswith('充分漂洗'):
            text = '充分漂洗'+washed[1]+text[4:].replace('、','，',1)
        collected = re.fullmatch(r'收集([^，。]+)',previous)
        if collected and re.match('与[^，。]+混匀',text):
            text = '将'+collected[1]+text
        if text=='做好编号' and previous.endswith('平行样'):
            text = '分别给各份平行样编号'
        if text=='核对编号' and '工位' in previous:
            text = '逐个工位核对编号'
        if text=='停止加热' and '虹吸回' in previous and '抽提' in previous:
            text = '停止对抽提装置加热'
        heated = re.search(r'(抽提瓶|烧瓶|烧杯|试管)放回[^，。]*加热工位$',previous)
        if text.startswith('加热使') and heated:
            text = '加热'+heated[1]+'，'+text[2:]

        loaded = re.fullmatch(r'将([^，。]+)放入(?:已恒重的?)?(称量瓶|坩埚)',previous)
        oven = re.search(r'将([^，。]{1,20})(?:放入|置于)[^，。]*烘箱$',previous)
        paired = re.search(r'将([^，。]+?)(?:打开|错开)[^，。]*，与([^，。]+)一同放入[^，。]*烘箱$',previous)
        if loaded:
            drying = '装有'+loaded[1]+'的'+loaded[2]
            if text.startswith('适当平铺'):
                text = '将'+loaded[2]+'中的'+loaded[1]+text
        elif paired:
            drying = paired[2]+'和'+paired[1]
        elif oven:
            drying = oven[1]
        elif not re.search('干燥|烘干|复烘|冷却|取出|测量|平铺',previous):
            drying = ''
        if drying:
            text = re.sub(r'^((?:在[^，。]+条件下)?(?:首次)?(?:烘干|干燥)|随后每次复烘)(?=\s*\d)',
                          lambda m: m[1]+drying,text)
            if text.startswith('取出后'):
                text = '取出'+drying+'后，'+text[3:]
            if re.match(r'^(放入|转入|在)干燥器',text):
                text = ('让' if text.startswith('在') else '将')+drying+text
                text = text.replace('后测量'+drying+'的质量','后，测量其质量')
            text = text.replace('重复烘干、冷却和再次测量','重复烘干、冷却和测量')
        if text==phase['title'] and text.endswith('含量计算'):
            text = '计算'+text[:-2]
            for note in phase.get('notes',[]):
                if re.fullmatch(r'其中，[^。]+质量[^。]+单位均为[^。]+。?',note):
                    text = '计算所用的质量：'+note.removeprefix('其中，').rstrip('。')
                    break
        step['subtitle'] = text
        previous = text


def reading(text):
    """Split only fully understood clauses; never drop trailing conditions."""
    mass = MASS.fullmatch(text)
    if mass:
        return {'注意要点': f'计算含量时，使用本次实际称得的样品净质量，不能用目标取样量或{mass[1]}代替。'}
    bath = BATH.fullmatch(text)
    if bath:
        return {
            '前提': '先按已确认的方法封闭容器。仅凭外观不能判定气密性。',
            '设置容器封闭状态': '通过图像检查容器的封闭部件是否就位。',
            '水浴加热': f'按方法要求将水浴温度设为 {bath[1]}，启动水浴加热。',
            '搅拌': f'在规定的水浴温度下搅拌 {bath[2]}。'}
    if re.fullmatch(r'确认加样已结束[、，,]天平读数稳定[。；;]?',text):
        return {'加样已结束':'通过图像观察是否已停止加样。是否完成以加样模块的反馈为准。',
                '读数稳定':'查看天平反馈，确认读数稳定。'}
    if re.fullmatch(r'观察至清澈透明[，,]再搅拌均匀[。；;]?',text):
        return {'清澈透明':'通过图像观察样品，待样品清澈透明后再搅拌。',
                '搅拌均匀':'搅拌样品，使其混合均匀。',
                '确认混合均匀':'通过图像检查样品外观是否均匀。'}
    return {'原文': plain(text)}


def presentation(text):
    return [('前提：' if k=='前提' else '注意要点：' if k=='注意要点' else '')+line
            for k,line in reading(text).items()]


def measurement_text(clause, before, operations):
    """Resolve an omitted object only from a single preparation in this sentence."""
    match=re.fullmatch(r'(?P<then>再|随后|然后|并)?(?:(?:使用|用|采用)(?P<tool>[^，,；;。对]+?))?'
                       r'(?:进行)?(?P<action>检测|测量|测定|称量)',clause.strip(' 。；;'))
    if not match:
        return None
    tool=match['tool'] or ''
    if tool and re.search(r'样品|试样|待测液|标准液|进行|[将把]',tool):
        return None
    prefix=(match['then'] or '')+('用'+tool if tool else '')
    action=match['action']
    before=re.split('[。；;]',before)[-1].rstrip('，, ')
    before=re.sub(r'[，,]\s*(?:另)?(?:用|使用|以)[^，,]+?(?:做|作为?|用作)空白对照液?$','',before)
    target=''
    if not re.search(r'不要|无需|不得|禁止|不必|若|如果|或者|分别',before):
        prepared=re.search(r'(?:制备|配制|准备|收集|移取|取出|加入|取)([^，,]{1,36}?)$',before)
        if prepared:
            obj=prepared[1].strip()
            if (re.fullmatch(r'[^、和与及或，,；;。]*(?:标准溶?液|溶液|滤液|待测液|提取液|样品|试样|样本|试片|样片|粉末)',obj)
                    and not re.search(r'装入|放入|倒入|加入|移取|取出|配制|制备|混合|空白|洗涤',obj)):
                target=obj
    if not target:
        return prefix+action+'（'+action+'对象未注明）'
    if action!='称量' and 'uv_spectrophotometer.meta.read_absorbance' in operations:
        if re.fullmatch(r'(?:不同浓度的?|一?系列)标准溶?液',target):
            target='各浓度标准液'
        return prefix+'测量'+target+'的吸光度'
    return prefix+action+target


def operation_summary(row):
    """Describe this occurrence only, using offsets in the unmodified source."""
    text, verb = row['context'], row['verb']
    if row.get('preparation_input') or (verb=='取用' and row.get('display_verb')):
        return row['display_verb']
    if row.get('sequence'):
        return row['display_verb']
    specific = reading(text).get(verb)
    if specific:
        return specific.rstrip('。')
    if row.get('criterion'):
        return '观察' + row['criterion']
    if row['kind'] == '待识别':
        return '核对原文：' + plain(text).strip(' 。')

    pos = min(row.get('offset', 0), len(text))
    if not text.startswith(verb, pos) and verb in text:
        pos = text.rfind(verb, 0, pos + len(verb))
        if pos < 0:
            pos = text.index(verb)
    # Ignore commas inside parameter notes. Do not borrow objects across sentences.
    start = depth = 0
    for i, char in enumerate(text):
        depth = max(0, depth + int(char in '（(') - int(char in '）)'))
        if not depth and char in '，,；;。':
            if i >= pos:
                break
            start = i + 1
    else:
        i = len(text)
    clause = text[start:i].strip() or text.strip(' 。')
    before = re.split('[；;。]', text[:start])[-1]
    # The setting and the measurement may share one unpunctuated clause.
    wavelength = re.fullmatch(
        r'将(?:检测|测量)?波长(?:调整至|调至|设置为)\s*(\d+(?:\.\d+)?)\s*(nm|纳米)'
        r'\s*(?:并|后|再)?对(.+?)进行(检测|测量)(?:[（(](?:保证|确保).+?[）)])?', clause, re.I)
    if wavelength:
        value = wavelength[1] + ' nm'
        if verb in ('调整至', '调至', '设置为', '设置波长'):
            return '将检测波长设为' + value
        if verb in ('进行检测', '检测', '进行测量', '测量'):
            if 'uv_spectrophotometer.meta.read_absorbance' in row.get('operation_ids',[]) and '吸光度' not in wavelength[3]:
                return f'在{value}波长下测量{wavelength[3]}的吸光度'
            return f'在{value}波长下{wavelength[4]}{wavelength[3]}'
    if verb in ('制备', '配制'):
        material = re.search(r'取([^，,]+标准品)[，,]\s*$', before)
        if material:
            clause = '取' + material[1] + '，' + clause
        clause = clause.replace('标准液', '对照液' if '不同浓度' in clause else '已知浓度的对照液')
    if verb in ('检测','进行检测','测量','进行测量','测定','称量'):
        description=measurement_text(clause,before,row.get('operation_ids',[]))
        if description and (before or clause!=verb):
            return description
    bath = re.fullmatch(r'用(.+)搅拌([^（(]+)[（(]搅拌时保持(.+?)水浴加热[，,](.+?)加塞密封[）)]', clause)
    if bath:
        if verb == '加塞':
            return '给' + bath[4] + '加塞密封'
        if verb == '水浴加热':
            return f'搅拌时，将{bath[4]}保持在{bath[3]}水浴中'
        if verb == '搅拌':
            return f'用{bath[1]}搅拌{bath[4]}中的液体{bath[2]}'
    if verb == '搅拌' and '搅拌使其均匀' in clause and '取样前' in before:
        return '将样品搅拌均匀后取样'
    if verb == '水浴加热' and clause.startswith('取样前需'):
        clause = '取样前，将样品在' + clause[4:].replace('水浴加热','水浴中加热')
    if verb == '取合适':
        clause = re.sub(r'^取合适[（(](.+?)[）)]样品于(.+)中$', r'称取\1样品，放入\2中', clause)
    if clause == verb:
        return row.get('display_verb') or verb + '（操作对象未注明）'
    return plain(clause).replace('（分析纯）', '（符合分析实验纯度要求）')
