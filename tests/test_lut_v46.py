"""Compare the original-colour SD module with a verified V37 and boot virtual SD cards.

Run from the upstream tree with --image <original f3> --v37 <historical V37 dir>
--out <V46 or V47 dir> --bank <one non-neutral SD profile> [--isp-image <full ISP v1>].
No device I/O. Compare firmware requests, not the colours of simulated pixels.
"""
import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

from test_lut_v38 import (ENDED_ROLL, PAGE, PHOTO, MONITOR, SHUTTER, build, hw, isp, load,
                          m1codec, select, virtual_module)
from pack_m1_lut import bank as pack


def profiles(bank):
    assert len(bank) == 368 and pack([bank[16:]]) == bank
    entries = [bank[16:]]
    for i in range(1, 26):
        item = bytearray(entries[0])
        item[1:72:3] = bytes([96+2*i])*24
        struct.pack_into('<I', item, 108, struct.unpack_from('<I', item, 108)[0] ^ i)
        entries.append(item)
    return pack(entries)


def compare(image, old, module, bank):
    segs = isp.decode(m1codec, image.read_bytes())
    cameras = []
    for path in (old, module):
        cam = isp.instrument(hw, segs, path)
        sym = hw.read_json(path.with_name('symbols.json'))
        assert 'isp1_bound' not in sym
        load(cam, sym, bank)
        cameras.append((cam, sym))
    for addr, size in ((hw.PRIMARY, 112+18), (hw.GAMMA, 8192)):
        a, b = (cam.m.mem_read(addr, size) for cam, _ in cameras)
        assert a == b, hex(addr)
    print('[PASS] V37 M9 record, B matrix and both 4096-byte gamma tables identical')

    count = 0
    def run(value, edits=None):
        nonlocal count
        a, b = (select(cam, sym, value, edits) for cam, sym in cameras)
        assert a == b
        key, current = (cam.u32(hw.MARK) for cam, _ in cameras)
        assert key == current
        if value >= 15:
            assert key == struct.unpack_from('<I', bank, 16+352*(value-15)+108)[0]
        for kind in (0, 1):
            for iso in (200, 1600):
                state = {0x70: iso, 0x148: kind, 0x13c: 1}
                ref, new = (isp.capture(cam, kind, a, state) for cam, _ in cameras)
                assert ref == new, (value, kind, iso, [k for k in ref if ref[k] != new[k]])
                count += 1
                if not kind and iso == 200:
                    live = tuple(map(tuple, isp.columns(ref)))
        return live

    clean = {v: run(v) for v in (0, *range(6, 41))}
    assert len(set(clean[v] for v in range(15, 41))) == 26
    assert clean[0] != clean[15]
    for v in (0, 6, 14, 15, 40):
        edited = run(v, [5, 10, 4]*7 + [3, -9])
        assert edited != clean[v]
        other = 15 if v == 40 else 40
        assert run(other) == clean[other] and run(v) == edited
        assert run(v, [0]*23) == clean[v]
    print(f'[PASS] {count} V37 reference traces: live/still, ISO 200/1600, 36 looks, HSL, mix, reset')
    new, sym = cameras[1]
    new.put(hw.ROLL, ENDED_ROLL)
    select(new, sym, 0, [5, 10, 4]+[0]*20)
    for state in range(4):
        new.put(hw.ROLL, ENDED_ROLL | state)
        trace = isp.capture(new, 0, 0, {0x70: 200, 0x148: 0, 0x13c: 1})
        assert (tuple(map(tuple, isp.columns(trace))) == clean[0]) == bool(state)
    print('[PASS] Standard HSL after roll end, active rolls retain priority')
    # camera.Camera starts the monitor with ctx+0x13c clear. Standard uses
    # a different chroma triplet here, unlike the fixed film records.
    ref, sym = cameras[0]
    select(ref, sym, 0)
    clean[0] = tuple(map(tuple, isp.columns(isp.capture(ref, 0, 0, {0x70: 0, 0x13c: 0}))))
    return clean


def guard(image, module, sym):
    segs = isp.decode(m1codec, image.read_bytes())
    cam = hw.Camera(segs)
    for base in (0x2000, 0x43f800):
        cam.m.mem_write(0x40000000+base, segs[base])
    cam.m.mem_write(hw.BASE, module.read_bytes())
    entry = sym['stock_isp_match']
    sites = list(isp.build.HOOKS)
    stock = [isp.build.HOOKS[pc][0] for pc in sites]
    v1 = [cam.u32(pc) for pc in sites]
    assert all(a != b for a, b in zip(v1, stock))
    dispatch, state = 0xc15bc20c, sym['stock_state']
    busy = [(SHUTTER, i) for i in (1, 2, 3)] + [(0xc1513908, 1), (0xc14098a0, 1),
            (0xc1424b10, 1), (0xc1514764, 1), (0xc14696e0, 5)]
    warm = [(PAGE, PHOTO), (0xc1573f88, 1), (0xc1573fb8, 0x30249800)]
    for addr, _ in busy + warm + [(dispatch, 0)]:
        cam.put(addr, 0)
    cam.m.mem_write(0xc1401123, b'\0')
    calls, writes = [], []
    refuse = corrupt = False

    def write(m, op, addr, size, val, _):
        if addr == state and size == 4:
            return
        assert size == 4 and addr-0x40000000 in sites
        writes.append((addr-0x40000000, val))

    def kernel(m, pc, size, _):
        calls.append(pc)
        if pc == sym['dcache_drop']:
            start = cam.reg(0)
            assert start in sites and cam.reg(1) == start+3
            cam.put(start, cam.u32(0x40000000+start))
        if corrupt and pc == sym['icache_flush'] and len(writes) == len(sites):
            cam.put(0x40000000+sites[1], v1[1])
        m.reg_write(UC_ARM_REG_R0, int(refuse and pc == sym['dis_dsp']))
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

    cam.m.hook_add(UC_HOOK_MEM_WRITE, write, begin=0x40000000, end=0x417fffff)
    for name in ('dis_dsp', 'ena_dsp', 'dcache_drop', 'icache_flush'):
        cam.m.hook_add(UC_HOOK_CODE, kernel, begin=sym[name], end=sym[name])

    def attempt(caller=0x91bb10):
        calls.clear()
        writes.clear()
        return cam.call(entry, r0=caller)

    identity = [0x40000000+a for a in (*sites, 0x92477c, 0x924898, 0x41464, 0x262f8)]
    for addr in identity+[dispatch]:
        before = cam.u32(addr)
        cam.put(addr, before ^ 1)
        assert not attempt() and not writes, hex(addr)
        assert calls in ([], [sym['dis_dsp'], sym['ena_dsp']])
        cam.put(addr, before)
    for addr, value in busy + warm:
        cam.put(addr, value)
        assert attempt() == 2 and not writes, hex(addr)
        assert calls == [sym['dis_dsp'], sym['ena_dsp']]
        cam.put(addr, 0)
    cam.m.mem_write(0xc1401123, b'\1')
    assert attempt() == 2 and not writes
    cam.m.mem_write(0xc1401123, b'\0')
    assert not attempt(0) and not calls and not writes
    for i, site in enumerate(sites):
        cam.put(0x40000000+site, stock[i])
        assert not attempt() and not writes
        cam.put(0x40000000+site, v1[i])
    refuse = True
    assert not attempt() and not writes and calls == [sym['dis_dsp']]
    refuse, corrupt = False, True
    assert not attempt() and writes == list(zip(sites, stock))+list(zip(sites, v1))
    assert all([cam.u32(base+pc) for pc in sites] == v1 for base in (0, 0x40000000))
    corrupt = False
    cam.put(SHUTTER, 4)
    assert attempt() == 1 and writes == list(zip(sites, stock))
    assert calls == [sym['dis_dsp']]+[sym['dcache_drop']]*6+[sym['icache_flush'], sym['ena_dsp']]
    assert all([cam.u32(base+pc) for pc in sites] == stock for base in (0, 0x40000000))
    assert attempt() and not writes and not calls
    print('[PASS] ISP v1: mixed/unknown words, busy states, caller and lock refusal, rollback and no second write')

    def resume():
        calls.clear()
        writes.clear()
        return cam.call(sym['stock_isp_resume'], r0=state, r1=sym['ext_tick_v'])

    for pc, val in zip(sites, v1):
        cam.put(pc, val)
        cam.put(0x40000000+pc, val)
    cam.put(PAGE, PHOTO)
    cam.m.mem_write(0xc14c76d2, b'\1')
    cam.put(0x40041464, 0xea566466)
    cam.put(0x400262f8, 0xeb000000 | ((sym['ext_tick_v']-0x26300) >> 2))
    cam.put(state, 1)
    for addr, value in busy + [(PAGE, 0), (dispatch, 1)]:
        before = cam.u32(addr)
        cam.put(addr, value)
        assert not resume() and not writes and cam.u32(state) == 1
        cam.put(addr, before)
    refuse = True
    assert not resume() and not writes and calls == [sym['dis_dsp']] and cam.u32(state) == 1
    refuse = False
    for addr in identity:
        before = cam.u32(addr)
        cam.put(addr, before ^ 1)
        assert not resume() and not writes and cam.u32(state) == 2, hex(addr)
        cam.put(addr, before)
        assert not resume() and not writes and not calls
        cam.put(state, 1)
    corrupt = True
    assert not resume() and writes == list(zip(sites, stock))+list(zip(sites, v1))
    assert cam.u32(state) == 2 and not resume() and not writes and not calls
    corrupt = False
    cam.put(state, 1)
    assert resume() and writes == list(zip(sites, stock)) and cam.u32(state) == 0
    assert resume() and not writes and not calls
    print('[PASS] Deferred restore: busy/dispatch wait, installed branch validation, single commit or terminal rollback')


def startup(image, module, bank, sym, clean):
    """Model the photo task having run before the card worker gets to ext_entry."""
    import camera

    for name, card, initial, expected in [
            ('live', 'exfat', {PAGE: PHOTO}, 0),
            ('released', 'fat32', {SHUTTER: 4}, None),
            ('gamma', 'fat32', {0xc1573fb8: 0x30249800}, 14),
            ('half', 'exfat', {PAGE: PHOTO, SHUTTER: 1}, 15),
            ('changed', 'exfat', {0xc1573f88: 1}, 16)]:
        c = camera.Camera(file=str(image), card=card, verbose=False)
        selected = 15 if expected == 16 else expected
        key = 0 if not selected else hw.KEY if selected == 14 else struct.unpack_from('<I', bank, 16+108)[0]
        admissions, entries, refreshes, live = [], [], [], []

        def before_entry(m):
            for addr, value in initial.items():
                m.w32(addr, value)
            m.w32(hw.MARK, key)
            m.w32(hw.ROLL, ENDED_ROLL)

        def sample(m):
            ceq = struct.unpack('<192I', m.read_bytes(m.r[0], 768))
            live.append(tuple(map(tuple, isp.columns(dict(ceq=ceq)))))

        c.code_hooks[0xc0000000+sym['ext_entry']] = before_entry
        c.code_hooks[0xc0000000+sym['lut_bss_begin']] = lambda m: admissions.append(m.r[0])
        for pc in (0xc15da024, sym['ext_begin']):
            c.code_hooks[pc] = lambda m: entries.append(m.r[15])
        c.code_hooks[sym['live_apply']] = lambda m: refreshes.append(m.r32(sym['stock_state']))
        c.code_hooks[0x41daac] = sample
        virtual_module(c, module.read_bytes())
        if selected == 15:
            virtual_module(c, bank, 'M1LUT.BIN')
        c.boot()
        c.settings()
        c.card_in()
        c.liveview()
        c.run(1050)
        assert not c.errors and admissions == [1 if name == 'released' else 2], (name, c.errors, admissions)
        assert entries == [0xc15da024, sym['ext_begin']]
        assert c.r32(sym['preview_ready']) == c.r32(sym['sp_ready']) == 1
        assert c.r32(0x262f8) == 0xeb000000 | ((sym['ext_tick_v']-0x26300) >> 2)
        assert c.r32(0x41464) == 0xea566466
        assert c.r32(sym['loaded']) == (26 if selected == 15 else 0)
        if name in ('gamma', 'half', 'changed'):
            assert c.r32(sym['stock_state']) == 1 and not c.r32(sym['lut_live'])
            assert c.r32(0x3d6cbc) == 0x1b1534dc and not refreshes
            if name == 'changed':
                c.skip(0xf479c, 'settings flash', ret=1)
                c.skip(0x2866c, 'UI acknowledgement', ret=0)
                c.call_gui(0x15f8840, 11)
                c.run(250)
                key = struct.unpack_from('<I', bank, 16+352+108)[0]
                assert c.r32(hw.MARK) == key and not refreshes
            c.w32(SHUTTER, 4)
            c.w32(PAGE, PHOTO)
            c.run(550)
        assert not c.errors and c.r32(sym['stock_state']) == 0, (name, c.errors)
        assert all(c.r32(pc) == old for pc, (old, _, _) in isp.build.HOOKS.items())
        assert not c.r32(sym['resume_key']) and c.r32(hw.MARK) == key
        if expected is not None:
            assert refreshes == [0] and live and live[-1] == clean[expected], (name, refreshes, len(live))
            assert c.r32(hw.CURRENT) == c.r32(MONITOR) == (40 if expected else 0)
        live.clear()
        refreshes.clear()
        c.run(350)
        assert not c.errors and not live and not refreshes
        print(f'[PASS] {card} {name}: v149, HUD tick, PEAK and preview installed; look {expected}, no repeat')


def drill(image, module, bank, clean=None):
    import camera
    import cardread

    sym = hw.read_json(module.with_name('symbols.json'))
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    entries, isp_calls = [], []
    # The f3 loader uses the cached alias until the absolute jump to ext_begin.
    c.code_hooks[0xc0000000 + sym['lut_bss_begin']] = lambda m: entries.append(m.r[15])
    if clean is not None:
        key = struct.unpack_from('<I', bank, 16+108)[0]

        def restore(m):
            m.w32(hw.MARK, key)
            m.w32(hw.ROLL, ENDED_ROLL)
            m.w32(PAGE, 0)

        c.code_hooks[sym['lut_load_bank']] = restore
        # Record any actual dispatch into ISP v1, including during startup.
        for site in isp.build.HOOKS:
            word = c.r32(site)
            if word >> 24 in (0x1b, 0xeb, 0xea):
                dest = site+8+4*(word & 0xffffff)
                if isp.build.AREA <= dest < isp.build.DMA:
                    c.code_hooks[dest] = lambda m: isp_calls.append(m.r[15])
    virtual_module(c, module.read_bytes())
    virtual_module(c, bank, 'M1LUT.BIN')
    c.boot()
    c.settings()
    c.card_in()
    c.liveview()
    c.run(900)
    assert not c.errors, c.errors
    if clean is None:
        assert not entries and not c.r32(sym['preview_ready']) and not c.r32(sym['loaded'])
        assert c.r32(0x3d6cbc) == 0x1b1534dc
        print('[PASS] ISP v1: wrong-base module declined before the v149 installer')
        return
    assert len(entries) == 1 and c.r32(sym['preview_ready']) == c.r32(sym['preview_on']) == 1
    for pc, (word, _, _) in isp.build.HOOKS.items():
        assert c.r32(pc) == word, hex(pc)
    c.skip(0xf479c, 'settings flash', ret=1)
    c.skip(0x2866c, 'UI acknowledgement', ret=0)
    if not c.r32(sym['loaded']):
        c.run(1400)
    assert c.r32(sym['loaded']) == 26
    c.w32(PAGE, PHOTO)

    def colours(m, ptr):
        ceq = struct.unpack('<192I', m.read_bytes(ptr, 768))
        return tuple(map(tuple, isp.columns(dict(ceq=ceq))))

    live, shots = [], []
    c.code_hooks[0x41daac] = lambda m: live.append(colours(m, m.r[0]))
    c.w32(SHUTTER, 1)
    c.run(300)
    assert not live and c.r32(sym['resume_key']) == key
    c.w32(SHUTTER, 4)
    c.run(700)
    assert not c.r32(sym['resume_key']) and live and live[-1] == clean[15]
    assert c.r32(hw.CURRENT) == c.r32(MONITOR) == 40
    live.clear()
    c.w32(sym['resume_key'], key ^ 1)
    c.run(250)
    assert not c.r32(sym['resume_key']) and not live
    print('[PASS] Saved LUT waits for live view and release; stale key cancelled')
    for slot in (9, 10, 11, 0, 10):
        live.clear()
        c.call_gui(0x15f8840, slot)
        c.run(300)
        assert not c.errors and live and live[-1] == clean[5+slot if slot else 0], (slot, len(live), c.errors)
        assert c.r32(hw.CURRENT) == c.r32(MONITOR) == (40 if slot else 0)
    assert c.r32(hw.MARK) == key
    print('[PASS] Virtual SD: M9 -> external A -> B -> Standard -> A, actual v149 settings queue')

    def sample(m):
        ctx = m.r32(m.r[13]+20)
        if m.r32(ctx+0x148) == 1:
            shots.append((m.r32(ctx+0x44), colours(m, m.r[7])))

    before = cardread.ExFatReader(c.disk).tree()
    c.code_hooks[0x3e68a8] = sample
    c.w32(SHUTTER, 1)
    c.gui(0x7d09c, c.block(0, 0, 0))
    c.run(700)
    assert not c.call_gui(sym['lut_input'], c.block(0, 0, 0x10032, 0), 0, 0)
    c.w32(SHUTTER, 2)
    c.gui(0x7d14c, c.block(0, 0, 0, 0))
    c.after(150, lambda m: m.gui(0x7d198, m.block(0, 0, 0, 0)))
    c.after(180, lambda m: m.w32(SHUTTER, 4))
    c.run(4800)
    assert not c.errors and not c.r32(0xc1513908) and not c.r32(0xc14098a0), c.errors
    assert shots and all(row == (40, clean[15]) for row in shots), [row[0] for row in shots]
    reader = cardread.ExFatReader(c.disk)
    files = reader.tree()
    path, = [p for p in files.keys()-before.keys() if p.upper().endswith('.JPG')]
    jpeg = reader.read(files[path])
    assert jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9') and jpeg[0x1390] == 40
    assert struct.unpack('<II', reader.read(files['/M1LUT.IDX']))[1] == key
    assert reader.read(files['/M1LUT.BIN']) == bank and not reader.problems
    assert not isp_calls, isp_calls
    print('[PASS] Virtual half/full press: V37 capture colour, JPEG mode 40 and correct SD index key')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ('image', 'out', 'v37', 'bank'):
        parser.add_argument('--'+k, type=Path, required=True)
    parser.add_argument('--isp-image', type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Assertions required')
    old, module = [folder/'build/M1PLUS.BIN' for folder in (args.v37, args.out)]
    assert isp.build.sha(args.image.read_bytes()) == isp.build.F3
    assert isp.build.sha(old.read_bytes()) in isp.build.V37
    build.b.verify_32f3_image(module.read_bytes())
    assert module.read_bytes() == (args.out/'trial/M1PLUS.BIN').read_bytes()
    bank = profiles(args.bank.read_bytes())
    clean = compare(args.image, old, module, bank)
    drill(args.image, module, bank, clean)
    if args.isp_image:
        assert isp.build.sha(args.isp_image.read_bytes()) == build.ISP_V1
        sym = hw.read_json(module.with_name('symbols.json'))
        if 'stock_isp_resume' in sym:
            guard(args.isp_image, module, sym)
            startup(args.isp_image, module, bank, sym, clean)
            drill(args.isp_image, module, bank, clean)
        elif sym['stock_isp_match'] >= 0x164db80:
            # Archived V46 RAM build: only the original cold-start path exists.
            drill(args.isp_image, module, bank, clean)
        else:
            drill(args.isp_image, module, bank)


if __name__ == '__main__':
    main()
