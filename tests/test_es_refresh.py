"""Replay the screen-task wait and timeout dispatch on ARM, without camera I/O.

Use the same image and decoded SYS02 as test_fast_meter.py. Only the RTOS
wait, event-clear service and peripherals are stubbed; the event word,
request structure, screen task and linked ES code run as built.
"""
import unittest
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR
from test_fast_meter import TestFastMeter as _Base, SP, ALIAS, PAGE, DIAL

SITE, WAIT = 0x288D4, 0x1959B4
TV, LAST, REQ = 0xC1406890, 0xC15147F8, 0xC1417DCC


class TestScreenWait(unittest.TestCase):
    setUpClass = classmethod(_Base.setUpClass.__func__)
    put, word, reg, run_arm = _Base.put, _Base.word, _Base.reg, _Base.run_arm

    init_arm = _Base.setUp

    def setUp(self):
        self.init_arm()
        self.put(0xC140E75C, 100)
        self.put(REQ, 0x12AAB8)
        self.put(REQ+4, 15)
        self.put(REQ+8, 1)
        self.put(TV, 4000)
        self.put(LAST, 4000)
        self.put(0x28494, 0xE12FFF1E)
        self.u.hook_add(UC_HOOK_CODE, self.wait, begin=WAIT, end=WAIT)

    def install(self):
        self.u.reg_write(UC_ARM_REG_SP, SP)
        self.run_arm(self.sym['ext_begin'], self.sym['dev_log_begin'])
        branch = self.word(ALIAS+SITE)
        self.put(SITE, branch)
        self.u.ctl_remove_cache(SITE-0x20, SITE+0x20)
        return branch

    def wait(self, u, _, size, user):
        self.assertEqual(tuple(self.reg(i) for i in range(4)), (100, self.mask, 1, SP+4))
        delay = self.word(u.reg_read(UC_ARM_REG_SP))
        self.delays.append(delay)
        self.assertLessEqual(len(self.delays), 5)
        rc = -50
        if len(self.delays) == self.at:
            if self.field:
                self.put(*self.field)
            if self.result is not None:
                rc = self.result
                if not rc:
                    self.put(SP+4, 1)
        u.reg_write(UC_ARM_REG_R0, rc & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def cycle(self, at=1, field=None, result=None, bits=2, timeout=165, mask=0xC9):
        self.delays, self.at, self.field, self.result, self.mask = [], at, field, result, mask
        self.u.reg_write(UC_ARM_REG_SP, SP)
        self.put(SP+4, bits)
        self.u.reg_write(UC_ARM_REG_R0+4, timeout & 0xFFFFFFFF)
        self.u.reg_write(UC_ARM_REG_R0+5, mask)
        # 288D8 was the start of the previous dispatch. Invalidate its
        # translated block before reusing that address as an end breakpoint.
        self.u.ctl_remove_cache(0x288C4, 0x289D8)
        self.run_arm(0x288C4, 0x288D8)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), SP)
        self.assertEqual((self.reg(4), self.reg(5)), (timeout & 0xFFFFFFFF, mask))
        self.assertEqual(self.word(SP+4), 1 if self.result == 0 else bits)
        self.assertEqual(self.reg(0), (-50 if result is None else result) & 0xFFFFFFFF)
        return self.delays

    def test_original_and_early_dispatch(self):
        self.assertEqual(self.cycle(field=(TV, 80000)), [165])
        branch = self.install()
        self.assertEqual(branch >> 24, 0xEB)
        self.assertEqual(SITE+8+4*(branch & 0xFFFFFF), self.sym['es_screen_wait'])
        self.assertEqual(self.install(), branch)
        for bits, draw in [(2, 0x2892C), (4, 0x289A8)]:
            for magnitude in [100, 4000, 40000, 50000, 64000, 80000, 0x80000014]:
                self.put(LAST, 1250)
                self.assertEqual(self.cycle(field=(TV, magnitude), bits=bits), [33])
                self.assertEqual(self.word(TV), magnitude)
                self.assertEqual(self.word(LAST), 1250)
                self.run_arm(0x288D8, draw)
                self.assertEqual(self.reg(0), 0)  # 5A484(0) uses the current request
        self.assertEqual(self.word(self.sym['es_early_count']), 14)

    def test_idle_and_change_phase(self):
        self.install()
        for value in (0, 9, 4000, 80001, 0x80000FA0):
            self.assertEqual(self.cycle(field=(TV, value)), [33]*5)
        self.assertEqual(self.word(self.sym['es_early_count']), 0)
        for at in range(1, 6):
            self.put(TV, 4000)
            self.assertEqual(self.cycle(at, (TV, 80000)), [33]*at)
        self.assertEqual(self.word(self.sym['es_early_count']), 4)
        self.assertEqual(self.word(self.sym['es_wait_count']), 10)

    def test_ui_and_error_priority(self):
        self.install()
        for rc in (0, -17, -42):
            for at in (1, 3, 5):
                self.put(TV, 4000)
                self.assertEqual(self.cycle(at, (TV, 80000), rc), [33]*at)
        self.assertEqual(self.word(self.sym['es_early_count']), 0)
        self.assertEqual(self.cycle(field=(PAGE, 0)), [33, 132])
        self.assertEqual(self.cycle(timeout=-1, mask=0x43, result=0), [0xFFFFFFFF])

    def test_sp2_timing(self):
        self.install()
        self.put(self.sym['sp_on'],1)
        self.put(self.sym['sp_wait_ms'],33)
        self.assertEqual(self.cycle(),[33]*5)  # hook not installed
        self.put(self.sym['sp_ready'],1)
        for dial in (0,1,2,3,4):
            self.put(DIAL,dial)
            for limit in (33,66,99,165):
                self.put(self.sym['sp_wait_ms'], limit)
                self.assertEqual(self.cycle(bits=2), [33]*(limit//33))
                self.assertEqual(self.cycle(bits=4), [33]*(limit//33))
        self.assertEqual(self.word(self.sym['es_early_count']),0)
        self.put(self.sym['sp_wait_ms'],66)
        self.assertEqual(self.cycle(at=1, result=0),[33])
        self.assertEqual(self.cycle(at=2, result=-17),[33,33])
        self.assertEqual(self.cycle(at=1,field=(PAGE,0)),[33,132])
        self.put(PAGE,0xC09B8088)
        self.put(self.sym['sp_wait_ms'],0)
        self.assertEqual(self.cycle(),[165]) # M without a valid MF frame
        self.put(self.sym['sp_on'],0)
        self.put(self.sym['sp_wait_ms'],33)
        self.assertEqual(self.cycle(),[165])
        self.put(DIAL,1)
        self.assertEqual(self.cycle(),[33]*5)
        self.assertEqual(self.cycle(field=(TV,80000)),[33])
        self.assertEqual(self.word(self.sym['es_early_count']),1)

    def test_ineligible_requests(self):
        self.install()
        self.put(TV, 80000)
        for a, x in [(DIAL, 3), (DIAL, 4), (PAGE, 0), (REQ, 0x12A3EC), (REQ+4, 0),
                     (REQ+8, 0), (0xC1424B10, 1), (0xC15147B4, 1), (0xC15147B8, 1),
                     (0xC15147C8, 1), (0xC15147C8, 2), (0xC15147C8, 3),
                     (0xC15147C0, 2), (0xC1513908, 1), (0xC1401123, 1), (0xC1514787, 1)]:
            old = self.word(a)
            self.put(a, x)
            self.assertEqual(self.cycle(), [165], hex(a))
            self.put(a, old)
        self.assertEqual(self.cycle(bits=1), [165])
        self.assertEqual(self.cycle(timeout=100), [100])
        self.assertEqual(self.cycle(mask=0xCF), [165])
        self.assertEqual(self.word(self.sym['es_wait_count']), 0)
        for dial in [0, 1, 2]:
            self.put(DIAL, dial)
            self.assertEqual(self.cycle(), [33])

    def test_fast_mf_deadline(self):
        if 'sp_gap_ms' not in self.sym:self.skipTest('SP3 only')
        self.install()
        self.put(self.sym['sp_ready'],1); self.put(self.sym['sp_on'],1)
        for dial in range(5):
            self.put(DIAL,dial)
            for budget,want in [(12,[12]),(18,[18]),(32,[32]),(36,[33,3]),(66,[33,33]),
                                (133,[33]*4+[1]),(150,[33]*4+[18]),(165,[33]*5),(170,[33]*5)]:
                self.put(self.sym['sp_wait_ms'],budget)
                for bits in (2,4):self.assertEqual(self.cycle(bits=bits),want)
        self.put(self.sym['sp_wait_ms'],12)
        self.put(0xC15147C8,1)
        self.assertEqual(self.cycle(),[12])  # a valid MF scan retains its deadline
        self.put(0xC15147C8,4)
        for result in (0,-17,-42):self.assertEqual(self.cycle(result=result),[12])
        self.assertEqual(self.cycle(field=(self.sym['sp_on'],0)),[12,153])
        self.put(self.sym['sp_on'],1)
        self.assertEqual(self.cycle(field=(PAGE,0)),[12,153])
        self.assertEqual(self.cycle(),[165])

    def test_signature_guard(self):
        for a in [SITE, 0x288C4, 0x288CC, 0x288D0, 0x288D8, 0x288F4, 0x28930, 0x289A0, 0x12991C, 0x7DA90]:
            original = self.word(ALIAS+a)
            self.put(ALIAS+a, original ^ 1)
            expected = self.word(ALIAS+SITE)
            self.assertEqual(self.install(), expected, hex(a))
            self.put(ALIAS+a, original)


del _Base  # Do not collect the meter tests again under unittest.
if __name__ == '__main__':
    unittest.main(verbosity=2)
