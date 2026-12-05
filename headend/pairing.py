"""Short-lived touchscreen enrollment; credentials never appear in URLs or logs."""
import hashlib
import ipaddress
import json
import re
import secrets
import threading
import time
import uuid

from fastapi import HTTPException, Request


def lan_address(url):
    match = re.fullmatch(r'http://([0-9.]+):8765', url)
    try:
        address = ipaddress.IPv4Address(match[1] if match else '')
    except ValueError:
        raise ValueError('Use the head-end LAN address, for example http://192.168.1.50:8765') from None
    if not any(address in ipaddress.ip_network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise ValueError('Use a private LAN IPv4 address for the head-end')
    return str(address)


def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


class Pairing:
    lifetime = 300

    def __init__(self, state):
        self.state = state
        self.lock = threading.Lock()
        self.attempts = []
        with state.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS pairing_codes (
                id TEXT PRIMARY KEY, code_hash TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
                expires REAL NOT NULL, claim_hash TEXT, unit_id TEXT)''')

    def create(self, name, url):
        ip = lan_address(url)
        name = name.strip()
        if not 1 <= len(name) <= 48:
            raise ValueError('Device name must contain 1–48 characters')
        now = self.state.clock()
        with self.state.db() as db:
            db.execute('DELETE FROM pairing_codes WHERE expires<=?', (now,))
            if db.execute('SELECT count(*) FROM units').fetchone()[0] >= 32:
                raise ValueError('This prototype supports up to 32 registered units')
            # Keep consumed codes briefly so a lost response can be retried safely.
            if db.execute('SELECT count(*) FROM pairing_codes WHERE unit_id IS NOT NULL').fetchone()[0] >= 32:
                raise HTTPException(429, 'Wait five minutes before pairing another speaker')
            db.execute('DELETE FROM pairing_codes WHERE unit_id IS NULL')
            while True:
                code = f'{secrets.randbelow(100000000):08d}'
                if not db.execute('SELECT 1 FROM pairing_codes WHERE code_hash=?', (digest(code),)).fetchone():
                    break
            pairing_id = uuid.uuid4().hex
            db.execute('INSERT INTO pairing_codes(id,code_hash,name,expires) VALUES (?,?,?,?)',
                       (pairing_id, digest(code), name, now + self.lifetime))
        return dict(id=pairing_id, code=code, ip=ip, expires=now+self.lifetime)

    def status(self, pairing_id):
        with self.state.db() as db:
            row = db.execute('SELECT expires,unit_id FROM pairing_codes WHERE id=?', (pairing_id,)).fetchone()
        if not row or row['expires'] <= self.state.clock():
            return dict(status='expired')
        return dict(status='paired' if row['unit_id'] else 'waiting')

    def cancel(self, pairing_id):
        with self.state.db() as db:
            db.execute('DELETE FROM pairing_codes WHERE id=? AND unit_id IS NULL', (pairing_id,))
        return dict(cancelled=True)

    def limit(self, peer):
        now = time.monotonic()
        with self.lock:
            self.attempts = [(t, p) for t, p in self.attempts if now-t < 60]
            if len(self.attempts) >= 30 or sum(p == peer for _, p in self.attempts) >= 6:
                raise HTTPException(429, 'Too many pairing attempts; wait one minute')
            self.attempts.append((now, peer))

    def claim(self, code, claim_id):
        # The device generates a secret 128-bit nonce. Derivation lets the same
        # device recover a lost reply without storing a plaintext bearer token.
        token = digest('ADAM touchscreen pairing v1:' + code + ':' + claim_id)
        now = self.state.clock()
        with self.state.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM pairing_codes WHERE expires<=?', (now,))
            row = db.execute('SELECT * FROM pairing_codes WHERE code_hash=?', (digest(code),)).fetchone()
            if not row or (row['claim_hash'] and row['claim_hash'] != digest(claim_id)):
                raise HTTPException(400, 'Code expired, already used, or incorrect')
            if row['unit_id']:
                return dict(id=row['unit_id'], token=token)
            if db.execute('SELECT count(*) FROM units').fetchone()[0] >= 32:
                raise HTTPException(409, 'The head-end has reached its speaker limit')
            unit_id = uuid.uuid4().hex[:16]
            db.execute('INSERT INTO units(id,name,token) VALUES (?,?,?)', (unit_id, row['name'], digest(token)))
            db.execute('UPDATE pairing_codes SET claim_hash=?,unit_id=? WHERE id=?',
                       (digest(claim_id), unit_id, row['id']))
        return dict(id=unit_id, token=token)


def add_pairing_routes(router, state, advertised_url):
    pairing = Pairing(state)

    def administrator(request):
        if not state.authenticated(request.cookies.get('voice_session')):
            raise HTTPException(401, 'Sign in to the head-end.')

    async def payload(request, maximum):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > maximum:
                raise HTTPException(413, 'Pairing request is too large')
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            raise HTTPException(400, 'Invalid pairing request') from None
        if not isinstance(value, dict):
            raise HTTPException(400, 'Invalid pairing request')
        return value

    @router.post('/api/pairing/codes', status_code=201)
    async def create(request: Request):
        administrator(request)
        value = await payload(request, 512)
        name, url = value.get('name'), value.get('url', advertised_url)
        if not isinstance(name, str) or not isinstance(url, str):
            raise HTTPException(400, 'Enter a speaker name and head-end LAN address')
        return pairing.create(name, url)

    @router.get('/api/pairing/codes/{pairing_id}')
    async def status(pairing_id: str, request: Request):
        administrator(request)
        return pairing.status(pairing_id)

    @router.delete('/api/pairing/codes/{pairing_id}')
    async def cancel(pairing_id: str, request: Request):
        administrator(request)
        return pairing.cancel(pairing_id)

    @router.post('/api/pairing/claim')
    async def claim(request: Request):
        pairing.limit(request.client.host)
        value = await payload(request, 256)
        code, claim_id = value.get('code'), value.get('claim_id')
        if (not isinstance(code, str) or not re.fullmatch(r'[0-9]{8}', code)
                or not isinstance(claim_id, str) or not re.fullmatch(r'[a-f0-9]{32}', claim_id)):
            raise HTTPException(400, 'Invalid pairing request')
        return pairing.claim(code, claim_id)

    return pairing
