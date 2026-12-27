"""Source-bound roles shared by Word, the reader graph and action selection."""
import re

POINT = re.compile(
    r'^(?:资料中|参考资料|这里的|上述|当前系统|取样量以|目标值|读到数值|结果换算使用|按仪器说明及确认方法操作)'
    r'|仅(?:为|供)参考|是否需要.*按确认方法|须符合.*要求|须保持可比较条件|不能默认')



# A destination alone completes the transfer. A new reagent starts a new action.
DESTINATION = re.compile(
    r'^(?:加入|移入|转入|注入|转移至|转移到)\s*(?:一只|一个|另一只|另一)?\s*'
    r'(?:\d+(?:\.\d+)?\s*(?:[μum]?L|毫升|升)\s*的?)?'
    r'(?:容量瓶|锥形瓶|烧杯|试管|烧瓶|离心管|比色皿)(?:中|内)?(?=[，,；;。]|$)',re.I)


def destination(left,right):
    return (re.search(r'(?:移取|吸取|量取)[^，,。；;]{0,32}$',left)
            and DESTINATION.match(right))


def classify(text):
    if text.startswith(('注意：','注：')):
        return '注意'
    if (re.match(r'^[^，。；]{0,12}(?:不得|禁止|严禁|不可超过)',text)
            and not re.search(r'[，,](?:再|然后|并|随后|改为|应|加入|移取|停止|关闭|启动|打开|加热|搅拌)',text)):
        return '注意'
    if (POINT.search(text) or text.startswith(('目前实际操作：','随后进行第'))
            or re.fullmatch(r'(?:使用|采用)已确认的(?:器具|工具|方法)(?:及[^，。；]+方法)?[。；]?',text)):
        return '注意要点'
    if re.fullmatch(r'(?:同时)?(?:保留|保存)[^，。；]*信息[。；]?|将[^，。；]+关联保存[。；]?',text):
        return '记录要求'
    if re.fullmatch(r'核对[^。；]*，明确[^。；]*标识[。；]?',text):
        return '前提'
    if re.match(r'^并(?:确认|检查|核对)(?:结果|其值|读数|数值)',text):
        return '判断'
    return '操作'


def visible(text):
    return re.split(r'[，,](?=不(?:用|将|以)[^，,；。]*(?:代替|替代|作为)[^，,；。]*[。；]?$)',text,1)[0]


def projected(steps):
    """Retain source steps for audit and attach dependent checks to their owner."""
    result=[]
    for step in steps:
        text=step['text']
        role=classify(text)
        if role=='判断' and result and result[-1][0]=='操作':
            result[-1][2]=result[-1][2].rstrip('。；')+'，'+text
            result[-1][3].append(step)
        else:
            result.append([role,step,visible(text),[]])
    return result
