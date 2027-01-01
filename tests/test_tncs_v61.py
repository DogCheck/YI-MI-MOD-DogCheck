"""V61 cold monitor and concurrent redraw regression. Synthetic IRQs, no sensor pixels."""
import argparse
import gc
import json
from pathlib import Path
import struct
import sys


def cold(image, module, offset):
    import camera
    import test_tncs_ui_sync as ui
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    if module:
        ui.half.virtual_module(c, module.read_bytes())
    configs, writes, creates = [], [], []
    nr = ui.af.NR

    def observe(m):
        pc = m.r[15]
        if pc == ui.af.gain.CONFIG:
            ctx = m.r[1]
            configs.append(dict(caller=hex(m.r[14]-4), kind=m.r[0], bank=m.r8(ctx+0x148),
                                still=m.r32(ctx+0x70), monitor=m.r32(ctx+0xb8)))
        elif pc == 0x3d6cb4:
            configs[-1]['provider'] = struct.unpack('<36I', m.read_bytes(m.r[13]+8, 144))
        elif pc == 0x41cd0c and m.r[14] == 0x3d6ccc:
            configs[-1]['published'] = struct.unpack('<36I', m.read_bytes(m.r[0], 144))
        elif pc == 0x3d6ccc:
            configs[-1]['enabled'] = m.r32(nr) >> 6 & 1
        elif pc == 0x41ce78 and m.r[5] == nr:
            writes.append((hex(pc), hex(m.r[0])))
        elif pc == 0x2aabcc and m.r[0]+20 == nr:
            writes.append((hex(pc), hex(m.r[2])))
        elif pc == ui.CREATE:
            creates.append((hex(m.r[14]), m.r32(ui.DISPATCH)))

    for pc in (ui.af.gain.CONFIG, 0x3d6cb4, 0x41cd0c, 0x3d6ccc, 0x41ce78, 0x2aabcc, ui.CREATE):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = observe
    ui.half.start_monitor(c, offset)
    assert c.ready and c.lv_on and not c.errors and not c.r32(ui.DISPATCH)
    assert c.r32(0xc14c21e0) == int(bool(module))
    assert [r['caller'] for r in configs] == ['0x358a50', '0x355be0']
    assert [(r['kind'], r['bank'], r['still'], r['monitor']) for r in configs] == [(0, 0, 0, 0), (0, 0, 0, 100)]
    assert all(r['provider'][0] == 1 and r['enabled'] == r['published'][0] for r in configs)
    assert writes[-1][0] == '0x2aabcc' and int(writes[-1][1], 16) & 64
    print('[PASS]', c.sha[:8], 'module', bool(module), 'phase', offset, 'NR', writes, 'DMA', creates)
    return dict(firmware=c.sha, phase=offset, module=bool(module), configs=configs, writes=writes,
                creates=creates, forced=dict(c.forced))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'prior', 'module'):
        ap.add_argument('--'+name, type=Path, required=True)
    ap.add_argument('--stress', action='store_true')
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
    sys.path.extend(str(args.upstream/p) for p in ('tools', 'tests', 'sim'))
    import build_tncs as tn
    import test_tncs_ui_sync as ui
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    base = args.upstream/'work/32plus_orig/firmware.bin'
    image = args.out/meta['image']
    assert meta['monitor_nr'] and tn.sha(image.read_bytes()) == meta['sha256']
    assert tn.sha(base.read_bytes()) == tn.F3 and tn.sha(args.prior.read_bytes()) == tn.V60_IMAGE
    old, new = (ui.af.gain.isp.decode(ui.mc, path.read_bytes()) for path in (args.prior, image))
    assert old.keys() == new.keys()
    for va, buf in old.items():
        expected = bytearray(buf)
        if va == 0x43f800:
            for start, end, digest in ((tn.UI_START, tn.AWB_START, tn.V61_UI),
                                       (tn.MOVIE_START, tn.MOVIE_START+28, tn.V61_NR)):
                span = slice(start-va, end-va)
                assert tn.sha(new[va][span]) == digest
                expected[span] = new[va][span]
        if meta.get('fhd_bytes'):
            from test_tncs_fhd import expect_fhd
            expect_fhd(va, expected, new[va], meta)
        assert new[va] == expected, hex(va)
    report = dict(model=__doc__, firmware=meta['sha256'], module=tn.sha(args.module.read_bytes()),
                  guards=ui.guards(new, all_pages=True), boots=[], races=[])
    for offset in range(3):
        stock = cold(base, None, offset)
        report['boots'].append(stock)
        for mod in (None, args.module):
            previous = cold(args.prior, mod, offset)
            current = cold(image, mod, offset)
            assert [r['enabled'] for r in previous['configs']] == [0, 0]
            assert current['writes'] == stock['writes'] and current['configs'] == stock['configs']
            assert all(r['provider'] == r['published'] for r in current['configs'])
            assert current['forced'] == previous['forced']
            assert len(current['creates']) <= 1 and all(d == 2 for _, d in current['creates'])
            report['boots'].extend((previous, current))
            gc.collect()

    # With the R5 module a real draw can already run during start_monitor.
    # Never clear those handles to manufacture a second cold start.
    for fw, trigger, delay, fail, menu in (
            (args.prior, ui.CREATE, 2, 0, True), (image, ui.CREATE, 2, 0, True),
            (image, 0x195180, 0.5, 0, True), (image, 0x195198, 12, 0, True),
            (image, ui.CREATE, 2, 0, False), (image, ui.START, 2, 4, True),
            (image, ui.START, 2, 5, True), (image, ui.START, 2, 0, True)):
        report['races'].append(ui.race(fw, None, fw == image, trigger, delay, fail,
                                       stress=args.stress, other_page=menu))
        gc.collect()
    report['races'].append(ui.race(image, args.module, True, ui.START, 2, stress=args.stress,
                                   other_page=True, prewarmed=True))
    (args.out/'monitor_ui.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
