"""Execute both photo monitor blocks from decoded v1.3 and candidate images."""
import argparse
import itertools
import json
from pathlib import Path
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_MEM_WRITE, UC_MODE_ARM
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_CPSR, UC_ARM_REG_SP,
                               UC_ARM_REG_LR, UC_ARM_REG_PC)
import test_isp_f3 as isp


DESC, SP = 0xc1000000, 0xc1001800
TABLE, MOVIE, PORT = 0xc145ce1c, 0xc1401123, 0x30180044
SLOTS = (0x1552400, 0x15a6e60, 0x15fb8c0)
YUV = 0xd68400
PHOTO = {0: 0x201, 4: 10, 8: 0, 0x54: 0, 0x9c: 720, 0xa4: 480, 0xa8: 0x300000b,
         0xac: TABLE, 0xb0: 1744, 0xb8: 788}
REGS = [UC_ARM_REG_R0+i for i in range(13)] + [UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_CPSR]


def check_delta(old, new, hooks, start, end, version):
    assert start < end <= isp.build.DMA
    assert old.keys() == new.keys()
    for base, original in old.items():
        expected = bytearray(original)
        if base == 0x2000:
            for pc in hooks:
                assert original[pc-base:pc-base+4] != new[base][pc-base:pc-base+4]
                expected[pc-base:pc-base+4] = new[base][pc-base:pc-base+4]
        elif base == 0x43f800:
            assert not any(original[start-base:end-base])
            expected[start-base:end-base] = new[base][start-base:end-base]
        assert expected == new[base], hex(base)
    print('[PASS] vs', version, len(hooks), 'branch(es) and', end-start, 'bytes of zero padding only')


class Monitor:
    def __init__(self, parts):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for page in (DESC, SP & ~4095, TABLE & ~4095, MOVIE & ~4095, PORT & ~4095):
            u.mem_map(page, 4096)
        for page, base in ((0x28f000, 0x2000), (0x290000, 0x2000), (0x924000, 0x43f800)):
            u.mem_map(page, 4096)
            u.mem_write(page, parts[base][page-base:page-base+4096])
        self.writes = []
        def watch(m, access, a, n, v, data):
            if 0x30180000 <= a < 0x30181000:
                assert n == 4
                self.writes.append((a, v))
            else:
                assert SP-8 <= a and a+n <= SP+0x220, hex(a)
        u.hook_add(UC_HOOK_MEM_WRITE, watch)

    def run(self, tail, *, fields=None, channel=0, port=PORT, movie=0, last=YUV,
            third=SLOTS[2], idx=1, word=2, reset=0, flags=0xa0000000):
        u = self.u
        def put(a, v):
            u.mem_write(a, struct.pack('<I', v))
        desc = {**PHOTO, 0x3c4: reset, **(fields or {})}
        for offset, value in desc.items():
            put(DESC+offset, value)
        u.mem_write(desc[0xac], struct.pack('<4I', *SLOTS[:2], third, last))
        u.mem_write(MOVIE, bytes([movie]))
        u.mem_write(SP, b'\x59'*0x220)
        put(port+0x2a4, idx)
        put(port+0x1e4, word)
        put(port+0x7e4, word)
        u.reg_write(UC_ARM_REG_CPSR, flags | 0x13)
        for i, reg in enumerate(REGS[:13]):
            u.reg_write(reg, 0xacca0000+i)
        for reg, value in ((REGS[4], DESC), (REGS[5], port), (REGS[6], channel),
                           (UC_ARM_REG_LR, 0x145608), (UC_ARM_REG_SP, SP)):
            u.reg_write(reg, value)
        self.writes.clear()
        begin, end = (0x28fe40, 0x28fe80) if tail else (0x290618, 0x2906e0 if channel == 1 else 0x2906cc)
        u.emu_start(begin, end, count=160)
        assert u.reg_read(UC_ARM_REG_PC) == end
        return [u.reg_read(r) for r in REGS], u.mem_read(SP, 0x220), self.writes.copy()


def drill(before, after):
    # Non-photo descriptors must keep the original register and store sequence.
    cases = [dict(channel=1), dict(channel=2), dict(port=PORT+0x400), dict(movie=1)]
    cases += [dict(fields={k: v+4 if k == 0xac else v ^ 1}) for k, v in PHOTO.items()]
    cases += [dict(fields={0xa8: count << 24 | 11}) for count in (1, 2, 4)]
    for case, tail in itertools.product(cases, (True, False)):
        assert before.run(tail, **case) == after.run(tail, **case), case
    for case in (dict(last=0), dict(last=0x123456), dict(third=0x111111)):
        assert before.run(True, **case) == after.run(True, **case)
    for flags in range(16):
        prev = before.run(True, flags=flags << 28)
        curr = after.run(True, flags=flags << 28)
        assert [struct.unpack_from('<I', prev[1], 0x1f4+8*i)[0] for i in range(4)] == [*SLOTS, YUV]
        struct.pack_into('<I', prev[1], 0x20c, SLOTS[2])
        assert prev == curr and not curr[2]

    report = dict(fallbacks=len(cases)*2+3, tail_checks=16, ring_checks=0, bounded=0,
                  original_invalid_stores=0, new_invalid_stores=0)
    def invalid(x):
        return ((x >> 8) & 15) > (x & 7)
    ring = PORT+0x1e4
    for limit, idx, reset, extra in itertools.product(range(8), range(8), (0, 1), (0, 0xabcd7f00, 0xfffffff8)):
        word = extra | limit
        regs, stack, writes = before.run(False, idx=idx, word=word, reset=reset)
        r, s, w = after.run(False, idx=idx, word=word, reset=reset)
        slot = 0 if reset or idx == (word & 255) else idx+1
        assert len(writes) == 5 and all(a == ring for a, _ in writes[1:])
        assert writes[0] == (PORT+0x1fc, 0)
        assert writes[-1][1] == regs[0] == ((word & ~0xf07) | (slot << 8) | 2)
        if slot > 2:
            report['bounded'] += 1
            regs[0] &= ~0xf00
        assert regs == r and stack == s and r[1:3] == [2, 0]
        assert w == [writes[0], (ring, regs[0])]
        report['original_invalid_stores'] += sum(invalid(v) for _, v in writes[1:])
        report['new_invalid_stores'] += int(invalid(w[-1][1]))
        report['ring_checks'] += 1
        if (word, idx, reset) == (2, 1, 0):
            report['normal_example'] = [[hex(v) for _, v in seq[1:]] for seq in (writes, w)]
    assert report['bounded'] > 0 and report['original_invalid_stores'] and not report['new_invalid_stores']
    print('[PASS] photo monitor, ARM writes only:', report)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for k in ('upstream', 'out', 'v13'):
        ap.add_argument('--'+k, type=Path, required=True)
    ap.add_argument('--v14', type=Path, help='Exact full v1.4 required for testing v1.5')
    ap.add_argument('--full', action='store_true')
    args = ap.parse_args()
    if not __debug__:
        raise RuntimeError('Assertions required')
    sys.path.insert(0, str(args.upstream.resolve()/'tools'))
    import m1codec as mc
    _, raw, orig, meta = isp.inputs(mc, args.upstream, args.out, args.full)
    previous = args.v13.read_bytes()
    assert isp.build.sha(previous) == isp.pack.V13 and meta['live_raw']
    old, v13, new = (isp.decode(mc, d) for d in (orig, previous, raw))
    isp.check_image(mc, old, new, meta)
    syms = meta['symbols']
    start = syms['live_raw_tail']
    end = meta['gain_start'] + meta['gain_bytes']
    assert start == 0x924d1c < syms['live_raw_ring'] < 0x924e88
    v14 = new
    if meta.get('live_half'):
        assert args.v14 and syms['live_half'] == 0x924e88
        previous = args.v14.read_bytes()
        assert isp.build.sha(previous) == isp.pack.V14
        v14 = isp.decode(mc, previous)
        check_delta(v14, new, isp.gain.HALF_HOOKS, syms['live_half'], end, 'v1.4')
    else:
        assert end == 0x924e88
    check_delta(v13, v14, isp.gain.RAW_HOOKS, start, 0x924e88, 'v1.3')
    report = dict(sha256=meta['sha256'], reference=isp.pack.V13, module=None,
                  model='ARM blocks; injected slot and register state, no pixels')
    report.update(drill(Monitor(v13), Monitor(new)))
    (args.out/'raw_drill.json').write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
