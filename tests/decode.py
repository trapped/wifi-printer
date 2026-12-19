"""Independent reader for the monochrome M2020 QPDL wire format."""

import struct


def decompress(payload):
    magic, prefix, *offsets = struct.unpack_from("<II64H", payload)
    assert magic == 0x09ABCDEF
    i = 136 + prefix
    raw = bytearray(payload[136:i])
    while i < len(payload):
        tag = payload[i]
        i += 1
        if tag < 128:
            raw.extend(payload[i : i + tag + 1])
            i += tag + 1
        else:
            slot = payload[i]
            i += 1
            distance = offsets[slot & 63]
            length = 3 + (tag & 127) + ((slot & 192) << 1)
            assert 0 < distance <= len(raw)
            for _ in range(length):
                raw.append(raw[-distance])
    assert i == len(payload)
    return raw


def decode(data):
    pjl, data = data.split(b"@PJL ENTER LANGUAGE=QPDL\r\n", 1)
    pages = []
    while data[0] == 0:
        header, data = data[:17], data[17:]
        bands = {}
        while data[0] == 12:
            _, index, width, height, codec, size = struct.unpack_from(">BBHHBI", data)
            assert height == 128 and codec == 17 and index not in bands
            payload, data = data[11 : 7 + size], data[7 + size :]
            assert sum(payload) == int.from_bytes(data[:4], "big")
            data = data[4:]
            raw = decompress(payload)
            assert len(raw) == width * 16, (len(raw), width * 16)
            bands[index] = raw
        assert data[:3] == b"\x01" + header[2:4]
        data = data[3:]
        pages.append((header, bands))
    assert data == b"\t\x1b%-12345X"
    return pjl, pages
