import concurrent.futures
import tempfile
import unittest

from fastapi import HTTPException
from fastapi.testclient import TestClient

from .pairing import Pairing, lan_address
from .server import create_app
from .state import State
from .test_server import FakeDevice, FakeSTT


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(self.temp.name, provider_factory=FakeSTT, device=FakeDevice(),
                              testing=True, auth_required=True, lan_ip='192.168.1.50')
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.client.post('/api/auth/setup', json={'username':'admin', 'password':'test-password-12345'})
        self.service = self.app.state.fleet.pairing

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def create(self, name='Kitchen'):
        response = self.client.post('/api/pairing/codes', json={'name':name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def claim(self, code, nonce='a'*32):
        return self.client.post('/api/pairing/claim', json={'code':code, 'claim_id':nonce})

    def test_create_requires_admin_and_claim_only_grants_device_access(self):
        code = self.create()
        self.assertEqual(code['ip'], '192.168.1.50')
        self.assertRegex(code['code'], r'^[0-9]{8}$')
        self.assertEqual(self.app.state.auth.units(), [])
        self.client.post('/api/auth/logout')
        for method, path, body in [
            ('POST','/api/pairing/codes',{'name':'Other'}),
            ('GET','/api/pairing/codes/'+code['id'],None),
            ('DELETE','/api/pairing/codes/'+code['id'],None),
        ]:
            self.assertEqual(self.client.request(method,path,json=body).status_code,401)
        reply = self.claim(code['code'])
        self.assertEqual(reply.status_code, 200, reply.text)
        unit = reply.json()
        headers = {'Authorization':'Bearer '+unit['token']}
        self.assertEqual(self.client.get('/api/units/'+unit['id']+'/poll', headers=headers).status_code,200)
        self.assertEqual(self.client.get('/api/fleet', headers=headers).status_code,401)
        self.assertEqual(self.app.state.fleet.bridge.calls, [])
        self.assertEqual(reply.headers['cache-control'], 'no-store')

    def test_lost_reply_retry_survives_server_restart_without_duplicate_unit(self):
        code = self.create()
        first = self.claim(code['code']).json()
        state = State(self.app.state.auth.directory)
        restarted = Pairing(state)
        self.assertEqual(restarted.claim(code['code'], 'a'*32), first)
        self.assertEqual(len(state.units()), 1)
        self.assertTrue(state.unit_auth(first['id'],first['token']))
        self.assertEqual(restarted.status(code['id']), {'status':'paired'})
        with state.db() as db:
            rows = str([tuple(row) for row in db.execute('SELECT * FROM pairing_codes')])
        self.assertNotIn(code['code'], rows)
        self.assertNotIn(first['token'], rows)
        self.assertNotIn('a'*32, rows)
        self.assertEqual(self.claim(code['code'],'b'*32).status_code,400)

    def test_new_code_cancels_unused_but_preserves_successful_retry(self):
        old = self.create()
        new = self.create()
        self.assertEqual(self.claim(old['code']).status_code,400)
        first = self.claim(new['code']).json()
        self.create()
        self.assertEqual(self.claim(new['code']).json(),first)

    def test_expiry_and_cancel_do_not_register_phantom_units(self):
        code = self.create()
        self.assertEqual(self.client.delete('/api/pairing/codes/'+code['id']).status_code,200)
        self.assertEqual(self.claim(code['code']).status_code,400)
        code = self.create()
        self.app.state.auth.clock = lambda: code['expires']
        self.assertEqual(self.claim(code['code']).status_code,400)
        self.assertEqual(self.service.status(code['id']),{'status':'expired'})
        self.assertEqual(self.app.state.auth.units(),[])

    def test_competing_devices_only_one_claims_code(self):
        code = self.create()
        other = Pairing(State(self.app.state.auth.directory))
        def claim(index):
            try:
                return (self.service if index == 0 else other).claim(code['code'], str(index)*32)
            except HTTPException as exc:
                return exc.status_code
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(claim, range(2)))
        self.assertEqual(sum(isinstance(result,dict) for result in results),1)
        self.assertIn(400,results)
        self.assertEqual(len(self.app.state.auth.units()),1)

    def test_limit_and_errors_do_not_echo_request_secrets(self):
        code = self.create()
        for _ in range(6):
            response = self.claim('not-a-code', 'secret-nonce')
            self.assertEqual(response.status_code,400)
            self.assertNotIn('secret-nonce',response.text)
        response = self.claim(code['code'])
        self.assertEqual(response.status_code,429)
        self.assertNotIn(code['code'],response.text)
        self.assertEqual(self.app.state.auth.units(),[])

    def test_bounded_body_and_origin_checks(self):
        code = self.create()
        self.assertEqual(self.client.post('/api/pairing/claim',content=b'x'*257).status_code,413)
        response = self.client.post('/api/pairing/claim', json={'code':code['code'],'claim_id':'a'*32},
                                    headers={'Origin':'http://untrusted.example'})
        self.assertEqual(response.status_code,403)
        self.assertEqual(self.client.post('/api/pairing/codes',json={'name':'Other'},
                         headers={'Origin':'http://untrusted.example'}).status_code,403)
        self.assertEqual(self.app.state.auth.units(),[])

    def test_url_validation_matches_device_and_name_validation(self):
        for url in ('http://127.0.0.1:8765','http://8.8.8.8:8765','https://192.168.1.50:8765',
                    'http://192.168.1.50:80','http://adam.local:8765','http://192.168.1.50:8765/path',
                    'http://192.168.1.999:8765','http://100.64.0.1:8765'):
            with self.subTest(url=url):
                self.assertEqual(self.client.post('/api/pairing/codes',json={'name':'Kitchen','url':url}).status_code,400)
        for ip in ('10.0.0.5','172.16.0.5','172.31.255.254','192.168.1.50'):
            self.assertEqual(lan_address('http://'+ip+':8765'),ip)
        self.assertEqual(self.client.post('/api/pairing/codes',json={'name':'   '}).status_code,400)

    def test_claim_at_capacity_does_not_consume_code(self):
        code = self.create()
        for i in range(32):
            self.app.state.auth.add_unit('Speaker '+str(i))
        self.assertEqual(self.claim(code['code']).status_code,409)
        self.assertEqual(self.service.status(code['id']),{'status':'waiting'})


if __name__ == '__main__':
    unittest.main()
