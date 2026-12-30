"""Exercise the packaged MAIN, never the compiler's uncompressed output.

Run with --upstream <yim1-m1-repro> --out <build_isp_f3 output> --spec <md>
         --v37-dir <lut_hud_v37> [--boot] [--full]. Nothing connects to the camera.
"""
import argparse
import contextlib
import io
import json
import struct
import sys
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
import build_isp_f3 as build
import build_isp_gain as gain
import pack_isp_f3 as pack


def inputs(mc, upstream, out, full):
    image = out/(pack.IMAGE if full else build.SIM_IMAGE)
    raw = image.read_bytes()
    orig = (upstream/'work/32plus_orig/firmware.bin').read_bytes()
    manifest = json.loads((out/'build/manifest.json').read_text(encoding='utf8'))
    assert build.sha(raw) == manifest['sha256'] and build.sha(orig) == build.F3
    if full:
        assert pack.verify(mc, raw, orig) == manifest['records']
    else:
        assert [r.rid for r in mc.Firmware(raw).records] == ['MAIN']
    return image, raw, orig, manifest


def decode(mc, raw):
    fw = mc.Firmware(raw)
    assert all(a == b for _, a, b in fw.check())
    return {s['va']: bytes(mc.decode(mc.parse(fw.stream(k))[0])) for k, s in mc.STREAMS.items()}


def check_image(mc, old, new, manifest):
    # Compare all decoded data, not just the branch targets. In particular the
    # f3 startup loader, shared threshold literal and v149 preconditions stay put.
    assert manifest['base'] == build.F3 and manifest['spec'] == build.SPEC
    assert manifest['start'] == build.AREA and manifest['gamma'] == build.DMA
    assert 0 < manifest['code'] <= build.DMA-build.AREA
    hooks = build.HOOKS
    if 'gain_base' in manifest:
        assert manifest['gain_base'] == gain.V1 and manifest['gain_start'] == gain.START
        assert manifest['gain_bytes'] > 0 and gain.START+manifest['gain_bytes'] == build.AREA+manifest['code']
        hooks = {**hooks, **gain.hooks_for(manifest)}
    for seg in mc.STREAMS.values():
        start = seg['va']
        expect = bytearray(old[start])
        if start == 0x2000:
            assert sorted(hooks) == sorted(a for a, _, _ in manifest['edits'])
            for a, before, after in manifest['edits']:
                original, opcode, symbol = hooks[a]
                assert struct.unpack_from('<I', expect, a-start)[0] == before == original
                assert after >> 24 == opcode
                dest = a+8+4*(after & 0xffffff)
                assert build.AREA <= dest == manifest['symbols'][symbol] < build.AREA+manifest['code']
                assert (dest >= gain.START) == (a not in build.HOOKS)
                struct.pack_into('<I', expect, a-start, after)
        elif start == 0x43f800:
            first = manifest['start'] - start
            end = first + manifest['size']
            assert build.DMA+10*4096 <= end+start <= build.END
            expect[first:end] = new[start][first:end]
        assert expect == new[start], hex(start)


def check_module(segments, image, base):
    # The installer compares variable-length runs of original words too.
    # A collision here could disable the module before the ISP is called.
    p = 0x1610b8c - base
    for _ in range(26):
        address, count = struct.unpack_from('<2I', image, p)
        assert address and 0 < count < 256
        p += 8
        start = 0x2000 if address < 0x43f800 else 0x43f800
        offset = (address & ~1) - start
        assert segments[start][offset:offset+4*count] == image[p:p+4*count], hex(address)
        p += 8*count
    assert struct.unpack_from('<I', image, p)[0] == 0
    print('[PASS] V37 installer: all 26 original word ranges still match')


def instrument(hw, segments, module=None):
    cam = hw.Camera(segments, module)
    # This Unicorn harness has independent address spaces for the aliases.
    ro = segments[0x43f800]
    cam.m.mem_write(0xc0900000, ro[0x900000-0x43f800:])
    cam.wb = None
    cam.trace = {}

    def watch(m, pc, size, _):
        r, t = cam.reg, cam.trace
        if pc == 0x3d751c:
            ch = cam.u32(hw.CTX+0x148)
            wb = 0x30210730 + ch*0x30000
            if cam.wb:
                for j, val in enumerate(cam.wb):
                    cam.put(wb+4*j, val << 16 | 0x5aa5)
            t['wb'] = (cam.u32(wb) >> 16, cam.u32(wb+4) >> 16)
        elif pc == 0x3e5f20:
            t['threshold'] = r(2)
        elif pc == 0x3e5fb0:
            t['sat'] = bytes(m.mem_read(r(4), 0x98))
        elif pc == 0x3e6f54:
            t['green'] = True
        elif pc == 0x22f7a0:
            t['gamma'] = cam.u32(r(0)+0x20)
            t['dma_slot'] = 0xc1573f7c + (60 if cam.u32(r(0)) else 12)
        elif pc == 0x3e6dac:
            if 'gamma' in t:
                assert cam.u32(t['dma_slot']) == t['gamma'] >> 2
                t['published'] = True
        else:
            key, n = {0x41c980: ('mat', 18), 0x41cd0c: ('nr', 36), 0x41daac: ('ceq', 0x300//4)}[pc]
            t.setdefault(key, []).append((m.reg_read(UC_ARM_REG_LR), struct.unpack(f'<{n}I', m.mem_read(r(0), 4*n))))

    for pc in (0x3d751c, 0x3e5f20, 0x3e5fb0, 0x3e6f54, 0x22f7a0, 0x3e6dac, 0x41c980, 0x41cd0c, 0x41daac):
        cam.m.hook_add(UC_HOOK_CODE, watch, begin=pc, end=pc)
    return cam


def capture(cam, kind, mode, state, wb=None):
    cam.trace, cam.wb = {}, wb
    writes, _, result = cam.setup(kind, mode, state)
    t = cam.trace
    assert t['published']
    for k, addr in [('mat', 0x3d7530), ('nr', 0x3d6ccc), ('ceq', 0x3d792c)]:
        assert len(t[k]) == 2 and t[k][-1][0] == addr, (kind, mode, k, t[k])
        t['early_'+k], t[k] = t[k][0][1], t[k][-1][1]
    t['result'], t['writes'] = result, writes
    return t


def matrix(spec, gain, r, b):
    d, a, alpha = spec[:3]
    band = 0 if gain <= 200 else 1 if gain <= 400 else 2 if gain <= 800 else 3
    w = 256
    if 64 <= min(r, b) and max(r, b) <= 4095:
        w = alpha[min(10, max(0, ((r*256//b)-112) >> 5))]
    return tuple((d[k]*w + a[k]*(256-w) + 128) >> 8 for k in range(9*band, 9*band+9))


def columns(trace):
    c = trace['ceq']
    return [list(c[7+16*k:23+16*k] + c[110+8*k:118+8*k]) for k in range(6)]


CURVES = (0x30211f88, 0x3021216c)
HUES = [tuple(range(a, a+64, 4))+tuple(range(b, b+32, 4))
        for a, b in ((0x30211da8, 0x30211f08), (0x30211e68, 0x30211f68))]


LIVE_WORDS = (0x30210b1c, 0x30210b20, 0x30210b24)


def expected_words(original):
    '''Only the last low/high pair is fused. Keep the separate cold initialization.'''
    pos = max(i for i, (a, _, _) in enumerate(original) if a == 0x30210b54)
    assert original[pos] == (0x30210b54, 4, 0)
    lo, hi = original[pos+1:pos+4], original[pos+4:pos+7]
    for block in (lo, hi):
        assert [(a, n) for a, n, _ in block] == [(a, 4) for a in LIVE_WORDS]
    assert all(not ((x[2] ^ y[2]) & ~0xff0000) for x, y in zip(lo, hi))
    return original[:pos+1] + hi + original[pos+7:]


def expected_live_writes(original, meta, initial=None):
    '''Model the specified changes to the ordered trace, comparing all other stores exactly.'''
    if not meta.get('live_ceq'):
        return original
    if meta.get('live_release') and any(a == LIVE_WORDS[0] for a, _, _ in original):
        original = expected_words(original)
    start = max(i for i, (a, _, _) in enumerate(original) if a == 0x30211d20)
    pos = max(i for i, (a, _, _) in enumerate(original) if a == CURVES[0])
    assert pos > start
    shadow = dict(initial or {})
    shadow.update((a, v) for a, _, v in original[:start])
    result = original[:start]
    if shadow.get(0x30210020, 0) & (1 << 20) and original[start][2] & 3:
        target = {a: v for a, _, v in original[start:pos]}
        for plane in HUES:
            result.extend((a, 4, target[a]) for a in reversed(plane) if target[a] > shadow[a])
    result.extend(original[start:pos])
    shadow.update((a, v) for a, _, v in original[start:pos])
    for base in CURVES:
        block = original[pos:pos+18]
        assert [(a, n) for a, n, _ in block] == [(base+4*i, 4) for i in range(18)]
        enabled = block[0][2] & 0xffff
        assert enabled in (0, 1)
        if not enabled:
            result.extend((a, 4, 0) for a, _, _ in block)
        else:
            data = block[1:]
            if shadow.get(base, 0) & 1:
                first = next((i for i, (a, _, v) in enumerate(data) if v != shadow[a]), None)
                if first is not None:
                    data.insert(first, (base, 4, shadow[base] & ~1))
            result.extend(data)
            result.append(block[0])
        pos += 18
    return result + original[pos:]


def check_io(writes, original, ch, kind, gain):
    # The factory C_SAT_C moves its enable write after the table when on.
    # Compare all other writes in order, including other bits of shared words.
    off = 0x30000*ch
    masks = {0x30210020: 0x40} if gain <= 200 else {}
    if 200 < gain < 3200:
        masks.update({0x30210a38: 0x40000000, 0x30210a3c: 1})
        if gain <= 400:
            masks.update({0x30210a78: 0xffffffff, 0x30210a7c: 0xffffffff, 0x30210a80: 0xffffffff})
    sat = kind == 1 and gain < 0x298c
    if sat:
        masks[0x30210024] = 0x200
    def split(trace):
        control, other = [], []
        for addr, size, value in trace:
            a = addr-off
            if (0x30210c94 <= a <= 0x30210ca8 or 0x30211d28 <= a <= 0x30211ea4 or
                    0x30211ec8 <= a <= 0x30211f84 or (sat and 0x3021116c <= a <= 0x302111c0)):
                value = 0  # the parameter contents are checked separately
            (control if sat and a == 0x30210024 else other).append((addr, size, value & ~masks.get(a, 0)))
        return control, other
    assert split(writes) == split(original), (kind, gain, ch, 'unexpected peripheral access')


def check_standard(hw, cam, ref, spec, gamma, meta):
    gains = (50, 200, 201, 400, 401, 800, 801, 1600, 3199, 3200, 6400, 10636)
    count = 0
    for kind in (0, 1, 3):
        for j, gain in enumerate(gains):
            ch = j % 2
            state = {0x70: gain, 0x148: ch, 0x13c: j % 3}
            t = capture(cam, kind, 0, state)
            old = capture(ref, kind, 0, state)
            for key in ('early_nr', 'early_mat', 'early_ceq', 'result'):
                assert t[key] == old[key], (kind, gain, key)
            expected_io = expected_live_writes(old['writes'], meta) if kind == ch == 0 else old['writes']
            check_io(t['writes'], expected_io, ch, kind, gain)
            expected = matrix(spec, gain, *t['wb'])
            assert t['mat'][:9] == tuple(x & 0xffffffff for x in expected), (kind, gain, t['mat'][:9])
            assert t['mat'][9:] == old['mat'][9:]
            assert columns(t) == spec[3], (kind, gain, columns(t))
            assert not t.get('green') and t['ceq'][0x278//4] == 0
            assert t['ceq'][:7] == old['ceq'][:7]
            assert t['gamma'] == 0xc0926000 and cam.m.mem_read(t['gamma'], 4096) == gamma
            nr = list(old['nr'])
            if gain <= 200:
                nr[0] = 0
            elif gain < 3200:
                nr[9:11] = [0, 0]
                if gain <= 400:
                    nr[28:34] = [1088]*4 + [724, 1448]
            assert t['nr'] == tuple(nr), (kind, gain, t['nr'], nr)
            if kind == 1:
                assert t['threshold'] == 0 and old['threshold'] == 0x298c
                assert t['sat'] == cam.m.mem_read(0x876d94, 100) + bytes(40) + struct.pack('<3I', 800, 128, 256)
            else:
                assert 'threshold' not in t
            mmio = {a-0x30000*ch: v for a, _, v in t['writes']}
            for i in range(3):
                x, y, z = (v & 2047 for v in expected[i*3:i*3+3])
                assert mmio[0x30210c94+8*i] == x and mmio[0x30210c98+8*i] == y | (z << 16)
            for k, col in enumerate(spec[3]):
                for i, value in enumerate(col):
                    a = 0x30211d28+64*k+4*i if i < 16 else 0x30211ec8+32*k+4*(i-16)
                    assert mmio[a] == value, (kind, gain, k, i, hex(a), mmio[a], value)
            count += 1
    assert cam.u32(0x3e61ac) == 0x298c
    print(f'[PASS] {count} live/still/movie configurations: matrix, 144 CEQ registers, gamma DMA, NR, C_SAT_C, other I/O')


def check_gamma(hw, cam):
    cam.put(hw.CTX+0x10, 0)
    cam.put(hw.CTX+0x44, 0)
    for ch in (0, 1):
        cam.put(hw.CTX+0x148, ch)
        for sel in (0, 1, -2):
            cam.trace = {}
            cam.put(hw.CTX+0x400, sel & 0xffff)
            before = bytes(cam.m.mem_read(0xc1573f7c, 0x6c))
            cam.call(0x3e6d58, r1=hw.CTX+0x400, r2=hw.CTX)
            if sel == -2:
                assert not cam.trace and before == cam.m.mem_read(0xc1573f7c, 0x6c)
            else:
                assert cam.trace['published'] and cam.trace['gamma'] == 0xc0926000
                assert cam.trace['dma_slot'] == 0xc1573f7c+12+48*ch
    print('[PASS] Both gamma selectors and the disable path, both channels')


def check_wb(hw, cam, spec, sym):
    cases = [(p, 256) for p in (64, 112, *range(144, 433, 32), *range(143, 432, 32), 4095)]
    cases += [(0, 256), (256, 0), (63, 200), (200, 63), (4096, 400), (400, 4096), (64, 4095)]
    for gain in (200, 201, 401, 801):
        for i, wb in enumerate(cases):
            t = capture(cam, 1, 0, {0x70: gain, 0x148: i & 1}, wb)
            assert t['mat'][:9] == tuple(x & 0xffffffff for x in matrix(spec, gain, *wb)), (gain, wb)
    # Only call the matrix routine for malformed ch: stock setup itself
    # indexes device arrays using this field before reaching the new code.
    for ch in (2, 0x100, 0xffffffff):
        cam.put(hw.CTX+0x148, ch)
        cam.put(hw.CTX+0x70, 301)
        cam.call(sym['isp_matrix'], r0=hw.CTX+0x400, r1=hw.CTX)
        assert struct.unpack('<9i', cam.m.mem_read(hw.CTX+0x400, 36)) == tuple(spec[0][:9])
    print(f'[PASS] {4*len(cases)} white-balance cases + 3 invalid channel fallbacks')


def check_untouched(cam, ref, meta):
    count = 0
    for kind in (0, 1, 3):
        for mode in (0, 1, 0x18, 0x26, 0x27, 0x31, 0xffffffff):
            for flag in (0, 1, 2):
                state = {0x13c: flag, 0x70: 350}
                if not mode:
                    state.update({0x10: 5, 0x14: 5})
                original = capture(ref, kind, mode, state)
                if not kind and state.get(0x10) != 5:
                    original['writes'] = expected_live_writes(original['writes'], meta)
                assert capture(cam, kind, mode, state) == original, (kind, mode, state)
                count += 1
    print(f'[PASS] {count} non-target modes/scenes: all parameters and ordered I/O match reference')


def check_looks(hw, cam, ref, folder, spec):
    sym = json.loads((folder/'build/symbols.json').read_text())

    def publish(m, pc, size, _):
        start, end = cam.reg(0), cam.reg(1)
        assert start in (0x15faa18, 0x15faab0) and end == start+111
        m.mem_write(start, bytes(m.mem_read(start+0x40000000, 112)))
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

    cache_hook = cam.m.hook_add(UC_HOOK_CODE, publish, begin=sym['dcache_drop'], end=sym['dcache_drop'])
    for value, mode in zip((0, *range(6, 15)), (0, *hw.PRESETS, 0x28)):
        for c in (cam, ref):
            key = c.setter(value)
            c.call(0x41464, r0=0x69, r1=1)
            assert c.u32(hw.CURRENT) == mode
        slot = cam.call(sym['grade_slot'], r0=key)
        before = [capture(cam, kind, mode, {}) for kind in (0, 1)]
        for kind, t in enumerate(before):
            old = capture(ref, kind, mode, {})
            assert t['mat'][9:] == old['mat'][9:] and t['ceq'][158:] == old['ceq'][158:]
            assert t['mat'][:9] == tuple(x & 0xffffffff for x in matrix(spec, 200, *t['wb']))
            assert columns(t)[:3] == spec[3][:3]
            assert (columns(t)[3:] == spec[3][3:]) == (mode == 0)
            assert t['gamma'] == 0xc0926000 + (mode-39 if mode else 0)*4096
            if mode:
                src = 0x164df00 if mode == 40 else 0x16225dc + (mode-41)*8192
                assert cam.m.mem_read(t['gamma']+512, 3584) == cam.m.mem_read(src+512, 3584)
        cam.m.mem_write(sym['grades']+(slot-1)*23, bytes((5, 10, 4)))
        cam.m.mem_write(sym['edited']+slot-1, b'\1')
        cam.put(sym['grade_rev'], slot)
        cam.call(0x41464, r0=0x69, r1=1)
        for kind, base in enumerate(before):
            t = capture(cam, kind, mode, {})
            assert (t['gamma'], t['mat'], t['nr']) == (base['gamma'], base['mat'], base['nr'])
            changed = {i for a, b in zip(columns(t), columns(base)) for i in range(24) if a[i] != b[i]}
            assert 4 in changed and changed <= set(range(1, 10)), (value, changed)
            assert all(a < b for a, b in zip(columns(t)[5], columns(t)[5][1:]))
        cam.m.mem_write(sym['edited']+slot-1, b'\0')
        cam.call(0x41464, r0=0x69, r1=1)
        assert capture(cam, 0, mode, {}) == before[0]
    print('[PASS] V37 mode selector, 8 films, M9, Standard: B matrix, tone layer, local HSL + reset')

    # Use the real SD loader with file operations backed by a pointer-free
    # colour bank. Include an identity look and a non-neutral contrast layer.
    records = []
    for i in range(2):
        rec = bytearray(352)
        rec[:72] = bytes([128, 128+i*16, 0])*24
        rec[72:89] = bytes([128]*16+[127])
        struct.pack_into('<II', rec, 104, 40, 0x6c000001+i)
        records.append(rec)
    bank = bytearray(struct.pack('<4I', 0x3141334c, 2, 352, 0)+b''.join(records))
    struct.pack_into('<I', bank, 12, -sum(x for x, in struct.iter_unpack('<I', bank)) & 0xffffffff)
    pos = 0

    def sd(m, pc, size, _):
        nonlocal pos
        if pc == sym['file_read']:
            n = cam.reg(2)
            m.mem_write(cam.reg(1), bytes(bank[pos:pos+n]))
            cam.put(cam.reg(0)+12, n)
            pos += n
        elif pc == sym['dcache_drop']:
            assert cam.reg(0) == 0x16a8400 and cam.reg(1)+1 == 0x16a8400+len(bank)
            m.mem_write(0x16a8400, bytes(m.mem_read(0x416a8400, len(bank))))
        m.reg_write(UC_ARM_REG_R0, len(bank) if pc == sym['file_size'] else 0)
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

    cam.m.hook_del(cache_hook)
    for name in ('dcache_drop', 'file_open', 'file_size', 'file_read', 'file_close',
                 'dev_log_begin', 'dev_log_u32', 'dev_log_end'):
        pc = sym[name]
        cam.m.hook_add(UC_HOOK_CODE, sd, begin=pc, end=pc)
    cam.call(sym['lut_load_bank'])
    assert pos == len(bank) and cam.u32(sym['loaded']) == 2
    for i in range(2):
        assert cam.setter(15+i) == 0x6c000001+i
        cam.call(0x41464, r0=0x69, r1=1)
        for kind in (0, 1):
            t = capture(cam, kind, 40, {})
            assert t['gamma'] == 0xc0926000
            assert columns(t)[4] == [(v*(128+16*i)+64)//128 for v in spec[3][4]]
    print('[PASS] SD bank: validated, selected and composed two compact records on the new base')


def ui(upstream, out, segs, mc, nd1):
    import f2image
    f2image._s.update({k: segs[v['va']] for k, v in mc.STREAMS.items()})
    f2image._s['nd1'] = nd1
    sys.path.insert(0, str(upstream/'sim'))
    import window
    camera = window.Camera('CHS', False)
    assert camera.page() == 0 and camera.e.r32(0x3d751c) != 0x1b0039bd
    camera.picture().save(out/'viewfinder.png')
    camera.open(0x1a00)
    assert camera.page() == 0x1a00
    camera.picture().save(out/'colour_menu.png')
    camera.open(0)
    for i in range(3):
        for key in ('half', 'full', 'full_up', 'half_up'):
            camera.press(key)
        camera.step(1000)
        camera.step(1000)
        assert camera.page() == 0 and camera.shots == i+1 and not camera.trouble, (camera.events[-6:], camera.trouble)
    camera.picture().save(out/'after_shot.png')
    print('[PASS] CHS screen simulator: viewfinder, colour menu, three shutter/return cycles (no pixels simulated)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, default=ROOT)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--v37-dir', type=Path, required=True)
    parser.add_argument('--spec', type=Path, required=True)
    parser.add_argument('--boot', action='store_true')
    parser.add_argument('--full', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        raise ValueError('Assertions are required')
    out, upstream, v37 = args.out.resolve(), args.upstream.resolve(), args.v37_dir.resolve()
    sys.path.insert(0, str(upstream/'tools'))
    import m1codec as mc
    import test_lut_isp as hw
    image, raw, orig, manifest = inputs(mc, upstream, out, args.full)
    print(image.name, manifest['sha256'])
    old, new = decode(mc, orig), decode(mc, raw)
    spec = build.read_spec(args.spec)
    g0 = old[0xc09b0000][0x3f75c:0x4075c]
    gamma = struct.pack('<256H', *spec[-1])+g0[512:]
    check_image(mc, old, new, manifest)
    print('[PASS] Decoded MAIN differences confined to', len(manifest['edits']), 'instructions and ISP region')
    for module, digest in zip((None, v37, v37/'qa/standard'), (None, *build.V37)):
        path = module/'build/M1PLUS.BIN' if module else None
        if path:
            assert build.sha(path.read_bytes()) == digest
            check_module(new, path.read_bytes(), hw.BASE)
        print('Testing:', digest or 'firmware alone')
        cam, ref = (instrument(hw, segments, path) for segments in (new, old))
        check_standard(hw, cam, ref, spec, gamma, manifest)
        check_untouched(cam, ref, manifest)
        if module:
            check_looks(hw, cam, ref, module, spec)
        else:
            check_gamma(hw, cam)
            check_wb(hw, cam, spec, manifest['symbols'])
    if args.boot:
        import boot_check
        for title, seed in [('f3', orig), ('official', None)]:
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                ok, report = boot_check.check(raw, official=seed)
            (out/f'boot_{title}.txt').write_text(text.getvalue(), encoding='utf8')
            print('boot_check vs', title, 'OK' if ok else report.bad)
            for warning in report.warn:
                print('[WARN]', warning)
            if args.full:
                assert len(report.warn) == 1 and report.warn[0].startswith(
                    'a second try in the same session overwrites the boot loader block '), report.warn
            else:
                assert not report.warn, report.warn
            if seed:
                assert ok, report.bad
            elif not ok:
                baseline_ok, baseline = boot_check.check(orig, quick=True, verbose=False)
                assert not baseline_ok and report.bad == baseline.bad and len(report.bad) == 1
                assert '0x262d4' in report.bad[0] and 'STARTUP' in report.bad[0]
                print('[WARN] Same SD loader warning as unmodified 3.2-f3 vs official 3.2-cn')
    # Only MAIN-only updates rely on the installed language partition.
    nd1 = mc.Firmware(raw if args.full else orig).rec('ND1')
    ui(upstream, out, new, mc, bytes(nd1.body))


if __name__ == '__main__':
    main()
