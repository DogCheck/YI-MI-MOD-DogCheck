"""Check the packaged TNCS f3 MAIN and V57 with ARM and in-memory RTOS cameras.

Run in the upstream simulator tree. No device or physical SD card is accessed.
"""
import argparse
import json
from pathlib import Path
import struct

import test_tncs as t
import test_lut_v38 as v
import test_isp_f3 as isp
import test_lut_isp as hw
import build_32plus_mta as b
import build_tncs as tn
import tncs_adapter as adapter
import m1codec as mc
from pack_m1_lut import bank as pack

ORIG = Path(__file__).resolve().parents[1]/'work/32plus_orig'
STYLES = (0, *range(6, 16))
V55 = '7d1b6d336725ae2164aa37fa6965b74fe683c8f20159c3e6e7aaae42fe4e40ec'


def check_pair(out, segments, module, sym):
    data = module.read_bytes()
    assert data == (out/'trial/M1PLUS.BIN').read_bytes()
    b.verify_32f3_image(data)
    isp.check_module(segments, data, hw.BASE)
    assert (ORIG/'M1PLUS.BIN').read_bytes()[0x58600:] == data[b.ADRP_OFF:]
    old = {'isp13_match', 'isp1_live_nr', 'lut_mat_v', 'lut_gamma_v', 'isp_sync',
           'lut_live', 'stock_isp_match', 'stock_isp_resume', 'lut_aux'}
    assert not old.intersection(sym), old.intersection(sym)
    for lo, hi in [(0x160c294, 0x160c3b4), (0x16225dc, 0x16325dc)]:
        assert not any(data[lo-hw.BASE:hi-hw.BASE])
    for i in range(8):
        off = 0x160c3b4-hw.BASE+112*i
        assert not any(data[off+96:off+104])
    fit, = (out/'fit').glob('*M9.json')
    m9 = data[hw.PRIMARY-hw.BASE:hw.PRIMARY-hw.BASE+112]
    assert m9[:89] == bytes.fromhex(json.loads(fit.read_bytes())['A']['record_hex'])
    assert struct.unpack_from('<4I', m9, 96) == (0, 0, 40, hw.KEY)
    cam = isp.instrument(hw, segments, module)
    assert cam.call(sym['tncs_match']) == cam.call(sym['isp1_bound']) == 1
    probes = (*tn.V57_HOOKS, tn.AREA, tn.DMA, tn.DMA+4092)
    for addr in probes:
        original = cam.u32(addr)
        cam.put(addr, original ^ 1)
        assert not cam.call(sym['tncs_match']), hex(addr)
        cam.put(addr, original)
    assert cam.call(sym['tncs_match']) == 1
    cam.m.mem_write(0x4164f800, b'\xaa'*0x700)
    header = bytes(cam.m.mem_read(0x4164ff00, 32))
    cam.call(sym['lut_bss_begin'])
    assert not any(cam.m.mem_read(0x4164f800, 0x700))
    assert cam.m.mem_read(0x4164ff00, 32) == header
    print('[PASS] Paired image, retired tables, profile A, warm entry, guard probes:', len(probes))
    return dict(installer_ranges=26, guard_probes=len(probes), legacy_table_bytes_erased=65824,
                adrp_unchanged=len(data)-b.ADRP_OFF, m9_fit='A')


def boots(image, module, sym, old, plain, prior, prior_module):
    import camera
    data = module.read_bytes()
    bad = bytearray(data)
    bad[hw.PRIMARY-hw.BASE] ^= 1
    assert tn.sha(old.read_bytes()) == V55
    assert tn.sha((ORIG/'firmware.bin').read_bytes()) == tn.F3
    cases = [ ('matched FAT32', image, data, 'fat32', (1, 1, 1)),
              ('matched exFAT', image, data, 'exfat', (1, 1, 1)),
              ('absent', image, None, 'exfat', (1, 0, 0)),
              ('damaged', image, bytes(bad), 'exfat', (1, 0, 0)),
              ('V55 on TNCS', image, old.read_bytes(), 'exfat', (1, 1, 0)),
              ('V57 on original f3', ORIG/'firmware.bin', data, 'exfat', (1, 1, 0)) ]
    if prior and prior_module:
        assert tn.sha(prior.read_bytes()) == tn.V56_IMAGE
        v56 = prior_module.read_bytes()
        assert tn.sha(v56) == '96b7abf9c349efd0a2a76671099ee2bd55094c0f75252583025149b4f11d9c0e'
        cases += [('V57 on V56 MAIN', prior, data, 'exfat', (1, 1, 0)),
                  ('V56 on V57 MAIN', image, v56, 'exfat', (1, 1, 0))]
    if plain:
        assert tn.sha(plain.read_bytes()) == 'fd457a009d392de8b0f243a9e7bc8e0362428042d582a652a59cd9078cd71fcd'
        cases.append(('V57 on DC1 without loader', plain, data, 'exfat', (0, 0, 0)))
    rows = {}
    for name, fw, payload, card, want in cases:
        c = camera.Camera(file=str(fw), card=card, verbose=False)
        if payload:
            v.virtual_module(c, payload)
        # The f3 loader can report success even when the module declined
        # installation. Observe v149 and the actual HUD tick branch too.
        sites = (0x91b95c, 0xc1632604, 0xc15da024)
        hits = []
        for pc in sites:
            assert pc not in c.code_hooks
            c.code_hooks[pc] = lambda m: hits.append(m.r[15])
        c.boot()
        c.settings()
        c.card_in()
        c.liveview()
        c.run(1100)
        assert c.ready and not c.errors, (name, c.errors)
        assert hits == [a for a, hit in zip(sites, want) if hit], (name, hits)
        tick = c.r32(0x262f8)
        if want[2]:
            assert tick == 0xeb000000 | ((sym['ext_tick_v']-0x26300) >> 2)
            assert c.r32(sym['preview_ready']) == c.r32(sym['sp_ready']) == 1
            assert c.call_gui(sym['tncs_match']) == 1
        else:
            assert tick == 0xeb003628, (name, hex(tick))
        rows[name] = dict(entries=[hex(a) for a in hits], tick=hex(tick), installed=bool(want[2]),
                          loader_state=c.r32(0xc14c21e0), image=c.sha,
                          module=tn.sha(payload) if payload else None)
        print('[PASS]', name, rows[name])
    return rows


def tncs_grade(segments, module, sym, bank):
    """Exercise the new layer against the same TNCS firmware without a module."""
    cam = isp.instrument(hw, segments, module)
    ref = isp.instrument(hw, segments)
    v.load(cam, sym, bank)
    neutral = isp.capture(ref, 0, 0, {})
    clean = {}
    for value in STYLES:
        mode = v.select(cam, sym, value)
        for kind in (0, 1):
            for iso in (200, 1600):
                state = {0x70: iso, 0x148: kind, 0x13c: 1}
                got = isp.capture(cam, kind, mode, state)
                factory = isp.capture(ref, kind, mode, state)
                assert [got[k] for k in ('mat', 'gamma', 'nr')] == [factory[k] for k in ('mat', 'gamma', 'nr')], value
                if value == 0:
                    assert got['ceq'] == factory['ceq'], value
                v.check_curve(got)
                if iso == 200 and kind == 0:
                    clean[value] = got
        red = [5, 10, 4] + [0] * 20
        v.select(cam, sym, value, red)
        changed = isp.columns(isp.capture(cam, 0, mode, {0x13c: 1}))
        assert changed != isp.columns(clean[value])
        v.select(cam, sym, value, [0] * 23)
        assert isp.capture(cam, 0, mode, {0x13c: 1}) == clean[value]
    assert isp.columns(clean[0]) == isp.columns(neutral)
    print('[PASS] TNCS grade baseline: 11 styles, live/still, ISO 200/1600, HSL change/reset')

    v.roll_history(cam, sym, clean)
    v.full_bank(segments, module, sym,
                v.build.K.record(*v.build.K.to_units(v.build.K.Look())).ljust(104, b'\0') +
                struct.pack('<II', 40, 0x6c000001) + bytes(240))
    v.ordered_switches(segments, module, sym, bank, clean)
    v.interrupted_switches(segments, module, sym, bank, clean)
    return clean, dict(styles=len(clean), modes=2, isos=2, hsl='change-reset',
                       transitions=110, interruptions=6)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('image', 'out', 'bank', 'v55', 'spec'):
        parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--dc1', type=Path)
    parser.add_argument('--prior', type=Path)
    parser.add_argument('--prior-module', type=Path)
    parts = ('arm', 'boot', 'fat32', 'exfat', 'grade')
    parser.add_argument('--part', choices=('all', *parts), default='all')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Tests require Python assertions')
    image = args.image
    module = args.out/'build/M1PLUS.BIN'
    sym = json.loads(module.with_name('symbols.json').read_bytes())
    meta = json.loads((image.parent/'build/manifest.json').read_bytes())
    assert tn.sha(image.read_bytes()) == meta['sha256'] == adapter.IMAGE
    bank = args.bank.read_bytes()
    assert len(bank) == 368 and pack([bank[16:]]) == bank
    segments = isp.decode(mc, image.read_bytes())
    checks = check_pair(args.out, segments, module, sym)
    clean_map = None
    grade_summary = None
    selected = parts if args.part == 'all' else [args.part]
    if 'arm' in selected or 'grade' in selected:
        clean_map, grade_summary = tncs_grade(segments, module, sym, bank)
    for part in selected:
        if part in ('fat32', 'exfat'):
            result = t.camera_drill(image, meta, segments, tn.read_spec(args.spec), part, module)
        elif part == 'boot':
            result = boots(image, module, sym, args.v55, args.dc1, args.prior, args.prior_module)
        elif part == 'grade':
            v.drill(image, module, bank, clean_map)
            result = dict(grade=grade_summary, drill='RTOS exFAT LUT/HSL/photo/review regression passed')
        else:
            result = dict(clean_styles=len(clean_map or {}), guard='tncs_match',
                          paths=['ordered_switches', 'interrupted_switches', 'roll_history'])
        report = dict(model='Offline ARM/RTOS, simulated data, no physical pixels or DMA timing',
                      firmware=meta['sha256'], module=tn.sha(module.read_bytes()), bank=tn.sha(bank),
                      part=part, checks=checks, result=result)
        (args.out/f'pair_{part}.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
        print('[PASS] V57', part)


if __name__ == '__main__':
    main()
