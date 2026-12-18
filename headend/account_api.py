"""Account settings and the bounded family device dashboard API."""
import asyncio
import time
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from .accounts import WALL_SESSION_SECONDS
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .home_assistant import DeviceAction, HomeAssistantUnavailable


class UserCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    username: str = Field(min_length=3, max_length=40)
    password: str = Field(min_length=12, max_length=128)
    role: Literal['admin', 'controller', 'viewer'] = 'viewer'


class UserEdit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    username: str = Field(min_length=3, max_length=40)
    role: Literal['admin', 'controller', 'viewer']
    enabled: bool
    stay_signed_in: bool | None = None


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    current_password: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=12, max_length=128)


class PasswordReset(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    password: str = Field(min_length=12, max_length=128)


class FamilyAction(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    action: Literal['on', 'off']


async def private_body(request, model):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 4096:
            raise HTTPException(413, 'Account request is too large.')
    try:
        return model.model_validate_json(raw)
    except (ValidationError, ValueError):
        # Never echo submitted passwords in validation responses.
        raise HTTPException(400, 'Check the fields. Usernames need 3-40 characters; new passwords need 12-128 characters.') from None


def member(request, admin=False):
    user = getattr(request.state, 'user', None)
    if not user:
        raise HTTPException(401, 'Sign in to ADAM.')
    if admin and (user['role'] != 'admin' or user['must_change_password']):
        raise HTTPException(403, 'Administrator access is required.')
    return user


def add_account_routes(router, state, service):
    password_attempts = {}

    @router.post('/api/account/wall-display')
    def enable_wall(request: Request):
        member(request)
        token = state.enable_wall_display(request.cookies.get('voice_session'))
        response = JSONResponse({'wall_display': True})
        response.set_cookie('voice_session', token, max_age=WALL_SESSION_SECONDS, httponly=True,
                            samesite='strict', secure=request.url.scheme=='https')
        return response

    @router.get('/api/account')
    def account(request: Request):
        user = member(request)
        return dict(user=user, sessions=state.user_sessions(user['id'], user['session_id']))

    @router.post('/api/account/password')
    async def password(request: Request):
        user = member(request)
        options = await private_body(request, PasswordChange)
        now = time.monotonic()
        attempts = [t for t in password_attempts.get(user['id'], []) if now-t < 60]
        if len(attempts) >= 8:
            raise HTTPException(429, 'Too many password attempts; wait one minute.')
        password_attempts[user['id']] = attempts+[now]
        await asyncio.to_thread(state.change_password, user['id'], options.password, options.current_password)
        password_attempts.pop(user['id'], None)
        return dict(message='Password changed. Sign in again with your new password.')

    @router.delete('/api/account/sessions/{session_id}')
    def revoke_own(request: Request, session_id: str):
        user = member(request)
        state.revoke_sessions(user['id'], session_id)
        return dict(ok=True)

    @router.get('/api/users')
    def users(request: Request):
        member(request, admin=True)
        return dict(users=state.users())

    @router.post('/api/users', status_code=201)
    async def create(request: Request):
        user = member(request, admin=True)
        options = await private_body(request, UserCreate)
        return await asyncio.to_thread(state.create_user, user['id'], options.username, options.password, options.role)

    @router.patch('/api/users/{user_id}')
    async def edit(request: Request, user_id: int):
        user = member(request, admin=True)
        options = await private_body(request, UserEdit)
        return await asyncio.to_thread(state.edit_user, user['id'], user_id, options.username, options.role, options.enabled, options.stay_signed_in)

    @router.delete('/api/users/{user_id}')
    def delete(request: Request, user_id: int):
        user = member(request, admin=True)
        state.delete_user(user['id'], user_id)
        return dict(ok=True)

    @router.post('/api/users/{user_id}/password')
    async def reset(request: Request, user_id: int):
        user = member(request, admin=True)
        options = await private_body(request, PasswordReset)
        await asyncio.to_thread(state.change_password, user_id, options.password, actor=user['id'])
        return dict(ok=True)

    @router.get('/api/users/{user_id}/sessions')
    def sessions(request: Request, user_id: int):
        user = member(request, admin=True)
        return dict(sessions=state.user_sessions(user_id, user['session_id']))

    @router.delete('/api/users/{user_id}/sessions')
    def revoke_all(request: Request, user_id: int):
        member(request, admin=True)
        state.revoke_sessions(user_id)
        return dict(ok=True)

    @router.delete('/api/users/{user_id}/sessions/{session_id}')
    def revoke_one(request: Request, user_id: int, session_id: str):
        member(request, admin=True)
        state.revoke_sessions(user_id, session_id)
        return dict(ok=True)

    @router.get('/api/family/devices')
    def family_devices(request: Request):
        user = member(request)
        view = service.inventory_view()
        stale = bool(view['error']) or not view['enabled'] or not view['last_refresh'] or time.time()-view['last_refresh'] > 90
        devices = []
        for row in view['devices']:
            if not row['imported'] or not row['enabled']:
                continue
            available = not stale and row['present'] and row['state'] not in ('unavailable', 'unknown')
            actions = [c['key'] for c in row.get('controls', []) if c['key'] in ('on', 'off')]
            devices.append(dict(entity_id=row['entity_id'], name=row['name'],
                                state=row['state'] if available else 'unavailable',
                                actions=actions if available and user['role'] in ('admin', 'controller') else []))
        return dict(devices=devices, last_refresh=view['last_refresh'], stale=stale,
                    message='Device status is unavailable or out of date.' if stale else '')

    @router.post('/api/family/devices/{entity_id}/actions')
    def family_action(request: Request, entity_id: str, options: FamilyAction):
        user = member(request)
        if user['role'] not in ('admin', 'controller') or user['must_change_password']:
            raise HTTPException(403, 'Controller or administrator access is required.')
        result = service.device_action(entity_id, DeviceAction(action=options.action))
        try:
            service.refresh_inventory()
        except (HomeAssistantUnavailable, ValueError):
            pass
        return {key: result[key] for key in ('status', 'text', 'state') if key in result}
