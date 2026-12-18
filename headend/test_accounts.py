"""Family-account migration, authorization boundaries, and credential lifecycle."""
import hashlib
import secrets
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from . import test_ha_inventory
from .accounts import password_hash
from .state import State

PASSWORD = 'family-test-password-123'
NEW_PASSWORD = 'family-new-password-456'


class AccountMigrationTests(unittest.TestCase):
    def test_legacy_admin_and_session_survive_idempotent_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            salt=secrets.token_bytes(16);token='existing-session-token'
            with sqlite3.connect(Path(directory)/'fleet.sqlite3') as db:
                db.executescript('CREATE TABLE account(id INTEGER PRIMARY KEY,username TEXT,salt BLOB,digest BLOB); CREATE TABLE logins(token TEXT PRIMARY KEY,expires REAL);')
                db.execute('INSERT INTO account VALUES(1,?,?,?)',('owner',salt,password_hash(PASSWORD,salt)))
                db.execute('INSERT INTO logins VALUES(?,?)',(hashlib.sha256(token.encode()).hexdigest(),time.time()+300))
            db.close()
            for _ in range(2):
                state=State(directory)
                self.assertEqual(state.identity(token)['role'],'admin')
                self.assertFalse(state.identity(token)['must_change_password'])
                self.assertTrue(state.login('OWNER',PASSWORD))
                self.assertEqual(len(state.users()),1)
            state.logout(token);self.assertFalse(state.authenticated(token))


class AccountTests(unittest.TestCase):
    setUp = test_ha_inventory.InventoryTests.setUp
    tearDown = test_ha_inventory.InventoryTests.tearDown
    refresh = test_ha_inventory.InventoryTests.refresh
    save = test_ha_inventory.InventoryTests.save

    def create(self, role='viewer', name='family'):
        response=self.client.post('/api/users',json=dict(username=name,password=PASSWORD,role=role))
        self.assertEqual(response.status_code,201,response.text)
        self.assertNotIn(PASSWORD,response.text)
        return response.json()

    def login(self, name='family', password=PASSWORD):
        client=TestClient(self.app)
        response=client.post('/api/auth/login',json=dict(username=name,password=password))
        self.assertEqual(response.status_code,200,response.text)
        return client

    def ready(self, role='viewer', name='family'):
        user=self.create(role,name)
        client=self.login(name)
        response=client.post('/api/account/password',json=dict(current_password=PASSWORD,password=NEW_PASSWORD))
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(client.get('/api/account').status_code,401)
        return user,self.login(name,NEW_PASSWORD)

    def test_stay_signed_in_survives_restart_and_renews_kiosk_cookie(self):
        user, tablet = self.ready('admin', 'tablet')
        state = self.app.state.auth
        token = tablet.cookies.get('voice_session')
        path = '/api/users/'+str(user['id'])
        update = dict(username='tablet',role='admin',enabled=True)
        self.assertFalse(user['stay_signed_in'])
        self.assertTrue(self.client.patch(path,json=dict(update,stay_signed_in=True)).json()['stay_signed_in'])
        self.assertTrue(self.client.patch(path,json=update).json()['stay_signed_in'])
        status = tablet.get('/api/auth/status')
        self.assertIn('Max-Age=31536000', status.headers['set-cookie'])
        self.assertTrue(status.json()['user']['persistent_session'])
        self.assertEqual(tablet.get('/api/account').json()['sessions'][0]['expires'], 0)
        later = state.clock()+400*86400
        restored = State(state.directory, clock=lambda:later)
        self.assertTrue(restored.identity(token)['persistent_session'])
        state.clock = lambda:later
        self.assertEqual(self.client.get('/api/account').status_code,401)
        self.assertEqual(tablet.get('/api/kiosk').status_code,200)
        self.assertEqual(tablet.get('/api/kiosk/cameras').status_code,200)
        second = TestClient(self.app,base_url='https://testserver')
        login = second.post('/api/auth/login',json=dict(username='tablet',password=NEW_PASSWORD))
        self.assertIn('Max-Age=31536000',login.headers['set-cookie'])
        self.assertIn('Secure',login.headers['set-cookie'])
        self.assertEqual(len(tablet.get('/api/account').json()['sessions']),2)
        tablet.post('/api/auth/logout')
        self.assertIsNone(restored.identity(token))
        self.assertEqual(second.get('/api/account').status_code,200)
        second.delete(path+'/sessions')
        self.assertEqual(second.get('/api/account').status_code,401)

    def test_opt_out_restores_expiry_without_reviving_old_or_changing_wall_sessions(self):
        user, tablet = self.ready('admin', 'tablet')
        state = self.app.state.auth
        expired = self.login('tablet', NEW_PASSWORD)
        wall = self.login('tablet', NEW_PASSWORD)
        wall.post('/api/account/wall-display')
        with state.db() as db:
            db.execute('UPDATE logins SET expires=? WHERE token=?',
                       (state.clock()-1,hashlib.sha256(expired.cookies.get('voice_session').encode()).hexdigest()))
        path='/api/users/'+str(user['id'])
        update=dict(username='tablet',role='admin',enabled=True)
        self.client.patch(path,json=dict(update,stay_signed_in=True))
        self.assertEqual(expired.get('/api/account').status_code,401)
        status=wall.get('/api/auth/status')
        self.assertTrue(status.json()['user']['wall_display'])
        self.assertIn('Max-Age=2592000',status.headers['set-cookie'])
        self.assertEqual(wall.get('/api/kiosk').status_code,403)
        self.assertTrue(tablet.get('/api/auth/status').json()['user']['persistent_session'])
        self.client.patch(path,json=dict(update,stay_signed_in=False))
        now=state.clock()
        state.clock=lambda:now+43201
        self.assertEqual(tablet.get('/api/account').status_code,401)
        self.assertTrue(wall.get('/api/auth/status').json()['authenticated'])

    def test_temporary_password_restricts_every_role_until_changed(self):
        for role in ('viewer','controller','admin'):
            with self.subTest(role=role):
                self.create(role,role+'_new')
                client=self.login(role+'_new')
                self.assertTrue(client.get('/api/auth/status').json()['user']['must_change_password'])
                self.assertEqual(client.get('/api/map/lights').status_code,403)
                self.assertEqual(client.get('/api/users').status_code,403)
                self.assertEqual(client.get('/devices',follow_redirects=False).headers['location'],'/account')
                self.assertEqual(client.post('/api/account/password',json=dict(current_password='wrong',password=NEW_PASSWORD)).status_code,400)
                self.assertEqual(client.post('/api/account/password',json=dict(current_password=PASSWORD,password=PASSWORD)).status_code,400)
                self.assertEqual(client.post('/api/account/password',json=dict(current_password=PASSWORD,password=NEW_PASSWORD)).status_code,200)
                self.assertEqual(client.get('/api/account').status_code,401)
                current=self.login(role+'_new',NEW_PASSWORD)
                self.assertFalse(current.get('/api/auth/status').json()['user']['must_change_password'])

    def test_viewer_monitors_but_cannot_change_devices_or_settings(self):
        _,client=self.ready()
        data=client.get('/api/family/devices')
        self.assertEqual(data.status_code,200,data.text)
        self.assertTrue(data.json()['devices'])
        self.assertTrue(all(not d['actions'] for d in data.json()['devices']))
        for forbidden in ('test-token','ha.local','salt','digest','spoken_names'):
            self.assertNotIn(forbidden,data.text)
        self.assertEqual(client.get('/api/map/lights').status_code,200)
        for path,method in [('/api/family/devices/light.lounge/actions','POST'),('/api/map/lights/light.lounge/actions','POST'),('/api/map/lights/light.lounge','PUT'),('/api/users','GET'),('/api/home-assistant/inventory','GET'),('/api/home-assistant/settings','GET'),('/api/commands/text','POST'),('/api/training/recordings','GET'),('/api/cameras','GET')]:
            self.assertEqual(client.request(method,path,json={'action':'on'}).status_code,403,(method,path))
        self.assertEqual(self.actions,[])

    def test_controller_on_off_only_and_no_alternate_control_paths(self):
        self.save('switch.lounge_led',imported=True,enabled=True)
        _,client=self.ready('controller')
        for entity in ('light.lounge','switch.lounge_led'):
            result=client.post('/api/family/devices/'+entity+'/actions',json={'action':'off' if entity.startswith('switch') else 'on'})
            self.assertEqual(result.status_code,200,result.text)
            self.assertNotIn('ha.local',result.text)
        self.assertEqual(len(self.actions),2)
        for body in ({'action':'brightness','value':25},{'action':'on','value':50},{'action':'unlock'}):
            self.assertEqual(client.post('/api/family/devices/light.lounge/actions',json=body).status_code,422)
        view=client.get('/api/map/lights').json()
        self.assertEqual(client.post('/api/map/lights/light.lounge/actions',json=dict(action='brightness',value=20,version=view['version'])).status_code,403)
        self.assertEqual(client.post('/api/map/lights/light.lounge/actions',json=dict(action='off',version=view['version'])).status_code,200)
        self.assertEqual(client.post('/api/home-assistant/inventory/light.lounge/actions',json={'action':'on'}).status_code,403)
        self.assertEqual(client.post('/api/commands/text',json={'text':'turn on lounge'}).status_code,403)
        self.assertEqual(client.put('/api/map/lights/light.lounge',json={'room_id':'living'}).status_code,403)

    def test_unimported_disabled_and_missing_devices_cannot_be_controlled(self):
        _,client=self.ready('controller')
        self.save('light.lounge',enabled=False)
        self.save('light.bedroom',imported=False)
        for entity in ('light.lounge','light.bedroom','light.not_real','switch.lounge_led'):
            self.assertEqual(client.post('/api/family/devices/'+entity+'/actions',json={'action':'on'}).status_code,409)
        ids={d['entity_id'] for d in client.get('/api/family/devices').json()['devices']}
        self.assertNotIn('light.lounge',ids);self.assertNotIn('light.bedroom',ids)
        self.assertEqual(self.actions,[])

    def test_every_non_family_api_defaults_to_admin_and_new_routes_are_denied(self):
        _,client=self.ready('controller')
        @self.app.get('/api/future-sensitive-feature')
        def future():return {'private':True}
        public={'/api/health','/api/auth/status','/api/auth/login','/api/auth/logout','/api/auth/setup'}
        family={'/api/map/lights','/api/map/background','/api/family/devices','/api/account','/api/account/password','/api/account/wall-display','/api/account/sessions/{session_id}'}
        actions={'/api/map/lights/{entity_id}/actions','/api/family/devices/{entity_id}/actions'}
        import re
        checked=0
        for path, operations in self.app.openapi()['paths'].items():
            if not path.startswith('/api/') or path in public|family|actions:continue
            # Device-only routes authenticate their own separate credentials.
            if path.startswith('/api/camera-worker/') or path=='/api/pairing/claim' or re.fullmatch(r'/api/units/\{unit_id\}/(?:poll|audio|pages/\{page_id\}/(?:audio|ack))',path):continue
            url=re.sub(r'\{[^}]+\}','1',path)
            for method in operations:
                self.assertEqual(client.request(method,url,json={}).status_code,403,(method,path));checked+=1
        self.assertGreater(checked,60)
        self.assertEqual(self.actions,[])

    def test_role_change_disable_reset_and_delete_revoke_access(self):
        user,client=self.ready('controller')
        update=dict(username='family',role='viewer',enabled=True)
        self.assertEqual(self.client.patch('/api/users/'+str(user['id']),json=update).status_code,200)
        self.assertEqual(client.get('/api/account').status_code,401)
        client=self.login(password=NEW_PASSWORD)
        update['enabled']=False
        self.assertEqual(self.client.patch('/api/users/'+str(user['id']),json=update).status_code,200)
        self.assertEqual(client.get('/api/account').status_code,401)
        self.assertEqual(client.post('/api/auth/login',json=dict(username='family',password=NEW_PASSWORD)).status_code,401)
        update['enabled']=True;self.client.patch('/api/users/'+str(user['id']),json=update)
        client=self.login(password=NEW_PASSWORD)
        self.assertEqual(self.client.post('/api/users/'+str(user['id'])+'/password',json={'password':PASSWORD}).status_code,200)
        self.assertEqual(client.get('/api/account').status_code,401)
        client=self.login()
        self.assertTrue(client.get('/api/account').json()['user']['must_change_password'])
        self.assertEqual(self.client.delete('/api/users/'+str(user['id'])).status_code,200)
        self.assertEqual(client.get('/api/account').status_code,401)

    def test_sessions_are_private_and_revoke_individually_or_all(self):
        user,first=self.ready();second=self.login(password=NEW_PASSWORD)
        other,other_client=self.ready(name='another')
        sessions=first.get('/api/account').json()['sessions']
        self.assertEqual(len(sessions),2)
        self.assertTrue(all(set(s)=={'id','created','last_seen','expires','agent','current','wall_display'} for s in sessions))
        sid=next(s['id'] for s in sessions if not s['current'])
        other_client.delete('/api/account/sessions/'+sid)
        self.assertEqual(second.get('/api/account').status_code,200)
        self.assertEqual(first.delete('/api/account/sessions/'+sid).status_code,200)
        self.assertEqual(second.get('/api/account').status_code,401)
        self.assertEqual(first.get('/api/account').status_code,200)
        self.client.delete('/api/users/'+str(user['id'])+'/sessions')
        self.assertEqual(first.get('/api/account').status_code,401)
        self.assertEqual(other_client.get('/api/account').status_code,200)

    def test_admin_self_protection_uniqueness_and_password_redaction(self):
        for changes in (dict(username='admin',role='viewer',enabled=True),dict(username='admin',role='admin',enabled=False)):
            self.assertEqual(self.client.patch('/api/users/1',json=changes).status_code,400)
        self.assertEqual(self.client.delete('/api/users/1').status_code,400)
        self.assertEqual(self.client.post('/api/users',json=dict(username='ADMIN',password=PASSWORD,role='viewer')).status_code,400)
        for endpoint,body in [('/api/users',dict(username='x',password=PASSWORD,role='god')),('/api/account/password',dict(current_password=PASSWORD,password='short')),('/api/auth/login',dict(username='x',password=PASSWORD))]:
            response=self.client.post(endpoint,json=body)
            self.assertEqual(response.status_code,400,response.text)
            self.assertNotIn(PASSWORD,response.text);self.assertNotIn('short',response.text)
        self.assertEqual(self.client.post('/api/users',content=b'x'*5000).status_code,413)
        self.assertEqual(self.client.post('/api/users',json=dict(username='cross-site',password=PASSWORD),headers={'Origin':'https://other.example'}).status_code,403)

    def test_stale_inventory_is_not_shown_as_current_or_controllable(self):
        _,client=self.ready('controller')
        self.service.last_refresh=time.time()-100
        data=client.get('/api/family/devices').json()
        self.assertTrue(data['stale'])
        self.assertTrue(all(d['state']=='unavailable' and not d['actions'] for d in data['devices']))

    def test_guest_cannot_access_account_data(self):
        guest=TestClient(self.app)
        for path in ('/api/users','/api/account','/api/family/devices','/api/map/lights'):
            self.assertEqual(guest.get(path).status_code,401)
        self.assertIsNone(guest.get('/api/auth/status').json()['user'])


class WallDisplayTests(unittest.TestCase):
    setUp = AccountTests.setUp
    tearDown = AccountTests.tearDown
    refresh = AccountTests.refresh
    save = AccountTests.save
    create = AccountTests.create
    login = AccountTests.login
    ready = AccountTests.ready
    def test_wall_admin_session_is_map_only_and_normal_session_is_preserved(self):
        wall=self.login('admin','test-only-password-123')
        old=wall.cookies.get('voice_session')
        result=wall.post('/api/account/wall-display',json={})
        self.assertEqual(result.status_code,200,result.text)
        self.assertIn('Max-Age=2592000',result.headers['set-cookie'])
        self.assertNotEqual(old,wall.cookies.get('voice_session'))
        self.assertFalse(self.app.state.auth.authenticated(old))
        identity=wall.get('/api/auth/status').json()['user']
        self.assertTrue(identity['wall_display']);self.assertEqual(identity['role'],'controller')
        self.assertEqual(self.client.get('/api/users').status_code,200)
        for path in ('/api/users','/api/account','/api/family/devices','/api/home-assistant/settings','/api/cameras'):
            self.assertEqual(wall.get(path).status_code,403,path)
        self.assertEqual(wall.post('/api/account/wall-display',json={}).status_code,403)
        self.assertEqual(wall.post('/api/account/password',json={'current_password':'test-only-password-123','password':NEW_PASSWORD}).status_code,403)
        view=wall.get('/api/map/lights').json()
        self.assertEqual(wall.post('/api/map/lights/light.lounge/actions',json={'action':'on','version':view['version']}).status_code,200)
        self.assertEqual(wall.post('/api/map/lights/light.lounge/actions',json={'action':'brightness','value':10,'version':view['version']}).status_code,403)
        self.assertEqual(wall.put('/api/map/lights/light.lounge',json={'room_id':'living'}).status_code,403)
        for path in ('/','/users','/account','/devices'):
            self.assertEqual(wall.get(path,follow_redirects=False).headers['location'],'/map?wall=1')
        sessions=self.client.get('/api/account').json()['sessions']
        session=next(s for s in sessions if s['wall_display'])
        self.assertEqual(self.client.delete('/api/users/1/sessions/'+session['id']).status_code,200)
        self.assertFalse(wall.get('/api/auth/status').json()['authenticated'])
        self.assertEqual(wall.get('/api/map/lights').status_code,401)

    def test_wall_session_renewal_does_not_extend_regular_logins_or_revive_expired_sessions(self):
        wall=self.login('admin','test-only-password-123')
        self.assertEqual(wall.post('/api/account/wall-display',json={}).status_code,200)
        state=self.app.state.auth;now=time.time()
        state.clock=lambda:now+2*86400
        self.assertFalse(self.client.get('/api/auth/status').json()['authenticated'])
        self.assertTrue(wall.get('/api/auth/status').json()['authenticated'])
        state.clock=lambda:now+31*86400
        self.assertTrue(wall.get('/api/auth/status').json()['authenticated'])
        state.clock=lambda:now+62*86400
        response=wall.get('/api/auth/status')
        self.assertFalse(response.json()['authenticated'])
        self.assertNotIn('set-cookie',response.headers)

    def test_wall_viewer_is_still_read_only_and_password_reset_revokes(self):
        user,wall=self.ready('viewer')
        self.assertEqual(wall.post('/api/account/wall-display',json={}).status_code,200)
        auth=wall.get('/api/auth/status').json()
        self.assertEqual(auth['user']['role'],'viewer')
        self.assertTrue(auth['user']['wall_display'])
        self.assertEqual(wall.get('/api/map/lights').status_code,200)
        self.assertEqual(wall.post('/api/map/lights/light.lounge/actions',json={'action':'on'}).status_code,403)
        self.assertEqual(self.client.post('/api/users/'+str(user['id'])+'/password',json={'password':PASSWORD}).status_code,200)
        self.assertEqual(wall.get('/api/map/lights').status_code,401)
        self.assertEqual(self.actions,[])

    def test_wall_requires_completed_password_setup(self):
        self.create('controller')
        wall=self.login()
        self.assertEqual(wall.post('/api/account/wall-display',json={}).status_code,403)
