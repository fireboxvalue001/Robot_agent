"""Bounded OpenAI-compatible transport shared by all LLM consumers."""
import json
import urllib.error
import urllib.request

from .llm_config import ConfigurationError, validate_url


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def chat(connection, profile, messages):
    if not connection.api_key:
        raise ConfigurationError('尚未配置统一API-Key，请打开页面顶部的API配置。')
    validate_url(connection.base_url, resolve=connection.source == 'saved')
    style = profile.get('request_style', 'standard')
    if style not in {'standard', 'openai', 'qwen'}:
        raise ConfigurationError('请求参数类型不受支持。')
    payload = {'model': profile['model'], 'messages': messages, 'stream': False}
    if style == 'openai':
        payload['max_completion_tokens'] = profile['max_tokens']
    else:
        payload['temperature'] = profile.get('temperature', 0)
        payload['max_tokens'] = profile['max_tokens']
    if style == 'qwen':
        payload['enable_thinking'] = False
    if profile.get('json_mode', True):
        payload['response_format'] = {'type': 'json_object'}
    request = urllib.request.Request(connection.base_url + '/chat/completions',
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={'Authorization': 'Bearer ' + connection.api_key, 'Content-Type': 'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=profile['timeout_seconds']) as response:
            raw = response.read(2000001)
        if len(raw) > 2000000:
            raise ConfigurationError('模型响应过大，已拒绝处理。')
        body = json.loads(raw)
        choice = body['choices'][0]
        if not isinstance(choice['message']['content'], str) or choice.get('finish_reason') not in {None, 'stop'}:
            raise ConfigurationError('模型输出未完整结束或格式无效，未使用其他模型代替。')
        def clean(value):
            if isinstance(value, str):
                return value.replace(connection.api_key, '[REDACTED]').replace(
                    json.dumps(connection.api_key)[1:-1], '[REDACTED]')
            if isinstance(value, list):
                return [clean(v) for v in value]
            if isinstance(value, dict):
                return {clean(k): clean(v) for k, v in value.items()}
            return value
        return clean(body)
    except urllib.error.HTTPError as error:
        raise ConfigurationError(f'模型服务返回HTTP {error.code}；未切换连接或自动降级。') from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ConfigurationError('模型连接失败或超时，请检查地址、网络和超时设置。') from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise ConfigurationError('模型响应不是有效的完整JSON，请检查模型和接口兼容性。') from None
