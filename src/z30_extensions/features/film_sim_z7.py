"""Experimental Nikon Z7 C 3.80 film simulation (Classic Chrome MVP).

Replaces the stock 'Toy' Creative Picture Control rendering table pointers
(group 19 in 0x11712DC8 and creative index 11 in 0x11713268) with an
appended 4,760-byte parameter block. Zero ARM code hooks and zero menu
string modifications are required.
"""
import hashlib
import math
import struct

# Master rendering pointer tables confirmed on Z7 C 3.80 (loaded by 0x10194038).
TABLE_28X8 = 0x11712DC8
CREATIVE_EXTRA_20 = 0x11713268
GET_PC_TABLES_FN = 0x10194038

# Target slot: Creative #11 ('Toy'), group index 19 (8 standard + 11).
TARGET_SLOT_NAME = 'Toy'
TARGET_GROUP_INDEX = 19
TARGET_CREATIVE_INDEX = 11

# Baseline template slot for unmodified auxiliary sub-tables: Creative #2 ('Pop'), group index 10.
BASELINE_GROUP_INDEX = 10

BLOCK_SIZE = 0x1298  # 4,760 bytes
SUB_OFFSETS = (0x000, 0x00C, 0x04E, 0x1CE, 0x558, 0x58A, 0x68C, 0xC92)
EXTRA_OFFSET = 0x252  # 129 x 3 interleaved RGB 12-bit tone curve (774 bytes)

# Hardcoded stock pointers for Toy (group 19) to guarantee exact match before patching.
TOY_EXPECTED_PTRS8 = (
    0x11619132, 0x1161913E, 0x11619180, 0x11619300,
    0x1161968A, 0x116196BC, 0x116197BE, 0x11619DC4,
)
TOY_EXPECTED_EXTRA = 0x11619384


def _clamp(value, low, high):
    return low if value < low else (high if value > high else value)


def _smoothstep(edge0, edge1, x):
    if edge0 == edge1:
        return 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _cyclic_dist(a, b, period=32):
    d = abs(a - b) % period
    return min(d, period - d)


def _build_sub1_rolloff():
    """33-point luma-to-chroma gain curve (Q8, 256 = 1.0).

    Classic Chrome softens both deep shadow chroma and bright highlight chroma
    while keeping midtones restrained (~0.94x).
    """
    values = []
    for i in range(33):
        if i <= 4:
            # Shadow rolloff: 168 -> 240
            g = 168.0 + 72.0 * _smoothstep(0.0, 4.0, float(i))
        elif i >= 26:
            # Highlight rolloff: 240 -> 204
            g = 240.0 - 36.0 * _smoothstep(26.0, 32.0, float(i))
        else:
            g = 240.0
        values.append(int(round(_clamp(g, 0, 512))))
    return struct.pack('<33h', *values)


def _build_sub2_classic_chrome():
    """32-sector Cb/Cr 2x2 rotation-scale matrix + offset (Q8, 256 = 1.0).

    Calibrated sector landmarks on Z7:
      sector 12 (135.0 deg) -> Cool Blue axis
      sector 20 (225.0 deg) -> Warm Amber/Sepia axis
      sector  4 ( 45.0 deg) -> Red/Magenta region
      sector 28 (315.0 deg) -> Green/Cyan region
    """
    # Smoothly blended sector targets: (center_sector, width, sat_delta, hue_deg_delta)
    influences = (
        (12.0, 5.0, -0.20, +6.0),   # Deep muted cyan-blue sky
        (4.0,  4.5, -0.15, +2.5),   # Restrained reds/magentas
        (20.0, 4.5, -0.05, -2.0),   # Natural warm skin tones & amber
        (28.0, 5.0, -0.17, -5.0),   # Deep muted pine/cyan greens
    )
    words = []
    for sec in range(32):
        sat = 0.96
        hue_deg = 0.0
        for center, width, d_sat, d_hue in influences:
            dist = _cyclic_dist(sec, center, 32)
            if dist < width:
                w = 0.5 * (1.0 + math.cos(math.pi * dist / width))
                sat += d_sat * w
                hue_deg += d_hue * w
        rad = math.radians(hue_deg)
        m00 = int(round(256.0 * sat * math.cos(rad)))
        m01 = int(round(-256.0 * sat * math.sin(rad)))
        m10 = -m01
        m11 = m00
        words.extend((m00, m01, m10, m11, 0, 0))
    return struct.pack('<192h', *words)


def _build_extra_rgb_curve():
    """129 x 3 interleaved RGB 12-bit tone curve (0..4095).

    Implements Classic Chrome's subtle lifted cool-tinted shadows, firm
    midtone contrast, and gentle warm highlight rolloff.
    """
    values = []
    prev = [0, 0, 0]
    for i in range(129):
        x = i / 128.0
        # Gentle filmic S-curve with compressed highlight shoulder
        s_curve = x + 0.032 * math.sin(2.0 * math.pi * x) * (1.0 - 0.35 * x)
        # Soft shoulder above x = 0.78
        if x > 0.78:
            t = (x - 0.78) / 0.22
            s_curve -= 0.018 * (t * t) * (1.0 - t)
        base = s_curve * 4095.0

        # Subtle split toning: cool shadows (slight B lift), warm highlights (R+ / B-)
        shadow_w = (1.0 - x) ** 2.2
        high_w = x ** 1.6 * (1.0 - 0.55 * x)
        r = base + 34.0 * shadow_w + 26.0 * high_w
        g = base + 40.0 * shadow_w + 8.0 * high_w
        b = base + 52.0 * shadow_w - 28.0 * high_w

        rgb = []
        for ch, val in enumerate((r, g, b)):
            q = int(round(_clamp(val, 0.0, 4095.0)))
            if i > 0 and q < prev[ch]:
                q = prev[ch]
            prev[ch] = q
            rgb.append(q)
        values.extend(rgb)
    return struct.pack('<387H', *values)


def _adjust_sub7_contrast(stock_sub7):
    """Apply subtle Classic Chrome tonal weight while preserving 3 contrast tiers."""
    u16 = list(struct.unpack('<771H', stock_sub7))
    out = []
    for ch in range(3):
        seg = u16[ch * 257:(ch + 1) * 257]
        for i, val in enumerate(seg):
            x = i / 256.0
            # Mild shadow depth and highlight smoothness (factor within 0.96..1.03)
            factor = 1.0 - 0.035 * math.sin(2.0 * math.pi * x) * (1.0 - 0.4 * x)
            out.append(int(round(_clamp(val * factor, 0, 16383))))
    return struct.pack('<771H', *out)


def build_classic_chrome_block(stock_image):
    """Build a complete 4,760-byte Z7 creative rendering block for Classic Chrome."""
    base_ptr = stock_image.words(TABLE_28X8 + BASELINE_GROUP_INDEX * 32, 1)[0]
    block = bytearray(stock_image.read(base_ptr, BLOCK_SIZE))
    if len(block) != BLOCK_SIZE:
        raise ValueError('Unexpected Z7 creative baseline block size')

    # sub0: balanced color control baseline
    block[0x000:0x00C] = struct.pack('<6h', 128, 256, 256, 128, 3000, 3600)
    # sub1: shadow + highlight chroma rolloff
    block[0x00C:0x04E] = _build_sub1_rolloff()
    # sub2: 32-sector Classic Chrome Cb/Cr hue/saturation matrix
    block[0x04E:0x1CE] = _build_sub2_classic_chrome()
    # sub3 (+0x1CE..+0x252): keep stock color baseline
    # extra (+0x252..+0x558): 129-point RGB split-tone curve
    block[EXTRA_OFFSET:EXTRA_OFFSET + 0x306] = _build_extra_rgb_curve()
    # sub4, sub5, sub6: keep stock verified tables
    # sub7: 3-tier contrast brightness gain curve
    block[0xC92:0xC92 + 0x606] = _adjust_sub7_contrast(bytes(block[0xC92:0xC92 + 0x606]))
    return bytes(block)


def parse_cube_lut(text):
    """Parse an Adobe .cube 3D LUT text into (size, flat_rgb_triples).

    Reserved interface for future arbitrary Fuji / film .cube LUT fitting.
    """
    size = None
    triples = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('LUT_3D_SIZE'):
            size = int(line.split()[1])
            continue
        if line[0].isalpha():
            continue
        parts = line.split()
        if len(parts) == 3:
            triples.append((float(parts[0]), float(parts[1]), float(parts[2])))
    if size is None or len(triples) != size ** 3:
        raise ValueError('Invalid .cube 3D LUT: size header or sample count mismatch')
    return size, triples


def fit_cube_lut_to_z7_block(size, triples, base_block):
    """Fit a 3D .cube LUT into a 4,760-byte Z7 creative rendering block.

    Extracts the neutral-axis RGB curve into `extra` (+0x252) and estimates
    per-sector Cb/Cr saturation and hue rotation for `sub2` (+0x04E).
    """
    if len(base_block) != BLOCK_SIZE:
        raise ValueError('Base block must be 4,760 bytes')
    block = bytearray(base_block)

    def lookup(r, g, b):
        ri = _clamp(int(round(r * (size - 1))), 0, size - 1)
        gi = _clamp(int(round(g * (size - 1))), 0, size - 1)
        bi = _clamp(int(round(b * (size - 1))), 0, size - 1)
        return triples[bi * size * size + gi * size + ri]

    # 1. Neutral-axis RGB curve -> extra (129 x 3 u16)
    curve = []
    prev = [0, 0, 0]
    for i in range(129):
        x = i / 128.0
        r, g, b = lookup(x, x, x)
        for ch, val in enumerate((r, g, b)):
            q = int(round(_clamp(val * 4095.0, 0.0, 4095.0)))
            if i > 0 and q < prev[ch]:
                q = prev[ch]
            prev[ch] = q
            curve.append(q)
    block[EXTRA_OFFSET:EXTRA_OFFSET + 0x306] = struct.pack('<387H', *curve)

    # 2. Sample mid-luma chromatic ring to estimate 32-sector Cb/Cr matrix -> sub2
    def rgb_to_cbcr(r, g, b):
        cb = -0.168736 * r - 0.331264 * g + 0.500000 * b
        cr = 0.500000 * r - 0.418688 * g - 0.081312 * b
        return cb, cr

    words = []
    for sec in range(32):
        # Align with Z7 calibrated angle: sector 12 = 135 deg (Blue), 11.25 deg/sector
        theta = math.radians(sec * 11.25)
        cb_in = 0.25 * math.cos(theta)
        cr_in = 0.25 * math.sin(theta)
        y = 0.5
        r_in = _clamp(y + 1.402 * cr_in, 0.0, 1.0)
        g_in = _clamp(y - 0.344136 * cb_in - 0.714136 * cr_in, 0.0, 1.0)
        b_in = _clamp(y + 1.772 * cb_in, 0.0, 1.0)
        cb0, cr0 = rgb_to_cbcr(r_in, g_in, b_in)
        r_out, g_out, b_out = lookup(r_in, g_in, b_in)
        cb1, cr1 = rgb_to_cbcr(r_out, g_out, b_out)
        mag0 = math.hypot(cb0, cr0)
        mag1 = math.hypot(cb1, cr1)
        if mag0 > 1e-4:
            sat = _clamp(mag1 / mag0, 0.0, 2.0)
            dtheta = math.atan2(cr1, cb1) - math.atan2(cr0, cb0)
        else:
            sat, dtheta = 1.0, 0.0
        m00 = int(round(256.0 * sat * math.cos(dtheta)))
        m01 = int(round(-256.0 * sat * math.sin(dtheta)))
        words.extend((m00, m01, -m01, m00, 0, 0))
    block[0x04E:0x1CE] = struct.pack('<192h', *words)
    return bytes(block)


def add(plan, custom_block=None, profile_name='Classic Chrome'):
    """Append the film simulation block and redirect Toy's 9 stock pointers."""
    im = plan.image
    block = custom_block if custom_block is not None else build_classic_chrome_block(im)
    if len(block) != BLOCK_SIZE:
        raise ValueError(f'Film simulation block must be {BLOCK_SIZE} bytes')

    block_address = plan.alloc(block)
    new_ptrs8 = tuple(block_address + off for off in SUB_OFFSETS)
    new_extra = block_address + EXTRA_OFFSET

    ptrs8_addr = TABLE_28X8 + TARGET_GROUP_INDEX * 32
    extra_addr = CREATIVE_EXTRA_20 + TARGET_CREATIVE_INDEX * 4

    plan.edit(
        ptrs8_addr,
        struct.pack('<8I', *new_ptrs8),
        f'Z7 film-sim ({profile_name}) 8 sub-table pointers in {TARGET_SLOT_NAME} slot',
        expected=struct.pack('<8I', *TOY_EXPECTED_PTRS8),
    )
    plan.edit(
        extra_addr,
        struct.pack('<I', new_extra),
        f'Z7 film-sim ({profile_name}) RGB curve pointer in {TARGET_SLOT_NAME} slot',
        expected=struct.pack('<I', TOY_EXPECTED_EXTRA),
    )

    plan.features['film_sim'] = {
        'profile': profile_name,
        'replaced_slot': TARGET_SLOT_NAME,
        'group_index': TARGET_GROUP_INDEX,
        'creative_index': TARGET_CREATIVE_INDEX,
        'menu_name_modified': False,
        'block_address': hex(block_address),
        'block_size': BLOCK_SIZE,
        'block_sha256': hashlib.sha256(block).hexdigest(),
        'sub_table_pointers': [hex(p) for p in new_ptrs8],
        'extra_rgb_curve_pointer': hex(new_extra),
        'physical_camera_verified': False,
    }
