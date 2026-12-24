"""Source-backed method conditions, independent of experiment and device configuration."""
import re


TIMED = re.compile(r'(搅拌|振荡|摇匀|烘干|复烘|干燥|静置|冷却|保温|加热)\s*(?:持续)?\s*'
                   r'(\d+(?:\.\d+)?)\s*(分钟|小时|秒|min|h|s)(?![a-zA-Z]|左右|以内|以上|以下)',re.I)
CYCLES = re.compile(r'(至少|不少于|≥)?\s*(\d+)\s*次(?:完整)?(?:[\u4e00-\u9fff—-]{0,12}循环|回流|虹吸)')
DISCARD = re.compile(r'(?:弃去|丢弃|舍弃)(?:最先流出的?)?(?:\s*[\d.]+\s*mL)?(?:初|首段)?滤液',re.I)


def conditions(text):
    for m in TIMED.finditer(text):
        prefix=re.split('[，,；;。]',text[:m.start()])[-1]
        if re.search('不(?:得|要|需)|禁止|无需|超时|停止|若|如果|至少|不超过|预计|例如|约$',prefix):
            continue
        verb,value,unit=m.groups()
        yield m.start(),dict(type='duration',verb=verb,value=value,unit=unit,
                             text=f'{verb}满{value}{unit}后结束本次{verb}')
    for m in CYCLES.finditer(text):
        if re.search('不得|不超过|禁止|不计入|无需|至多|最多|约|[0-9][-～至]',text[:m.start()]):
            continue
        scope=re.search('各(?:工位|通道|样品|试管)',text)
        prefix=scope[0]+'分别' if scope else ''
        yield m.start(),dict(type='cycles',value=int(m[2]),operator='>=' if m[1] else '=',
                             scope=scope[0] if scope else '',field='completed_cycles',
                             text=prefix+'完成'+m[0].strip()+'后再继续')
    for m in DISCARD.finditer(text):
        if not re.search('不得|禁止|无需|不要',text[:m.start()]):
            yield m.start(),dict(type='destination',role='waste',text='将弃去的滤液收集至废液容器')
