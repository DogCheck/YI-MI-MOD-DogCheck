"""V61 offline ARM encoder setup and start. IRQs are modelled; no DSP frames or MP4."""
import argparse
import gc
import json
from pathlib import Path
import struct
import sys

import test_tncs_fhd as t
from test_tncs_fhd import tn

# Menu -> (packed WxH, fps x100, encoder type, candidate QP fields).
PROFILES = {5: (0x04380780, 5994, 21, 17, 12), 0: (0x08700f00, 2997, 22, 19, 14),
            6: (0x04380780, 2997, 8, 17, 12), 7: (0x04380780, 2397, 8, 17, 12),
            8: (0x02d00500, 5994, 8, 21, 16)}
PROGRAM = 0x41800000
COMMAND, BUDGET, SCALE = 0x300c0200, 0x300c0204, 0x300c0228
Q0, Q1, Q2 = 0x300c0210, 0x300c0214, 0x300c02f4
SHADOW = 0xc15b2fe8


def compare(mc, prior, raw, meta):
    from test_isp_f3 import decode
    assert tn.sha(prior) == tn.UHD_IMAGE and tn.sha(raw) == meta['sha256']
    assert len(prior) == len(raw) == 11704832
    fw = mc.Firmware(raw)
    end = mc.HDR + len(fw.rec('MAIN').body)
    assert prior[end:] == raw[end:] and all(a == b for _, a, b in fw.check())
    old, new = decode(mc, prior), decode(mc, raw)
    assert old.keys() == new.keys()
    for base, data in old.items():
        expected = bytearray(data)
        t.expect_rc(base, expected, new[base], meta)
        assert expected == new[base], hex(base)
    print('[PASS] 4K100 -> VideoRC: decoded branches and code slots match the selected build')
    return new


def boundaries(parts):
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    for base, addr in ((0x2000, 0x410000), (0x43f800, 0x927000)):
        u.mem_map(addr, 4096)
        u.mem_write(addr, parts[base][addr-base:addr-base+4096])
    sp, params = 0x1000000, 0x1000100
    for a in (sp, SHADOW, SHADOW+44, t.MODE, t.SPECIAL):
        u.mem_map(a & ~4095, 4096)
    writes = []
    u.hook_add(UC_HOOK_MEM_WRITE, lambda m, op, a, n, v, ctx: writes.append((a, n, v)))

    def put(a, v):
        u.mem_write(a, struct.pack('<I', v))

    def run(k, valid=False, **change):
        wh, fps, _, first, floor = PROFILES[k]
        rate = t.MODES[k][4]
        regs = {0: 21, 3: 0, 4: 0x300, 5: 0x100, 6: Q0, 7: SHADOW, 10: 16, 11: 32}
        if 'mode' in change:
            regs[3] = change['mode']
        if 'floor' in change:
            regs[10] = change['floor']
        for i, value in regs.items():
            u.reg_write(UC_ARM_REG_R0+i, value)
        u.reg_write(UC_ARM_REG_SP, sp)
        put(sp, params if 'caller' not in change else 0)
        put(sp+24, change.get('caller', 0x410174))
        put(t.MODE, change.get('recording', 1))
        put(t.SPECIAL, change.get('special', 0))
        put(SHADOW, change.get('alternate', 0))
        put(SHADOW+28, change.get('shadow', change.get('rate', rate)))
        put(params, change.get('input', fps))
        put(params+4, change.get('output', fps))
        put(params+8, change.get('rate', rate))
        put(params+16, change.get('wh', wh))
        writes.clear()
        u.emu_start(0x410f34, 0x410f38, count=96)
        assert u.reg_read(UC_ARM_REG_PC) == 0x410f38 and u.reg_read(UC_ARM_REG_SP) == sp
        assert u.reg_read(UC_ARM_REG_R0+1) == change.get('alternate', 0)
        if valid:
            regs.update({0: first, 10: floor})
        for i in (0, 4, 5, 6, 7, 10, 11):
            assert u.reg_read(UC_ARM_REG_R0+i) == regs[i], (k, change, i)
        assert writes == ([(SHADOW+36, 4, floor), (SHADOW+44, 4, first)] if valid else []), (k, change)

    count = 0
    for k, (wh, fps, _, _, _) in PROFILES.items():
        run(k, k != 8)
        count += 1
        for change in (dict(mode=1), dict(floor=20), dict(recording=0), dict(special=1), dict(alternate=1),
                       dict(caller=0), dict(input=fps+1), dict(output=fps+1), dict(input=5000, output=5000),
                       dict(wh=wh+1), dict(wh=wh+65536), dict(shadow=0), dict(rate=t.MODES[k][3]),
                       dict(rate=t.MODES[k][4]+1), dict(rate=60000 if k != 5 else 30000)):
            run(k, **change)
            count += 1
    print('[PASS] Driver tuple and fallback cases:', count)
    return count


def start(image, k, module=None, symbols=None, *, low=False, previous=False):
    wh, fps, kind, first, floor = PROFILES[k]
    if low or previous:
        first, floor = 21, 16
    rate = t.MODES[k][3 if low else 4]
    c = t.boot(image, module)
    if symbols:
        assert c.r32(symbols['movie_available']) & 1
        if low:
            c.call_gui(symbols['backup_tap'], 3)
        assert c.r32(symbols['movie_flags']) & 1 == int(low)
    c.call_gui(0x15db34, 0x66, k, 0)
    c.run(100)
    assert c.call_gui(0x15728c, 0x66) == k
    c.w32(t.FREE, 4*t.GIB)
    c.w32(0xc146a1a8, PROGRAM)
    c.w32(0xc146a1ac, PROGRAM+0x20000)
    c.skip(0x9a7cc, 'pre-recording peripheral wait')
    c.regs[0x300c0280] = lambda m: {0x40f150: 0x8000, 0x40e58c: 0x8000, 0x40e9a8: 0x20,
                                   0x40eb10: 4}[m.r[14]]

    def ack(m):
        if m.r[14] in (0x40e584, 0x40f148, 0x40e938, 0x40e96c, 0x40e9a0, 0x40eb08):
            m.r[0] = 0
            return True
        return False

    def program(m):
        assert m.r[0] == PROGRAM

    def configured(m):
        assert m.r[0] == 0 and m.r32(t.MODE) == 1 and not m.r8(t.SPECIAL)
        assert m.r32(t.CONTROL+0x34) == rate and m.r32(0xc14091bc) == rate*125
        m.r[15] = 0x11b46c

    # Run the normal entry down to the return from 0x32d85c. Unwind via the
    # original epilogues before the unsupported muxer task. Start the encoder
    # separately with the type actually selected by that setup (not a stub).
    c.hooks[0x198ecc] = ack
    c.code_hooks[0x40f098] = program
    c.code_hooks[0x11b3fc] = configured
    c.code_hooks[0x11b4dc] = lambda m: m.r.__setitem__(15, 0x11b554)
    types, writes = [], []
    c.code_hooks[0x40d130] = lambda m: types.append(m.r[0])
    c.watch = dict(only=[(0x300c0000, 0x300c0400)])
    c.log_w = lambda a, n, v, pc: writes.append((a, v, pc))
    assert c.call_gui(0x11b478, limit=1500) == 0 and types == [kind], (k, types)
    scale = 4 if rate*6250//fps >= 65535 else 1
    units = (rate//scale)*6250//fps
    frames = 32
    for phase in ('configured', 'started', *range(frames)):
        if phase != 'configured':
            assert c.call_gui(0x40d388, types[0], 1, PROGRAM, limit=500) == 0
        assert not c.errors and c.r32(SHADOW+28) == rate
        assert c.r32(BUDGET) == units and (c.r32(SCALE) >> 11 & 1) == int(scale == 4)
        assert c.r32(Q0) == (floor << 10 | first) and (c.r32(Q2) >> 10 & 63) == first
        assert c.r32(Q1) == (0xc920 if wh == 0x04380780 else 0xc820)
        assert [c.r32(SHADOW+32+i*4) for i in range(4)] == [50, floor, 32, first]
    assert [(v, pc) for a, v, pc in writes if a == BUDGET] == [(units, 0x4103d8)]
    commands = [v for a, v, _ in writes if a == COMMAND and v]
    init = 0x6001 if kind == 21 else 0x2001
    assert commands == [init, init, 9, 65, 33] + [5]*frames, commands
    print('[PASS] menu', k, 'kbps', rate, 'budget', units, 'x', scale, 'fields', first, floor)
    return dict(menu=k, fps100=fps, encoder_type=kind, target_kbps=rate, units=units, multiplier=scale,
                budget_mbps=units*scale*16*fps/1e8, frame_requests=frames, commands=commands,
                registers={hex(a): hex(c.r32(a)) for a in (BUDGET, SCALE, Q0, Q1, Q2)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'prior', 'module', 'switch-build'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/p) for p in ('tools', 'tests', 'sim'))
    import m1codec as mc
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    image = args.out/meta['image']
    parts = compare(mc, args.prior.read_bytes(), image.read_bytes(), meta)
    legacy = args.module.read_bytes()
    module = (args.switch_build/'M1PLUS.BIN').read_bytes()
    symbols = json.loads((args.switch_build/'symbols.json').read_bytes())
    report = dict(model=__doc__, firmware=meta['sha256'], prior_sha256=tn.UHD_IMAGE, legacy_module=tn.sha(legacy),
                  switch_module=tn.sha(module), boundary_checks=boundaries(parts),
                  scope='0x11b478 to 0x11b3fc; 0x40d388 start + 32 frame requests. Peripheral wait, RAM and ready IRQs modelled.')
    for name, fw, mod, sym in (('previous', args.prior, None, None), ('standalone', image, None, None),
                               ('legacy', image, legacy, None), ('high', image, module, symbols),
                               ('low', image, module, symbols)):
        print(name)
        report[name] = []
        for k in PROFILES:
            report[name].append(start(fw, k, mod, sym, low=name == 'low', previous=name == 'previous'))
            gc.collect()
    (args.out/'video_rc.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
