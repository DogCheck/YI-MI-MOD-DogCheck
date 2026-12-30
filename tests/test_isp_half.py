"""Offline half-press drill. Test decoded instructions and the native RTOS monitor.

The driver sees synthesized frame interrupts and metering inputs, not real
sensor pixels. Never send events to an attached camera.
"""
import argparse
import gc
import itertools
import json
from pathlib import Path
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC

from f3_camera_drill import virtual_module
import test_isp_f3 as isp
from test_isp_gain import G, H
from test_isp_raw import MOVIE, REGS, SP, check_delta

SITE, STOCK, SYNC, INFO = 0x36e3a0, 0x359f68, 0x2dc26c, 0x195b78
CTX, MODE, EVENT = 0xc1469694, 0xc1595420, 0xc09d99f8
EXPOSURE, ALTERNATE = CTX+0x13c, 0xc145fdf4
PAGE, PHOTO, LIVE, KEY = 0xc09bc0dc, 0xc09b8088, 0xc14c76d2, 0xc15147c8
SCENE, DRIVE, MONITOR = 0xc140112d, 0xc1401133, 0xc1469728
BUSY = (0xc1513908, 0xc1514764, 0xc14098a0, 0xc1424b10)
PROGRAM = {'P': 2, 'A': 3, 'S': 4, 'M': 1}
METER, RAW_TARGET, TABLE = 0xc14c71f6, 0xc159d74c, 0xc146f80c


class Branch:
    """Stop at the original branch target or the new sync entry, before calls."""
    def __init__(self, parts):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.fields = {PAGE: PHOTO, LIVE: 1, KEY: 1, MOVIE: 0, SCENE: 127, DRIVE: 0,
                       CTX+0x4c: 2, CTX+0x88: 0, CTX+0xc0: 0, CTX+0x30e: 8,
                       CTX+0x2bc: 0, MODE: 8, EVENT: 33, EXPOSURE: 3125, ALTERNATE: 0,
                       **dict.fromkeys(BUSY, 0)}
        pages = {a & ~4095 for a in (*self.fields, SP, SITE, STOCK, SYNC, INFO, 0x924e88, 0x925000)}
        for page in pages:
            u.mem_map(page, 4096)
            if page < 0xc0000000:
                base = 0x2000 if page < 0x43f800 else 0x43f800
                u.mem_write(page, parts[base][page-base:page-base+4096])

        def call(m, pc, size, data):
            if pc in (STOCK, SYNC):
                m.emu_stop()
            elif pc == INFO:
                self.queries += 1
                assert m.reg_read(REGS[0]) == 33 and m.reg_read(REGS[1]) == SP-40
                assert m.reg_read(REGS[13]) == SP-40
                if not self.error:
                    m.mem_write(SP-40, struct.pack('<III', 9, 81, self.pattern))
                # Clobber volatile registers and flags at the OS boundary.
                for i in (1, 2, 3, 12):
                    m.reg_write(REGS[i], 0xdd000000+i)
                m.reg_write(UC_ARM_REG_CPSR, 0xf8000013)
                m.reg_write(REGS[0], self.error)
                m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

        def stack_only(m, kind, addr, size, value, data):
            assert SP-40 <= addr and addr+size <= SP, hex(addr)
        u.hook_add(UC_HOOK_CODE, call)
        u.hook_add(UC_HOOK_MEM_WRITE, stack_only)

    def run(self, changes=None, flags=0x80000000, pattern=0x2a3, error=0, ctx=CTX, arg=0):
        self.pattern, self.error, self.queries = pattern, error, 0
        u = self.u
        for addr, value in {**self.fields, **(changes or {})}.items():
            fmt = '<B' if addr in (LIVE, MOVIE, DRIVE, SCENE, CTX+0xc0, CTX+0x30e) else '<H' if addr == CTX+0x88 else '<I'
            u.mem_write(addr, struct.pack(fmt, value))
        u.mem_write(SP-48, b'\x77'*80)
        u.reg_write(UC_ARM_REG_CPSR, flags | 0x13)
        for i, reg in enumerate(REGS[:15]):
            u.reg_write(reg, {0: arg, 4: ctx, 13: SP, 14: SITE}.get(i, 0x5abc0000+i))
        u.emu_start(SITE, SITE+4, count=140)
        assert u.mem_read(SP, 32) == b'\x77'*32 and u.mem_read(SP-48, 8) == b'\x77'*8
        pc = u.reg_read(UC_ARM_REG_PC)
        assert pc in (SITE+4, STOCK, SYNC) and self.queries <= 1
        return pc, [u.reg_read(reg) for reg in REGS]


def branches(old, new):
    bad = [dict(changes={k: v}) for k, v in [
        (PAGE, 0), (LIVE, 0), (MOVIE, 1), (DRIVE, 1), (SCENE, 0x31), (MODE, 9),
        (CTX+0x4c, 0), (CTX+0x4c, 5), (CTX+0x88, 256), (CTX+0xc0, 2),
        (CTX+0x2bc, 9), (CTX+0x30e, 7), *((KEY, v) for v in (0, 2, 3, 4)),
        *((EXPOSURE, v) for v in (0, 1, 79, 60000001, 0x80000000, 0xffffffff)),
        (ALTERNATE, 1), (ALTERNATE, 2),
        *((a, 1) for a in BUSY)]]
    bad += [dict(pattern=p) for p in (0, 2, 0x202, 0x226, 0x262, 0x622, 0x4222, 0x666)]
    bad += [dict(ctx=0), dict(arg=1), dict(error=0xffffffee), dict(error=0xffffffd6)]
    counts = dict(unchanged=0, synchronized=0)
    for flags in range(16):
        nzcv = flags << 28
        fallbacks = bad + [{}] if flags & 4 else bad
        for case in fallbacks:
            before = old.run(flags=nzcv, **case)
            assert new.run(flags=nzcv, **case) == before, (case, flags)
            assert before[0] == (STOCK if flags & 4 else SITE+4)
            counts['unchanged'] += 1
        if flags & 4:
            continue
        for p, target, scene, us in itertools.product(PROGRAM.values(), (0, 8), (0, 127),
                                                       (80, 250, 3125, 60000000)):
            cfg = {CTX+0x4c: p, CTX+0x2bc: target, SCENE: scene, EXPOSURE: us}
            pc, regs = old.run(cfg, flags=nzcv)
            assert pc == SITE+4
            regs[0], regs[14] = 1, SITE+4
            assert new.run(cfg, flags=nzcv) == (SYNC, regs) and new.queries == 1
            counts['synchronized'] += 1
    print('[PASS] ARM dispatch, registers and stack:', counts, flush=True)
    return counts


def start_monitor(c, offset, frame_due=None):
    # Restore the stock display task and model the missing completion signals.
    # The peripheral model normally toggles bits while polling; retain written
    # values for the monitor and acknowledge its channel-0 IRQ explicitly.
    del c.hooks[0x2d1df8]
    status = {0x3020000c: 0, 0x3020010c: 0}
    default = c.io_read

    def read(a, n):
        if a in status:
            return status[a]
        if a == 0x301802e8 and c.lv_on:
            return (c.frame()-1+offset) % 3
        if c.lv_on and (a == 0x301803e8 or c.lvbase <= a < c.lvbase+32):
            return default(a, n)
        if 0x30180000 <= a < 0x30270000 or a in (0x3010000c, 0x30100024, 0x30100054,
                0x300f021c, 0x30030000, 0x300f0640, 0x300f0004, 0x300f1030):
            return None
        return default(a, n)

    def write(a, n, value, pc):
        if a in status:
            status[a] &= value

    def irq(m):
        m.after(1000/m.fps, irq)
        status[0x3020000c] = 0x100
        m.sub(0x247b8c)
        assert not status[0x3020000c]
        m.sub(0x1957ec, flags, 0x55)
        if frame_due is None or frame_due(m):
            m.sub(0x248474)
        m.sub(0x1957ec, flags, 0x10000)

    c.io_read = read
    c.boot()
    c.settings()
    c.card_in()
    c.liveview()
    c.run(900)
    del c.hooks[0x36e51c]  # run AE/AF instead of the simulator's 250 ms sleep
    settings, cfg = c.alloc(0x400), c.alloc(0xc0)
    c.call_gui(0x36eee8, settings)
    assert c.call_gui(0x367e78, settings, cfg, 0) == 0
    assert c.call_gui(0x368c54, cfg, 0xc1470010) == 0
    flags = c.r32(EVENT+4)
    assert flags and c.ready and not c.errors
    c.watch = dict(only=[(0x30200000, 0x30200200)])
    c.log_w = write
    c.after(5, irq)
    assert c.call_gui(0x7ed7c) == 1
    c.run(500)


def press(c, mode, us):
    c.w32(PAGE, PHOTO)
    c.w32(0xc09c3038, {'P': 1, 'A': 2, 'S': 3, 'M': 4}[mode])
    c.w8(0xc14011c6, 1)
    c.w32(0xc1401124, 0)
    c.w32(0xc150f9f0, 200)
    # Pre-metering context only. The simulator has no physical AE calibration.
    c.w32(CTX+0x130, us)
    c.w32(CTX+0x13c, us)
    c.w32(G, 100)
    c.w32(H, 100)
    c.w32(KEY, 1)
    c.gui(0x7d09c, c.block(0, 0, 0))


def finish(c, shoot):
    if not shoot:
        c.w32(KEY, 4)
        c.gui(0x7d0fc, c.block(0, 0, 0))
        return
    c.w32(KEY, 2)
    c.gui(0x7d14c, c.block(0, 0, 0, 0))
    c.after(150, lambda m: m.gui(0x7d198, m.block(0, 0, 0, 0)))
    c.after(180, lambda m: m.w32(KEY, 4))


def check_shot(c, before):
    import cardread
    reader = cardread.ExFatReader(c.disk)
    after = reader.tree()
    pictures = [key for key in after.keys()-before.keys() if key.upper().endswith('.JPG')]
    assert len(pictures) == 1, (pictures, c.errors)
    data = reader.read(after[pictures[0]])
    assert data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9') and not reader.problems
    assert c.lv_on and c.ready and not c.errors and not any(c.r32(a) for a in BUSY)
    return pictures[0]


def frame_delays(image, digest, fixed):
    '''Delay only the 248474 completion IRQ between SetAE and exposure commit.'''
    import camera
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    assert c.sha == digest
    rows, events = [], []
    active = False
    pending = 0

    def frame_due(m):
        nonlocal pending
        if active and pending:
            pending -= 1
            events.append(('miss', m.ms()))
            return False
        return True

    def observe(m):
        nonlocal active
        pc = m.r[15]
        if pc == SITE:
            active = True
        if active:
            events.append(({SITE: 'site', 0x29aa74: 'frame', 0x35b0fc: 'submit'}[pc], m.ms()))
        if pc == 0x35b0fc:
            active = False

    start_monitor(c, 0, frame_due)
    c.code_hooks[0x359040] = lambda m: m.w32(m.r[4]+0x18, PROGRAM['P'])
    for pc in (SITE, 0x29aa74, 0x35b0fc):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = observe
    for missed in (0, 1, 3, 0):
        c.run(110)
        forced, answered = c.forced.copy(), c.answered.copy()
        events.clear()
        pending = missed
        press(c, 'P', 3125)
        c.run(450)
        expected = ['site'] + (['miss']*missed + ['frame'] if fixed else []) + ['submit']
        assert [e for e, _ in events] == expected, events
        assert not active and c.answered[0x29aa64] == answered[0x29aa64]
        elapsed = round(events[-1][1]-events[0][1], 3)
        rows.append(dict(misses_requested=missed, sequence=expected, elapsed_ms=elapsed))
        finish(c, False)
        c.run(450)
        assert not c.errors and c.lv_on and c.ready and c.forced == forced
    print('[PASS]', digest[:10], 'site to submit (synthetic ms)', [r['elapsed_ms'] for r in rows])
    return dict(sha256=digest, rows=rows)


def check_frames(out, previous, image, digest):
    report = dict(model='P, simulated IRQ omissions only; no permanent stall or sensor model',
                  reference=frame_delays(previous, isp.pack.V14, False),
                  candidate=frame_delays(image, digest, True))
    (out/'half_frames.json').write_text(json.dumps(report, indent=2), encoding='utf8')


def edge_cases(image, digest, fixed):
    '''Move the key at or just after the dispatch point, not after AE lock.'''
    import camera
    import cardread
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    assert c.sha == digest
    start_monitor(c, 1)
    before = cardread.ExFatReader(c.disk).tree()
    trace, sync, cases = [], [], []

    def change(m):
        trace.append('full' if shoot else 'up')
        finish(m, shoot)

    def step(m):
        pc = m.r[15]
        trace.append(hex(pc))
        if pc == SITE:
            if delay:
                m.after(delay, change)
            else:
                change(m)
        if pc == SYNC:
            sync.append((m.r[0], m.r[14]))

    c.code_hooks[0x359040] = lambda m: m.w32(m.r[4]+0x18, PROGRAM['P'])
    for pc in (SITE, SYNC, 0x35b0fc, 0x36e5cc, 0x7d5fc, 0x7d69c):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = step
    for shoot, delay in ((False, 0), (False, 1), (False, 4), (True, 1), (False, 100)):
        c.run(111)
        trace.clear()
        sync.clear()
        press(c, 'P', 3125)
        c.run(5200 if shoot else 950)
        expected = [(1, SITE+4)] if delay and fixed else []
        expected.append((0, 0x36e430))
        if not shoot:
            expected.extend([(1, 0x358d1c), (0, 0x358d2c)])
        assert sync == expected and trace.count('0x36e5cc') == 1, (trace, sync)
        if delay in (1, 4) and fixed:
            assert trace.index(hex(SYNC)) < trace.index('full' if shoot else 'up') < trace.index('0x35b0fc'), trace
        assert trace.count('0x7d69c' if shoot else '0x7d5fc') == 1, trace
        assert c.lv_on and c.ready and not c.errors and not any(c.r32(a) for a in BUSY)
        cases.append(dict(shoot=shoot, delay_ms=delay, events=trace.copy(), sync=[x for x, _ in sync]))
    jpeg = check_shot(c, before)
    print('[PASS]', digest[:10], 'rapid key changes, capture and rearm:', jpeg, flush=True)
    return dict(sha256=digest, cases=cases, jpeg=jpeg)


def monitor(image, digest, fixed, offset, module=None, bank=None, profile='dial', meter_bv=None, first_only=False):
    import camera
    import cardread
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    assert c.sha == digest
    if module:
        sym = json.loads(module.with_name('symbols.json').read_text(encoding='utf8'))
        virtual_module(c, module.read_bytes())
        if bank:
            virtual_module(c, bank.read_bytes(), 'M1LUT.BIN')
    start_monitor(c, offset)
    assert c.r32(0xc14c21e0) == int(bool(module))
    if module:
        assert c.call_gui(sym['isp13_match']) == 1 and c.r32(sym['preview_ready']) == 1
        c.skip(0xf479c, 'settings flash', ret=1)
        c.skip(0x2866c, 'UI acknowledgement', ret=0)
        if bank and not c.r32(sym['loaded']):
            c.run(1400)
        c.w32(PAGE, PHOTO)
        c.call_gui(0x15f8840, 10 if bank else 0)
        c.run(320)
    assert c.r32(MONITOR) == (40 if bank else 0)
    rows, trace, sync, inputs, metered, submitted = [], [], [], [], [], []
    readings = []
    tracking = False

    def signed(n):
        return ((n & 0xffff) ^ 0x8000) - 0x8000

    def step(m):
        pc = m.r[15]
        trace.append(pc)
        if pc == SYNC:
            sync.append((m.r[0], m.r[14], m.ms()))
        elif pc == 0x370a90:
            inputs.append((m.r32(CTX+0x13c), m.r32(CTX+0x4c), m.r32(G), m.r32(H)))
        elif pc in (SITE, 0x35b0fc):
            samples = metered if pc == SITE else submitted
            samples.append([m.r32(EXPOSURE), m.r32(G), m.r32(H)])
        if not tracking:
            return
        if pc in (0x369af8, 0x369bb4):
            # A high-speed half-press can re-meter after 35a448. Set only
            # the scene input before each signed load, never the AE result.
            assert m.r[2] == METER
            if meter_bv is not None and (pc == 0x369af8 or not first_only):
                m.w16(METER, meter_bv & 0xffff)
        if pc in (0x35ae30, 0x369afc, 0x35b90c, 0x35b940, 0x369bb8, 0x369bfc, 0x369ca0):
            sample = dict(pc=hex(pc), scene=signed(m.r16(METER)), target=signed(m.r16(METER+2)),
                          raw=m.r32(RAW_TARGET))
            if pc in (0x369afc, 0x35b90c, 0x369bb8, 0x369bfc):
                sample['argument'] = signed(m.r[0])
            if pc == 0x35b90c:
                sample['program_head'] = [signed(m.r16(TABLE+k)) for k in range(0, 10, 2)]
            if pc in (0x35b940, 0x369ca0):
                sample['calculated_us'] = m.r[0]
            readings.append(sample)

    for pc in (0x37bcc4, 0x370a90, 0x35ae30, SITE, 0x35b0fc, 0x36e42c, SYNC,
               0x36e5cc, 0x28fcbc, 0x2aa26c, 0x7d5fc, 0x7d69c,
               0x369af8, 0x369afc, 0x35b90c, 0x35b940, 0x369bb4, 0x369bb8, 0x369bfc, 0x369ca0):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = step
    # Supply inputs to the two stock settings copiers, not AE results. Without
    # a dial setting for fixed Tv this simulator returns -1 (S) or 0 (M).
    def set_program(m):
        p = m.r[4]
        m.w32(p+0x18, PROGRAM[mode])
        if profile in ('dial', 'dial_p'):
            aperture = {0x356c00: 0x68, 0x356ee0: 0x6c}[m.r[14]]
            m.w32(p+0x30, us)
            m.w32(p+0x34, 0)  # auto ISO
            m.w32(p+aperture, 40)  # f/4

    assert 0x359040 not in c.code_hooks
    c.code_hooks[0x359040] = set_program
    sequence = list(itertools.product(PROGRAM, (3125, 269, 10000))) + [('P', 3125)]
    if profile in ('repeat_p', 'dial_p'):
        sequence = [('P', 3125)] * len(sequence)
    for i, (mode, us) in enumerate(sequence):
        c.run(110+offset)
        forced = c.forced.copy()
        trace.clear()
        sync.clear()
        inputs.clear()
        metered.clear()
        submitted.clear()
        readings = []
        tracking = True
        press(c, mode, us)
        c.run(450)
        tracking = False
        fast = mode != 'M' and us == 269
        if meter_bv is not None:
            observed = [s['argument'] for s in readings if s['pc'] in ('0x369afc', '0x369bb8')]
            assert len(observed) == 1+int(fast), (mode, us, readings)
            assert set(observed[:1] if first_only else observed) == {meter_bv}, (mode, us, readings)
        detail = (mode, us, inputs, metered, submitted, sync, list(map(hex, trace)), c.errors)
        assert inputs == [(us, PROGRAM[mode], 100, 100)] and len(submitted) == 1, detail
        assert metered == ([] if fast else submitted), detail
        eligible = not fast and 80 <= metered[0][0] <= 60000000
        if profile == 'missing_tv' and mode in ('S', 'M'):
            assert submitted[0][0] == (0xffffffff if mode == 'S' else 0), detail
        else:
            assert 80 <= submitted[0][0] <= 60000000, detail
        late = eligible and fixed
        expected = [(2, 0x370a94)] if fast else [(1, SITE+4)] if late else []
        expected.append((0, 0x36e430))
        assert [(arg, lr) for arg, lr, _ in sync] == expected, detail
        assert trace.count(SITE) == int(not fast) and trace.count(0x28fcbc) == int(fast), detail
        order = [0x37bcc4, 0x370a90, 0x35ae30, 0x35b0fc, 0x36e42c, 0x36e5cc]
        positions = [trace.index(pc) for pc in order]
        assert positions == sorted(positions) and trace.count(0x36e5cc) == 1, detail
        if late:
            assert positions[2] < trace.index(SITE) < trace.index(SYNC) < positions[3], detail
        updates = trace.count(0x2aa26c)
        assert updates == (8 if fast else 5 if late else 0), detail
        assert not c.errors and c.forced == forced and c.ready and c.lv_on, detail
        row = dict(mode=mode, input_us=us, after_ae=submitted[0][0], at_site=metered[0] if metered else None,
                   submitted=submitted[0], readings=readings, raw=trace.count(0x28fcbc), updates=updates,
                   sync=[s[0] for s in sync], sync_ms=round(sync[-1][2]-sync[0][2], 3))
        rows.append(row)
        trace.clear()
        sync.clear()
        if i == len(sequence)-1:
            break
        finish(c, False)
        c.run(450)
        assert [(a, lr) for a, lr, _ in sync] == [(1, 0x358d1c), (0, 0x358d2c)], sync
        assert trace.count(0x7d5fc) == 1 and trace.count(0x2aa26c) == 5 and SITE not in trace
        assert not c.errors and c.forced == forced and c.ready and c.lv_on
        row['release'] = [s[0] for s in sync]

    before = cardread.ExFatReader(c.disk).tree()
    finish(c, True)
    c.run(4800)
    assert trace.count(0x7d69c) == 1, (trace, c.errors)
    jpeg = check_shot(c, before)
    used, total = c.stacks()[0x357278]
    assert 0 < used < total
    waits = {hex(k): v for k, v in (c.forced-forced).items()}
    print('[PASS]', digest[:10], offset, 'half', len(rows), 'release', len(rows)-1,
          'JPEG', jpeg, 'stack', used, total, 'capture waits', waits, flush=True)
    return dict(offset=offset, rows=rows, jpeg=jpeg, stack=[used, total], capture_waits=waits)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'v14', 'out'):
        ap.add_argument('--'+name, type=Path, required=True)
    ap.add_argument('--full', action='store_true')
    ap.add_argument('--module', type=Path)
    ap.add_argument('--bank', type=Path)
    ap.add_argument('--meter-bv', type=int, help='Synthetic scene input in 1/1024 EV at the capture meter read')
    ap.add_argument('--first-only', action='store_true', help='Diagnostic: leave the second measurement free-running')
    ap.add_argument('--repeat-p', action='store_true', help='Keep the dial on P for all 13 presses')
    args = ap.parse_args()
    if not __debug__ or (args.bank and not args.module):
        ap.error('Assertions required; --bank needs --module')
    if args.meter_bv is not None and not -32767 <= args.meter_bv <= 32767:
        ap.error('Scene Bv must fit the signed meter excluding the invalid sentinel')
    if args.first_only and args.meter_bv is None:
        ap.error('--first-only requires --meter-bv')
    sys.path[:0] = [str(args.upstream.resolve()/p) for p in ('sim', 'tools')]
    import m1codec as mc
    image, raw, orig, meta = isp.inputs(mc, args.upstream, args.out, args.full)
    previous = args.v14.read_bytes()
    assert isp.build.sha(previous) == isp.pack.V14 and meta['live_half'] and meta['live_raw']
    old, v14, new = (isp.decode(mc, data) for data in (orig, previous, raw))
    isp.check_image(mc, old, new, meta)
    assert meta['symbols']['live_half'] == 0x924e88
    check_delta(v14, new, isp.gain.HALF_HOOKS, 0x924e88, meta['gain_start']+meta['gain_bytes'], 'v1.4')
    arm = branches(Branch(v14), Branch(new))
    del old, v14, new
    module = isp.build.sha(args.module.read_bytes()) if args.module else None
    bank = isp.build.sha(args.bank.read_bytes()) if args.bank else None
    failures = []
    def compare(offset, profile='dial'):
        inputs = (offset, args.module, args.bank, profile, args.meter_bv, args.first_only)
        before = monitor(args.v14, isp.pack.V14, False, *inputs)
        gc.collect()
        after = monitor(image, meta['sha256'], True, *inputs)
        gc.collect()
        assert before['capture_waits'] == after['capture_waits'] and before['jpeg'] == after['jpeg']
        changes = [(i, a['submitted'], b['submitted']) for i, (a, b) in
                   enumerate(zip(before['rows'], after['rows'])) if a['submitted'] != b['submitted']]
        if changes:
            print('[AE comparison] offset', offset, changes, flush=True)
        for i, old_values, new_values in changes:
            # Record the gain difference for invalid M inputs separately. For
            # valid values a delta on the new sync path must fail the drill.
            missing = (profile == 'missing_tv' and before['rows'][i]['mode'] == 'M' and
                       old_values[0] == new_values[0] == 0 and old_values[2] == new_values[2])
            if not missing:
                failures.append((offset, profile, i, old_values, new_values))
        return dict(profile=profile, reference=before, candidate=after, differences=changes)

    # Exhaust all three synthetic RAW indices on the firmware by itself.
    # Module integration checks use one fixed phase for both look choices.
    results = [compare(offset, 'dial_p' if args.repeat_p else 'dial')
               for offset in ((1,) if module else range(3))]
    report = dict(sha256=meta['sha256'], reference=isp.pack.V14, module=module, bank=bank,
                  model='RTOS, synthetic monitor IRQs and AE inputs; no sensor pixels or ISP DMA',
                  meter_bv=args.meter_bv, first_only=args.first_only, arm=arm, results=results,
                  failed_comparisons=failures)
    if args.full and not module and args.meter_bv is None and not args.repeat_p:
        check_frames(args.out, args.v14, image, meta['sha256'])
        report['rapid'] = [edge_cases(args.v14, isp.pack.V14, False), edge_cases(image, meta['sha256'], True)]
        report['repeat_p'] = compare(0, 'repeat_p')
        report['missing_tv'] = compare(0, 'missing_tv')
    name = 'half_drill' + (('_'+module[:8]) if module else '') + ('_lut' if bank else '')
    if args.meter_bv is not None:
        name += ('_bv' if args.first_only else '_scene')+str(args.meter_bv)
    if args.repeat_p:
        name += '_repeat_p'
    (args.out/(name+'.json')).write_text(json.dumps(report, indent=2), encoding='utf8')
    assert not failures, failures


if __name__ == '__main__':
    main()
