"""V61: embedded C template data, GUI callbacks and simulated lens changes. No device I/O."""
import argparse
from collections import Counter
import gc
import json
import os
from pathlib import Path
import sys

from test_tncs_fhd import boot, tn

MODE, STATE, PICK = 0xc09c3038, 0xc1556df0, 0xc14349b0+0x1bc
TABLE, BUTTONS = 0x6e68e4, 0xc1434bcc
LENSES = {'none': (b'', 0, 0, 0), 'third_party': (b'Other MFT', 0, 35, 220),
          'prime': (b'XIAOYI 42.5mm F1.8', 1, 18, 220), 'zoom': (b'XIAOYI 12-40mm F3.5-5.6', 2, 220, 35)}
PATHS = [f'/DCIM/{k:08}.JPG'.encode() for k in range(1, 10)]


def string(c, p):
    return bytes(c.read_bytes(p, 40)).split(b'\0', 1)[0]


def templates(c):
    for p in range(TABLE, TABLE+9*8, 8):
        jpg = bytes(c.read_bytes(c.r32(p), c.r32(p+4)))
        assert jpg.startswith(b'\xff\xd8')
        start = jpg.index(b'{"ExposureMode"')
        raw = jpg[start:jpg.index(b'}', start)+1]
        data = json.loads(raw)
        assert data['Model'] == 'M1' and data['ExposureMode'] == 'Aperture'
        yield raw, round(float(data['FNumber'])*10)


def lens(c, name):
    text, kind, near, far = LENSES[name]
    present = int(bool(text))
    c.w8(0xc09b7eeb, present)
    c.w8(0xc151477d, present)
    c.w32(0xc15147b0, present)
    c.w32(0xc14ac70c, 3*present)
    c.write_bytes(0xc14ac78e, text.ljust(32, b'\0'))
    c.write_bytes(0xc09c1c70, text.ljust(128, b'\0'))
    c.w32(0xc1514798, near)
    c.w32(0xc151479c, far)
    assert c.call_gui(0x14e5c8) == kind and c.call_gui(0x14e6b8) == present


def rejects(c, items, buf):
    results = []
    for raw, _ in items:
        c.write_bytes(buf, raw+b'\0')
        results.append(c.call_gui(0x161b14, buf, 0))
    assert Counter(results) == {13: 6, 14: 3} and not c.errors, (results, c.errors)
    return results


def check(image, module, card, prior=False):
    c = boot(image, module, card)
    items, buf = list(templates(c)), c.alloc(1024)
    lens(c, 'none')
    c.w32(MODE, 7)
    # The previous image can open the template page too. The rejection
    # occurs later, when the native parser validates the selected record.
    if prior:
        assert c.call_gui(0x1613b0) == 0
        return rejects(c, items, buf)
    # Model just the first-use request and async read. Run the actual
    # metadata parser, button setup, selection and setting updates.
    c.skip(0x1890c8, 'first selection UI request (0xe5)')
    reads, writes, selected = [], [], []

    def read(m):
        reads.append(string(m, m.r[0]))
        m.r[0] = 1
        return True

    def prop(m):
        if m.r[0] == 0x14:
            writes.append((m.r[1], m.r[2]))

    c.replace(0x161194, read, 'record template file requests')
    c.code_hooks[0x15dd38] = prop
    c.code_hooks[0x166084] = lambda m: selected.append(string(m, PICK+4))
    event = c.block(0, 0, 0, c.block(0, c.block(0, 0, buf, 0, 1)))
    records = c.alloc(9*48)
    for k, path in enumerate(PATHS):
        c.write_bytes(records+48*k+4, path+b'\0')

    def init(index, count, expected):
        c.call_gui(0x16145c, 2)
        reads.clear()
        c.call_gui(0x161e08, c.block(1, c.block(1, count, records+48*index)))
        default = c.call_gui(0x161cc8)
        if expected is None:
            assert not default and not reads and not string(c, STATE+0x6c)
        else:
            assert default and reads == [PATHS[expected]], (reads, default)
            assert string(c, default+4) == string(c, STATE+0x6c) == PATHS[expected]

    def pick(k):
        writes.clear()
        c.write_bytes(buf, items[k][0]+b'\0')
        c.write_bytes(PICK+4, PATHS[k]+b'\0')
        n = len(selected)
        c.call_gui(0x165fe0, event)
        assert selected[n:] == [PATHS[k]] and string(c, STATE+0x14c) == PATHS[k]
        assert c.r32(STATE+0x178) == buf and not c.errors, c.errors

    report = {}
    for name, (_, kind, near, far) in LENSES.items():
        lens(c, name)
        assert c.call_gui(0x1613b0) == 1
        init(0, 9, 3 if kind == 2 else 0)
        c.call_gui(0x165ce0, 9, records)
        assert [c.r32(BUTTONS+0xb4*k+0xb0) for k in range(9)] == [1]*9
        before = len(selected)
        for k, (_, aperture) in enumerate(items):
            pick(k)
            if near:
                want = max(min(near, far), min(max(near, far), aperture))
                assert writes in ([], [(7, want)]) and c.call_gui(0x156df8, 0x14, 7) == want, (name, k, want, writes)
            else:
                assert not writes
        assert c.call_gui(0x14e5c8) == kind and c.call_gui(0x14e6b8) == int(bool(near))
        lens(c, 'none' if near else 'third_party')
        c.call_gui(0x161edc)
        assert string(c, STATE+0x14c) == PATHS[-1] and c.r32(STATE+0x178) == buf
        c.w8(0xc09b7ee9, 1)
        c.w32(0xc09c1c5c, 1)
        c.call_gui(0x16145c, 3)
        reads.clear()
        c.call_gui(0x12ac10, 0)
        assert reads == PATHS[-1:] and not c.errors, (reads, c.errors)
        report[name] = dict(enabled=9, selected=len(selected)-before, reloaded=reads[0].decode())

    lens(c, 'zoom')
    init(0, 1, 0)
    lens(c, 'none')
    init(3, 1, 3)
    init(0, 0, None)
    pick(4)
    assert not writes
    c.write_bytes(buf, b'{}\0')
    assert c.call_gui(0x161b14, buf, 0) == 1
    assert c.call_gui(0x16159c, c.block(6)) == 2
    lens(c, 'third_party')
    for low, high, expected in ((35, 40, 40), (0, 220, None), (35, 65535, None)):
        c.w32(0xc1514798, low)
        c.w32(0xc151479c, high)
        writes.clear()
        c.write_bytes(buf, items[6][0]+b'\0')
        assert c.call_gui(0x161b14, buf, 1) == 0
        assert writes == ([] if expected is None else [(7, expected)]), writes
    lens(c, 'none')
    c.w32(MODE, 1)
    assert c.call_gui(0x1613b0) == 0
    report['P_lens_errors'] = rejects(c, items, buf)
    report['first_use_requests_modelled'] = c.count[0x1890c8]
    print('[PASS] C templates, fallback, reload, iris, invalid data, P:', card, 'module:', bool(module))
    return report


def screen(image, direction, expected_page):
    os.environ['M1_FIRMWARE'] = str(image)
    import window
    c = window.Camera('CHS', False)
    c.e.w8(0xc09b7eeb, 0)
    c.e.w8(0xc151477d, 0)
    c.e.w32(0xc15147b0, 0)
    c.mode(7)
    for _ in range(5):
        c.step(100)
    assert c.page() == 0 and c.e.r32(MODE) == 7
    assert c.e.call(0x14e6b8) == 0 and c.e.call(0x1613b0) == 1
    c.flick(direction)
    for _ in range(6):
        c.step(100)
    assert c.page() == expected_page and not c.trouble, (c.page(), c.trouble)
    assert c.e.call(0x14e6b8) == 0
    return hex(c.page())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'prior', 'module'):
        ap.add_argument('--'+name, type=Path, required=True)
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream.resolve()/p) for p in ('tools', 'tests', 'sim'))
    out = args.out.resolve()
    meta = json.loads((out/'build/manifest.json').read_bytes())
    image, module = out/meta['image'], args.module.read_bytes()
    assert tn.sha(args.prior.read_bytes()) == tn.BURST_IMAGE
    assert tn.sha(image.read_bytes()) == meta['sha256'] and meta['c_lens_bytes']
    report = dict(model=__doc__, firmware=meta['sha256'], module=tn.sha(module), prior=tn.BURST_IMAGE,
                  simulated='Lens state, card paths, asynchronous read, first-use request 0x1890c8; no physical iris')
    report['prior_no_lens'] = check(args.prior, None, 'exfat', True)
    gc.collect()
    for key, mod in (('standalone', None), ('paired', module)):
        report[key] = {}
        for card in ('exfat', 'fat32'):
            report[key][card] = check(image, mod, card)
            gc.collect()
    report['swipe_page'] = screen(image, 'left', 0x2300)
    report['menu_page'] = screen(image, 'right', 0x0b00)
    print('[PASS] C mode template and menu swipes:', report['swipe_page'], report['menu_page'])
    (out/'c_lens.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
