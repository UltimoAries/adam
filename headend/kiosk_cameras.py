"""Read-only, authenticated Frigate video relay for the kiosk.

Only locally configured streams can be opened. Browser messages are never
forwarded to go2rtc, and camera URLs/credentials never leave the server.
"""
import asyncio
import ipaddress
import json
import re
import threading
from urllib.parse import urlsplit

import anyio
from fastapi import HTTPException, Request, WebSocket
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import connect

AUTH_INTERVAL = 5
VIDEO_CODECS = 'avc1.42E01E,avc1.42E01F,avc1.640029,avc1.64002A,avc1.640033'


class Camera(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=r'^[a-z0-9_-]{1,48}$')
    name: str = Field(min_length=1, max_length=64)
    stream: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')
    detail_stream: str = Field(default='', pattern=r'^[a-zA-Z0-9_-]{0,64}$')


class CameraConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    frigate_url: str
    cameras: list[Camera] = Field(min_length=1, max_length=4)

    @field_validator('frigate_url')
    @classmethod
    def private_origin(cls, value):
        parsed = urlsplit(value)
        address = ipaddress.IPv4Address(parsed.hostname)
        if (parsed.scheme not in ('http', 'https') or parsed.username or parsed.password
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment
                or any(ord(c) <= 32 for c in value) or '\\' in value
                or not 1 <= (parsed.port or 80) <= 65535
                or not any(address in ipaddress.ip_network(n) for n in
                           ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))):
            raise ValueError('Use a private LAN HTTP(S) origin.')
        return value.rstrip('/')

    @model_validator(mode='after')
    def unique_ids(self):
        if len({camera.id for camera in self.cameras}) != len(self.cameras):
            raise ValueError('Camera IDs must be unique.')
        return self


class DirectConnect(connect):
    def process_redirect(self, exc):
        # Never follow an upstream redirect to an unconfigured host or path.
        return exc


class KioskCameras:
    def __init__(self, state, router):
        self.state = state
        self.path = state.directory/'kiosk-cameras.json'
        self.lock = threading.Lock()
        self.active = {}
        self.connect = DirectConnect
        router.add_api_route('/api/kiosk/cameras', self.catalog, methods=['GET'])
        router.add_api_websocket_route('/api/kiosk/cameras/{camera_id}/stream', self.stream)

    def identity(self, token):
        user = self.state.identity(token)
        return user if user and user['role'] == 'admin' and not user['wall_display'] and not user['must_change_password'] else None

    def config(self):
        try:
            if self.path.stat().st_size > 16384:
                return None
            return CameraConfig.model_validate_json(self.path.read_bytes())
        except (OSError, ValueError, TypeError):
            return None

    def catalog(self, request: Request):
        if not self.identity(request.cookies.get('voice_session')):
            raise HTTPException(403, 'Camera viewing requires an administrator session.')
        config = self.config()
        return dict(cameras=[dict(id=c.id, name=c.name, detail=bool(c.detail_stream)) for c in config.cameras] if config else [])

    async def stream(self, websocket: WebSocket, camera_id: str):
        token = websocket.cookies.get('voice_session')
        try:
            origin = urlsplit(websocket.headers.get('origin', ''))
        except ValueError:
            await websocket.close(code=1008)
            return
        scheme = 'https' if websocket.url.scheme == 'wss' else 'http'
        if (origin.scheme != scheme or origin.netloc != websocket.headers.get('host')
                or origin.path or origin.query or origin.fragment):
            await websocket.close(code=1008)
            return
        user = await asyncio.to_thread(self.identity, token)
        config = await asyncio.to_thread(self.config)
        camera = next((c for c in config.cameras if c.id == camera_id), None) if config else None
        quality = websocket.query_params.get('quality', 'overview')
        if not user or not camera or quality not in ('overview', 'detail'):
            await websocket.close(code=1008)
            return
        owner = user['session_id']
        with self.lock:
            available = sum(self.active.values()) < 8 and self.active.get(owner, 0) < 4
            if available:
                self.active[owner] = self.active.get(owner, 0) + 1
        if not available:
            await websocket.accept()
            await websocket.close(code=1013)
            return
        tasks = []
        try:
            await websocket.accept()
            name = camera.detail_stream if quality == 'detail' and camera.detail_stream else camera.stream
            base = config.frigate_url.replace('https://', 'wss://').replace('http://', 'ws://')

            async def relay():
                async with self.connect(base+'/live/mse/api/ws?src='+name, proxy=None,
                                        compression=None, open_timeout=5, close_timeout=1,
                                        max_size=2*1024*1024, max_queue=4) as upstream:
                    await upstream.send(json.dumps(dict(type='mse', value=VIDEO_CODECS)))
                    initialized = False
                    while True:
                        packet = await asyncio.wait_for(upstream.recv(), timeout=15)
                        if isinstance(packet, bytes):
                            if not initialized:
                                raise ValueError('Missing video format')
                            await asyncio.wait_for(websocket.send_bytes(packet), timeout=5)
                        else:
                            data = json.loads(packet)
                            mime = data.get('value', '')
                            if (initialized or data.get('type') != 'mse' or not isinstance(mime, str)
                                    or not re.fullmatch(r'video/mp4; codecs="avc1\.[a-fA-F0-9]{6}"', mime)):
                                raise ValueError('Video is unavailable')
                            await asyncio.wait_for(websocket.send_json(dict(type='mse', value=mime)), timeout=5)
                            initialized = True

            async def receive():
                message = await websocket.receive()
                return 1000 if message['type'] == 'websocket.disconnect' else 1008

            async def authorize():
                while True:
                    await asyncio.sleep(AUTH_INTERVAL)
                    current = await asyncio.to_thread(self.identity, token)
                    if not current or current['session_id'] != owner:
                        return 1008
                    if await asyncio.to_thread(self.config) != config:
                        return 1012

            tasks = [asyncio.create_task(fn()) for fn in (relay, receive, authorize)]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            code = 1000
            for task in done:
                try:
                    code = task.result() or code
                except Exception:
                    code = 1011  # Never disclose upstream URLs, errors, or credentials.
            await websocket.close(code=code)
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass
        finally:
            for task in tasks:
                task.cancel()
            try:
                # An ASGI disconnect/shutdown may cancel the handler again while
                # the upstream socket is closing. Still release the reserved slot.
                with anyio.CancelScope(shield=True):
                    await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                with self.lock:
                    self.active[owner] -= 1
                    if not self.active[owner]:
                        del self.active[owner]
