"""A stdlib PNG reader covering the formats icon themes actually ship.

Greyscale, RGB, palette and RGBA at 8 or 16 bits, non-interlaced. Anything else
raises ValueError and the caller falls back to drawing the window bare.
"""

from __future__ import annotations

import struct
import zlib

from .units import MAX_DIM

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def decode_png(data):
    """Decode a non-interlaced PNG to (width, height, RGBA bytes).

    Covers what icon themes actually ship: greyscale, RGB, palette and RGBA at
    8 or 16 bits. Anything else raises and the caller falls back to a badge.
    """
    if not data.startswith(PNG_MAGIC):
        raise ValueError("not a png")
    width = height = bitdepth = colortype = interlace = 0
    palette = trns = None
    idat = bytearray()
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, bitdepth, colortype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif kind == b"PLTE":
            palette = chunk
        elif kind == b"tRNS":
            trns = chunk
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
    if interlace or width < 1 or height > MAX_DIM or width > MAX_DIM or height < 1:
        raise ValueError(f"unsupported png layout {width}x{height} interlace={interlace}")
    channels = CHANNELS.get(colortype)
    if channels is None:
        raise ValueError(f"unsupported png colour type {colortype}")
    if colortype == 3:
        if bitdepth not in (1, 2, 4, 8) or palette is None:
            raise ValueError("unsupported palette png")
    elif bitdepth not in (8, 16):
        raise ValueError(f"unsupported bit depth {bitdepth}")

    raw = zlib.decompress(bytes(idat))
    bits = channels * bitdepth
    stride = (width * bits + 7) // 8
    step = max(1, bits // 8)
    if len(raw) < (stride + 1) * height:
        raise ValueError("truncated png data")

    # Undo the per-scanline filters.
    image = bytearray(stride * height)
    previous = bytearray(stride)
    offset = 0
    for _row in range(height):
        filter_type = raw[offset]
        offset += 1
        line = bytearray(raw[offset:offset + stride])
        offset += stride
        if filter_type == 1:
            for i in range(step, stride):
                line[i] = (line[i] + line[i - step]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = line[i - step] if i >= step else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = line[i - step] if i >= step else 0
                up = previous[i]
                up_left = previous[i - step] if i >= step else 0
                pa, pb, pc = abs(up - up_left), abs(left - up_left), abs(left + up - 2 * up_left)
                pick = left if (pa <= pb and pa <= pc) else (up if pb <= pc else up_left)
                line[i] = (line[i] + pick) & 0xFF
        elif filter_type != 0:
            raise ValueError(f"bad png filter {filter_type}")
        start = _row * stride
        image[start:start + stride] = line
        previous = line

    out = bytearray(width * height * 4)
    if colortype == 6 and bitdepth == 8:
        out[:] = image[: width * height * 4]
        return width, height, bytes(out)
    if colortype == 2 and bitdepth == 8:
        key = struct.unpack("3H", trns[:6]) if trns and len(trns) >= 6 else None
        for i in range(width * height):
            r, g, b = image[i * 3], image[i * 3 + 1], image[i * 3 + 2]
            a = 0 if (key and (r, g, b) == key) else 255
            out[i * 4:i * 4 + 4] = bytes((r, g, b, a))
        return width, height, bytes(out)
    if colortype == 6 and bitdepth == 16:
        for i in range(width * height):
            out[i * 4:i * 4 + 4] = bytes(image[i * 8:i * 8 + 6:2]) + bytes((image[i * 8 + 6],))
        return width, height, bytes(out)
    if colortype == 2 and bitdepth == 16:
        for i in range(width * height):
            out[i * 4:i * 4 + 4] = bytes(image[i * 6:i * 6 + 6:2]) + b"\xff"
        return width, height, bytes(out)
    if colortype in (0, 4) and bitdepth == 8:
        for i in range(width * height):
            value = image[i * channels]
            alpha = image[i * channels + 1] if channels == 2 else 255
            out[i * 4:i * 4 + 4] = bytes((value, value, value, alpha))
        return width, height, bytes(out)
    if colortype == 3:
        alphas = bytes(trns) if trns else b""
        mask = (1 << bitdepth) - 1
        per_byte = 8 // bitdepth
        for i in range(width * height):
            byte = image[i // per_byte]
            shift = 8 - bitdepth * (i % per_byte + 1)
            index = (byte >> shift) & mask
            r, g, b = palette[index * 3:index * 3 + 3] if index * 3 + 3 <= len(palette) else (0, 0, 0)
            alpha = alphas[index] if index < len(alphas) else 255
            out[i * 4:i * 4 + 4] = bytes((r, g, b, alpha))
        return width, height, bytes(out)
    raise ValueError(f"unhandled png format {colortype}/{bitdepth}")
