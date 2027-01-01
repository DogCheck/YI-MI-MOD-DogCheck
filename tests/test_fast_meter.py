"""Replay the M1 AE confirmation step on actual ARM code, no camera I/O.

Build the extension first. Set M1_STOCK_TEXT to the decoded SYS02 if it is
not in ../stock32_sys02.dec. Requires Unicorn 2.x. No timing assumptions.
"""
from pathlib import Path
import json
import os
import struct
import unittest

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R0

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.getenv('M1_PEAK_BUILD', ROOT / 'build' / '7_32plus_mta'))
SITE, ALIAS = 0x36306C, 0x40000000
PARAM, STATE = 0xC14708D0, 0xC14707E0
PAGE, DIAL, MODE = 0xC09BC0DC, 0xC09C3038, 0xC14696E0
SP = 0x01010000
# Captured with P, fixed ISO 800, still live view on 3.2-f3.
PROFILE = (116, 105, 200, 1000, 200, 116, 132, 10, 86, 50, 78, 109, 116, 88, 112, 108, 4, 3)


class TestFastMeter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Path(os.environ.get('M1_STOCK_TEXT', ROOT.parent / 'stock32_sys02.dec')).read_bytes()
        cls.img = (BUILD / 'M1PLUS.BIN').read_bytes()
        cls.sym = json.loads((BUILD / 'symbols.json').read_text(encoding='utf-8'))

    def put(self, a, value):
        self.u.mem_write(a, struct.pack('<I', value))

    def word(self, a):
        return int.from_bytes(self.u.mem_read(a, 4), 'little')

    def reg(self, i):
        return self.u.reg_read(UC_ARM_REG_R0 + i)

    def run_arm(self, start, end):
        self.u.emu_start(start, end, count=100000)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_PC), end)

    def setUp(self):
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for a, size in [(0, 0x500000), (ALIAS, 0x900000), (0x15DA000, 0x100000),
                        (0x416A0000, 0x10000), (0x1000000, 0x20000),
                        (0xC09B0000, 0x20000), (0xC1400000, 0x200000)]:
            u.mem_map(a, size)
        if 'isp_sync' in self.sym:
            u.mem_map(0x4164f000,0x1000)
        if 'sound_load' in self.sym:
            u.mem_map(0x416cd000,0x5000)  # ext_begin initializes the relocated picker
        u.mem_write(0x2000, self.stock)
        u.mem_write(ALIAS+0x2000, self.stock)
        u.mem_write(0x15DA000, self.img)
        for a in [0x5118, 0x515C, 0x2CE8, 0x2D40, 0x290D0]:
            self.put(a, 0xE12FFF1E)  # No RTOS, cache or file writes in this test.
        self.put(PAGE, 0xC09B8088)
        self.put(DIAL, 1)
        self.put(MODE, 2)
        u.mem_write(PARAM, struct.pack('<18I', *PROFILE))
        self.put(STATE+4, 100)
        self.put(STATE+0x14, 3)
        self.put(STATE+0x1C, 112)
        self.put(STATE+0xB8, 3224)
        self.put(STATE+0xBC, 3224)

    def install(self):
        self.u.reg_write(UC_ARM_REG_SP, SP)
        self.run_arm(self.sym['ext_begin'], self.sym['dev_log_begin'])
        insn = self.word(ALIAS + SITE)
        self.put(SITE, insn)
        self.u.ctl_remove_cache(SITE-0x20, SITE+0x20)
        return insn

    def test_install(self):
        self.assertEqual(self.word(SITE), 0xE5961040)
        branch = self.install()
        self.assertEqual(branch >> 24, 0xEA)
        self.assertEqual(SITE+8+(branch & 0xFFFFFF)*4, self.sym['meter_confirm_v'])
        self.assertEqual(self.install(), branch)
        self.assertEqual(self.word(PARAM+0x40), 4)

    def test_skip_changed_code(self):
        for a in [SITE, 0x362FD8, 0x364060, 0x364064, 0x3640E0, 0x3653C4,
                  0x363068, 0x363070, 0x36309C]:
            before = self.word(ALIAS+a)
            self.put(ALIAS+a, before ^ 1)
            expected = self.word(ALIAS+SITE)
            self.assertEqual(self.install(), expected, hex(a))
            self.put(ALIAS+a, before)

    def step(self, ratio):
        # Run the real monitor prologues + BLs, so the checks of both saved
        # return addresses are exercised without fabricating a stack frame.
        u = self.u
        u.reg_write(UC_ARM_REG_SP, SP)
        u.reg_write(UC_ARM_REG_LR, 0x3620B0)
        self.put(SP, PARAM)
        self.put(SP+4, STATE)
        u.reg_write(UC_ARM_REG_R0, 1)
        u.reg_write(UC_ARM_REG_R0+2, SP+0x200)
        self.run_arm(0x365344, 0x3653B0)
        # Replace only the camera's sensor input, not its response algorithm.
        u.mem_write(STATE+0xE1, b'\x01')
        self.run_arm(0x3653B4, 0x364078)
        u.reg_write(UC_ARM_REG_R0, ratio)
        self.run_arm(0x3640B0, 0x3640E4)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), SP-28-56)
        self.assertEqual(self.reg(6), STATE)
        self.assertEqual(self.reg(9), ratio)
        self.assertEqual(self.reg(11), PARAM)
        return self.word(STATE+4), self.word(STATE+0x18), self.reg(0)

    def test_response(self):
        for ratio in [40, 65, 75, 150, 200, 300, 600]:
            self.setUp()
            old = [self.step(ratio)[0] for _ in range(6)]
            self.setUp()
            self.install()
            new = [self.step(ratio)[0] for _ in range(6)]
            print('ratio', ratio, 'stock', old, 'P-AE2', new)
            self.assertEqual(old[:3], [100, 100, 100])
            self.assertEqual(new[0], 100)
            self.assertGreater(new[1], 100)
            self.assertEqual(old[3:], new[1:4])
            self.assertEqual(self.word(self.sym['meter_fast_hits']), 1)
            self.assertEqual(self.word(PARAM+0x40), 4)

    def test_no_change_outside_band(self):
        seq = [100, 109, 110, 125, 132, 100, 100, 100, 78, 81, 95, 10, 10,
               10, 100, 100, 100, 1000, 1000, 2000, 100, 100, 100]
        stock = [self.step(x) for x in seq]
        self.setUp()
        self.install()
        self.assertEqual([self.step(x) for x in seq], stock)
        self.assertEqual(self.word(self.sym['meter_fast_hits']), 0)

    def test_registers_and_guards(self):
        self.install()
        u = self.u
        sentinels = [0x511000+i for i in range(13)]
        sentinels[5:8] = [STATE, PARAM, 200]
        self.put(SP+24, 0x3640E4)
        self.put(SP+80, 0x3653C8)
        def load(expected):
            for i, x in enumerate(sentinels):
                u.reg_write(UC_ARM_REG_R0+i, x)
            u.reg_write(UC_ARM_REG_SP, SP)
            u.reg_write(UC_ARM_REG_LR, 0x13579C)
            self.run_arm(SITE, SITE+4)
            self.assertEqual([self.reg(i) for i in range(13)], [sentinels[0], expected]+sentinels[2:])
            self.assertEqual(u.reg_read(UC_ARM_REG_SP), SP)
            self.assertEqual(u.reg_read(UC_ARM_REG_LR), 0x13579C)
        load(2)
        for a, x in [(DIAL, 0), (DIAL, 2), (DIAL, 3), (DIAL, 4), (MODE, 1), (PAGE, 0),
                     (SP+24, 0x364008), (SP+80, 0x364994), (0xC1513908, 1),
                     (0xC15147C8, 1), (0xC15147C8, 2), (0xC15147C8, 3),
                     (0xC15147B4, 1), (0xC15147B8, 1), (0xC15147C0, 2),
                     (STATE+0xE6, 1), (0xC1401123, 1), (0xC1514787, 1),
                     (PARAM+0x40, 3), (PARAM+0x28, 90), (PARAM+0x18, 144)]:
            prev = self.word(a)
            self.put(a, x)
            load(3 if a == PARAM+0x40 else 4)
            self.put(a, prev)
        for x in (0, 10, 11, 77, 78, 100, 132, 133, 999, 1000, 32767):
            sentinels[7] = x
            load(2 if (10 < x < 78 or 132 < x < 1000) else 4)


if __name__ == '__main__':
    unittest.main(verbosity=2)
