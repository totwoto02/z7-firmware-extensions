"""Standalone Nikon Z7 C 3.80 histogram + horizon feature; preserves native eligibility gates."""
import struct
from ..patch import Edit, apply_patch
from ..thumb import Thumb
from ..platform import z7_380 as platform

GATE = 0x103EBB6C
GATE_EXPECTED = bytes.fromhex('2e4810b5002490f88a01022812d1')
WIDGET_GATE = 0x1036D58C
WIDGET_EXPECTED = bytes.fromhex('90f88a01022803d1')
SNAPSHOT = 0xA201D4D0
STATE_OFFSET = 0x18A
LDRB_CMP = '90f88a01 0228'
HISTOGRAM = 0xA1827404
BINDING = 0x1064D610 + 31 * 4
MASKS_EXPECTED = (0x444,) * 6 + (0x440,) * 3
MASKS_REPLACEMENT = (0xCCC,) * 6 + (0xCC0,) * 3
VIDEO_STOCK_WINDOWS = (
    (0x10150770, bytes.fromhex('934b10330fe0019d')),
    (0x101506A6, bytes.fromhex('10d1')),
)
HOOKS = (
    (GATE, GATE_EXPECTED, True, 0x103EBB7A, 0x103EBBA0),
    (WIDGET_GATE, WIDGET_EXPECTED, False, 0x1036D594, 0x1036D59C),
)


def gate_code(address, prologue, yes, no):
    a = Thumb(address)
    if prologue:
        a.emit('10b5 0024')  # Native push {r4,lr}; movs r4,#0.
        a.load(0, 'snapshot', SNAPSHOT)
    a.emit(LDRB_CMP)  # ldrb.w r0,[r0,#0x18a]; cmp r0,#2.
    a.branch(0, 'accepted')
    a.emit('0328')
    a.branch(0, 'accepted')
    a.load(3, 'no', no | 1)
    a.emit('1847')
    a.label('accepted')
    a.load(3, 'yes', yes | 1)
    a.emit('1847')
    return a.finish()


def build(source):
    stock = platform.StockImage(source)
    source = stock.data
    if stock.words(BINDING, 1) != (HISTOGRAM,):
        raise ValueError('Unexpected histogram descriptor binding')
    if stock.words(HISTOGRAM + 4, 9) != MASKS_EXPECTED:
        raise ValueError('Unexpected histogram visibility masks')
    for address, expected in VIDEO_STOCK_WINDOWS:
        if stock.read(address, len(expected)) != expected:
            raise ValueError('Video shutter source differs from stock')
    append = bytearray()
    edits = []
    hooks = []
    for site, expected, prologue, yes, no in HOOKS:
        if site % 4 or stock.read(site, len(expected)) != expected:
            raise ValueError('Unexpected histogram instruction window')
        entry = platform.BASE + len(source) - 2 + len(append)
        code = gate_code(entry, prologue, yes, no)
        jump = bytes.fromhex('dff800f0') + struct.pack('<I', entry | 1)
        jump += bytes.fromhex('00bf') * ((len(expected) - 8) // 2)
        edits.append(Edit(site - platform.BASE, expected, jump, 'Histogram DISP gate'))
        append.extend(code)
        hooks.append({'site': hex(site), 'entry': hex(entry | 1), 'size': len(code),
                      'resume_accept': hex(yes), 'resume_reject': hex(no)})
    mask_address = stock.rom(HISTOGRAM + 4, 36)
    edits.append(Edit(mask_address - platform.BASE, struct.pack('<9I', *MASKS_EXPECTED),
                      struct.pack('<9I', *MASKS_REPLACEMENT), 'Histogram visibility masks'))
    output, report = apply_patch(source, edits, append, expected_sha256=platform.STOCK_SHA256,
                                 base=platform.BASE, capacity=platform.CAPACITY)
    for address, expected in VIDEO_STOCK_WINDOWS:
        if output[address - platform.BASE:address - platform.BASE + len(expected)] != expected:
            raise ValueError('Video shutter bytes were modified')
    report.update(feature='liveview_dual', preset='liveview-dual', model=platform.MODEL, firmware=platform.FIRMWARE,
                  hooks=hooks, mask_rom_address=hex(mask_address),
                  camera_verified=False, video_shutter_stock=True,
                  limitations=[
                      'Offline instruction checks do not verify full camera operation.',
                      'Native display eligibility and output-mode restrictions remain.',
                      'No Camera Status, CFW version marker or shutter sound is included.',
                      'Feature builder uses validated EG; the CLI extracts it internally from the stock container.',
                  ])
    report['features'] = {'liveview_dual': {'hooks': hooks, 'mask_rom_address': hex(mask_address)}}
    return output, report
