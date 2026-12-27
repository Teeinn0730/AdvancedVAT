# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal PNG / OpenEXR writers.

Textures are data, not colour. Writing them ourselves keeps Blender's view
transform, dithering and alpha association away from the values.
All arrays are (height, width, channels) with row 0 at the BOTTOM.
"""

import struct
import zlib

import numpy as np


def write_png(path, arr):
    """arr: uint8 or uint16, 3 or 4 channels."""
    h, w, c = arr.shape
    depth = 16 if arr.dtype == np.uint16 else 8
    data = arr[::-1]
    if depth == 16:
        data = data.astype(">u2")
    raw = np.frombuffer(data.tobytes(), np.uint8).reshape(h, -1)
    raw = np.concatenate([np.zeros((h, 1), np.uint8), raw], axis=1)  # filter type 0

    def chunk(tag, body):
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", w, h, depth, {3: 2, 4: 6}[c], 0, 0, 0)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                + chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + chunk(b"IEND", b""))


def _exr_zip(raw):
    """OpenEXR ZIP: split odd/even bytes, delta-predict, deflate."""
    b = np.frombuffer(raw, np.uint8)
    b = np.concatenate([b[0::2], b[1::2]]).astype(np.int16)
    d = b.copy()
    d[1:] = (b[1:] - b[:-1] + 128) & 0xFF
    packed = zlib.compress(d.astype(np.uint8).tobytes(), 6)
    return packed if len(packed) < len(raw) else raw


def write_exr(path, arr, half=True):
    """arr: float, 3 or 4 channels (RGB / RGBA)."""
    h, w, c = arr.shape
    names = "RGBA"[:c]
    order = sorted(range(c), key=lambda i: names[i])  # channels are stored alphabetically
    data = arr[::-1].astype("<f2" if half else "<f4")

    def attr(name, kind, body):
        return name + b"\0" + kind + b"\0" + struct.pack("<i", len(body)) + body

    channels = b"".join(names[i].encode() + b"\0" + struct.pack("<iB3xii", 1 if half else 2, 0, 1, 1)
                        for i in order) + b"\0"
    window = struct.pack("<iiii", 0, 0, w - 1, h - 1)
    header = (struct.pack("<ii", 20000630, 2)
              + attr(b"channels", b"chlist", channels)
              + attr(b"compression", b"compression", b"\x03")
              + attr(b"dataWindow", b"box2i", window)
              + attr(b"displayWindow", b"box2i", window)
              + attr(b"lineOrder", b"lineOrder", b"\0")
              + attr(b"pixelAspectRatio", b"float", struct.pack("<f", 1.0))
              + attr(b"screenWindowCenter", b"v2f", struct.pack("<ff", 0.0, 0.0))
              + attr(b"screenWindowWidth", b"float", struct.pack("<f", 1.0))
              + b"\0")
    # (rows, channels, width): every scanline stores its channels one after another
    planar = data[:, :, order].transpose(0, 2, 1)
    blocks = []
    for y in range(0, h, 16):
        packed = _exr_zip(planar[y:y + 16].tobytes())
        blocks.append(struct.pack("<ii", y, len(packed)) + packed)
    offset = len(header) + 8 * len(blocks)
    table = []
    for block in blocks:
        table.append(offset)
        offset += len(block)
    with open(path, "wb") as f:
        f.write(header + struct.pack("<%dQ" % len(table), *table))
        f.writelines(blocks)
