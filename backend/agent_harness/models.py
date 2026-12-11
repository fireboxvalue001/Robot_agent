"""Request-local profiles sharing the system-wide credential and gateway."""
import time
from dataclasses import dataclass, field

from ..llm_config import ModelProfile as Profile, get_connection
from ..llm_transport import chat


@dataclass(frozen=True)
class Gateway:
    base_url: str
    api_key: str = field(repr=False)
    profiles: dict
    revision: str = 'environment'
    name: str = '环境变量初始连接'
    source: str = 'environment'


def gateway_config():
    config = get_connection()
    return Gateway(config.base_url, config.api_key, config.public()['profiles'],
                   config.revision, config.name, config.source)


def generate(gateway, profile, messages):
    start = time.perf_counter()
    body = chat(gateway, profile, messages)
    choice = body['choices'][0]
    usage = body.get('usage') or {}
    return choice['message']['content'], {'model': body.get('model', profile['model']),
        'finish_reason': choice.get('finish_reason'), 'prompt_tokens': usage.get('prompt_tokens'),
        'completion_tokens': usage.get('completion_tokens'), 'seconds': round(time.perf_counter() - start, 3),
        'connection_revision': gateway.revision}
