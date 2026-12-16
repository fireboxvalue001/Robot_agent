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
