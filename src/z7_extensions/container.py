"""Decode the stock Nikon Z7 C 3.80 container using input-derived XOR masks.

Known-zero offsets are version-specific observations, not bundled firmware
bytes or copied XOR tables. The full input hash is checked before decoding.
"""
import binascii
import json
import struct
from importlib.resources import files

from .platform.z7_380 import (
    MAIN_PAYLOAD_SHA256,
    STOCK_SHA256,
    STOCK_SIZE,
    StockImage,
    sha256,
)

# Nikon Z7 C 3.80 outer upgrade container.
CONTAINER_SHA256 = '07cf19513ada5b770caec4cfc3531a6734c48aede28dcec037f0f8374ef441a2'
CONTAINER_SIZE = 34472614
ZERO_ANCHOR = 0x3A00

# Backward-compatible aliases for Z7 constants.
Z7_CONTAINER_SHA256 = CONTAINER_SHA256
Z7_CONTAINER_SIZE = CONTAINER_SIZE
Z7_ZERO_ANCHOR = ZERO_ANCHOR


def _load_samples(package='z7_extensions.platform', filename='z7_380_zero_samples.json'):
    return json.loads(files(package).joinpath(filename).read_text(encoding='utf-8'))


def recover_mask(encoded_body, samples=None, zero_anchor=None):
    """Recover the 64 KiB XOR mask from known-zero plaintext observations."""
    if samples is None:
        samples = _load_samples()
    if zero_anchor is None:
        zero_anchor = ZERO_ANCHOR
    encoded_body = bytes(encoded_body)
    if len(encoded_body) <= max(list(samples) + [zero_anchor + 255]):
        raise ValueError('Body is too short for this version-specific decoder')
    # A known-zero 256-byte aligned span yields column mask differences.
    columns = bytes(value ^ encoded_body[zero_anchor]
                    for value in encoded_body[zero_anchor:zero_anchor + 256])
    # At known-zero offsets: encoded[i] ^ columns[i & 255] = row ^ block.
    # Normalize row[0] to zero. Samples form a spanning tree of 512 nodes.
    values = [None] * 512
    values[0] = 0
    for offset in samples:
        row = (offset >> 8) & 255
        block = 256 + ((offset >> 16) & 255)
        value = encoded_body[offset] ^ columns[offset & 255]
        if values[row] is not None:
            recovered = values[row] ^ value
            if values[block] is not None and values[block] != recovered:
                raise ValueError('Inconsistent known-zero mask samples')
            values[block] = recovered
        elif values[block] is not None:
            values[row] = values[block] ^ value
        else:
            raise ValueError('Disconnected mask sample ordering')
    if any(value is None for value in values):
        raise ValueError('Incomplete mask recovery')
    return columns, bytes(values[:256]), bytes(values[256:])


def decode_body(encoded_body, samples=None, zero_anchor=None):
    columns, rows, blocks = recover_mask(encoded_body, samples=samples, zero_anchor=zero_anchor)
    # Build 64 KiB column/row mask; the high-byte mask repeats every 16 MiB.
    pattern = b''.join(columns.translate(bytes(v ^ row for v in range(256))) for row in rows)
    body = bytearray(encoded_body)
    for start in range(0, len(body), 65536):
        high = blocks[(start >> 16) & 255]
        stop = min(start + 65536, len(body))
        low = max(start, 32)
        body[low:stop] = bytes(value ^ pattern[i - start] ^ high
                               for i, value in enumerate(encoded_body[low:stop], low))
    return bytes(body)


def extract_eg(encoded):
    """Extract the executable EG/MAIN module from the stock Nikon Z7 C 3.80 container."""
    encoded = bytes(encoded)
    # No source inspection, decode, patching or file output precedes this guard.
    if len(encoded) != CONTAINER_SIZE or sha256(encoded) != CONTAINER_SHA256:
        raise ValueError('Original Z_7_0380.bin SHA-256 mismatch; only stock Nikon Z7 C 3.80 is supported')
    body = decode_body(encoded[32:])
    if body[:32] != b' ' * 32 or struct.unpack_from('>4I', body, 32) != (4, 176, 0, 0):
        raise ValueError('Unexpected decoded Z7 stock header')
    if body[-14:] != bytes(14) or binascii.crc_hqx(body[:-16], 0) != int.from_bytes(body[-16:-14], 'big'):
        raise ValueError('Decoded Z7 container CRC mismatch')
    cursor = 176
    main = None
    names = set()
    for index in range(4):
        raw_name, start, size, reserved0, reserved1 = struct.unpack_from('>16s4I', body, 48 + index * 32)
        name = raw_name.rstrip(b'\0')
        if name in names or reserved0 or reserved1 or start != cursor or size < 2 or start + size > len(body) - 16:
            raise ValueError('Unexpected decoded Z7 module bounds')
        names.add(name)
        module = body[start:start + size]
        if binascii.crc_hqx(module, 0):
            raise ValueError('Decoded Z7 module CRC mismatch')
        if name == b'eg1610_038000.bi':
            main = module
        cursor += size
    if cursor != len(body) - 16 or main is None or len(main) < 2:
        raise ValueError('Missing Z7 EG module or incomplete body coverage')
    if sha256(main[:-2]) != MAIN_PAYLOAD_SHA256:
        raise ValueError('Recovered Z7 MAIN payload SHA-256 mismatch')
    # StockImage verifies the full module CRC and fingerprint before returning.
    return StockImage(main).data


def validate_stock_input(encoded, extracted=False):
    """Verify that the input is stock Nikon Z7 C 3.80 container or extracted EG module."""
    encoded = bytes(encoded)
    if extracted:
        if len(encoded) == STOCK_SIZE and sha256(encoded) == STOCK_SHA256:
            return 'z7'
        raise ValueError('Unsupported extracted firmware; expected stock Nikon Z7 C 3.80 EG/MAIN module')
    if len(encoded) == CONTAINER_SIZE and sha256(encoded) == CONTAINER_SHA256:
        return 'z7'
    raise ValueError('Original Z_7_0380.bin SHA-256 mismatch; only stock Nikon Z7 C 3.80 is supported')
