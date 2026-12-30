"""Compare ARM peak masks on matched V56 and V57 pairs, not elapsed emulator time."""
import argparse
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import test_soft_peak as t


def render(frame, mag, dx, dy, height, level, measured):
    case = t.SoftPeak()
    case.setUp()
    case.put(t.SYMS['sp_on'], 1)
    case.put(t.SYMS['sp_level'], level)
    case.put(0xc1514764, mag)
    case.put(t.VIEW+0xa4, (14 << 16) | height)
    for offset, v in ((0xa8, dx), (0xac, dy), (0x84, max(0, 360*1024-320*dx)),
                      (0x88, 240*1024-240*dy)):
        case.put(t.VIEW+offset, v)
    case.u.mem_write(t.FRAME, frame)
    reads = instructions = 0

    def mem(u, access, addr, size, value, data):
        nonlocal reads
        assert access == t.uc.UC_MEM_READ and t.FRAME <= addr <= t.FRAME+len(frame)-4
        assert size == 4 and not addr % 4
        reads += 1

    def block(u, addr, size, data):
        nonlocal instructions
        instructions += size//4

    case.u.hook_add(t.uc.UC_HOOK_MEM_READ | t.uc.UC_HOOK_MEM_WRITE, mem,
                    begin=t.FRAME, end=t.FRAME+0xa9000-1)
    if measured:
        case.u.hook_add(t.uc.UC_HOOK_BLOCK, block)
    mask = case.screen().tobytes()
    assert case.val('sp_state') == 0 and reads
    return dict(marks=case.val('sp_marks'), mask=hashlib.sha256(mask).hexdigest(),
                reads=reads, instructions=instructions)


def run(fw, module, syms, frame, chart):
    with patch.multiple(t, FW=fw, MODULE=module, SYMS=syms):
        assert t.TNCS and 'tncs_match' in syms
        modes = [render(frame, m, 1152//(2*m or 1), 1024//(2*m or 1), 481, 2, True)
                 for m in range(6)]
        # Nonuniform data on both sides of every scan-loop boundary, including
        # spans with a bit at index 31 and right-edge supplementary samples.
        edges = {dx: render(chart, 1, dx, 1024, 48, i%5, False)['mask']
                 for i, dx in enumerate((96, 511, 512, 513, 1023, 1024, 1025, 1152,
                                         1535, 1536, 1537, 2047, 2048, 2049, 16384))}
    return dict(module=hashlib.sha256(module).hexdigest(), modes=modes, boundaries=edges)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ('prior', 'prior-module', 'out'):
        parser.add_argument('--'+k, type=Path, required=True)
    a = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Tests require assertions')
    original = a.prior.read_bytes()
    assert t.tn.sha(original) == t.tn.V56_IMAGE
    segments = t.decode(t.mc, original)
    old = t.f2image.Image({k: segments[t.mc.STREAMS[k]['va']] for k in ('text', 'rodata', 'data')})
    frame = t.yuv.words(t.fixture()).tobytes()
    chart = np.random.default_rng(57).integers(0, 256, len(frame), dtype=np.uint8).tobytes()
    before = run(old, a.prior_module.read_bytes(), json.loads(a.prior_module.with_name('symbols.json').read_bytes()), frame, chart)
    after = run(t.FW, t.MODULE, t.SYMS, frame, chart)
    assert before['module'] == '96b7abf9c349efd0a2a76671099ee2bd55094c0f75252583025149b4f11d9c0e'
    assert before['boundaries'] == after['boundaries']
    for m, (x, y) in enumerate(zip(before['modes'], after['modes'])):
        assert (x['mask'], x['marks']) == (y['mask'], y['marks']), m
        assert x['instructions'] > y['instructions'], m
        print('[PASS]', m, x['instructions'], '->', y['instructions'], 'marks', y['marks'])
    report = dict(model='Unicorn ARM basic-block instruction estimate, not CPU time or FPS',
                  firmware=t.IMAGE, prior=t.tn.V56_IMAGE, before=before, after=after)
    (a.out/'peak_bench.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
