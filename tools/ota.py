"""Sign and send an ADAM application to one explicitly armed LAN speaker."""
import argparse
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import struct
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / 'backups/ota-signing/adam-ota.pem'
PUBLIC = ROOT / 'firmware/ota-public.der'
SLOT = 0x300000
PORT = 8766
DESCRIPTOR = struct.Struct('<8s4sI91s')
NETWORKS = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def public_der(key):
    return key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)


def read_key(path):
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError('Expected an ADAM P-256 signing key')
    return key


def init_key(private=PRIVATE, public=PUBLIC):
    if not private.exists():
        if public.exists():
            raise ValueError('Restore the original signing key before building for an existing fleet')
        private.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = ec.generate_private_key(ec.SECP256R1())
        with os.fdopen(os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0),
                               0o600), 'wb') as out:
            out.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    der = public_der(read_key(private))
    if public.exists():
        if public.read_bytes() != der:
            raise ValueError('The existing public and private keys differ. No key was replaced.')
    else:
        with public.open('xb') as out:
            out.write(der)
    return hashlib.sha256(der).hexdigest()


def inspect_image(raw, board, key):
    # ESP32-S3 header, first segment header, esp_app_desc_t, then .rodata_custom_desc.
    if (not 4096 <= len(raw) <= SLOT or raw[0] != 0xe9 or raw[12:14] != b'\x09\x00'
            or raw[23] != 1 or raw[32:36] != b'\x32\x54\xcd\xab'
            or raw[80:112].split(b'\0')[0] != b'display_probe'
            or hashlib.sha256(raw[:-32]).digest() != raw[-32:]):
        raise ValueError('Expected a complete ESP32-S3 display_probe application with a valid image digest')
    marker, target, release, verification_key = DESCRIPTOR.unpack_from(raw, 288)
    if marker != b'ADAMOTA1' or target != board.encode() + b'\0' or release < 36:
        raise ValueError('Incorrect board, protocol or release')
    if verification_key != public_der(key):
        raise ValueError('This build does not contain the selected verification key')
    return release


def signed_headers(info, board, device, raw, key):
    release = inspect_image(raw, board, key)
    if (not isinstance(info, dict) or info.get('protocol') != 1 or info.get('board') != board
            or not re.fullmatch('[0-9a-f]{12}', device) or info.get('device') != device
            or type(info.get('release')) is not int or not 36 <= info['release'] <= release
            or info.get('key') != hashlib.sha256(public_der(key)).hexdigest()
            or not isinstance(info.get('nonce'), str) or not re.fullmatch('[0-9a-f]{32}', info['nonce'])):
        raise ValueError('Check the speaker ID, board, signing key, update window and firmware version')
    digest = hashlib.sha256(raw).hexdigest()
    message = f"ADAM-OTA-1\n{board}\n{device}\n{info['nonce']}\n{len(raw)}\n{digest}\n".encode('ascii')
    signature = key.sign(message, ec.ECDSA(hashes.SHA256()))
    return {'Content-Type': 'application/octet-stream', 'X-Image-SHA256': digest,
            'X-Image-Signature': signature.hex()}


def request(host, path, body=None, headers=None):
    address = ipaddress.IPv4Address(host)
    if not any(address in net for net in NETWORKS):
        raise ValueError('Use the private IPv4 address displayed by the speaker')
    # Direct connection only. No proxy, redirects, automatic retries or credentials.
    connection = http.client.HTTPConnection(str(address), PORT, timeout=100 if body else 5)
    try:
        connection.request('POST' if body else 'GET', path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read(1025)
        if response.status != 200 or len(data) > 1024:
            raise ValueError(f'Update request failed (HTTP {response.status}). Check the speaker.')
        return json.loads(data)
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('init-key', help='Create the installation key once or restore its public half')
    for cmd in ('check', 'upload'):
        p = sub.add_parser(cmd)
        p.add_argument('--board', choices=['185', '146'], required=True)
        p.add_argument('--image', type=Path, help='Defaults to the selected board build directory')
        if cmd == 'upload':
            p.add_argument('--host', required=True)
            p.add_argument('--device', required=True, help='12 hexadecimal digits shown on the target')
    args = parser.parse_args()
    if args.command == 'init-key':
        print('Public key SHA-256', init_key())
        return
    folder = 'build146' if args.board == '146' else 'build'
    image = args.image or ROOT / 'firmware' / folder / 'display_probe.bin'
    with image.open('rb') as f:
        raw = f.read(SLOT + 1)
    key = read_key(PRIVATE)
    version = inspect_image(raw, args.board, key)
    digest = hashlib.sha256(raw).hexdigest()
    print(f'v{version}-{args.board}  {len(raw)} bytes  SHA-256 {digest}', flush=True)
    if args.command == 'upload':
        device = args.device.lower()
        info = request(args.host, '/ota')
        headers = signed_headers(info, args.board, device, raw, key)
        reply = request(args.host, '/ota', raw, headers)
        if reply != {'restarting': True, 'sha256': digest}:
            raise ValueError('Upload outcome unknown. Check the speaker before retrying.')
        print('Transfer verified. Check the speaker for reboot and startup confirmation.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, http.client.HTTPException) as exc:
        sys.exit(str(exc))
