"""Offline ARM playback regression. JPEG/scaler requests are observed, not pixels."""
import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import play_geometry as guard
import test_tncs_fhd as fw


MPF = (1440, 1080)
# Width, height, embedded JPEG, expected fast path.
CASES = [(7440, 1280, MPF, False), (14880, 1280, MPF, False),
         (1680, 7440, MPF, False), (1680, 14880, MPF, False),
         (5760, 1080, MPF, False), (4096, 1280, MPF, False),
         (1680, 4096, MPF, False), (4096, 1280, None, False),
         (5184, 2168, (1440, 600), False), (5184, 3888, MPF, True),
         (5184, 3456, (1440, 960), True), (3840, 2160, (1536, 864), True),
         (3456, 3456, (1080, 1080), False), (3840, 2880, (2048, 1536), False)]
VIEWS = {'first': (0x79764, 0, 0), 'next': (0x79764, 0, 2),
         'info': (0x7a150, 0, 0, (0, 0, 450, 298))}


def loader(camera, image):
    size = guard.END - guard.START
    code = camera.read_bytes(guard.START, size)
    assert code == image[guard.OFFSET:guard.OFFSET+size]
    sites = {a: camera.r32(a) for a in (0x7647c, 0x78c68, 0x796f4, 0x79820, 0x7a0d4, 0x7b88c)}
    # The playback task runs in its own emulator. Carry over installed call
    # sites and rotation flags from the booted camera, not just the MPF stub.
    for a in (0x78c20, 0x78ddc, 0x78dec, 0x795d4, 0x795e8, 0x795fc, 0x7978c,
              0x79858, 0x7986c, 0x798c4, 0x799e8, 0x79e10, 0x79e1c, 0x79f18,
              0x79f4c, 0x7a184, 0x7a2a4, 0x7a2b0, 0x7a7c4, 0x7a994, 0x7aeb4, 0x7b414, 0x7b420,
              0x7b4cc, 0x7b53c, 0x7b63c, 0x7b648, 0x7b764, 0x7b76c, 0x7b820, 0x7b8d0, 0x7b8dc, 0x7bf70,
              0x7ba5c, 0x7ba68, 0x7bc08, 0x7bcc4, 0x7bcd0, 0x7be14, 0x7be24, 0x7bfa8):
        sites[a] = camera.r32(a)
    assert sites[0x796f4] == 0xebffff2e and sites[0x7a0d4] == 0xebfffcb6

    def apply(e):
        e.load(0x15da000, image)
        e.write_bytes(guard.START, code)
        for addr, word in sites.items():
            e.w32(addr, word)
    return apply


def zoom_200(e):
    arg = e.alloc(64)
    for off, size, v in ((0, 4, 0x1850b8), (4, 4, 0), (8, 4, 0), (12, 4, 0),
                         (16, 4, 0x1e002d0), (20, 4, 0), (24, 2, 200), (28, 4, 0)):
        e.wr(arg+off, size, v)
    e.call(0x7b2dc, arg)
    return arg


def touch_zoom(e):
    e.w32(0xc09bc0dc, 0xc09cc7f0)
    e.w32(0xc144b93c, 10)
    e.w32(0xc144b938, 0)
    e.w32(0xc144b940, 0)
    e.w16(0xc144b78c, 200)
    arg = zoom_200(e)
    e.w32(arg, 0x18090c)
    return arg


def view(path, setup, kind, zoom=False):
    import job
    j = job.Job(str(path), setup).run(*VIEWS[kind])
    assert not j.err and not j.fs.errors and j.scale and j.shown, (kind, j.err, j.fs.errors)
    assert j.msg == [(0x1850b8, [1, 0])] and len(j.dec) == 1
    r = dict(decoded=[j.dec[0]['w'], j.dec[0]['h']], scaled=[s[8:12] for s in j.scale],
             rectangle=j.shown[0][1])
    if zoom:
        zoom_200(j.e)
        assert not j.fs.errors and len(j.msg) == 2
        r['zoom'] = dict(decoded=[[d['w'], d['h']] for d in j.dec[1:]], status=j.msg[-1][1][0])
    return r


def check(path, before, after):
    import test_photo
    reports = []
    for w, h, second, fast in CASES:
        # Solid images avoid allocating three full-size coordinate grids.
        with patch.object(test_photo, 'pic', lambda x, y, *args: Image.new('RGB', (x, y), 'white')):
            test_photo.m1(str(path), w, h, second=second, noise=0)
        row = dict(main=[w, h], embedded=second, fast=fast)
        for kind in VIEWS:
            zoom = kind == 'next' and (w, h) in [(5184, 3888), (7440, 1280), (1680, 14880)]
            stock = view(path, None, kind, zoom)
            fixed = view(path, after, kind, zoom)
            assert stock['decoded'] == [w, h], (row, kind, stock)
            assert fixed['decoded'] == (list(second) if fast else [w, h]), (row, kind, fixed)
            assert all(fixed[k] == stock[k] for k in ('scaled', 'rectangle')), (row, kind, stock, fixed)
            if zoom:
                assert fixed['zoom'] == stock['zoom'], (row, stock, fixed)
                assert fixed['zoom'] == dict(decoded=[[w, h]], status=1), (row, fixed)
            row[kind] = fixed
            if (w, h) in [(7440, 1280), (1680, 14880), (4096, 1280)] and second:
                previous = view(path, before, kind)
                assert previous['decoded'] == list(second) and previous['scaled'] != stock['scaled']
                row['old_'+kind] = previous
        reports.append(row)
        gc.collect()
    return reports


@unittest.skipUnless(os.getenv('M1_VIDEO_IMAGE') and os.getenv('M1_PEAK_BUILD'), 'requires V61 pair')
class Playback(unittest.TestCase):
    def test_pan_after_turn(self):
        import job
        import test_photo
        build = Path(os.environ['M1_PEAK_BUILD'])
        symbols = json.loads((build/'symbols.json').read_bytes())
        module = (build/'M1PLUS.BIN').read_bytes()
        c = fw.boot(Path(os.environ['M1_VIDEO_IMAGE']), module)
        self.assertEqual(c.r8(symbols['play_ready']), 1)
        self.assertEqual(c.r32(0xc09ccc04), symbols['album_wheel'])
        self.assertEqual(c.r32(0xc09ccc1c), 0x185130)
        self.assertEqual(c.r8(0x416d64dc), 0)
        self.assertEqual(c.r32(0x7a7c4), 0xe041b005)
        self.assertEqual(c.r32(0x7aeb4), 0xe041a005)
        for site, stock in ((0x183fc4, 0x1bfffdb3), (0x184f30, 0xebfffd38),
                            (0x38050, 0xe92d4010), (0x78c68, 0xebffaf59)):
            self.assertEqual(c.r32(site), stock)
        setup = loader(c, module)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'vertical.jpg')
            # Native scaler rotation codes: 6 -> 1, 8 -> 2, 3 -> 3.
            for orient, enabled, hdmi, rotation in ((6,0,0,1), (6,1,0,0), (8,1,0,0), (8,0,0,2),
                                                     (6,1,1,1), (1,1,0,0), (3,1,0,3)):
                with self.subTest(orient=orient, enabled=enabled, hdmi=hdmi):
                    test_photo.m1(path, w=1600, h=1200, orient=orient, noise=0)
                    j = job.Job(path, setup)
                    e = j.e
                    e.w32(symbols['portrait_on'], enabled)
                    e.wr(0xc150b2bc, 1, hdmi)
                    e.hooks[0x125ebc] = lambda cpu: self.fail('unexpected sensor read')
                    j.run()
                    self.assertFalse(j.err)
                    rect = [40, 0, 678, 479] if rotation in (0, 3) else [180, 0, 539, 479]
                    self.assertEqual(j.shown[0][1], rect)
                    arg = touch_zoom(e)
                    decodes = len(j.dec)
                    self.assertEqual(e.r32(0xc1419c08), rotation)
                    self.assertEqual(j.msg[-1][1][0], 1)
                    for x, y in ((32, 18), (-36, -24), (640, 640), (-640, 640),
                                 (-640, -640), (640, -640), (0, 0)):
                        prev = j.scale[-1][6:8]
                        before = (len(j.scale), len(j.msg))
                        e.w16(arg+4, x & 65535)
                        e.w16(arg+6, y & 65535)
                        e.call(e.r32(0x7bf70), arg)
                        self.assertEqual(len(j.dec), decodes)
                        self.assertEqual((len(j.scale), len(j.msg)), (before[0]+1, before[1]+1))
                        self.assertEqual(j.msg[-1][1][0], 1)
                        w, h, cw, ch, left, top = j.scale[-1][2:8]
                        self.assertLessEqual(left+cw, w)
                        self.assertLessEqual(top+ch, h)
                        self.assertEqual(j.scale[-1][8:12], [720, 480, 0, 0])
                        if abs(x) in (32, 36):
                            self.assertNotEqual(j.scale[-1][6:8], prev)
                        self.assertEqual(e.r32(0xc1419c08), rotation)
                        self.assertFalse(j.fs.errors)

    def test_interleaved_preview(self):
        import job
        import test_photo
        build = Path(os.environ['M1_PEAK_BUILD'])
        module = (build/'M1PLUS.BIN').read_bytes()
        c = fw.boot(Path(os.environ['M1_VIDEO_IMAGE']), module)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'fourthree.jpg')
            with patch.object(test_photo, 'pic', lambda x, y, *args: Image.new('RGB', (x, y), 'white')):
                test_photo.m1(path, 5184, 3888, second=MPF, noise=0)
            j = job.Job(path, loader(c, module)).run()
            e = j.e
            arg = touch_zoom(e)
            self.assertEqual(j.msg[-1][1][0], 1)
            for site, value, ratio in ((0x7bf70, 40 | 50 << 16, 200), (0x7b764, 300, 300)):
                # A delayed FIT overwrites the main JPEG in shared decoder RAM.
                j.run()
                self.assertFalse(j.err)
                self.assertEqual((j.dec[-1]['w'], j.dec[-1]['h']), MPF)
                count = len(j.dec)
                e.w32(arg+4, value)
                e.call(e.r32(site), arg)
                self.assertEqual(len(j.dec), count+1)
                self.assertEqual([j.dec[-1]['w'], j.dec[-1]['h']], [5184,3888])
                self.assertEqual(j.scale[-1][2:4], [5184,3888])
                cb, reply = j.msg[-1]
                self.assertEqual((cb, len(reply), reply[0], reply[2]), (0x18090c, 3, 1, ratio))
                e.w16(0xc144b78c, ratio)
                e.w32(arg+4, 24)
                e.call(e.r32(0x7bf70), arg)
                self.assertEqual(len(j.dec), count+1)
                self.assertEqual(j.msg[-1][1][0], 1)
            before = len(j.dec), len(j.scale)
            for page, idx in ((0xc09cc7f0, 1), (0xc09b8088, 0)):
                e.w32(0xc09bc0dc, page)
                e.w32(0xc144b938, idx)
                e.call(e.r32(0x7bf70), arg)
                self.assertEqual(j.msg[-1], (0x18090c, [6,0,0]))
                self.assertEqual((len(j.dec), len(j.scale)), before)
            self.assertFalse(j.fs.errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'image', 'prior', 'module', 'report'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/p) for p in ('tools', 'tests', 'sim'))
    original, fixed = args.prior.read_bytes(), args.module.read_bytes()
    assert guard.rebuild(original) == fixed
    allowed = {20, 0x793c4-guard.START+guard.OFFSET, 0x79480-guard.START+guard.OFFSET}
    allowed.update(range(guard.OFFSET+guard.CODE-guard.START, guard.OFFSET+guard.END-guard.START, 4))
    changed = [i for i in range(0, len(fixed), 4) if original[i:i+4] != fixed[i:i+4]]
    assert len(fixed) == len(original) and set(changed) <= allowed
    for off in (guard.OFFSET, guard.OFFSET+guard.END-guard.START-1):
        bad = bytearray(original)
        bad[off] ^= 1
        try:
            guard.install(bad)
        except ValueError:
            continue
        raise AssertionError('Unrecognized template accepted')
    before = loader(fw.boot(args.image, original), original)
    gc.collect()
    after = loader(fw.boot(args.image, fixed), fixed)
    gc.collect()
    with tempfile.TemporaryDirectory() as directory:
        rows = check(Path(directory)/'pano.jpg', before, after)
    result = dict(scope=__doc__, image=hashlib.sha256(args.image.read_bytes()).hexdigest(),
                  original=hashlib.sha256(original).hexdigest(), fixed=hashlib.sha256(fixed).hexdigest(),
                  changed_words=[hex(x) for x in changed], cases=rows)
    args.report.write_text(json.dumps(result, indent=2)+'\n', encoding='utf8')
    print('[PASS]', len(rows), 'files x', len(VIEWS), 'views;', len(changed), 'changed words')


if __name__ == '__main__':
    main()
