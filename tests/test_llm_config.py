import asyncio
import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from cryptography.fernet import Fernet
from fastapi import HTTPException
from starlette.requests import Request

from backend.llm_config import (ConfigurationError, RequestConnectionMiddleware, SettingsUpdate, ProfileEdit,
    _crypt, config_store, get_connection, validate_url)
from backend.llm_config_router import authorize, read_settings, save_settings


def request(host='localhost', peer='127.0.0.1', scheme='http', headers=None, body=b''):
    values={'host':host,'x-llm-config-request':'1', **(headers or {})}
    async def receive():
        return {'type':'http.request','body':body,'more_body':False}
    return Request({'type':'http','method':'PUT','path':'/api/llm-config','scheme':scheme,
        'query_string':b'', 'headers':[(k.encode(),v.encode()) for k,v in values.items()],
        'client':(peer,1234),'server':(host,80)}, receive)


class UnifiedLLMConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'settings.json'
        env={'LLM_CONFIG_PATH':str(self.path),'LLM_CONFIG_ADMIN_TOKEN':'','LLM_CONFIG_TRUSTED_PROXIES':'',
             'LLM_CONFIG_ENCRYPTION_KEY':Fernet.generate_key().decode(),'LLM_CONFIG_ALLOW_LOCAL_MODEL':'false',
             'AGENT_HARNESS_ALLOW_LOCAL_MODEL':'false','DEEPSEEK_API_KEY':'old-test-credential',
             'DEEPSEEK_BASE_URL':'https://old.example.com/v1','DEEPSEEK_MODEL':'old-model',
             'AGENT_HARNESS_API_KEY':'agent-legacy-credential','AGENT_HARNESS_BASE_URL':'https://agent.example.com/v1',
             'AGENT_HARNESS_MODEL_PROFILES':'','DOCUMENT_INTENT_API_KEY':'document-legacy-credential',
             'DOCUMENT_INTENT_MODEL':'document-old-model','DASHSCOPE_API_KEY':'dashscope-legacy-credential'}
        self.environment=patch.dict(os.environ,env)
        self.environment.start();self.addCleanup(self.environment.stop)

    def update(self, **values):
        return SettingsUpdate.model_validate({'name':'统一测试连接','base_url':'https://new.example.com/v1',
            'default_model':'new-model','profiles':{'default':{'model':'new-model'},'alternate':{'model':'other-model','json_mode':False}},
            'api_key':'new-test-credential','expected_revision':config_store.read().revision,**values})

    def test_all_consumers_share_one_environment_connection(self):
        from backend.agent_harness.models import gateway_config
        from backend.document_intent.service import _provider_settings
        from backend.planner.model import deepseek_model
        self.assertEqual(get_connection().api_key,'old-test-credential')
        self.assertEqual(gateway_config().api_key,get_connection().api_key)
        self.assertEqual(_provider_settings()['api_key'],get_connection().api_key)
        self.assertEqual(_provider_settings()['model'],deepseek_model.status()['model'])

    def test_server_file_persistence_blank_key_and_revision_conflicts(self):
        old_environment=dict(os.environ)
        with patch.dict(os.environ,{'LLM_CONFIG_ENCRYPTION_KEY':''}),patch('backend.llm_config._crypt',side_effect=AssertionError('New saves must not encrypt')):
            saved=config_store.save(self.update())
        self.assertEqual(get_connection().api_key,'new-test-credential')
        self.assertEqual(saved['default_model'],'new-model')
        self.assertEqual(json.loads(self.path.read_text())['connection']['api_key'],'new-test-credential')
        self.assertNotIn('api_key',json.dumps(saved))
        self.assertNotIn('new-test-credential',repr(get_connection()))
        self.assertEqual(dict(os.environ),old_environment)
        blank=self.update(api_key='',name='只修改名称')
        config_store.save(blank)
        self.assertEqual(get_connection().api_key,'new-test-credential')
        with self.assertRaises(ConfigurationError):config_store.save(blank)
        self.assertEqual(get_connection().name,'只修改名称')

    def test_plain_file_portable_and_public_settings_never_return_key(self):
        config_store.save(self.update())
        with patch.dict(os.environ,{'LLM_CONFIG_ENCRYPTION_KEY':''}),patch('backend.llm_config._crypt',side_effect=AssertionError('No OS binding')):
            self.assertEqual(config_store.read().default_model,'new-model')
            public=read_settings(request())
        self.assertNotIn('new-test-credential',json.dumps(public))
        self.assertNotIn('api_key',public)
        self.assertFalse(public['admin_required'])

    def test_legacy_encrypted_file_migrates_only_on_explicit_save(self):
        update=self.update()
        data={'settings':{key:value for key,value in update.model_dump(mode='json').items() if key not in {'api_key','expected_revision'}},
              'api_key':'legacy-test-credential','revision':'legacy-revision'}
        codec,sealed=_crypt(json.dumps(data).encode(),'fernet')
        self.path.write_text(json.dumps({'codec':codec,'payload':base64.b64encode(sealed).decode()}))
        before=self.path.read_bytes()
        self.assertEqual(config_store.read().api_key,'legacy-test-credential')
        self.assertEqual(self.path.read_bytes(),before)
        config_store.save(self.update(api_key=''))
        self.assertEqual(json.loads(self.path.read_text())['format'],'server-file-v1')
        self.assertEqual(config_store.read().api_key,'legacy-test-credential')

    def test_linux_fernet_encryption_and_wrong_master_key_fail_closed(self):
        _,sealed=_crypt(b'test-secret','fernet')
        self.assertNotIn(b'test-secret',sealed)
        self.assertEqual(_crypt(sealed,'fernet',True)[1],b'test-secret')
        with patch.dict(os.environ,{'LLM_CONFIG_ENCRYPTION_KEY':Fernet.generate_key().decode()}):
            with self.assertRaises(ConfigurationError):_crypt(sealed,'fernet',True)
        with patch.dict(os.environ,{'LLM_CONFIG_ENCRYPTION_KEY':''}):
            with self.assertRaises(ConfigurationError):_crypt(b'x','fernet')

    def test_corrupt_file_does_not_fall_back_to_old_environment_key(self):
        config_store.save(self.update())
        self.path.write_text('{"codec":"fernet","payload":"broken"}')
        with self.assertRaises(ConfigurationError):get_connection()

    def test_invalid_url_profile_and_credential_cannot_replace_saved_config(self):
        config_store.save(self.update())
        before=self.path.read_bytes()
        invalid=[{'base_url':'http://public.example.com'}, {'base_url':'https://127.0.0.1/v1'},
                 {'base_url':'https://user:pass@example.com'}, {'base_url':'https://example.com?key=secret'},
                 {'default_model':'not-registered'}, {'api_key':'key\nInjected:header'},
                 {'api_key':'中文密钥'},
                 {'profiles':{'bad alias':{'model':'new-model'}}}]
        for value in invalid:
            with self.subTest(value=list(value)),self.assertRaises(ConfigurationError):config_store.save(self.update(**value))
            self.assertEqual(self.path.read_bytes(),before)

    def test_management_access_local_auth_csrf_tls_and_proxy_boundaries(self):
        authorize(request())
        with self.assertRaises(HTTPException):authorize(request(headers={'origin':'https://attacker.invalid'}))
        with self.assertRaises(HTTPException):authorize(request(host='untrusted.invalid'))
        with self.assertRaises(HTTPException):authorize(request(peer='192.168.1.7'))
        token='test-administrator-token-at-least-24-characters'
        with patch.dict(os.environ,{'LLM_CONFIG_ADMIN_TOKEN':token}):
            with self.assertRaises(HTTPException):authorize(request())
            authorize(request(headers={'x-llm-config-admin':token}))
            remote=request(host='server.example.com',peer='192.168.1.7',scheme='https',headers={'x-llm-config-admin':token})
            authorize(remote)
            with self.assertRaises(HTTPException):authorize(request(host='server.example.com',peer='192.168.1.7',headers={'x-llm-config-admin':token,'x-forwarded-proto':'https'}))
            with patch.dict(os.environ,{'LLM_CONFIG_TRUSTED_PROXIES':'192.168.1.7/32'}):
                authorize(request(host='server.example.com',peer='192.168.1.7',headers={'x-llm-config-admin':token,'x-forwarded-proto':'https'}))

    def test_validation_error_never_echoes_submitted_key(self):
        values=self.update().model_dump(mode='json')
        values.update(api_key='private-submitted-test-credential',unexpected=True)
        with self.assertRaises(HTTPException) as caught:
            asyncio.run(save_settings(request(body=json.dumps(values).encode())))
        self.assertNotIn(values['api_key'],str(caught.exception.detail))
        self.assertFalse(self.path.exists())

    def test_model_calls_use_new_key_url_and_models_in_all_four_paths(self):
        from backend.planner.model import deepseek_model
        from backend.document_intent.service import _call_model
        from backend.agent_harness.models import gateway_config, generate
        from backend.agent_planning.service import generate as candidate_generate
        config_store.save(self.update())
        captured=[]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,maximum):return json.dumps({'choices':[{'message':{'content':'{}'},'finish_reason':'stop'}]}).encode()
        class Opener:
            def open(self,req,timeout):captured.append(req);return Response()
        with patch('urllib.request.build_opener',return_value=Opener()),patch('socket.getaddrinfo',return_value=[(2,1,6,'',('93.184.216.34',443))]):
            deepseek_model.generate([])
            _call_model('test','test.txt')
            gateway=gateway_config()
            generate(gateway,gateway.profiles['alternate'],[])
            candidate_generate(gateway,gateway.profiles['default'],[])
        self.assertEqual(len(captured),4)
        for item in captured:
            self.assertEqual(item.full_url,'https://new.example.com/v1/chat/completions')
            self.assertEqual(item.get_header('Authorization'),'Bearer new-test-credential')
        self.assertEqual([json.loads(r.data)['model'] for r in captured],['new-model','new-model','other-model','new-model'])
        self.assertNotIn('response_format',json.loads(captured[2].data))

    def test_openai_and_qwen_opaque_keys_and_request_parameter_styles(self):
        from backend.llm_transport import chat
        captured=[]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,maximum):return b'{"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}'
        class Opener:
            def open(self,req,timeout):captured.append(req);return Response()
        examples=[('openai','https://api.openai.com/v1','sk-proj-'+('example_'*40)),
                  ('qwen','https://dashscope.aliyuncs.com/compatible-mode/v1','sk-example-qwen-token'),
                  ('standard','https://provider.example.com/v1','opaque.token_without_known_prefix')]
        with patch('urllib.request.build_opener',return_value=Opener()),patch('socket.getaddrinfo',return_value=[(2,1,6,'',('93.184.216.34',443))]):
            for style,url,key in examples:
                config_store.save(self.update(base_url=url,api_key=key,profiles={'default':{'model':'new-model','request_style':style}}))
                config=get_connection();chat(config,config.profiles['default'],[{'role':'user','content':'Return JSON.'}])
                req=captured[-1];body=json.loads(req.data)
                self.assertTrue(req.get_header('Authorization')=='Bearer '+key)
                self.assertNotIn(key,json.dumps(body))
                self.assertEqual(req.full_url,url+'/chat/completions')
                self.assertEqual('max_completion_tokens' in body,style=='openai')
                self.assertEqual('max_tokens' in body,style!='openai')
                self.assertEqual('temperature' in body,style!='openai')
                self.assertEqual('enable_thinking' in body,style=='qwen')
                if style=='qwen':self.assertIs(body['enable_thinking'],False)

    def edit(self, **changes):
        return ProfileEdit.model_validate(dict(profile_id='second',action='save',name='另一个服务',
            base_url='https://second.example.com/v1',api_key='second-test-secret',
            profile={'model':'new-model','request_style':'kimi','thinking':'disabled'},
            expected_revision=config_store.read().revision) | changes)

    def test_document_and_text_follow_active_default(self):
        import io
        from fastapi import UploadFile
        from backend.workflow_docs import router as docs
        from tests.workflow_model_stub import reply
        config_store.save(self.update())
        with patch.dict(os.environ, MANUAL_IMPORT_DB=self.temp.name+'/manual.db',
                        WORKFLOW_DOCUMENTS_DIR=self.temp.name+'/docs'), \
             patch('backend.agent_harness.models.chat', side_effect=reply) as chat:
            text = '加入甲醇。'
            for model in ('new-model', 'switched-model'):
                if model == 'switched-model':
                    config_store.save(self.edit(action='activate',profile={'model':model}))
                typed = docs.compose_text(docs.TextTask(text=text, profile='default'))
                file = UploadFile(io.BytesIO(text.encode()), filename='input.txt')
                flow = docs.create('流程测试',[file],'default',False,'')
                self.assertEqual(flow['model_checks'][0]['usage']['model'],model)
                order = [phase['id'] for phase in flow['phases']]
                uploaded = docs.compose_document(flow['name'],flow['version'],
                                                 docs.DocumentPlan(order=order,profile='default'))
                for plan in (typed,uploaded):
                    self.assertFalse(plan['execution_allowed'])
                    self.assertEqual(len(plan['agents']),4)
                    self.assertTrue(all(stage['usage']['model']==model for stage in plan['agents'].values()))
                self.assertEqual({c.args[1]['model'] for c in chat.call_args_list},{model})
                chat.reset_mock()

    def test_multiple_routes_and_frozen_agent_selection(self):
        from backend.agent_harness.models import gateway_config, generate
        config_store.save(self.update())
        public=config_store.save(self.edit())
        self.assertNotIn('second-test-secret',json.dumps(public))
        self.assertNotIn('new-test-credential',json.dumps(public))
        frozen=gateway_config()
        self.assertNotIn('second-test-secret',repr(frozen))
        self.assertEqual(frozen.profiles['alternate']['model'],'other-model')
        config_store.save(self.edit(action='activate',api_key=''))
        config=config_store.read()
        self.assertEqual(config.api_key,'second-test-secret')
        self.assertEqual(config.active_id,'second')
        self.assertEqual(config.profiles['default']['request_style'],'kimi')
        with patch('backend.agent_harness.models.chat',return_value={'choices':[{'message':{'content':'{}'}}]}) as chat:
            for gateway,key in [(frozen,'second'),(frozen,'default'),(gateway_config(),'default'),(gateway_config(),'primary')]:
                generate(gateway,copy.deepcopy(gateway.profiles[key]),[])
            self.assertEqual([call.args[0].api_key for call in chat.call_args_list],
                             ['second-test-secret','new-test-credential','second-test-secret','new-test-credential'])
        with self.assertRaises(ConfigurationError):
            config_store.save(self.edit(action='remove'))
        config_store.save(self.edit(profile_id='primary',action='remove'))
        self.assertNotIn('primary',config_store.read().profiles)

    def test_keys_cannot_follow_a_changed_endpoint_or_new_id(self):
        config_store.save(self.edit())
        before=self.path.read_bytes()
        for edit in [self.edit(api_key='',base_url='https://other.example.com'),
                     self.edit(api_key='',profile_id='third'),
                     self.edit(expected_revision='stale')]:
            with self.assertRaises(ConfigurationError):
                config_store.candidate(edit)
            with self.assertRaises(ConfigurationError):
                config_store.save(edit)
        self.assertEqual(self.path.read_bytes(),before)

    def test_provider_thinking_payloads(self):
        from backend.llm_transport import chat
        with patch('urllib.request.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"choices":[{"message":{"content":"{}"}}]}'
            for style in ['kimi','glm','deepseek','openai','qwen']:
                for mode in ['auto','disabled','enabled']:
                    chat(get_connection(),dict(model='m',request_style=style,thinking=mode,
                         temperature=0.3,max_tokens=2048,json_mode=False,timeout_seconds=60),[])
                    payload=json.loads(opener.return_value.open.call_args.args[0].data)
                    self.assertNotIn('response_format',payload)
                    self.assertEqual('temperature' in payload,style in ('glm','qwen') or
                                     (style=='deepseek' and mode=='disabled'))
                    if mode=='auto':
                        self.assertFalse({'enable_thinking','thinking','reasoning_effort'} & payload.keys())
                    elif style=='openai':
                        self.assertEqual(payload['reasoning_effort'],'medium' if mode=='enabled' else 'none')
                    elif style=='qwen':
                        self.assertEqual(payload['enable_thinking'],mode=='enabled')
                    else:
                        self.assertEqual(payload['thinking'],{'type':mode})

    def test_private_dns_resolution_is_rejected_before_network_or_key_send(self):
        from backend.llm_transport import chat
        config_store.save(self.update())
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]),patch('urllib.request.build_opener') as opener:
            with self.assertRaises(ConfigurationError):chat(get_connection(),get_connection().profiles['default'],[])
            opener.assert_not_called()

    def test_provider_error_does_not_leak_key_or_switch_connection(self):
        from backend.llm_transport import chat
        config_store.save(self.update())
        class Opener:
            def open(self,*args,**kwargs):raise urllib.error.HTTPError('new-test-credential',401,'new-test-credential',{},None)
        with patch('urllib.request.build_opener',return_value=Opener()),patch('socket.getaddrinfo',return_value=[(2,1,6,'',('93.184.216.34',443))]):
            with self.assertRaises(ConfigurationError) as caught:chat(get_connection(),get_connection().profiles['default'],[])
        self.assertNotIn('new-test-credential',str(caught.exception))
        self.assertEqual(get_connection().default_model,'new-model')

    def test_inflight_request_keeps_old_connection_and_next_request_uses_new(self):
        seen=[]
        async def app(scope,receive,send):
            seen.append(get_connection())
            config_store.save(self.update())
            seen.append(get_connection())
        async def noop(*args):pass
        asyncio.run(RequestConnectionMiddleware(app)({'type':'http','path':'/api/planner/plan'},noop,noop))
        self.assertEqual(seen[0].api_key,'old-test-credential')
        self.assertEqual(seen[1].api_key,'old-test-credential')
        self.assertEqual(get_connection().api_key,'new-test-credential')

    def test_queued_agent_tasks_freeze_gateway_without_persisting_key(self):
        from backend.agent_harness.contracts import RunRequest
        from backend.agent_harness.service import HarnessService
        from tests.test_agent_harness import workflow
        service=HarnessService()
        item,job=service.prepare(RunRequest(task='test',workflow=workflow()))
        config_store.save(self.update())
        self.assertEqual(job[-1].api_key,'old-test-credential')
        self.assertEqual(get_connection().api_key,'new-test-credential')
        self.assertNotIn('old-test-credential',json.dumps(item))
        self.assertEqual(item['snapshot']['connection']['revision'],'environment')


if __name__=='__main__':unittest.main()
