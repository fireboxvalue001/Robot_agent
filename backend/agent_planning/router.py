from contextlib import asynccontextmanager
import logging
import sqlite3

from fastapi import APIRouter, BackgroundTasks, HTTPException

from .contracts import PlanningRequest
from .service import planning_service


@asynccontextmanager
async def lifespan(app):
    repository = planning_service.repository()
    if repository.path.exists():
        try:
            repository.recover()
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).exception('Candidate planning history recovery failed')
    yield


router = APIRouter(prefix='/api/agent-planning', tags=['candidate-planning'], lifespan=lifespan)


@router.get('/status')
def status():
    try:
        config = planning_service.config_loader()
        return {'configured': bool(config.api_key), 'profiles': config.profiles, 'execution_allowed': False}
    except (ValueError, TypeError):
        raise HTTPException(503, '服务端模型配置不合法。') from None


@router.post('/runs', status_code=202)
def create(request: PlanningRequest, background: BackgroundTasks):
    try:
        item, job = planning_service.prepare(request)
        planning_service.repository().reserve([item])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc)[:500]) from None
    background.add_task(planning_service.execute, *job)
    return {'run_id': item['id'], 'status': 'queued', 'execution_allowed': False}


@router.get('/runs')
def recent():
    return {'items': planning_service.repository().recent(), 'execution_allowed': False}


@router.get('/runs/{run_id}')
def get(run_id: str):
    try:
        return planning_service.repository().get(run_id)
    except KeyError:
        raise HTTPException(404, '未找到独立候选测试记录。') from None
