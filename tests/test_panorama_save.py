"""ARM panorama packaging, virtual card and playback. Sensor, stitch and JPEG hardware are simulated."""
import argparse
import gc
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile

from PIL import Image

import test_play_geometry as play


def capture(image, module, card, large, direction):
    import cardread
    import test_photo
    reader = cardread.Fat32Reader if card == 'fat32' else cardread.ExFatReader
    c = play.fw.boot(image, module, card)
    c.skip(0x2e5f4, 'settings flash')
    c.call_gui(0x14e3bc, c.block(0x200c0, c.block(5, 0, 0, 0, 0)))
    c.run(600)
    assert c.r32(0xc09c3038) == 5 and c.r32(c.r32(0xc09bc0dc)) == 0x2100
    before = reader(c.disk).tree()
    c.write_bytes(0xc14c7b4d, b'YDXJ')  # DCF prefix, as in upstream sim/fs_append.py
    c.w8(0xc14e11c2, large)
    c.w8(0xc1401143, direction)
    length = 7440 * (1 + large)
    main = (length, 1280) if direction <= 2 else (1680, length)
    seen = []

    def skip_sensor(m):
        m.r[15] = 0x7f540
        return False

    def stitched(m):
        m.w32(m.r[13]+0x324, main[0])
        m.w32(m.r[13]+0x328, main[1])
        m.r[15] = 0x7f87c
        return False

    def saved(m):
        m.r[15] = 0x7fa00  # skip post-shot hardware teardown
        return False

    collect = c.hooks[0x2c45dc]

    def encode(m):
        # Substitute decodable JPEGs at hardware completion, not in the MPF or file system.
        q = m.r[0]
        done = collect(m)
        if done and m.r32(q) == 1:
            buf, dims, result = (m.r32(q+i) for i in (8, 12, 20))
            size = (m.r32(dims), m.r32(dims+4))
            if size in (main, play.MPF, (160, 120)):
                seen.append(size)
                color = 'green' if size == main else 'red'
                with Image.new('RGB', size, color) as frame:
                    data = b'\xff\xd8' + test_photo.strip_app0(test_photo.jpeg(frame))
                assert len(data) <= m.r32(result+8)
                m.write_bytes(m.r32(buf), data)
                m.w32(result+8, len(data))
        return done

    c.hooks.update({0x7f494: skip_sensor, 0x7f55c: stitched, 0x7f8a8: saved, 0x2c45dc: encode})
    c.call_gui(0x7f2e8, c.alloc(0x100), limit=3500)
    c.run(800)
    assert not c.errors and seen == [play.MPF, main, (160, 120)], (c.errors, seen)
    disk = reader(c.disk)
    files = disk.tree()
    assert not disk.problems, disk.problems
    name, = [s for s in files.keys()-before.keys() if s.endswith('.JPG')]
    if module:
        assert disk.read(files['/M1PLUS.BIN']) == module
    else:
        assert '/M1PLUS.BIN' not in before and '/M1PLUS.BIN' not in files
        assert c.r32(0xc14c21e0) == 0
    return main, disk.read(files[name])


def check_file(data, main):
    # Validate both images as indexed by the firmware, not by searching for the next SOI.
    p = data.index(b'MPF\0')+4
    assert data[p-8:p-6] == b'\xff\xe2' and data[p:p+4] == b'II*\0'
    ifd = p + struct.unpack_from('<I', data, p+4)[0]
    fields = {tag: val for tag, _, _, val in struct.iter_unpack('<HHII', data[ifd+2:ifd+38])}
    assert fields[0xb001] == 2
    end = 0
    for i, size in enumerate((main, play.MPF)):
        n, offset = struct.unpack_from('<II', data, p+fields[0xb002]+i*16+4)
        start = p+offset if offset else 0
        assert start == end and data[start:start+2] == b'\xff\xd8'
        end = start+n
        assert data[end-2:end] == b'\xff\xd9'
        with Image.open(io.BytesIO(data[start:end])) as photo:
            assert photo.size == size, (photo.size, size)
            r, g, _ = photo.getpixel((size[0]//2, size[1]//2))
            assert (g > r) == (i == 0)
    assert end == len(data)


def run(args, path):
    prior, fixed = args.prior.read_bytes(), args.module.read_bytes()
    assert play.guard.rebuild(prior) == fixed
    old = play.loader(play.fw.boot(args.image, prior), prior)
    gc.collect()
    new = play.loader(play.fw.boot(args.image, fixed), fixed)
    gc.collect()
    for i, mod in enumerate((None, prior, fixed, fixed)):
        card = ('exfat', 'fat32')[i % 2]
        size, data = capture(args.image, mod, card, i % 2, i+1)
        gc.collect()
        check_file(data, size)
        path.write_bytes(data)
        row = dict(card=card, writer=['none', 'prior', 'fixed', 'fixed'][i], main=size,
                   embedded=play.MPF, file_bytes=len(data), direction=i+1)
        for mode in play.VIEWS:
            baseline = play.view(path, None, mode)
            before = play.view(path, old, mode)
            after = play.view(path, new, mode)
            assert baseline['decoded'] == list(size) and after == baseline, (size, baseline, after)
            assert before['decoded'] == list(play.MPF) and before['scaled'] != after['scaled'], before
            row[mode] = dict(prior=before, fixed=after)
        print('[PASS]', card, size, row['writer'], len(data))
        yield row
        gc.collect()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'image', 'prior', 'module', 'report'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/p) for p in ('tools', 'tests', 'sim'))
    report = {key: hashlib.sha256(getattr(args, key).read_bytes()).hexdigest()
              for key in ('image', 'prior', 'module')}
    with tempfile.TemporaryDirectory() as tmp:
        report.update(scope=__doc__, cases=list(run(args, Path(tmp)/'pano.jpg')))
    args.report.write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
