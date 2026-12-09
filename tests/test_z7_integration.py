import binascii
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from z30_extensions.build import build
from z30_extensions.cli import main as cli_main
from z30_extensions.container import detect_model, extract_eg, Z7_CONTAINER_SHA256
from z30_extensions.features import sound_layout_z7 as sl
from z30_extensions.platform import z7_380

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_7_0380.bin'
STOCK_FULL_SHA256 = '7f59d8993080203a12692cf6927a0a8218786d3f72230c04174f1563c506a6f6'
STOCK_MAIN_SHA256 = 'e6df1764323fb1c287159dd3ce1c84ac93c72b96ba6eb09c070295c093fecbff'


@unittest.skipUnless(FIRMWARE.exists(), 'local Z_7_0380.bin not present')
class Z7IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.container = FIRMWARE.read_bytes()
        cls.stock = extract_eg(cls.container)

    def test_container_detection_and_extraction(self):
        self.assertEqual(hashlib.sha256(self.container).hexdigest(), Z7_CONTAINER_SHA256)
        self.assertEqual(detect_model(self.container), 'z7')
        self.assertEqual(len(self.stock), 33052090)
        self.assertEqual(hashlib.sha256(self.stock).hexdigest(), STOCK_FULL_SHA256)
        self.assertEqual(hashlib.sha256(self.stock[:-2]).hexdigest(), STOCK_MAIN_SHA256)
        self.assertEqual(binascii.crc_hqx(self.stock, 0), 0)

    def test_stock_image_rejects_trailing_crc_read(self):
        im = z7_380.StockImage(self.stock)
        with self.assertRaises(ValueError):
            im.read(z7_380.BASE + len(self.stock) - 2, 2)

    def test_supported_presets_rebuild_cleanly(self):
        for preset in ('liveview-dual', 'shutter-sound', 'full'):
            with self.subTest(preset=preset):
                output, report = build(self.stock, preset, model='z7')
                self.assertEqual(binascii.crc_hqx(output, 0), 0)
                self.assertEqual(report['model'], 'Nikon Z7')
                self.assertEqual(report['firmware'], 'C 3.80')
                self.assertEqual(report['preset'], preset)
                self.assertGreater(len(output), len(self.stock))
                self.assertNotIn('m900', report['features'])
                if preset in ('liveview-dual', 'full'):
                    self.assertIn('liveview_dual', report['features'])
                    mask_addr = int(report['features']['liveview_dual']['mask_rom_address'], 16)
                    mask_off = mask_addr - z7_380.BASE
                    masks = struct.unpack('<9I', output[mask_off:mask_off + 36])
                    self.assertEqual(masks, (0xCCC,) * 6 + (0xCC0,) * 3)
                if preset == 'liveview-dual':
                    self.assertNotIn('shutter_sound', report['features'])
                if preset in ('shutter-sound', 'full'):
                    self.assertIn('shutter_sound', report['features'])
                    sound = report['features']['shutter_sound']
                    self.assertEqual(sound['setup_object'], hex(0xA1837BEC))
                    self.assertEqual(sound['audio_busy_flag'], hex(0xA188D190))
                    self.assertEqual(sound['custom_sound_id'], 17)
                    self.assertEqual(sound['label_slots'], f'{sl.LABEL_BASE}..{sl.LABEL_BASE + 25}')
                    self.assertNotIn(40, range(sl.LABEL_BASE, sl.LABEL_BASE + 26))
                    # Ensure vtable edit targets Page 411 (0x1066D41C), not Page 397 (0x1066D304).
                    edit_addrs = {int(e['offset'], 16) + z7_380.BASE for e in report['edits']}
                    self.assertIn(0x1066D41C, edit_addrs)
                    self.assertNotIn(0x1066D304, edit_addrs)
                if preset == 'shutter-sound':
                    self.assertNotIn('liveview_dual', report['features'])

    def test_z7_m900_preset_rejected(self):
        with self.assertRaises(ValueError):
            build(self.stock, 'm900', model='z7')

    def test_z7_film_sim_preset_and_cube_lut_interface(self):
        from z30_extensions.features.film_sim_z7 import (
            BLOCK_SIZE, CREATIVE_EXTRA_20, TABLE_28X8, TARGET_GROUP_INDEX,
            build_classic_chrome_block, fit_cube_lut_to_z7_block, parse_cube_lut,
        )

        output, report = build(self.stock, 'film-sim', model='z7')
        self.assertEqual(binascii.crc_hqx(output, 0), 0)
        self.assertEqual(report['preset'], 'film-sim')
        self.assertIn('film_sim', report['features'])
        self.assertNotIn('liveview_dual', report['features'])
        self.assertNotIn('shutter_sound', report['features'])
        self.assertNotIn('m900', report['features'])
        fs = report['features']['film_sim']
        self.assertEqual(fs['profile'], 'Classic Chrome')
        self.assertEqual(fs['replaced_slot'], 'Toy')
        self.assertFalse(fs['menu_name_modified'])
        self.assertEqual(fs['block_size'], BLOCK_SIZE)

        # Verify all 27 unrelated slots in 0x11712DC8 remain byte-identical to stock.
        for slot in range(28):
            off = (TABLE_28X8 + slot * 32) - z7_380.BASE
            if slot == TARGET_GROUP_INDEX:
                self.assertNotEqual(output[off:off + 32], self.stock[off:off + 32])
            else:
                self.assertEqual(output[off:off + 32], self.stock[off:off + 32])
        for cidx in range(20):
            off = (CREATIVE_EXTRA_20 + cidx * 4) - z7_380.BASE
            if cidx == 11:
                self.assertNotEqual(output[off:off + 4], self.stock[off:off + 4])
            else:
                self.assertEqual(output[off:off + 4], self.stock[off:off + 4])

        # Verify Z7 capacity ceiling never crosses 0x12000000 (32 MiB boundary).
        self.assertEqual(z7_380.BASE + z7_380.CAPACITY, 0x12000000)
        # Verify Classic Chrome extra RGB curve has a positive S-curve (midtone slope > linear 32.0/step).
        from z30_extensions.features.film_sim_z7 import EXTRA_OFFSET, _build_extra_rgb_curve
        cc_curve = struct.unpack('<387H', _build_extra_rgb_curve())
        g_vals = [cc_curve[i * 3 + 1] for i in range(129)]
        self.assertGreater((g_vals[80] - g_vals[48]) / 32.0, 32.0)

        # Verify .cube 3D LUT parser & trilinear fitter round-trip on an identity 2x2x2 LUT.
        cube_text = (
            'TITLE "Identity"\n'
            'LUT_3D_SIZE 2\n'
            '0.0 0.0 0.0\n1.0 0.0 0.0\n0.0 1.0 0.0\n1.0 1.0 0.0\n'
            '0.0 0.0 1.0\n1.0 0.0 1.0\n0.0 1.0 1.0\n1.0 1.0 1.0\n'
        )
        size, triples = parse_cube_lut(cube_text)
        self.assertEqual((size, len(triples)), (2, 8))
        base = build_classic_chrome_block(z7_380.StockImage(self.stock))
        fitted = fit_cube_lut_to_z7_block(size, triples, base)
        self.assertEqual(len(fitted), BLOCK_SIZE)
        # Identity 3D LUT must produce a linear 129-point curve (max error <= 1) and identity sub2 matrices.
        fit_curve = struct.unpack_from('<387H', fitted, EXTRA_OFFSET)
        for i in range(129):
            expected_q = round(i / 128.0 * 4095.0)
            for ch in range(3):
                self.assertLessEqual(abs(fit_curve[i * 3 + ch] - expected_q), 1)
        fit_sub2 = struct.unpack_from('<192h', fitted, 0x04E)
        for sec in range(32):
            self.assertEqual(fit_sub2[sec * 6:(sec + 1) * 6], (256, 0, 0, 256, 0, 0))
        with self.assertRaises(ValueError):
            parse_cube_lut('LUT_1D_SIZE 2\n0.0 0.0 0.0\n1.0 1.0 1.0\n')
        with self.assertRaises(ValueError):
            parse_cube_lut('LUT_3D_SIZE 1\n0.0 0.0 0.0\n')

    def test_cli_report_hashes_and_model_mismatch_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_bin = Path(tmp) / 'EG16100380.BIN'
            out_json = out_bin.with_suffix('.json')
            self.assertEqual(cli_main(['full', '--source', str(FIRMWARE), '--output', str(out_bin)]), 0)
            report = json.loads(out_json.read_text(encoding='utf-8'))
            self.assertEqual(report['source_sha256'], STOCK_FULL_SHA256)
            self.assertEqual(report['container_sha256'], Z7_CONTAINER_SHA256)
            self.assertEqual(report['input_sha256'], Z7_CONTAINER_SHA256)
            self.assertEqual(report['main_payload_size'], len(out_bin.read_bytes()) - 2)
            # Mismatched --model override must fail cleanly.
            bad_out = Path(tmp) / 'bad.BIN'
            with self.assertRaises(SystemExit) as ctx:
                cli_main(['full', '--source', str(FIRMWARE), '--model', 'z30', '--output', str(bad_out)])
            self.assertNotEqual(ctx.exception.code, 0)
            self.assertFalse(bad_out.exists())

    def test_prepare_wav_example_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / 'SHUTTER.WAV'
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'tools' / 'prepare_wav.py'), '--example', '1', str(wav_path)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            raw = wav_path.read_bytes()
            self.assertEqual(raw[:4], b'RIFF')
            self.assertEqual(raw[8:16], b'WAVEfmt ')
            self.assertEqual(struct.unpack_from('<HHIIHH', raw, 20), (1, 1, 8000, 16000, 2, 16))
            self.assertEqual(raw[36:40], b'data')
            # IEEE float WAV (format tag 3) must fail cleanly without a Python traceback.
            float_wav = Path(tmp) / 'float.wav'
            float_out = Path(tmp) / 'float_out.wav'
            float_wav.write_bytes(struct.pack(
                '<4sI4s4sIHHIIHH4sI4f', b'RIFF', 52, b'WAVE', b'fmt ',
                16, 3, 1, 8000, 32000, 4, 32, b'data', 16, 0.0, 0.1, -0.1, 0.0,
            ))
            bad = subprocess.run(
                [sys.executable, str(ROOT / 'tools' / 'prepare_wav.py'), str(float_wav), str(float_out)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertNotIn('Traceback', bad.stderr)
            self.assertIn('Error:', bad.stderr)


if __name__ == '__main__':
    unittest.main()
