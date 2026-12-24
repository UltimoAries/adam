import asyncio
import json
import struct
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import Mock

import httpx
import numpy as np
from fastapi.testclient import TestClient

from .acoustics import ComparisonLog, levels
from .server import create_app
from .stt import Transcript


def recording(manual=False):
    # One loud cue, a quiet room and speech 20 dB above it.
    samples = np.full(160000 if manual else 64000, 100, dtype='<i2')
    start = 64000 if manual else 20000
    samples[start:start+8000] = -1000
    samples[32000:34200] = -32768
    return samples.tobytes()


class TestAcousticLevels(unittest.TestCase):
    def test_cue_exclusion_and_short_or_silent_history(self):
        for manual in (True, False):
            result = levels(recording(manual), 2000, 1600 if manual else None)
            self.assertEqual(result, dict(level=-30.3, noise=-50.3, peak=-30.3, margin=20, clipped=0))
        self.assertEqual(levels(bytes(64000), 0), {})
        self.assertIsNone(levels(bytes(64000), 1000)['noise'])
        self.assertIsNone(levels(bytes(64000), 2000)['margin'])
        self.assertEqual(levels(np.full(32000, -32768, dtype='<i2').tobytes(), 2000)['clipped'], 24000)


class TestRecognizer:
    def transcribe(self, utterance):
        return Transcript(utterance.session_id, 'Hey Adam, what time is it?')


class TestSpeakerComparison(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app = create_app(directory.name, provider_factory=TestRecognizer, testing=True, auth_required=True)
        self.client = self.enterContext(TestClient(app))
        self.fleet = app.state.fleet
        self.fleet.dispatch_command = Mock()
        self.now = 100
        self.fleet.acoustics.clock = lambda: self.now
        self.assertEqual(self.client.get('/api/acoustics').status_code, 401)
        self.assertEqual(self.client.post('/api/acoustics', json={}).status_code, 401)
        self.client.post('/api/auth/setup', json={'username': 'admin', 'password': 'test-only-password-123'})
        self.units = [self.client.post('/api/units', json={'name': name}).json() for name in ('A', 'B', 'C')]
        self.pair = [unit['id'] for unit in self.units[:2]]
        for i in range(3):
            self.poll(i)

    def poll(self, i, model='fixture', busy=0):
        unit = self.units[i]
        response = self.client.get('/api/units/'+unit['id']+'/poll',
                                   params={'wake_model': model, 'busy': busy, 'firmware': 'v35-185'},
                                   headers={'Authorization': 'Bearer '+unit['token']})
        return response.json()['type']

    def upload(self, i, trigger):
        unit = self.units[i]
        raw = recording(trigger == 'touch')
        frames = len(raw)//640
        data = b''.join(struct.pack('<I', n)+raw[n*640:(n+1)*640] for n in range(frames))
        headers = {'Authorization': 'Bearer '+unit['token'], 'X-Trigger': trigger,
                   'X-Audio-Preroll-Ms': '2000', 'X-Session-ID': uuid.uuid4().hex, 'X-Audio-Frames': str(frames)}
        if trigger == 'wake':
            headers.update({'X-Wake-Model': 'fixture', 'X-Audio-Mode': 'silence-v1'})
            data += struct.pack('<IIB635x', 0xffffffff, frames, 1)
        return '/api/units/'+unit['id']+'/audio', headers, data

    def stream(self, i, trigger='wake', incomplete=False):
        path, headers, data = self.upload(i, trigger)
        response = self.client.post(path, headers=headers, content=data[:-1] if incomplete else data)
        self.assertEqual(response.status_code, 400 if incomplete else 202, response.text)
        return headers['X-Session-ID']

    def start(self, mode='wake', pair=None, expected=201, series=None):
        response = self.client.post('/api/acoustics', json={'units': pair or self.pair, 'mode': mode, 'series': series})
        self.assertEqual(response.status_code, expected, response.text)
        if expected == 201:
            self.url = '/api/acoustics/'+response.json()['id']
            return response.json()

    def status(self):
        return self.client.get(self.url).json()

    def results(self):
        for _ in range(100):
            snapshot = self.status()
            if snapshot['phase'] == 'done':
                return snapshot['rows']
            time.sleep(.01)
        self.fail(snapshot)

    def test_real_wake_and_confirmed_miss_are_scoped_to_selected_units(self):
        self.assertEqual(self.start()['phase'], 'quiet')
        self.start(expected=409)
        self.assertEqual(self.client.post('/api/units/'+self.pair[0]+'/listen').status_code, 409)
        self.now += 3
        self.assertEqual(self.status()['phase'], 'speak')
        self.stream(0)
        self.stream(2)
        self.now += 5.2
        self.poll(1)
        a, b = self.results()
        self.assertEqual((a['status'], a['matched'], a['margin']), ('wake', True, 20))
        self.assertEqual(b['status'], 'miss')
        self.assertEqual(self.fleet.dispatch_command.call_count, 1)
        self.assertEqual(self.fleet.dispatch_command.call_args.args[0]['unit_id'], self.units[2]['id'])
        self.stream(1)
        self.assertEqual(self.fleet.dispatch_command.call_count, 2)

    def test_listen_is_once_per_speaker_and_waits_for_both(self):
        self.assertEqual(self.start('pickup')['phase'], 'connecting')
        self.assertEqual(self.poll(0), 'listen')
        self.assertEqual(self.poll(0), 'idle')
        self.assertEqual(self.poll(2), 'idle')
        self.assertEqual(self.poll(1), 'listen')
        async def pair_upload():
            transport = httpx.ASGITransport(app=self.client.app)
            async with httpx.AsyncClient(transport=transport, base_url='http://testserver',
                                         cookies=dict(self.client.cookies)) as client:
                started, release = [asyncio.Event(), asyncio.Event()], asyncio.Event()

                async def send(i):
                    path, headers, data = self.upload(i, 'touch')
                    async def chunks():
                        started[i].set()
                        await release.wait()
                        yield data
                    result = await client.post(path, headers=headers, content=chunks())
                    self.assertEqual(result.status_code, 202, result.text)

                async with asyncio.timeout(5), asyncio.TaskGroup() as group:
                    group.create_task(send(0))
                    await started[0].wait()
                    self.assertEqual((await client.get(self.url)).json()['phase'], 'connecting')
                    self.now += .2
                    group.create_task(send(1))
                    await started[1].wait()
                    self.assertEqual((await client.get(self.url)).json()['phase'], 'quiet')
                    self.now += 2
                    self.assertEqual((await client.get(self.url)).json()['phase'], 'speak')
                    release.set()

        self.client.portal.call(pair_upload)
        self.assertEqual([(row['status'],row['margin']) for row in self.results()], [('pickup',20)]*2)
        self.fleet.dispatch_command.assert_not_called()

    def test_disabled_offline_busy_duplicate_and_invalid_attempts(self):
        self.start(pair=self.pair[:1]*2, expected=400)
        self.poll(1, model='disabled')
        self.start(expected=409)
        self.poll(1, busy=1)
        self.start(expected=409)
        self.poll(1)
        self.start()
        self.now += 3
        self.stream(0, incomplete=True)
        self.now += 9
        self.assertEqual([r['status'] for r in self.results()], ['invalid', 'invalid'])
        self.start(expected=409)
        self.fleet.dispatch_command.assert_not_called()

    def test_cancel_and_expiry_leave_no_queued_listens(self):
        self.start('pickup')
        self.client.delete(self.url)
        self.assertEqual(self.poll(0), 'idle')
        self.start('pickup')
        self.now += 6
        self.assertEqual(self.poll(0), 'idle')
        self.assertEqual(self.results()[0]['status'], 'invalid')
        self.assertEqual(self.poll(1), 'idle')
        self.start(pair=self.pair[:1])
        self.stream(0)
        self.assertEqual(self.results()[0]['status'], 'invalid')
        self.fleet.dispatch_command.assert_not_called()

    def test_cancelling_while_transcribing_never_releases_a_live_command(self):
        started, release, done = threading.Event(), threading.Event(), threading.Event()

        class SlowRecognizer:
            def transcribe(self, utterance):
                started.set()
                release.wait(5)
                return Transcript(utterance.session_id, 'Hey Adam, turn on the lights')

        self.fleet.jobs.factory = SlowRecognizer
        original = self.fleet.transcription_done

        def finish(entry, job):
            original(entry, job)
            done.set()

        self.fleet.transcription_done = finish
        self.start(pair=self.pair[:1])
        self.now += 3
        try:
            self.stream(0)
            self.assertTrue(started.wait(2))
            self.client.delete(self.url)
            self.now += 60
        finally:
            release.set()
        self.assertTrue(done.wait(2))
        self.fleet.dispatch_command.assert_not_called()

    def test_two_idle_speakers_can_both_miss_without_audio(self):
        self.start()
        self.now += 8.1
        for i in (0, 1):
            self.assertEqual(self.poll(i), 'idle')
        rows = self.results()
        self.assertEqual([r['status'] for r in rows], ['miss', 'miss'])
        self.assertFalse(any('level' in r for r in rows))
        self.assertFalse(self.fleet.sessions)

    def test_installation_mapping(self):
        path = self.fleet.state.directory/'acoustic-mounts.json'
        path.write_text(json.dumps({self.pair[0]: 'V4', self.pair[1]: 'V5'}))
        speakers = self.client.get('/api/acoustics').json()
        self.assertEqual([row['mount'] for row in speakers], ['V4', 'V5', None])
        self.assertNotIn('token', speakers[0])

    def test_phone_steps_require_two_speakers_and_valid_schedule(self):
        data = dict(run=uuid.uuid4().hex, step=1, repeats=1, position='12 ft', left='V4', sample='built-in')
        self.start('pickup', self.pair[:1], 400, data)
        self.start('wake', series=data, expected=400)
        self.start('wake', series={**data, 'step': 7}, expected=400)
        self.start('pickup', series=data)
        self.assertEqual(self.client.post(self.url+'/save').status_code, 409)
        self.client.delete(self.url)
        self.assertEqual(self.client.post(self.url+'/save').status_code, 409)
        self.assertEqual(self.client.get('/api/acoustics/results').json(), [])
        self.client.post('/api/auth/logout')
        self.assertEqual(self.client.get('/api/acoustics/results').status_code, 401)
        self.assertEqual(self.client.post(self.url+'/save').status_code, 401)

    def test_acknowledged_pairs_survive_restart_without_transcripts_or_audio(self):
        step = dict(run=uuid.uuid4().hex, step=5, repeats=3, position='8 ft', left='V5', sample='phone file')
        self.assertEqual(self.start(series=step)['gain_db'], -6)
        self.now += 3
        self.stream(1)
        self.now += 5.3
        self.poll(0)
        self.assertEqual([r['status'] for r in self.results()], ['miss','wake'])
        self.assertEqual(self.client.get('/api/acoustics/results').json(), [])
        saved = self.client.post(self.url+'/save').json()
        self.assertEqual(self.client.post(self.url+'/save').json(), saved)
        self.assertEqual(ComparisonLog(self.fleet.state).recent(), [saved])
        self.assertEqual(saved['left'], 'V5')
        self.assertEqual([r['mount'] for r in saved['rows']], ['V4','V5'])
        self.assertTrue(saved['rows'][1]['matched'])
        self.assertNotIn('text', saved['rows'][1])
        self.assertNotIn('clip_id', saved['rows'][1])
        self.fleet.dispatch_command.assert_not_called()

    def test_phone_retention_keeps_latest_twenty_runs(self):
        for _ in range(21):
            data = dict(run=uuid.uuid4().hex, step=6, repeats=1, position='', left='V4', sample='built-in')
            self.assertEqual(self.start(series=data)['gain_db'], -12)
            self.now += 8.1
            self.poll(0)
            self.poll(1)
            self.results()
            self.assertEqual(self.client.post(self.url+'/save').status_code, 200)
        saved = self.client.get('/api/acoustics/results').json()
        self.assertEqual(len(saved), 20)
        self.assertEqual(saved[-1]['run'], data['run'])
