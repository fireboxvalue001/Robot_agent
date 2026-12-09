from fastapi import APIRouter, BackgroundTasks, HTTPException

from .contracts import ComparisonRequest, RunRequest
from .knowledge import digest
from .service import harness_service
from .store import run_item

router = APIRouter(prefix='/api/agent-harness', tags=['agent-harness'])


@router.get('/status')
def status():
    try:
        gateway = harness_service.config_loader()
        return {'configured': bool(gateway.api_key), 'profiles': gateway.profiles,
                'execution_allowed': False, 'max_runs_per_comparison': 6}
    except (ValueError, TypeError):
        raise HTTPException(503, '服务端模型配置不合法，请检查网关和模型白名单') from None


@router.post('/runs', status_code=202)
def create_run(request: RunRequest, background: BackgroundTasks):
    try:
        item, job = harness_service.prepare(request)
        harness_service.repository().reserve([item])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc)[:500]) from None
    background.add_task(harness_service.execute, *job)
    return {'run_id': item['id'], 'status': 'queued', 'execution_allowed': False}


@router.get('/runs')
def recent_runs():
    return {'items': harness_service.repository().recent(), 'execution_allowed': False}


@router.get('/runs/{run_id}')
def get_run(run_id: str):
    try:
        return harness_service.repository().get(run_id)
    except KeyError:
        raise HTTPException(404, '未找到审查记录') from None


@router.post('/comparisons', status_code=202)
def create_comparison(request: ComparisonRequest, background: BackgroundTasks):
    try:
        seed = RunRequest(task=request.task, workflow=request.workflow)
        context = harness_service.context(seed)
        gateway = harness_service.config_loader()
        items, jobs = [], []
        for variant in request.variants:
            for repeat in range(request.repetitions):
                child = RunRequest(task=request.task, workflow=request.workflow, models=variant.models,
                                   disabled_agents=variant.disabled_agents)
                item, job = harness_service.prepare(child, context, gateway, f'{variant.label} / {repeat + 1}')
                items.append(item)
                jobs.append(job)
        parent = run_item({'context_sha256': digest(context), 'task': request.task,
            'variants': [v.model_dump() for v in request.variants], 'repetitions': request.repetitions},
            {'run_ids': [item['id'] for item in items], 'execution_allowed': False}, 'comparison')
        harness_service.repository().reserve([parent, *items])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc)[:500]) from None
    for job in jobs:
        background.add_task(harness_service.execute, *job)
    return {'comparison_id': parent['id'], 'run_ids': [item['id'] for item in items],
            'status': 'queued', 'execution_allowed': False}


@router.get('/comparisons/{comparison_id}')
def get_comparison(comparison_id: str):
    try:
        parent = harness_service.repository().get(comparison_id)
        if parent['kind'] != 'comparison':
            raise KeyError(comparison_id)
        children = [harness_service.repository().get(id_) for id_ in parent['result']['run_ids']]
    except KeyError:
        raise HTTPException(404, '未找到对比记录') from None
    rows = [{'run_id': child['id'], 'label': child['snapshot']['label'], 'status': child['status'],
             'models': child['snapshot']['models'], 'profiles': child['snapshot']['profiles'],
             'disabled_agents': child['snapshot']['disabled_agents'],
             'context_sha256': child['snapshot']['context_sha256'],
             'program_issues': len(child['snapshot']['context']['hard_checks']['issues']),
             'conclusion': child['result']['conclusion'], 'elapsed_seconds': child['result'].get('elapsed_seconds'),
             'metrics': child['result'].get('metrics')} for child in children]
    terminal = {'completed', 'partial_failed', 'failed', 'interrupted'}
    return {**parent, 'status': 'completed' if all(c['status'] in terminal for c in children) else 'running',
            'rows': rows, 'notice': '所有组使用同一输入、C2和知识快照；无人工标注时不宣称准确率或模型优劣。'}
