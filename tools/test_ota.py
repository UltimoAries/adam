"""Offline signing, image selection and flash layout checks. No device access."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from tools import ota


class OtaTests(unittest.TestCase):
    def setUp(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.device = 'abcdef123456'
        self.info = dict(protocol=1, board='185', device=self.device, release=36, nonce='a'*32,
                         key=hashlib.sha256(ota.public_der(self.key)).hexdigest())

    def image(self, board='185', release=36, key=None):
        raw = bytearray(4096)
        raw[0], raw[12], raw[23] = 0xe9, 9, 1
        raw[32:36] = b'\x32\x54\xcd\xab'
        raw[80:93] = b'display_probe'
        ota.DESCRIPTOR.pack_into(raw, 288, b'ADAMOTA1', board.encode(), release, ota.public_der(key or self.key))
        raw[-32:] = hashlib.sha256(raw[:-32]).digest()
        return bytes(raw)

    def test_new_key_is_not_replaced_and_public_can_be_restored(self):
        with tempfile.TemporaryDirectory() as temp:
            private, public = Path(temp)/'private.pem', Path(temp)/'public.der'
            key_id = ota.init_key(private, public)
            original = private.read_bytes()
            public.unlink()
            self.assertEqual(ota.init_key(private, public), key_id)
            self.assertEqual(ota.init_key(private, public), key_id)
            self.assertEqual(private.read_bytes(), original)
            public.write_bytes(ota.public_der(self.key))
            with self.assertRaises(ValueError):
                ota.init_key(private, public)
            private.unlink()
            with self.assertRaises(ValueError):
                ota.init_key(private, public)
            self.assertFalse(private.exists())

    def test_board_key_release_and_corrupt_image(self):
        self.assertEqual(ota.inspect_image(self.image('146'), '146', self.key), 36)
        other = ec.generate_private_key(ec.SECP256R1())
        for raw in [self.image('146'), self.image(key=other), self.image(release=35),
                    self.image()[:-1], self.image()+b'x', bytes(ota.SLOT+1), bytes(4096)]:
            with self.assertRaises(ValueError):
                ota.inspect_image(raw, '185', self.key)

    def test_signature_binds_the_complete_challenge_and_image(self):
        raw = self.image(release=37)
        headers = ota.signed_headers(self.info, '185', self.device, raw, self.key)
        signature = bytes.fromhex(headers['X-Image-Signature'])
        digest = hashlib.sha256(raw).hexdigest()
        self.assertEqual(headers['X-Image-SHA256'], digest)
        text = f"ADAM-OTA-1\n185\n{self.device}\n{'a'*32}\n4096\n{digest}\n"
        verify = self.key.public_key().verify
        verify(signature, text.encode(), ec.ECDSA(hashes.SHA256()))
        for a,b in [('185','146'), (self.device,'1'*12), ('a'*32,'b'*32), ('4096','4097'), (digest,'0'*64)]:
            with self.assertRaises(InvalidSignature):
                verify(signature, text.replace(a,b).encode(), ec.ECDSA(hashes.SHA256()))

    def test_wrong_device_or_old_version_is_not_signed(self):
        for k,v in [('release',37), ('device','1'*12), ('nonce','bad'), ('nonce',None),
                    ('board','146'), ('protocol',2), ('key','b'*64)]:
            with self.assertRaises(ValueError):
                ota.signed_headers({**self.info,k:v},'185',self.device,self.image(),self.key)

    def test_only_private_ipv4_without_redirects(self):
        with patch.object(ota.http.client, 'HTTPConnection') as conn:
            for bad in ['203.0.113.5','localhost','127.0.0.1','::1','192.168.1.50:80']:
                with self.assertRaises(ValueError):
                    ota.request(bad,'/ota')
            conn.assert_not_called()
            reply = conn.return_value.getresponse.return_value
            reply.status,reply.read.return_value = 302,b'{}'
            with self.assertRaises(ValueError):
                ota.request('192.168.1.50','/ota')
            conn.return_value.request.assert_called_once()
            conn.return_value.close.assert_called_once()

    def test_retains_factory_and_nvs_and_separate_ota_slots(self):
        fw = ota.ROOT/'firmware'
        rows = [line.split(',') for line in (fw/'partitions.csv').read_text().splitlines()
                if line and not line.startswith('#')]
        self.assertEqual([(r[2],int(r[3],0),int(r[4],0)) for r in rows], [
            ('nvs',0x9000,0x6000), ('phy',0xf000,0x1000), ('factory',0x10000,ota.SLOT),
            ('ota_0',0x310000,ota.SLOT), ('ota_1',0x610000,ota.SLOT), ('ota',0x910000,8192)])
        self.assertIn('CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y', (fw/'sdkconfig.defaults').read_text())


if __name__ == '__main__':
    unittest.main()
