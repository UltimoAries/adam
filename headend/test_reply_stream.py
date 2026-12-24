"""End-to-end, offline checks of the speech producer and the authenticated page protocol."""
import asyncio
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

import httpx
import numpy as np
from fastapi.testclient import TestClient

from .clips import parse_wav, wav_bytes
from .command_reply import command_reply
from .conversation import ConversationSettings
from .reply_stream import pieces
from .server import create_app
from .state import State
from .test_server import FakeDevice, FakeSTT
from .test_voices import fixture, FixtureRuntime
from .voices import VoiceService


def event(text, done=False, **extra):
    return json.dumps(dict(done=done,message=dict(role="assistant", content=text, **extra)),
                      ensure_ascii=False).encode()+b"\n"


class StreamTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.model = fixture(root/'speaker','basic-english')
        self.runtime = FixtureRuntime()
        self.voices = VoiceService(root/'library',self.model,self.runtime)
        self.client = TestClient(create_app(root/'data',provider_factory=FakeSTT,device=FakeDevice(),
                                            voices=self.voices,testing=True,auth_required=True,lan_ip='192.168.1.50'))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)
        self.fleet = self.client.app.state.fleet
        self.conv = self.fleet.conversation
        self.state = self.fleet.state
        self.unit = self.state.add_unit('Kitchen')
        self.uid = self.unit['id']
        self.base = '/api/units/' + self.uid
        self.auth = {'Authorization':'Bearer '+self.unit['token']}
        self.conv.save(ConversationSettings(enabled=True,remote_url='http://model.test'))
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        self.calls = []
        self.runtime.calls.clear()

    def poll(self, buffered=True):
        response = self.client.get(self.base+'/poll?followup=1&followup_version=2&buffered='+str(int(buffered)),
                                   headers=self.auth)
        self.assertEqual(response.status_code,200,response.text[:200])
        return response.json()

    def hold_model_tail(self, tail=None):
        release = self.release
        class Model(httpx.AsyncByteStream):
            async def __aiter__(self):
                raw = event('<think>Private. Still private.') + event('</think>A café is open. The')
                for chunk in (raw[:5], raw[5:raw.index(b'\xc3')+1], raw[raw.index(b'\xc3')+1:]):
                    yield chunk
                for _ in range(1000):
                    if release.is_set(): break
                    await asyncio.sleep(.005)
                yield tail if tail is not None else event(' coffee is ready.',True).rstrip()
        async def handle(request):
            self.calls.append(json.loads(request.content))
            return httpx.Response(200, stream=Model())
        self.conv.transport = httpx.MockTransport(handle)

    def start(self, tail=None, buffered=True):
        self.poll(buffered)
        self.hold_model_tail(tail)
        self.entry = dict(id='wake', unit_id=self.uid, trigger='wake', started=time.time(),
                          processing_started_monotonic=time.monotonic())
        self.fleet.sessions['wake'] = self.entry
        self.conv.submit(self.entry,dict(text='What is nearby?',status='done'))
        self.wait(lambda: self.runtime.calls)
        self.assertTrue(self.calls[0]['stream'])
        self.assertEqual(self.runtime.calls[0][1], 'A café is open.')
        self.assertEqual(self.entry['reply']['status'], 'working')

    def wait(self, fn):
        for _ in range(400):
            if fn():return
            time.sleep(.01)
        self.fail('Timed out waiting for reply state')

    def finish(self):
        self.release.set()
        self.wait(lambda: self.entry['reply']['status']!='working')

    def send_kiosk(self):
        self.client.post('/api/auth/setup', json={'username':'admin','password':'test-only-password-123'}).raise_for_status()
        path = '/api/kiosk/commands/'+'a'*32
        audio = wav_bytes(16000, np.ones(3200, dtype='<i2')*2000)
        self.client.post(path, content=audio, headers={'Content-Type':'audio/wav',
            'X-Context-ID':'b'*32, 'X-Kiosk-Early-Audio':'1', 'X-Speaker-ID':self.uid}).raise_for_status()
        self.wait(lambda: self.client.get(path).json().get('part_count') == 1)
        return path

    def test_kiosk_plays_first_sentence_before_answer_and_replays_complete_wav(self):
        self.hold_model_tail()
        path = self.send_kiosk()
        self.assertEqual(self.client.get(path).json()['status'], 'working')
        first = self.client.get(path+'/audio?part=0')
        self.assertEqual(first.headers['cache-control'], 'no-store')
        self.assertEqual(self.client.get(path+'/audio?part=1').status_code, 404)
        self.assertEqual(self.client.get(path+'/audio?part=-1').status_code, 404)
        self.assertEqual(self.client.get(path+'/audio').status_code, 404)
        self.release.set()
        self.wait(lambda: self.client.get(path).json()['status'] == 'done')
        result = self.client.get(path).json()
        self.assertTrue(result['audio_ready'])
        self.assertEqual(result['part_count'], 2)
        self.assertEqual(result['reply']['text'], 'A café is open. The coffee is ready.')
        second = self.client.get(path+'/audio?part=1')
        full = self.client.get(path+'/audio')
        np.testing.assert_array_equal(parse_wav(full.content)[1],
            np.concatenate([parse_wav(part.content)[1] for part in (first, second)]))
        self.assertEqual([t for _,t in self.runtime.calls], ['A café is open.', 'The coffee is ready.'])
        self.assertEqual(self.state.pages(), [])
        self.client.post('/api/auth/logout')
        self.assertEqual(self.client.get(path+'/audio?part=0').status_code, 401)
        self.client.post('/api/auth/login', json={'username':'admin','password':'test-only-password-123'})
        self.assertEqual(self.client.get(path+'/audio?part=0').status_code, 404)

    def test_kiosk_interrupted_tail_preserves_text_without_replaying_prefix(self):
        self.hold_model_tail()
        path = self.send_kiosk()
        self.runtime.fail = True
        self.release.set()
        self.wait(lambda: self.client.get(path).json()['status'] == 'done')
        result = self.client.get(path).json()
        self.assertFalse(result['audio_ready'])
        self.assertEqual(result['part_count'], 1)
        self.assertIn('interrupted', result['reply']['delivery_error'])
        self.assertEqual(result['reply']['text'], 'A café is open. The coffee is ready.')
        self.assertEqual(self.client.get(path+'/audio').status_code, 404)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual([t for _,t in self.runtime.calls], ['A café is open.', 'The coffee is ready.'])

    def test_play_before_model_finishes_and_ack_once(self):
        self.start()
        self.wait(lambda: self.entry['reply'].get('page_id'))
        page = self.poll()
        self.assertTrue(page['buffered'])
        self.assertTrue(page['interruptible'])
        path = self.base + '/pages/' + page['id']
        self.assertEqual(self.client.get(path+'/parts/0').status_code,401)
        stranger = self.state.add_unit('Other')
        other = path.replace(self.uid,stranger['id'])
        self.assertEqual(self.client.get(other+'/parts/0',headers={'Authorization':'Bearer '+stranger['token']}).status_code,404)
        self.assertEqual(self.client.get(path+'/audio',headers=self.auth).status_code,404)
        first = self.client.get(path+'/parts/0', headers=self.auth)
        self.assertEqual(first.status_code,200,first.content[:100])
        self.assertEqual(first.content[0],0)
        self.assertEqual(len(first.content)-1,page['bytes'])
        def ack(status):
            return self.client.post(path+'/ack',headers=self.auth,json={'status':status}).status_code
        self.assertEqual(ack('playing'),200)
        self.assertNotEqual(ack('delivered'),200)
        self.assertNotEqual(self.client.get(path+'/parts/1',headers=self.auth).status_code,200)
        self.finish()
        self.assertEqual(self.entry['reply']['page_id'],page['id'])
        self.assertEqual(self.entry['reply']['text'],'A café is open. The coffee is ready.')
        self.assertLessEqual(self.entry['timings_ms']['first_page_ready'],self.entry['timings_ms']['answer_ready'])
        last = self.client.get(path+'/parts/'+str(page['bytes']),headers=self.auth)
        self.assertEqual(last.content[0],1)
        self.assertEqual(len(last.content),len(first.content))
        self.assertEqual(ack('delivered'),200)
        self.assertEqual(self.client.get(path+'/parts/0',headers=self.auth).status_code,404)
        self.assertEqual(len(self.state.pages()),1)
        self.fleet.dialogue.consume(self.uid,page['id'])
        with self.assertRaises(ValueError): self.fleet.dialogue.consume(self.uid,page['id'])

    def test_legacy_gets_only_complete_audio(self):
        self.start(buffered=False)
        self.assertEqual(self.poll(False)['type'],'idle')
        self.finish()
        page = self.poll(False)
        self.assertNotIn('buffered',page)
        wav = self.client.get(self.base+'/pages/'+page['id']+'/audio',headers=self.auth)
        self.assertEqual(len(wav.content),12800)
        self.assertEqual([t for _,t in self.runtime.calls],['A café is open.','The coffee is ready.'])

    def test_published_audio_can_finish_after_initial_timeout(self):
        self.conv.save(self.conv.options.model_copy(update={'remote_timeout_seconds':1}))
        self.start()
        self.wait(lambda:self.entry['reply'].get('page_id'))
        page = self.poll()
        time.sleep(1.15)
        self.finish()
        self.assertEqual(self.entry['reply']['page_id'],page['id'])
        self.assertEqual(self.entry['reply']['status'],'queued')
        self.assertEqual(self.entry['reply']['provider'],'remote')
        self.assertEqual(len(self.calls),1)
        final, audio = self.state.reply_part(self.uid, page['id'], page['bytes'])
        self.assertTrue(final and audio)

    def test_published_audio_timeout_still_bounded_without_replay(self):
        self.conv.save(self.conv.options.model_copy(update={'remote_timeout_seconds':1}))
        self.start()
        self.wait(lambda:self.entry['reply'].get('page_id'))
        self.wait(lambda:self.entry['reply']['status']!='working')
        self.assertEqual(self.entry['reply']['status'],'error')
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.state.pages()[0]['state'],'failed')
        self.assertIn('Timeout',self.conv.last_error)
        self.assertGreater(self.entry['timings_ms']['reply_ready'],1500)

    def test_no_replay_on_late_tool_or_truncated_stream(self):
        self.start(tail=event(' tool',True,tool_calls=[{'name':'turn_on'}]))
        self.wait(lambda:self.entry['reply'].get('page_id'))
        self.finish()
        self.assertEqual(self.state.pages()[0]['state'],'failed')
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.runtime.calls),1)
        self.assertEqual(self.poll()['type'],'idle')

    def test_cancel_during_generation(self):
        self.start()
        self.wait(lambda:self.entry['reply'].get('page_id'))
        self.state.cancel_page(self.entry['reply']['page_id'])
        self.finish()
        self.assertEqual([r['state'] for r in self.state.pages()],['cancelled'])
        self.assertEqual(self.poll()['type'],'idle')

    def test_text_only_never_plays_and_cached_speech_rechecks_package(self):
        entry = dict(trigger='text',unit_id=self.uid,speak_reply=False)
        result = dict(status='answered',text='All done.')
        self.assertIsNone(self.fleet.queries.start_reply(entry,lambda:True))
        self.assertEqual(command_reply(entry,result,self.fleet.queries.deliver),result)
        self.assertFalse(self.runtime.calls)
        for _ in range(2): self.voices.synthesize(result['text'])
        self.assertEqual(len(self.runtime.calls),1)
        for i in range(65):self.voices.synthesize('Reminder number '+str(i))
        self.assertLessEqual(len(self.voices._replies),64)
        self.voices.synthesize('All done.')
        (self.model/'model.onnx').write_bytes(b'changed')
        with self.assertRaises(ValueError):self.voices.synthesize('All done.')

    def test_limit_and_restart(self):
        page = self.state.enqueue([self.uid],bytes(240000),'stream')[0]['id']
        self.assertIsNone(self.state.offer(self.uid))
        with self.assertRaises(ValueError):
            self.state.extend_reply(self.uid,page,bytes(240002),'too long',True)
        self.assertEqual(State(self.state.directory).pages()[0]['state'],'failed')

    def test_boundaries(self):
        text = "Dr. Green measured 3.14 inches. Is that right? Yes."
        self.assertEqual(list(pieces(text)),["Dr. Green measured 3.14 inches.", "Is that right?", "Yes."])
