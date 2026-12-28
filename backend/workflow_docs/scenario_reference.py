"""Project registered definitions onto the same review-only document editor."""
import json
import re
import unicodedata
from collections import Counter, defaultdict

from fastapi import HTTPException

from ..agent_harness.document_order import order_evidence
from ..agent_harness.knowledge import digest
from ..planner.conditional import validate_scenario
from ..planner.scenarios import ROOT, catalog, load_config, local_json
from .compose import finish_plan
from .matching import KB, active_operations


def normalized(text):
    return re.sub(r'[ \t]+', '', unicodedata.normalize('NFKC', text)).casefold()


def matches_title(query,title):
    return re.fullmatch(
        r'(?:实验名称:|(?:请)?(?:帮我|为我)?(?:进行|执行|完成|开展|做|生成|编排)?'
        r'(?:一次|一套|一个)?(?:完整的?|全部的?)?)'+re.escape(normalized(title))+
        r'(?:实验)?(?:的?(?:完整|全部)?(?:实验)?流程)?[。.!]?',query)


def titles_for(entry):
    return {normalized(t) for t in [entry['name'],*entry.get('aliases',[])]}


def resolve_name(text, name):
    # Routing keywords also match partial tasks. Only consume entire titles here.
    if len(text)>200 or len(text.splitlines())!=1:
        return None
    query=normalized(text)
    matches=[]
    for entry in catalog():
        if not entry['enabled']:
            continue
        titles=titles_for(entry)
        if name!='文字任务' and normalized(name) not in titles:
            continue
        if any(matches_title(query,t) for t in titles):
            matches.append(entry)
    if len(matches)>1:
        raise HTTPException(422,'名称对应多个场景，请输入完整名称：'+'、'.join(e['name'] for e in matches))
    return next(iter(matches),None)


def latest_upload(directory):
    """Read active uploads only. Generated text revisions are never reference methods."""
    revisions=(directory/'智能体输出').glob('V*/workflow.json')
    candidates=[p for p in revisions if re.fullmatch(r'V\d{3,10}',p.parent.name)]
    for path in sorted(candidates,key=lambda p:int(p.parent.name[1:]),reverse=True):
        if path.resolve()!=path:
            raise ValueError('资料版本路径不可用。')
        flow=json.loads(path.read_bytes())
        sources=flow.get('sources',[])
        if not sources or sources[0].get('name')=='输入框.txt':
            continue
        if (flow.get('name')!=directory.name or flow.get('version')!=path.parent.name
                or not flow.get('phases') or flow.get('execution_allowed') is not False):
            raise ValueError('资料版本与实验名称或内容不一致，请核对文档。')
        return flow


def input_method(text,name,entry,base):
    """Resolve a complete named input without modifying uploads or their ordering."""
    if len(text)>200 or len(text.splitlines())!=1:
        return None
    if entry and entry.get('input_method'):
        # Explicit project references precede automatic discovery. Use the original
        # archive if available so both entries share the same signed review snapshot.
        reference=local_json(ROOT,entry['input_method'],'knowledge/planner_scenarios/input_methods')
        path=base/reference['name']/'智能体输出'/reference['version']/'workflow.json'
        if path.resolve().is_relative_to(base) and path.resolve()==path and path.is_file():
            flow=json.loads(path.read_bytes())
            if all(flow.get(k)==v for k,v in reference.items()):
                return flow
        return reference
    query=normalized(text)
    titles=titles_for(entry) if entry else set()
    matches=[]
    for directory in base.glob('*'):
        title=directory.name
        if title=='文字任务' or not re.fullmatch(r'[\w一-龥（）() -]{1,64}',title):
            continue
        direct=matches_title(query,title)
        if entry:
            if normalized(title) not in titles and not any(matches_title(normalized(title),t) for t in titles):
                continue
        elif not direct or (name!='文字任务' and normalized(name)!=normalized(title)):
            continue
        if directory.resolve()!=directory or not directory.is_dir():
            continue
        flow=latest_upload(directory)
        if flow:
            matches.append((0 if normalized(title)==query else 1 if direct else 2,flow))
    if not matches:
        return None
    best=min(priority for priority,_ in matches)
    choices=[flow for priority,flow in matches if priority==best]
    if len(choices)>1:
        raise ValueError('匹配到多份实验文档，请输入完整名称：'+'、'.join(f['name'] for f in choices))
    return choices[0]


ROUTES={'next':'下一步','on_pass':'通过','on_fail':'未通过','on_limit':'达到上限',
        'on_timeout':'超时','on_error':'异常'}


def linear_steps(config,operations):
    phases,nodes=[],[]
    for i,call in enumerate(config['operations'],1):
        key=f'call_{i}'
        oid=call['operation_id']
        label=operations.get(oid,{}).get('name','待核对登记操作')
        phases.append(dict(id=key,label=label))
        bindings={k:dict(parameter_ref=v) for k,v in call.get('parameter_bindings',{}).items()}
        bindings.update({k:dict(value=v) for k,v in call.get('constant_bindings',{}).items()})
        node=dict(call,id=key,kind='action',label=label,phase_id=key,input_bindings=bindings,
                  requires=list(call.get('parameter_bindings',{}).values()))
        if i<len(config['operations']):
            node['next']=f'call_{i+1}'
        nodes.append(node)
    return phases,nodes


def grouped_steps(groups,sections,nodes,fields,specs):
    """Use the registered stage descriptions when there is no matching document.

    Keep independent call IDs, bindings, guards and original step IDs for audit.
    Only the document editor's display group is shared by related calls.
    """
    members=defaultdict(list)
    for node in nodes:
        members[node['step_id'].split('.')[0]].append(node)

    def value(match):
        spec=specs[match[1]]
        if spec.get('document_quote') and spec.get('source_policy')!='external_module' and 'default' in spec:
            return str(spec['default'])
        return '（'+spec['label']+'）'

    phases=[]
    for group in groups:
        section=sections[group['id']]
        pid=section['id']
        batch=members[pid]
        title=re.sub(r'^\d+\.\s*','',section['title'])
        diagram=group.get('diagram',{})
        summary=re.sub(r'\{\{(\w+)\}\}',value,diagram.get('subtitle',''))
        calls=[n for n in batch if n['kind'] in ('action','gap')]
        if not summary:
            # Include the actual experimental actions; keep individual positioning
            # and gripper motions on their own draggable operation cards.
            labels=[n['label'] for n in batch if n['kind'] not in ('start','end')
                    and n.get('operation_id','').split('.')[-1] not in
                    ('envelop_grasp','move_grasped_object','release_object','read_status')]
            summary='；'.join(labels or [n['label'] for n in calls]) or batch[-1]['label']
        if diagram.get('repeat_lines'):
            summary+=' '+'、'.join(diagram['repeat_lines'])+'，达到上限后停止复核。'
        if any(n.get('condition')=='read_results' for n in batch):
            summary='需要读取结果时：'+summary
        if any(n.get('on_fail') and n['kind']=='guard' for n in batch):
            targets={n['on_fail'] for n in batch if n.get('on_fail') and n['kind']=='guard'}
            summary+='；未通过时转至'+'、'.join(n['label'] for n in nodes if n['id'] in targets)
        representative=(calls or batch)[0]['step_id']
        phases.append(dict(id=representative,document_step_id=representative,source_phase=pid,
                           source_title=title,label=title,subtitle=summary,requires=[]))
        for node in batch:
            node['phase_id']=representative
            if node['kind'] not in ('action','gap') and node.get('on_fail'):
                node['control']=dict(type='branch',text=node['context'])
        for field in fields.values():
            if field['step_id'].startswith(pid+'.'):
                field['phase_id']=representative
    return phases


def scenario_plan(entry,profile):
    config=load_config(entry['id'])
    operations=active_operations()
    if entry['engine']=='conditional':
        validate_scenario(config)
        groups,steps=config['phases'],config['nodes']
    else:
        groups,steps=linear_steps(config,operations)
    by_id={n['id']:n for n in steps}
    counts=Counter()
    sections={}
    branch=0
    numbered=any(p.get('document_step_id') for p in groups)
    for i,group in enumerate(groups,1):
        pid=group.get('document_step_id',f'P{i:02}')
        if numbered and not group.get('document_step_id'):
            branch+=1
            pid=f'B{branch:02}'
        title=group['label'].removeprefix(pid+' ')
        sections[group['id']]=dict(id=pid,title=title,requires=[])
    ids={}
    for n in steps:
        key=n['phase_id']
        counts[key]+=1
        ids[n['id']]=f"{sections[key]['id']}.{counts[key]:02}"
    nodes,parts,fields=[],{},{}
    specs=config.get('parameters',entry.get('input_fields',{}))
    for i,step in enumerate(steps):
        key=step['id']
        sid=ids[key]
        section=sections[step['phase_id']]
        label=step['label']
        routes={k:step[k] for k in ROUTES if step.get(k)}
        display=step.get('display',{})
        notes=[display.get('notice','')]
        check=step.get('check',{})
        if isinstance(check,dict) and check.get('inclusive'):
            bounds=[specs.get(check.get(k),{}) for k in ('minimum_ref','maximum_ref')]
            if all(b.get('default_source')=='provided_document' and 'default' in b for b in bounds):
                notes.append('规定范围：'+'～'.join(str(b['default']) for b in bounds)+'（含边界）')
        if step.get('condition')=='read_results':
            notes.append('仅在要求读取结果时进行')
        exits={}
        for route,target in routes.items():
            dest=sections[by_id[target]['phase_id']]
            if route=='next':
                if section is not dest and section['id'] not in dest['requires']:
                    dest['requires'].append(section['id'])
                if i+1<len(steps) and steps[i+1]['id']==target:
                    continue
            caption=display.get('branch_labels',{}).get(route,ROUTES[route])
            if route in ('on_timeout','on_error'):
                exits.setdefault(target,[]).append(caption)
            else:
                notes.append(f"{caption} → {ids[target]} {by_id[target]['label']}")
        for target,captions in exits.items():
            notes.append('或'.join(captions)+' → '+ids[target])
        subtitle='；'.join(filter(None,[label,*notes]))
        oid=step.get('operation_id')
        node=dict(step,phase_id=sid,step_id=sid,requirement_id=key,context=subtitle,source=label,
                  prerequisites=[],routes=routes,arguments=step.get('input_bindings',{}))
        if oid:
            op=operations.get(oid)
            if op:
                # A monitored hold has a real C2 call as well as its completion guard.
                node.update(kind='action',source_kind=step['kind'],operation_version=op['version'],operation_name=op['name'])
            else:
                node.pop('operation_id')
                node.update(kind='gap',reason='登记能力已停用或缺失')
        nodes.append(node)
        action=dict(id=key,kind='动作' if oid else '流程控制',action=label,verb=label,expected_operation=oid)
        parts[sid]=dict(source=label,actions=[action],
                        registered=dict(index=i,id=key,kind=step['kind'],routes=routes.copy()))
        for field in step.get('requires',[]):
            spec=specs.get(field,{})
            if field in fields:
                continue
            editable=(spec.get('source_policy')!='external_module' and spec.get('stage')!='execution'
                      and (spec.get('parameter_role') in ('experiment_input','experiment_requirement')
                           or field in entry.get('editable_fields',[])))
            fields[field]=dict(label=spec.get('label',field),unit=spec.get('unit',''),editable=editable,
                               type=spec.get('type','number'),phase_id=sid,step_id=sid,node_id=key,
                               value=spec.get('default') if not editable and spec.get('default_source')=='provided_document' else None,
                               reference=None,**{k:spec[k] for k in
                               ('minimum','maximum','integer','maxLength','enum') if k in spec})
            if editable and spec.get('draft_default_note') and 'draft_default' in spec:
                # Only validated scenario suggestions; never invent sample identities.
                suggestion=spec['draft_default']
                if ((type(suggestion) in (int,float) and suggestion>0)
                        or (isinstance(suggestion,str) and suggestion in spec.get('enum',[]))):
                    fields[field].update(draft_default=suggestion,draft_default_note=spec['draft_default_note'])
    phases=grouped_steps(groups,sections,nodes,fields,specs)
    plan=dict(source_type='workflow_document',scenario_id=entry['id'],name=entry['name'],
              version=config['version'],source_digest=digest(dict(entry=entry,config=config)),knowledge_sha256=KB.digest,
              profile=profile,phases=phases,nodes=nodes,parameters=fields,ordering=[],questions=[],
              order_evidence=order_evidence(sections.values()),sentence_parts=parts,
              execution_allowed=False,physical_ready=False)
    return finish_plan(plan,operations,entry['id'])
