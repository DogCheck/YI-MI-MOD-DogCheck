"""V61 main firmware: virtual panorama writer and playback. No physical stitch, JPEG or scaler hardware."""
import argparse
import gc
import io
from itertools import product
import json
from pathlib import Path
import sys
import tempfile

from PIL import Image

import test_panorama_save as fixture

play = fixture.play
fw = play.fw
tn = fw.tn


def images(args, meta):
    import m1codec as mc
    from test_isp_f3 import decode
    raw, prior = (args.out/meta['image']).read_bytes(), args.prior.read_bytes()
    assert len(raw) == len(prior) == 11704832 and tn.sha(raw) == meta['sha256']
    assert tn.sha(prior) == tn.RC_IMAGE
    package = mc.Firmware(raw)
    assert [r.rid for r in package.records] == ['MAIN', 'ND1', 'IPL', 'PTBL']
    end = mc.HDR + len(package.rec('MAIN').body)
    assert raw[end:] == prior[end:]
    old, new = decode(mc, prior), decode(mc, raw)
    assert old.keys() == new.keys()
    for base, data in old.items():
        expected = bytearray(data)
        fw.expect_panorama(base, expected, new[base], meta)
        assert new[base] == expected, hex(base)
    return old, new


def setup(image, sections, module=None):
    # Job creates a separate CPU with its own filesystem and live data. Load
    # the candidate's text and constants, then apply the booted module's edits.
    install = None
    if module:
        c = fw.boot(image, module)
        for addr in tn.PANO_HOOKS:
            assert c.r32(addr) == tn.word(sections[0x2000], addr)
        start = tn.PANO_START - 0x43f800
        assert c.read_bytes(tn.PANO_START, tn.PANO_SIZE) == sections[0x43f800][start:start+tn.PANO_SIZE]
        install = play.loader(c, module)
        del c
        gc.collect()

    def apply(e):
        for base in (0x2000, 0x43f800):
            e.load(base, sections[base])
        if install:
            install(e)
    return apply


def guard_checks(apply):
    import armemu
    e = armemu.Emu()
    apply(e)
    data, stack = e.alloc(128), e.r[13]
    frames = {0x104: 0xfa510, 0x130: 0xa0930, 0x378: 0xa1c40}

    def writer(cpu):
        assert cpu.r[:2] == [0x1234, data] and cpu.r[13:15] == [stack, 0xfa1b8]
        cpu.r[15] = armemu.MAGIC_RET
        return False

    e.hooks[0x320a5c] = writer
    cases = [(4, None), (1, None), (2, None)] + [(4, off) for off in frames]
    for kind, wrong in cases:
        for offset, pc in frames.items():
            e.w32(stack+offset, pc + (4 if offset == wrong else 0))
        e.w32(data, kind)
        e.w32(data+0x3c, 1)
        e.call(0xfa1b4, 0x1234, data, sp=stack, max_insn=32)
        assert e.r32(data+0x3c) == int(kind != 4 or wrong is not None)
    return len(cases)


def check_single(data, size):
    assert data.endswith(b'\xff\xd9') and data[0x4000:0x4002] == b'\xff\xd8'
    with Image.open(io.BytesIO(data)) as main, Image.open(io.BytesIO(data[0x4000:0x6808])) as thumb:
        mp = main._getmp()
        entry, = mp[0xb002]
        assert mp[0xb001] == 1 and entry['Size'] == len(data) and not entry['DataOffset']
        assert main.size == size and thumb.size == (160, 120)
        for im, green in ((main, True), (thumb, False)):
            r, g, _ = im.getpixel((im.width//2, im.height//2))
            assert (g > r) == green


def run(args, path):
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    image = args.out/meta['image']
    old, new = images(args, meta)
    native = setup(image, new)
    report = dict(scope=__doc__, firmware=meta['sha256'], prior=tn.RC_IMAGE,
                  guard_checks=guard_checks(native), captures=[], modules={})
    print('[PASS] exact firmware delta and panorama-only call chain')
    loaders = {'native': native}
    cases = [(None, *case) for case in product(('exfat', 'fat32'), (0, 1), range(1, 5))]
    module = args.module.read_bytes() if args.module else None
    before = setup(args.prior, old, module)
    if module:
        loaders['unchanged'] = setup(image, new, module)
        report['modules']['unchanged'] = tn.sha(module)
        cases.extend([(module, 'exfat', 0, 1), (module, 'fat32', 1, 4)])
    if args.fixed:
        fixed = args.fixed.read_bytes()
        assert play.guard.rebuild(module) == fixed
        loaders['previous_fix'] = setup(image, new, fixed)
        report['modules']['previous_fix'] = tn.sha(fixed)
    if module:
        report['geometry'] = play.check(path, before, loaders['unchanged'])
        print('[PASS]', len(report['geometry']), 'playback samples x 3 views, including 3 zoom cases')

    # Compare each geometry against the original dual-image writer. The
    # simulated hardware supplies identical JPEG payloads for a given size.
    controls = {}
    for large, direction in product((0, 1), (1, 3)):
        size, data = fixture.capture(args.prior, None, 'exfat', large, direction)
        gc.collect()
        fixture.check_file(data, size)
        with Image.open(io.BytesIO(data)) as photo:
            end = photo._getmp()[0xb002][0]['Size']
        controls[size] = (data[0x4000:0x6808], data[0x7808:end])
        path.write_bytes(data)
        for kind in play.VIEWS:
            stock = play.view(path, None, kind)
            prior = play.view(path, before, kind)
            assert stock['decoded'] == list(size)
            if module:
                assert prior['decoded'] == list(play.MPF) and prior['scaled'] != stock['scaled']
            else:
                assert prior == stock
            for load in loaders.values():
                assert play.view(path, load, kind) == stock
        if not large and direction == 1:
            report['old_file'] = dict(main=size, prior=prior, corrected=stock)
    print('[PASS] old dual-image files:', len(controls), 'geometries')
    for mod, card, large, direction in cases:
        size, data = fixture.capture(image, mod, card, large, direction)
        gc.collect()
        check_single(data, size)
        assert (data[0x4000:0x6808], data[0x7808:]) == controls[size]
        path.write_bytes(data)
        row = dict(card=card, module=bool(mod), direction=direction, large=bool(large), main=size,
                   bytes=len(data), mp_entries=1, main_scan_sha256=tn.sha(data[0x7808:]),
                   matches_prior_scan_and_thumb=True)
        for kind in play.VIEWS:
            zoom = kind == 'next'
            stock = play.view(path, None, kind, zoom)
            assert stock['decoded'] == list(size)
            if zoom:
                assert stock['zoom'] == dict(decoded=[list(size)], status=1)
            for label, load in loaders.items():
                result = play.view(path, load, kind, zoom)
                assert result == stock, (label, kind, result, stock)
            row[kind] = stock
        report['captures'].append(row)
        print('[PASS]', card, 'direction', direction, size, 'module', bool(mod), len(data), 'bytes')
        gc.collect()
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'prior', 'out'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--module', type=Path, help='Also test compatibility with the unchanged module')
    parser.add_argument('--fixed', type=Path)
    args = parser.parse_args()
    if args.fixed and not args.module:
        parser.error('--fixed requires --module')
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/p) for p in ('tools', 'tests', 'sim'))
    with tempfile.TemporaryDirectory() as directory:
        report = run(args, Path(directory)/'pano.jpg')
    (args.out/'panorama.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
