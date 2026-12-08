"""Small optional Unicorn fixture for target functions, with explicit RAM input.

No filesystem, camera, MMIO or GPU model. Initialized stock scatter bytes are
copied by the fixture; property storage is seeded from native descriptors.
"""
import struct
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *
from z30_extensions.platform import z30_120, z7_380

RAM, STACK, STOP = 0x50000000, 0x60000000, 0x600FF000

MODEL_CONFIG = {
    'z30': {
        'platform': z30_120,
        'scatter_map_base': 0xC1800000,
        'scatter_map_size': 0x100000,
        'log_stub': 0x10236DD8,
        'extra_ptr': (0xC2ABCA34, z30_120.BASE + 0x1F61B61),
        'prop_groups': 0x114F774C,
        'prop_group_limit': 0x56,
        'prop_descriptors': 0x114EB97C,
    },
    'z7': {
        'platform': z7_380,
        'scatter_map_base': 0xA1800000,
        'scatter_map_size': 0x200000,
        'log_stub': None,
        'extra_ptr': None,
        'prop_groups': 0x114D8D9C,
        'prop_group_limit': 0x56,
        'prop_descriptors': 0x114D09AC,
    },
}


class Context:
    def __init__(self, stock, image, model='z30'):
        if model not in MODEL_CONFIG:
            raise ValueError(f'Unsupported model: {model}')
        self.cfg = cfg = MODEL_CONFIG[model]
        platform = cfg['platform']
        self.stock = platform.StockImage(stock)
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
        u.mem_map(platform.BASE, (len(image) + 4095) & ~4095)
        u.mem_write(platform.BASE, image)
        u.mem_map(RAM, 0x100000)
        u.mem_map(STACK, 0x100000)
        u.mem_map(cfg['scatter_map_base'], cfg['scatter_map_size'])
        source, destination, size, _ = platform.SCATTER
        u.mem_write(destination, image[source - platform.BASE:source - platform.BASE + size])
        self.mapped = {p for a, b, _ in u.mem_regions() for p in range(a, b + 1, 4096)}
        if cfg['extra_ptr'] is not None:
            ptr_addr, ptr_val = cfg['extra_ptr']
            self.map(ptr_addr, 4)
            u.mem_write(ptr_addr, struct.pack('<I', ptr_val))
        if cfg['log_stub'] is not None:
            def log(emulator, address, size, data):
                emulator.reg_write(UC_ARM_REG_PC, emulator.reg_read(UC_ARM_REG_LR))
            u.hook_add(UC_HOOK_CODE, log, begin=cfg['log_stub'], end=cfg['log_stub'])
        self.properties = {}

    def map(self, address, size):
        for page in range(address & ~4095, (address + size + 4095) & ~4095, 4096):
            if page not in self.mapped:
                self.u.mem_map(page, 4096)
                self.mapped.add(page)

    def seed(self, key, value=None):
        offset = self.cfg['prop_groups'] + (key >> 8) * 28 + 12
        start, count = struct.unpack('<2H', self.stock.read(offset, 4))
        if key >> 8 >= self.cfg['prop_group_limit'] or key & 255 >= count:
            raise ValueError('Unknown property descriptor')
        kind, length, storage, source = self.stock.words(self.cfg['prop_descriptors'] + (start + (key & 255)) * 16, 4)
        self.map(storage, length)
        self.u.mem_write(storage, self.stock.read(source, length))
        self.properties[key] = (storage, length)
        if value is not None:
            self.set(key, value)

    def set(self, key, value):
        storage, length = self.properties[key]
        if length != 4:
            raise ValueError('Fixture only sets scalar 32-bit properties')
        self.u.mem_write(storage, struct.pack('<I', value & 0xFFFFFFFF))

    def call(self, address, args=(), limit=3000000):
        u = self.u
        registers = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
                     UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11)
        saved = [0x11220000 + i for i in range(8)]
        for register, value in zip(registers, saved): u.reg_write(register, value)
        for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            u.reg_write(register, value)
        u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(address | 1, STOP, timeout=30000000, count=limit)
        if u.reg_read(UC_ARM_REG_PC) != STOP:
            raise ValueError(f'Function did not return at {u.reg_read(UC_ARM_REG_PC):#x}')
        if [u.reg_read(register) for register in registers] != saved or u.reg_read(UC_ARM_REG_SP) != STACK + 0xF0000:
            raise ValueError('Target function violated preserved-register/stack contract')
        return u.reg_read(UC_ARM_REG_R0)

    def block(self, start, stop):
        self.u.reg_write(UC_ARM_REG_SP, STACK + 0xF0000)
        self.u.reg_write(UC_ARM_REG_LR, STOP | 1)
        self.u.emu_start(start | 1, stop, timeout=30000000, count=100000)
        if self.u.reg_read(UC_ARM_REG_PC) != stop or self.u.reg_read(UC_ARM_REG_SP) != STACK + 0xF0000:
            raise ValueError('Native block did not reach its bounded continuation')
