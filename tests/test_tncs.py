"""Exercise TNCS in a decoded, packaged 3.2-cn MAIN. No device I/O.

Run with --upstream DIR --out DIR --spec PDF [--header FILE] [--camera] [--update].
DC1 reads its generated header from --out. Only the legacy linear curve is a DMA fixture.
"""
import argparse
import json
import random
import struct
import sys
from itertools import groupby, pairwise
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import build_tncs as tn

PORTRAIT = 0x27
MODE, WB, GRID = 0xc1469728, 0xc1469720, 0xc14b0424
DNG_A = (14082, -5863, 31, -2470, 12946, 1252, -311, 1207, 6047)
DNG_D = (9476, -3182, -765, -2613, 10958, 1893, -449, 1315, 5268)
HIGH = (840, 33, 880, 2, 960, 34)
LOW = ((200, 1, 128, 2, 32, 0), (320, 2, 160, 2, 32, 0))


def check_header(header, new, meta):
    import cc

    # Compile independently of the PDF and Python gamma parser.
    sym = meta['symbols']
    locations = [(sym['nodes'], 384), (sym['nodes']+384, 192), (tn.DMA, 4096)]
    flags = ['-std=c11']
    if meta['header'] == tn.AUTHOR:
        assert tn.sha(header.read_bytes()) == tn.AUTHOR and meta['gamma_sha256'] == tn.AUTHOR_GAMMA
        flags += ['-DTNCS_AUTHOR=1', '-include', str(header.resolve())]
        locations.extend((sym[key], 4*n) for key, n in
                         [('d65', 36), ('stda', 36), ('mired', 16), ('csat', 25), ('planck', 19)])
    else:
        flags += ['-I', str(header.parent)]
    obj = cc.build([str(Path(__file__).with_name('tncs_tables.c').resolve())], tn.AREA,
                   keep=['tncs_tables'], extra_flags=flags)
    ptrs = struct.unpack_from(f'<{len(locations)}I', obj.data, obj.sym['tncs_tables']-obj.base)
    for ptr, (va, size) in zip(ptrs, locations):
        offset = ptr-obj.base
        assert 0 <= offset <= len(obj.data)-size
        assert obj.data[offset:offset+size] == new[0x43f800][va-0x43f800:va-0x43f800+size]
    print('[PASS] ARM C11 tables match packaged image:', len(ptrs))
    return sum(n for _, n in locations)


def check_dc1(header, spec, curve, old, new, meta):
    # Reference digest obtained independently via first derivatives + Hermite basis.
    assert tn.sha(curve) == '25ac7a066fff43d60ae51509b7a24bd32a0be0864a1bc31312d3a14dff4fe95e'
    assert header.read_bytes() == tn.dc1_header(spec).encode('ascii')
    g = struct.unpack('<2048H', curve)
    factory = struct.unpack_from('<2048H', old[0xc09b0000], 0xc09ef75c-0xc09b0000)
    linear = struct.unpack('<2048H', tn.gamma(None))

    def metrics(values):
        steps = [b-a for a, b in pairwise(values)]
        assert min(steps) >= 0 and max(values) == 8190
        return dict(first_white=values.index(8190), max_run=max(len(list(run)) for _, run in groupby(values)),
                    max_step_change=max(abs(b-a) for a, b in pairwise(steps)),
                    levels_from_1662=len(set(values[1662:])))

    stats = {name: metrics(t) for name, t in [('factory_g0', factory), ('linear_fixture', linear), ('dc1', g)]}
    assert stats['dc1']['first_white'] == 2047 and stats['dc1']['max_run'] <= 5
    assert stats['dc1']['max_step_change'] <= 2 and stats['dc1']['levels_from_1662'] == 93
    assert all(g[i] == v for i, v in tn.ANCHORS.items()) and g[0] == 0
    print('[PASS] DC1: 2048 entries, CEQ and gamma header, 9 anchors and highlight roll-off:', stats)
    return stats


def check_image(mc, orig, raw, old, new, meta, curve):
    assert tn.sha(orig) == meta['base'] in (tn.BASE, tn.F3) and tn.sha(raw) == meta['sha256']
    f3 = meta['base'] == tn.F3
    v61 = bool(meta.get('monitor_nr'))
    if v61:
        assert meta['movie_bytes'] == 28 and meta['awb_bytes'] and meta['ui_code_bytes'] == 212
    hooks = tn.image_hooks(meta)
    assert meta['symbols']['state'] == (tn.F3_STATE if f3 else tn.STATE)
    if f3:
        assert tn.word(new[0x2000], 0x262d4) == 0xeb23d561
        assert tn.sha(new[0x43f800][0x91b860-0x43f800:0x91bb54-0x43f800]) == tn.LOADER
    assert meta['spec'] == tn.SPEC and meta['reference'] == tn.REF
    assert len(raw) == len(orig) == 11704832
    fw = mc.Firmware(raw)
    assert [r.rid for r in fw.records] == ['MAIN', 'ND1', 'IPL', 'PTBL']
    assert raw[mc.HDR+len(fw.rec('MAIN').body):] == orig[mc.HDR+len(fw.rec('MAIN').body):]
    assert raw[mc.HDR:mc.HDR+0x2000] == orig[mc.HDR:mc.HDR+0x2000]
    text = bytearray(old[0x2000])
    assert sorted(a for a, _, _ in meta['edits']) == sorted(hooks)
    for va, before, after in meta['edits']:
        _, word, opcode, name = hooks[va]
        assert tn.word(text, va) == before == word and after >> 24 == opcode
        target = va + 8 + 4*(after & 0xffffff)
        if va in tn.PANO_HOOKS:
            assert tn.PANO_START <= target == meta['symbols'][name] < tn.PANO_START+tn.PANO_SIZE
        elif va in tn.RC_HOOKS:
            assert target == meta['symbols'][name] == tn.RC_START
        elif va in tn.C_LENS_HOOKS:
            assert tn.C_LENS_START <= target == meta['symbols'][name] < tn.UHD_START
        elif va in tn.METER_HOOKS:
            assert target == meta['symbols'][name] == tn.METER_START
        elif va in tn.BURST_HOOKS:
            assert tn.BURST_START <= target == meta['symbols'][name] < tn.BURST_START+meta['burst_bytes']
        elif va in tn.FHD_HOOKS:
            assert tn.FHD_START <= target == meta['symbols'][name] < tn.FHD_START+meta['fhd_bytes']
        elif va in tn.MOVIE_HOOKS:
            assert target == meta['symbols'][name] == tn.MOVIE_START
        elif va in tn.AWB_HOOKS:
            assert tn.AWB_START <= target == meta['symbols'][name] < tn.AWB_START+meta['awb_bytes']
        elif va in tn.UI_HOOKS:
            assert tn.UI_START <= target == meta['symbols'][name] < tn.UI_START+meta['ui_bytes']
        elif va in tn.AF_HOOKS:
            assert tn.AF_START <= target == meta['symbols'][name] < tn.AF_START+meta['af_bytes']
        else:
            assert tn.AREA <= target == meta['symbols'][name] < tn.AREA+meta['code'] <= tn.DMA
        struct.pack_into('<I', text, va-0x2000, after)
    assert text == new[0x2000] and old[0xc09b0000] == new[0xc09b0000]
    ro = bytearray(old[0x43f800])
    start, table = tn.AREA-0x43f800, tn.DMA-0x43f800
    blob = new[0x43f800][start:start+meta['code']]
    assert tn.sha(blob) == meta['code_sha256'] and tn.sha(curve) == meta['gamma_sha256']
    assert table+4096 <= start+meta['size'] <= tn.END-0x43f800
    ro[start:table+4096] = blob.ljust(table-start, b'\0') + curve
    end = table+4096
    if meta.get('af_bytes'):
        assert f3 and end == tn.AF_START-0x43f800 and tn.sha(ro[start:end]) == tn.V57_REGION
        assert 0 < meta['af_bytes'] <= 0x400
        af = new[0x43f800][end:end+meta['af_bytes']]
        assert tn.sha(af) == meta['af_sha256']
        ro[end:end+len(af)] = af
        end += len(af)
        if meta.get('ui_bytes'):
            assert end == tn.UI_START-0x43f800 and tn.sha(af) == tn.V58_AF
            ui = new[0x43f800][end:end+meta['ui_bytes']]
            assert 0 < len(ui) == meta['ui_bytes'] <= 256 and tn.sha(ui) == meta['ui_sha256']
            ro[end:end+len(ui)] = ui
            end += len(ui)
        if meta.get('awb_bytes'):
            assert end == tn.AWB_START-0x43f800 and meta['ui_sha256'] == (tn.V61_UI if v61 else tn.V59_UI)
            if v61:
                assert ui[meta['ui_code_bytes']:] == bytes(28)
            assert meta['awb_spec'] == tn.AWB_SPEC
            wb = new[0x43f800][end:end+meta['awb_bytes']]
            assert 0 < len(wb) == meta['awb_bytes'] <= 4096 and tn.sha(wb) == meta['awb_sha256']
            ro[end:end+len(wb)] = wb
            end += len(wb)
        if meta.get('movie_bytes'):
            assert end == tn.MOVIE_START-0x43f800
            assert meta['awb_sha256'] == (tn.BURST_AWB if meta.get('burst_bytes') else tn.V59_AWB)
            movie = new[0x43f800][end:end+meta['movie_bytes']]
            assert len(movie) == meta['movie_bytes'] == (28 if v61 else 12)
            assert tn.sha(movie) == meta['movie_sha256'] and (not v61 or tn.sha(movie) == tn.V61_NR)
            ro[end:end+len(movie)] = movie
            end += len(movie)
        if meta.get('fhd_bytes'):
            assert v61 and end == tn.FHD_START-0x43f800 and 0 < meta['fhd_bytes'] <= 512
            fhd = new[0x43f800][end:end+meta['fhd_bytes']]
            assert tn.sha(fhd) == meta['fhd_sha256']
            if meta.get('uhd_bytes'):
                assert tn.sha(fhd) == tn.UHD_VIDEO_SHA and meta['symbols']['uhd_profile'] == tn.UHD_START
                assert meta['uhd_kbps'] == {'30': 100000}
            ro[end:end+len(fhd)] = fhd
            end += len(fhd)
        for label, va, length, digest in (('burst', tn.BURST_START, 396, tn.BURST_SHA),
                                           ('meter', tn.METER_START, 96, tn.METER_SHA),
                                           ('c_lens', tn.C_LENS_START, 404, tn.C_LENS_SHA),
                                           ('uhd', tn.UHD_START, 28, tn.UHD_SHA),
                                           ('video_rc', tn.RC_START, tn.RC_SIZE, tn.RC_SHA),
                                           ('panorama', tn.PANO_START, tn.PANO_SIZE, tn.PANO_SHA)):
            if meta.get(label+'_bytes'):
                assert end == va-0x43f800 and meta[label+'_bytes'] == length
                code = new[0x43f800][end:end+length]
                assert tn.sha(code) == meta[label+'_sha256'] == digest
                ro[end:end+length] = code
                end += length
        assert end == start+meta['size']
    else:
        # bulk.fit may append filler after the DMA table, never before it.
        ro[end:start+meta['size']] = new[0x43f800][end:start+meta['size']]
    assert ro == new[0x43f800]


def expected_matrix(t, gain, r, b):
    base = 9*sum(gain > k for k in (200, 400, 800))
    w = 256
    if 64 <= min(r, b) and max(r, b) <= 4095:
        w = t['mired'][max(0, min(10, (256*r//b-112)//32))]
    a = [(w*t['d65'][k] + (256-w)*t['stda'][k]+128)//256 for k in range(base, base+9)]
    for k in (0, 3, 6):
        a[k] = 512-a[k+1]-a[k+2]
    assert -338 <= min(a) <= max(a) <= 974
    return tuple(a)*2


def isp_camera(f, hw, segments, state=tn.STATE):
    c = f.instrument(hw, segments)
    c.inject = None

    def trace(m, pc, size, _):
        if pc == 0x3d751c and c.inject:
            # Stock 426718 and 426784 pack R low, B high. Give the green
            # channels distinct values so an accidental Gr read cannot pass.
            r, b = c.inject
            addr = 0x30210730 + 0x30000*c.u32(hw.CTX+0x148)
            c.put(addr, r | 511 << 16)
            c.put(addr+4, 513 | b << 16)
        if pc == 0x3d6d9c:
            c.trace['sharp'] = struct.unpack('<60i', m.mem_read(c.reg(0), 240))
        if pc == 0x3d7670:
            c.trace['yc'] = struct.unpack('<4i', m.mem_read(c.reg(0)+16, 16))
        if pc in (0x3d704c, 0x3d70d4, 0x3d706c, 0x3d70f4):
            c.trace.setdefault('csup', []).append(pc)
        if pc == 0x3e5fb0:
            c.trace['photo'] = c.u32(state+12)

    for pc in (0x3d751c, 0x3d6d9c, 0x3d7670, 0x3d704c, 0x3d70d4, 0x3d706c, 0x3d70f4, 0x3e5fb0):
        c.m.hook_add(UC_HOOK_CODE, trace, begin=pc, end=pc)
    return c


def check_isp(f, hw, cam, ref, spec, curve, f3=False, movie_nr=False, monitor_nr=False):
    count = 0
    for kind in (0, 1, 3):
        for ch in (0, 1):
            for mode in (2 if f3 else 0, 1, 0x18, 0x26, 0x31, 0xffffffff):
                for flag in (0, 1, 2):
                    state = {0x70: 6400, 0x148: ch, 0x13c: flag}
                    assert f.capture(cam, kind, mode, state) == f.capture(ref, kind, mode, state), (kind, mode, ch, flag)
                    count += 1
            if f3:
                for mode in (0, PORTRAIT, 40, 41, 48):
                    state = {0x70: 400, 0x148: ch, 0x10: 5}
                    assert f.capture(cam, kind, mode, state) == f.capture(ref, kind, mode, state), (kind, mode, ch, 'scene')
                    count += 1
    print('[PASS] unaffected modes: all captured parameters and ordered writes match stock:', count)
    non_portrait = count
    gains = (0, 100, 200, 201, 400, 401, 799, 800, 801, 1280, 1281, 3199, 3200, 6399, 6400, 10636)
    count = 0
    for fast in (True, False):
        if not fast:
            # Exercise the alternative factory dispatch in emulated memory only.
            for c in (ref, cam):
                for va in (0x8786e8+0x3c, 0x8786e8+0x40):
                    assert c.u32(va) == 1
                    c.put(va, 0)
        for kind in (0, 1, 3):
            for ch in (0, 1):
                for i, gain in enumerate(gains):
                    state = {0x70: gain, 0x148: ch, 0x13c: i % 3}
                    cam.inject = ref.inject = (300+41*i, 480)
                    mode = (0, *range(39, 49))[i%11] if f3 else PORTRAIT
                    old, t = [f.capture(c, kind, mode, state) for c in (ref, cam)]
                    for key in ('early_mat', 'early_ceq', 'early_nr', 'result'):
                        assert t[key] == old[key], (kind, gain, key)
                    expected = expected_matrix(spec, gain, *cam.inject)
                    assert t['mat'] == tuple(v & 0xffffffff for v in expected), (kind, gain, t['mat'], expected)
                    assert not t.get('green') and t['ceq'][0x278//4] == 0 and f.columns(t) == spec['planes']
                    assert t['published'] and t['gamma'] == tn.DMA | 0xc0000000
                    assert cam.m.mem_read(t['gamma'], 4096) == curve
                    nr = list(old['nr'])
                    if (movie_nr and kind == 3) or (monitor_nr and kind == 0 and ch == 0):
                        assert t['nr'] == old['nr'], (kind, ch, gain)
                    elif gain <= 200:
                        nr[0] = 0
                    elif gain < 3200:
                        nr[9:11] = [0, 0]
                        if gain <= 400:
                            nr[28:34] = [1088]*4 + [724, 1448]
                    assert t['nr'] == tuple(nr)
                    if kind == 1:
                        assert t['photo'] == 0x80000000 | gain and 'threshold' not in t
                        assert t['sat'] == struct.pack('<25I40x3I', *spec['csat'], 800, 128, 256)
                    else:
                        assert 'photo' not in t
                    sharp, clip = (16, 80) if gain < 800 else (11, 64) if gain < 3200 else (8, 48)
                    assert [t['sharp'][k] for k in (1, 2, 9, 10, 16, 49, 57, 58, 59)] == [sharp, 1, -clip, clip, 1, 80, 15, -20, 2]
                    assert t['yc'] == ((-86, 256, 256, -42) if gain <= 400 else
                                       (-87, 276, 272, -41) if gain <= 800 else (-84, 304, 288, -37))
                    assert t['csup'] == ([0x3d704c, 0x3d70d4] if fast else [0x3d706c, 0x3d70f4])
                    regs, stock = [{a-0x30000*ch: v for a, _, v in h['writes']} for h in (t, old)]
                    for k in range(3):
                        x, y, z = [v & 2047 for v in expected[3*k:3*k+3]]
                        assert regs[0x30210c94+8*k] == x and regs[0x30210c98+8*k] == y | z << 16
                        assert regs[0x30210fd8+4*k] == HIGH[2*k] | HIGH[2*k+1] << 16
                        low = LOW[gain >= 6400]
                        addr = 0x30210fcc+4*k
                        assert regs[addr] == (stock[addr] if gain < 3200 else low[2*k] | low[2*k+1] << 16)
                    for k, col in enumerate(spec['planes']):
                        for j, v in enumerate(col):
                            a = 0x30211d28+64*k+4*j if j < 16 else 0x30211ec8+32*k+4*(j-16)
                            assert regs[a] == v
                    count += 1
    print('[PASS] live/still/movie, 2 banks, ISO tiers, both CSUP routes, matrix, NR, APSUP, YC, CEQ and gamma:', count)
    return non_portrait, count


def awb_model(grid, width, pl, prev=None, *, v59=False):
    """TNCS section 8, with the final three-layer AWB section 4 for V59."""
    def locus(rg):
        i, frac = divmod(rg-352, 32)
        return (pl[i]*(32-frac)+pl[i+1]*frac)//32

    height = len(grid)//width
    if v59 and not (4 <= width <= 16 and 4 <= height <= 16 and width*height == len(grid)):
        return None
    peak = max((g for r, g, b in grid if g < 3600), default=0)
    if peak < 80:
        return None
    valid = total = red = blue = core = 0
    for i, (r, g, b) in enumerate(grid):
        y, x = divmod(i, width)
        col, row = x in (0, width-1), y in (0, height-1)
        if (row and col) or g < max(40, peak//8) or min(r, b) < 15 or max(r, g, b) > 3500:
            continue
        rg, bg = r*1024//g, b*1024//g
        if not (358 <= rg <= 922 and 246 <= bg <= 870):
            continue
        ratio = bg*256//locus(rg)
        floor = min(220, 184+max(0, rg-532)*205//1024)
        if not floor <= ratio <= 287:
            continue
        conf = 16
        if ratio < 220:
            conf = 6+(ratio-floor)*10//max(220-floor, 1)
        if ratio > 268:
            conf = 4+(287-ratio)*12//19
        light = max(1, min(64, g*64//peak)**3//4096)
        grad = abs(g-grid[i+1][1]) if x+1 < width else 0
        grad += abs(g-grid[i+width][1]) if y+1 < height else 0
        weight = conf*light*(5+min(15, grad*16//g))//64
        if row or col:
            weight = max(1, weight//2)
        elif v59:
            weight = max(1, weight)
        valid += 1
        total += weight
        red += weight*rg
        blue += weight*bg
        if 220 <= ratio <= 268:
            core += weight
    if valid < 4 or total < 16:
        return None
    rg = red//total
    bg = blue//total
    lo, hi = (230 if core*8 < total and valid < 12 else 195), 271
    if v59:
        bg = max(locus(rg)*lo//256, min(locus(rg)*hi//256, bg))
    duv = bg*256//locus(rg)
    warm = rg > 558
    if warm:
        rg = 558+(rg-558)*3//4
        lo, hi = 241, 266
    if not v59 or warm:
        bg = locus(rg)*max(lo, min(hi, duv))//256
    value = tuple(max(450, min(2200, 524288//v)) for v in (rg, bg))
    if prev is None:
        return value
    step = 2 if sum(abs(a-b) for a, b in zip(prev, value)) > 96 else 4
    return tuple(((step-1)*a+b+step//2)//step for a, b in zip(prev, value))


def grid_bytes(grid):
    return b''.join(struct.pack('<HH4xH34x', *rgb) for rgb in grid)


def wb_codes(q9, v57):
    return tuple((x+1)//2 for x in q9) if v57 else q9


def check_awb(hw, cam, sym, spec, v57):
    src, dst = hw.CTX+0x800, hw.CTX+0x900
    stock = (439, 512, 509, 481)
    cam.m.mem_write(src, struct.pack('<4I', *stock))
    state = sym['state']
    pair, dest, shot = [state+sym[k] for k in ('PAIR', 'DEST', 'SHOT_PAIR')]
    m = cam.m

    def solve(grid, w=16, h=16, mode=PORTRAIT, wb=0, addr=GRID):
        cam.put(MODE, mode)
        cam.put(WB, wb)
        m.mem_write(GRID+12, struct.pack('<3I', len(grid), w, h))
        m.mem_write(GRID+40, grid_bytes(grid))
        # Stop where the original solver resumes. It needs the full RTOS.
        saved = [addr, src, 0, 0, 4, 5, dst, 7, 8, 9, 10, 11]
        for j, v in enumerate(saved):
            m.reg_write(UC_ARM_REG_R0+j, v)
        m.reg_write(UC_ARM_REG_SP, hw.STACK)
        m.emu_start(0x3ce110, tn.SYMS['stock_stats'], count=500000)
        assert m.reg_read(UC_ARM_REG_PC) == tn.SYMS['stock_stats']
        assert m.reg_read(UC_ARM_REG_LR) == 0x3ce114 and m.reg_read(UC_ARM_REG_SP) == hw.STACK
        assert all(cam.reg(i) == saved[i] for i in (0, 1, *range(4, 12)))

    def output(addr=dst):
        m.mem_write(addr-4, b'!'*24)
        assert cam.call(sym['awb_output'], r0=addr, r1=src, r2=16) == addr
        assert m.mem_read(addr-4, 4) == m.mem_read(addr+16, 4) == b'!!!!'
        return struct.unpack('<4I', m.mem_read(addr, 16))

    neutral = (512, 1024, 467)
    flat = [neutral]*256
    rng = random.Random(269)
    grids = [flat, [(514, 1024, 465)]*256, [(704, 1024, 300)]*256,
             [(512, 1024, 340)]*256, [(512, 1024, 520)]*256,
             [(512, 1024, 340) if 17 <= i < 23 else (0, 0, 0) for i in range(256)],
             [(39, 79, 36)]*256, [(40, 80, 36)]*256, [(400, 3600, 300)]*256,
             [neutral if i in (0, 15, 240, 255, 34, 35, 36) else (0, 0, 0) for i in range(256)],
             [(0, 3500, 0)]+[(220, 440, 160)]*255, [(0, 0, 0)]*256]
    for _ in range(40):
        grid = []
        for i in range(256):
            g = rng.choice((0, 39, 80, 1000, 3500, 3501, 3599, 3600, 65535, rng.randrange(1, 3500)))
            grid.append((g*rng.randrange(330, 970)//1024, g, g*rng.randrange(215, 900)//1024))
        grids.append(grid)
    prev = None
    for i, grid in enumerate(grids):
        solve(grid)
        now = awb_model(grid, 16, spec['planck'], prev)
        if i == 0:
            assert now == (1024, 1122)
        codes = wb_codes(now, v57) if now else None
        expected = (codes[0], *stock[1:3], codes[1]) if now else stock
        result = output()
        assert result == expected, (i, result, expected)
        assert cam.u32(pair) == (now[0] | now[1] << 16 if now else 0)
        assert cam.u32(shot) == (codes[0] | codes[1] << 16 if now else 0)
        assert not cam.u32(state) and not cam.u32(dest) and output() == stock
        prev = now
    first = (512, 512, 509, 561) if v57 else (1024, 512, 509, 1122)
    if v57:
        # Neutral statistics at independent, unmodified Planckian knots.
        # At the factory DNG scale the three channels must agree, even for
        # odd blue codes and after resetting history between illuminants.
        for rg, bg in [(384, 707), (416, 626), (448, 562), (480, 510), (512, 467), (544, 430)]:
            cam.put(pair, 0)
            solve([(rg, 1024, bg)]*256)
            r, gr, gb, b = output()
            assert (gr, gb) == stock[1:3]
            assert max(abs(r*rg-256*1024), abs(b*bg-256*1024)) <= 512, (rg, bg, r, b)
    if state == tn.F3_STATE:
        for mode in (0, *range(39, 49)):
            cam.put(pair, 0)
            solve(flat, mode=mode)
            assert output() == first, mode
        cam.put(0xc14696e0, 5)
        solve(flat, mode=0)
        assert output() == stock and not cam.u32(pair)
        cam.put(0xc14696e0, 0)
    for args in (dict(mode=1 if state == tn.F3_STATE else 0), dict(mode=0x18), dict(wb=1), dict(wb=0x46), dict(w=0),
                 dict(w=17), dict(h=0xffffffff), dict(h=15), dict(addr=GRID+4)):
        solve(flat, **args)
        assert output() == stock and not any(map(cam.u32, (state, dest, pair, shot))), args
    solve(flat)
    assert output(dst+64) == stock and cam.u32(dest) == dst
    cam.put(WB, 2)
    assert output() == stock and not cam.u32(dest)
    cam.put(state, 1)
    snapshot = bytes(m.mem_read(state, tn.STATE_SIZE))
    solve(flat)
    assert output() == stock and m.mem_read(state, tn.STATE_SIZE) == snapshot
    cam.put(state, 0)
    solve(flat)
    assert output() == first
    print('[PASS] AWB: independent reference, warm light, green, IIR, malformed frames, re-entry:', len(grids))
    return len(grids)


def check_wb_matrix(hw, cam, sym, spec, v57):
    result = hw.CTX+0x400
    shot, pair = (sym['state']+sym[k] for k in ('SHOT_PAIR', 'PAIR'))

    def run(kind, ch, gain, wb, expected, preset=0):
        cam.put(hw.CTX+0x44, PORTRAIT)
        cam.put(hw.CTX+0x3c, preset)
        cam.put(hw.CTX+0x70, gain)
        cam.put(hw.CTX+0x148, ch)
        if ch <= 1:
            base = 0x30210730 + ch*0x30000
            cam.put(base, wb[0] | 511 << 16)
            cam.put(base+4, 513 | wb[1] << 16)
        cam.call(sym['matrix'], r0=kind, r1=result, r2=hw.CTX)
        got = struct.unpack('<18i', cam.m.mem_read(result, 72))
        assert got == expected_matrix(spec, gain, *expected), (ch, wb, got)

    other = (300, 700)
    assert cam.u32(shot) and cam.u32(pair) == 1024 | 1122 << 16
    run(0, 0, 200, other, other)
    run(1, 1, 200, other, wb_codes((1024, 1122), v57))
    assert not cam.u32(shot) and cam.u32(pair)
    run(1, 1, 200, other, other)
    cam.put(shot, cam.u32(pair))
    run(1, 1, 200, other, other, preset=1)
    assert not cam.u32(pair) and not cam.u32(shot)
    cases = [(v, 256) for v in (0, 63, 64, 4095, 4096, *range(143, 432, 32), *range(144, 433, 32))]
    cases += [(256, v) for v in (0, 63, 64, 4095, 4096)]
    for gain in (200, 201, 401, 801):
        for i, wb in enumerate(cases):
            run(1, i%2, gain, wb, wb)
    for ch in (2, 256, 0xffffffff):
        run(1, ch, 800, other, (0, 0))
    print('[PASS] WB layout, shot-only consumption, manual reset, Mired boundaries and invalid banks')


def check_controls(hw, cam, state=tn.STATE):
    cam.gammas = []
    for ch in (0, 1):
        cam.put(hw.CTX+0x148, ch)
        for mode in ((1, 0, *range(39, 49)) if state == tn.F3_STATE else (0, PORTRAIT)):
            cam.put(hw.CTX+0x44, mode)
            for sel in (0, 1, -2):
                cam.trace = {}
                cam.put(hw.CTX+0x400, sel & 0xffff)
                before = bytes(cam.m.mem_read(0xc1573f7c, 0x6c))
                cam.call(0x3e6d58, r1=hw.CTX+0x400, r2=hw.CTX)
                if sel == -2:
                    assert not cam.trace and before == cam.m.mem_read(0xc1573f7c, 0x6c)
                else:
                    target = mode != 1 if state == tn.F3_STATE else mode == PORTRAIT
                    want = tn.DMA | 0xc0000000 if target else hw.ORIGINAL_GAMMA[sel]
                    assert cam.trace['published'] and cam.trace['gamma'] == want
                    assert cam.trace['dma_slot'] == 0xc1573f7c+12+48*ch

    dst = hw.CTX+0x600
    m = cam.m
    for gain, value in ((None, 256), (200, 256), (201, 255), (400, 255), (401, 253),
                        (800, 253), (801, 252), (1280, 252), (1281, 251), (6400, 251)):
        cam.put(state+12, 0 if gain is None else gain | 0x80000000)
        for enable in (False, True):
            m.mem_write(dst-4, b'!'*40)
            cam.put(hw.CTX+8, dst)
            m.reg_write(UC_ARM_REG_R0+4, hw.CTX)
            cpsr = m.reg_read(UC_ARM_REG_CPSR) & ~(1 << 30)
            m.reg_write(UC_ARM_REG_CPSR, cpsr | int(enable) << 30)
            m.emu_start(0xb9a04, 0xb9a2c, count=64)
            assert m.reg_read(UC_ARM_REG_PC) == 0xb9a2c
            payload = struct.pack('<2I', value, 1)*4 if enable else b'!'*32
            assert m.mem_read(dst-4, 40) == b'!!!!'+payload+b'!!!!'
    print('[PASS] Gamma selectors and disable, all DNG black levels and original conditional stores')


def dng_tags(data):
    assert data[:4] == b'II*\0'

    def directory(off):
        n, = struct.unpack_from('<H', data, off)
        return {tag: (typ, count, value) for tag, typ, count, value in
                struct.iter_unpack('<HHII', data[off+2:off+2+n*12])}

    def numbers(entry, kind, n):
        typ, count, offset = entry
        assert (typ, count) == (kind, n)
        return struct.unpack_from('<'+str(n*2)+('i' if typ == 10 else 'I'), data, offset)

    main = directory(struct.unpack_from('<I', data, 4)[0])
    assert main[0x14a][:2] == (4, 1)
    sub = directory(main[0x14a][2])
    return (numbers(main[0xc621], 10, 9), numbers(main[0xc622], 10, 9),
            numbers(main[0xc628], 5, 3), numbers(sub[0xc61a], 5, 4))


def camera_drill(image, meta, segments, spec, card, module=None):
    import camera
    import cardread
    c = camera.Camera(file=str(image), card=card, verbose=False)
    assert c.sha == meta['sha256']
    assert all(c.read_bytes(va, len(data)) == data for va, data in segments.items())
    if module:
        from f3_camera_drill import virtual_module
        virtual_module(c, module.read_bytes())
        symbols = json.loads(module.with_name('symbols.json').read_bytes())
    reader = cardread.ExFatReader if card == 'exfat' else cardread.Fat32Reader
    tasks, shots, events = set(), [], {}
    grid = b''
    sync = bool(meta.get('awb_bytes'))
    stats_site = 0x3ce10c if sync else 0x3ce110

    def observe(m):
        pc = m.r[15]
        if pc == stats_site:
            assert m.r[4 if sync else 0] == GRID and [m.r32(GRID+i) for i in (12, 16, 20)] == [256, 16, 16]
            if sync:
                events['snap'] = m.r32(state+108)
                events['elapsed'] = (m.r32(0xc144eee0)-m.r32(state+116)) & 0xffffffff
                assert m.r32(m.r[5]+0x54) == mode and m.r32(m.r[5]+0x130) == wb
            m.write_bytes(GRID+40, grid)
        elif pc == 0x426718 and m.r[14] == 0x3cdb44:
            events['writer'] = tuple(m.r[:4])
        elif pc == 0x3ce15c:
            assert m.r[2] == 16
            events['stock'] = tuple(m.r32(m.r[1]+i) for i in range(0, 16, 4))
        elif pc == 0x3cdb40:
            events['hw'] = tuple(m.r[:4])
        elif pc == 0x3d751c and m.r[0] == 1:
            events['ctx'] = tuple(m.r32(m.r[2]+i) for i in (0x44, 0x3c, 0x70))
        elif pc == 0x41c980 and m.r[14] == 0x3d7530 and m.r[1] == 1:
            events['mat'] = struct.unpack('<18i', m.read_bytes(m.r[0], 72))
        elif pc in sites:
            tasks.add(m.r32(m.r32(camera.CUR)+0x14))
            if sync and pc in producers:
                events.setdefault('producers', []).append(producers[pc])

    f3 = meta['base'] == tn.F3
    state = meta['symbols']['state']
    sites = {meta['symbols'][name] for _, _, _, name in tn.image_hooks(meta).values()}
    producers = {meta['symbols'][k]: k for k in ('wb_capture', 'wb_solve', 'awb_solve')} if sync else {}
    for pc in (*sites, stats_site, 0x3ce15c, 0x3cdb40, 0x426718, 0x3d751c, 0x41c980):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = observe
    c.boot()
    assert c.ready and c.switches and not c.errors
    c.settings()
    c.card_in()
    c.liveview()
    c.run(900)
    if module:
        assert c.r32(0x262f8) == (0xeb000000 | ((symbols['ext_tick_v']-0x26300)>>2))
        assert c.call_gui(symbols['tncs_match']) == 1 and c.r32(symbols['sp_ready']) == 1
    prev = None
    cases = [(PORTRAIT, 0, (512, 1024, 467)), (PORTRAIT, 0, (704, 1024, 300)),
             (PORTRAIT, 1, (512, 1024, 467)), (0, 0, (512, 1024, 467))]
    if f3:
        cases.append((1, 0, (512, 1024, 467)))
    cases = [(*row, None) for row in cases]
    if sync:
        # The RTOS has no sensor model. Supply conflicting statistics and
        # independently chosen live registers BEFORE GUI shutter dispatch.
        cases += [(0, 0, (704, 1024, 300), (410, 620)),
                  (0, 0, (0, 0, 0), (415, 627)),
                  (PORTRAIT, 0, (512, 1024, 467), (404, 641)),
                  (PORTRAIT, 0, (704, 1024, 300), (541, 501)),
                  (PORTRAIT, 1, (704, 1024, 300), (403, 655)),
                  (1, 0, (704, 1024, 300), (410, 620)),
                  (0, 0, (512, 1024, 340), (256, 256))]
    for mode, wb, sample, live in cases:
        target = mode == PORTRAIT or (f3 and mode == 0)
        events.clear()
        grid = grid_bytes([sample]*256)
        before = reader(c.disk).tree()
        c.w32(MODE, mode)
        c.w32(camera.UI+0x18, mode)
        c.w8(camera.CAM+0x24, 2)  # RAW + JPEG
        c.w32(WB, wb)
        c.w8(0xc1401117, wb)
        c.w8(0xc14011ab, int(bool(wb)))
        c.gui(0x7d09c, c.block(0, 0, 0))
        c.run(700)
        if live:
            c.w32(0x30210730, live[0] | 512 << 16)
            c.w32(0x30210734, 512 | live[1] << 16)
        c.gui(0x7d14c, c.block(0, 0, 0, 0))
        c.after(150, lambda m: m.gui(0x7d198, m.block(0, 0, 0, 0)))
        c.run(8200)
        assert not c.errors and not c.r32(0xc1513908) and not c.r32(0xc14098a0), c.errors
        disk = reader(c.disk)
        after = disk.tree()
        assert not disk.problems and all(after[p]['size'] == v['size'] for p, v in before.items()
                                         if not module or p != '/EXT.LOG')
        if module:
            assert disk.read(after['/M1PLUS.BIN']) == module.read_bytes()
        added = after.keys()-before.keys()
        jpg, = [p for p in added if p.endswith('.JPG')]
        dng, = [p for p in added if p.endswith('.DNG')]
        assert jpg[:-4] == dng[:-4]
        photo = disk.read(after[jpg])
        assert photo.startswith(b'\xff\xd8') and photo.endswith(b'\xff\xd9')
        a, d, neutral, black = dng_tags(disk.read(after[dng]))
        assert events['ctx'][:2] == (mode, wb), events
        gain = events['ctx'][2]
        want = events['stock']
        use_live = live and live != (256, 256) and target and not wb
        if sync:
            assert events['producers'] == ['wb_capture', 'wb_solve'], events
            assert events['snap'] == (live[0] << 16 | live[1] if use_live else 0), events
            assert not c.r32(state+108) and not c.r32(state+8) and not c.r32(state)
            assert not use_live or events['elapsed'] <= 3
            # The drill spaces shots more than 8 seconds apart, unlike bursts.
            prev = None
        if target and wb == 0:
            prev = (tuple(2*x for x in live) if use_live else
                    awb_model([sample]*256, 16, spec['planck'], prev, v59=sync))
            codes = wb_codes(prev, meta['base'] == tn.F3 and meta['header'] == tn.AUTHOR)
            want = (codes[0], *want[1:3], codes[1])
            assert events['mat'] == expected_matrix(spec, gain, *codes), events
        else:
            prev = None
            assert not c.r32(state+4)
        assert events['hw'] == events['writer'] == want, (want, events)
        assert neutral == (256, want[0], 512, 512, 256, want[3]), (neutral, want)
        assert a[1::2] == d[1::2] == (10000,)*9
        if target:
            assert a[::2] == DNG_A and d[::2] == DNG_D
            level = (256, 255, 253, 252, 251)[sum(gain > k for k in (200, 400, 800, 1280))]
        else:
            assert a[::2] == (10702, -3867, -44, -4003, 12850, 4350, -384, 962, 8216)
            assert d[::2] == (7158, -1911, -606, -3603, 10669, 2530, -659, 1236, 5530)
            level = 256
        assert black == (level, 1)*4 and not c.r32(state+104)
        shots.append(dict(mode=mode, wb=wb, rgb=sample, gains=want, dng_neutral=neutral, black=level,
                          jpg=after[jpg]['size'], dng=after[dng]['size']))
        if sync:
            shots[-1].update(live_input=live, source='live' if use_live else 'grid' if target and not wb else 'stock',
                             age_seconds=events['elapsed'] if use_live else None, writer=events['writer'])
        print('[PASS]', card, shots[-1], flush=True)
    stacks = c.stacks()
    spare = {hex(t): stacks[t][1]-stacks[t][0] for t in tasks}
    assert spare and min(spare.values()) > 0
    start = tn.AREA-0x43f800
    assert c.read_bytes(tn.AREA, meta['size']) == segments[0x43f800][start:start+meta['size']]
    if module:
        assert c.call_gui(symbols['tncs_match']) == 1 and not c.errors
    return dict(shots=shots, spare=spare, switches=c.switches)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'spec'):
        ap.add_argument('--'+name, type=Path, required=True)
    ap.add_argument('--header', type=Path)
    ap.add_argument('--camera', action='store_true')
    ap.add_argument('--update', action='store_true')
    ap.add_argument('--from-dc1', type=Path, help='Also test updates from the stock-based DC1 image')
    ap.add_argument('--from-v56', type=Path, help='Test upgrade and rollback from the paired V56 f3 image')
    ap.add_argument('--from-v57', type=Path, help='Test upgrade and rollback from the paired V57 f3 image')
    ap.add_argument('--from-v58', type=Path, help='Test upgrade and rollback from the V58 AF image')
    ap.add_argument('--from-v59', type=Path, help='Test upgrade and rollback from the V59 AWB image')
    ap.add_argument('--from-v60', type=Path, help='Test upgrade and rollback from the V60 movie image')
    ap.add_argument('--from-v61', type=Path, help='Test both update routes from and back to the original V61')
    ap.add_argument('--from-fhd', type=Path, help='Test both update routes from and back to V61 FHD60')
    ap.add_argument('--from-burst', type=Path, help='Test both update routes from and back to V61 BurstAWB + fast meter')
    ap.add_argument('--from-uhd', type=Path, help='Test both update routes from and back to V61 CAnyLens 4K100')
    ap.add_argument('--from-rc', type=Path, help='Test both update routes from and back to V61 VideoRC')
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    out, upstream = args.out.resolve(), args.upstream.resolve()
    sys.path[:0] = [str(upstream/p) for p in ('tools', 'sim')]
    import m1codec as mc
    import test_isp_f3 as f
    import test_lut_isp as hw
    meta = json.loads((out/'build/manifest.json').read_bytes())
    dc1 = meta['gamma_source'] == tn.DC1
    header = out/tn.DC1_HEADER if dc1 else args.header
    if dc1 and args.header is not None:
        assert args.header.resolve() == header, 'DC1 uses the header in its own output directory'
    assert meta['header'] == (tn.sha(header.read_bytes()) if header else None)
    image = out/meta['image']
    f3 = meta['base'] == tn.F3
    state = meta['symbols']['state']
    raw, orig = image.read_bytes(), (upstream/('work/32plus_orig/firmware.bin' if f3 else 'official/firmware_3.2-cn.bin')).read_bytes()
    spec, curve = tn.read_spec(args.spec), tn.gamma(header)
    old, new = [f.decode(mc, x) for x in (orig, raw)]
    check_image(mc, orig, raw, old, new, meta, curve)
    print('[PASS] decoded image:', meta['sha256'], meta['gamma_source'])
    report = dict(sha256=meta['sha256'], gamma=meta['gamma_source'], model='Synthetic inputs; no ISP pixels or DMA timing')
    v57 = f3 and meta['header'] == tn.AUTHOR
    if dc1 or v57:
        report['arm_header_bytes_verified'] = check_header(header, new, meta)
    if dc1:
        report['curve_metrics'] = check_dc1(header, spec, curve, old, new, meta)
    c = isp_camera(f, hw, new, state)
    for at in (state-16, state+tn.STATE_SIZE):
        c.m.mem_write(at, b'!'*16)
    check_controls(hw, c, state)
    report['awb'] = check_awb(hw, c, meta['symbols'], spec, v57)
    check_wb_matrix(hw, c, meta['symbols'], spec, v57)
    c.m.mem_write(state, bytes(tn.STATE_SIZE))
    report['unaffected' if f3 else 'non_portrait'], report['isp'] = check_isp(
        f, hw, c, isp_camera(f, hw, old, state), spec, curve, f3, bool(meta.get('movie_bytes')),
        bool(meta.get('monitor_nr')))
    for at in (state-16, state+tn.STATE_SIZE):
        assert c.m.mem_read(at, 16) == b'!'*16
    if args.camera:
        for card in ('fat32', 'exfat'):
            report[card] = camera_drill(image, meta, new, spec, card)
    if args.update:
        import boot_check as boot
        from f3_update_drill import full_drill, refs
        ok, result = boot.check(raw, official=orig, verbose=False)
        assert ok and len(result.warn) == 1 and result.warn[0].startswith('a second try in the same session'), result.bad
        report['warnings'] = result.warn
        report['update'] = []
        def log(msg):
            print(msg, flush=True)
            report['update'].append(msg)
        full_drill(boot, mc, orig, raw, refs(mc, old), refs(mc, new), log, '3.2-f3' if f3 else 'stock 3.2-cn')
        if args.from_v56:
            prior = args.from_v56.read_bytes()
            assert v57 and tn.sha(prior) == tn.V56_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V56 f3 DC1')
        if args.from_v57:
            import tncs_adapter
            prior = args.from_v57.read_bytes()
            assert v57 and meta['af_bytes'] and tn.sha(prior) == tncs_adapter.IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V57 f3 TNCS')
        if args.from_v58:
            prior = args.from_v58.read_bytes()
            assert v57 and meta['ui_bytes'] and tn.sha(prior) == tn.V58_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V58 f3 TNCS AF')
        if args.from_v59:
            import tncs_adapter
            prior = args.from_v59.read_bytes()
            assert v57 and meta['movie_bytes'] and tn.sha(prior) == tncs_adapter.V59_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V59 f3 TNCS AWB')
        if args.from_v60:
            prior = args.from_v60.read_bytes()
            assert v57 and meta['monitor_nr'] and tn.sha(prior) == tn.V60_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V60 f3 TNCS movie')
        if args.from_v61:
            prior = args.from_v61.read_bytes()
            assert v57 and meta['fhd_bytes'] and tn.sha(prior) == tn.V61_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V61 f3 TNCS')
        if args.from_fhd:
            prior = args.from_fhd.read_bytes()
            assert v57 and meta['burst_bytes'] and tn.sha(prior) == tn.FHD_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V61 f3 FHD60')
        if args.from_burst:
            prior = args.from_burst.read_bytes()
            assert v57 and meta['c_lens_bytes'] and tn.sha(prior) == tn.BURST_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V61 f3 BurstFast')
        if args.from_uhd:
            prior = args.from_uhd.read_bytes()
            assert v57 and meta['video_rc_bytes'] and tn.sha(prior) == tn.UHD_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V61 f3 CAnyLens 4K100')
        if args.from_rc:
            prior = args.from_rc.read_bytes()
            assert v57 and meta['panorama_bytes'] and tn.sha(prior) == tn.RC_IMAGE
            full_drill(boot, mc, prior, raw, refs(mc, f.decode(mc, prior)), refs(mc, new), log, 'V61 f3 VideoRC')
        if args.from_dc1:
            dc = args.from_dc1.read_bytes()
            assert f3 and tn.sha(dc) == 'fd457a009d392de8b0f243a9e7bc8e0362428042d582a652a59cd9078cd71fcd'
            full_drill(boot, mc, dc, raw, refs(mc, f.decode(mc, dc)), refs(mc, new), log, '3.2-cn DC1')
    (out/'regression.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print('OFFLINE ONLY:', out/'regression.json')


if __name__ == '__main__':
    main()
