"""Optional native M900 and WAV routine checks using a user-supplied stock file."""
import argparse
import binascii
import json
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from native_runtime import Context, RAM, STACK, STOP
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_SP,
)
from z30_extensions.container import detect_model, extract_eg
from z30_extensions.build import build
from z30_extensions.features.long_exposure import GETTER, KEY
from z30_extensions.features.sound_layout import MAX_DATA
from z30_extensions.features import sound_layout_z7 as z7_sl
from z30_extensions.platform import z7_380


def verify_m900(stock, image):
    sessions = [Context(stock, data) for data in (stock, image)]
    keys = (KEY, 0x1823, 0x1D0C, 0x1901, 0x205, 0x213, 0x3E05, 0x3100, 0x1818, 0x577, 0x20E)
    for s in sessions:
        for key in keys: s.seed(key)
        s.set(0x1D0C, 1); s.set(0x1901, 0); s.set(KEY, 0)
    reads = []
    for stored in (0, 1, 2, 0xFFFFFFFF):
        for index, s in enumerate(sessions):
            s.set(KEY, stored)
            s.u.mem_write(RAM, b'\xCC' * 12)
            if s.call(GETTER, (KEY, RAM + 4)) != 1:
                raise ValueError('Flag read failed')
            expected = 1 if index else stored
            if int.from_bytes(s.u.mem_read(RAM + 4, 4), 'little') != expected:
                raise ValueError('Extended flag override incorrect')
            if bytes(s.u.mem_read(RAM, 4)) != b'\xCC' * 4 or bytes(s.u.mem_read(RAM + 8, 4)) != b'\xCC' * 4:
                raise ValueError('Flag read overwrote adjacent memory')
            if s.call(0x101993DE, (KEY,)) != expected or s.call(0x10465984, (KEY,)) != expected:
                raise ValueError('Native wrapper does not observe override')
            storage, _ = s.properties[KEY]
            if int.from_bytes(s.u.mem_read(storage, 4), 'little') != stored:
                raise ValueError('Persisted flag RAM was modified')
            reads.append({'stock_or_candidate': index, 'stored': stored, 'observed': expected})
    for key in (0x205, 0x213, 0x3E05, 0x3100, 0x1823):
        for value in (0, 1, 900, 0xFFFFFFFF):
            for s in sessions:
                s.set(key, value)
                if s.call(0x101993DE, (key,)) != value:
                    raise ValueError('Unrelated property changed')
    modes = []
    for name, mode in (('P', 0x1D), ('S', 0x1E), ('A', 0x1F), ('M', 0x20)):
        bounds = []
        for index, s in enumerate(sessions):
            s.set(KEY, 0); s.set(0x1823, mode)
            extended = int(index == 1 and name == 'M')
            if s.call(0x103349DA) != extended:
                raise ValueError('Native M-only gate changed')
            s.block(0x104946BE, 0x104946D8)
            gui = s.u.reg_read(UC_ARM_REG_R0)
            s.u.reg_write(UC_ARM_REG_R0, mode)
            s.block(0x10230AB8, 0x10230AD6)
            capture = s.u.reg_read(UC_ARM_REG_R6)
            if gui != (900 if extended else 32) or capture != gui:
                raise ValueError('GUI/capture bound mismatch')
            bounds.append(gui)
        modes.append({'mode': name, 'stock_and_candidate_bounds': bounds})
    seconds = (60, 90, 120, 180, 240, 300, 480, 600, 720, 900)
    for value in seconds:
        if sessions[1].call(0x10353EF4, (value,)) != value * 10000:
            raise ValueError('Native duration encoding mismatch')
    enumeration, request_decodes = [], []
    for name, mode in (('P', 0x1D), ('S', 0x1E), ('A', 0x1F), ('M', 0x20)):
        for index, s in enumerate(sessions):
            s.set(0x1823, mode); s.set(0x1818, 0); s.set(0x577, 0); s.set(0x20E, 1)
            # Only normal speed/type availability arrays are synthetic. The
            # native enumerator itself decides to append extended entries.
            for key, values in ((0x205, (288, 0, -120)), (0x20E, (1, 2, 3)), (0x213, seconds)):
                if s.call(0x1023744E, (key, RAM + 0x2000)) != 1:
                    raise ValueError('Native option record lookup failed')
                record_index = int.from_bytes(s.u.mem_read(RAM + 0x2000, 4), 'little')
                record = 0xC18AC27C + record_index * 32
                pointer = int.from_bytes(s.u.mem_read(record + 12, 4), 'little')
                s.map(pointer, len(values) * 4)
                s.u.mem_write(pointer, struct.pack('<' + 'I' * len(values), *[v & 0xFFFFFFFF for v in values]))
                s.u.mem_write(record + 8, struct.pack('<I', len(values)))
            buffer = RAM + 0x3000
            s.u.mem_write(buffer - 4, b'\xCC' * 0x20C)
            count = s.call(0x1035348C, (buffer, 0x200))
            values = list(struct.unpack('<' + 'I' * count, s.u.mem_read(buffer, count * 4)))
            extended = [v * 10000 for v in seconds] if index and name == 'M' else []
            if count != 5 + len(extended) or [v for v in values if v in [x * 10000 for x in seconds]] != extended:
                raise ValueError('Native speed enumeration mismatch')
            if bytes(s.u.mem_read(buffer - 4, 4)) != b'\xCC' * 4 or bytes(s.u.mem_read(buffer + 0x200, 8)) != b'\xCC' * 8:
                raise ValueError('Native enumeration overwrote guards')
            enumeration.append({'mode': name, 'stock_or_candidate': index, 'count': count})
            for value in (60, 900, 901):
                s.u.mem_write(RAM + 0x4000, b'\xCC' * 8)
                result = s.call(0x10353616, (value * 10000, RAM + 0x4000, RAM + 0x4004))
                accepted = bool(index and name == 'M' and value <= 900)
                if result != (0x2001 if accepted else 0x201C):
                    raise ValueError('Native speed request acceptance mismatch')
                if accepted and struct.unpack('<2I', s.u.mem_read(RAM + 0x4000, 8)) != (1, value):
                    raise ValueError('Native speed request decode mismatch')
                request_decodes.append({'mode': name, 'stock_or_candidate': index, 'seconds': value, 'accepted': accepted})
    return {'flag_reads': reads, 'unrelated_property_comparisons': 20, 'mode_bounds': modes,
            'duration_conversions': len(seconds), 'speed_enumeration': enumeration,
            'request_decodes': request_decodes, 'physical_exposure_verified': False}


def verify_wav(stock, image, report, model='z30'):
    s = Context(stock, image, model=model)
    f = {k: int(v, 16) for k, v in report['features']['shutter_sound']['functions'].items()}
    input_address, output_address = RAM + 0x10000, RAM + 0x30000
    def wav(samples):
        data = struct.pack('<' + 'h' * len(samples), *samples)
        return struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', len(data) + 36, b'WAVE', b'fmt ',
                           16, 1, 1, 8000, 16000, 2, 16, b'data', len(data)) + data
    rng = random.Random(530)
    vectors = [[0], [-32768], [32767], [-32768, 32767, 0, -1, 1],
               [rng.randint(-32768, 32767) for _ in range(55)],
               [rng.randint(-32768, 32767) for _ in range(MAX_DATA // 2)]]
    for samples in vectors:
        payload = wav(samples)
        s.u.mem_write(input_address, payload)
        if s.call(f['validate'], (input_address, len(payload))) != len(samples) * 2:
            raise ValueError('Valid WAV rejected')
        size = len(samples) * 24
        s.u.mem_write(output_address - 4, b'\xCC' * (size + 8))
        if s.call(f['convert'], (input_address + 44, output_address, len(samples) * 2)) != size:
            raise ValueError('PCM output length incorrect')
        expected = []
        for i, x in enumerate(samples):
            y = samples[min(i + 1, len(samples) - 1)]
            for step in range(6):
                numerator = 6 * x + (y - x) * step
                value = abs(numerator) // 6 * (1 if numerator >= 0 else -1)
                expected.extend((value, value))
        if bytes(s.u.mem_read(output_address, size)) != struct.pack('<' + 'h' * len(expected), *expected):
            raise ValueError('PCM conversion differs from reference')
        if bytes(s.u.mem_read(output_address - 4, 4)) != b'\xCC' * 4 or bytes(s.u.mem_read(output_address + size, 4)) != b'\xCC' * 4:
            raise ValueError('PCM output overwrote guards')
    valid = wav([-32768, 0, 32767])
    invalid = []
    for offset in (0, 4, 8, 12, 16, 20, 22, 24, 28, 32, 34, 36, 40):
        data = bytearray(valid); data[offset] ^= 1; invalid.append(data)
    invalid.extend((b'', valid[:43], valid[:-1], valid + b'X', wav([0] * 8641), wav([])))
    for payload in invalid:
        s.u.mem_write(input_address, bytes(payload))
        if s.call(f['validate'], (input_address, len(payload))) != 0:
            raise ValueError('Invalid WAV accepted')
    return {'pcm_vectors': len(vectors), 'invalid_wavs_rejected': len(invalid),
            'abi_and_buffer_guards': True, 'speaker_or_filesystem_verified': False}


def verify_z7_sound_hooks(stock, image, report):
    """Execute all Z7 shutter-sound hooks and state transitions in Unicorn."""
    f = {k: int(v, 16) for k, v in report['features']['shutter_sound']['functions'].items()}

    def make_ctx():
        ctx = Context(stock, image, model='z7')
        ctx.map(0xA21AB000, 0x2000)
        ctx.map(0xA200D000, 0x2000)
        ctx.map(0x50100000, 0x100000)
        return ctx

    def stub(ctx, address, handler):
        addr = address & ~1
        def _hook(u, pc, size, user_data):
            handler(u)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        return ctx.u.hook_add(UC_HOOK_CODE, _hook, begin=addr, end=addr)

    def make_alloc(base=0x50100000):
        cursor = [base]
        def _alloc(u):
            sz = u.reg_read(UC_ARM_REG_R0)
            ptr = cursor[0]
            cursor[0] = (ptr + sz + 31) & ~31
            u.reg_write(UC_ARM_REG_R0, ptr)
        return _alloc

    # 1. Native Z7 range checker 0x100A2C04(val, 0, 0x12) must accept 17 and reject 18.
    ctx = make_ctx()
    if ctx.call(0x100A2C04, (z7_sl.CUSTOM_SOUND_ID, 0, 0x12)) != 1 or ctx.call(0x100A2C04, (18, 0, 0x12)) != 0:
        raise ValueError('Native Z7 sound_id range check mismatch')

    # 2. ensure + get + cas + open
    ctx = make_ctx()
    stub(ctx, 0x1016FE38, make_alloc())
    stub(ctx, 0x103FBB5C, lambda u: None)
    nav_calls = []
    stub(ctx, 0x10404C42, lambda u: nav_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1))))
    if ctx.call(f['get']) != 0:
        raise ValueError('get() before ensure() must return 0')
    if ctx.call(f['open']) != 0 or nav_calls != [(2, z7_sl.PAGE_INDEX)]:
        raise ValueError('open() failed to initialize and open root sound page')
    state = ctx.call(f['get'])
    if state == 0 or (state & 31):
        raise ValueError('ensure() returned invalid aligned state pointer')
    if struct.unpack('<I', ctx.u.mem_read(state + z7_sl.PAGE_OFFSET + 4, 4))[0] != z7_sl.SETUP_OBJECT:
        raise ValueError('Root page parent does not point to Z7 Page 411 SETUP_OBJECT')
    if ctx.call(f['cas'], (state + z7_sl.BUSY, 0, 2)) != 1 or ctx.call(f['cas'], (state + z7_sl.BUSY, 0, 3)) != 0:
        raise ValueError('CAS behavior mismatch')
    if ctx.call(f['cas'], (state + z7_sl.BUSY, 2, 0)) != 1:
        raise ValueError('CAS release failed')
    # open() must clear stale RESULT when BUSY == 0.
    ctx.u.mem_write(state + z7_sl.RESULT, struct.pack('<I', 7))
    if ctx.call(f['open']) != 0 or struct.unpack('<I', ctx.u.mem_read(state + z7_sl.RESULT, 4))[0] != 0:
        raise ValueError('open() failed to clear stale RESULT when idle')

    # 3. load (valid WAV, missing file, read error, invalid WAV, close error, busy)
    ctx = make_ctx()
    stub(ctx, 0x1016FE38, make_alloc())
    wav_data = struct.pack('<4sI4s4sIHHIIHH4sI4h', b'RIFF', 44, b'WAVE', b'fmt ',
                           16, 1, 1, 8000, 16000, 2, 16, b'data', 8, 0, 1000, -1000, 500)
    fs_mode = ['ok']
    opened_paths = []
    raw_closes = []
    def stub_set_path(u):
        u.mem_write(u.reg_read(UC_ARM_REG_R0), struct.pack('<I', u.reg_read(UC_ARM_REG_R1)))
    def stub_open(u):
        obj = u.reg_read(UC_ARM_REG_R0)
        pptr = struct.unpack('<I', u.mem_read(obj, 4))[0]
        opened_paths.append(bytes(u.mem_read(pptr, 32)).split(b'\0', 1)[0].decode('ascii'))
        if fs_mode[0] == 'missing':
            u.reg_write(UC_ARM_REG_R0, 0x04390001)
        else:
            u.mem_write(obj + 8, struct.pack('<I', 7))
            u.reg_write(UC_ARM_REG_R0, z7_sl.SUCCESS)
    def stub_read(u):
        buf = u.reg_read(UC_ARM_REG_R1)
        out_len = u.reg_read(UC_ARM_REG_R3)
        if fs_mode[0] == 'read_fail':
            u.reg_write(UC_ARM_REG_R0, 0x04390002)
        elif fs_mode[0] == 'invalid':
            u.mem_write(buf, b'BAD!')
            u.mem_write(out_len, struct.pack('<I', 4))
            u.reg_write(UC_ARM_REG_R0, z7_sl.SUCCESS)
        else:
            u.mem_write(buf, wav_data)
            u.mem_write(out_len, struct.pack('<I', len(wav_data)))
            u.reg_write(UC_ARM_REG_R0, z7_sl.SUCCESS)
    def stub_close(u):
        u.reg_write(UC_ARM_REG_R0, 0x04390003 if fs_mode[0] == 'close_fail' else z7_sl.SUCCESS)
    def stub_raw_close(u):
        raw_closes.append(u.reg_read(UC_ARM_REG_R0))
        u.reg_write(UC_ARM_REG_R0, 1 if fs_mode[0] == 'close_fail' else 0)
    stub(ctx, 0x102D8562, stub_set_path)
    stub(ctx, 0x102D8566, stub_open)
    stub(ctx, 0x102D86D8, stub_read)
    stub(ctx, 0x102D85F2, stub_close)
    stub(ctx, 0x1027BFCC, stub_raw_close)
    state = ctx.call(f['ensure'])
    if ctx.call(f['load'], (1,)) != 1 or opened_paths[-1] != 'A:\\SHUTTER\\1.WAV':
        raise ValueError('Valid WAV load failed')
    if struct.unpack('<I', ctx.u.mem_read(state + z7_sl.LENGTH, 4))[0] != 8 * 12:
        raise ValueError('Loaded PCM length incorrect')
    for mode, err_code in (('missing', 1), ('read_fail', 2), ('invalid', 3), ('close_fail', 4)):
        fs_mode[0] = mode
        if ctx.call(f['load'], (0,)) != 0:
            raise ValueError(f'load() unexpectedly succeeded in mode {mode}')
        if struct.unpack('<I', ctx.u.mem_read(state + z7_sl.RESULT, 4))[0] != err_code:
            raise ValueError(f'load() error code mismatch in mode {mode}')
    # Recover deferred raw fd close on next load.
    fs_mode[0] = 'ok'
    if ctx.call(f['load'], (0,)) != 1 or 7 not in raw_closes:
        raise ValueError('Deferred file descriptor close recovery failed')

    # 4. trigger + start + stop + complete (property keys 0x138D/0x0578, AUDIO_BUSY_FLAG=0xA188D190, burst cancel)
    ctx = make_ctx()
    stub(ctx, 0x1016FE38, make_alloc())
    stub(ctx, 0x1016FE4A, lambda u: None)
    queued_jobs = []
    stops = [0]
    def stub_queue(u):
        msg, job_ptr = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        rec_ptr, cb_ptr, _ = struct.unpack('<3I', u.mem_read(job_ptr, 12))
        queued_jobs.append((msg, cb_ptr, bytes(u.mem_read(rec_ptr, 36))))
        u.reg_write(UC_ARM_REG_R0, 1)
    def stub_stop(u):
        stops[0] += 1
        u.reg_write(UC_ARM_REG_R0, 1)
    stub(ctx, 0x100A2D78, stub_queue)
    stub(ctx, 0x101BFC1C, stub_stop)
    ctx.seed(0x138D, 0)
    ctx.seed(0x0578, 1)
    state = ctx.call(f['ensure'])
    ctx.u.mem_write(state + z7_sl.ENABLED, struct.pack('<I', 1))
    ctx.u.mem_write(state + z7_sl.LENGTH, struct.pack('<I', 2400))
    # Reject when native audio busy, silent OFF, or movie mode ON.
    ctx.u.mem_write(z7_sl.AUDIO_BUSY_FLAG, b'\x01')
    if ctx.call(f['trigger']) != 0:
        raise ValueError('trigger() did not respect AUDIO_BUSY_FLAG')
    ctx.u.mem_write(z7_sl.AUDIO_BUSY_FLAG, b'\x00')
    ctx.set(0x0578, 0)
    if ctx.call(f['trigger']) != 0:
        raise ValueError('trigger() fired with silent photography OFF')
    ctx.set(0x0578, 1)
    ctx.set(0x138D, 1)
    if ctx.call(f['trigger']) != 0:
        raise ValueError('trigger() fired in movie mode')
    ctx.set(0x138D, 0)
    if ctx.call(f['trigger']) != 1 or len(queued_jobs) != 1:
        raise ValueError('trigger() failed to queue audio job')
    msg, cb_ptr, rec_bytes = queued_jobs[0]
    if msg != 0x0418001E or cb_ptr != 0x101BFA29 or rec_bytes[28] != z7_sl.CUSTOM_SOUND_ID:
        raise ValueError('Queued audio job fields mismatch')
    info = RAM + 0x5000
    ctx.u.mem_write(info, struct.pack('<2I', z7_sl.CUSTOM_SOUND_ID, 0))
    ctx.call(f['complete'], (0x04180022, info))
    if ctx.call(f['trigger']) != 1 or stops[0] != 1:
        raise ValueError('Burst re-trigger failed to stop playing sound')
    # Burst cancel with non-zero status must start pending sound without RESULT=7.
    ctx.u.mem_write(info, struct.pack('<2I', z7_sl.CUSTOM_SOUND_ID, 1))
    ctx.call(f['complete'], (0x04180023, info))
    if len(queued_jobs) != 2 or struct.unpack('<I', ctx.u.mem_read(state + z7_sl.RESULT, 4))[0] != 0:
        raise ValueError('Burst cancellation dropped pending sound or set false error')
    # Real failure while BUSY==3 must report RESULT=7 and unlock BUSY=0.
    ctx.u.mem_write(info, struct.pack('<2I', z7_sl.CUSTOM_SOUND_ID, 0))
    ctx.call(f['complete'], (0x04180022, info))
    ctx.u.mem_write(info, struct.pack('<2I', z7_sl.CUSTOM_SOUND_ID, 1))
    ctx.call(f['complete'], (0x04180023, info))
    if struct.unpack('<I', ctx.u.mem_read(state + z7_sl.RESULT, 4))[0] != 7 or struct.unpack('<I', ctx.u.mem_read(state + z7_sl.BUSY, 4))[0] != 0:
        raise ValueError('Audio failure did not record RESULT=7 or unlock BUSY')

    # 5. config trampoline (0x1006BD54 -> 0x1002D804 -> config -> 0x1006B794)
    ctx = make_ctx()
    stub(ctx, 0x1016FE38, make_alloc())
    parser_calls = []
    def stub_parser(u):
        p = u.reg_read(UC_ARM_REG_R0)
        parser_calls.append((p, struct.unpack('<3I', u.mem_read(p, 12))))
        u.reg_write(UC_ARM_REG_R0, 1)
    stub(ctx, 0x1006B794, stub_parser)
    state = ctx.call(f['ensure'])
    ctx.u.mem_write(state + z7_sl.LENGTH, struct.pack('<I', 4800))
    ctx.u.mem_write(0xA21AB994 + 28, bytes([z7_sl.CUSTOM_SOUND_ID]))
    ctx.u.mem_write(0xA21AB994 + 32, struct.pack('<I', f['complete'] | 1))
    orig_cfg = RAM + 0x6000
    ctx.u.mem_write(orig_cfg, struct.pack('<3I', 0xAABBCCDD, 0x1234, 0x5678))
    ctx.u.reg_write(UC_ARM_REG_R0, orig_cfg)
    ctx.u.reg_write(UC_ARM_REG_R1, 0xCAFEBABE)
    ctx.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
    ctx.u.emu_start(0x1006BD54 | 1, 0x1006BD58, count=5000)
    if ctx.u.reg_read(UC_ARM_REG_PC) != 0x1006BD58 or parser_calls[-1][1] != (0x01010502, 4800, 0):
        raise ValueError('Config trampoline custom path failed')
    ctx.u.mem_write(0xA21AB994 + 32, struct.pack('<I', 0x1006BC47))
    ctx.u.reg_write(UC_ARM_REG_R0, orig_cfg)
    ctx.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
    ctx.u.emu_start(0x1006BD54 | 1, 0x1006BD58, count=5000)
    if parser_calls[-1] != (orig_cfg, (0xAABBCCDD, 0x1234, 0x5678)):
        raise ValueError('Config trampoline stock passthrough failed')

    # 6. data hook (0x1006BFE6) custom + stock continuation (0x1006BFF0)
    ctx = make_ctx()
    stub(ctx, 0x1016FE38, make_alloc())
    writer_calls = []
    def stub_writer(u):
        p = u.reg_read(UC_ARM_REG_R0)
        writer_calls.append((struct.unpack('<6I', u.mem_read(p, 24)), u.reg_read(UC_ARM_REG_R1)))
        u.reg_write(UC_ARM_REG_R0, 1)
    stub(ctx, 0x1006B94A, stub_writer)
    state = ctx.call(f['ensure'])
    ctx.u.mem_write(state + z7_sl.LENGTH, struct.pack('<I', 4800))
    ctx.u.mem_write(0xA21AB994 + 28, bytes([z7_sl.CUSTOM_SOUND_ID]))
    ctx.u.mem_write(0xA21AB994 + 32, struct.pack('<I', f['complete'] | 1))
    if ctx.call(0x1006BFE6, (0xDEAD0001,)) != 1 or writer_calls[-1] != ((state + z7_sl.PCM_OFFSET, 4800, 1, 0, 0, 0), 0xDEAD0001):
        raise ValueError('Data hook custom path failed')
    ctx.u.mem_write(0xA21AB994 + 28, bytes([4]))
    ctx.u.reg_write(UC_ARM_REG_R0, 0xBEEF0002)
    ctx.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
    ctx.u.reg_write(UC_ARM_REG_LR, STOP | 1)
    ctx.u.emu_start(0x1006BFE6 | 1, 0x1006BFF0, count=5000)
    if (ctx.u.reg_read(UC_ARM_REG_PC) != 0x1006BFF0 or ctx.u.reg_read(UC_ARM_REG_R4) != 0xA21AB994
            or ctx.u.reg_read(UC_ARM_REG_R5) != 0xA188D190 or ctx.u.reg_read(UC_ARM_REG_R6) != 0xBEEF0002):
        raise ValueError('Data hook stock continuation failed')

    # 7. shot hook (0x10072728 -> 0x10072730)
    ctx = make_ctx()
    cb_calls = []
    cb_addr = RAM + 0x7000
    ctx.u.mem_write(cb_addr, bytes.fromhex('7047'))
    ctx.u.hook_add(UC_HOOK_CODE, lambda u, pc, sz, ud: cb_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1))),
                   begin=cb_addr, end=cb_addr)
    ctx.u.reg_write(UC_ARM_REG_R2, cb_addr | 1)
    ctx.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
    ctx.u.emu_start(0x10072728 | 1, 0x10072730, count=5000)
    if cb_calls != [(0x04190004, STACK + 0xF0000)] or ctx.u.reg_read(UC_ARM_REG_LR) != 0x10072731:
        raise ValueError('Shot hook failed')

    # 8. getter + labels + render + setup_init + row + route + action
    ctx = make_ctx()
    stub(ctx, 0x1016FE38, make_alloc())
    written_slots = {}
    def stub_label(u):
        sptr, slot = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        written_slots[slot] = bytes(u.mem_read(sptr, 32)).split(b'\0', 1)[0].decode('ascii')
    stub(ctx, 0x103FBB5C, stub_label)
    rendered_texts = []
    stub(ctx, 0x103FCF0E, lambda u: u.reg_write(UC_ARM_REG_R0, 0x2000 + u.reg_read(UC_ARM_REG_R2)))
    stub(ctx, 0x103FCF5C, lambda u: u.reg_write(UC_ARM_REG_R0, 0x3000 + u.reg_read(UC_ARM_REG_R1)))
    stub(ctx, 0x103FAEBE, lambda u: u.reg_write(UC_ARM_REG_R0, 0x4000 + u.reg_read(UC_ARM_REG_R0)))
    stub(ctx, 0x103FB344, lambda u: rendered_texts.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1))))
    nav_calls, sel_calls, draw_calls = [], [], []
    stub(ctx, 0x10404C42, lambda u: nav_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1))))
    stub(ctx, 0x10402BC2, lambda u: sel_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1))))
    stub(ctx, 0x103FAC5A, lambda u: draw_calls.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2))))
    orig_setup_hits = []
    stub(ctx, 0x104C1A4A, lambda u: orig_setup_hits.append(u.reg_read(UC_ARM_REG_R0)))

    state = ctx.call(f['ensure'])
    ctx.u.mem_write(0xA200DA5C + 2 * 4, struct.pack('<I', z7_sl.STATE_ANCHOR))
    if (ctx.call(0x103FCCC2, (2, z7_sl.PAGE_INDEX)) != state + z7_sl.PAGE_OFFSET
            or ctx.call(0x103FCCC2, (2, z7_sl.FILES_INDEX)) != state + z7_sl.FILES_OFFSET
            or ctx.call(0x103FCCC2, (2, z7_sl.SWITCH_INDEX)) != state + z7_sl.SWITCH_OFFSET
            or ctx.call(0x103FCCC2, (2, 411)) != z7_sl.SETUP_OBJECT
            or ctx.call(0x103FCCC2, (7, 0)) != 0):
        raise ValueError('Getter hook dispatch failed')

    ctx.call(f['labels'])
    if set(written_slots) != set(range(z7_sl.LABEL_BASE, z7_sl.LABEL_BASE + 26)) or 40 in written_slots:
        raise ValueError('Dynamic string slot bounds or slot-40 isolation failed')

    # render root page (with non-zero widget container at [page+36])
    root_page = state + z7_sl.PAGE_OFFSET
    ctx.u.mem_write(root_page + 36, struct.pack('<I', 0x50110000))
    ctx.call(f['render'], (root_page,))
    if (0x4000 + z7_sl.HEADER_OBJECT_ID, z7_sl.LABEL_TITLE) not in rendered_texts:
        raise ValueError('render() did not update header object 0x203 with title slot')

    # setup_init on Page 411 vtable[0]
    vtable0 = struct.unpack_from('<I', image, 0x1066D41C - z7_380.BASE)[0]
    ctx.call(vtable0, (z7_sl.SETUP_OBJECT,))
    if orig_setup_hits != [z7_sl.SETUP_OBJECT]:
        raise ValueError('setup_init did not chain to Page 411 native init')

    # row hook on Page 411 vs Page 397
    ctrl_buf = RAM + 0x8000
    ctx.u.mem_write(ctrl_buf + 24, struct.pack('<H', z7_sl.ENTRY_ID))
    written_slots.clear()
    ctx.u.reg_write(UC_ARM_REG_R0, z7_sl.SETUP_OBJECT)
    ctx.u.reg_write(UC_ARM_REG_R1, ctrl_buf)
    ctx.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
    ctx.u.emu_start(0x1040389A | 1, 0x104038A4, count=50000)
    if not written_slots or ctx.u.reg_read(UC_ARM_REG_R8) != z7_sl.SETUP_OBJECT:
        raise ValueError('row hook failed on Page 411 ENTRY_ID')
    written_slots.clear()
    ctx.u.reg_write(UC_ARM_REG_R0, 0xA1837984)
    ctx.u.reg_write(UC_ARM_REG_R1, ctrl_buf)
    ctx.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
    ctx.u.emu_start(0x1040389A | 1, 0x104038A4, count=50000)
    if written_slots:
        raise ValueError('row hook unexpectedly fired on unrelated Page 397')

    # route + action (open_switch / open_files / file_apply / switch_apply / preview / reload + Z flag on NULL fallback)
    ctx.u.mem_write(root_page + 22, struct.pack('<2H', 0, 0))
    if ctx.call(0x1048B3FA, (root_page, 0x239)) != 0x3A0 or len(draw_calls) != 1:
        raise ValueError('open_switch route/redraw failed')
    ctx.u.mem_write(root_page + 22, struct.pack('<2H', 0, 1))
    if ctx.call(0x1048B3FA, (root_page, 0x252)) != 0x3A0 or len(draw_calls) != 2:
        raise ValueError('open_files route/redraw failed')
    # preview with no loaded sound must record RESULT=1 (File not found).
    ctx.u.mem_write(root_page + 22, struct.pack('<2H', 0, 2))
    if ctx.call(0x1048B3FA, (root_page, 0x239)) != 0x3A0 or struct.unpack('<I', ctx.u.mem_read(state + z7_sl.RESULT, 4))[0] != 1:
        raise ValueError('preview without loaded file did not set RESULT=1')
    # switch_apply ON (row 1) when LENGTH > 0 and OFF (row 0) must toggle ENABLED and return to root page.
    switch_page = state + z7_sl.SWITCH_OFFSET
    ctx.u.mem_write(state + z7_sl.LENGTH, struct.pack('<I', 2400))
    ctx.u.mem_write(switch_page + 22, struct.pack('<2H', 0, 1))
    if ctx.call(0x1048B3FA, (switch_page, 0x239)) != 0x3A0 or struct.unpack('<I', ctx.u.mem_read(state + z7_sl.ENABLED, 4))[0] != 1:
        raise ValueError('switch_apply ON failed')
    ctx.u.mem_write(switch_page + 22, struct.pack('<2H', 0, 0))
    if ctx.call(0x1048B3FA, (switch_page, 0x239)) != 0x3A0 or struct.unpack('<I', ctx.u.mem_read(state + z7_sl.ENABLED, 4))[0] != 0:
        raise ValueError('switch_apply OFF failed')
    # preview when LENGTH > 0, BUSY == 0, movie == 0, native audio idle must queue playback.
    ctx.seed(0x138D, 0)
    preview_jobs = []
    stub(ctx, 0x100A2D78, lambda u: (preview_jobs.append(u.reg_read(UC_ARM_REG_R0)), u.reg_write(UC_ARM_REG_R0, 1)))
    ctx.u.mem_write(root_page + 22, struct.pack('<2H', 0, 2))
    if ctx.call(0x1048B3FA, (root_page, 0x239)) != 0x3A0 or preview_jobs != [0x0418001E]:
        raise ValueError('preview action failed to queue audio job')
    # preview while BUSY != 0 must record RESULT=5 (Sound busy).
    if ctx.call(0x1048B3FA, (root_page, 0x239)) != 0x3A0 or struct.unpack('<I', ctx.u.mem_read(state + z7_sl.RESULT, 4))[0] != 5:
        raise ValueError('preview while busy did not set RESULT=5')
    ctx.u.mem_write(state + z7_sl.BUSY, struct.pack('<I', 0))
    # file_apply (row 2 -> 2.WAV) and reload (row 3) must invoke filesystem load cleanly.
    loaded_files = []
    stub(ctx, 0x102D8562, lambda u: u.mem_write(u.reg_read(UC_ARM_REG_R0), struct.pack('<I', u.reg_read(UC_ARM_REG_R1))))
    def stub_open_action(u):
        obj = u.reg_read(UC_ARM_REG_R0)
        pptr = struct.unpack('<I', u.mem_read(obj, 4))[0]
        loaded_files.append(bytes(u.mem_read(pptr, 32)).split(b'\0', 1)[0].decode('ascii'))
        u.mem_write(obj + 8, struct.pack('<I', 9))
        u.reg_write(UC_ARM_REG_R0, z7_sl.SUCCESS)
    def stub_read_action(u):
        u.mem_write(u.reg_read(UC_ARM_REG_R1), wav_data)
        u.mem_write(u.reg_read(UC_ARM_REG_R3), struct.pack('<I', len(wav_data)))
        u.reg_write(UC_ARM_REG_R0, z7_sl.SUCCESS)
    stub(ctx, 0x102D8566, stub_open_action)
    stub(ctx, 0x102D86D8, stub_read_action)
    stub(ctx, 0x102D85F2, lambda u: u.reg_write(UC_ARM_REG_R0, z7_sl.SUCCESS))
    files_page = state + z7_sl.FILES_OFFSET
    ctx.u.mem_write(files_page + 22, struct.pack('<2H', 0, 2))
    if ctx.call(0x1048B3FA, (files_page, 0x239)) != 0x3A0 or loaded_files[-1] != 'A:\\SHUTTER\\2.WAV':
        raise ValueError('file_apply action failed to load 2.WAV')
    ctx.u.mem_write(root_page + 22, struct.pack('<2H', 0, 3))
    if ctx.call(0x1048B3FA, (root_page, 0x239)) != 0x3A0 or loaded_files[-1] != 'A:\\SHUTTER\\2.WAV':
        raise ValueError('reload action failed to reload selected 2.WAV')
    ctx.u.reg_write(UC_ARM_REG_R0, 0)
    ctx.u.reg_write(UC_ARM_REG_R1, 0x239)
    ctx.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
    ctx.u.emu_start(0x1048B3FA | 1, 0x1048B406, count=5000)
    if ctx.u.reg_read(UC_ARM_REG_R9) != 0x3A0 or ((ctx.u.reg_read(UC_ARM_REG_CPSR) >> 30) & 1) != 1:
        raise ValueError('route fallback lost Z flag or r9=0x3a0')

    return {
        'native_sound_id_range_check': {'id_17': 1, 'id_18': 0},
        'ensure_get_cas_open': True,
        'load_and_error_paths': 6,
        'trigger_start_stop_complete': {'queued_jobs': len(queued_jobs), 'stops': stops[0], 'burst_cancel_handled': True},
        'config_trampoline': True,
        'data_hook': True,
        'shot_hook': True,
        'getter_labels_render_row_route_setup_init': True,
        'slot_40_untouched': True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--extracted-eg', action='store_true')
    parser.add_argument('--model', choices=['z30', 'z7'],
                        help='Override auto-detected camera model')
    args = parser.parse_args()
    supplied = args.source.read_bytes()
    model = detect_model(supplied, extracted=args.extracted_eg)
    if args.model and args.model != model:
        parser.error(f'Model override {args.model!r} does not match detected firmware {model!r}')
    stock = supplied if args.extracted_eg else extract_eg(supplied)
    image, report = build(stock, 'full', model=model)
    if binascii.crc_hqx(image, 0): raise ValueError('Candidate CRC mismatch')
    result = {'model': model, 'candidate_sha256': report['sha256'],
              'wav': verify_wav(stock, image, report, model=model), 'passed': True,
              'limitations': 'Synthetic property/stack RAM; no full camera, GUI pixels, speaker or sensor exposure.'}
    if model == 'z30':
        result['m900'] = verify_m900(stock, image)
    elif model == 'z7':
        result['z7_sound_hooks'] = verify_z7_sound_hooks(stock, image, report)
    print(json.dumps(result, indent=2))


if __name__ == '__main__': main()
