"""Offline PC preview and Unicorn emulation verification for Z7 film-sim blocks.

1. PC preview: applies a Z7 4,760-byte creative block (sub1 luma-chroma rolloff,
   sub2 32-sector Cb/Cr matrix, extra 129-point RGB curve) to an image or a
   synthetic color chart, outputting a side-by-side comparison.
2. Unicorn verification: executes native Z7 get_pc_tables (0x10194038) for all
   28 Picture Control slots (0..27) on both stock and patched images.
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.film_sim_z7 import (
    BLOCK_SIZE,
    EXTRA_OFFSET,
    GET_PC_TABLES_FN,
    SUB_OFFSETS,
    TARGET_GROUP_INDEX,
    Z7_SECTOR_BT601_DEG,
    build_classic_chrome_block,
)
from z30_extensions.platform.z7_380 import BASE, StockImage


def apply_block_to_rgb_array(rgb_u8, block):
    """Approximate Z7 creative rendering (sub1 + sub2 + extra) on an HxWx3 uint8 array."""
    import numpy as np

    if len(block) != BLOCK_SIZE:
        raise ValueError(f'Expected {BLOCK_SIZE}-byte Z7 creative block')

    sub1 = np.array(struct.unpack_from('<33h', block, 0x00C), dtype=np.float32) / 256.0
    sub2 = np.array(struct.unpack_from('<192h', block, 0x04E), dtype=np.float32).reshape(32, 6) / 256.0
    extra = np.array(struct.unpack_from('<387H', block, EXTRA_OFFSET), dtype=np.float32).reshape(129, 3) / 4095.0

    img = rgb_u8.astype(np.float32) / 255.0
    r, g, b = img[..., 0], img[..., 1], img[..., 2]

    # BT.601 YCbCr transform
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = -0.168736 * r - 0.331264 * g + 0.500000 * b
    cr = 0.500000 * r - 0.418688 * g - 0.081312 * b

    # 1. sub2: 32-sector hue/saturation 2x2 matrix using Z7's verified non-contiguous hardware sector angles
    order = np.argsort(np.array(Z7_SECTOR_BT601_DEG, dtype=np.float32))
    sorted_angles = np.array(Z7_SECTOR_BT601_DEG, dtype=np.float32)[order]
    sorted_sub2 = sub2[order]
    # Append wrap-around entry at sorted_angles[0] + 360 for seamless circular interpolation
    angles_ext = np.concatenate([sorted_angles, sorted_angles[:1] + 360.0])
    sub2_ext = np.concatenate([sorted_sub2, sorted_sub2[:1]], axis=0)

    angle = np.degrees(np.arctan2(cr, cb)) % 360.0
    angle_wrapped = np.where(angle < angles_ext[0], angle + 360.0, angle)
    idx1 = np.clip(np.searchsorted(angles_ext, angle_wrapped, side='right'), 1, 32)
    idx0 = idx1 - 1
    span = np.maximum(angles_ext[idx1] - angles_ext[idx0], 1e-6)
    frac = (angle_wrapped - angles_ext[idx0]) / span

    m00 = sub2_ext[idx0, 0] * (1.0 - frac) + sub2_ext[idx1, 0] * frac
    m01 = sub2_ext[idx0, 1] * (1.0 - frac) + sub2_ext[idx1, 1] * frac
    m10 = sub2_ext[idx0, 2] * (1.0 - frac) + sub2_ext[idx1, 2] * frac
    m11 = sub2_ext[idx0, 3] * (1.0 - frac) + sub2_ext[idx1, 3] * frac
    off0 = (sub2_ext[idx0, 4] * (1.0 - frac) + sub2_ext[idx1, 4] * frac) * 0.5
    off1 = (sub2_ext[idx0, 5] * (1.0 - frac) + sub2_ext[idx1, 5] * frac) * 0.5

    cb2 = m00 * cb + m01 * cr + off0
    cr2 = m10 * cb + m11 * cr + off1

    # 2. sub1: 33-point luma-to-chroma rolloff
    yi = np.clip(y * 32.0, 0.0, 32.0)
    y0 = np.floor(yi).astype(np.int32)
    y1 = np.minimum(y0 + 1, 32)
    yf = yi - y0
    chroma_gain = sub1[y0] * (1.0 - yf) + sub1[y1] * yf
    cb2 *= chroma_gain
    cr2 *= chroma_gain

    # Inverse YCbCr -> RGB
    r2 = np.clip(y + 1.402 * cr2, 0.0, 1.0)
    g2 = np.clip(y - 0.344136 * cb2 - 0.714136 * cr2, 0.0, 1.0)
    b2 = np.clip(y + 1.772 * cb2, 0.0, 1.0)

    # 3. extra: 129-point per-channel RGB curve
    out = np.empty_like(img)
    for ch, plane in enumerate((r2, g2, b2)):
        pos = np.clip(plane * 128.0, 0.0, 128.0)
        i0 = np.floor(pos).astype(np.int32)
        i1 = np.minimum(i0 + 1, 128)
        f = pos - i0
        out[..., ch] = extra[i0, ch] * (1.0 - f) + extra[i1, ch] * f

    return np.clip(np.round(out * 255.0), 0, 255).astype(np.uint8)


def make_synthetic_chart(width=512, height=320):
    """Generate a synthetic test chart (grayscale ramp, hue wheel strip, skin/sky patches)."""
    import numpy as np

    img = np.zeros((height, width, 3), dtype=np.uint8)
    # Top band: grayscale ramp 0..255
    ramp = np.linspace(0, 255, width, dtype=np.uint8)
    img[0:80, :, :] = ramp[None, :, None]

    # Middle band: full HSV hue rainbow at saturation 0.75, value 0.85
    for x in range(width):
        h = (x / width) * 6.0
        c = 0.85 * 0.75
        m = 0.85 - c
        k = c * (1.0 - abs(h % 2.0 - 1.0))
        if h < 1: rgb = (c, k, 0)
        elif h < 2: rgb = (k, c, 0)
        elif h < 3: rgb = (0, c, k)
        elif h < 4: rgb = (0, k, c)
        elif h < 5: rgb = (k, 0, c)
        else: rgb = (c, 0, k)
        img[80:200, x, :] = [int((v + m) * 255) for v in rgb]

    # Bottom band: classic photographic reference patches (sky, foliage, skin, brick, shadow)
    patches = [
        (65, 130, 215),   # Blue sky
        (45, 155, 165),   # Cyan water
        (62, 128, 72),    # Foliage green
        (218, 174, 146),  # Fair skin
        (175, 122, 92),   # Tan skin
        (195, 62, 58),    # Brick red
        (230, 198, 92),   # Warm yellow
        (36, 40, 46),     # Deep shadow
    ]
    pw = width // len(patches)
    for idx, color in enumerate(patches):
        img[200:320, idx * pw:(idx + 1) * pw, :] = color
    return img


def verify_unicorn(stock_bytes):
    """Emulate Z7 native get_pc_tables (0x10194038) for all 28 slots on stock vs patched."""
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import (
        UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
        UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15,
    )

    candidate, report = build(stock_bytes, 'film-sim', model='z7')
    fs = report['features']['film_sim']
    expected_block_addr = int(fs['block_address'], 16)

    stack = 0x60000000
    ram = 0x50000000
    stop = 0x600FF000

    def run_all_28(image_bytes):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
        u.mem_map(BASE, (len(image_bytes) + 4095) & ~4095)
        u.mem_write(BASE, image_bytes)
        u.mem_map(ram, 0x10000)
        u.mem_map(stack, 0x100000)
        results = {}
        for slot in range(28):
            out8, out9, out_extra = ram + 0x100, ram + 0x200, ram + 0x300
            u.mem_write(out8, b'\xCC' * 32)
            u.mem_write(out9, b'\xCC' * 36)
            u.mem_write(out_extra, b'\xCC' * 4)
            u.reg_write(UC_ARM_REG_R0, slot)
            u.reg_write(UC_ARM_REG_R1, out8)
            u.reg_write(UC_ARM_REG_R2, out9)
            u.reg_write(UC_ARM_REG_R3, out_extra)
            u.reg_write(UC_ARM_REG_SP, stack + 0xF0000)
            u.reg_write(UC_ARM_REG_LR, stop | 1)
            u.emu_start(GET_PC_TABLES_FN | 1, stop, timeout=5000000, count=20000)
            if u.reg_read(UC_ARM_REG_PC) != stop:
                raise ValueError(f'get_pc_tables did not return for slot {slot}')
            p8 = struct.unpack('<8I', u.mem_read(out8, 32))
            p9 = struct.unpack('<9I', u.mem_read(out9, 36))
            extra = struct.unpack('<I', u.mem_read(out_extra, 4))[0]
            results[slot] = (p8, p9, extra)
        return results

    stock_res = run_all_28(stock_bytes)
    patch_res = run_all_28(candidate)

    for slot in range(28):
        if slot == TARGET_GROUP_INDEX:
            p8, p9, extra = patch_res[slot]
            want_p8 = tuple(expected_block_addr + off for off in SUB_OFFSETS)
            want_extra = expected_block_addr + EXTRA_OFFSET
            if p8 != want_p8 or p9 != (0,) * 9 or extra != want_extra:
                raise ValueError(f'Patched slot {slot} pointers mismatch: got {(p8, p9, extra)}')
        else:
            if patch_res[slot] != stock_res[slot]:
                raise ValueError(f'Unrelated Picture Control slot {slot} was modified!')

    return {
        'feature': 'film_sim',
        'profile': fs['profile'],
        'candidate_sha256': report['sha256'],
        'slots_verified': 28,
        'target_slot': TARGET_GROUP_INDEX,
        'target_block_address': fs['block_address'],
        'unrelated_slots_unchanged': 27,
        'passed': True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True, help='Original Z_7_0380.bin')
    parser.add_argument('--input', type=Path, help='Input photo (JPG/PNG) for PC preview')
    parser.add_argument('--output', type=Path, help='Output side-by-side preview image path')
    parser.add_argument('--synthetic-chart', action='store_true', help='Use built-in synthetic test chart')
    parser.add_argument('--verify-unicorn', action='store_true', help='Run Unicorn 28-slot get_pc_tables verification')
    args = parser.parse_args()
    if not args.verify_unicorn and not args.output:
        parser.error('Specify --verify-unicorn and/or --output <path>')

    stock = extract_eg(args.source.read_bytes())

    if args.verify_unicorn:
        print(json.dumps(verify_unicorn(stock), indent=2))

    if args.output:
        import numpy as np
        from PIL import Image

        im = StockImage(stock)
        block = build_classic_chrome_block(im)
        if args.input:
            src_rgb = np.array(Image.open(args.input).convert('RGB'))
        elif args.synthetic_chart:
            src_rgb = make_synthetic_chart()
        else:
            parser.error('Specify --input <image> or --synthetic-chart with --output')
        dst_rgb = apply_block_to_rgb_array(src_rgb, block)
        combined = np.concatenate([src_rgb, dst_rgb], axis=1)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(combined).save(args.output)
        print(f'Saved side-by-side preview (left=original, right=Classic Chrome): {args.output}')


if __name__ == '__main__':
    main()
