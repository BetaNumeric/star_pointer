"""Small transparent PNG batches for dense sky markers, using only the stdlib."""
import struct
import zlib


def dot_image(width, height, points, color):
    stride = width * 4 + 1
    pixels = bytearray(stride * height)  # PNG filter byte 0 followed by RGBA.
    color = bytes.fromhex(color.lstrip('#')) + b'\xff'
    for x, y in points:
        x, y = round(x), round(y)
        left, right = max(0, x-2), min(width, x+2)
        top, bottom = max(0, y-2), min(height, y+2)
        if left >= right or top >= bottom:
            continue
        row = color * (right-left)
        for line in range(top, bottom):
            offset = line * stride + 1 + left * 4
            pixels[offset:offset+len(row)] = row

    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind+data))

    header = struct.pack('!2I5B', width, height, 8, 6, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(pixels, 1)) + chunk(b'IEND', b''))
