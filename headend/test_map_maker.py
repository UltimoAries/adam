"""Map-maker validation, atomic activation, migration, and authorization."""
import base64
import copy
import struct
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from . import test_map_lights, test_accounts
from .map_lights import MapLights
from .map_layout import contains, validate_zones, validated_png


class MapMakerTests(unittest.TestCase):
    setUp = test_map_lights.MapLightTests.setUp
    tearDown = test_map_lights.MapLightTests.tearDown
    view = test_map_lights.MapLightTests.view
    place = test_map_lights.MapLightTests.place
    refresh = test_map_lights.MapLightTests.refresh
    private_layout = test_map_lights.MapLightTests.private_layout

    def body(self):
        folder, _ = self.private_layout()
        return dict(version=self.view()['version'], name='Ground floor',
                    image_base64=base64.b64encode((folder/'plan.png').read_bytes()).decode(),
                    rooms=[dict(id='zone_a',name='Living area',points=[[0,0],[500,0],[500,700],[0,700]])])

    def put(self, body):
        return self.client.put('/api/map/layout', json=body)

    def test_upload_rename_reassign_remove_and_restart(self):
        self.place()
        self.place('light.bedroom', 'bedroom')
        body = self.body()
        result = self.put(body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), dict(saved=True,kept=1,reassigned=1,unplaced=1))
        saved = self.view()
        self.assertNotEqual(saved['version'], body['version'])
        self.assertEqual(saved['name'], 'Ground floor')
        self.assertEqual(saved['rooms'][0]['id'], 'zone_a')
        self.assertEqual(next(d for d in saved['devices'] if d['entity_id']=='light.lounge')['room_id'], 'zone_a')
        self.assertIsNone(next(d for d in saved['devices'] if d['entity_id']=='light.bedroom')['room_id'])
        self.assertEqual(self.client.get('/api/map/background').status_code, 200)
        self.assertEqual(self.put(body).status_code, 409)
        self.assertEqual(self.place(version=body['version'],room='zone_a').status_code, 409)
        # A rename reuses the picture and keeps coordinates, even across restart.
        body.update(version=saved['version'],image_base64=None)
        body['rooms'][0]['name'] = 'Renamed area'
        self.assertEqual(self.put(body).json()['kept'], 1)
        restored = MapLights(self.app.state.auth, self.service).snapshot()
        self.assertEqual(restored['layout'],self.view()['layout'])
        self.assertEqual(restored['rooms'][0]['name'],'Renamed area')
        self.assertEqual(next(d for d in restored['devices'] if d['entity_id']=='light.lounge')['x'],250)
        self.assertEqual(self.actions, [])

    def test_failed_atomic_publish_keeps_previous_map_and_markers(self):
        self.place()
        body = self.body()
        self.assertEqual(self.put(body).status_code,200)
        before = self.view()
        path = self.app.state.auth.directory/'maps/layout.json'
        original = path.read_bytes()
        body.update(version=before['version'],image_base64=None,name='Changed')
        with patch.object(Path, 'replace', side_effect=OSError('disk error')):
            self.assertEqual(self.put(body).status_code,503)
        self.assertEqual(path.read_bytes(),original)
        self.assertEqual(self.view()['layout'],before['layout'])
        restored = MapLights(self.app.state.auth,self.service).snapshot()
        self.assertEqual(restored['devices'],before['devices'])

    def test_geometry_rejections_leave_current_layout_untouched(self):
        body = self.body()
        before = self.view()['layout']
        for points in (
            [[0,0],[100,100],[0,100],[100,0]],  # crossing
            [[0,0],[10,10],[20,20]],           # no area
            [[-1,0],[10,0],[10,10]],           # out of bounds
            [[0,0],[10,0],[10,0],[0,10]],      # duplicate
        ):
            bad = copy.deepcopy(body); bad['rooms'][0]['points'] = points
            self.assertEqual(self.put(bad).status_code,422)
            self.assertEqual(self.view()['layout'],before)
        bad = copy.deepcopy(body)
        bad['rooms'].append(dict(id='other',name='Other',points=[[200,0],[700,0],[700,300],[200,300]]))
        self.assertEqual(self.put(bad).status_code,422)
        bad['rooms'][1]['points'] = [[500,0],[700,0],[700,300],[500,300]]
        self.assertEqual(self.put(bad).status_code,200)  # shared boundary

    def test_concave_zone_anchor_and_migration(self):
        self.place()
        body = self.body()
        body['rooms'][0]['points'] = [[0,0],[500,0],[500,100],[100,100],[100,500],[0,500]]
        response = self.put(body)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['unplaced'],1)  # marker in the cutout
        zone = self.view()['rooms'][0]
        self.assertTrue(contains(zone['points'],*zone['anchor']))
        self.assertEqual(self.actions,[])

    def test_label_position_persists_independently_of_lights_and_anchor(self):
        self.place()
        body=self.body()
        body['rooms'][0]['label_position']=[125,220]
        self.assertEqual(self.put(body).status_code,200)
        snapshot=self.view()
        self.assertEqual(snapshot['rooms'][0]['label_position'],[125,220])
        self.assertEqual(snapshot['rooms'][0]['anchor'],[250,350])
        light=next(d for d in snapshot['devices'] if d['entity_id']=='light.lounge')
        self.assertEqual((light['x'],light['y']),(250,310))
        restored=MapLights(self.app.state.auth,self.service).snapshot()
        self.assertEqual(restored['rooms'][0]['label_position'],[125,220])
        body.update(version=snapshot['version'],image_base64=None)
        del body['rooms'][0]['label_position']
        self.assertEqual(self.put(body).status_code,200)
        self.assertNotIn('label_position',self.view()['rooms'][0])
        self.assertEqual(self.actions,[])

    def test_label_position_rejects_outside_concave_zone_and_malformed_points(self):
        body=self.body()
        body['rooms'][0]['points']=[[0,0],[500,0],[500,100],[100,100],[100,500],[0,500]]
        original=self.view()['layout']
        for position in ([200,200],[-1,20],[20,701],[True,20],[20],None,'20,20'):
            body['rooms'][0]['label_position']=position
            response=self.put(body)
            self.assertEqual(response.status_code,422,response.text)
            self.assertEqual(self.view()['layout'],original)
        body['rooms'][0]['label_position']=[50,250]
        self.assertEqual(self.put(body).status_code,200)

    def test_invalid_uploads_are_private_and_bounded(self):
        body = self.body()
        for bad in ('not base64',base64.b64encode(b'<svg>private image</svg>').decode(),body['image_base64'][:-4]):
            body['image_base64'] = bad
            response = self.put(body)
            self.assertEqual(response.status_code,422)
            self.assertNotIn(bad,response.text)
        body['rooms'] = []
        response = self.put(body)
        self.assertEqual(response.status_code,422)
        self.assertNotIn('image_base64',response.text)
        self.assertEqual(self.client.get('/api/map/background').status_code,404)
        with patch('headend.map_lights.MAX_IMAGE',1):
            response = self.client.put('/api/map/layout', content=b'x'*140000)
        self.assertEqual(response.status_code,413)

    def test_user_drawn_outdoor_zone_survives_edit_without_generated_bands(self):
        body = self.body()
        body['rooms'][0]['id'] = 'outdoor_front'
        self.assertEqual(self.put(body).status_code,200)
        self.assertEqual(self.place(room='outdoor_front').status_code,200)
        body.update(version=self.view()['version'],image_base64=None)
        body['rooms'][0]['name'] = 'Changed zone'
        self.assertEqual(self.put(body).json()['kept'],1)
        light = next(d for d in self.view()['devices'] if d['entity_id']=='light.lounge')
        self.assertEqual((light['room_id'],light['y']),('outdoor_front',350))
        self.assertEqual(len(self.view()['rooms']),1)
        self.assertEqual(self.actions,[])

    def test_authentication_origin_and_origin_isolated_migration(self):
        body = self.body()
        self.assertEqual(self.client.put('/api/map/layout',json=body,headers={'Origin':'http://untrusted.local'}).status_code,403)
        self.place()
        with self.map.state.db() as db:
            db.execute('INSERT INTO map_light_placements(origin,layout,entity_id,room_id,name,x,y) VALUES(?,?,?,?,?,?,?)',
                       ('http://other.local',self.map.layout,'light.lounge','living','Other light',300,300))
        self.assertEqual(self.put(body).json()['kept'],1)
        with self.map.state.db() as db:
            rows = db.execute('SELECT origin,x FROM map_light_placements WHERE layout=?',(self.map.layout,)).fetchall()
        self.assertEqual(len(rows),2)
        self.assertEqual({r['x'] for r in rows},{250,300})
        self.client.cookies.clear()
        self.assertEqual(self.put(body).status_code,401)
        self.assertEqual(self.actions,[])


class MapMakerAuthorizationTests(unittest.TestCase):
    setUp = test_accounts.AccountTests.setUp
    tearDown = test_accounts.AccountTests.tearDown
    refresh = test_accounts.AccountTests.refresh
    create = test_accounts.AccountTests.create
    login = test_accounts.AccountTests.login
    ready = test_accounts.AccountTests.ready

    def test_family_and_wall_sessions_cannot_write_layout(self):
        for role in ('viewer','controller'):
            _, client = self.ready(role,role)
            self.assertEqual(client.put('/api/map/layout',json={}).status_code,403)
            self.assertEqual(client.post('/api/account/wall-display',json={}).status_code,200)
            self.assertEqual(client.put('/api/map/layout',json={}).status_code,403)


class GeometryTests(unittest.TestCase):
    def test_nested_identical_and_touching_zones(self):
        first = dict(id='one',name='One',points=[[0,0],[100,0],[100,100],[0,100]])
        for points in (first['points'],[[10,10],[20,10],[20,20],[10,20]]):
            with self.assertRaises(ValueError):
                validate_zones([first,dict(id='two',name='Two',points=points)])
        self.assertEqual(len(validate_zones([first,dict(id='two',name='Two',points=[[100,100],[200,100],[200,200],[100,200]])])),2)


class ImageValidationTests(unittest.TestCase):
    @staticmethod
    def chunk(kind, body):
        return struct.pack('>I',len(body))+kind+body+struct.pack('>I',zlib.crc32(kind+body))

    def png(self, width=1, height=1, pixels=b'\0\0\0\0\0'):
        return (b'\x89PNG\r\n\x1a\n'+self.chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))+
                self.chunk(b'tEXt',b'private metadata')+self.chunk(b'IDAT',zlib.compress(pixels))+self.chunk(b'IEND',b''))

    def test_strips_metadata_and_rejects_corrupt_or_excessive_pixel_streams(self):
        valid = self.png()
        canonical, aspect = validated_png(base64.b64encode(valid).decode())
        self.assertEqual(aspect,1)
        self.assertNotIn(b'private metadata',canonical)
        for bad in (valid[:-1],valid+b'trailing',valid[:30]+b'X'+valid[31:],
                    self.png(width=8193),self.png(width=8192,height=8192),
                    self.png(pixels=b'\0'*100000),self.png(pixels=b'\5\0\0\0\0')):
            with self.assertRaises(ValueError):
                validated_png(base64.b64encode(bad).decode())
