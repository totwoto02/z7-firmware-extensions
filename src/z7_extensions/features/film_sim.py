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

# Baseline template slot for unmodified auxiliary sub-tables: Creative #9 ('Pure'), group index 17.
# Pure has the most neutral stock sub3..sub7 tables among Z7's colored creative controls.
BASELINE_GROUP_INDEX = 17

BLOCK_SIZE = 0x1298  # 4,760 bytes
SUB_OFFSETS = (0x000, 0x00C, 0x04E, 0x1CE, 0x558, 0x58A, 0x68C, 0xC92)
EXTRA_OFFSET = 0x252  # 129 x 3 interleaved RGB 12-bit tone curve (774 bytes)

# Exact Z7 hardware 32-sector hue angles (degrees relative to Blue axis at sector 12 = 0 deg),
# empirically recovered from stock Z7 'Blue' (group 21) sub2 rotation matrices.
# Z7 divides each quadrant by slope tan(theta) = k/4 (k = -4..+4) in four non-contiguous blocks:
#   sec  0..7 : 225.00 -> 306.87 deg (ascending)
#   sec  8..16:  45.00 -> 315.00 deg (descending across 0 deg Blue axis)
#   sec 17..24: 216.87 -> 135.00 deg (descending across 180 deg Amber/Sepia axis)
#   sec 25..31:  53.13 -> 126.87 deg (ascending)
Z7_SECTOR_REL_BLUE_DEG = tuple(
    (270.0 + math.degrees(math.atan((s - 4) / 4.0))) % 360.0 if s < 8 else
    (-math.degrees(math.atan((s - 12) / 4.0))) % 360.0 if s <= 16 else
    (180.0 - math.degrees(math.atan((s - 20) / 4.0))) % 360.0 if s <= 24 else
    (90.0 + math.degrees(math.atan((s - 28) / 4.0))) % 360.0
    for s in range(32)
)

# Pure Blue (0, 0, 1) angle in standard BT.601 Cb/Cr polar coordinates: atan2(-0.081312, 0.5) = 350.76 deg.
BLUE_BT601_DEG = math.degrees(math.atan2(-0.081312, 0.500000)) % 360.0
Z7_SECTOR_BT601_DEG = tuple((BLUE_BT601_DEG + deg) % 360.0 for deg in Z7_SECTOR_REL_BLUE_DEG)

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


def _cyclic_dist(a, b, period=360.0):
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

    Uses Z7's verified hardware sector angles (relative to Blue axis = 0 deg) so
    blending is smooth across all four non-contiguous hardware quadrant seams:
      0.0 deg   (sec 12) -> Cool Blue sky
      118.0 deg (sec 30) -> Restrained Red
      180.0 deg (sec 20) -> Warm Amber/Skin/Sepia
      241.0 deg (sec  2) -> Deep muted Pine/Foliage Green
    """
    # Smoothly blended physical-angle targets: (center_deg_rel_blue, width_deg, sat_delta, hue_deg_delta)
    influences = (
        (0.0,   55.0, -0.20, -6.0),   # Deep muted cyan-blue sky (shift toward cyan)
        (118.0, 48.0, -0.15, +2.5),   # Restrained reds
        (180.0, 48.0, -0.05, -2.0),   # Natural warm skin tones & amber
        (241.0, 55.0, -0.17, +5.0),   # Deep muted pine/cyan greens (shift toward cyan)
    )
    words = []
    for sec in range(32):
        angle = Z7_SECTOR_REL_BLUE_DEG[sec]
        sat = 0.96
        hue_deg = 0.0
        for center_deg, width_deg, d_sat, d_hue in influences:
            dist = _cyclic_dist(angle, center_deg, 360.0)
            if dist < width_deg:
                w = 0.5 * (1.0 + math.cos(math.pi * dist / width_deg))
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
    midtone contrast (positive S-curve slope > 1 around x = 0.5), and
    gentle warm highlight rolloff.
    """
    values = []
    prev = [0, 0, 0]
    for i in range(129):
        x = i / 128.0
        # Positive filmic S-curve: deepens lower shadows, firms midtone contrast, rolls off highlights.
        s_curve = x - 0.032 * math.sin(2.0 * math.pi * x) * (1.0 - 0.35 * x)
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
    # sub3 (+0x1CE..+0x252): keep neutral Pure baseline
    # extra (+0x252..+0x558): 129-point RGB split-tone curve
    block[EXTRA_OFFSET:EXTRA_OFFSET + 0x306] = _build_extra_rgb_curve()
    # sub4, sub5, sub6, sub7: keep verified neutral Pure tables (sub7 is a non-monotonic bell gain table)
    return bytes(block)


def parse_cube_lut(text):
    """Parse an Adobe .cube 3D LUT text into (size, flat_rgb_triples).

    Rejects 1D LUTs and validates size >= 2 and domain bounds.
    """
    size = None
    domain_min = (0.0, 0.0, 0.0)
    domain_max = (1.0, 1.0, 1.0)
    triples = []
    for raw_line in text.splitlines():
        line = raw_line.split('#', 1)[0].strip()
        if not line:
            continue
        if line.startswith('LUT_1D_SIZE'):
            raise ValueError('1D .cube LUT is not supported; supply a 3D LUT (LUT_3D_SIZE)')
        if line.startswith('LUT_3D_SIZE'):
            size = int(line.split()[1])
            continue
        if line.startswith('DOMAIN_MIN'):
            parts = line.split()[1:]
            if len(parts) != 3:
                raise ValueError('Invalid DOMAIN_MIN in .cube LUT')
            domain_min = tuple(float(p) for p in parts)
            continue
        if line.startswith('DOMAIN_MAX'):
            parts = line.split()[1:]
            if len(parts) != 3:
                raise ValueError('Invalid DOMAIN_MAX in .cube LUT')
            domain_max = tuple(float(p) for p in parts)
            continue
        if line[0].isalpha():
            continue
        parts = line.split()
        if len(parts) == 3:
            triples.append((float(parts[0]), float(parts[1]), float(parts[2])))
    if size is None or size < 2 or len(triples) != size ** 3:
        raise ValueError('Invalid .cube 3D LUT: size header or sample count mismatch')
    if any(hi <= lo for lo, hi in zip(domain_min, domain_max)):
        raise ValueError('Invalid .cube 3D LUT: DOMAIN_MAX must exceed DOMAIN_MIN')
    if domain_min != (0.0, 0.0, 0.0) or domain_max != (1.0, 1.0, 1.0):
        # Normalize non-unit output domain to [0.0, 1.0] if specified.
        scale = tuple(hi - lo for lo, hi in zip(domain_min, domain_max))
        triples = [
            ((r - domain_min[0]) / scale[0], (g - domain_min[1]) / scale[1], (b - domain_min[2]) / scale[2])
            for r, g, b in triples
        ]
    return size, triples


def fit_cube_lut_to_z7_block(size, triples, base_block):
    """Fit a 3D .cube LUT into a 4,760-byte Z7 creative rendering block.

    Uses trilinear interpolation to extract the neutral-axis RGB curve into
    `extra` (+0x252) and samples Z7's verified hardware sector angles in
    BT.601 Cb/Cr space for `sub2` (+0x04E).
    """
    if len(base_block) != BLOCK_SIZE:
        raise ValueError('Base block must be 4,760 bytes')
    if size < 2 or len(triples) != size ** 3:
        raise ValueError('Invalid 3D LUT size or sample count')
    block = bytearray(base_block)

    def lookup(r, g, b):
        rx = _clamp(r, 0.0, 1.0) * (size - 1)
        gx = _clamp(g, 0.0, 1.0) * (size - 1)
        bx = _clamp(b, 0.0, 1.0) * (size - 1)
        r0 = min(int(math.floor(rx)), size - 2)
        g0 = min(int(math.floor(gx)), size - 2)
        b0 = min(int(math.floor(bx)), size - 2)
        fr, fg, fb = rx - r0, gx - g0, bx - b0
        c000 = triples[b0 * size * size + g0 * size + r0]
        c100 = triples[b0 * size * size + g0 * size + (r0 + 1)]
        c010 = triples[b0 * size * size + (g0 + 1) * size + r0]
        c110 = triples[b0 * size * size + (g0 + 1) * size + (r0 + 1)]
        c001 = triples[(b0 + 1) * size * size + g0 * size + r0]
        c101 = triples[(b0 + 1) * size * size + g0 * size + (r0 + 1)]
        c011 = triples[(b0 + 1) * size * size + (g0 + 1) * size + r0]
        c111 = triples[(b0 + 1) * size * size + (g0 + 1) * size + (r0 + 1)]
        out = []
        for ch in range(3):
            c00 = c000[ch] * (1.0 - fr) + c100[ch] * fr
            c10 = c010[ch] * (1.0 - fr) + c110[ch] * fr
            c01 = c001[ch] * (1.0 - fr) + c101[ch] * fr
            c11 = c011[ch] * (1.0 - fr) + c111[ch] * fr
            c0 = c00 * (1.0 - fg) + c10 * fg
            c1 = c01 * (1.0 - fg) + c11 * fg
            out.append(c0 * (1.0 - fb) + c1 * fb)
        return out[0], out[1], out[2]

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

    # 2. Sample mid-luma chromatic ring at Z7's exact hardware sector angles -> sub2
    def rgb_to_cbcr(r, g, b):
        cb = -0.168736 * r - 0.331264 * g + 0.500000 * b
        cr = 0.500000 * r - 0.418688 * g - 0.081312 * b
        return cb, cr

    words = []
    for sec in range(32):
        theta = math.radians(Z7_SECTOR_BT601_DEG[sec])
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
