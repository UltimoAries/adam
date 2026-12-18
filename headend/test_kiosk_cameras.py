"""Camera allowlists, stream isolation, revocation and bounded relay behavior."""
import asyncio
from contextlib import asynccontextmanager, ExitStack
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from starlette.websockets import WebSocketDisconnect

from . import test_fleet
from .kiosk_cameras import DirectConnect


class KioskCameraTests(unittest.TestCase):
    setUp = test_fleet.FleetTests.setUp
    tearDown = test_fleet.FleetTests.tearDown

    def configure(self):
        self.cameras = self.app.state.fleet.kiosk.cameras
        self.config = dict(frigate_url='http://192.168.1.50:5000', cameras=[dict(
            id='front-door', name='Front door', stream='door_sub', detail_stream='door_main')])
        self.cameras.path.write_text(json.dumps(self.config))
        self.opens, self.sent, self.closed = [], [], []
        owner = self

        @asynccontextmanager
        async def connect(url, **kwargs):
            owner.opens.append((url, kwargs))
            class Socket:
                count = 0
                async def send(self, message):
                    owner.sent.append(json.loads(message))
                async def recv(self):
                    self.count += 1
                    if self.count == 1:
                        return json.dumps(dict(type='mse', value='video/mp4; codecs="avc1.640029"'))
                    if self.count == 2:
                        return b'fixture-video'
                    await asyncio.Future()
            try:
                yield Socket()
            finally:
                owner.closed.append(url)
        self.cameras.connect = connect

    def stream(self, suffix='', origin='http://testserver'):
        return self.client.websocket_connect('/api/kiosk/cameras/front-door/stream'+suffix,
                                             headers={'Origin': origin} if origin is not None else {})

    def frames(self, ws):
        self.assertEqual(ws.receive_json(), dict(type='mse', value='video/mp4; codecs="avc1.640029"'))
        self.assertEqual(ws.receive_bytes(), b'fixture-video')

    def test_catalog_omits_private_routes_and_streams_have_fixed_video_request(self):
        self.configure()
        self.assertEqual(self.client.get('/api/kiosk/cameras').json(), dict(cameras=[dict(id='front-door', name='Front door', detail=True)]))
        for suffix, name in [('', 'door_sub'), ('?quality=detail', 'door_main')]:
            with self.stream(suffix) as ws:
                self.frames(ws)
        self.assertEqual([row[0] for row in self.opens], ['ws://192.168.1.50:5000/live/mse/api/ws?src='+n for n in ('door_sub','door_main')])
        self.assertTrue(all(r['type']=='mse' and 'mp4a' not in r['value'] for r in self.sent))
        self.assertTrue(all(r[1]['proxy'] is None and r[1]['max_queue']==4 for r in self.opens))
        self.assertEqual(len(self.closed), 2)
        self.assertEqual(self.cameras.active, {})

    def test_origin_allowlist_and_authentication_before_upstream_connection(self):
        self.configure()
        for origin in (None, 'http://evil.invalid', 'https://testserver', 'http://testserver/path', 'http://[invalid'):
            with self.assertRaises(WebSocketDisconnect):
                with self.stream(origin=origin): pass
        for path in ('/api/kiosk/cameras/missing/stream', '/api/kiosk/cameras/front-door/stream?quality=arbitrary'):
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(path, headers={'Origin':'http://testserver'}): pass
        self.client.post('/api/auth/logout')
        self.assertEqual(self.client.get('/api/kiosk/cameras').status_code, 401)
        with self.assertRaises(WebSocketDisconnect):
            with self.stream(): pass
        self.assertEqual(self.opens, [])

    def test_wall_and_nonadmin_sessions_cannot_view_cameras(self):
        self.configure()
        self.client.post('/api/account/wall-display')
        self.assertEqual(self.client.get('/api/kiosk/cameras').status_code, 403)
        with self.assertRaises(WebSocketDisconnect):
            with self.stream(): pass
        self.client.post('/api/auth/logout')
        self.client.post('/api/auth/login', json=dict(username='admin',password='test-only-password-123'))
        self.client.post('/api/users',json=dict(username='viewer',password='test-only-password-123',role='viewer'))
        self.client.post('/api/auth/logout')
        self.client.post('/api/auth/login',json=dict(username='viewer',password='test-only-password-123'))
        self.assertEqual(self.client.get('/api/kiosk/cameras').status_code,403)
        with self.assertRaises(WebSocketDisconnect):
            with self.stream(): pass
        self.assertEqual(self.opens, [])

    def test_logout_revokes_live_stream_and_frees_slot(self):
        self.configure()
        with patch('headend.kiosk_cameras.AUTH_INTERVAL', .01):
            with self.stream() as ws:
                self.frames(ws)
                self.client.post('/api/auth/logout')
                self.assertEqual(ws.receive(), dict(type='websocket.close', code=1008, reason=''))
        self.assertEqual(self.cameras.active, {})
        self.assertEqual(len(self.closed), 1)

    def test_configuration_change_ends_existing_stream(self):
        self.configure()
        with patch('headend.kiosk_cameras.AUTH_INTERVAL', .01):
            with self.stream() as ws:
                self.frames(ws)
                self.cameras.path.unlink()
                self.assertEqual(ws.receive()['code'], 1012)
        self.assertEqual(self.cameras.active, {})

    def test_browser_cannot_forward_commands_to_go2rtc(self):
        self.configure()
        with self.stream() as ws:
            self.frames(ws)
            ws.send_json(dict(type='webrtc/offer', value='arbitrary'))
            self.assertEqual(ws.receive()['code'], 1008)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]['type'], 'mse')

    def test_owner_limit_and_upstream_error_are_bounded_and_private(self):
        self.configure()
        with ExitStack() as stack:
            sessions = []
            for _ in range(4):
                ws = stack.enter_context(self.stream())
                sessions.append(ws)
                self.frames(ws)
            with self.stream() as ws:
                self.assertEqual(ws.receive()['code'], 1013)
            self.assertEqual(len(self.opens), 4)
            for ws in sessions:
                ws.close()
            for ws in sessions:
                self.assertEqual(ws.receive()['code'], 1000)
        self.assertEqual(self.cameras.active, {})
        @asynccontextmanager
        async def fail(*args, **kwargs):
            raise RuntimeError('private upstream credential must never reach the browser')
            yield
        self.cameras.connect=fail
        with self.stream() as ws:
            self.assertEqual(ws.receive(), dict(type='websocket.close',code=1011,reason=''))
        self.assertEqual(self.cameras.active, {})

    def test_invalid_config_is_inert_and_no_redirects(self):
        self.configure()
        for url in ('http://127.0.0.1:5000','http://169.254.169.254','http://frigate.local',
                    'http://user:secret@192.168.1.50','http://192.168.1.50/other','http://192.168.1.50?url=x'):
            self.cameras.path.write_text(json.dumps(dict(self.config, frigate_url=url)))
            self.assertEqual(self.client.get('/api/kiosk/cameras').json(), dict(cameras=[]))
        self.config['cameras'][0]['stream']='door&src=private'
        self.cameras.path.write_text(json.dumps(self.config))
        self.assertIsNone(self.cameras.config())
        self.cameras.path.write_text('x'*16385)
        self.assertIsNone(self.cameras.config())
        failure=RuntimeError('redirect')
        self.assertIs(DirectConnect.process_redirect(None, failure), failure)

    def test_handler_cancellation_closes_upstream_and_releases_slot(self):
        self.configure()
        token=self.client.cookies.get('voice_session')
        async def check():
            ready=asyncio.Event()
            class Socket:
                cookies={'voice_session':token}
                headers={'origin':'http://testserver','host':'testserver'}
                url=SimpleNamespace(scheme='ws')
                query_params={}
                async def accept(self): pass
                async def close(self,**kwargs): pass
                async def receive(self): await asyncio.Future()
                async def send_json(self,packet): ready.set()
                async def send_bytes(self,packet): pass
            task=asyncio.create_task(self.cameras.stream(Socket(),'front-door'))
            await asyncio.wait_for(ready.wait(),2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(self.cameras.active,{})
            self.assertEqual(len(self.closed),1)
        asyncio.run(check())


if __name__ == '__main__':
    unittest.main()
