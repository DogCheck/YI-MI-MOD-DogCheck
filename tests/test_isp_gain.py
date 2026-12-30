'''Offline gain-transition tests on the actual packaged 3.2-f3 MAIN, without an SD module.'''
import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

import test_isp_f3 as isp

G, H, X = 0xc14697d8, 0xc146f4d8, 0xc146f5d8
MOVIE, CONFIG, WORD = 0xc1401123, 0x3d7fa0, 0x30210b1c
READS = (0x3e17fc, 0x3e17c4, 0x3e1700, 0x3e1714, 0x3e0fac, 0x3e1714,
         0x3e182c, 0x3e1868, 0x3e177c, 0x3e0a78, 0x3e177c)


def compare_images(v1, new, meta):
    assert meta['gain_base'] == isp.gain.V1
    hooks = isp.gain.hooks_for(meta)
    start, size = meta['gain_start'], meta['gain_bytes']
    assert start == isp.gain.START and 0 < size <= isp.build.DMA-start
    for va, data in v1.items():
        want = bytearray(data)
        if va == 0x2000:
            for pc, (before, op, name) in hooks.items():
                assert struct.unpack_from('<I', data, pc-va)[0] == before
                dest = meta['symbols'][name]
                assert start <= dest < start+size and not dest % 4
                struct.pack_into('<I', want, pc-va, op << 24 | ((dest-pc-8) >> 2))
        elif va == 0x43f800:
            p = start-va
            assert not any(data[p:p+size])
            want[p:p+size] = new[va][p:p+size]
        assert new[va] == want, hex(va)
    print(f'[PASS] vs ISP v1: {len(hooks)} branches and {size} bytes of padding only')


class Probe:
    def __init__(self, hw, image):
        self.hw = hw
        self.cam = c = isp.instrument(hw, image)
        self.reads, self.writes = [], []
        self.changes, self.hits = {}, Counter()

        def read(m, access, addr, size, val, user):
            assert size == 4 and addr == H
            self.reads.append(m.reg_read(UC_ARM_REG_PC))

        def write(m, access, addr, size, val, user):
            self.writes.append((addr, val))

        def change(m, pc, size, user):
            self.hits[pc] += 1
            key = (pc, self.hits[pc])
            if key in self.changes:
                c.put(H, self.changes.pop(key))

        c.m.hook_add(UC_HOOK_MEM_READ, read, begin=H, end=H+3)
        for addr in (G, H):
            c.m.hook_add(UC_HOOK_MEM_WRITE, write, begin=addr, end=addr+3)
        for pc in set(READS) | {0x3d6cc0}:
            c.m.hook_add(UC_HOOK_CODE, change, begin=pc, end=pc)

    def run(self, h=None, changes=(), *, g=100, fill=0, kind=0, scene=2, channel=0, mode=0,
            movie=0, ctx=X, init=True, pc=CONFIG, args=None):
        c = self.cam
        if fill is not None:
            c.m.mem_write(self.hw.STACK-0x10000, bytes([fill])*0x10000)
        c.put(0xc14696e0, scene)
        c.put(0x30210730, 410 << 16)
        c.put(0x30210734, 512 << 16)
        c.m.mem_write(MOVIE, bytes([movie]))
        c.put(G, g)
        if h is not None:
            c.put(H, h)
        initial = c.u32(H)
        c.trace, c.io, c.gammas, c.pages = {}, [], [], {}
        try:
            if ctx:
                c.m.mem_write(ctx, bytes(0x17c))
                if init:
                    if ctx == X:
                        c.call(0x3d8d04)
                    else:
                        c.call(0x3d8a08, r0=ctx)
                    c.call(0x3d8d3c, r0=kind, r1=ctx)
                    c.call(0x3d913c, r0=kind, r1=ctx)
                    assert c.u32(ctx+0x70) == g
                for offset, value in ((0x10, scene), (0x44, mode), (0x70, g), (0x148, channel)):
                    c.put(ctx+offset, value)
            self.changes = {(a, n): v for a, n, v in changes}
            self.hits.clear()
            self.reads.clear()
            self.writes.clear()
            c.io.clear()
            regs = dict(r0=kind, r1=ctx, r2=0, r3=0)
            regs.update(args or {})
            ret = c.call(pc, **regs)
            assert not self.changes and not self.writes, (self.changes, self.writes)
            assert c.u32(G) == g and c.u32(H) == (changes[-1][2] if changes else initial)
            return ret, c.io, c.gammas
        finally:
            final = c.u32(H)
            for page, data in c.pages.items():
                c.m.mem_write(page, data)
            c.pages = None
            c.put(H, final)


def word(result):
    return {a: v for a, _, v in result[1]}[WORD]


def expected(result, meta, initial=None):
    ret, writes, gammas = result
    return ret, isp.expected_live_writes(writes, meta, initial), gammas


def transitions(stock, v1, new, sample, meta):
    mixed = {}
    for before, after, bad_word in [(100, 1600, 0xff0030), (1600, 100, 0x20)]:
        for label, probe in [('f3', stock), ('v1', v1)]:
            base = probe.run(before)
            end = probe.run(after)
            result = probe.run(before, [(0x3e0fac, 1, after)])
            assert word(result) == bad_word and bad_word not in (word(base), word(end))
            mixed[f'{label}:{before}->{after}'] = [hex(word(r)) for r in (base, result, end)]
    print('[PASS] Reproduced mixed values in f3 and ISP v1:', mixed)
    cases = 0
    for before, after in [(100, 1600), (1600, 100), (200, 201), (401, 400), (800, 801), (3200, 3199)]:
        ref = expected(v1.run(before), meta)
        reads = tuple(v1.reads)
        n_writes = 7153 if meta.get('live_release') else 7156
        assert reads == READS and len(ref[1]) == n_writes, (before, reads, len(ref[1]))
        points = [(pc, reads[:i+1].count(pc)) for i, pc in enumerate(reads)] + [(0x3d6cc0, 1)]
        for pc, n in points:
            got = new.run(before, [(pc, n, after)])
            assert new.reads == [sample] and got == ref, (before, after, hex(pc), n, new.reads)
            cases += 1
        # Keep the emulated producer's last value; do not reseed H between passes.
        assert new.run() == expected(v1.run(after), meta) and new.reads == [sample]
        assert new.run(before, [(0x3e17fc, 1, after), (0x3e0fac, 1, 750),
                                (0x3e177c, 2, after)]) == ref and new.reads == [sample]
    print(f'[PASS] {cases} single and 6 multiple changes; ordered I/O, return, gamma and next pass')
    return dict(mixed_word=hex(WORD), original=mixed, single_changes=cases, multi_changes=6,
                next_pass=6, original_reads=len(READS), fixed_reads=1, io_writes=len(ref[1]))


def fallbacks(hw, v1, new, sample, meta):
    stable = 0
    for fill in (0, 0x55, 0xff, None):
        for g, h in [(100, 750), (1600, 100), (200, 200), (401, 801)]:
            for ctx, init in [(X, True), (hw.CTX, False)]:
                kw = dict(fill=fill, ctx=ctx, init=init, g=g, mode=0x28 if not init else 0,
                          args=dict(r4=0x56781234, r7=0x81023100, r9=0xcccccccd))
                assert new.run(h, **kw) == expected(v1.run(h, **kw), meta), (fill, g, h, ctx)
                assert new.reads == [sample] and len(v1.reads) == len(READS)
                stable += 1
    bypass = [dict(kind=1, channel=1), dict(kind=3), dict(channel=1), dict(scene=5), dict(movie=1),
              dict(ctx=0), dict(pc=0x3d8650), dict(pc=0x356154, args=dict(r1=0)),
              dict(pc=0x3e17c0, args=dict(r9=0)), dict(pc=0x3e17c0, args=dict(r9=0xffffffff))]
    bypass.extend(dict(pc=0x3d8110, **kw) for kw in bypass[:5])
    bypass.extend(dict(pc=0x3d8114, **kw) for kw in bypass[:5])
    if not meta.get('live_release'):
        bypass.append(dict(pc=0x3d8114))
    if not meta.get('live_ceq'):
        bypass.append(dict(pc=0x3d8110))
    for value in (1, 2):
        bypass.extend([dict(pc=0x3d849c, args=dict(r2=value)), dict(pc=0x356104, args=dict(r1=value))])
    for kw in bypass:
        assert new.run(750, **kw) == v1.run(750, **kw), kw
        assert new.reads == v1.reads and sample not in new.reads, (kw, new.reads, v1.reads)
    print(f'[PASS] {stable} stable configurations; {len(bypass)} bypass, shared helper and partial updates')
    return dict(stable=stable, bypass=len(bypass))


def check_partial(v1, new, sample):
    '''Exercise both 3d6a00 callers outside 3d7fa0, including warm registers.'''
    changes = warm = transients = 0
    examples = {}
    fields = 0xff01ff
    for name, kw, prefix in [('direct', dict(pc=0x3d8114), []),
                             ('release', dict(pc=0x3d8d9c, args=dict(r0=4, r1=0)), [0x3d8ba8])]:
        for h, target in [(100, 1600), (1600, 100), (150, 210), (200, 201), (401, 400),
                          (800, 801), (900, 200), (3200, 3199), (50, 10636)]:
            old = v1.run(h, **kw)
            assert v1.reads == prefix + list(READS[2:6]) and len(old[1]) == 7
            ref = old[0], isp.expected_words(old[1]), old[2]
            if h in (100, 1600):
                mixed = v1.run(h, [(0x3e0fac, 1, target)], **kw)
                assert word(mixed) == (0xff0030 if h == 100 else 0x20)
                examples[f'{name}:{h}->{target}'] = dict(mixed=hex(word(mixed)), fixed=hex(word(ref)))
            for pc, occurrence in ((0x3e1700, 1), (0x3e1714, 1), (0x3e0fac, 1), (0x3e1714, 2)):
                assert new.run(h, [(pc, occurrence, target)], **kw) == ref, (name, h, pc, occurrence)
                assert new.reads == prefix + [sample]
                changes += 1
            last = v1.run(target, **kw)
            assert new.run(**kw) == (last[0], isp.expected_words(last[1]), last[2])
            assert new.reads == prefix + [sample]
            for fill, pattern in ((0, 0), (0x55, 0xa55aa55a), (0xaa, 0xffffffff)):
                initial = {a: v | (pattern & ~fields) for a, _, v in old[1][-3:]}
                for probe in (v1, new):
                    for a, v in initial.items():
                        probe.cam.put(a, v)
                try:
                    prev = v1.run(target, fill=fill, **kw)
                    got = new.run(target, fill=fill, **kw)
                    assert got == (prev[0], isp.expected_words(prev[1]), prev[2])
                    assert len(got[1]) == 4 and new.reads == prefix + [sample]
                    final = {a: v for a, _, v in got[1][1:]}
                    assert all((v & ~fields) == (pattern & ~fields) for v in final.values())
                    assert [v & fields for v in final.values()] == [v for _, _, v in last[1][-3:]]
                    transients += sum(v not in (initial[a], final[a]) for a, _, v in prev[1][1:])
                    assert all(v in (initial[a], final[a]) for a, _, v in got[1][1:])
                    warm += 1
                finally:
                    for probe in (v1, new):
                        for a in initial:
                            probe.cam.put(a, 0)
    assert transients > 0
    print(f'[PASS] {changes} partial changes, {warm} warm updates; split-word transients {transients} -> 0')
    return dict(examples=examples, single_changes=changes, warm_updates=warm, original_transients=transients,
                fixed_transients=0, callback_reads=1, writes=4)


def replay(initial, writes):
    '''Count transient failures after each individual shadow store, not just final values.'''
    final = dict(initial)
    final.update((a, v) for a, _, v in writes)
    shadow = dict(initial)
    errors = Counter()
    for a, n, v in writes:
        shadow[a] = v
        if shadow[0x30210020] & (1 << 20) and shadow[0x30211d20] & 3:
            for key, plane in zip(('source', 'target'), isp.HUES):
                if a in plane or a in (0x30210020, 0x30211d20):
                    if any(shadow[x] >= shadow[y] for x, y in zip(plane, plane[1:])):
                        errors[key] += 1
        for base in isp.CURVES:
            if base <= a < base+72 and shadow[base] & 1:
                if all(any(shadow[j] != row[j] for j in range(base, base+72, 4)) for row in (initial, final)):
                    errors['tone'] += 1
    return errors


def check_ceq(v1, new, meta):
    local = 0x3d8110
    modes = (0, 0x18, 0x26, 0x27, 0x28, 0x29, 0x30)
    def shadow(row):
        return {a: v for a, _, v in row[1]}

    dirty, count = {}, 0
    for pc in (CONFIG, local):
        for mode in modes:
            for h in (100, 1600):
                baseline = v1.run(h, mode=mode, pc=pc)
                clean = expected(baseline, meta)
                for fill in (0, 0x55, 0xaa, 0xff):
                    old = v1.run(h, mode=mode, pc=pc, fill=fill)
                    got = new.run(h, mode=mode, pc=pc, fill=fill)
                    assert got == expected(old, meta) == clean, (pc, mode, h, fill)
                    if h == 100 and fill == 0xaa:
                        ref = shadow(baseline)
                        dirty[f'{pc:x}:{mode:x}'] = sum(v != ref[a] for a, v in shadow(old).items())
                    count += 1
    assert [dirty[k] for k in ('3d7fa0:0', '3d8110:0', '3d8110:18')] == [18, 36, 18]
    print(f'[PASS] {count} full/local cases on clean and dirty stacks; no stale curve words')

    refs = {m: shadow(new.run(100, pc=local, mode=m)) for m in modes}
    for row in refs.values():
        assert row[0x30210020] & (1 << 20) and row[0x30211d20] & 3
        assert all(row[a] < row[b] for plane in isp.HUES for a, b in zip(plane, plane[1:]))
    controls = {}
    pairs = 0
    for prev, initial in refs.items():
        for p in (v1, new):
            for a, v in initial.items():
                p.cam.put(a, v)
        for mode in modes:
            for pc in (local, CONFIG):
                kw = dict(pc=pc, mode=mode, fill=0xaa)
                old = v1.run(100, **kw)
                got = new.run(100, **kw)
                assert got == expected(old, meta, initial), (prev, mode, pc)
                assert not replay(initial, got[1]), (prev, mode, pc, replay(initial, got[1]))
                if pc == local:
                    assert shadow(got) == refs[mode]
                    if prev == 0 and mode == 0x18:
                        controls = dict(replay(initial, old[1]))
                    if prev == mode:
                        assert len(got[1]) == 291
                        for base in isp.CURVES:
                            assert [v for a, _, v in got[1] if a == base] == [initial[base]]
                pairs += 1
    assert controls == dict(source=13, target=15, tone=17), controls
    print(f'[PASS] {pairs} warm switches including reselects; Standard -> Vivid: {controls} -> zero')
    return dict(dirty_stack_cases=count, v1_dirty_words=dirty, warm_switches=pairs,
                v1_standard_vivid=controls, new_invalid_stores=0)


def native_paths(image, digest, before, after):
    '''Run the actual half-press entry, stopping short of lens/AF completion.'''
    import camera
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    assert c.sha == digest
    c.boot()
    c.settings()
    c.card_in()
    c.liveview()
    c.run(900)
    assert c.ready and not c.r32(0xc14c21e0)
    # The upstream model normally replaces this entire function with a wait.
    # Keep its simulated hardware and absent calibration. Exercise just the
    # native path through 36f390 to the return from the ISP configuration.
    del c.hooks[0x36e51c]
    trace, banks = [], []

    def step(m):
        pc = m.r[15]
        trace.append(pc)
        if pc == CONFIG:
            assert m.r[0] == 0 and m.r32(m.r[1]+0x148) == 0
            assert m.r[14] == (0x36f394 if len(banks) == 2 else 0x355be4)
            assert m.r32(m.r[1]+0x44) == (0x18 if not banks else 0)
        elif pc == 0x3e0fac:
            assert m.r32(H) == before
            m.w32(H, after)
        elif pc == 0x3d8020:
            assert m.r32(H) == after
            banks.append(bytes(m.read_bytes(0x30210000, 0x2200)))

    for pc in (0x36e51c, 0x36f390, CONFIG, 0x3e0fac, 0x3d8020, 0x36f394):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = step
    slot = c.call_gui(0x40a28)
    assert 0 <= slot < 8
    for menu in (1, 0):
        c.w32(H, before)
        c.w32(G, 100)
        c.w32(0xc1415edc+(0x69*8+slot)*4, menu)
        c.call_gui(0x41464, 0x69, slot)
        c.call_gui(0x81f04, 0)
    c.w32(H, before)
    c.w32(G, 100)
    c.gui(0x7d09c, c.block(0, 0, 0))
    c.run_until(lambda m: 0x36f394 in trace, 500)
    loop = [CONFIG, 0x3e0fac, 0x3d8020]
    assert not c.errors and trace == loop*2 + [0x36e51c, 0x36f390, *loop, 0x36f394], (c.errors, trace)
    return banks


def check_native(v1, image, digest, live_ceq):
    rows = []
    for before, after, stable, mixed in [(100, 1600, 0x30, 0xff0030), (1600, 100, 0xff0020, 0x20)]:
        control = native_paths(v1, isp.gain.V1, before, before)
        previous = native_paths(v1, isp.gain.V1, before, after)
        actual = native_paths(image, digest, before, after)
        for name, ref, old, got in zip(('vivid', 'standard', 'half_press'), control, previous, actual):
            ref = bytearray(ref)
            cleared = []
            if live_ceq:
                for base in isp.CURVES:
                    offset = base-0x30210000
                    if not struct.unpack_from('<H', ref, offset)[0]:
                        ref[offset:offset+72] = bytes(72)
                        cleared.append(hex(base))
            values = [struct.unpack_from('<I', data, WORD-0x30210000)[0] for data in (ref, old, got)]
            assert values == [stable, mixed, stable], (name, before, values)
            diff = [hex(0x30210000+i) for i in range(0, len(ref), 4) if ref[i:i+4] != got[i:i+4]]
            assert not diff, (name, before, diff)
            rows.append(dict(path=name, before=before, after=after, checked_bytes=len(ref), cleared=cleared,
                             stable_v1=hex(stable), changing_v1=hex(mixed), changing_new=hex(values[2])))
    print('[PASS] Native Vivid, Standard, half press through 36f394 in both directions; full 0x2200-byte window')
    return rows


def shutter_cycles(image, digest, fixed, module=None):
    '''Continue past 36f394 on a single boot. Leave the lens, sensor and flash calibration simulated.'''
    import camera
    import cardread
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    assert c.sha == digest
    if module is not None:
        from f3_camera_drill import virtual_module
        sym = json.loads(module.with_name('symbols.json').read_text())
        virtual_module(c, module.read_bytes())
    c.boot()
    c.settings()
    c.card_in()
    c.liveview()
    c.run(900)
    assert c.ready and c.r32(0xc14c21e0) == int(module is not None)
    if module is not None:
        guard = sym['tncs_match' if 'tncs_match' in sym else 'isp13_match']
        assert c.r32(sym['preview_ready']) == 1 and c.call_gui(guard) == 1
    before = cardread.ExFatReader(c.disk).tree()
    # Without a metering table the skipped calibration task leaves a NULL
    # pointer at c1470afc. Build it with the firmware's settings routines.
    del c.hooks[0x36e51c]
    settings, cfg = c.alloc(0x400), c.alloc(0xc0)
    c.call_gui(0x36eee8, settings)
    assert c.call_gui(0x367e78, settings, cfg, 0) == 0
    assert c.call_gui(0x368c54, cfg, 0xc1470010) == 0
    assert c.r32(0xc1470afc) == 0x863080
    trace, rows = [], []

    def step(m):
        pc = m.r[15]
        trace.append(pc)
        if phase == 'shot':
            return
        if pc == CONFIG:
            assert phase == 'half' and m.r[14] == 0x36f394 and m.r[0] == 0
            m.w32(H, h)
        elif phase == 'release' and pc == 0x3d8d9c:
            assert m.r[0] == 4 and m.r[14] == 0x358ce8
            m.w32(H, h)
        elif pc == 0x3d6a00:
            assert m.r[14] == (0x3d6b84 if phase == 'half' else 0x3d8dcc)
        elif pc == 0x3e1700 and m.r[14] == 0x3e0ef0:
            slot = m.r[13] + (0x200 if phase == 'half' else 0x24)
            assert m.r[10] == (slot if fixed else H) and m.r32(m.r[10]) == h
        elif pc == 0x3e0fac:
            assert m.r32(H) == h
            m.w32(H, 1700-h)
        elif pc == 0x3e50c0:
            assert m.r32(m.r[13]+4) == m.r[5]  # parent rebuilt the sixth argument
        elif pc == 0x3d6ad0:
            assert m.r32(H) == 1700-h and m.r32(WORD) == want
            rows.append(dict(stage=phase, gain=h, producer=m.r32(H), shadow=hex(m.r32(WORD))))

    for pc in (0x36e51c, CONFIG, 0x36f394, 0x3572b8, 0x7d5fc, 0x7d69c, 0x3d8d9c,
               0x3d6a00, 0x3e1700, 0x3e0fac, 0x3e50c0, 0x3d6ad0):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = step

    for h, shot in ((100, True), (1600, False), (100, False), (1600, True)):
        want = ({100: 0x30, 1600: 0xff0020} if fixed else {100: 0xff0030, 1600: 0x20})[h]
        phase = 'half'
        trace.clear()
        c.w32(H, h)
        c.w32(G, 100)
        c.gui(0x7d09c, c.block(0, 0, 0))
        c.run(700)
        assert trace.count(0x36e51c) == trace.count(0x36f394) == trace.count(0x3572b8) == 1, trace
        assert trace.count(0x3e0fac) == trace.count(0x3d6ad0) == 1 and c.r32(WORD) == want
        trace.clear()
        if shot:
            phase = 'shot'
            c.gui(0x7d14c, c.block(0, 0, 0, 0))
            c.after(150, lambda m: m.gui(0x7d198, m.block(0, 0, 0, 0)))
            c.run(4800)
            assert trace.count(0x7d69c) == 1 and trace.count(CONFIG) >= 2, trace
        else:
            phase = 'release'
            c.gui(0x7d0fc, c.block(0, 0, 0))
            c.run(800)
            assert CONFIG not in trace and trace.count(0x7d5fc) == 1, trace
            assert trace.count(0x3e0fac) == trace.count(0x3d6ad0) == 1 and c.r32(WORD) == want
        assert not c.errors and not c.r32(0xc1513908) and not c.r32(0xc14098a0), c.errors
    reader = cardread.ExFatReader(c.disk)
    after = reader.tree()
    pictures = [reader.read(after[k]) for k in after.keys()-before.keys() if k.upper().endswith('.JPG')]
    assert len(pictures) == 2 and all(d.startswith(b'\xff\xd8') and d.endswith(b'\xff\xd9') for d in pictures)
    assert not reader.problems and len(rows) == 6
    if module is not None:
        assert c.call_gui(guard) == 1 and not c.errors
    print('[PASS]', digest[:10], 'native half press x4, partial release x2, photo/return x2:', rows)
    return dict(sha256=digest, shots=len(pictures), checks=rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ('upstream', 'out', 'v1'):
        ap.add_argument('--'+key, type=Path, required=True)
    ap.add_argument('--full', action='store_true')
    args = ap.parse_args()
    if not __debug__:
        raise RuntimeError('Assertions required')
    sys.path.insert(0, str(args.upstream.resolve()/'tools'))
    import m1codec as mc
    import test_lut_isp as hw
    image, raw, orig, meta = isp.inputs(mc, args.upstream, args.out, args.full)
    base = args.v1.read_bytes()
    assert isp.build.sha(base) == isp.gain.V1
    old, v1, new = (isp.decode(mc, data) for data in (orig, base, raw))
    isp.check_image(mc, old, new, meta)
    compare_images(v1, new, meta)
    probes = [Probe(hw, segs) for segs in (old, v1, new)]
    sample = meta['symbols']['live_sample']
    report = dict(sha256=meta['sha256'], module=None, model='ARM I/O; synthetic AE changes, no pixels')
    live_ceq = meta.get('live_ceq', False)
    report.update(transitions(*probes, sample, meta))
    report.update(fallbacks(hw, probes[1], probes[2], sample, meta))
    if live_ceq:
        report['ceq'] = check_ceq(probes[1], probes[2], meta)
    if meta.get('live_release'):
        report['partial'] = check_partial(probes[1], probes[2], meta['symbols']['release_sample'])
    if args.full:
        sys.path.insert(0, str(args.upstream.resolve()/'sim'))
        report['native'] = check_native(args.v1, image, meta['sha256'], live_ceq)
        if meta.get('live_release'):
            report['cycles'] = [shutter_cycles(args.v1, isp.gain.V1, False),
                                shutter_cycles(image, meta['sha256'], True)]
    (args.out/'gain_drill.json').write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
