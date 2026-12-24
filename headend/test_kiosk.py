"""Voice command authorization, replay protection and spoken replies."""
import hashlib
import threading
import json
import plistlib
import time
import uuid
from unittest.mock import patch
import unittest

import numpy as np

from .clips import wav_bytes, parse_wav
from .stt import Transcript
from . import test_fleet
from .test_home_assistant import FakeHomeAssistant


class KioskTests(unittest.TestCase):
    setUp = test_fleet.FleetTests.setUp
    tearDown = test_fleet.FleetTests.tearDown

    def configure(self, text='turn on Living Room'):
        self.remote = FakeHomeAssistant()
        fleet = self.app.state.fleet
        fleet.home_assistant.client = self.remote.client()
        response = self.client.put('/api/home-assistant/settings', json=dict(
            enabled=True, url='http://ha.local:8123', token='test-only-token', entity_id='switch.living_room', name='Living Room'))
        self.assertEqual(response.status_code, 200, response.text)
        self.raw = wav_bytes(16000, (np.sin(np.arange(3200)*.1)*2000).astype('<i2'))
        self.context = uuid.uuid4().hex
        self.app.state.jobs.provider = type('Recognizer', (), {'transcribe':lambda _, utterance:Transcript(utterance.session_id,text)})()
        return fleet

    def send(self, key=None, raw=None, **headers):
        key = key or uuid.uuid4().hex
        response = self.client.post('/api/kiosk/commands/'+key, content=self.raw if raw is None else raw,
            headers={'Content-Type':'audio/wav', 'X-Context-ID':self.context, **headers})
        return key, response

    def finished(self, key):
        for _ in range(300):
            result = self.client.get('/api/kiosk/commands/'+key).json()
            if result['status'] not in ('transcribing','working','speaking'):
                return result
            time.sleep(.01)
        self.fail('Voice command did not finish')

    def test_command_reply_and_duplicate_after_eviction(self):
        fleet = self.configure()
        key, response = self.send(**{'X-Kiosk-Early-Audio':'1'})
        self.assertEqual(response.status_code, 202, response.text)
        result = self.finished(key)
        self.assertEqual(result['status'], 'done', result)
        self.assertEqual(len(self.remote.actions()), 1)
        self.assertTrue(result['audio_ready'], result)
        self.assertEqual(result['part_count'], 0)
        self.assertEqual(self.client.get(f'/api/kiosk/commands/{key}/audio?part=0').status_code, 404)
        audio = self.client.get(f'/api/kiosk/commands/{key}/audio')
        self.assertEqual(audio.status_code, 200)
        self.assertEqual(parse_wav(audio.content)[0], 16000)
        self.assertEqual(fleet.state.pages(), [])
        self.assertEqual(fleet.store.list(), [])
        self.assertEqual(fleet.sessions, {})
        self.send(key)
        with fleet.kiosk.lock:
            fleet.kiosk.entries.clear()
        replay = self.send(key)[1]
        self.assertEqual(replay.status_code, 202)
        self.assertEqual(replay.json()['reply'], result['reply'])
        self.assertFalse(replay.json()['audio_ready'])
        self.assertEqual(len(self.remote.actions()), 1)
        self.assertEqual(self.send(key, **{'X-Context-ID':uuid.uuid4().hex})[1].status_code, 409)

    def test_auth_origin_owner_and_wall_session(self):
        self.configure(); key, _ = self.send(); self.finished(key)
        self.assertEqual(self.send(Origin='http://evil.invalid')[1].status_code, 403)
        self.client.post('/api/auth/logout')
        self.assertEqual(self.send()[1].status_code, 401)
        self.assertEqual(self.client.get('/api/kiosk/commands/'+key).status_code, 401)
        self.client.post('/api/auth/login',json={'username':'admin','password':'test-only-password-123'})
        self.assertEqual(self.client.get('/api/kiosk/commands/'+key).status_code, 404)
        self.assertEqual(self.send(key)[1].status_code, 404)
        self.assertEqual(self.client.get('/api/kiosk/commands/'+key+'/audio').status_code, 404)
        self.client.post('/api/account/wall-display')
        self.assertEqual(self.send()[1].status_code, 403)

    def test_admin_history_persists_across_sessions_without_exposing_audio_or_owner(self):
        fleet = self.configure()
        key, _ = self.send()
        result = self.finished(key)
        def history():
            return [row for row in self.client.get('/api/fleet').json()['sessions'] if row.get('source') == 'kiosk']
        rows = history()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['id'], 'kiosk-'+key)
        self.assertEqual(rows[0]['text'], 'turn on Living Room')
        self.assertEqual(rows[0]['reply']['text'], result['reply']['text'])
        self.assertEqual(set(rows[0]), {'id','source','unit_id','trigger','started','status','text','reply'})
        self.assertLessEqual(set(rows[0]['reply']), {'status','text','error','delivery_error'})
        with fleet.kiosk.lock:
            fleet.kiosk.entries.clear()
        self.client.post('/api/auth/logout')
        self.assertEqual(self.client.get('/api/fleet').status_code, 401)
        self.client.post('/api/auth/login',json={'username':'admin','password':'test-only-password-123'})
        self.assertEqual(history(), rows)
        self.assertEqual(self.client.get('/api/kiosk/commands/'+key).status_code, 404)
        self.assertEqual(self.client.get('/api/kiosk/commands/'+key+'/audio').status_code, 404)
        self.assertEqual(len(self.remote.actions()), 1)
        self.assertEqual(fleet.sessions, {})
        self.assertEqual(fleet.store.list(), [])
        self.client.post('/api/account/wall-display')
        self.assertEqual(self.client.get('/api/fleet').status_code, 403)

    def test_history_inflight_and_interrupted_command_never_replays(self):
        fleet = self.configure()
        with patch.object(fleet.jobs, 'submit'):
            key, _ = self.send()
        rows = self.client.get('/api/fleet').json()['sessions']
        self.assertEqual(rows[0]['id'], 'kiosk-'+key)
        self.assertEqual(rows[0]['status'], 'transcribing')
        with fleet.kiosk.lock:
            fleet.kiosk.entries.clear()
        rows = self.client.get('/api/fleet').json()['sessions']
        self.assertEqual(rows[0]['status'], 'unknown')
        self.assertIn('will not be repeated', rows[0]['reply']['text'])
        self.assertEqual(self.remote.actions(), [])

    def test_history_reads_saved_legacy_results_with_shared_limit_and_order(self):
        fleet = self.configure()
        with fleet.state.db() as db:
            for index in range(105):
                key = f'{index:032x}'
                result = dict(id=key, status='done', text=f'command {index}', reply=dict(status='done', text='Done.'), audio_ready=True)
                db.execute('INSERT INTO kiosk_commands VALUES(?,?,?,?,?)', (key,'old-login','fingerprint',index,json.dumps(result)))
        fleet.sessions['speaker-session'] = dict(id='speaker-session', unit_id=self.unit['id'], started=200, status='done', text='speaker command')
        rows = self.client.get('/api/fleet').json()['sessions']
        self.assertEqual(len(rows), 100)
        self.assertEqual(rows[0]['id'], 'speaker-session')
        self.assertEqual(rows[1]['text'], 'command 104')
        self.assertEqual(rows[-1]['text'], 'command 6')
        self.assertEqual(self.remote.actions(), [])

    def test_revocation_before_transcription_finishes_never_dispatches(self):
        fleet = self.configure()
        started, release = threading.Event(), threading.Event()
        def transcribe(utterance):
            started.set(); release.wait(3); return Transcript(utterance.session_id,'turn on Living Room')
        with patch.object(self.app.state.jobs.provider,'transcribe',side_effect=transcribe):
            key, response = self.send(); self.assertEqual(response.status_code,202)
            self.assertTrue(started.wait(2)); self.client.post('/api/auth/logout'); release.set()
            for _ in range(200):
                if fleet.kiosk.entries[key]['status'] == 'error': break
                time.sleep(.01)
        self.assertEqual(fleet.kiosk.entries[key]['status'],'error')
        self.assertEqual(self.remote.actions(),[])

    def test_bad_audio_no_speech_and_queue_limit(self):
        fleet = self.configure('')
        for raw, code in [(b'bad',400),(b'x'*480045,413),(wav_bytes(48000,np.zeros(4800,dtype='<i2')),422)]:
            self.assertEqual(self.send(raw=raw)[1].status_code,code)
        self.assertEqual(self.send(**{'Content-Type':'audio/mpeg'})[1].status_code,415)
        key, _ = self.send(); self.assertEqual(self.finished(key)['status'],'error')
        self.assertEqual(self.remote.actions(),[])
        with patch.object(fleet.jobs,'submit'):
            key, response = self.send(); self.assertEqual(response.status_code,202)
            self.assertEqual(self.send()[1].status_code,429)
            self.assertEqual(self.send(key)[1].status_code,202)

    def test_speech_failure_preserves_command_result(self):
        fleet = self.configure()
        with patch.object(fleet.speech,'synthesize',side_effect=RuntimeError('fixture failure')):
            key, _ = self.send(); result = self.finished(key)
        self.assertEqual(result['status'],'done')
        self.assertFalse(result['audio_ready'])
        self.assertIn('delivery_error',result['reply'])
        self.send(key); self.assertEqual(len(self.remote.actions()),1)

    def test_kiosk_reports_the_model_pinned_in_the_browser_worker(self):
        config = self.client.get('/api/kiosk').json()
        manifest = self.client.get('/assets/wake/model.json').json()
        model = self.client.get('/assets/wake/hey-adam.tflite').content
        worker = self.client.get('/assets/wake/worker.js').content
        self.assertTrue(config['wake_word'])
        self.assertEqual(config['wake_model'], manifest['model_id'])
        self.assertEqual(hashlib.sha256(model).hexdigest(), manifest['sha256'])
        self.assertIn(manifest['sha256'].encode(), worker)

    def test_certificate_download_never_serves_a_private_key(self):
        path = self.app.state.auth.directory/'kiosk-ca.crt'
        self.assertEqual(self.client.get('/api/kiosk/certificate').status_code,404)
        path.write_bytes(b'-----BEGIN PRIVATE KEY-----\nfixture')
        self.assertEqual(self.client.get('/api/kiosk/certificate').status_code,503)
        path.write_bytes(b'-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----')
        result = self.client.get('/api/kiosk/certificate')
        self.assertEqual(result.status_code,200)
        self.assertIn('ADAM-Kiosk-CA.crt',result.headers['content-disposition'])
        self.client.post('/api/auth/logout')
        self.assertEqual(self.client.get('/api/kiosk/certificate').status_code,401)

    def test_ipad_profile_wraps_only_public_root_and_keeps_identity(self):
        url = '/api/kiosk/ADAM-Kiosk.mobileconfig'
        path = self.app.state.auth.directory/'kiosk-ca.crt'
        self.assertEqual(self.client.get(url).status_code,404)
        # Synthetic DER bytes exercise the wrapper without any household certificate.
        raw = b'-----BEGIN CERTIFICATE-----\nZml4dHVyZQ==\n-----END CERTIFICATE-----\n'
        path.write_bytes(raw)
        response = self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers['content-type'],'application/x-apple-aspen-config')
        self.assertIn('ADAM-Kiosk.mobileconfig',response.headers['content-disposition'])
        self.assertEqual(response.headers['cache-control'],'no-store')
        profile = plistlib.loads(response.content)
        self.assertEqual(profile['PayloadType'],'Configuration')
        self.assertFalse(profile['PayloadRemovalDisallowed'])
        self.assertEqual(len(profile['PayloadContent']),1)
        root = profile['PayloadContent'][0]
        self.assertEqual(root['PayloadType'],'com.apple.security.root')
        self.assertEqual(root['PayloadContent'],b'fixture')
        self.assertEqual(self.client.get(url).content,response.content)
        self.assertEqual(path.read_bytes(),raw)
        path.write_bytes(b'-----BEGIN PRIVATE KEY-----\nfixture')
        self.assertEqual(self.client.get(url).status_code,503)
        path.write_bytes(b'-----BEGIN CERTIFICATE-----\nnot valid base64\n-----END CERTIFICATE-----')
        self.assertEqual(self.client.get(url).status_code,503)
        path.write_bytes(raw)
        self.client.post('/api/account/wall-display')
        self.assertEqual(self.client.get(url).status_code,403)
        self.client.post('/api/auth/logout')
        self.assertEqual(self.client.get(url).status_code,401)

    def test_timer_speaker_and_interrupted_restart(self):
        fleet = self.configure('set a timer for five minutes')
        key, _ = self.send(); result = self.finished(key)
        self.assertIn('Choose a speaker', result['reply']['text'])
        key, _ = self.send(**{'X-Speaker-ID':self.unit['id']}); result = self.finished(key)
        self.assertEqual(len(fleet.timers.list_timers()),1)
        self.assertEqual(fleet.state.pages(),[])
        with patch.object(fleet.jobs,'submit'):
            key, _ = self.send()
        with fleet.kiosk.lock: fleet.kiosk.entries.clear()
        self.assertEqual(self.send(key)[1].json()['status'],'unknown')
        self.assertEqual(len(fleet.timers.list_timers()),1)
