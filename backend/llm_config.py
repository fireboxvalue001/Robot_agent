"""One credential source for every LLM consumer; credentials never enter public snapshots."""
import base64
import copy
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit
from typing import Literal

from pydantic import Field, SecretStr

from .planner.types import StrictModel


class ConfigurationError(ValueError):
    pass


class ModelProfile(StrictModel):
    model: str = Field(min_length=1, max_length=160)
    temperature: float | None = Field(default=0.0, ge=0, le=2)
    max_tokens: int = Field(default=8192, ge=512, le=32768)
    timeout_seconds: int = Field(default=60, ge=1, le=180)
    json_mode: bool = True
    request_style: Literal['standard', 'deepseek', 'openai', 'qwen', 'kimi', 'glm'] = 'standard'
    thinking: Literal['auto', 'enabled', 'disabled'] | None = None


class ProfileEdit(StrictModel):
    profile_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,64}$')
    action: Literal['save', 'activate', 'remove']
    expected_revision: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    api_key: SecretStr = Field(default=SecretStr(''), max_length=4096)
    profile: ModelProfile


class ConnectionSettings(StrictModel):
    name: str = Field(default='统一模型连接', min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    default_model: str = Field(min_length=1, max_length=160)
    profiles: dict[str, ModelProfile] = Field(min_length=1, max_length=12)


class SettingsUpdate(ConnectionSettings):
    api_key: SecretStr = Field(default=SecretStr(''), max_length=4096)
    expected_revision: str = Field(min_length=1, max_length=100)


@dataclass(frozen=True)
class Connection:
    name: str
    base_url: str
    default_model: str
    profiles: dict
    api_key: str = field(repr=False)
    revision: str = 'environment'
    source: str = 'environment'
    entries: dict = field(default_factory=dict, repr=False)
    active_id: str = ''

    def public(self):
        result = {'name': self.name, 'base_url': self.base_url, 'default_model': self.default_model,
                'profiles': copy.deepcopy(self.profiles), 'has_key': bool(self.api_key),
                'revision': self.revision, 'source': self.source}
        if self.entries:
            result.update(active_id=self.active_id, entries={
                key: dict(name=c.name, base_url=c.base_url, profile=default_profile(c), has_key=bool(c.api_key))
                for key,c in self.entries.items()})
        return result


def editable(connection):
    """Give the legacy default a stable name; 'default' always follows the active route."""
    if connection.entries:
        return connection
    entries = {}
    active = ''
    for key, profile in connection.profiles.items():
        if key == 'default':
            key = 'primary'
            while key in connection.profiles:
                key += '_'
        if profile['model'] == connection.default_model and not active:
            active = key
        entries[key] = replace(connection, default_model=profile['model'], profiles={'default':profile})
    return replace(connection, entries=entries, active_id=active)


def assemble(entries, active, revision):
    if not 1 <= len(entries) <= 12 or active not in entries or 'default' in entries:
        raise ConfigurationError('请保留 1 至 12 个配置，并指定有效的默认模型。')
    profiles = {'default':default_profile(entries[active])}
    profiles.update({key:default_profile(c) for key,c in entries.items()})
    return replace(entries[active], profiles=profiles, entries=entries, active_id=active, revision=revision)


def validate_url(value, *, resolve=False):
    parts = urlsplit(value)
    local = parts.hostname in {'localhost', '127.0.0.1', '::1'} and (
        os.getenv('LLM_CONFIG_ALLOW_LOCAL_MODEL') == 'true' or os.getenv('AGENT_HARNESS_ALLOW_LOCAL_MODEL') == 'true')
    if (not parts.hostname or parts.scheme != 'https' and not (local and parts.scheme == 'http')
            or parts.username or parts.password or parts.query or parts.fragment
            or re.search(r'[\s\\\x00-\x1f]', value)):
        raise ConfigurationError('模型地址须为HTTPS且不能包含账号、查询参数或片段；本机测试需服务端显式启用。')
    try:
        parts.port
    except ValueError:
        raise ConfigurationError('模型地址端口无效。') from None
    if not local:
        host = parts.hostname.lower().rstrip('.')
        if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal')):
            raise ConfigurationError('模型地址不能指向本地或内部网络。')
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address and not address.is_global:
            raise ConfigurationError('模型地址不能指向非公网地址。')
        if resolve:
            try:
                addresses = socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
            except OSError:
                raise ConfigurationError('模型地址无法解析，请检查地址和网络。') from None
            if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
                raise ConfigurationError('模型地址解析到了非公网地址，已阻止访问。')
    return value.rstrip('/')


def validate_settings(settings):
    validate_url(settings.base_url)
    if any(not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', key) for key in settings.profiles):
        raise ConfigurationError('模型配置编号只能包含字母、数字、下划线和短横线。')
    if settings.default_model not in {p.model for p in settings.profiles.values()}:
        raise ConfigurationError('默认模型必须在模型列表中。')
    if any(re.search(r'[\x00-\x1f]', p.model) for p in settings.profiles.values()):
        raise ConfigurationError('模型名称不能包含控制字符。')


def environment_connection():
    # Legacy overrides are migration inputs only: pick one entire connection, never per-module keys.
    sources = [('DEEPSEEK', 'https://api.deepseek.com'), ('AGENT_HARNESS', 'https://api.deepseek.com'),
               ('DOCUMENT_INTENT', 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1'),
               ('DASHSCOPE', 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1')]
    selected = next(((prefix, url) for prefix, url in sources if os.getenv(prefix + '_API_KEY', '').strip()), sources[0])
    prefix, default_url = selected
    key = os.getenv(prefix + '_API_KEY', '').strip()
    url = os.getenv(prefix + '_BASE_URL') or default_url
    model = os.getenv('DEEPSEEK_MODEL') or 'deepseek-chat'
    if prefix in {'DOCUMENT_INTENT', 'DASHSCOPE'}:
        model = os.getenv('DOCUMENT_INTENT_MODEL') or 'qwen3.7-plus'
    raw = os.getenv('AGENT_HARNESS_MODEL_PROFILES', '').strip()
    try:
        profiles = json.loads(raw) if raw else {'default': {'model': model}}
        if not isinstance(profiles, dict) or not profiles:
            raise ValueError()
        if prefix == 'AGENT_HARNESS' and profiles:
            model = profiles.get('default', next(iter(profiles.values())))['model']
        settings = ConnectionSettings(base_url=url, default_model=model, profiles=profiles)
        # The default planner model is also registered, even with legacy named agent profiles.
        if model not in {p.model for p in settings.profiles.values()}:
            settings.profiles['default'] = ModelProfile(model=model)
            settings = ConnectionSettings.model_validate(settings.model_dump())
        validate_settings(settings)
    except (ValueError, TypeError, KeyError):
        raise ConfigurationError('统一模型环境配置无效，请检查地址和模型列表。') from None
    return Connection('环境变量初始连接', validate_url(url), model,
                      {k: p.model_dump() for k, p in settings.profiles.items()}, key)


def _dpapi(data, decrypt=False):
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ConfigurationError('当前系统账号无法加密或解密模型配置。')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel = ctypes.WinDLL('kernel32')
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


def _crypt(data, codec=None, decrypt=False):
    codec = codec or ('dpapi' if os.name == 'nt' else 'fernet')
    try:
        if codec == 'dpapi' and os.name == 'nt':
            return codec, _dpapi(data, decrypt)
        if codec == 'fernet':
            from cryptography.fernet import Fernet
            key = os.getenv('LLM_CONFIG_ENCRYPTION_KEY', '').strip()
            if not key:
                raise ConfigurationError('服务器需先设置LLM_CONFIG_ENCRYPTION_KEY，才能加密保存统一配置。')
            cipher = Fernet(key.encode())
            return codec, cipher.decrypt(data) if decrypt else cipher.encrypt(data)
    except ConfigurationError:
        raise
    except Exception:
        raise ConfigurationError('无法加密或解密模型配置，请检查加密依赖、系统账号和主密钥。') from None
    raise ConfigurationError('模型配置加密方式不受当前系统支持。')


class ConfigStore:
    def __init__(self):
        self.lock = threading.RLock()

    def path(self):
        from .agent_harness.store import store_path
        return Path(os.getenv('LLM_CONFIG_PATH') or store_path().with_name('llm-settings.json'))

    def read(self):
        path = self.path()
        if not path.exists():
            return environment_connection()
        try:
            if path.stat().st_size > 100000:
                raise ValueError()
            envelope = json.loads(path.read_text(encoding='utf-8'))
            if envelope.get('format') == 'server-file-v2':
                entries = {}
                active = envelope['active_id']
                for key, data in {**envelope['alternates'],active:envelope['connection']}.items():
                    edit = ProfileEdit.model_validate(dict(data, profile_id=key, action='save',
                                                           expected_revision=envelope['revision']))
                    entries[key] = self._entry(edit, None, envelope['revision'])
                return assemble(entries, active, envelope['revision'])
            if envelope.get('format') == 'server-file-v1':
                data = envelope['connection']
            else:
                # Read legacy encrypted files; only an explicit save migrates them.
                _, plain = _crypt(base64.b64decode(envelope['payload'], validate=True), envelope['codec'], True)
                data = json.loads(plain)
            settings = ConnectionSettings.model_validate(data['settings'])
            validate_settings(settings)
            validate_key(data['api_key'])
            return Connection(settings.name, validate_url(settings.base_url), settings.default_model,
                {k: p.model_dump() for k, p in settings.profiles.items()}, data['api_key'], data['revision'], 'saved')
        except ConfigurationError:
            raise
        except Exception:
            raise ConfigurationError('统一配置无法读取；未回退到其他密钥，请由管理员检查配置。') from None

    @staticmethod
    def _entry(edit, previous, revision):
        url = validate_url(edit.base_url)
        if url.endswith('/chat/completions'):
            raise ConfigurationError('请填写根地址，去掉末尾 /chat/completions。')
        if re.search(r'[\x00-\x1f]', edit.profile.model) or edit.profile_id == 'default':
            raise ConfigurationError('模型名称无效或使用了保留编号 default。')
        secret = edit.api_key.get_secret_value().strip()
        if not secret and previous:
            if previous.base_url != url:
                raise ConfigurationError('地址已更换，请重新填写对应的 API-Key。')
            secret = previous.api_key
        validate_key(secret)
        return Connection(edit.name,url,edit.profile.model,{'default':edit.profile.model_dump()},
                          secret,revision,'saved')

    def candidate(self, update, current=None):
        current = current or self.read()
        if update.expected_revision != current.revision:
            raise ConfigurationError('配置已被修改，请重新读取后再保存或测试。')
        if isinstance(update, ProfileEdit):
            old = editable(current)
            revision = uuid.uuid4().hex
            entries = dict(old.entries) if current.api_key else {}
            if update.action == 'remove':
                if update.profile_id == old.active_id or update.profile_id not in entries:
                    raise ConfigurationError('不能删除当前默认模型或不存在的配置。')
                del entries[update.profile_id]
            else:
                entries[update.profile_id] = self._entry(update, entries.get(update.profile_id), revision)
            active = update.profile_id if update.action == 'activate' or not current.api_key else old.active_id
            return assemble(entries, active, revision)
        if current.entries:
            raise ConfigurationError('已启用多模型配置，请刷新页面后按配置编号保存。')
        validate_settings(update)
        if not update.api_key.get_secret_value().strip() and validate_url(update.base_url) != current.base_url:
            raise ConfigurationError('地址已更换，请重新填写对应的 API-Key。')
        key = update.api_key.get_secret_value().strip() or current.api_key
        validate_key(key)
        return Connection(update.name, validate_url(update.base_url), update.default_model,
                          {k: p.model_dump() for k, p in update.profiles.items()}, key, uuid.uuid4().hex, 'saved')

    def save(self, update):
        with self.lock:
            candidate = self.candidate(update)
            settings = {k: v for k, v in candidate.public().items() if k in ConnectionSettings.model_fields}
            data = {'settings': settings, 'api_key': candidate.api_key, 'revision': candidate.revision}
            envelope = {'format':'server-file-v1','connection':data}
            if candidate.entries:
                records = {key:dict(name=c.name, base_url=c.base_url, profile=default_profile(c),
                                    api_key=c.api_key) for key,c in candidate.entries.items()}
                envelope = dict(format='server-file-v2', revision=candidate.revision, active_id=candidate.active_id,
                                connection=records.pop(candidate.active_id), alternates=records)
            encoded = json.dumps(envelope,ensure_ascii=False).encode()
            if len(encoded)>100000:
                raise ConfigurationError('模型配置过大，请减少配置项。')
            path = self.path()
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    os.chmod(temporary, 0o600)
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                if temporary and temporary.exists():
                    temporary.unlink()
            return candidate.public()


def validate_key(key):
    # Provider keys are opaque tokens, not a fixed prefix or a fixed length.
    if not isinstance(key, str) or not 1 <= len(key) <= 4096 or re.search(r'[^\x21-\x7e]', key):
        raise ConfigurationError('请填写有效API-Key；不能包含空白、中文或控制字符，不限制服务商前缀。')


config_store = ConfigStore()
_snapshot = ContextVar('llm_connection_snapshot', default=None)


def get_connection():
    value = _snapshot.get()
    if isinstance(value, ConfigurationError):
        raise value
    return value if value is not None else config_store.read()


def default_profile(connection, max_tokens=None):
    profile = copy.deepcopy(next(p for p in connection.profiles.values() if p['model'] == connection.default_model))
    if max_tokens is not None:
        profile['max_tokens'] = min(profile['max_tokens'], max_tokens)
    return profile


class RequestConnectionMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope.get('path', '').startswith('/api/') or scope['path'].startswith('/api/llm-config'):
            return await self.app(scope, receive, send)
        try:
            value = config_store.read()
        except ConfigurationError as error:
            value = error
        token = _snapshot.set(value)
        try:
            await self.app(scope, receive, send)
        finally:
            _snapshot.reset(token)
