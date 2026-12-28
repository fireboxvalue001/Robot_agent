import hashlib
import json
import os
import re
import uuid
from typing import Annotated
from contextlib import closing
from pathlib import Path

from fastapi import Response, Header, APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from jsonschema import Draft202012Validator

from .. import manual_import as registry
from ..llm_config import ConfigurationError
from ..agent_harness.document_review import check_document
from ..agent_harness.models import gateway_config
from ..agent_harness.knowledge import digest
from .files import read_blocks, word
from .skills import ROOT, analyze, inventory, review
from .research import provider_name
from .matching import KB, MATCH_VERSION, bind, match_document
from .compose import compose
from .scenario_reference import input_method, resolve_name, scenario_plan
from .wording import operation_summary
from .web_run import WebRun, revision

router = APIRouter(prefix='/api/workflow-documents', dependencies=[Depends(registry.admin)])
PARSING_VERSION = hashlib.sha256(b''.join(
    Path(__file__).with_name(file).read_bytes() for file in
    ('semantics.py','files.py','skills.py','structure.py','layout.py','wording.py','research.py')
) + (ROOT/'knowledge/workflow_reference/document_skills.json').read_bytes()).hexdigest()


def folder(name):
    if (not re.fullmatch(r'[\w一-龥（）() -]{1,64}',name) or name!=name.strip()
            or re.fullmatch(r'CON|PRN|AUX|NUL|COM\d|LPT\d',name,re.I)):
        raise HTTPException(422,'实验名称请使用中文、字母、数字、括号或短横线')
    base = Path(os.getenv('WORKFLOW_DOCUMENTS_DIR') or registry.db_path().parent/'workflow_documents').resolve()
    target = base/name
    if target.resolve().parent != base:
        raise HTTPException(422,'目录不可用')
    return target


def output(name, version):
    if not re.fullmatch(r'V\d{3,10}', version):
        raise HTTPException(422,'版本无效')
    return folder(name)/'智能体输出'/version


def current(name, version):
    path = output(name,version)/'workflow.json'
    if not path.is_file():
        raise HTTPException(404,'找不到该版本')
    return json.loads(path.read_bytes())


@router.get('/options')
def options():
    try:
        profiles = list(gateway_config().profiles)
    except Exception:
        profiles = []
    return dict(profiles=profiles,search_provider=provider_name(),devices={d['id']:d['name'] for d in registry.devices()['devices']})


@router.get('/versions')
def versions(name:str):
    return sorted((f.parent.name for f in (folder(name)/'智能体输出').glob('V*/workflow.json')),
                  key=lambda v:int(v[1:]),reverse=True)


@router.get('/removed')
def removed_versions(name:str):
    root=folder(name)/'已移除'
    return sorted((p.name for p in root.glob('V*') if re.fullmatch(r'V\d{3,10}',p.name)
                   and (p/'智能体输出'/'workflow.json').is_file()),reverse=True)


@router.delete('/version')
def remove_version(name:str,version:str):
    root = folder(name)
    dest = output(name,version)
    inputs = root/'用户输入'/version
    archive = root/'已移除'/version
    for path in (dest,inputs,archive):
        if path.resolve()!=path:
            raise HTTPException(422,'版本路径不可用')
    if not (dest/'workflow.json').is_file():
        raise HTTPException(404,'找不到该版本')
    try:
        archive.mkdir(parents=True)
    except FileExistsError:
        raise HTTPException(409,'该版本已移除或正在处理') from None
    try:
        dest.rename(archive/'智能体输出')
        if inputs.exists():
            inputs.rename(archive/'用户输入')
    except OSError:
        if (archive/'智能体输出').exists():
            (archive/'智能体输出').rename(dest)
        archive.rmdir()
        raise HTTPException(409,'无法移除，请关闭正在使用的文档后重试') from None
    return dict(removed=version)


class PurgeVersion(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    removed: bool
    confirmation: str


@router.delete('/version/permanent')
def purge_version(name:str,version:str,request:PurgeVersion):
    dest=output(name,version)
    root=folder(name)
    if request.confirmation!=version or name!=name.rstrip(' .') or root.name!=name:
        raise HTTPException(422,'请准确输入要永久删除的版本号')
    archive=root/'已移除'/version
    base=archive if request.removed else root
    inputs=archive/'用户输入' if request.removed else root/'用户输入'/version
    outputs=archive/'智能体输出' if request.removed else dest
    for path in (base,inputs,outputs):
        if path.resolve()!=path:
            raise HTTPException(422,'版本路径不可用')
    if not (outputs/'workflow.json').is_file():
        raise HTTPException(404,'版本不存在或已移动，请刷新历史版本')
    try:
        for path,pattern in ((inputs,r'\d+-.+'),(outputs,r'workflow\.(json|docx)')):
            for file in path.iterdir() if path.exists() else ():
                if file.resolve()!=file or not file.is_file() or not re.fullmatch(pattern,file.name):
                    raise HTTPException(409,'版本目录含其他文件或链接，已停止删除')
        if not request.removed:
            remove_version(name,version)
        # Reserve the number only. Stale links must never target new uploads.
        marker=archive.parent/('.deleted-'+version)
        if not marker.exists():
            marker.touch(exist_ok=False)
        inputs=archive/'用户输入'
        outputs=archive/'智能体输出'
        if inputs.exists():
            for file in inputs.iterdir():
                file.unlink()
            inputs.rmdir()
        (outputs/'workflow.docx').unlink(missing_ok=True)
        (outputs/'workflow.json').unlink()
        outputs.rmdir()
        archive.rmdir()
    except OSError:
        raise HTTPException(409,'删除未完成，请关闭占用文件并刷新已移除列表重试') from None
    return dict(deleted=version)


@router.post('/generate')
def import_document(response: Response, name:str=Form(), documents:list[UploadFile]=None,
                    profile:str=Form(''), online:bool=Form(False), note:str=Form('',max_length=3000),
                    keyword:Annotated[str,Form(max_length=100)]=''):
    intake = dict(kind="document", name=name, count=len(documents or []), online=online,
                  note_sha256=hashlib.sha256(note.encode()).hexdigest())
    return WebRun(intake, lambda: create(name, documents, profile, online, note, keyword),
                  prepare_only=True).run(response, profile)


def create(name:str=Form(), documents:list[UploadFile]=None, profile:str=Form(''),
           online:bool=Form(False), note:str=Form('',max_length=3000),
           keyword:Annotated[str,Form(max_length=100)]=''):
    folder(name)
    if not documents or len(documents)>8:
        raise HTTPException(422,'请选择 1 到 8 份资料')
    files = []
    for doc in documents:
        raw = doc.file.read(10485761)
        if not raw or len(raw)>10485760:
            raise HTTPException(422,'文件不能为空，且每份不得超过10 MB')
        files.append((Path(doc.filename or '').name,raw))
    original_count = len(files)
    if note.strip():
        files.append(('补充说明.txt',note.encode()))
    return _generate(name,files,original_count,profile,online,keyword)


class ReparseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    profile: str = Field(default='',max_length=100)
    online: bool = False
    keyword: str = Field(default='',max_length=100)


@router.post('/reparse')
def reparse_document(response: Response, name:str, version:str, request:ReparseRequest):
    return WebRun(dict(kind="reparse", name=name, version=version, online=request.online),
                  lambda: reparse(name, version, request), prepare_only=True).run(response, request.profile)


def reparse(name:str,version:str,request:ReparseRequest):
    old=current(name,version)
    inputs=folder(name)/'用户输入'/version
    # Reference links appended by analysis are not user uploads.
    sources=[s for s in old.get('sources',[]) if s.get('sha256')]
    if not 1 <= len(sources) <= 9 or inputs.resolve()!=inputs:
        raise HTTPException(422,'原始资料记录不完整，请重新上传。')
    files=[]
    for i,src in enumerate(sources,1):
        path=inputs/_stored_name(i,src['name'])
        if path.resolve()!=path or not path.is_file() or not 0 < path.stat().st_size <= 10485760:
            raise HTTPException(422,f'资料{i}的原始附件不可用，请重新上传。')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=src['sha256']:
            raise HTTPException(409,f'资料{i}与归档时不一致，已停止重新解析。')
        files.append((src['name'],data))
    # Older versions recorded the note only in the source location suffix.
    has_note=files[-1][0]=='补充说明.txt' and any(
        k.startswith(f'S{len(files)}-') and k.endswith('补充说明') for k in old['blocks'])
    count=old.get('document_count',len(files)-int(has_note))
    if not 1 <= count <= 8 or len(files)-count not in (0,1):
        raise HTTPException(422,'原始附件数量不正确，请重新上传。')
    return _generate(name,files,count,request.profile,request.online,request.keyword,version)


def _stored_name(index,filename):
    return str(index)+'-'+re.sub(r'[^\w.（）() -]','_',filename)


def _require_default_model(profile):
    if profile != 'default':
        return
    try:
        gateway = gateway_config()
    except ConfigurationError:
        raise HTTPException(422, '无法读取默认模型，请检查页面顶部的统一 API 配置。') from None
    if not gateway.api_key or 'default' not in gateway.profiles:
        raise HTTPException(422, '请先在页面顶部的统一 API 配置中设置默认模型和 API Key。')


def _generate(name,files,original_count,profile,online,keyword,parent=None):
    _require_default_model(profile)
    root=folder(name)
    blocks,sources={},[]
    try:
        for i,(filename,data) in enumerate(files,1):
            sources.append(dict(name=filename,scope=f'资料{i}，用户提供',sha256=hashlib.sha256(data).hexdigest()))
            count = len(blocks)
            for loc,text in read_blocks(filename,data):
                if text.strip():
                    key = f'S{i}-{loc}' + ('补充说明' if i>original_count else '')
                    blocks[key]=text.strip()
            if len(blocks)==count:
                raise ValueError(f'资料{i}没有可读取的文字')
        if sum(map(len,blocks.values()))>60000:
            raise ValueError('资料超过6万字，请拆分')
    except Exception as exc:
        raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '不能读取资料，请检查格式或转换为 DOCX') from None

    # Reserve each revision independently; only complete pairs appear in history.
    index = max((int(v[1:]) for v in versions(name)),default=0)+1 if parent else 1
    while True:
        version = f'V{index:03d}'
        dest = output(name,version)
        try:
            if (root/'已移除'/version).exists() or (root/'已移除'/('.deleted-'+version)).exists():
                index += 1
                continue
            dest.mkdir(parents=True)
            break
        except FileExistsError:
            index += 1
    try:
        flow = analyze(name,version,blocks,sources,profile,online,keyword.strip())
        flow.update(document_count=original_count,parsing_version=PARSING_VERSION,matching_version=MATCH_VERSION)
        if parent:
            flow['reparsed_from']=parent
            check=_review(flow,[p['id'] for p in flow['phases']],'')
        result = word(flow)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None
    inputs = root/'用户输入'/version
    inputs.mkdir(parents=True)
    for i,(filename,data) in enumerate(files,1):
        (inputs/_stored_name(i,filename)).write_bytes(data)
    (dest/'workflow.docx').write_bytes(result)
    tmp = dest/'workflow.tmp'
    tmp.write_text(json.dumps(flow,ensure_ascii=False,indent=2),encoding='utf8')
    tmp.rename(dest/'workflow.json')
    return dict(flow=flow,check=check) if parent else flow


@router.get('/file')
def download(name:str,version:str,kind:str):
    current(name,version)
    if kind not in ('json','docx'):
        raise HTTPException(422,'未知格式')
    return FileResponse(output(name,version)/('workflow.'+kind),headers={'Cache-Control':'no-store'},
                        filename=f'{name}流程说明-{version}.{kind}')


class DocumentPlan(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    order: list[str] = Field(min_length=1, max_length=1000)
    profile: str = Field(default='', max_length=100)
    expected_digest: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    selected_phases: list[str] | None = Field(default=None, min_length=1, max_length=1000)


@router.post('/compose')
def apply_document(response: Response, name: str, version: str, request: DocumentPlan,
                   x_workflow_import: str | None = Header(None)):
    return WebRun(revision(name, version, request, x_workflow_import),
                  lambda: compose_document(name, version, request)).run(response, request.profile)


def compose_document(name: str, version: str, request: DocumentPlan):
    _require_default_model(request.profile)
    flow = current(name, version)
    if request.expected_digest and digest(flow) != request.expected_digest:
        raise HTTPException(409, '资料内容已变化，请重新核对并确认复用版本。')
    try:
        order = request.order
        if request.selected_phases is not None:
            if not request.expected_digest:
                raise ValueError('局部复用需要已确认的资料版本。')
            review(flow, order)  # Validate the full archived order before narrowing it.
            selected = set(request.selected_phases)
            if len(selected) != len(request.selected_phases) or not selected.issubset(order):
                raise ValueError('复用范围包含重复或未知阶段。')
            phases = [p for p in flow['phases'] if p['id'] in selected]
            missing = {k for p in phases for k in p['requires']} - selected
            if missing:
                raise ValueError('复用范围缺少必要前序：' + '、'.join(sorted(missing)))
            order = [k for k in order if k in selected]
            flow = dict(flow, phases=phases, actions=[a for a in flow['actions'] if a['phase'] in selected])
        return compose(flow, order, request.profile)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


class TextTask(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=60000)
    name: str = Field(default='文字任务', min_length=1, max_length=64)
    profile: str = Field(default='', max_length=100)


@router.post('/from-text')
def apply_text(response: Response, request: TextTask):
    intake = dict(kind="text", text_sha256=hashlib.sha256(request.text.encode()).hexdigest())
    return WebRun(intake, lambda: compose_text(request)).run(response, request.profile)


def compose_text(request: TextTask):
    name = request.name
    heading = request.text.splitlines()[0].strip('# ').removeprefix('实验名称：').strip()
    if name == '文字任务' and heading in KB.scenarios:
        name = heading
    entry = resolve_name(request.text, request.name)
    try:
        method=input_method(request.text,request.name,entry,folder('文字任务').parent)
        if method or entry:
            _require_default_model(request.profile)
            if method:
                return compose(method,[p['id'] for p in method['phases']],request.profile)
            return scenario_plan(entry, request.profile)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    files = [('输入框.txt', request.text.encode())]
    flow = _generate(name, files, 1, request.profile, False, '')
    order = [phase['id'] for phase in flow['phases']]
    try:
        return compose(flow, order, request.profile)
    except ValueError as exc:
        raise HTTPException(422, f"{flow['name']} {flow['version']} 已归档，编排失败：{exc}") from None


@router.post('/review')
def draft(name:str,version:str,order:list[str],profile:str=''):
    return _review(current(name,version),order,profile)


def _review(flow,order,profile):
    _require_default_model(profile)
    try:
        issues = review(flow, order)
        source_digest = digest(flow)
        result = check_document(flow,order,match_document(flow,profile),issues,profile)
        result['source_digest'] = source_digest
        for row in result['mapping']['requirements']:
            if row['kind'] not in ('非操作内容','流程控制','数据记录') or row.get('method_gap'):
                row['operation_summary'] = operation_summary(row)
        return result
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None


def unresolved(flow, action):
    mapping = match_document(flow)
    item = next((a for a in mapping['requirements'] if a['id']==action),None)
    if not item or item['status'] not in ('能力缺失','需要确认'):
        raise HTTPException(422,'请从尚未覆盖的操作中选择')
    if item.get('method_gap') or item.get('sequence'):
        raise HTTPException(422,'请核对方法与单步操作，不可将多步任务直接登记为一个接口')
    return item


class Reuse(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    action:str
    operation_id:str
    approve:bool


@router.post('/reuse')
def reuse(name:str,version:str,request:Reuse):
    flow = current(name,version)
    item = unresolved(flow,request.action)
    if not request.approve or request.operation_id not in item['candidates']:
        raise HTTPException(422,'须明确确认本项候选能力')
    with closing(registry.db()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if not bind(conn,flow,item,request.operation_id,'confirmed'):
            raise HTTPException(409,'该需求已处理，请刷新审查结果')
    return dict(id=request.operation_id,execution_allowed=False)


class Approval(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True,str_strip_whitespace=True)
    action:str
    device:str
    title:str=Field(min_length=2,max_length=60)
    inputs:str=Field(min_length=1,max_length=120)
    outcome:str=Field(min_length=1,max_length=120)
    approve:bool


@router.post('/approve')
def approve(name:str,version:str,request:Approval):
    flow = current(name,version)
    action = unresolved(flow,request.action)
    if action.get('resolution')!='capability_gap':
        raise HTTPException(422,'方法依据不足，不能据此新增元操作')
    if not request.approve:
        raise HTTPException(422,'请明确批准未覆盖的单步操作')
    if request.device not in options()['devices'] or re.search(r'[<>;&、，。；,\n]|然后|并|同时|之后|再将',request.title):
        raise HTTPException(422,'请选择已登记仪器并填写单步操作')
    if any(re.search(r'[<>]',s) for s in (request.inputs,request.outcome)):
        raise HTTPException(422,'请输入纯文字')
    digest = hashlib.sha256((request.device+':'+request.title).encode()).hexdigest()
    oid = 'workflow.meta.doc_'+digest[:16]
    batch = uuid.uuid4().hex
    step = dict(section=action['phase'],page=1,name=request.title)
    detail = dict(device_id=request.device,inputs=request.inputs,outcome=request.outcome,steps=[step])
    row = dict(id=oid,filename='流程文档审批',sha256=digest,page=1)
    op = registry.make_operation(row,registry.Review(name=request.title,description=request.title,approve=True),detail)
    op['source'] = dict(type='system_requirement',reference='流程文档审批 '+batch,sections=[action['phase']])
    op['extensions']['manual_import'].pop('page')
    library = json.loads((ROOT/'data/meta-operations.json').read_bytes())
    if request.title in inventory().values():
        raise HTTPException(409,'已有同名操作，请复用')
    library['meta_operations'].append(op)
    if not Draft202012Validator(json.loads((ROOT/'schemas/meta-operation-library.schema.json').read_bytes())).is_valid(library):
        raise HTTPException(422,'单步接口未通过能力库校验')
    with closing(registry.db()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM manual_candidates WHERE id=? OR name=?',(oid,request.title)).fetchone():
            raise HTTPException(409,'条目已存在')
        evidence = json.dumps([name,version,action['source'],request.action])
        conn.execute('INSERT INTO manual_candidates VALUES(?,?,?,?,?,?,?,"published",?,NULL)',
                     (oid,batch,row['filename'],digest,1,evidence,request.title,json.dumps(op)))
        conn.execute('INSERT INTO manual_task_details VALUES(?,?)',(oid,json.dumps(detail)))
        registry.create_release(conn,batch,[oid],registry.now())
        if not bind(conn,flow,action,oid,'approved'):
            raise HTTPException(409,'该需求已处理，请刷新审查结果')
    return dict(id=oid,execution_allowed=False)
