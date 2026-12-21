"""Reader-facing wording only. Source clauses and C2 identifiers stay intact."""
import re


BATH = re.compile(
    r'(?:按(?:已)?确认(?:的)?方法)?设置容器封闭状态[，,]\s*在\s*'
    r'(\d+(?:\.\d+)?\s*(?:℃|°C))\s*水浴条件下搅拌\s*'
    r'(\d+(?:\.\d+)?\s*(?:min|分钟|秒|小时|h))[。；;]?')
MASS = re.compile(r'结果换算使用(?:这个|本次)?实际质量[，,]不使用目标质量或(.+?)替代[。；;]?')


def plain(text):
    text = re.sub(r'(?:规定的处理|处理后的|处理)甲醇空白(?:对照)?(?:液)?',
                  '按规定处理、不含样品的甲醇对照液', text)
    return (re.sub(r'甲醇空白(?:对照)?(?:液)?', '不加样品的甲醇对照液', text)
            .replace('甲醇对照液，设置空白参比', '甲醇对照液，用这份对照液设置仪器参比')
            .replace('设置空白参比', '用不含样品的对照液设置仪器参比')
            .replace('设置仪器及空白参比', '设置仪器，并用不含样品的对照液设置参比')
            .replace('建立标准曲线，', '建立浓度与吸光度的对应关系（标准曲线），')
            .replace('空白是否需要与样品相同的处理', '不加样品的对照液是否需要与样品做相同处理'))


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


def operation_summary(row):
    """Describe this occurrence only, using offsets in the unmodified source."""
    text, verb = row['context'], row['verb']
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
    if verb in ('检测', '进行检测'):
        instrument = re.fullmatch(r'(?:使用|用|采用)([^对]+?)(?:进行)?检测', clause)
        if instrument or clause in ('进行检测','检测'):
            target = ''
            if re.search(r'(?:制备|配制)不同浓度的标准液[，,](?:用[^，,]+做空白对照[，,])?\s*$', before):
                target = '不同浓度的对照液'
            elif re.search(r'(?:取|加入|移取)[^，,]*样品[，,]\s*$', before):
                target = '样品'
            if not instrument:
                return '检测' + target + ('（仪器未注明）' if target else '（仪器和检测对象未注明）')
            if target and 'uv_spectrophotometer.meta.read_absorbance' in row.get('operation_ids',[]):
                return '用' + instrument[1] + '测量' + target + '的吸光度'
            return '用' + instrument[1] + '检测' + (target or '（检测对象未注明）')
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
