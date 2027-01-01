"""Offline AcqMov regression on packaged V59 and later images. No sensor or encoded pixels."""
import argparse
import json
from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import build_tncs as tn
import test_isp_gain as gain
import tncs_adapter

PROVIDERS = {0: 6, 2: 5, 3: 4, 5: 9, 6: 8, 7: 7}
ENTRIES = ((0x358708, 0x358728), (0x35872c, 0x358754))
GAINS = (100, 160, 200, 201, 250, 320, 399, 400, 401, 800, 3199, 3200, 6400)


def compare(old, new, meta):
    monitor_nr = bool(meta.get('monitor_nr'))
    assert old.keys() == new.keys()
    for base, data in old.items():
        expected = bytearray(data)
        if base == 0x2000:
            assert tn.word(data, 0x3d6cb8) == 0xeb001948
            struct.pack_into('<I', expected, 0x3d6cb8-base, 0xeb000000 | ((tn.MOVIE_START-0x3d6cc0) >> 2))
        elif base == 0x43f800:
            pos = tn.MOVIE_START-base
            if monitor_nr:
                slot = slice(tn.UI_START-base, tn.AWB_START-base)
                assert tn.sha(data[slot]) == tn.V59_UI and tn.sha(new[base][slot]) == tn.V61_UI
                expected[slot] = new[base][slot]
                struct.pack_into('<7I', expected, pos, 0xe3560003, 0x0aeabcdf, 0xe3560000,
                                 0x05d50148, 0x03500000, 0x0aeabcdb, 0xeaead622)
            else:
                struct.pack_into('<3I', expected, pos, 0xe3560003, 0x0aeabcdf, 0xeaead626)
        if meta.get('fhd_bytes'):
            from test_tncs_fhd import expect_fhd
            expect_fhd(base, expected, new[base], meta)
        assert new[base] == expected, hex(base)
    print('[PASS] Decoded V59 delta: NR dispatch, all-page UI:', monitor_nr, 'FHD:', bool(meta.get('fhd_bytes')))


class Movie:
    def __init__(self, hw, segments, module=None):
        self.hw = hw
        c = self.c = gain.isp.instrument(hw, segments, module)

        def watch(m, pc, size, _):
            if pc == gain.CONFIG:
                assert (c.reg(0), c.reg(1)) == (3, gain.X)
                self.context = tuple(c.u32(gain.X+i) for i in (0x44, 0x70, 0xb8, 0x130, 0x148))
            elif pc == 0x3d6a14:
                self.provider = c.reg(0)
            elif pc == 0x3d6cb4:
                self.block = struct.unpack('<36I', m.mem_read(m.reg_read(UC_ARM_REG_SP)+8, 144))
            elif pc == 0x3d6cbc:
                self.overrides += 1

        for pc in (gain.CONFIG, 0x3d6a14, 0x3d6cb4, 0x3d6cbc):
            c.m.hook_add(UC_HOOK_CODE, watch, begin=pc, end=pc)

    def run(self, route, fmt, still, live, mode, flag):
        c = self.c
        self.block = self.context = self.provider = None
        self.overrides = 0
        c.m.mem_write(self.hw.STACK-0x10000, bytes(0x10000))
        c.m.mem_write(gain.MOVIE, bytes([flag]))
        for addr, value in ((0xc14696e0, 2), (0xc1469728, mode), (0xc14699b0, fmt),
                            (gain.G, still), (gain.H, live), (0x30210020, 0x111151)):
            c.put(addr, value)
        c.trace, c.io, c.gammas, c.pages = {}, [], [], {}
        try:
            # Run native context creation, bank selection and ISP programming,
            # stopping at the instruction after the AcqMov call in each branch.
            start, stop = ENTRIES[route]
            c.m.reg_write(UC_ARM_REG_SP, self.hw.STACK)
            c.m.emu_start(start, stop, count=2_000_000)
            assert c.m.reg_read(UC_ARM_REG_PC) == stop and c.m.reg_read(UC_ARM_REG_SP) == self.hw.STACK
            assert self.context == (mode, still, live, fmt, 0) and self.provider == PROVIDERS[fmt]
            assert c.u32(gain.G) == still and c.u32(gain.H) == live
            early, final = c.trace.pop('nr')
            assert final[0] == 0x3d6ccc and self.block and c.trace['published']
            self.nr = final[1]
            self.enabled = (c.u32(0x30210020) >> 6) & 1
            assert self.enabled == self.nr[0]
            return c.reg(0), c.trace, c.gammas, early, self.block, self.nr, c.io
        finally:
            for page, data in c.pages.items():
                c.m.mem_write(page, data)
            c.pages = None


def exercise(hw, stock, old, new, module):
    previous, reference, current = (Movie(hw, seg, module) for seg in (old, old, new))
    # Independent reference: restore only the stock NR call in a RAM copy of V59.
    reference.c.put(0x3d6cbc, tn.word(stock[0x2000], 0x3d6cbc))
    counts = dict(cases=0, disabled=0, weakened=0, unchanged=0)
    pairs = [(v, v) for v in GAINS] + [(100, 1600), (320, 100), (1600, 200)]
    for route in range(2):
        for fmt in PROVIDERS:
            for i, (still, live) in enumerate(pairs):
                case = route, fmt, still, live, (0, 0x28, 0x30)[i % 3], (i+route) % 2
                before, want, got = [cam.run(*case) for cam in (previous, reference, current)]
                assert previous.overrides == reference.overrides == 1 and current.overrides == 0, case
                assert got == want and got[:5] == before[:5], case
                assert current.nr == current.block and current.enabled == 1, case
                assert current.c.trace['gamma'] == 0xc0000000 | tn.DMA, case
                if still <= 200:
                    assert previous.enabled == 0, case
                    counts['disabled'] += 1
                elif still < 3200:
                    assert previous.nr[9:11] == (0, 0) != current.nr[9:11], case
                    if still <= 400:
                        assert previous.nr[28:34] == (1088,)*4 + (724, 1448) != current.nr[28:34], case
                    counts['weakened'] += 1
                else:
                    assert got == before, case
                    counts['unchanged'] += 1
                counts['cases'] += 1
    print('[PASS] AcqMov native NR, ordered writes, return and colour; module:', bool(module), counts)
    return counts


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'prior'):
        ap.add_argument('--'+name, type=Path, required=True)
    ap.add_argument('--module', type=Path)
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/p) for p in ('tools', 'sim'))
    import m1codec as mc
    import test_lut_isp as hw
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    base = (args.upstream/'work/32plus_orig/firmware.bin').read_bytes()
    prior, raw = args.prior.read_bytes(), (args.out/meta['image']).read_bytes()
    assert tn.sha(base) == tn.F3 and tn.sha(prior) == tncs_adapter.V59_IMAGE
    monitor_nr = bool(meta.get('monitor_nr'))
    assert tn.sha(raw) == meta['sha256'] and meta['movie_bytes'] == (28 if monitor_nr else 12)
    stock, old, new = (gain.isp.decode(mc, data) for data in (base, prior, raw))
    compare(old, new, meta)
    report = dict(model=__doc__, firmware=tn.sha(raw), prior=tn.sha(prior), providers=PROVIDERS,
                  gains=GAINS, standalone=exercise(hw, stock, old, new, None))
    if args.module:
        report.update(module=tn.sha(args.module.read_bytes()), paired=exercise(hw, stock, old, new, args.module))
    (args.out/'movie_arm.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
