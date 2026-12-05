"""Model host routing and bounded capability checks; local Piper output."""
import asyncio
import math
import threading
import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, SecretStr, field_validator

from .conversation import ConversationSettings
from .model_catalog import bounded_body, catalog_json, catalog_models
from .model_services import ServiceProfile, ServiceSettings


class GPUFailover:
    def __init__(self, clock=time.monotonic):
        self.clock, self.until = clock, 0
        self.lock = threading.Lock()

    def remaining(self):
        with self.lock:
            return max(0, math.ceil(self.until-self.clock()))

    def fail(self, seconds):
        with self.lock:
            self.until = max(self.until, self.clock()+seconds)

    def reset(self):
        with self.lock:
            self.until = 0


class HostProbe(BaseModel):
    model_config = ConfigDict(extra='forbid')
    # Keep the legacy field accepted for existing clients and stored scripts.
    gpu_url: str = Field(default='http://model-host.local', max_length=250,
                         validation_alias=AliasChoices('host_url', 'gpu_url'))
    speech_port: int = Field(default=8000, ge=1, le=65535)
    conversation_port: int = Field(default=11434, ge=1, le=65535)
    stt_model: str = Field(default='', max_length=200)
    conversation_model: str = Field(default='adam:latest', min_length=1, max_length=150)
    api_key: SecretStr = Field(default_factory=lambda:SecretStr(''), max_length=512)
    clear_key: bool = False

    @field_validator('gpu_url')
    @classmethod
    def host(cls, value):
        value = ConversationSettings(remote_url=value).remote_url
        if urlsplit(value).port is not None:
            raise ValueError('Set service ports in advanced settings')
        return value


class ProcessingSettings(HostProbe):
    mode: Literal['local', 'prefer_remote', 'conversation_only'] = 'local'
    conversation_enabled: bool = True
    followup_listening: bool = True
    interrupt_replies: bool = True
    stt_timeout: float = Field(default=3, ge=1, le=30, allow_inf_nan=False)
    conversation_timeout: float = Field(default=6, ge=1, le=30, allow_inf_nan=False)
    cooldown_seconds: int = Field(default=30, ge=5, le=300)


class ProcessingService:
    def __init__(self, speech, conversation):
        self.speech, self.conversation = speech, conversation
        self.failover = GPUFailover()
        speech.gpu_failover = conversation.gpu_failover = self.failover

    def public(self):
        with self.speech.lock, self.conversation.lock:
            stt, chat = self.speech.settings.stt, self.conversation.options
            conversation_only = stt.mode == 'local' and chat.mode == 'prefer_remote'
            parsed = urlsplit(chat.remote_url if conversation_only else stt.url or chat.remote_url)
            chat_address = urlsplit(chat.remote_url)
            common = stt.mode == chat.mode and (not stt.url or
                (parsed.scheme, parsed.hostname) == (chat_address.scheme, chat_address.hostname))
            mode = 'conversation_only' if conversation_only else stt.mode if common else 'custom'
            if stt.mode == chat.mode == 'local':
                mode = 'local'
            hostname = parsed.hostname or 'model-host.local'
            if ':' in hostname:
                hostname = '['+hostname+']'
            host_url = parsed.scheme+'://'+hostname
            return dict(mode=mode, host_url=host_url,
                gpu_url=host_url, speech_port=urlsplit(stt.url).port or 8000,
                conversation_port=urlsplit(chat.remote_url).port or 11434,
                stt_model=stt.model, conversation_model=chat.remote_model,
                has_key=bool(stt.api_key), conversation_enabled=chat.enabled, followup_listening=chat.followup_listening, interrupt_replies=chat.interrupt_replies,
                stt_timeout=stt.timeout_seconds, conversation_timeout=chat.remote_timeout_seconds,
                cooldown_seconds=stt.cooldown_seconds,
                retry_in_seconds=self.failover.remaining(),
                stt_provider=self.speech.runtime.get('stt',{}).get('last_provider'),
                conversation_provider=self.conversation.last_provider,
                local_stt_model='base.en', local_conversation_model=chat.local_model,
                voice_provider='local', stt_mode=stt.mode, conversation_mode=chat.mode)

    async def capabilities(self, options):
        """Ask existing model APIs for metadata; never load a model or change routing."""
        speech_url = options.gpu_url+':'+str(options.speech_port)+'/v1'
        chat_url = options.gpu_url+':'+str(options.conversation_port)

        async def speech():
            try:
                profile = ServiceProfile(url=speech_url, api_key=options.api_key.get_secret_value(),
                                         clear_key=options.clear_key)
                models = (await self.speech.catalog('stt', profile))['models']
                return dict(status='available', models=models,
                            selected_installed=any(m['id'] == options.stt_model for m in models))
            except HTTPException as exc:
                return dict(status='unavailable', models=[], detail=exc.detail)

        async def conversation():
            try:
                data = await catalog_json(chat_url+'/api/tags', self.conversation.transport)
                models = catalog_models(data, 'conversation')['models']
                wanted = options.conversation_model
                if ':' not in wanted.rsplit('/', 1)[-1]:
                    wanted += ':latest'
                selected = next((row for row in data['models'] if isinstance(row, dict) and row.get('name') == wanted), {})
                reported = selected.get('capabilities', [])
                capabilities = [c for c in ('completion', 'vision', 'tools', 'thinking', 'embedding')
                                if isinstance(reported, list) and c in reported]
                result = dict(status='available', models=models, selected_installed=bool(selected),
                              selected_loaded=None, capabilities=capabilities)
                try:
                    loaded = await catalog_json(chat_url+'/api/ps', self.conversation.transport)
                    rows = loaded.get('models')
                    if isinstance(rows, list) and len(rows) <= 1000:
                        result['selected_loaded'] = any(isinstance(row, dict) and
                            (row.get('name') == wanted or (selected.get('digest') and row.get('digest') == selected['digest'])) for row in rows)
                except HTTPException:
                    pass  # Model listing can work even if loaded-state metadata is unavailable.
                return result
            except HTTPException as exc:
                return dict(status='unavailable', models=[], detail=exc.detail,
                            selected_loaded=None, capabilities=[])

        stt, chat = await asyncio.gather(speech(), conversation())
        recommended = ('prefer_remote' if stt['models'] else 'conversation_only') if chat['models'] else None
        return dict(host_url=options.gpu_url, stt=stt, conversation=chat, recommended_mode=recommended)

    def save(self, options):
        with self.speech.lock, self.conversation.lock:
            old = self.speech.settings
            speech_url = options.gpu_url+':'+str(options.speech_port)+'/v1'
            key = '' if options.clear_key else options.api_key.get_secret_value() or (
                old.stt.api_key if speech_url == old.stt.url else '')
            stt = ServiceProfile(mode='prefer_remote' if options.mode == 'prefer_remote' else 'local', url=speech_url, model=options.stt_model,
                api_key=key, timeout_seconds=options.stt_timeout, cooldown_seconds=options.cooldown_seconds)
            speech = ServiceSettings(stt=stt, tts=old.tts.model_copy(update={'mode':'local'}))
            chat = ConversationSettings.model_validate(dict(self.conversation.options.model_dump(),
                mode='local' if options.mode == 'local' else 'prefer_remote', enabled=options.conversation_enabled, followup_listening=options.followup_listening, interrupt_replies=options.interrupt_replies,
                remote_url=options.gpu_url+':'+str(options.conversation_port),
                remote_model=options.conversation_model, remote_timeout_seconds=options.conversation_timeout,
                cooldown_seconds=options.cooldown_seconds))
            # Both routes commit together. Failed validation/commit changes neither route.
            with self.speech.state.db() as db:
                db.execute('INSERT OR REPLACE INTO model_services VALUES(1,?)',(speech.model_dump_json(),))
                db.execute('INSERT OR REPLACE INTO conversation_settings VALUES(1,?)',(chat.model_dump_json(),))
            self.speech.settings = speech
            self.speech.generation += 1
            self.speech.runtime.clear()
            self.conversation.options = chat
            self.conversation.generation += 1
            self.conversation.retry_at, self.conversation.last_provider, self.conversation.last_error = 0, None, None
            self.conversation.availability, self.conversation.checked_at, self.conversation.next_probe = {}, None, 0
            self.failover.reset()
            return self.public()


def add_processing_routes(app, speech, conversation):
    service = ProcessingService(speech, conversation)
    app.state.processing = service

    @app.get('/api/processing/settings')
    def get_settings():
        return service.public()

    @app.post('/api/processing/capabilities')
    async def capabilities(request: Request):
        try:
            options = HostProbe.model_validate_json(await bounded_body(request))
        except ValueError:
            raise HTTPException(400, 'Enter a model host address without a port, valid service ports, and model names.') from None
        return await service.capabilities(options)

    @app.put('/api/processing/settings')
    async def save_settings(request: Request):
        try:
            options = ProcessingSettings.model_validate_json(await bounded_body(request))
            return await asyncio.to_thread(service.save, options)
        except ValueError:
            raise HTTPException(400, 'Choose a processing mode, model host address without a port, and valid service ports. Select a conversation model and, when using remote recognition, a speech model. Check the API key and timing values.') from None
