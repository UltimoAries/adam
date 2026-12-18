"""Unified settings persistence and shared GPU outage behavior."""
import json
import asyncio
import tempfile
import unittest
from unittest.mock import Mock

import httpx
from fastapi.testclient import TestClient

from .conversation import ConversationService, ConversationSettings, PersonalitySettings
from .model_services import ModelServices
from .processing import HostProbe, ProcessingService, ProcessingSettings
from .server import create_app
from .session import Trigger, Utterance
from .state import State
from .stt import Transcript
from .test_server import FakeDevice, FakeSTT


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = State(self.temp.name)
        self.now, self.down, self.calls = 100, False, []
        transport = httpx.MockTransport(self.handle)
        self.speech = ModelServices(self.state, transport, clock=lambda:self.now)
        self.chat = ConversationService(self.state, Mock(), transport=transport, clock=lambda:self.now)
        self.addCleanup(self.chat.close)
        self.service = ProcessingService(self.speech, self.chat)
        self.service.failover.clock = lambda:self.now
        self.options = ProcessingSettings(mode='prefer_remote', gpu_url='http://gpu.test', stt_model='whisper-test')
        self.utterance = Utterance('one', Trigger.WAKE, 'hey_adam', bytes(3200))
        self.local = lambda utterance:Transcript(utterance.session_id, 'local transcript')
        self.service.save(self.options)

    def handle(self, request):
        self.calls.append(request)
        if self.down and request.url.host == 'gpu.test':
            raise httpx.ConnectError('private failure', request=request)
        if request.url.path.endswith('transcriptions'):
            return httpx.Response(200, json={'text':'remote transcript'})
        return httpx.Response(200, json={'done':True, 'message':{'role':'assistant','content':'The Moon.'}})

    def test_atomic_save_persists_both_routes_and_preserves_local_models(self):
        local_before = self.chat.options.local_model
        result = self.service.save(self.options.model_copy(update={'conversation_model':'chosen-model'}))
        restored_speech = ModelServices(self.state)
        restored_chat = ConversationService(self.state, Mock())
        self.addCleanup(restored_chat.close)
        self.assertEqual(restored_speech.settings.stt.url, 'http://gpu.test:8000/v1')
        self.assertEqual(restored_speech.settings.stt.mode, 'prefer_remote')
        self.assertEqual(restored_chat.options.remote_url, 'http://gpu.test:11434')
        self.assertEqual(restored_chat.options.remote_model, 'chosen-model')
        self.assertEqual(restored_chat.options.local_model, local_before)
        self.assertEqual(restored_speech.settings.tts.mode, 'local')
        self.assertEqual(result['mode'], 'prefer_remote')

    def test_key_preserved_only_for_same_address_and_never_exposed(self):
        self.service.save(ProcessingSettings(**dict(self.options.model_dump(), api_key='test-secret')))
        self.service.save(self.options)
        self.assertEqual(self.speech.settings.stt.api_key, 'test-secret')
        self.assertNotIn('test-secret', json.dumps(self.service.public()))
        self.service.save(self.options.model_copy(update={'gpu_url':'http://other.test'}))
        self.assertEqual(self.speech.settings.stt.api_key, '')

    def test_processing_save_preserves_custom_personality(self):
        self.chat.save_personality(PersonalitySettings(personality='Be calm and quietly witty.'))
        self.service.save(self.options.model_copy(update={'conversation_model': 'another-model'}))
        restored = ConversationService(self.state, Mock())
        self.addCleanup(restored.close)
        self.assertEqual(restored.options.personality, 'Be calm and quietly witty.')

    def test_invalid_settings_and_failed_transaction_leave_both_unchanged(self):
        before = self.service.public()
        with self.assertRaises(ValueError):
            self.service.save(self.options.model_copy(update={'stt_model':''}))
        self.assertEqual(self.service.public(), before)
        # A SQLite trigger aborts the second write; the first must roll back too.
        with self.state.db() as db:
            db.execute("CREATE TRIGGER reject_settings BEFORE INSERT ON conversation_settings BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(Exception):
            self.service.save(self.options.model_copy(update={'mode':'local'}))
        self.assertEqual(self.service.public(), before)
        self.assertEqual(ModelServices(self.state).settings.stt.mode, 'prefer_remote')

    def test_stt_outage_skips_gpu_conversation_and_recovers(self):
        self.down = True
        self.assertEqual(self.speech.transcribe(self.utterance,self.local).text, 'local transcript')
        self.assertEqual(self.chat.answer('What is the Moon?')['provider'], 'local')
        self.assertEqual([r.url.host for r in self.calls], ['gpu.test','127.0.0.1'])
        self.assertEqual(self.service.public()['retry_in_seconds'], 30)
        self.now += 31
        self.down = False
        self.assertEqual(self.speech.transcribe(self.utterance,self.local).text, 'remote transcript')
        self.assertEqual(self.chat.answer('What is the Moon?')['provider'], 'remote')

    def test_conversation_outage_skips_gpu_stt_and_save_clears_cooldown(self):
        self.down = True
        self.assertEqual(self.chat.answer('What is the Moon?')['provider'], 'local')
        self.calls.clear()
        self.assertEqual(self.speech.transcribe(self.utterance,self.local).text, 'local transcript')
        self.assertEqual(self.calls, [])
        self.service.save(self.options)
        self.assertEqual(self.service.failover.remaining(), 0)

    def test_local_only_never_contacts_gpu(self):
        self.service.save(self.options.model_copy(update={'mode':'local'}))
        self.assertEqual(self.speech.transcribe(self.utterance,self.local).text, 'local transcript')
        self.assertEqual(self.chat.answer('What is the Moon?')['provider'], 'local')
        self.assertTrue(all(r.url.host == '127.0.0.1' for r in self.calls))

    def test_conversation_only_keeps_recognition_local_across_save_and_restart(self):
        options = ProcessingSettings(mode='conversation_only', host_url='http://phone.test',
                                     stt_model='', conversation_model='adam-phone:latest')
        self.service.save(options)
        self.assertEqual(self.speech.transcribe(self.utterance,self.local).text, 'local transcript')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.chat.answer('What is the Moon?')['provider'], 'remote')
        self.assertEqual([r.url.host for r in self.calls], ['phone.test'])
        self.assertEqual(self.service.failover.remaining(), 0)
        restored = ModelServices(self.state)
        chat = ConversationService(self.state,Mock())
        self.addCleanup(chat.close)
        settings = ProcessingService(restored,chat).public()
        self.assertEqual(settings['mode'],'conversation_only')
        self.assertEqual(settings['host_url'],'http://phone.test')
        self.assertEqual(settings['gpu_url'],settings['host_url'])
        self.assertEqual(settings['stt_mode'],'local')
        # Saving the displayed settings again must not enable remote recognition.
        self.service.save(ProcessingSettings.model_validate({k:v for k,v in settings.items() if k in ProcessingSettings.model_fields}))
        self.assertEqual(self.speech.settings.stt.mode,'local')

    def test_existing_conversation_only_route_displays_conversation_host(self):
        self.speech.save(self.speech.settings.model_copy(deep=True, update={
            'stt':self.speech.settings.stt.model_copy(update={'mode':'local','url':'http://old.test:8000/v1'})}))
        self.chat.save(self.chat.options.model_copy(update={'remote_url':'http://phone.test:11434'}))
        result=self.service.public()
        self.assertEqual(result['mode'],'conversation_only')
        self.assertEqual(result['host_url'],'http://phone.test')

    def test_capabilities_read_metadata_without_generation_or_route_changes(self):
        requests=[]
        def handle(request):
            requests.append(request)
            if request.url.path=='/api/tags':
                return httpx.Response(200,json={'models':[{'name':'adam-phone:latest','digest':'same',
                                                          'capabilities':['completion','thinking','tools']}]})
            if request.url.path=='/api/ps':
                return httpx.Response(200,json={'models':[{'name':'alias:latest','digest':'same'}]})
            return httpx.Response(404)
        self.chat.transport=self.speech.transport=httpx.MockTransport(handle)
        before=self.service.public()
        result=asyncio.run(self.service.capabilities(HostProbe(host_url='http://phone.test',conversation_model='adam-phone:latest')))
        self.assertEqual(result['recommended_mode'],'conversation_only')
        self.assertEqual(result['stt']['status'],'unavailable')
        self.assertTrue(result['conversation']['selected_loaded'])
        self.assertTrue(result['conversation']['selected_installed'])
        self.assertEqual(result['conversation']['capabilities'],['completion','tools','thinking'])
        self.assertTrue(all(r.method=='GET' for r in requests))
        self.assertEqual({r.url.path for r in requests},{'/api/tags','/api/ps','/v1/models'})
        self.assertEqual(self.service.public(),before)

    def test_capabilities_recognition_filter_and_unknown_loaded_state(self):
        def handle(request):
            if request.url.path=='/api/tags':
                return httpx.Response(200,json={'models':[{'name':'chat:latest'}]})
            if request.url.path=='/api/ps':
                return httpx.Response(404)
            return httpx.Response(200,json={'data':[{'id':'whisper','task':'automatic-speech-recognition'},
                                                   {'id':'voice','task':'text-to-speech'}]})
        self.chat.transport=self.speech.transport=httpx.MockTransport(handle)
        result=asyncio.run(self.service.capabilities(HostProbe(host_url='http://host.test',conversation_model='chat',stt_model='whisper')))
        self.assertEqual(result['recommended_mode'],'prefer_remote')
        self.assertEqual([m['id'] for m in result['stt']['models']],['whisper'])
        self.assertTrue(result['stt']['selected_installed'])
        self.assertTrue(result['conversation']['selected_installed'])
        self.assertIsNone(result['conversation']['selected_loaded'])

    def test_capabilities_do_not_forward_saved_key_to_new_host(self):
        self.service.save(ProcessingSettings(**dict(self.options.model_dump(),api_key='test-secret')))
        requests=[]
        def handle(request):
            requests.append(request)
            if request.url.path=='/v1/models':return httpx.Response(200,json={'data':[]})
            return httpx.Response(200,json={'models':[]})
        self.chat.transport=self.speech.transport=httpx.MockTransport(handle)
        result=asyncio.run(self.service.capabilities(HostProbe(host_url='http://other.test')))
        self.assertTrue(all('authorization' not in r.headers for r in requests))
        self.assertIsNone(result['recommended_mode'])
        self.assertNotIn('test-secret',json.dumps(result))

    def test_api_requires_login_and_rejects_credentials_without_echo(self):
        app = create_app(self.temp.name, device=FakeDevice(), provider_factory=FakeSTT, testing=True, auth_required=True)
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/processing/settings').status_code, 401)
            self.assertEqual(client.post('/api/processing/capabilities',json={}).status_code,401)
            client.post('/api/auth/setup',json={'username':'admin','password':'long-test-password'})
            client.post('/api/auth/login',json={'username':'admin','password':'long-test-password'})
            result = client.put('/api/processing/settings',json=dict(self.options.model_dump(exclude={'api_key'}),gpu_url='http://user:test-secret@gpu.test'))
            self.assertEqual(result.status_code,400)
            self.assertNotIn('test-secret',result.text)
            good = client.put('/api/processing/settings',json=self.options.model_dump(exclude={'api_key'}))
            self.assertEqual(good.status_code,200)
            self.assertEqual(good.json()['mode'],'prefer_remote')
            invalid=client.post('/api/processing/capabilities',json={'host_url':'http://user:test-secret@host.test'})
            self.assertEqual(invalid.status_code,400)
            self.assertNotIn('test-secret',invalid.text)
            phone=client.put('/api/processing/settings',json={'mode':'conversation_only','host_url':'http://phone.test','conversation_model':'adam-phone:latest'})
            self.assertEqual(phone.status_code,200,phone.text)
            self.assertEqual(phone.json()['mode'],'conversation_only')
            self.assertEqual(phone.json()['stt_mode'],'local')
