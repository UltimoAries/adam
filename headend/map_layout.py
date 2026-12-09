"""Optional private map artwork and normalized room hit areas."""
import hashlib
import json
import math
import re
import base64
import struct
import zlib

MAX_IMAGE = 20 * 1024 * 1024


def validated_png(encoded):
    """Accept bounded, non-interlaced RGB/RGBA PNGs produced by the editor canvas.

    Verify chunks and the complete pixel stream, then strip all ancillary data.
    No image decoder dependency is needed on the offline Pi.
    """
    try:
        data = base64.b64decode(encoded, validate=True)
        if not 24 <= len(data) <= MAX_IMAGE or data[:8] != b'\x89PNG\r\n\x1a\n':
            raise ValueError()
        chunks, pixels, pos, header, ended = [], bytearray(), 8, None, False
        while pos < len(data):
            size = int.from_bytes(data[pos:pos+4], 'big')
            end = pos + 12 + size
            if end > len(data):
                raise ValueError()
            kind, body = data[pos+4:pos+8], data[pos+8:end-4]
            if zlib.crc32(kind+body) != int.from_bytes(data[end-4:end], 'big'):
                raise ValueError()
            if header is None and kind != b'IHDR':
                raise ValueError()
            if kind == b'IHDR':
                if header is not None or size != 13:
                    raise ValueError()
                width, height, depth, color, compression, filtering, interlace = struct.unpack('>IIBBBBB', body)
                if not (1 <= width <= 8192 and 1 <= height <= 8192 and width*height <= 16000000):
                    raise ValueError()
                if depth != 8 or color not in (2, 6) or compression or filtering or interlace:
                    raise ValueError()
                header = body
            elif kind == b'IDAT':
                pixels.extend(body)
            elif kind == b'IEND':
                if size or end != len(data):
                    raise ValueError()
                ended = True
            elif kind[:1].isupper():
                raise ValueError()
            pos = end
        if not ended or not pixels:
            raise ValueError()
        stride = width * (4 if color == 6 else 3) + 1
        decoder = zlib.decompressobj()
        raw = decoder.decompress(pixels, stride*height+1)
        if len(raw) != stride*height or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError()
        if any(raw[i] > 4 for i in range(0, len(raw), stride)):
            raise ValueError()
        for kind, body in ((b'IHDR', header), (b'IDAT', bytes(pixels)), (b'IEND', b'')):
            chunks.append(struct.pack('>I', len(body))+kind+body+struct.pack('>I', zlib.crc32(kind+body)))
        return b'\x89PNG\r\n\x1a\n'+b''.join(chunks), width/height
    except (ValueError, TypeError, struct.error, zlib.error):
        raise ValueError('Choose a valid PNG, JPEG, or WebP image, up to 20 MiB and 16 million pixels.') from None


def cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def scan_intervals(points, y):
    xs = sorted(a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1])
                for a, b in zip(points, points[1:]+points[:1]) if (a[1] > y) != (b[1] > y))
    return list(zip(xs[::2], xs[1::2]))


def label_position(row, points):
    """Optional label center, independent of marker-placement anchors."""
    if 'label_position' not in row:
        return {}
    position = row['label_position']
    if (not isinstance(position, list) or len(position) != 2 or
        any(type(v) not in (int, float) or not math.isfinite(v) for v in position) or
        not contains(points, *position)):
        raise ValueError('Keep the zone label inside its zone.')
    return dict(label_position=position)


def validate_zones(rows):
    """Validate simple, non-overlapping zones and derive an interior anchor."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 40:
        raise ValueError('Draw between 1 and 40 zones.')
    rooms, ids = [], set()
    for row in rows:
        key, name, points = row.get('id'), row.get('name'), row.get('points')
        if not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', key) or key in ids:
            raise ValueError('Each zone needs a unique ID.')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('Name each zone using 1 to 80 characters.')
        if not isinstance(points, list) or not 3 <= len(points) <= 40:
            raise ValueError('Each zone needs 3 to 40 corners.')
        for p in points:
            if not isinstance(p, list) or len(p) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in p):
                raise ValueError('Invalid zone coordinates.')
            if not 0 <= p[0] <= 1000 or not 0 <= p[1] <= 700:
                raise ValueError('Keep zone corners inside the picture.')
        edges = list(zip(points, points[1:]+points[:1]))
        if len(set(map(tuple, points))) != len(points):
            raise ValueError('Zone corners must be distinct.')
        for i, (a, b) in enumerate(edges):
            for j, (c, d) in enumerate(edges):
                if j <= i or j == i+1 or (i == 0 and j == len(edges)-1):
                    continue
                if (max(min(a[0],b[0]),min(c[0],d[0])) <= min(max(a[0],b[0]),max(c[0],d[0])) and
                    max(min(a[1],b[1]),min(c[1],d[1])) <= min(max(a[1],b[1]),max(c[1],d[1])) and
                    cross(a,b,c)*cross(a,b,d) <= 0 and cross(c,d,a)*cross(c,d,b) <= 0):
                    raise ValueError('Zone edges must not cross or touch themselves.')
        area = abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in edges))/2
        if area < 1:
            raise ValueError('A zone must enclose an area.')
        ys = sorted(set(p[1] for p in points))
        spans = [(right-left, [(left+right)/2, (lo+hi)/2]) for lo,hi in zip(ys,ys[1:])
                 for left,right in scan_intervals(points,(lo+hi)/2)]
        anchor = max(spans, key=lambda s:s[0])[1]
        for other in rooms:
            op = other['points']
            crossing = any(cross(a,b,c)*cross(a,b,d) < 0 and cross(c,d,a)*cross(c,d,b) < 0
                           for a,b in edges for c,d in zip(op,op[1:]+op[:1]))
            levels = sorted(set(p[1] for p in points+op))
            overlap = any(min(r,v)-max(l,u) > 1e-7 for lo,hi in zip(levels,levels[1:])
                          for l,r in scan_intervals(points,(lo+hi)/2) for u,v in scan_intervals(op,(lo+hi)/2))
            if crossing or overlap:
                raise ValueError('Zones may share edges, but must not overlap.')
        ids.add(key)
        rooms.append(dict(id=key, name=name.strip(), points=points, anchor=anchor, **label_position(row, points)))
    return rooms


def contains(points, x, y):
    """Boundary-inclusive point-in-polygon for marker placement."""
    inside = False
    for a, b in zip(points, points[1:] + points[:1]):
        ax, ay = a
        bx, by = b
        cross = (x-ax)*(by-ay) - (y-ay)*(bx-ax)
        if abs(cross) < 1e-7 and min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by):
            return True
        if (ay > y) != (by > y) and x < (bx-ax)*(y-ay)/(by-ay)+ax:
            inside = not inside
    return inside


def load_private_layout(directory):
    path = directory / 'maps' / 'layout.json'
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > 65536:
            raise ValueError()
        raw = path.read_bytes()
        data = json.loads(raw)
        name, filename = data['name'], data['image']
        if not isinstance(name, str) or not 1 <= len(name) <= 80:
            raise ValueError()
        if not isinstance(filename, str) or not re.fullmatch(r'[a-zA-Z0-9_-]+\.png', filename):
            raise ValueError()
        image = path.parent / filename
        if image.is_symlink() or not image.is_file() or not 0 < image.stat().st_size <= 20*1024*1024:
            raise ValueError()
        with image.open('rb') as source:
            header = source.read(24)
        if header[:8] != b'\x89PNG\r\n\x1a\n' or header[12:16] != b'IHDR':
            raise ValueError()
        width, height = int.from_bytes(header[16:20], 'big'), int.from_bytes(header[20:24], 'big')
        if not 1 <= width <= 8192 or not 1 <= height <= 8192:
            raise ValueError()
        rows, ids = data['rooms'], set()
        if not isinstance(rows, list) or not 1 <= len(rows) <= 40:
            raise ValueError()
        rooms = []
        for row in rows:
            key, label, points = row['id'], row['name'], row['points']
            if not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', key) or key in ids:
                raise ValueError()
            if not isinstance(label, str) or not 1 <= len(label) <= 80 or not isinstance(points, list) or not 3 <= len(points) <= 40:
                raise ValueError()
            for p in points:
                if not isinstance(p, list) or len(p) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in p):
                    raise ValueError()
                if not 0 <= p[0] <= 1000 or not 0 <= p[1] <= 700:
                    raise ValueError()
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            if min(xs) == max(xs) or min(ys) == max(ys):
                raise ValueError()
            anchor = row['anchor']
            if not isinstance(anchor, list) or len(anchor) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in anchor) or not contains(points, *anchor):
                raise ValueError()
            ids.add(key)
            rooms.append(dict(id=key, name=label, points=points, anchor=anchor, **label_position(row, points),
                              bounds=dict(x=min(xs), y=min(ys), width=max(xs)-min(xs), height=max(ys)-min(ys))))
        # Geometry changes start a separate placement layout; old coordinates are
        # retained in the database rather than silently mapped onto other rooms.
        key = 'private-' + hashlib.sha256(raw).hexdigest()[:20]
        return dict(id=key, name=name, rooms=rooms, image=image, aspect_ratio=width/height)
    except (ValueError, KeyError, TypeError, OSError):
        raise ValueError('Invalid private map layout. Check maps/layout.json and its PNG image.') from None
