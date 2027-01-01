"""Exercise display DMA in two unpacked images, without device I/O.

Run with upstream tools, tests and sim on PYTHONPATH as for test_tncs_af.
"""
import argparse
import gc
import json
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_CPSR

import test_tncs_af as af
import test_isp_half as half
import build_tncs as tn
import m1codec as mc

SITE = 0x5a494
READY, EVENT, SEM = 0xc1557b48, 0xc140e730, 0xc140e5d4
DISPATCH, SCREEN = 0xc15bc20c, 0x28778
REQ = (0xc1417dcc, 0xc1417eac)
COPY, IRQ = 0x1afc4, 0x194c4c
CREATE = tn.UI_SYMS['create_dma']
START = 0x194ddc
SETTINGS = 0xc09b89b4


def compare(old, new, meta):
    assert meta['base'] == tn.F3 and meta['header'] == tn.AUTHOR
    assert old.keys() == new.keys() and set(tn.UI_HOOKS) == {SITE}
    assert meta['symbols']['ui_screen_wait'] == tn.UI_START
    for base, buf in old.items():
        want = bytearray(buf)
        if base == 0x2000:
            assert tn.word(buf, SITE) == 0xeb04fa8c
            struct.pack_into('<I', want, SITE-base, 0xeb000000 | ((tn.UI_START-SITE-8) >> 2))
            if meta.get('awb_bytes'):
                for va, (_, before, opcode, name) in tn.AWB_HOOKS.items():
                    assert tn.word(buf, va) == before
                    target = meta['symbols'][name]
                    assert tn.AWB_START <= target < tn.AWB_START+meta['awb_bytes'] and not target % 4
                    struct.pack_into('<I', want, va-base, opcode << 24 | ((target-va-8) >> 2))
        elif base == 0x43f800:
            off = tn.UI_START-base
            assert tn.sha(buf[tn.AF_START-base:off]) == tn.V58_AF
            ui = new[base][off:off+meta['ui_bytes']]
            assert 0 < len(ui) == meta['ui_bytes'] <= 256 and tn.sha(ui) == meta['ui_sha256']
            want[off:off+len(ui)] = ui
            if meta.get('awb_bytes'):
                off += len(ui)
                assert off == tn.AWB_START-base and tn.sha(ui) == tn.V59_UI
                wb = new[base][off:off+meta['awb_bytes']]
                assert len(wb) == meta['awb_bytes'] <= 4096 and tn.sha(wb) == meta['awb_sha256']
                want[off:off+len(wb)] = wb
        assert want == new[base], hex(base)
    print('[PASS] V58 decoded delta: screen', meta['ui_bytes'], 'bytes; AWB', meta.get('awb_bytes', 0), 'bytes')


def guards(parts, all_pages=False):
    """Run the actual branch with RTOS API stubs that destroy caller-save registers."""
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    calls = {addr: k for k, addr in tn.UI_SYMS.items()}
    sp, regs = half.SP, half.REGS
    for page in {a & ~4095 for a in (SITE, tn.UI_START, READY, EVENT, SEM, DISPATCH,
                                     *REQ, half.PAGE, *calls, sp)}:
        u.mem_map(page, 4096)
        if page < 0xc0000000:
            base = 0x2000 if page < 0x43f800 else 0x43f800
            u.mem_write(page, parts[base][page-base:page-base+4096])

    def put(a, v):
        u.mem_write(a, struct.pack('<I', v & 0xffffffff))

    def get(a):
        return int.from_bytes(u.mem_read(a, 4), 'little')

    def step(m, pc, size, data):
        if pc not in calls:
            return
        name = calls[pc]
        trace.append(name)
        result = 0
        if name == 'wait_sem':
            assert [m.reg_read(i) for i in regs[:3]] == [94, 1, 0xffffffff]
            result = cfg.get('wait', 0)
        elif name == 'dis_dsp':
            assert not get(DISPATCH)
            result = cfg.get('lock', 0)
            if not result:
                put(DISPATCH, 2)
            if cfg.get('race'):
                put(EVENT, 45)
                put(SEM, 67)
                put(READY, 1)
        elif name == 'create_dma':
            assert get(DISPATCH) == 2 and not any(map(get, (READY, EVENT, SEM)))
            result = cfg.get('fail', 0)
            put(EVENT, -34 if result == 5 else 97)
            if result != 5:
                put(SEM, -34 if result == 4 else 189)
        elif name == 'delete_flag':
            assert get(DISPATCH) == 2 and m.reg_read(regs[0]) == 97 and get(EVENT) == 97
        elif name == 'ena_dsp':
            assert get(DISPATCH) == 2 and (get(READY), get(EVENT), get(SEM)) == expected
            put(DISPATCH, 0)
        for i in (1, 2, 3, 12):
            m.reg_write(regs[i], 0xe5000000+i)
        m.reg_write(regs[0], result & 0xffffffff)
        m.reg_write(UC_ARM_REG_CPSR, 0xa0000013)
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

    def writes(m, access, a, n, val, data):
        assert sp-24 <= a and a+n <= sp or (a, n) in ((READY, 1), (SEM, 4), (EVENT, 4))

    u.hook_add(UC_HOOK_CODE, step)
    u.hook_add(UC_HOOK_MEM_WRITE, writes)
    empty = (0, 0, 0)
    normal = ['dis_dsp', 'create_dma', 'ena_dsp']
    menu = (normal, (1, 97, 189)) if all_pages else ([], empty)
    cases = [({}, normal, (1, 97, 189)), ({'slot': 1}, normal, (1, 97, 189)),
             ({'warm': 1}, [], (1, 45, 67)), ({'page': SETTINGS}, *menu),
             ({'idle': 1}, [], empty), ({'dispatch': 2}, [], empty),
             ({'wait': -50}, [], empty), ({'lock': -25}, ['dis_dsp'], empty),
             ({'race': 1}, ['dis_dsp', 'ena_dsp'], (1, 45, 67)),
             ({'partial': EVENT}, ['dis_dsp', 'ena_dsp'], (0, 45, 0)),
             ({'partial': SEM}, ['dis_dsp', 'ena_dsp'], (0, 0, 67)),
             ({'fail': 5}, normal, empty), ({'fail': 4}, normal[:2]+['delete_flag', 'ena_dsp'], empty)]
    if all_pages:
        cases.extend([({'page': 0, 'slot': 1}, *menu), ({'page': SETTINGS, 'idle': 1}, [], empty),
                      ({'page': SETTINGS, 'wait': -50}, [], empty)])
    for cfg, path, expected in cases:
        trace = []
        slot = cfg.get('slot', 0)
        for a, v in ((DISPATCH, cfg.get('dispatch', 0)), (READY, cfg.get('warm', 0)),
                     (half.PAGE, cfg.get('page', half.PHOTO)), (REQ[1-slot], 0),
                     (REQ[slot], 0 if cfg.get('idle') else 0x12aab8)):
            put(a, v)
        for a, v in ((EVENT, 45), (SEM, 67)):
            put(a, v if cfg.get('warm') or cfg.get('partial') == a else 0)
        u.reg_write(UC_ARM_REG_CPSR, 0x13)
        values = [94, 1, 0xffffffff, 0, slot, *range(5, 13), sp]
        for reg, val in zip(regs, values):
            u.reg_write(reg, val)
        u.emu_start(SITE, SITE+4, count=128)
        assert u.reg_read(UC_ARM_REG_PC) == SITE+4 and trace == ['wait_sem', *path], (cfg, trace)
        assert u.reg_read(regs[0]) == cfg.get('wait', 0) & 0xffffffff
        assert [u.reg_read(i) for i in regs[4:12]+[regs[13]]] == values[4:12]+[sp]
        assert (get(READY), get(EVENT), get(SEM)) == expected and get(DISPATCH) == cfg.get('dispatch', 0)
    print('[PASS] ARM screen guards / allocation failures / context:', len(cases))
    return len(cases)


def race(image, module, fixed, inject, delay, fail=0, stress=False, *, other_page=False, prewarmed=False):
    """Queue a GUI transfer during DMA creation or during an active screen copy."""
    import camera
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    if module:
        half.virtual_module(c, module.read_bytes())
    half.start_monitor(c, 0)
    c.skip(0xf479c, 'settings flash', ret=1)
    c.skip(0x2866c, 'initial page setup only', ret=0)
    c.call_gui(0x15960c)
    c.call_gui(0x15d950)
    c.w32(half.PAGE, half.PHOTO)
    for a in (0xc09c306c, 0xc09c3038, 0xc15147b0):
        c.w32(a, 1)
    for a in (0xc09b7eeb, 0xc151477d):
        c.w8(a, 1)
    c.call_gui(0x15b748)
    c.run(100)
    del c.hooks[0x2866c]
    initial = c.r8(READY), c.r32(EVENT), c.r32(SEM)
    if prewarmed:
        # V61 + R5 can draw during start_monitor. Exercise those actual
        # handles without resetting the driver or losing the live IRQ.
        assert module and fixed and inject == START and not fail
        assert initial[0] == 1 and all(0 < h < 0x80000000 for h in initial[1:])
    else:
        assert not any(initial)
    assert c.r32(0xc14c21e0) == int(bool(module))
    # V60 has the hook but bypasses protection outside the photo page.
    hooked = fixed or other_page
    assert c.r32(SITE) == (0xeb000000 | ((tn.UI_START-SITE-8) >> 2) if hooked else 0xeb04fa8c)
    forced = c.forced.copy()
    c.regs[0x30160204] = 0
    started, completed, waits, returns, creates, sent, draws = [], [], [], [], [], [], []
    src, dst = 0x4b000000, 0x4b001000
    payload = bytes(range(256))*8
    c.write_bytes(src, payload)
    c.write_bytes(dst, bytes(len(payload)))
    warm = inject == START and not fail
    failed_at = {5: 0x195698, 4: 0x198be8}.get(fail)
    deleted, callers, dispatch = [], [], []
    warm_delays, pauses = [], []
    irq_delay = delay
    armed = False

    def submit(m, times):
        assert m.r32(m.r32(camera.CUR)+0x14) == SCREEN
        times.append(m.ms())
        m.gui(COPY, (dst & 0x1fffffff) >> 2, (src & 0x1fffffff) >> 2, len(payload)//4)
        m.gui(lambda m: times.append(m.ms()))

    def observe(m):
        nonlocal armed
        pc = m.r[15]
        if pc == SITE:
            draws.append(m.ms())
            if armed:
                armed = False
                submit(m, tick)
        if pc == CREATE:
            if fail:
                assert not (m.r8(READY) or m.r32(EVENT) or m.r32(SEM))
            creates.append((m.who(), m.r32(DISPATCH)))
            callers.append(m.r[14])
        if fail and tn.UI_START <= m.r[14] < tn.UI_START+256:
            if pc in (tn.UI_SYMS['dis_dsp'], tn.UI_SYMS['ena_dsp']):
                dispatch.append(m.r32(DISPATCH))
        if fail and len(creates) == 1:
            if pc == failed_at:
                # Model the first empty RTOS free list at the native head
                # comparison. Leave the list itself and the retry untouched.
                assert m.r32(DISPATCH) == 2 and m.r[5] != m.r[0]
                m.r[5] = m.r[0]
            if pc == tn.UI_SYMS['delete_flag']:
                assert fail == 4 and m.r[0] == m.r32(EVENT) and m.r32(SEM) == 0xffffffde
                deleted.append(m.r[0])
            if pc == tn.UI_SYMS['ena_dsp']:
                assert not (m.r8(READY) or m.r32(EVENT) or m.r32(SEM))
                for flag in deleted:
                    assert not m.r32(0xc15cbad4 + 24*flag + 8)
        if pc == inject and not sent:
            submit(m, sent)
        if pc == START:
            assert not m.r32(DISPATCH)
            started.append((m.r32(EVENT), m.r32(SEM)))
            # Only model the test payload, not screen pixels. The IRQ reads
            # the live event ID, not an ID captured at the start of the copy.
            # Inspect the written descriptor, not Camera._io's synthetic
            # bit changes after repeated CPU polling of a status register.
            a, b, wh, last = struct.unpack('<4I', m.read_bytes(0x30160208, 16))
            n = 4*(((wh & 65535)+1)*(wh >> 16)+last+1)
            def finish(mm):
                if (b << 2) & 0x1fffffff == dst & 0x1fffffff:
                    assert ((a << 2) & 0x1fffffff) == src & 0x1fffffff and n == len(payload)
                    mm.write_bytes(dst, mm.read_bytes(src, n))
                completed.append(mm.r32(EVENT))
                mm.sub(IRQ)
            m.after(irq_delay, finish)
        if pc == 0x194dfc:
            waits.append(m.r[0])
        if pc == 0x194e00:
            assert m.r[0] == 0
            returns.append(m.who())

    sites = {SITE, CREATE, inject, START, 0x194dfc, 0x194e00}
    if fail:
        sites.update((failed_at, tn.UI_SYMS['delete_flag'], tn.UI_SYMS['dis_dsp'], tn.UI_SYMS['ena_dsp']))
    for pc in sites:
        assert pc not in c.hooks and pc not in c.code_hooks
        c.code_hooks[pc] = observe
    # Isolate page selection from content: use an empty native draw callback
    # (bx lr) on the settings page, then the actual screen task and copy.
    if other_page:
        assert c.r32(SETTINGS) == 0xb00 and c.r32(0x3d8d0c) == 0xe12fff1e
        c.w32(half.PAGE, SETTINGS)
    c.w32(REQ[0], 0x3d8d0c if other_page else 0x12aab8)
    c.w32(REQ[0]+4, 1)
    c.w8(REQ[0]+8, 1)
    c.after(1, lambda m: m.sub(0x1957ec, m.r32(0xc140e75c), 4))
    c.run(300)
    if other_page:
        c.w32(half.PAGE, half.PHOTO)
    main = camera.tcb(2)
    if not fixed and not warm:
        assert len(creates) == 2 and len(sent) == 1 and len(completed) >= 2
        assert waits[0] != waits[1] and waits[0] not in completed
        assert c.r32(main+0x2c) == waits[0] and 0x194e00 in c.trace(main)
    else:
        expected = [] if prewarmed else [2 if fixed else 0]
        if fail:
            # Stock immediately needs a copy. The module defers that copy
            # until the next protected draw, after dispatch was restored.
            expected.append(2 if module else 0)
            assert dispatch == [0, 2] * expected.count(2)
        for lr, mode in zip(callers, expected, strict=True):
            if mode == 2:
                assert tn.UI_START <= lr < tn.UI_START+256
            else:
                assert lr in (0x1951c8, 0x19528c)
        assert [mode for _, mode in creates] == expected and len(sent) == 2
        assert len(deleted) == int(fail == 4)
        assert sent[1]-sent[0] >= delay
        screen, = [t for _, entry, _, _, t in c.tasks() if entry == SCREEN]
        def idle(m):
            return (len(started) == len(completed) == len(returns) and not m.jobs and
                    m.r8(main+0x23) == m.r8(screen+0x23) == 2 and
                    m.r32(main+0x2c) == m.r32(0xc140e350) and m.r32(screen+0x2c) == m.r32(0xc140e75c))
        c.run_until(idle, 1500)
        before = len(draws)
        c.gui(0x2866c, 1)
        c.run_until(lambda m: len(draws) > before and idle(m), 2000)
        if warm:
            # Request new work at each draw. Clear the destination so a stale
            # transfer cannot satisfy the next payload check.
            for i, irq_delay in enumerate((0.5, 2, 6, 12)*(32 if stress else 3)):
                if stress and i % 16 == 0:
                    ms = (125, 500, 1000, 2500)[(i//16) % 4]
                    c.run(ms)
                    c.run_until(idle, 2000)
                    assert c.ready and c.lv_on and not c.errors and c.forced == forced
                    pauses.append(ms)
                tick = []
                armed = True
                c.write_bytes(dst, bytes(len(payload)))
                c.gui(0x2866c, 1)
                c.run_until(lambda m: len(tick) == 2 and idle(m), 2000)
                assert tick[1]-tick[0] >= irq_delay and c.read_bytes(dst, len(payload)) == payload
                warm_delays.append(irq_delay)
        assert len(creates) == len(expected) and len(started) >= 2 and len(set(started)) == 1
        assert waits == completed and c.r8(READY) == 1 and c.r32(DISPATCH) == 0
        assert started[0] == (c.r32(EVENT), c.r32(SEM)) and all(started[0])
        if prewarmed:
            assert started[0] == initial[1:]
        assert 0x262dc in c.trace(main)
    assert c.read_bytes(dst, len(payload)) == payload and c.ready and c.lv_on
    assert not c.errors and c.forced == forced, (c.errors, c.forced-forced)
    used, total = c.stacks()[SCREEN]
    assert total > used
    row = dict(firmware=c.sha, module=bool(module), first_page='settings' if other_page else 'photo',
               inject=hex(inject), irq_delay_ms=delay,
               initial=initial, creates=creates, draws=len(draws), starts=started, wait_ids=waits, irq_ids=completed,
               returned=len(returns), main_returned=len(sent) == 2, user_payload_verified=True,
               main_stack=[hex(x) for x in c.trace(main)], screen_spare=total-used, warm_delays_ms=warm_delays,
               idle_intervals_ms=pauses, elapsed_ms=c.ms(),
               first_alloc_error=fail, released_flags=deleted, alloc_callers=[hex(a) for a in callers])
    print('[PASS]', c.sha[:8], 'module:', bool(module), hex(inject), 'delay:', delay,
          'create:', len(creates), 'wait/IRQ:', waits[:2], completed[:2], 'GUI returned:', row['main_returned'],
          'warm redraws:', len(warm_delays), 'allocation error:', fail)
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('out', 'prior', 'module'):
        p.add_argument('--'+arg, type=Path, required=True)
    p.add_argument('--stress', action='store_true', help='Additional idle / 128 concurrent redraw cycles per configuration')
    args = p.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    image = args.out/meta['image']
    assert tn.sha(args.module.read_bytes()) == af.V57_MODULE
    old, new = args.prior.read_bytes(), image.read_bytes()
    assert tn.sha(old) == tn.V58_IMAGE and tn.sha(new) == meta['sha256'] and len(old) == len(new)
    a, b = [af.gain.isp.decode(mc, data) for data in (old, new)]
    compare(a, b, meta)
    report = dict(model='Synthetic GUI preemption, lens, DMA transfer and IRQ. Not a physical freeze trace.',
                  firmware=meta['sha256'], prior=tn.V58_IMAGE, module=af.V57_MODULE, guards=guards(b), cases=[])
    for module in (None, args.module):
        if args.stress:
            report['cases'].append(race(image, module, True, START, 2, stress=True))
            gc.collect()
            continue
        for fw, trigger, delay in ((args.prior, CREATE, 2), (image, CREATE, 2),
                                   (image, 0x195180, 0.5), (image, 0x195198, 12),
                                   (args.prior, START, 2), (image, START, 2)):
            report['cases'].append(race(fw, module, fw == image, trigger, delay))
            gc.collect()
        for error in (4, 5):
            report['cases'].append(race(image, module, True, START, 2, error))
            gc.collect()
    name = 'ui_stress.json' if args.stress else 'ui_sync.json'
    (args.out/name).write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
