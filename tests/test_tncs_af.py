"""Offline 3.2-f3 AF tests. Run with upstream tools, tests and sim on PYTHONPATH."""
import argparse
from collections import Counter
import gc
from itertools import product
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

import test_isp_gain as gain
import test_isp_half as half
import test_lut_isp as hw
import build_tncs as tn
import m1codec as mc
import tncs_adapter

AF_GAIN = half.CTX + 0x170
FOCUS = 0xc1401116
AF_SETUP = 0x3d8d9c
NR = 0x30210020
WORDS = tuple(range(gain.WORD, gain.WORD+12, 4))
V57_MODULE = '01fe4fd9985d647695faed1579c284234de3d3ace83c06ee16e72a940008e53b'


class AF:
    """Start at the native S1 dispatch, including the gain swap and restore."""
    def __init__(self, segments):
        c = self.c = gain.isp.instrument(hw, segments)

        def access(m, kind, addr, size, val, _):
            pc = m.reg_read(UC_ARM_REG_PC)
            assert size == 4
            self.live.append((pc, val if kind == UC_MEM_WRITE else None))

        def step(m, pc, size, _):
            self.visits[pc] += 1
            key = pc, self.visits[pc]
            if key in self.changes:
                c.put(gain.H, self.changes.pop(key))
            if pc == gain.CONFIG:
                self.passes.append((c.reg(0), c.u32(c.reg(1)+0x148)))

        c.m.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=gain.H, end=gain.H+3)
        for pc in {gain.CONFIG, *gain.READS, 0x3d6cc0, 0x3d8020}:
            c.m.hook_add(UC_HOOK_CODE, step, begin=pc, end=pc)

    def run(self, value, *, op=1, live=750, still=100, changes=(), mode=0, scene=2,
            movie=0, focus=0, fill=0, initial=(0, 0, 0)):
        c = self.c
        self.live, self.visits, self.passes = [], Counter(), []
        self.changes = {(pc, n): x for pc, n, x in changes}
        c.m.mem_write(hw.STACK-0x10000, bytes([fill])*0x10000)
        for addr, val in ((gain.MOVIE, movie), (FOCUS, focus)):
            c.m.mem_write(addr, bytes([val]))
        for addr, val in ((half.CTX+0x4c, scene), (half.CTX+0x94, mode),
                          (half.CTX+0x64, focus), (gain.G, still), (gain.H, live),
                          (AF_GAIN, value), (NR, 0x111151), *zip(WORDS, initial)):
            c.put(addr, val)
        c.trace, c.io, c.gammas, c.pages = {}, [], [], {}
        try:
            result = c.call(AF_SETUP, r0=op)
            assert not self.changes and c.u32(gain.G) == still and c.u32(AF_GAIN) == value
            assert self.passes == {1: [(0x15, 0)], 3: [(0x16, 0)]}.get(op, [])
            self.final = c.u32(gain.H)
            self.words = [v for a, _, v in c.io if a == gain.WORD]
            self.nr = [v for a, _, v in c.io if a == NR]
            return result, c.io, c.gammas
        finally:
            for page, data in c.pages.items():
                c.m.mem_write(page, data)
            c.pages = None


def compare(prior, new, meta):
    # Only AF and explicitly declared later MAIN additions may differ from V57.
    assert meta['base'] == tn.F3 and meta['header'] == tn.AUTHOR
    assert set(prior) == set(new)
    hooks = {a: entry for a, entry in tn.image_hooks(meta).items() if a not in tn.V57_HOOKS}
    for base, data in prior.items():
        want = bytearray(data)
        if base == 0x2000:
            for va, (_, old, op, name) in hooks.items():
                assert tn.word(data, va) == old
                dest = meta['symbols'][name]
                label, start = next((key, base_va) for key, base_va, group in (
                    ('af', tn.AF_START, tn.AF_HOOKS), ('ui', tn.UI_START, tn.UI_HOOKS),
                    ('awb', tn.AWB_START, tn.AWB_HOOKS), ('movie', tn.MOVIE_START, tn.MOVIE_HOOKS),
                    ('fhd', tn.FHD_START, tn.FHD_HOOKS), ('burst', tn.BURST_START, tn.BURST_HOOKS),
                    ('meter', tn.METER_START, tn.METER_HOOKS),
                    ('c_lens', tn.C_LENS_START, tn.C_LENS_HOOKS),
                    ('video_rc', tn.RC_START, tn.RC_HOOKS),
                    ('panorama', tn.PANO_START, tn.PANO_HOOKS)) if va in group)
                size = meta[label+'_bytes']
                assert start <= dest < start+size and not dest % 4
                struct.pack_into('<I', want, va-base, op << 24 | ((dest-va-8) >> 2))
        elif base == 0x43f800:
            start = tn.AF_START-base
            assert tn.sha(data[tn.AREA-base:start]) == tn.V57_REGION
            af = new[base][start:start+meta['af_bytes']]
            assert 0 < len(af) == meta['af_bytes'] <= 1024 and tn.sha(af) == meta['af_sha256']
            want[start:start+len(af)] = af
            if meta.get('ui_bytes'):
                assert tn.sha(af) == tn.V58_AF
                for label, va, limit in (('ui', tn.UI_START, 256), ('awb', tn.AWB_START, 4096),
                                         ('movie', tn.MOVIE_START, 28 if meta.get('monitor_nr') else 12),
                                         ('fhd', tn.FHD_START, 512), ('burst', tn.BURST_START, 396),
                                         ('meter', tn.METER_START, 96), ('c_lens', tn.C_LENS_START, 404),
                                         ('uhd', tn.UHD_START, 28), ('video_rc', tn.RC_START, tn.RC_SIZE),
                                         ('panorama', tn.PANO_START, tn.PANO_SIZE)):
                    n = meta.get(label+'_bytes', 0)
                    if n:
                        start = va-base
                        payload = new[base][start:start+n]
                        assert len(payload) == n <= limit
                        if label == 'movie':
                            assert n == limit
                        assert tn.sha(payload) == meta[label+'_sha256']
                        want[start:start+n] = payload
        assert want == new[base], hex(base)
    print('[PASS] V57 MAIN delta:', len(hooks), 'branches and', meta['af_bytes'], 'AF bytes')


def arm(stock, old, new, sym, monitor_nr=False):
    f3, prev, cur = map(AF, (stock, old, new))
    stable = changes = multiple = 0
    readings = ((0x3e1700, 1), (0x3e1714, 1), (0x3e0fac, 1), (0x3e1714, 2), (0x3d8020, 1))
    examples = {}
    for start, end, mixed in ((100, 1600, 0xff0030), (1600, 100, 0x20)):
        for label, probe in (('f3', f3), ('V57', prev)):
            valid = [gain.word(probe.run(h)) for h in (start, end)]
            assert gain.word(probe.run(start, changes=[(0x3e0fac, 1, end)])) == mixed not in valid
            probe.run(start, live=900, changes=[(0x3d8020, 1, 1234)])
            assert probe.final == 900
            examples[f'{label}:{start}->{end}'] = dict(mixed=hex(mixed), expected=hex(valid[0]),
                                                       submitted=1234, overwritten=probe.final)
    for op in (1, 3):
        expected_reads = [(0x3d8ba8, None)] + ([(sym['af_sample'], None)] if op == 3 else [])
        for i, start in enumerate((100, 1600, 200, 201, 400, 401, 800, 801, 3199, 3200, 10636)):
            end = 1600 if start <= 400 else 100
            arg = start if op == 1 else 750
            setup = dict(op=op, live=750 if op == 1 else start, still=start, scene=1+i%4,
                         mode=0 if not i else 0x26+i, fill=(0, 0x55, 0xff)[i%3],
                         initial=(0xa55aa55a, 0xffffffff, 0x98765432))
            ret, stores, gammas = f3.run(arg, **setup)
            want = ret, gain.isp.expected_words(stores), gammas
            assert cur.run(arg, **setup) == want and cur.live == expected_reads, (op, start)
            assert cur.final == setup['live'] and len(stores) == len(want[1])+3
            if start == 100:
                prev.run(arg, **setup)
                assert cur.nr[-1] == f3.nr[-1] == prev.nr[-1] ^ 0x40
            stable += 1
            for pc, n in readings:
                got = cur.run(arg, changes=[(pc, n, end)], **setup)
                assert got == want and cur.final == end and cur.live == expected_reads, (op, start, pc, n)
                changes += 1
            updates = [(0x3e1700, 1, end), (0x3e0fac, 1, 800), (0x3d8020, 1, 1234)]
            assert cur.run(arg, changes=updates, **setup) == want and cur.final == 1234
            multiple += 1
    # Change live gain while AF, monitor and still gains are all different.
    combinations = 0
    for scene, mode, op, still in product(half.PROGRAM.values(), (0, *range(0x27, 0x31)),
                                          (1, 3), (100, 800, 6400)):
        setup = dict(scene=scene, mode=mode, op=op, live=200, still=still,
                     initial=(0xffffffff, 0xa5a5a5a5, 0x1234))
        ret, stores, gammas = f3.run(1600, **setup)
        got = cur.run(1600, changes=[(0x3e0fac, 1, 1234)], **setup)
        assert got == (ret, gain.isp.expected_words(stores), gammas) and cur.final == 1234, setup
        combinations += 1
    bypass = [dict(op=k) for k in (0, 2, 4)]
    for op in (1, 3):
        bypass.extend(dict(op=op, **kw) for kw in (dict(movie=1), dict(scene=0), dict(scene=5),
                      dict(mode=1), dict(mode=0x26), dict(mode=0x31), dict(focus=2)))
    for kw in bypass:
        assert cur.run(1600, **kw) == prev.run(1600, **kw) and cur.live == prev.live, kw
    direct = [dict(kind=k, channel=b) for k in (0, 1, 3, 0x15, 0x16, 0x17) for b in (0, 1)]
    direct.extend([dict(pc=0x3d8114), dict(movie=1), dict(scene=5)])
    a, b = (gain.Probe(hw, segments) for segments in (old, new))
    if 'movie_nr' in sym:
        native = gain.Probe(hw, old)
        native.cam.put(0x3d6cbc, tn.word(stock[0x2000], 0x3d6cbc))
    for kw in direct:
        monitor = (monitor_nr and kw.get('pc', gain.CONFIG) == gain.CONFIG and
                   kw.get('kind', 0) == 0 and kw.get('channel', 0) == 0)
        ref = native if monitor or ('movie_nr' in sym and kw.get('kind') == 3) else a
        assert ref.run(750, **kw) == b.run(750, **kw) and ref.reads == b.reads, kw
    print('[PASS] AF stock traces:', stable, 'single changes:', changes, 'multiple:', multiple,
          'bypass/direct checks:', len(bypass), len(direct))
    return dict(baselines=examples, stable=stable, single=changes, multiple=multiple, combinations=combinations,
                bypass=len(bypass), direct=len(direct), new_global_stores=0)


def prepare_focus(c, mode, lens):
    """Initialize the photo page, settings and simulated lens before sending S1."""
    c.skip(0xf479c, 'settings flash', ret=1)
    c.skip(0x2866c, 'UI acknowledgement', ret=0)
    c.call_gui(0x15960c)
    c.call_gui(0x15d950)
    c.w32(half.PAGE, half.PHOTO)
    c.w32(0xc09c306c, 1)
    c.w32(0xc09c3038, 1)
    c.w8(0xc09b7eeb, int(lens))
    c.w8(0xc151477d, int(lens))
    c.w32(0xc15147b0, int(lens))
    c.call_gui(0x15b748)
    c.w32(0xc14ac70c, 3 if lens else 0)
    c.call_gui(0x13b168, 1)
    c.call_gui(0x15e980 if mode == 2 else 0x15e9b8)
    if mode == 2 and c.r32(0xc09b972c) == 0xffffffff:
        c.w32(0xc09b972c, c.call_gui(0x15728c, 10))
    c.call_gui(0x15db34, 11 if mode == 2 else 9, 1 if mode == 2 else mode, 0)
    c.run(650)
    assert c.call_gui(0x15728c, 9) == mode and c.call_gui(0x3bfc9c) == (3 if lens else 0)
    assert c.r8(FOCUS) == (2 if mode == 2 else 0)
    if mode != 2:
        assert c.r8(0xc140117c) == 1-mode


def focus_camera(image, digest, sym, mode, lens, module, fixed):
    """Real settings, S1, AF, S1-up and monitor tasks; lens readiness and IRQs are synthetic."""
    import camera
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    assert c.sha == digest
    if module:
        half.virtual_module(c, module.read_bytes())
        mod = json.loads(module.with_name('symbols.json').read_bytes())
    half.start_monitor(c, mode)
    assert c.r32(0xc14c21e0) == int(bool(module))
    if module:
        assert c.call_gui(mod['tncs_match']) == 1 and c.r32(mod['sp_ready']) == 1
        assert c.r32(0x262f8) == 0xeb000000 | ((mod['ext_tick_v']-0x26300) >> 2)
    prepare_focus(c, mode, lens)

    events, rows, writes = [], [], []
    observe = c.log_w
    c.watch = dict(only=[(0x30200000, 0x30200200), (gain.H, gain.H+4), (gain.WORD, gain.WORD+12),
                         (NR, NR+0xa68)])

    def watch(a, n, v, pc):
        observe(a, n, v, pc)
        if a in (*WORDS, gain.H):
            writes.append((a, pc, v))
        if 0x41cd7c <= pc <= 0x41ce54 and NR+0xa18 <= a <= NR+0xa64:
            row['nr_words'].append([hex(a), hex(v)])
        if pc == 0x41ce78 and a == NR:
            row['nr_write'] = hex(v)

    def step(m):
        pc = m.r[15]
        events.append((pc, m.r[0]))
        if pc == 0x36e51c:
            row['before'] = hex(m.r32(NR))
        elif pc == 0x37fc2c:
            # With no hardware lens, subsequent scans never receive a length
            # and retain 0xffff. Supply a short scan in the fixture only.
            if rows and m.r[10] == 0 and m.r16(m.r[4]+2) == 0xffff:
                row['simulated_scan_length'] = 3
                m.w16(m.r[4]+2, 3)
        elif pc == 0x3e0fac and (AF_SETUP, 1) in events and 'focus' not in row:
            if inject:
                m.w32(gain.H, 1600)
        elif pc == gain.CONFIG and m.r[0] == 0x15:
            row.update(still=m.r32(m.r[1]+0x70), af_gain=m.r32(AF_GAIN))
        elif pc == 0x41cd0c:
            row['nr_enabled'] = m.r32(m.r[0])
            row['nr_words'] = []
        elif pc == 0x41ce6c:
            # The status word also belongs to other ISP blocks. Compare the
            # actual locked read/modify/write, not different phases of a frame.
            assert m.r[5] == NR
            row['nr_read'] = hex(m.r[0])
        elif pc == 0x384344:
            row.update(focus=hex(m.r32(NR)), shadow=hex(m.r32(gain.WORD)), producer=m.r32(gain.H))
            row['stores'] = [hex(v) for a, _, v in writes if a == gain.WORD]
            row['swaps'] = [hex(pc) for a, pc, _ in writes if a == gain.H and pc in (0x3554cc, 0x31e490)]
        elif pc == 0x36e344:
            row['end_scan'] = hex(m.r32(NR))

    c.log_w = watch
    c.code_hooks[0x359040] = lambda m: m.w32(m.r[4]+0x18, half.PROGRAM['P'])
    for pc in (0x36e51c, 0x371308, AF_SETUP, gain.CONFIG, 0x3e0fac, 0x37fc2c, sym['af_sample'],
               sym['live_publish'], 0x41cd0c, 0x41ce6c, 0x384344, 0x36e344, 0x36e5cc, 0x7d5fc):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = step
    active = mode != 2 and lens
    for inject in ((False, True, False) if active else (False,)):
        c.run(110)
        row = dict(inject=inject)
        events.clear()
        writes.clear()
        forced = c.forced.copy()
        half.press(c, 'P', 3125)
        c.run(650)
        pcs = [pc for pc, _ in events]
        assert all(pcs.count(a) == 1 for a in (0x36e51c, 0x36e344, 0x36e5cc)), (mode, events)
        assert [op for pc, op in events if pc == AF_SETUP] == ([0, 1, 2] if active else [0, 2]), events
        assert events.count((gain.CONFIG, 0x15)) == int(active)
        assert pcs.count(sym['af_sample']) == int(active and fixed)
        if active:
            assert pcs.count(0x371308) == pcs.count(0x41cd0c) == pcs.count(0x3e0fac) == 1
            assert pcs.count(sym['live_publish']) == int(fixed)
            assert row['swaps'] == ([] if fixed else ['0x3554cc', '0x31e490']), row
            assert len(row['stores']) == (1 if fixed else 2), row
            assert row['producer'] == (1600 if fixed and inject else 100), row
            assert row['shadow'] == ('0xff0030' if inject and not fixed else '0x30'), row
        row['hold'] = hex(c.r32(NR))
        if active:
            assert pcs.count(0x384344) == 1
            disabled = digest == tncs_adapter.IMAGE and row['still'] <= 200
            assert row['nr_enabled'] == int(not disabled), row
            assert len(row['nr_words']) == 17, row
            assert int(row['nr_write'], 16) == (int(row['nr_read'], 16) & ~0x40) | (row['nr_enabled'] << 6), row
            assert (int(row['focus'], 16) >> 6) & 1 == row['nr_enabled'], row
        else:
            assert 'focus' not in row and row['end_scan'] == row['before'], row
        half.finish(c, False)
        c.run(680)
        row['release'] = hex(c.r32(NR))
        assert sum(pc == 0x7d5fc for pc, _ in events) == 1
        assert c.ready and c.lv_on and not c.errors and c.forced == forced, (c.errors, c.forced-forced)
        assert not any(c.r32(a) for a in half.BUSY)
        rows.append(row)
    if module:
        assert c.call_gui(mod['tncs_match']) == 1
    label = ('AF-S', 'AF-C', 'MF')[mode]
    print('[PASS]', digest[:10], label, 'lens ready:', lens, 'module:', bool(module), 'cycles:', len(rows))
    return dict(firmware=digest, focus=label, lens_ready=lens, module=bool(module), cycles=rows)


def rtos(args, image, meta):
    module = args.module
    assert module and tn.sha(module.read_bytes()) == V57_MODULE
    report = dict(model='RTOS simulation, synthetic lens state, metering and IRQs; no sensor or display pixels',
                  firmware=meta['sha256'], module=V57_MODULE, focus=[])
    for fw, digest, fixed, mods in [(args.upstream/'work/32plus_orig/firmware.bin', tn.F3, False, [None]),
                                    (args.prior, tncs_adapter.IMAGE, False, [None, module]),
                                    (image, meta['sha256'], True, [None, module])]:
        for mod in mods:
            cases = [(0, True), (1, True), (2, True)]
            if mod:
                cases += [(0, False), (1, False)]
            for mode, lens in cases:
                report['focus'].append(focus_camera(fw, digest, meta['symbols'], mode, lens, mod, fixed))
                gc.collect()
    for case in report['focus']:
        if case['firmware'] == meta['sha256'] and case['lens_ready']:
            ref = next(x for x in report['focus'] if x['firmware'] == tn.F3 and x['focus'] == case['focus'])
            for base, cur in zip(ref['cycles'], case['cycles'], strict=True):
                for key in ('nr_words', 'nr_enabled', 'af_gain', 'simulated_scan_length', 'hold', 'release'):
                    assert base.get(key) == cur.get(key), (key, base, cur)
    report['shutter'] = [gain.shutter_cycles(image, meta['sha256'], True, mod) for mod in (None, module)]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('out', 'upstream', 'prior'):
        parser.add_argument('--'+arg, type=Path, required=True)
    parser.add_argument('--rtos', action='store_true')
    parser.add_argument('--module', type=Path, help='Unmodified V57 binary, for RTOS tests only')
    args = parser.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    out = args.out.resolve()
    meta = json.loads((out/'build/manifest.json').read_bytes())
    image = out/meta['image']
    base = (args.upstream/'work/32plus_orig/firmware.bin').read_bytes()
    prior, raw = args.prior.read_bytes(), image.read_bytes()
    assert tn.sha(base) == tn.F3 and tn.sha(prior) == tncs_adapter.IMAGE
    assert tn.sha(raw) == meta['sha256'] and len(raw) == len(prior)
    if args.rtos:
        report = rtos(args, image, meta)
        (out/'af_rtos.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
        return
    stock, old, new = (gain.isp.decode(mc, buf) for buf in (base, prior, raw))
    compare(old, new, meta)
    report = dict(model='Offline ARM. Synthetic gains; no ISP pixels or DMA timing.', firmware=meta['sha256'],
                  prior=tncs_adapter.IMAGE, region=tn.V57_REGION,
                  arm=arm(stock, old, new, meta['symbols'], bool(meta.get('monitor_nr'))))
    (out/'af_arm.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
