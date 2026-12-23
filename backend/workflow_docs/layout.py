"""Source layout adapters. No knowledge of specific experiments or C2 operations."""
import re

NUMBERED = re.compile(r'^(?:第[一二三四五六七八九十\d]+步[ ：:、.]*|步骤\s*\d+[ ：:、.]*|[（(]\d+[）)]\s*|(?:\d+|[一二三四五六七八九十]+)[、.．)）]\s*(?!\d)|[-*•]\s+|Step\s+\d+[ :.-]+)',re.I)
FIELDS = {
    '前序步骤':'prior','依赖':'prior','前序':'prior','前置步骤':'prior',
    '输入':'inputs','输入条件':'inputs','所需材料':'inputs','投入':'inputs',
    '产出':'output','输出':'output','完成确认与产出':'output','输出结果':'output','预期结果':'output',
    '条件':'conditions','前置条件':'conditions','完成条件':'conditions','关键条件':'conditions',
    '完成确认':'confirmation','资料依据':'reference','来源依据':'reference',
    '设备与器具':'tools','设备':'tools','仪器':'tools','工具':'tools',
    '步骤名称':'title','名称':'title','阶段':'title','步骤':'title','环节':'title',
    '操作':'action','操作内容':'action','工作内容':'action','步骤说明':'action','具体操作':'action',
    '编号':'number','序号':'number','步骤编号':'number',
    'step':'title','stage':'title','action':'action','instruction':'action',
    'inputs':'inputs','input':'inputs','output':'output','outputs':'output',
    'equipment':'tools','conditions':'conditions','prerequisites':'prior','id':'number',
}
FIELD = re.compile('^('+ '|'.join(map(re.escape,FIELDS))+r')\s*[:：]\s*(.*)$',re.I)
PREFIX = re.compile(r'^(P\d+)[\s：:]+(.+)$')
SUFFIX = re.compile(r'^(?:\d+(?:[.、．]\s*|\s+))?([^：:。；\n]+?)\s*[（(]\s*(P\d+)\s*[）)]$')


def phase_heading(text):
    m = PREFIX.fullmatch(text)
    if m:
        return m.groups()
    m = SUFFIX.fullmatch(text)
    if m and not re.match(r'^(?:见|参见|引用|依赖|详见|参考|同上)',m[1]):
        return m[2],m[1].strip()
    return None


def embedded_rows(blocks):
    """A cell can contain a complete labelled phase. Keep adjacent comments out of its actions."""
    headers = {}
    for ref,text in blocks.items():
        if '表' not in ref or '行' not in ref:
            continue
        table = ref.split('行')[0]
        cells = text.split(' | ')
        for index,cell in enumerate(cells):
            lines = [s.strip() for s in cell.splitlines() if s.strip()]
            if len(lines)<2 or not (heading:=phase_heading(lines[0])):
                continue
            if not any((m:=FIELD.match(line)) and FIELDS[m[1].lower()]=='action' for line in lines[1:]):
                continue
            entry = phase(*heading,ref,False)
            for line in lines[1:]:
                field = FIELD.match(line)
                if field:
                    assign_field(entry,FIELDS[field[1].lower()],field[2],ref)
                else:
                    entry['notes'].append(line)
            header = headers.get(table)
            for i,value in enumerate(cells):
                if i!=index and value.strip():
                    label = header[i] if header and len(header)==len(cells) else f'附注列{i+1}'
                    entry['notes'].append(label+'：'+value.strip())
            yield ref,entry
            break
        else:
            if ref.endswith('行1'):
                headers[table]=cells


def phase(pid,title,ref,raw):
    return dict(id=pid,title=title,source=ref,raw=raw,tools='',requires=[],
                prior_note='前序关系待核对',output='',instructions=[],notes=[])


def assign_field(p,key,value,ref):
    if not value:
        return
    if key in ('inputs','conditions'):
        p.setdefault(key,[]).append(value)
    elif key in ('output','tools'):
        p[key]='；'.join(filter(None,[p[key],value]))
    elif key=='prior':
        p['prior_note']=value
        p['requires']=re.findall(r'P\d+',value.split('；')[0])
        if not p['requires'] and re.fullmatch(r'\d+(?:[,，、 ]+\d+)*',value):
            p['requires']=[f'P{int(n):02d}' for n in re.findall(r'\d+',value)]
    elif key=='action':
        p['instructions'].append(dict(text=value,source=ref))
    elif key in ('confirmation','reference'):
        p['notes'].append(('完成确认：' if key=='confirmation' else '资料依据：')+value)


def table_rows(blocks):
    headers={}
    for ref,line in blocks.items():
        if '|' not in line:
            continue
        table=ref.split('行')[0] if '表' in ref else ref.split('-')[0]
        cells=[v.strip() for v in line.strip('|').split('|')]
        keys=[FIELDS.get(v.lower()) for v in cells]
        if {'action','title'}.intersection(keys) and len(set(keys)-{None})>=2:
            headers[table]=keys
            yield ref,None
        elif table in headers and len(cells)==len(headers[table]):
            if all(re.fullmatch(r':?-+:?',v) for v in cells):
                yield ref,None
            else:
                yield ref,list(zip(headers[table],cells))


def make_row(fields,ref,index):
    info=dict(fields)
    num=info.get('number','')
    if re.fullmatch(r'[0-9]{1,4}',info.get('title','')):
        num=info.pop('title')
    pid = num if re.fullmatch('P[0-9]+',num) else f'P{int(num) if re.fullmatch("[0-9]{1,4}",num) else index:02d}'
    title=info.get('title') or info.get('action') or pid
    p=phase(pid,title,ref,False)
    for key,value in fields:
        if not key and value:
            p['notes'].append(value)
        assign_field(p,key,value,ref)
    if not p['instructions'] and title!=pid:
        assign_field(p,'action',title,ref)
    return p

