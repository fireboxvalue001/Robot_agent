"""Local file adapters. Never execute macros or follow document links."""
import io
import re
import struct
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.oxml import OxmlElement
from docx.table import Table
from docx.oxml.ns import qn
from .semantics import projected
from .wording import plain, presentation
from ..document_intent.service import extract_document_text


def legacy_body(data):
    """Read Word 97+ main story in logical piece order, excluding deleted text."""
    import olefile
    with olefile.OleFileIO(io.BytesIO(data)) as doc:
        w = doc.openstream('WordDocument').read()
        flags = struct.unpack_from('<H', w, 10)[0]
        if w[:2] != b'\xec\xa5' or flags & 0x8100:
            raise ValueError('加密或非标准文件')
        table = doc.openstream('1Table' if flags & 512 else '0Table').read()
    count = struct.unpack_from('<I',w,76)[0]
    start, size = struct.unpack_from('<II',w,418)
    clx = table[start:start+size]
    pos = 0
    while clx[pos] == 1:
        pos += 3 + struct.unpack_from('<H',clx,pos+1)[0]
    length = struct.unpack_from('<I',clx,pos+1)[0]
    pieces = clx[pos+5:pos+5+length]
    if (clx[pos]!=2 or length!=len(pieces) or length<16 or (length-4)%12
            or count>100000 or not count or pieces[:4]!=bytes(4)):
        raise ValueError('正文索引无效')
    n = (length-4)//12
    out = bytearray()
    for i in range(n):
        a,b = struct.unpack_from('<II',pieces,4*i)
        offset = struct.unpack_from('<I',pieces,4*(n+1)+8*i+2)[0]
        if b<a or offset & 0x80000000:
            raise ValueError('正文索引无效')
        compressed = offset & 0x40000000
        width = 1 if compressed else 2
        addr = (offset & 0x3fffffff)//(2 if compressed else 1)
        part = w[addr:addr+(min(b,count)-a)*width]
        out.extend(part.decode('cp1252').encode('utf-16le') if compressed else part)
        if b>=count:
            break
    if len(out)!=2*count:
        raise ValueError('正文不完整')
    return out.decode('utf-16le')


def read_blocks(name, data):
    suffix = Path(name).suffix.lower()
    if suffix == '.doc' and data.startswith(b'PK') and zipfile.is_zipfile(io.BytesIO(data)):
        suffix = '.docx'
    if suffix == '.doc' and data.startswith(b'\xd0\xcf\x11\xe0'):
        try:
            body = legacy_body(data)
        except Exception as exc:
            if not shutil.which('antiword'):
                raise ValueError('无法完整解析旧版 Word，请检查是否加密或另存为 .docx') from exc
        else:
            if '\x13' in body:
                raise ValueError('旧版 Word 包含复杂域，请另存为 .docx 后核对')
            for i,line in enumerate(body.replace('\x07','\n').splitlines(),1):
                yield f'段{i}', re.sub(r'[\x00-\x08\x0b-\x1f]','',line)
            if '\x01' in body or '\x08' in body:
                yield '附件','需核对：旧版 Word 有图片或嵌入对象，请对照原件核实。'
            return
    if suffix == '.doc':
        exe = shutil.which('antiword')
        if not exe:
            raise ValueError('旧版 .doc 需安装 antiword 或另存为 .docx 后上传')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'source.doc'
            src.write_bytes(data)
            data = subprocess.run([exe, '-m', 'UTF-8.txt', str(src)], check=True,
                                  timeout=25, capture_output=True).stdout
        suffix = '.txt'
    if suffix == '.docx':
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > 48000000 or len(z.infolist()) > 1200:
                raise ValueError('Word 解压后过大，请拆分资料')
        doc = Document(io.BytesIO(data))
        for i, block in enumerate(doc.iter_inner_content(), 1):
            if isinstance(block, Table):
                for j, row in enumerate(block.rows, 1):
                    yield f'表{i}行{j}', ' | '.join(c.text.strip() for c in row.cells)
            else:
                yield f'段{i}', block.text
        if doc.inline_shapes or doc.element.xpath('.//m:oMath'):
            yield '附件', '需核对：Word 中存在图片或公式，请提供文字版本。'
        return
    if suffix == '.pdf':
        from pypdf import PdfReader
        pages = PdfReader(io.BytesIO(data)).pages
        if len(pages) > 100:
            raise ValueError('PDF 超过100页')
        for i, page in enumerate(pages, 1):
            content = page.extract_text()
            if not content.strip():
                if not shutil.which('pdftoppm') or not shutil.which('tesseract'):
                    raise ValueError(f'第{i}页无文字层，请安装 Poppler 和 Tesseract 中文包或先做 OCR')
                image = subprocess.run(['pdftoppm','-singlefile','-scale-to','2000','-f',str(i),
                                        '-l',str(i),'-png','-'],input=data, capture_output=True,
                                       check=True, timeout=20).stdout
                content = subprocess.run(['tesseract','stdin','stdout','-l','chi_sim+eng'],
                                         input=image,check=True,capture_output=True,timeout=30).stdout.decode()
                if not content.strip():
                    raise ValueError(f'第{i}页未能识别文字')
                yield f'页{i}识别', f'需核对：第{i}页来自 OCR，数值及单位需对照原件。'
            for j, line in enumerate(content.splitlines(), 1):
                yield f'页{i}行{j}', line
        return
    if suffix not in ('.txt', '.md'):
        raise ValueError('不支持该文件类型')
    for i, line in enumerate(extract_document_text(data, 'source.txt').splitlines(), 1):
        yield f'行{i}', line


def equipment_function(name, phases):
    """Describe the tool's operation, not the enclosing phase."""
    lines = [op['text'] for p in phases for op in p['instructions']
             if name in op['text'] or name in p['tools']]
    context = '；'.join(lines)
    for line in lines:
        purpose = re.search(re.escape(name)+r'\s*(?:用于|用来|负责)\s*([^，。；\n]+)',line)
        if purpose:
            return purpose[1]
    uses = {
        '称量瓶': ('样品|皮样','盛放样品，供干燥和称量'),
        '瓶盖': ('盖好','取出称量瓶后盖好瓶口' if '称量瓶' in context else '盖住瓶口'),
        '烘箱': ('干燥|烘干','按规定温度和时间烘干放入的器具或样品'),
        '干燥器': ('冷却','放置烘干后取出的器具，冷却后再称量'),
        '剪刀': ('剪成|剪碎','将样品剪成规定大小的小块'),
        '滤纸筒': ('装入|装填','盛放样品，让溶剂渗透样品' if '溶剂' in context else '盛放样品'),
        '抽提瓶': ('萃取液','盛装萃取液，去除溶剂后连同萃取物一起称量' if '萃取物' in context and '称量' in context else '盛装萃取液'),
        '密闭容器': ('暂存','暂存装好样品的滤纸筒' if '滤纸筒' in context else '暂存样品'),
        '通风橱': ('加液|挥发','为溶剂操作提供通风'),
        '冷凝管': ('冷凝水','通入冷凝水，使溶剂蒸气冷凝回流' if '回流' in context else '通入冷凝水进行冷凝'),
        '加热工位': ('放置|放回','放置需要加热的装置'),
        '加热装置': ('开启|调节','加热溶剂，维持稳定沸腾' if '稳定沸腾' in context else '按要求加热'),
    }
    if name in uses and re.search(uses[name][0],context):
        return uses[name][1]
    if re.fullmatch('索[氏式](抽提|提取)器',name) and '虹吸' in context:
        return '容纳滤纸筒，让溶剂浸润样品后通过虹吸流回抽提瓶'
    if '分光光度计' in name and re.search('检测|测量|吸光度',context):
        return '测量对照液和待测样品的吸光度' if re.search('标准液|对照液',context) and '样品' in context else '测量溶液的吸光度'
    if '锥形瓶' in name and '样品' in context:
        return '盛装样品和甲醇，供搅拌提取' if '甲醇' in context and '搅拌' in context else '盛装样品'
    if '磁力搅拌器' in name and '搅拌' in context:
        return '搅拌样品与甲醇，使两者充分混合' if '甲醇' in context else '搅拌混合物，使其混合均匀'
    if '滤纸' in name and '过滤' in context:
        return '过滤提取液，截留固体颗粒' if '滤液' in context and '提取' in context else '过滤液体，截留固体颗粒'
    if '移液管' in name and '移取' in context:
        return '准确移取指定体积的滤液' if '滤液' in context else '准确移取指定体积的液体'
    if '容量瓶' in name and re.search('定容|补足|稀释',context):
        return '将滤液稀释至规定的总体积' if '滤液' in context else '将溶液定容至规定的总体积'
    operations = []
    for line in lines:
        match = re.search(r'(?:使用|采用|用)'+re.escape(name)+r'(?:进行)?([^，。；\n]+)',line)
        if match and not re.search(r'禁止|不得|不使用|不用',line):
            operations.append(match[1])
    return '；'.join(dict.fromkeys(operations)) or '原文未注明用途'


def word(flow):
    doc = Document()
    # Remove Office theme overrides so Word keeps Chinese and Latin headings black.
    for name,size,before,after in [('Normal',11,0,5),('Title',20,0,12),
                                    ('Heading 1',16,14,7),('Heading 2',13,10,5)]:
        style = doc.styles[name]
        heading = name!='Normal'
        style.font.name = 'Arial' if heading else 'Times New Roman'
        fonts = style.element.rPr.rFonts
        for key in list(fonts.attrib):
            if key.lower().endswith('theme'):
                del fonts.attrib[key]
        fonts.set(qn('w:eastAsia'), '黑体' if heading else '宋体')
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0,0,0)
        style.font.bold = heading
        fmt = style.paragraph_format
        fmt.space_before,fmt.space_after = Pt(before),Pt(after)
        fmt.line_spacing = 1.2 if heading else 1.35
        fmt.keep_with_next = heading
        fmt.widow_control = True
        for border in style.element.xpath('./w:pPr/w:pBdr'):
            border.getparent().remove(border)
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2)
    sec.top_margin = sec.bottom_margin = Cm(2)
    doc.add_heading(flow['name'] + '流程说明', 0).alignment = 1
    doc.add_paragraph('流程草案 · ' + flow['version'] + '。用于核对操作与先后关系，不能直接作为实验规程或设备指令。')

    def labeled(label,value):
        p = doc.add_paragraph()
        p.add_run(label+'：').bold = True
        p.add_run(plain(value))
        return p

    def table(headers, rows, widths):
        t = doc.add_table(rows=0, cols=len(headers))
        t.style = 'Table Grid'
        t.autofit = False
        compact = len(rows)<=8 and sum(len(v) for row in rows for v in row)<650
        for col,width in zip(t.columns,widths):
            col.width = Cm(width)
        for row in [headers, *rows]:
            tr = t.add_row()
            props = tr._tr.get_or_add_trPr()
            props.append(OxmlElement('w:cantSplit'))
            if row is headers:
                props.append(OxmlElement('w:tblHeader'))
            for i,(cell,value) in enumerate(zip(tr.cells,row)):
                cell.width = Cm(widths[i])
                cell.vertical_alignment = 1
                if row is headers:
                    shade = OxmlElement('w:shd')
                    shade.set(qn('w:fill'),'E9EEF3')
                    cell._tc.get_or_add_tcPr().append(shade)
                p = cell.paragraphs[0]
                fmt = p.paragraph_format
                fmt.space_before = fmt.space_after = Pt(4)
                fmt.line_spacing = 1.1
                fmt.keep_with_next = row is headers or (compact and row is not rows[-1])
                if i==0 and headers[0]=='编号':
                    p.alignment = 1
                run = p.add_run(plain(value or '－'))
                run.font.size = Pt(10)
                run.bold = row is headers

    doc.add_heading('1  设备、器具与物料' if flow['equipment'] else '1  实验准备', 1)
    if flow['equipment']:
        rows = [[code,name,purpose or equipment_function(name,flow['phases']),notes]
                for code,name,purpose,notes in flow['equipment']]
        if any(row[3] for row in flow['equipment']):
            table(['编号', '设备或器具', '主要用途', '使用要点'],rows,[1.45,3.55,5,7])
        else:
            table(['编号','设备或器具','主要用途'],[row[:3] for row in rows],[1.45,4.55,11])
    elif not flow['materials']:
        doc.add_paragraph('实验名称：'+flow['name'])
    for line in flow['materials']:
        doc.add_paragraph(plain(line))
    if flow.get('terms'):
        doc.add_heading('阅读提示', 2)
        for term in flow['terms']:
            doc.add_paragraph(term)
    doc.add_heading('2  流程步骤', 1)
    for p in flow['phases']:
        start = len(doc.paragraphs)
        doc.add_heading(p['id'] + '  ' + plain(p['title']), 2)
        for label, value in [('设备与器具',p['tools']),('开始前完成','、'.join(p['requires'])),
                             ('所需材料或数据','、'.join(p.get('inputs',[])))]:
            if value:
                labeled(label,value)
        points = []
        i = 0
        records=[]
        for role,op,text,checks in projected(p['instructions']):
            if role=='前提':
                labeled('前提',text)
                continue
            if role=='记录要求':
                records.append(text)
                continue
            if role=='注意':
                labeled('注意',re.sub('^(注意|注)：','',text))
                continue
            if role=='注意要点':
                points.extend(line.removeprefix('注意要点：') for line in op.get('display_lines') or presentation(text))
                continue
            if not checks and text!=op['text']:
                points.append(op['text'][len(text)+1:])
                text+='。'
            lines = (op.get('display_lines') if text==op['text'] else None) or presentation(text)
            if text.startswith(('使溶剂完成','冷凝液持续')):
                labeled('观察现象',text.removeprefix('使'))
                continue
            if text==p['title'] and text.endswith('计算'):
                labeled('操作要求','计算'+text[:-2])
                continue
            if not i:
                labeled('操作','').paragraph_format.keep_with_next = True
            for sentence in lines:
                if sentence.startswith('前提：'):
                    labeled('前提',sentence[3:]).paragraph_format.keep_with_next = True
                    continue
                i += 1
                line = doc.add_paragraph(f'{i}. ' + sentence)
                line.paragraph_format.keep_together = True
                line.paragraph_format.left_indent = Cm(0.65)
                line.paragraph_format.first_line_indent = Cm(-0.65)
        for record in records:
            labeled("记录要求",record)
        if points:
            labeled('注意要点','').paragraph_format.keep_with_next = True
            for point in points:
                doc.add_paragraph(point).paragraph_format.left_indent = Cm(0.65)
        if p.get('conditions'):
            labeled('关键条件','；'.join(p['conditions']))
        if p['output']:
            labeled('预期产出',p['output'])
        for note in p['notes']:
            if note.startswith('其中，') and '均为' in note:
                for item in note[3:].split('，'):
                    doc.add_paragraph(item)
            else:
                doc.add_paragraph(plain(note))
        group = doc.paragraphs[start:]
        if len(group)<=10 and sum(len(line.text) for line in group)<430:
            for line in group[:-1]:
                line.paragraph_format.keep_with_next = True
    for label,text,_ in flow.get('notices',[]):
        if label in ('方法说明','补充说明'):
            doc.add_paragraph(plain(text))
    doc.add_heading('3  来源依据', 1)
    for src in flow['sources']:
        doc.add_paragraph(src['name'] + '：' + src['scope'])
    formulas=[text for k,text,_ in flow.get('notices',[]) if k=='公式原文']
    if formulas:
        doc.add_paragraph('原文公式（仅供对照）：'+'；'.join(t for t in formulas if t!='计算公式'))
    warnings=[text for k,text,_ in flow.get('notices',[]) if k=='资料完整性']
    if warnings:
        doc.add_paragraph('资料说明：'+'；'.join(dict.fromkeys(warnings)))
    if flow.get('research',{}).get('results'):
        report = flow['research']
        doc.add_heading('延伸阅读（不作为实验依据）', 2)
        for item in report['results'][:3]:
            doc.add_paragraph(item['title']+' · '+item.get('domain',item['provider'])+' '+item['url'])
    if flow['questions']:
        doc.add_heading('4  需要确认的问题',1)
        table(['涉及步骤或事项','需要确认的内容','处理方式'],flow['questions'],[3.6,7.1,6.3])
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
