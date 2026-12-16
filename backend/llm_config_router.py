import hmac
import ipaddress
import json
import os
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .llm_config import ConfigurationError, ProfileEdit, SettingsUpdate, config_store, default_profile, editable
from .llm_transport import chat

router = APIRouter(prefix='/api/llm-config', tags=['unified-model-settings'])


def authorize(request):
    if request.headers.get('x-llm-config-request') != '1':
        raise HTTPException(403, '配置接口仅接受统一配置窗口的请求。')
    origin = request.headers.get('origin')
    if origin:
        try:
            parsed = urlsplit(origin)
            same_origin = parsed.netloc.lower() == request.headers.get('host', '').lower() and parsed.scheme in {'http', 'https'}
        except ValueError:
            same_origin = False
        if not same_origin:
            raise HTTPException(403, '不接受跨站配置请求。')
    try:
        peer = ipaddress.ip_address(request.client.host)
        host = request.url.hostname
        local = peer.is_loopback and host in {'localhost', '127.0.0.1', '::1'}
    except (ValueError, AttributeError):
        local, peer = False, None
    expected = os.getenv('LLM_CONFIG_ADMIN_TOKEN', '').strip()
    if not local:
        trusted = False
        try:
            trusted = peer is not None and any(peer in ipaddress.ip_network(net.strip())
                for net in os.getenv('LLM_CONFIG_TRUSTED_PROXIES', '').split(',') if net.strip())
        except ValueError:
            pass
        secure = request.url.scheme == 'https' or trusted and request.headers.get('x-forwarded-proto') == 'https'
        if not expected or not secure:
            raise HTTPException(403, '远程配置需服务端设置管理员口令并通过HTTPS访问；本机可使用localhost。')
    if expected:
        actual = request.headers.get('x-llm-config-admin', '')
        if len(expected) < 24 or not hmac.compare_digest(actual.encode(), expected.encode()):
            raise HTTPException(403, '管理员口令无效，或服务端口令长度不足24字符。')
    return bool(expected) or not local


async def update_body(request):
    authorize(request)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 32000:
            raise HTTPException(413, '配置内容过大。')
    try:
        payload = json.loads(body)
        schema = ProfileEdit if isinstance(payload, dict) and 'profile_id' in payload else SettingsUpdate
        return schema.model_validate(payload)
    except (ValidationError, ValueError, TypeError):
        # Default validation errors include submitted values, which may contain credentials.
        raise HTTPException(422, '配置格式无效，请检查地址、默认模型、模型列表和高级参数。') from None


@router.get('')
def read_settings(request: Request):
    admin_required = authorize(request)
    try:
        public = editable(config_store.read()).public()
        public['admin_required'] = admin_required
        public['storage_notice'] = '测试模式：配置仅保存于服务端普通文件，不绑定Windows账号，不需要加密主密钥；请勿分享该文件。'
        return public
    except ConfigurationError as error:
        raise HTTPException(503, str(error)) from None


@router.put('')
async def save_settings(request: Request):
    update = await update_body(request)
    try:
        return await run_in_threadpool(config_store.save, update)
    except ConfigurationError as error:
        raise HTTPException(409 if '配置已被修改' in str(error) else 422, str(error)) from None
    except OSError:
        raise HTTPException(503, '配置无法保存，请检查持久化目录权限；原配置未被替换。') from None


@router.post('/test')
async def test_settings(request: Request):
    update = await update_body(request)
    try:
        config = config_store.candidate(update)
        if isinstance(update, ProfileEdit):
            if update.action == 'remove':
                raise ConfigurationError('删除操作不能用于测试。')
            config = config.entries[update.profile_id]
        profile = default_profile(config)
        profile['max_tokens'] = min(profile['max_tokens'], 2048)
        body = await run_in_threadpool(chat, config, profile,
            [{'role': 'user', 'content': 'Return a JSON object with a single field: {"ok":true}.'}])
        content = json.loads(body['choices'][0]['message']['content'])
        if content != {'ok': True}:
            return {'ok': False, 'message': '接口已响应，但未返回指定JSON；请检查模型及JSON模式兼容性。'}
        return {'ok': True, 'message': '连接成功且JSON响应正常；此测试未保存配置，也未验证完整业务任务。',
                'model': config.default_model}
    except (ConfigurationError, ValueError):
        # No upstream body, user key, endpoint echo, or request object reaches this response.
        raise HTTPException(422, '连接测试未通过，请检查密钥、地址、模型、网络及JSON兼容性；原配置未改变。') from None
