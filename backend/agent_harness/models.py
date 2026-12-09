"""Request-local profiles sharing one server-side credential and gateway."""
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from pydantic import Field

from ..planner.types import StrictModel


class Profile(StrictModel):
    model: str = Field(min_length=1, max_length=160)
    temperature: float = Field(default=0.0, ge=0, le=2)
    max_tokens: int = Field(default=8192, ge=512, le=32768)
    timeout_seconds: int = Field(default=60, ge=1, le=180)
    json_mode: bool = True


@dataclass(frozen=True)
class Gateway:
    base_url: str
    api_key: str
    profiles: dict


def gateway_config():
    url = os.getenv('AGENT_HARNESS_BASE_URL') or os.getenv('DEEPSEEK_BASE_URL', 'https://api.deepseek.com')
    url = url.rstrip('/')
    parts = urlparse(url)
    local = parts.hostname in {'127.0.0.1', 'localhost', '::1'} and os.getenv('AGENT_HARNESS_ALLOW_LOCAL_MODEL') == 'true'
    if (parts.scheme != 'https' and not (parts.scheme == 'http' and local)) or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError('模型网关必须是服务端登记的HTTPS地址；本地测试需显式启用')
    raw = os.getenv('AGENT_HARNESS_MODEL_PROFILES', '').strip()
    profiles = json.loads(raw) if raw else {'default': {'model': os.getenv('DEEPSEEK_MODEL', 'deepseek-chat')}}
    if not isinstance(profiles, dict) or not 1 <= len(profiles) <= 12:
        raise ValueError('需要1至12个模型配置')
    import re
    if any(not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', k) for k in profiles):
        raise ValueError('模型配置名不合法')
    parsed = {key: Profile.model_validate(value).model_dump() for key, value in profiles.items()}
    key = os.getenv('AGENT_HARNESS_API_KEY') or os.getenv('DEEPSEEK_API_KEY', '')
    return Gateway(url, key.strip(), parsed)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def generate(gateway, profile, messages):
    if not gateway.api_key:
        raise RuntimeError('未配置共享模型API-Key')
    payload = {'model': profile['model'], 'messages': messages, 'temperature': profile['temperature'],
               'max_tokens': profile['max_tokens'], 'stream': False}
    if profile['json_mode']:
        payload['response_format'] = {'type': 'json_object'}
    request = urllib.request.Request(gateway.base_url + '/chat/completions',
        data=json.dumps(payload, ensure_ascii=False).encode(), method='POST',
        headers={'Authorization': 'Bearer ' + gateway.api_key, 'Content-Type': 'application/json'})
    start = time.perf_counter()
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=profile['timeout_seconds']) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise RuntimeError('模型响应超过限制')
        body = json.loads(raw)
        choice = body['choices'][0]
        content = choice['message']['content']
        if not isinstance(content, str) or choice.get('finish_reason') not in {None, 'stop'}:
            raise RuntimeError('模型输出未正常完成，可能已截断或被拒绝')
        usage = body.get('usage') or {}
        return content, {'model': body.get('model', profile['model']), 'finish_reason': choice.get('finish_reason'),
            'prompt_tokens': usage.get('prompt_tokens'), 'completion_tokens': usage.get('completion_tokens'),
            'seconds': round(time.perf_counter() - start, 3)}
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'模型网关返回HTTP {exc.code}；未切换模型或使用规则结果代替') from None
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError, TypeError, ValueError):
        raise RuntimeError('模型连接或响应格式错误；未自动降级') from None
