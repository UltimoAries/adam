"""Local family accounts. Session permissions are resolved from the user on every request."""
import hashlib
import hmac
import re
import secrets
import sqlite3

from fastapi import HTTPException

PUBLIC_FIELDS = 'id,username,role,enabled,must_change_password,stay_signed_in'
ROLES = ('admin', 'controller', 'viewer')
WALL_SESSION_SECONDS = 30 * 86400
REGULAR_SESSION_SECONDS = 12 * 3600
PERSISTENT_COOKIE_SECONDS = 365 * 86400


def public_user(row):
    return dict(id=row['id'], username=row['username'], role=row['role'],
                enabled=bool(row['enabled']), must_change_password=bool(row['must_change_password']),
                stay_signed_in=bool(row['stay_signed_in']))


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)


def validate_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError('Use a password of 12-128 characters.')


def validate_username(username):
    if not isinstance(username, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{3,40}', username):
        raise ValueError('Use 3-40 letters, numbers, dots, underscores or hyphens for the username.')


class Accounts:
    def migrate_accounts(self):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            columns = {r['name'] for r in db.execute('PRAGMA table_info(account)')}
            for name, definition in [('role', "TEXT NOT NULL DEFAULT 'admin'"),
                                     ('enabled', 'INTEGER NOT NULL DEFAULT 1'),
                                     ('must_change_password', 'INTEGER NOT NULL DEFAULT 0'),
                                     ('stay_signed_in', 'INTEGER NOT NULL DEFAULT 0')]:
                if name not in columns:
                    db.execute(f'ALTER TABLE account ADD COLUMN {name} {definition}')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS account_username ON account(username COLLATE NOCASE)')
            columns = {r['name'] for r in db.execute('PRAGMA table_info(logins)')}
            for name, definition in [('user_id', 'INTEGER NOT NULL DEFAULT 1'), ('id', 'TEXT'),
                                     ('created', 'REAL NOT NULL DEFAULT 0'), ('last_seen', 'REAL NOT NULL DEFAULT 0'),
                                     ('agent', "TEXT NOT NULL DEFAULT ''"), ('kind', "TEXT NOT NULL DEFAULT 'browser'")]:
                if name not in columns:
                    db.execute(f'ALTER TABLE logins ADD COLUMN {name} {definition}')
            for row in db.execute('SELECT token FROM logins WHERE id IS NULL').fetchall():
                db.execute('UPDATE logins SET id=? WHERE token=?', (secrets.token_hex(16), row['token']))
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS login_id ON logins(id)')

    def configured(self):
        with self.db() as db:
            return db.execute('SELECT 1 FROM account').fetchone() is not None

    def setup(self, username, password):
        validate_username(username); validate_password(password)
        salt = secrets.token_bytes(16); digest = password_hash(password, salt)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM account').fetchone():
                raise ValueError('An administrator account already exists')
            db.execute('INSERT INTO account(id,username,salt,digest) VALUES(1,?,?,?)', (username, salt, digest))

    def login(self, username, password, agent=''):
        with self.db() as db:
            account = db.execute('SELECT * FROM account WHERE username=? COLLATE NOCASE', (username,)).fetchone()
        candidate = password_hash(password, account['salt'] if account else b'0'*16)
        if not account or not hmac.compare_digest(candidate, account['digest']) or not account['enabled']:
            return None
        token = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            # A password reset/disable racing a login must not restore access.
            current = db.execute('SELECT * FROM account WHERE id=?', (account['id'],)).fetchone()
            if not current or not current['enabled'] or current['digest'] != account['digest'] or current['role'] != account['role']:
                return None
            # Zero denotes an explicitly persistent browser login. Temporary
            # password sessions always retain the standard time limit.
            persistent = current['stay_signed_in'] and not current['must_change_password']
            expires = 0 if persistent else self.clock()+REGULAR_SESSION_SECONDS
            db.execute('DELETE FROM logins WHERE expires>0 AND expires<=?', (self.clock(),))
            db.execute('INSERT INTO logins(token,expires,user_id,id,created,last_seen,agent) VALUES(?,?,?,?,?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(), expires, account['id'],
                        secrets.token_hex(16), self.clock(), self.clock(), agent[:240]))
        return token

    def identity(self, token):
        if not token:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.db() as db:
            row = db.execute('''SELECT a.*,l.id AS session_id,l.kind,l.expires FROM account a JOIN logins l ON a.id=l.user_id
                                WHERE l.token=? AND (l.expires>? OR
                                  (l.expires=0 AND l.kind='browser' AND a.stay_signed_in=1))
                                  AND a.enabled=1''', (digest, self.clock())).fetchone()
            if not row:
                return None
            db.execute('UPDATE logins SET last_seen=? WHERE token=? AND last_seen<?', (self.clock(), digest, self.clock()-60))
            wall = row['kind'] == 'wall'
            if wall and row['expires'] < self.clock()+WALL_SESSION_SECONDS-86400:
                db.execute('UPDATE logins SET expires=? WHERE token=?', (self.clock()+WALL_SESSION_SECONDS, digest))
            user = dict(public_user(row), session_id=row['session_id'], wall_display=wall,
                        persistent_session=not wall and row['expires']==0)
            if wall:
                # Long-lived display sessions never inherit administrative capabilities.
                user['role'] = 'viewer' if row['role'] == 'viewer' else 'controller'
            return user

    def enable_wall_display(self, token):
        digest = hashlib.sha256((token or '').encode()).hexdigest()
        replacement = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''SELECT a.*,l.agent FROM account a JOIN logins l ON a.id=l.user_id
                                WHERE l.token=? AND (l.expires>? OR
                                  (l.expires=0 AND l.kind='browser' AND a.stay_signed_in=1))
                                  AND a.enabled=1''', (digest, self.clock())).fetchone()
            if not row:
                raise HTTPException(401, 'Sign in to ADAM.')
            if row['must_change_password']:
                raise HTTPException(403, 'Change your temporary password first.')
            db.execute('DELETE FROM logins WHERE token=?', (digest,))
            db.execute('''INSERT INTO logins(token,expires,user_id,id,created,last_seen,agent,kind)
                           VALUES(?,?,?,?,?,?,?,'wall')''',
                       (hashlib.sha256(replacement.encode()).hexdigest(), self.clock()+WALL_SESSION_SECONDS,
                        row['id'], secrets.token_hex(16), self.clock(), self.clock(), row['agent']))
        return replacement

    def authenticated(self, token):
        return self.identity(token) is not None

    def logout(self, token):
        with self.db() as db:
            db.execute('DELETE FROM logins WHERE token=?', (hashlib.sha256((token or '').encode()).hexdigest(),))

    @staticmethod
    def require_admin(db, actor):
        row = db.execute('SELECT * FROM account WHERE id=?', (actor,)).fetchone()
        if not row or not row['enabled'] or row['role'] != 'admin' or row['must_change_password']:
            raise HTTPException(403, 'Administrator access is required.')

    def users(self):
        with self.db() as db:
            return [public_user(r) for r in db.execute('SELECT '+PUBLIC_FIELDS+' FROM account ORDER BY username COLLATE NOCASE')]

    def create_user(self, actor, username, password, role):
        validate_username(username); validate_password(password)
        if role not in ROLES:
            raise ValueError('Choose Administrator, Controller, or Viewer.')
        salt = secrets.token_bytes(16); digest = password_hash(password, salt)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE'); self.require_admin(db, actor)
            if db.execute('SELECT count(*) FROM account').fetchone()[0] >= 100:
                raise ValueError('This instance supports up to 100 accounts.')
            try:
                cursor = db.execute('''INSERT INTO account(username,salt,digest,role,enabled,must_change_password)
                                       VALUES(?,?,?,?,1,1)''', (username, salt, digest, role))
            except sqlite3.IntegrityError:
                raise ValueError('That username is already in use.') from None
            return public_user(db.execute('SELECT * FROM account WHERE id=?', (cursor.lastrowid,)).fetchone())

    def edit_user(self, actor, user_id, username, role, enabled, stay_signed_in=None):
        validate_username(username)
        if role not in ROLES or type(enabled) is not bool or (stay_signed_in is not None and type(stay_signed_in) is not bool):
            raise ValueError('Choose a valid role and account status.')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE'); self.require_admin(db, actor)
            row = db.execute('SELECT * FROM account WHERE id=?', (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, 'Account not found.')
            if actor == user_id and (role != 'admin' or not enabled):
                raise ValueError('Another administrator must change your role or disable your account.')
            self.protect_last_admin(db, row, role == 'admin' and enabled)
            persistent = bool(row['stay_signed_in']) if stay_signed_in is None else stay_signed_in
            try:
                db.execute('UPDATE account SET username=?,role=?,enabled=?,stay_signed_in=? WHERE id=?',
                           (username, role, int(enabled), int(persistent), user_id))
            except sqlite3.IntegrityError:
                raise ValueError('That username is already in use.') from None
            if role != row['role'] or not enabled or username != row['username']:
                db.execute('DELETE FROM logins WHERE user_id=?', (user_id,))
            elif persistent != bool(row['stay_signed_in']):
                if persistent and not row['must_change_password']:
                    # Upgrade only currently valid sessions; never restore expired ones.
                    db.execute("UPDATE logins SET expires=0 WHERE user_id=? AND kind='browser' AND expires>?",
                               (user_id, self.clock()))
                else:
                    db.execute("UPDATE logins SET expires=? WHERE user_id=? AND kind='browser' AND expires=0",
                               (self.clock()+REGULAR_SESSION_SECONDS, user_id))
            return public_user(db.execute('SELECT * FROM account WHERE id=?', (user_id,)).fetchone())

    @staticmethod
    def protect_last_admin(db, row, remains_admin=False):
        if row['role'] == 'admin' and row['enabled'] and not remains_admin:
            if db.execute("SELECT count(*) FROM account WHERE role='admin' AND enabled=1").fetchone()[0] <= 1:
                raise ValueError('Keep at least one enabled administrator.')

    def delete_user(self, actor, user_id):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE'); self.require_admin(db, actor)
            row = db.execute('SELECT * FROM account WHERE id=?', (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, 'Account not found.')
            if actor == user_id:
                raise ValueError('You cannot delete your own account.')
            self.protect_last_admin(db, row)
            db.execute('DELETE FROM logins WHERE user_id=?', (user_id,))
            db.execute('DELETE FROM account WHERE id=?', (user_id,))

    def change_password(self, user_id, password, current_password=None, actor=None):
        validate_password(password)
        salt = secrets.token_bytes(16); digest = password_hash(password, salt)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if actor is not None:
                self.require_admin(db, actor)
                if actor == user_id:
                    raise ValueError('Use Change my password for your own account.')
            row = db.execute('SELECT * FROM account WHERE id=?', (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, 'Account not found.')
            if actor is None:
                if not isinstance(current_password, str) or not 1 <= len(current_password) <= 128 or not hmac.compare_digest(password_hash(current_password, row['salt']), row['digest']):
                    raise ValueError('The current password is incorrect.')
                if hmac.compare_digest(password_hash(password, row['salt']), row['digest']):
                    raise ValueError('Choose a different password.')
            db.execute('UPDATE account SET salt=?,digest=?,must_change_password=? WHERE id=?', (salt, digest, int(actor is not None), user_id))
            db.execute('DELETE FROM logins WHERE user_id=?', (user_id,))

    def user_sessions(self, user_id, current):
        with self.db() as db:
            return [dict(id=r['id'], created=r['created'], last_seen=r['last_seen'], expires=r['expires'],
                         agent=r['agent'], current=r['id'] == current, wall_display=r['kind']=='wall')
                    for r in db.execute('SELECT * FROM logins WHERE user_id=? AND (expires=0 OR expires>?) ORDER BY last_seen DESC', (user_id, self.clock()))]

    def revoke_sessions(self, user_id, session_id=None):
        with self.db() as db:
            if session_id is None:
                db.execute('DELETE FROM logins WHERE user_id=?', (user_id,))
            else:
                db.execute('DELETE FROM logins WHERE user_id=? AND id=?', (user_id, session_id))
