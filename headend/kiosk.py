"""Explicit browser voice commands. Microphone audio is never archived.

The browser submits one bounded utterance with a durable request ID. Only this
authenticated path dispatches its transcript; diagnostic uploads stay inert.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import plistlib
import re
import ssl
import threading
import time
import uuid
from urllib.parse import urlsplit

import numpy as np
from fastapi import HTTPException, Request
from fastapi.responses import Response

from .clips import parse_wav, wav_bytes
from .session import Trigger
from .kiosk_cameras import KioskCameras
from .reply_stream import SentenceStream

MAX_AUDIO = 480044  # 15 seconds, 16 kHz, mono PCM WAV


class KioskReplyStream(SentenceStream):
    buffered = True

    def __init__(self, kiosk, entry, synthesize, valid):
        super().__init__(entry, synthesize, kiosk.fleet.playback_pcm, valid)
        self.kiosk = kiosk

    @property
    def published(self):
        return bool(self.entry['audio_parts'])

    def publish(self, pcm, text, final):
        with self.kiosk.lock:
            self._check()
            if pcm:
                self.entry['audio_parts'].append(pcm)
            self.entry['audio_ready'] = final

    def finish(self, result):
        try:
            return super().finish(result)
        except Exception:
            # Preserve the readable answer. The kiosk can use whole-reply
            # synthesis only if no sentence was offered to the browser.
            return result


class KioskCommands:
    def __init__(self, fleet):
        self.fleet = fleet
        self.entries = {}
        self.attempts = {}
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='kiosk-command')
        self.cameras = KioskCameras(fleet.state, fleet.router)
        with fleet.state.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS kiosk_commands
                (id TEXT PRIMARY KEY, owner TEXT NOT NULL, fingerprint TEXT NOT NULL,
                 created REAL NOT NULL, result TEXT)''')
            db.execute('CREATE INDEX IF NOT EXISTS kiosk_commands_recent ON kiosk_commands(created DESC, id)')
        fleet.router.add_api_route('/api/kiosk', self.settings, methods=['GET'])
        fleet.router.add_api_route('/api/kiosk/certificate', self.certificate, methods=['GET'])
        fleet.router.add_api_route('/api/kiosk/ADAM-Kiosk.mobileconfig', self.certificate_profile, methods=['GET'])
        fleet.router.add_api_route('/api/kiosk/commands/{request_id}', self.submit, methods=['POST'], status_code=202)
        fleet.router.add_api_route('/api/kiosk/commands/{request_id}', self.get, methods=['GET'])
        fleet.router.add_api_route('/api/kiosk/commands/{request_id}/audio', self.audio, methods=['GET'])

    def close(self):
        self.stopping.set()
        self.pool.shutdown(wait=True, cancel_futures=False)

    def identity(self, request):
        user = self.fleet.state.identity(request.cookies.get('voice_session'))
        if not user:
            raise HTTPException(401, 'Sign in to ADAM.')
        if user['role'] != 'admin' or user['wall_display'] or user['must_change_password']:
            raise HTTPException(403, 'Kiosk voice currently requires a regular administrator session.')
        return user['session_id']

    @staticmethod
    def valid_id(value):
        if not re.fullmatch(r'[a-f0-9]{32}', value):
            raise HTTPException(422, 'Use a 32-character request ID.')

    def settings(self, request: Request):
        self.identity(request)
        manifest = Path(__file__).parent/'web/dist/wake/model.json'
        try:
            model_id = json.loads(manifest.read_bytes())['model_id']
        except (OSError, ValueError, KeyError, TypeError):
            model_id = None
        return dict(mode='tap-and-wake', max_seconds=15, wake_word=bool(model_id),
                    wake_model=model_id or 'unavailable',
                    certificate_available=(self.fleet.state.directory/'kiosk-ca.crt').is_file(),
                    https_url=f'https://{urlsplit(self.fleet.url).hostname}:8443/kiosk',
                    speakers=[dict(id=u['id'], name=u['name'], online=u['online']) for u in self.fleet.state.units()])

    def certificate_bytes(self):
        path = self.fleet.state.directory/'kiosk-ca.crt'
        if not path.is_file() or path.stat().st_size > 65536:
            raise HTTPException(404, 'The kiosk HTTPS certificate is not installed yet.')
        raw = path.read_bytes()
        if not raw.startswith(b'-----BEGIN CERTIFICATE-----') or b'PRIVATE KEY' in raw:
            raise HTTPException(503, 'The kiosk certificate is unavailable.')
        return raw

    def certificate(self, request: Request):
        self.identity(request)
        raw = self.certificate_bytes()
        return Response(raw, media_type='application/x-x509-ca-cert', headers={
            'Content-Disposition':'attachment; filename="ADAM-Kiosk-CA.crt"', 'Cache-Control':'no-store'})

    def certificate_profile(self, request: Request):
        self.identity(request)
        try:
            der = ssl.PEM_cert_to_DER_cert(self.certificate_bytes().decode('ascii'))
        except (ValueError, UnicodeError):
            raise HTTPException(503, 'The kiosk certificate is unavailable.') from None
        # Stable identifiers avoid duplicate profiles when downloaded again.
        # This profile installs only the existing public root, with no enrollment,
        # device restrictions, private keys, or changes to the CA itself.
        fingerprint = hashlib.sha256(der).hexdigest()
        identifier = 'org.adam.kiosk.ca.' + fingerprint
        profile = dict(PayloadType='Configuration', PayloadVersion=1,
            PayloadIdentifier=identifier,
            PayloadUUID=str(uuid.uuid5(uuid.NAMESPACE_URL, identifier)),
            PayloadDisplayName='ADAM Kiosk Certificate', PayloadOrganization='ADAM',
            PayloadDescription='Installs the local ADAM HTTPS certificate. After installation, enable Caddy Local Authority in Certificate Trust Settings.',
            PayloadRemovalDisallowed=False,
            PayloadContent=[dict(PayloadType='com.apple.security.root', PayloadVersion=1,
                PayloadIdentifier=identifier+'.root',
                PayloadUUID=str(uuid.uuid5(uuid.NAMESPACE_URL, identifier+'.root')),
                PayloadDisplayName='ADAM Kiosk HTTPS Root',
                PayloadCertificateFileName='ADAM-Kiosk-CA.cer', PayloadContent=der)])
        return Response(plistlib.dumps(profile), media_type='application/x-apple-aspen-config', headers={
            'Content-Disposition':'attachment; filename="ADAM-Kiosk.mobileconfig"', 'Cache-Control':'no-store'})

    def lookup(self, request_id, owner):
        self.valid_id(request_id)
        with self.fleet.state.db() as db:
            row = db.execute('SELECT * FROM kiosk_commands WHERE id=? AND owner=?', (request_id, owner)).fetchone()
        if row is None:
            raise HTTPException(404, 'Voice command not found.')
        return row

    @staticmethod
    def snapshot(entry):
        result = {key: entry[key] for key in ('id', 'status', 'text', 'reply', 'audio_ready')}
        if 'audio_parts' in entry:
            result['part_count'] = len(entry['audio_parts'])
        return result

    def recent_sessions(self):
        """Text-only administrator history; never expose session ownership or audio."""
        with self.lock:
            with self.fleet.state.db() as db:
                rows = db.execute('SELECT id,created,result FROM kiosk_commands ORDER BY created DESC,id LIMIT 100').fetchall()
            sessions = []
            for row in rows:
                entry = self.entries.get(row['id'])
                saved = entry if entry is not None else json.loads(row['result'] or '{}')
                reply = saved.get('reply') or {}
                sessions.append(dict(
                    id='kiosk-'+row['id'], source='kiosk', unit_id=None,
                    trigger='browser', started=row['created'],
                    status=saved.get('status', 'unknown'), text=saved.get('text', ''),
                    reply={key: reply[key] for key in ('status', 'text', 'error', 'delivery_error') if key in reply}
                    if saved else dict(status='unknown', text='ADAM restarted before saving the result. The command will not be repeated.')))
            return sessions

    def result(self, request_id, owner):
        row = self.lookup(request_id, owner)
        with self.lock:
            entry = self.entries.get(request_id)
            if entry:
                return self.snapshot(entry)
        if row['result']:
            return dict(json.loads(row['result']), audio_ready=False, part_count=0)
        return dict(id=request_id, status='unknown', text='', audio_ready=False, reply=dict(
            status='unknown', text='ADAM restarted before saving the result. Check the device or timer; this command will not be repeated.'))

    def get(self, request_id: str, request: Request):
        return self.result(request_id, self.identity(request))

    def audio(self, request_id: str, request: Request, part: int | None = None):
        self.lookup(request_id, self.identity(request))
        with self.lock:
            entry = self.entries.get(request_id) or {}
            parts = entry.get('audio_parts', ())
            if part is not None:
                if not 0 <= part < len(parts):
                    raise HTTPException(404, 'Reply part unavailable.')
                pcm = parts[part]
            elif parts and entry['audio_ready']:
                pcm = b''.join(parts)
            else:
                pcm = None
            raw = wav_bytes(16000, np.frombuffer(pcm, dtype='<i2')) if pcm else entry.get('audio')
        if not raw:
            raise HTTPException(404, 'Reply audio is no longer available. The text result is still available.')
        return Response(raw, media_type='audio/wav', headers={'Cache-Control': 'no-store'})

    async def submit(self, request_id: str, request: Request):
        owner = self.identity(request)
        self.valid_id(request_id)
        context = request.headers.get('x-context-id', '')
        self.valid_id(context)
        unit_id = request.headers.get('x-speaker-id') or None
        if unit_id and unit_id not in {u['id'] for u in self.fleet.state.units()}:
            raise HTTPException(404, 'Speaker not found.')
        if request.headers.get('content-type', '').split(';')[0] != 'audio/wav':
            raise HTTPException(415, 'Send a mono 16 kHz PCM WAV.')

        async def read():
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > MAX_AUDIO:
                    raise HTTPException(413, 'Speak for at most 15 seconds.')
                raw.extend(chunk)
            return bytes(raw)
        try:
            raw = await asyncio.wait_for(read(), timeout=15)
        except asyncio.TimeoutError:
            raise HTTPException(408, 'Audio upload timed out.') from None
        rate, samples = await asyncio.to_thread(parse_wav, raw)
        if rate != 16000 or samples.shape[1] != 1 or len(samples) < 1600:
            raise HTTPException(422, 'Use 0.1–15 seconds of mono 16 kHz PCM audio.')
        fingerprint = hashlib.sha256(raw + f'{context}:{unit_id}'.encode()).hexdigest()
        token = request.cookies.get('voice_session')
        with self.lock:
            with self.fleet.state.db() as db:
                old = db.execute('SELECT owner,fingerprint FROM kiosk_commands WHERE id=?', (request_id,)).fetchone()
            if old:
                if old['owner'] != owner:
                    raise HTTPException(404, 'Voice command not found.')
                if old['fingerprint'] != fingerprint:
                    raise HTTPException(409, 'This request ID belongs to different audio or settings.')
                return self.result(request_id, owner)
            working = [e for e in self.entries.values() if e['status'] in ('transcribing', 'working', 'speaking')]
            if len(working) >= 2 or any(e['owner'] == owner for e in working):
                raise HTTPException(429, 'Wait for the current voice command to finish.')
            now = time.monotonic()
            self.attempts = {k: [t for t in v if now-t < 60] for k, v in self.attempts.items() if v and now-v[-1] < 60}
            attempts = self.attempts.setdefault(owner, [])
            if len(attempts) >= 12:
                raise HTTPException(429, 'Please wait a minute before sending more voice commands.')
            attempts.append(now)
            for key, value in list(self.entries.items()):
                if value not in working and (now-value['created'] > 900 or len(self.entries) >= 32):
                    del self.entries[key]
            with self.fleet.state.db() as db:
                db.execute('INSERT INTO kiosk_commands(id,owner,fingerprint,created) VALUES(?,?,?,?)',
                           (request_id, owner, fingerprint, time.time()))
            entry = dict(id=request_id, owner=owner, created=now, status='transcribing', text='',
                         unit_id=unit_id, trigger='text', speak_reply=False, started=time.time(),
                         context_key=f'kiosk:{owner}:{context}:{unit_id or "none"}',
                         reply=dict(status='working', text=''), audio_ready=False)
            if request.headers.get('x-kiosk-early-audio') == '1':
                entry['audio_parts'] = []
            self.entries[request_id] = entry
            try:
                # TOUCH means STT only. This explicit command callback owns dispatch.
                self.fleet.jobs.submit(None, raw, 1, False, allow_queue=True, trigger=Trigger.TOUCH,
                    on_done=lambda job: self.pool.submit(self.process, entry, job, token))
            except Exception:
                self.finish(entry, 'error', dict(status='error', text='Speech recognition could not start. No command was sent.'))
            return self.snapshot(entry)

    def finish(self, entry, status, reply):
        with self.lock:
            entry.update(status=status, reply=reply)
            with self.fleet.state.db() as db:
                db.execute('UPDATE kiosk_commands SET result=? WHERE id=?',
                           (json.dumps(self.snapshot(entry)), entry['id']))

    def start_reply(self, entry, valid):
        synthesize = self.fleet.queries.sentence_synthesizer(self.fleet.queries.settings().voice_id)
        if synthesize:
            return KioskReplyStream(self, entry, synthesize,
                lambda: valid() and not self.stopping.is_set() and entry['status'] == 'working')

    def process(self, entry, job, token):
        if job['status'] != 'done' or not job.get('text', '').strip():
            text = 'I did not hear any speech. Tap to try again.' if job['status'] in ('done', 'no_speech') else 'Speech recognition failed. No command was sent.'
            self.finish(entry, 'error', dict(status='error', text=text))
            return
        user = self.fleet.state.identity(token)
        if self.stopping.is_set() or not user or user['session_id'] != entry['owner'] or user['role'] != 'admin' or user['wall_display'] or user['must_change_password']:
            self.finish(entry, 'error', dict(status='error', text='Your session ended. No command was sent.'))
            return
        with self.lock:
            entry.update(status='working', text=job['text'])
        try:
            self.fleet.dispatch_command(entry, job)
            deadline = time.monotonic() + 90
            while entry['reply'].get('status') == 'working':
                if self.stopping.wait(.05) or time.monotonic() > deadline:
                    self.finish(entry, 'unknown', dict(status='unknown', text='The reply took too long. Check the device or timer before trying again. The command was not repeated.'))
                    return
            reply = dict(entry['reply'])
        except Exception:
            self.finish(entry, 'unknown', dict(status='unknown', text='The command result is unavailable. Check the device or timer before trying again. The command was not repeated.'))
            return
        if entry.get('audio_parts'):
            if not entry['audio_ready']:
                reply['delivery_error'] = 'The spoken reply was interrupted.'
        elif reply.get('text'):
            with self.lock:
                entry['status'] = 'speaking'
            try:
                voice_id = reply.get('voice_id') or self.fleet.queries.settings().voice_id
                pcm = (self.fleet.voices.synthesize(reply['text'], voice_id) if voice_id
                       else self.fleet.speech.synthesize(reply['text']))
                pcm = self.fleet.playback_pcm(pcm)
                with self.lock:
                    entry.update(audio=wav_bytes(16000, np.frombuffer(pcm, dtype='<i2')), audio_ready=True)
            except Exception:
                reply['delivery_error'] = 'The spoken reply is unavailable. Read the answer below. The command was not repeated.'
        self.finish(entry, 'done', reply)
