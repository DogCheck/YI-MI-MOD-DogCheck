"""Exercise the S2 and still WB call sites from two packaged MAIN images."""
import argparse
import json
from pathlib import Path
import random
import struct
import sys

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

import test_isp_f3 as isp
from test_tncs import GRID, MODE, WB, PORTRAIT, awb_model, grid_bytes, tn, wb_codes

STATE, LIVE, BANK, MOVIE = tn.F3_STATE, 0xc14c76d2, 0x30210730, 0xc1401123
CLOCK, SCENE = 0xc144eee0, 0xc14696e0
STOCK = (439, 512, 509, 481)
WARM, DAY, DARK = (704, 1024, 300), (512, 1024, 467), (0, 0, 0)


def native(codes):
    return codes[0], STOCK[1], STOCK[2], codes[1]


class Shot:
    def __init__(self, segments):
        import test_lut_isp as hw
        self.ctx, self.dest, self.stack = hw.CTX, hw.CTX+0x900, hw.STACK
        c = self.cam = hw.Camera(segments)
        self.mem = c.m
        self.put, self.get = c.put, c.u32
        self.tear = None

        def on_write(m, kind, addr, size, value, _):
            if m.reg_read(UC_ARM_REG_PC) == tn.SYMS['stock_copy']:
                # Original 18db8c saves r0 and lr when taking the factory result.
                assert self.stack-8 <= addr and addr+size <= self.stack
                return
            assert (STATE <= addr and addr+size <= STATE+128 or
                    self.dest <= addr and addr+size <= self.dest+16), (hex(addr), size)

        def read(m, kind, addr, size, value, _):
            self.reads.append(addr)
            if self.tear is not None and self.reads.count(self.tear) == 2:
                self.put(self.tear, self.get(self.tear) ^ 0x10001)
                self.tear = None

        self.mem.hook_add(UC_HOOK_MEM_WRITE, on_write)
        self.mem.hook_add(UC_HOOK_MEM_READ, read, begin=BANK, end=BANK+7)
        self.reset()

    def reset(self, mode=0):
        self.mem.mem_write(STATE, bytes(128))
        self.mem.mem_write(self.ctx, bytes(0x160))
        for addr, val in ((CLOCK, 100), (SCENE, 2), (MODE, mode), (self.ctx+0x54, mode), (WB, 0)):
            self.put(addr, val)
        self.mem.mem_write(LIVE, b'\1')
        self.mem.mem_write(MOVIE, b'\0')

    def run(self, start, stop, steps, grid=GRID):
        m = self.mem
        regs = (grid, self.ctx, self.dest, 7, 8, 9, 10, 11)
        for j, v in enumerate(regs, 4):
            m.reg_write(UC_ARM_REG_R0+j, v)
        m.reg_write(UC_ARM_REG_SP, self.stack)
        m.emu_start(start, stop, count=steps)
        assert m.reg_read(UC_ARM_REG_PC) == stop and m.reg_read(UC_ARM_REG_SP) == self.stack
        assert tuple(self.cam.reg(i) for i in range(4, 12)) == regs

    def press(self, r=410, b=620, gr=511, gb=513, tear=None):
        self.tear, self.reads = tear, []
        self.mem.mem_write(BANK, struct.pack('<4H', r, gr, gb, b))
        self.run(0x7d154, 0x7d158, 96)
        assert self.cam.reg(0) == self.cam.reg(1) == 1 and self.tear is None
        # A different live value after S2 must not change the still result.
        self.mem.mem_write(BANK, struct.pack('<4H', 600, 512, 512, 400))

    def solve(self, sample=WARM, *, width=16, height=16, count=None, grid=GRID, fast=False):
        cells = sample if isinstance(sample, list) else [sample]*min(256, width*height)
        self.mem.mem_write(GRID+12, struct.pack('<3I', len(cells) if count is None else count, width, height))
        self.mem.mem_write(GRID+40, grid_bytes(cells))
        self.run(0x3ce10c, tn.SYMS['stock_stats'], 160 if fast else 500000, grid)
        assert self.mem.reg_read(UC_ARM_REG_LR) == 0x3ce114
        assert (self.cam.reg(0), self.cam.reg(1)) == (grid, self.ctx)

    def output(self):
        self.mem.mem_write(self.stack+12, struct.pack('<4I', *STOCK))
        self.mem.mem_write(self.dest-4, b'!'*24)
        self.run(0x3ce154, 0x3ce160, 512)
        assert self.mem.mem_read(self.dest-4, 4) == self.mem.mem_read(self.dest+16, 4) == b'!!!!'
        assert self.cam.reg(0) == self.dest and not self.get(STATE+8)
        return struct.unpack('<4I', self.mem.mem_read(self.dest, 16))


def monitor(image, want):
    """Restore the monitor and S1 tasks skipped in the standard SD drill."""
    import camera
    import cardread
    import test_isp_half as half
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    half.start_monitor(c, 0)
    c.w32(MODE, 0)
    c.w32(camera.UI+0x18, 0)
    c.w8(camera.CAM+0x24, 2)
    c.w32(WB, 0)
    c.w8(0xc1401117, 0)
    c.w8(0xc14011ab, 0)
    before = cardread.ExFatReader(c.disk).tree()
    initial = c.forced.copy()
    writers, trace = [], []

    def observe(m):
        pc = m.r[15]
        trace.append(pc)
        if pc == 0x7d154:
            assert m.r8(LIVE) == 1 and struct.unpack('<4H', m.read_bytes(BANK, 8)) == (410, 512, 512, 620)
        elif pc == 0x3ce10c:
            assert m.r[4] == GRID
            m.write_bytes(GRID+40, grid_bytes([WARM]*256))
        elif pc == 0x426718 and m.r[14] == 0x3cdb44:
            writers.append(dict(bank=m.r32(m.r[13]), gains=tuple(m.r[:4])))

    for pc in (0x36e51c, 0x7d154, 0x3ce10c, 0x3ce15c, 0x426718):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = observe
    half.press(c, 'P', 3125)
    c.run(700)
    c.w32(BANK, 410 | 512 << 16)
    c.w32(BANK+4, 512 | 620 << 16)
    half.finish(c, True)
    c.run(7800)
    assert [pc for pc in trace if pc != 0x426718] == [0x36e51c, 0x7d154, 0x3ce10c, 0x3ce15c]
    half.check_shot(c, before)
    disk = cardread.ExFatReader(c.disk)
    after = disk.tree()
    dng, = [p for p in after.keys()-before.keys() if p.endswith('.DNG')]
    from test_tncs import dng_tags
    neutral = dng_tags(disk.read(after[dng]))[2]
    assert writers[0]['gains'] == (want[0], 512, 512, want[3]), writers
    assert neutral == (256, want[0], 512, 512, 256, want[3]) and len(writers) >= 2
    forced = {hex(pc): n for pc, n in (c.forced-initial).items()}
    print('[PASS] S1 + monitor', c.sha[:8], writers, 'simulator semaphore assists:', forced)
    return dict(firmware=c.sha, writers=writers, dng_neutral=neutral, simulated_semaphore_assists=forced)


def check(old, new, table):
    prior, s = Shot(old), Shot(new)
    prior.press()
    prior.solve()
    before = prior.output()
    assert before == native(wb_codes(awb_model([WARM]*256, 16, table), True))
    s.press()
    assert s.reads == [BANK, BANK+4]*2
    s.solve(fast=True)
    after = s.output()
    assert after == native((410, 620)) and before[3]*410 > 620*before[0]
    assert not s.get(STATE+108) and s.output() == STOCK
    s.solve(DARK)
    assert s.output() == STOCK and s.get(STATE+4) == 820 | 1240 << 16
    print('[PASS] warm: live R=410 B=620; V58', before, 'V59', after)

    for mode in (0, *range(39, 49)):
        s.reset(mode)
        for r, b in ((410, 620), (583, 480), (225, 1100), (1100, 225)):
            s.press(r, b)
            s.solve(DARK, fast=True)
            assert s.output() == native((r, b)) and not s.get(STATE+108)
            assert s.get(STATE+4) == 2*r | 2*b << 16

    blocked = [(WB, 1), (WB, 0x46), (SCENE, 5), (MOVIE, 1), (MODE, 1), (s.ctx+0x54, 39),
               (s.ctx+0x130, 1), (s.ctx+0x134, 4), (s.ctx+0x138, 1), (s.ctx+0x158, 1)]
    for addr, value in blocked:
        s.reset()
        s.press()
        s.put(addr, value)
        s.solve(fast=True)
        assert s.output() == STOCK and not any(s.get(STATE+i) for i in (0, 4, 8, 104, 108)), hex(addr)

    rejected = [dict(r=256, b=256), dict(r=224), dict(b=1101), dict(gr=479), dict(gb=545),
                dict(tear=BANK), dict(tear=BANK+4)]
    for args in rejected:
        s.reset()
        s.press()
        s.press(**args)
        s.solve(DAY)
        assert s.output() == native((512, 561)), args
    for addr, value in ((LIVE, 0), (MOVIE, 1), (SCENE, 5), (WB, 1), (MODE, 1)):
        s.reset()
        s.put(addr, value)
        s.press()
        assert not s.reads and not s.get(STATE+108)
    for start, end, valid in ((100, 103, True), (100, 104, False), (100, 99, False), (0xffffffff, 0, True)):
        s.reset()
        s.put(CLOCK, start)
        s.press()
        s.put(CLOCK, end)
        s.solve(DAY)
        assert s.output() == native((410, 620) if valid else (512, 561))
    s.reset()
    s.press()
    s.put(MODE, PORTRAIT)
    s.put(s.ctx+0x54, PORTRAIT)
    s.solve(DAY)
    assert s.output() == native((512, 561))
    s.press()
    s.put(STATE, 1)
    s.press()
    assert not s.get(STATE+108) and not s.reads
    saved = s.mem.mem_read(STATE, 128)
    s.solve(fast=True)
    assert s.output() == STOCK and s.mem.mem_read(STATE, 128) == saved
    s.reset()
    s.press()
    s.solve(fast=True)
    s.put(WB, 2)
    assert s.output() == STOCK and not s.get(STATE+4)
    for args in (dict(width=3), dict(height=3), dict(width=17), dict(height=32), dict(count=255),
                 dict(grid=GRID+4), dict(width=0xffffffff), dict(height=0)):
        s.reset()
        s.solve(**args)
        assert s.output() == STOCK and not s.get(STATE+4)

    rng = random.Random(5903)
    grids = [[v]*256 for v in (DAY, WARM, DARK, (512, 1024, 340), (512, 1024, 520),
                               (558, 1024, 411), (559, 1024, 408), (675, 1024, 322))]
    grids += [[DAY]*16, [DARK]*16, [(512, 1024, 340)]*7+[DARK]*9, [WARM, DAY]*128]
    for _ in range(60):
        grid = []
        for i in range(rng.choice((16, 64, 256))):
            g = rng.choice((39, 80, 100, 1024, 3500, 3501, 65535, rng.randrange(1, 3500)))
            grid.append((g*rng.randrange(325, 960)//1024, g, g*rng.randrange(210, 920)//1024))
        grids.append(grid)
    s.reset()
    prev = last = None
    now = 100
    for i, grid in enumerate(grids):
        now += 3 if i % 7 == 4 else i % 2
        if last is not None and now-last > 2:
            prev = None
        s.put(CLOCK, now)
        n = {16: 4, 64: 8, 256: 16}[len(grid)]
        result = awb_model(grid, n, table, prev, v59=True)
        s.solve(grid, width=n, height=n)
        actual = s.output()
        assert actual == (native(wb_codes(result, True)) if result else STOCK), (i, result, actual)
        if result:
            prev, last = result, now
        assert s.get(STATE+4) == (prev[0] | prev[1] << 16 if prev else 0)
        assert not s.get(STATE)
    print('[PASS] S2, timeout, torn reads, presets, scene, context, lock, guards; grid reference:', len(grids))
    return dict(warm=dict(live_rb=[410, 620], grid=WARM, V58=before, V59=after), grid_reference=len(grids),
                eligible_modes=11, blocked_after_s2=len(blocked), invalid_samples=len(rejected),
                maximum_s2_instructions_tested=96, maximum_live_solve_instructions_tested=160)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'prior', 'out', 'spec', 'awb-spec'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--monitor', action='store_true', help='Also compare native S1 and monitor with simulated frame IRQs')
    args = p.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path[:0] = [str(args.upstream/d) for d in ('tools', 'sim')]
    import m1codec as mc
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    table = tn.read_spec(args.spec)['planck']
    tn.check_awb_spec(args.awb_spec, table)
    old, new = args.prior.read_bytes(), (args.out/meta['image']).read_bytes()
    assert tn.sha(old) == tn.V58_IMAGE and tn.sha(new) == meta['sha256'] and meta['awb_spec'] == tn.AWB_SPEC
    report = dict(firmware=meta['sha256'], prior=tn.V58_IMAGE, model='ARM with synthetic live registers and stats',
                  results=check(isp.decode(mc, old), isp.decode(mc, new), table))
    if args.monitor:
        warm = report['results']['warm']
        report['monitor'] = [monitor(args.prior, warm['V58']), monitor(args.out/meta['image'], warm['V59'])]
        assert report['monitor'][0]['simulated_semaphore_assists'] == report['monitor'][1]['simulated_semaphore_assists']
    (args.out/'awb_sync.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
