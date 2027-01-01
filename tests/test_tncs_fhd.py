"""V61 FHD/4K: offline menu, recording setup and capacity. No encoded frames or device I/O."""
import argparse
import gc
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import build_tncs as tn

FHD_SHA = '889bf771c6d633c4d4969897ffacd112c12132ac9bf55f9a07a00d580394a2fe'
TARGETS = {'fhd_kbps': 0x9279a8, 'fhd_card_seconds': 0x9279cc, 'fhd_seconds': 0x9279dc}
C_TARGETS = dict(c_present=0x927c64, c_supported=0x927c7c, c_thumbnail=0x927c98, c_validate=0x927cb0,
                 c_aperture=0x927cd0, c_default=0x927d54, c_initial=0x927d88, c_keep=0x927dbc, c_compare=0x927dd4)
GIB = 1 << 20  # KiB
CONTROL = 0xc146c8f8
MODE, FREE, FPS, SUB, SPECIAL = 0xc14010b8, 0xc14010e4, 0xc1401174, 0xc140119d, 0xc14e11c4
# Menu 0x66: format, FPS ID, submode, original kbps, requested kbps.
MODES = {
    0:  (0xc3, 1, 1, 76000, 100000),
    4:  (0x07, 1, 5, 30000, 30000),
    5:  (0x50, 2, 6, 28000, 60000),
    6:  (0x50, 1, 7, 15000, 30000),
    7:  (0x50, 3, 8, 15000, 30000),
    8:  (0x3f, 2, 11, 15000, 15000),
    9:  (0x3f, 1, 12, 9000, 9000),
    10: (0x3f, 3, 13, 9000, 9000),
    11: (0x03, 10, 14, 24000, 24000),
}


def expect_fhd(base, expected, actual, meta, *, from_fhd=False):
    # Pin both the branch destinations and the full ARM code, not just a manifest range.
    if not meta.get('fhd_bytes'):
        return
    assert meta['monitor_nr'] and meta['fhd_bytes'] == 292
    assert meta['fhd_kbps'] == {'60': 60000, '30': 30000, '24': 30000}
    uhd = bool(meta.get('uhd_bytes'))
    targets = dict(TARGETS, fhd_kbps=0x9279b0) if uhd else TARGETS
    if base == 0x2000:
        for site, (_, before, op, name) in tn.FHD_HOOKS.items():
            if from_fhd:
                before = 0xeb000000 | ((TARGETS[name]-site-8) >> 2)
            assert tn.word(expected, site) == before and op == 0xeb
            assert meta['symbols'][name] == targets[name]
            branch = 0xeb000000 | ((targets[name]-site-8) >> 2)
            struct.pack_into('<I', expected, site-base, branch)
    elif base == 0x43f800:
        span = slice(tn.FHD_START-base, tn.FHD_START-base+292)
        if from_fhd:
            assert tn.sha(expected[span]) == FHD_SHA
        assert tn.sha(actual[span]) == meta['fhd_sha256'] == (tn.UHD_VIDEO_SHA if uhd else FHD_SHA)
        expected[span] = actual[span]
        if uhd:
            assert meta['uhd_kbps'] == {'30': 100000} and meta['symbols']['uhd_profile'] == 0x927df8
            span = slice(0x927df8-base, 0x927e14-base)
            assert meta['uhd_bytes'] == 28 and tn.sha(actual[span]) == meta['uhd_sha256'] == tn.UHD_SHA
            expected[span] = actual[span]
    if meta.get('video_rc_bytes'):
        assert uhd
        expect_rc(base, expected, actual, meta)
    if meta.get('burst_bytes'):
        expect_burst(base, expected, actual, meta)
    if meta.get('c_lens_bytes'):
        if base == 0x2000:
            assert len(tn.C_LENS_HOOKS) == 12
            for site, (_, before, op, name) in tn.C_LENS_HOOKS.items():
                assert tn.word(expected, site) == before and meta['symbols'][name] == C_TARGETS[name]
                struct.pack_into('<I', expected, site-base, op << 24 | ((C_TARGETS[name]-site-8) >> 2))
        elif base == 0x43f800:
            span = slice(0x927c64-base, 0x927df8-base)
            assert meta['c_lens_bytes'] == 404 and tn.sha(actual[span]) == meta['c_lens_sha256'] == tn.C_LENS_SHA
            expected[span] = actual[span]


def expect_rc(base, expected, actual, meta):
    assert meta['symbols']['video_rc'] == 0x927e14 and meta['video_rc_bytes'] == 272
    if base == 0x2000:
        assert tn.word(expected, 0x410f34) == 0xe5971000
        struct.pack_into('<I', expected, 0x410f34-base, 0xea145bb6)
    elif base == 0x43f800:
        span = slice(0x927e14-base, 0x927f24-base)
        assert tn.sha(actual[span]) == meta['video_rc_sha256'] == tn.RC_SHA
        expected[span] = actual[span]
    if meta.get('panorama_bytes'):
        expect_panorama(base, expected, actual, meta)


def expect_panorama(base, expected, actual, meta):
    assert meta['symbols']['pano_pack'] == 0x927f24 and meta['symbols']['pano_preview'] == 0x927f64
    assert meta['panorama_bytes'] == 208
    if base == 0x2000:
        for va, before, after in ((0xfa1b4, 0xeb089a28, 0xeb20b75a), (0x2832e4, 0xe92d4010, 0xea1a931e)):
            assert tn.word(expected, va) == before
            struct.pack_into('<I', expected, va-base, after)
    elif base == 0x43f800:
        span = slice(0x927f24-base, 0x927ff4-base)
        assert tn.sha(actual[span]) == meta['panorama_sha256'] == tn.PANO_SHA
        expected[span] = actual[span]


def expect_burst(base, expected, actual, meta):
    assert meta['burst_bytes'] == 396 and meta['symbols']['wb_frame'] == 0x927b5c
    if base == 0x2000:
        assert tn.word(expected, 0x11ffcc) == 0xeb08d72d
        struct.pack_into('<I', expected, 0x11ffcc-base, 0xeb201ee2)
        if meta.get('meter_bytes'):
            assert meta['symbols']['meter_sparse'] == 0x927c04
            assert tn.word(expected, 0x374ad4) == 0x3affffe0
            struct.pack_into('<I', expected, 0x374ad4-base, 0x3a000000 | ((0x927c04-0x374adc) >> 2))
    elif base == 0x43f800:
        slot = slice(tn.AWB_START-base, tn.MOVIE_START-base)
        assert tn.sha(expected[slot]) == tn.V59_AWB
        for va, before, after in ((0x927204, 0xe58c106c, 0xea00021b), (0x9273e0, 0xe59b3078, 0xeb0001a7),
                                  (0x9278bc, 0xe58b207c, 0xeb000091)):
            assert struct.unpack_from('<I', expected, va-base)[0] == before
            struct.pack_into('<I', expected, va-base, after)
        assert tn.sha(expected[slot]) == tn.BURST_AWB == meta['awb_sha256']
        span = slice(0x927a78-base, 0x927c04-base)
        assert tn.sha(actual[span]) == tn.BURST_SHA == meta['burst_sha256']
        expected[span] = actual[span]
        if meta.get('meter_bytes'):
            span = slice(0x927c04-base, 0x927c64-base)
            assert meta['meter_bytes'] == 96 and tn.sha(actual[span]) == tn.METER_SHA == meta['meter_sha256']
            expected[span] = actual[span]


def check_image(mc, prior, raw, meta):
    from test_isp_f3 import decode
    assert tn.sha(prior) == tn.V61_IMAGE and tn.sha(raw) == meta['sha256']
    assert meta['fhd_bytes'] and len(raw) == len(prior) == 11704832
    fw = mc.Firmware(raw)
    assert [r.rid for r in fw.records] == ['MAIN', 'ND1', 'IPL', 'PTBL']
    end = mc.HDR + len(fw.rec('MAIN').body)
    assert raw[end:] == prior[end:]
    old, new = (decode(mc, data) for data in (prior, raw))
    assert old.keys() == new.keys()
    for base, data in old.items():
        expected = bytearray(data)
        expect_fhd(base, expected, new[base], meta)
        assert new[base] == expected, hex(base)


def boot(image, module, card='exfat'):
    from f3_camera_drill import virtual_module
    import camera
    c = camera.Camera(file=str(image), card=card, verbose=False)
    if module:
        virtual_module(c, module)
    c.boot()
    c.settings()
    c.card_in()
    c.liveview()
    c.run(1000)
    c.skip(0xf479c, 'settings flash', ret=1)
    c.skip(0x2866c, 'UI acknowledgement', ret=0)
    c.call_gui(0x15960c)
    c.call_gui(0x15d950)
    c.w32(0xc09bc0dc, 0xc09b8088)
    c.w32(0xc09c306c, 1)
    c.w32(0xc09c3038, 1)
    c.call_gui(0x15b748)
    assert c.ready and not c.errors and c.r32(0xc14c21e0) == int(bool(module))
    return c


def configure(c, k, desc, original=False, uhd=False):
    fmt, fps, sub, stock, target = MODES[k]
    rate = stock if original or (k == 0 and not uhd) else target
    assert c.call_gui(0x1597ec, 0x66, k) == 1
    c.call_gui(0x15db34, 0x66, k, 0)
    c.run(100)
    assert c.call_gui(0x15728c, 0x66) == k
    assert (c.r32(0xc14010ac), c.r32(FPS), c.r8(SUB)) == (fmt, fps, sub)
    assert c.call_gui(0x87ae0, fmt) == stock and c.call_gui(0x11b1c0, fmt) == rate
    c.w32(MODE, 1)
    assert c.call_gui(0xfe9bc, desc) == 1 and c.r32(desc+0xd0) == rate
    assert c.call_gui(0x32c3f4, desc) == 1 and c.r32(CONTROL+0x34) == rate
    assert c.r32(0xc14091bc) == rate*125
    return rate


def check_capacity(c, k, p, rate):
    fmt = MODES[k][0]
    free = c.r32(FREE)
    c.w32(FREE, GIB)
    c.call_gui(0x7fba0, p)
    sec = c.r32(p)
    original = c.call_gui(0x85fc0, fmt, GIB, 0)
    seen = []
    for pc in (0x86154, 0x87540):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = lambda m: seen.append((m.r[15], m.r[0]))
    c.call_gui(0x8612c)
    c.call_gui(0x874e8, 304)
    for pc in (0x86154, 0x87540):
        del c.code_hooks[pc]
    assert seen[0] == (0x86154, sec) and len(seen) == 2 and seen[1][0] == 0x87540
    if fmt == 0x50 and rate != MODES[k][3]:
        assert (original, sec, seen[1][1]) == ((304, 142, 571) if k == 5 else (562, 283, 1137))
    elif k == 0 and rate == 100000:
        assert (original, sec, seen[1][1]) == (112, 85, 342), (original, sec, seen[1][1])
    else:
        # Allocation rounding differs between FAT32 and exFAT, e.g. 720p30.
        assert original == sec > 0 and seen[1][1] == c.call_gui(0x85fc0, fmt, 0x3ff000, 0)
    c.w32(MODE, 0)
    c.call_gui(0x7fba0, p)
    assert c.r32(p) == c.call_gui(0x8747c, fmt, GIB, 0)
    c.w32(FREE, free)
    return dict(menu=k, kbps=rate, bytes_per_second=rate*125, seconds=sec, stock_seconds=original, segment=seen[1][1])


def check_boundaries(c, k):
    fmt, fps, sub, _, rate = MODES[k]
    dimensions = 0x08700f00 if k == 0 else 0x04380780
    # Reference: change only the answer to the original size routine's rate query in RAM.
    def reference_rate(m):
        assert m.r32(m.r[13]+4) == dimensions
        m.r[0] = rate

    def observe(m):
        requests.append((m.r32(m.r[13]+4), m.r[0]))

    tail = tn.FHD_SYMS['bytes_tail']
    assert tail not in c.code_hooks and not c.r8(SPECIAL)
    audio = c.r8(0xc14c76c5)
    checks = 0
    for flag in (0, 1):
        c.w8(0xc14c76c5, flag)
        for space in (0, 4096, 8192, GIB, 0x3ff000):
            c.code_hooks[tail] = reference_rate
            try:
                ref = c.call_gui(0x85fc0, fmt, space, 0)
            finally:
                del c.code_hooks[tail]
            requests = []
            c.code_hooks[tail] = observe
            try:
                got = c.call_gui(TARGETS['fhd_seconds'], fmt, space, 0)
            finally:
                del c.code_hooks[tail]
            assert requests == [(dimensions, rate)], (k, requests)
            assert got == ref, (k, flag, space, got, ref)
            checks += 1
    c.w8(0xc14c76c5, audio)
    for special, f, s in ((1, fps, sub), (2, fps, sub), (0, fps, 11), (0, fps % 3 + 1, sub),
                          (0, 1, 7 if k == 0 else 1)):
        c.w8(SPECIAL, special)
        c.w32(FPS, f)
        c.w8(SUB, s)
        assert c.call_gui(0x11b1c0, fmt) == c.call_gui(0x87ae0, fmt)
        assert c.call_gui(TARGETS['fhd_seconds'], fmt, GIB, 0) == c.call_gui(0x85fc0, fmt, GIB, 0)
        checks += 1
    c.w8(SPECIAL, 0)
    c.w32(FPS, fps)
    c.w8(SUB, sub)
    return checks


def modes(image, module, card, uhd):
    c = boot(image, module, card)
    desc, p = c.alloc(0x500), c.alloc(8)
    checks, rows = 0, []
    for k in (*MODES, 5, 0):
        rate = configure(c, k, desc, uhd=uhd)
        rows.append(check_capacity(c, k, p, rate))
        if rate != MODES[k][3] and len(rows) <= len(MODES):
            checks += check_boundaries(c, k)
        assert not c.errors
    assert rows[-2] == next(row for row in rows if row['menu'] == 5) and rows[-1] == rows[0]
    print('[PASS] Menu, descriptor, control, byte rate, capacity and fallbacks:', card, 'module:', bool(module))
    return dict(modes=rows, boundary_checks=checks)


def encoder(image, module, k, original=False, uhd=False):
    # Cold boot per mode: the model has no hardware completion to release the encoder.
    c = boot(image, module)
    rate = configure(c, k, c.alloc(0x500), original, uhd)
    received = []

    def capture(m):
        received.append(m.r32(m.r[1]+8))
        m.r[0] = 0
        return True

    c.skip(0x40cba0, 'encoder device initialization', ret=0)
    c.hooks[0x40d130] = capture
    assert c.call_gui(0x32ce4c, CONTROL, limit=500) == 0
    assert received == [rate] and not c.errors
    print('[PASS] Encoder configuration:', c.sha[:8], 'module:', bool(module), 'menu:', k, 'kbps:', rate)
    return received[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'prior', 'module'):
        ap.add_argument('--'+name, type=Path, required=True)
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/p) for p in ('tools', 'tests', 'sim'))
    import m1codec as mc
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    image, module = args.out/meta['image'], args.module.read_bytes()
    check_image(mc, args.prior.read_bytes(), image.read_bytes(), meta)
    uhd = bool(meta.get('uhd_bytes'))
    report = dict(model=__doc__, firmware=meta['sha256'], prior=tn.V61_IMAGE, module=tn.sha(module),
                  encoder='Configuration at 0x40d130; device init and hardware endpoint modelled, no MP4')
    for name, mod in (('standalone', None), ('paired', module)):
        report[name] = {}
        for card in ('exfat', 'fat32'):
            report[name][card] = modes(image, mod, card, uhd)
            gc.collect()
        rates = report[name]['encoder_kbps'] = {}
        for k in (0, 5, 6, 7):
            rates[k] = encoder(image, mod, k, uhd=uhd)
            gc.collect()
    report['prior_encoder_kbps'] = {k: encoder(args.prior, None, k, True) for k in (0, 5, 6, 7)}
    (args.out/'fhd.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
