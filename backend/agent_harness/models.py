"""Request-local model routes. Credentials never enter published profiles or snapshots."""
import time
from dataclasses import dataclass, field

from ..llm_config import ModelProfile as Profile, default_profile, get_connection
from ..llm_transport import chat


@dataclass(frozen=True)
class Gateway:
    base_url: str
    api_key: str = field(repr=False)
    profiles: dict
    revision: str = 'environment'
    name: str = '环境变量初始连接'
    source: str = 'environment'
    routes: dict = field(default_factory=dict, repr=False)


def gateway_config():
    config = get_connection()
    profiles = config.public()['profiles']
    # Older server files can name the active profile without a "default" entry.
    if profiles.get('default', {}).get('model') != config.default_model:
        profiles['default'] = default_profile(config)
    if config.entries:
        for key, profile in profiles.items():
            profile['connection_id'] = config.active_id if key == 'default' else key
    return Gateway(config.base_url, config.api_key, profiles,
                   config.revision, config.name, config.source, config.entries)


def generate(gateway, profile, messages):
    start = time.perf_counter()
    connection = gateway.routes[profile['connection_id']] if gateway.routes else gateway
    body = chat(connection, profile, messages)
    choice = body['choices'][0]
    usage = body.get('usage') or {}
    return choice['message']['content'], {'model': body.get('model', profile['model']),
        'finish_reason': choice.get('finish_reason'), 'prompt_tokens': usage.get('prompt_tokens'),
        'completion_tokens': usage.get('completion_tokens'), 'seconds': round(time.perf_counter() - start, 3),
        'connection_revision': gateway.revision}
