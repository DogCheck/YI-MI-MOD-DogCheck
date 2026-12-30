"""Replay AE changes in packaged V56/V57 MAIN and exercise native shutter paths."""
import argparse
import json
from pathlib import Path

import build_tncs as tn
import m1codec as mc
import test_isp_gain as gain
import test_lut_isp as hw
import tncs_adapter


def transitions(old, new, sym):
    sample = sym['live_sample']
    examples = {}
    single = multi = 0
    points = [(pc, gain.READS[:i+1].count(pc)) for i, pc in enumerate(gain.READS)]
    points.append((0x3d6cc0, 1))
    for start, end in ((100, 1600), (1600, 100), (200, 201), (401, 400), (800, 801), (3200, 3199)):
        base = old.run(start)
        assert tuple(old.reads) == gain.READS
        stable = new.run(start)
        assert new.reads == [sample] and gain.word(stable) == gain.word(base)
        assert len(stable[1]) == len(base[1])-3
        if start in (100, 1600):
            bad = gain.word(old.run(start, [(0x3e0fac, 1, end)]))
            assert bad == (0xff0030 if start == 100 else 0x20)
            assert bad not in (gain.word(base), gain.word(old.run(end)))
            examples[f'{start}->{end}'] = dict(mixed=hex(bad), fixed=hex(gain.word(stable)))
        # Gamma is different between releases. Compare the entire ordered
        # sequence, including the DMA hand-off, to V57 at a stable gain.
        for pc, n in points:
            result = new.run(start, [(pc, n, end)])
            assert new.reads == [sample] and result == stable, (start, end, hex(pc), n, new.reads)
            single += 1
        next_pass = new.run()
        assert new.reads == [sample] and next_pass == new.run(end)
        sequence = [(0x3e17fc, 1, end), (0x3e0fac, 1, 750), (0x3e177c, 2, end)]
        assert new.run(start, sequence) == stable and new.reads == [sample]
        multi += 1
    print('[PASS] AE gain changes:', single, multi, examples)
    return dict(examples=examples, single_changes=single, multiple_changes=multi,
                next_pass=multi, old_reads=len(gain.READS), new_reads=1)


def scope(old, new, sym):
    bypass = [dict(kind=1, channel=1), dict(kind=3), dict(channel=1), dict(movie=1),
              dict(scene=5), dict(mode=1), dict(mode=0x18), dict(mode=0x26), dict(mode=0x31)]
    for pc in (gain.CONFIG, 0x3d8114):
        for kw in bypass:
            before = old.run(750, pc=pc, **kw)
            after = new.run(750, pc=pc, **kw)
            assert new.reads == old.reads, (hex(pc), kw, new.reads, old.reads)
            assert before[0] == after[0] and before[1] == after[1], (hex(pc), kw)
        for mode in (0, *range(0x27, 0x31)):
            target = sym['live_sample' if pc == gain.CONFIG else 'release_sample']
            stable = new.run(1600, pc=pc, mode=mode)
            assert new.run(1600, [(0x3e0fac, 1, 100)], pc=pc, mode=mode) == stable
            assert new.reads == [target], (hex(pc), mode, new.reads)
    print('[PASS] Snapshot limited to TNCS live configurations')
    return dict(targets=22, bypass=2*len(bypass))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('image', 'prior', 'out', 'module'):
        parser.add_argument('--'+arg, type=Path, required=True)
    a = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Tests require assertions')
    meta = json.loads((a.image.parent/'build/manifest.json').read_bytes())
    sym = meta['symbols']
    assert tn.sha(a.image.read_bytes()) == meta['sha256'] == tncs_adapter.IMAGE
    assert tn.sha(a.prior.read_bytes()) == tn.V56_IMAGE
    old, new = (gain.Probe(hw, gain.isp.decode(mc, f.read_bytes())) for f in (a.prior, a.image))
    report = dict(model='Emulated ARM register writes with synthetic AE changes, no sensor DMA or pixels',
                  firmware=meta['sha256'], module=tn.sha(a.module.read_bytes()),
                  transitions=transitions(old, new, sym), scope=scope(old, new, sym),
                  partial=gain.check_partial(old, new, sym['release_sample']))
    report['shutter'] = {'V56': gain.shutter_cycles(a.prior, tn.V56_IMAGE, False),
                         'V57': gain.shutter_cycles(a.image, meta['sha256'], True),
                         'V57_module': gain.shutter_cycles(a.image, meta['sha256'], True, a.module)}
    (a.out/'gain_drill.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
