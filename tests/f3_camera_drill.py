"""Run the packaged MAIN on the upstream RTOS model, with in-memory SD cards.

The firmware mounts the card, checks the optional M1PLUS, schedules its tasks
and saves mock JPEGs. Sensors, optics and peripherals are still models.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from test_isp_f3 import build, decode, inputs


def virtual_module(c, contents, name='M1PLUS.BIN'):
    fs = c.fs
    clusters = fs.addfile(fs.root, name, len(contents))
    fs.flush([fs.root, *c.dirs.values()])
    n = fs.spc*512
    for i, cluster in enumerate(clusters):
        c.disk.put(fs.c2l(cluster), contents[i*n:(i+1)*n])


def run(image, manifest, segs, card, module, expected, shots):
    import camera
    import cardread
    c = camera.Camera(file=str(image), card=card, verbose=False)
    assert c.sha == manifest['sha256']
    for va, data in segs.items():
        assert c.read_bytes(va, len(data)) == data, hex(va)
    if module:
        virtual_module(c, module)
    reader = cardread.ExFatReader if card == 'exfat' else cardread.Fat32Reader
    before = reader(c.disk).tree()
    counts, tasks = Counter(), set()
    points = {manifest['symbols'][name]: name for _, _, name in build.HOOKS.values()}

    def hit(m):
        pc = m.r[15]
        counts[pc] += 1
        if pc in points:
            tasks.add(m.r32(m.r32(camera.CUR) + 0x14))

    for pc in (*points, 0x91b95c, 0xc1632604):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = hit
    c.boot()
    assert c.ready and c.switches and not c.errors
    c.settings()
    c.card_in()
    c.liveview()
    c.run(900)
    assert counts[0x91b95c] == 1 and counts[0xc1632604] == int(expected), counts
    assert c.r32(0xc14c21e0) == int(expected)
    assert c.r32(0x262d4) == (0xeb0b7cd0 if expected else 0xeb23d561)
    for _ in range(shots):
        start = counts.copy()
        c.gui(0x7d09c, c.block(0, 0, 0))
        c.run(700)
        c.gui(0x7d14c, c.block(0, 0, 0, 0))
        c.after(150, lambda m: m.gui(0x7d198, m.block(0, 0, 0, 0)))
        c.run(4800)
        assert not c.errors and not c.r32(0xc1513908) and not c.r32(0xc14098a0), c.errors
        assert all(counts[k] > start[k] for k in points), counts
    r = reader(c.disk)
    after = r.tree()
    assert not r.problems and all(after[p]['size'] == v['size'] for p, v in before.items()), r.problems
    if module:
        assert r.read(after['/M1PLUS.BIN']) == module
    pictures = [r.read(after[p]) for p in after.keys()-before.keys() if p.upper().endswith('.JPG')]
    assert len(pictures) == shots and all(d.startswith(b'\xff\xd8') and d.endswith(b'\xff\xd9') for d in pictures)
    # Each caller that ran the new ISP code must have stack space left. The
    # RAM model paints task stacks at creation; this is not a hardware bound.
    stacks = c.stacks()
    spare = {hex(t): stacks[t][1]-stacks[t][0] for t in tasks}
    assert spare and min(spare.values()) > 0, spare
    assert c.read_bytes(build.AREA, manifest['size']) == segs[0x43f800][build.AREA-0x43f800:][:manifest['size']]
    return dict(card=card, module_entry=counts[0xc1632604], switches=c.switches, shots=len(pictures),
                calls={name: counts[k] for k, name in points.items()}, stack_bytes_left=spare)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'v37-dir'):
        ap.add_argument('--'+name, type=Path, required=True)
    ap.add_argument('--full', action='store_true')
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions are required')
    upstream, out, v37 = args.upstream.resolve(), args.out.resolve(), args.v37_dir.resolve()
    sys.path[:0] = [str(upstream/'sim'), str(upstream/'tools')]
    import m1codec as mc
    image, raw, _, manifest = inputs(mc, upstream, out, args.full)
    segs = decode(mc, raw)
    trial, normal = [(p/'build/M1PLUS.BIN').read_bytes() for p in (v37, v37/'qa/standard')]
    assert (build.sha(trial), build.sha(normal)) == build.V37
    broken = normal[:-1]+bytes([normal[-1] ^ 1])
    results = {}
    for label, card, module, expected in [('no_module', 'exfat', None, False),
                                           ('corrupt_module', 'fat32', broken, False),
                                           ('v37_standard', 'exfat', normal, True),
                                           ('v37_trial', 'fat32', trial, True)]:
        results[label] = run(image, manifest, segs, card, module, expected, 2)
        print('[PASS]', label, results[label], flush=True)
    report = dict(sha256=build.sha(raw), model='RTOS; synthetic peripherals and JPEG data', tests=results)
    (out/'camera_drill.json').write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
