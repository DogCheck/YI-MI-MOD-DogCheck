"""Patch the verified ISP v1 firmware directly. No SD module input or device I/O."""
import argparse
import json
import struct
import sys
from pathlib import Path

import build_isp_f3 as base
import pack_isp_f3 as pack
from build_isp_f3 import require, sha

V1 = pack.V1
START = 0x924900  # existing zero padding after v1's last CEQ node and before gamma DMA
HOOKS = {
    0x3D7FE0: (0x1A000007, 0x1A, 'live_dispatch'),
    0x3E17F4: (0xE51F369C, 0xEA, 'live_a'),
    0x3E17C0: (0xE51F0668, 0xEA, 'live_b'),
    0x3E16F8: (0xE51FA5A0, 0xEA, 'live_c'),
    0x3E0BF8: (0xE59F1560, 0xEA, 'live_d'),
    0x3E10E8: (0xE59F0070, 0xEA, 'live_e'),
    0x3E110C: (0xE59F104C, 0xEA, 'live_f'),
    0x3E0A70: (0xE59F06E8, 0xEA, 'live_g'),
    0x3E0AA4: (0xE59F16B4, 0xEA, 'live_h'),
}
CEQ_HOOKS = {
    0x3D7928: (0xEB01185F, 0xEB, 'live_ceq'),
    0x3D7948: (0xEB011B66, 0xEB, 'live_curves'),
}
RELEASE_HOOKS = {0x3D6AC0: (0xEB01221B, 0xEB, 'live_words')}
RAW_HOOKS = {0x28FE58: (0xE590000C, 0xEA, 'live_raw_tail'),
             0x290694: (0xE59501E4, 0xEA, 'live_raw_ring')}
HALF_HOOKS = {0x36E3A0: (0x0BFFAEF0, 0xEA, 'live_half')}
SYMS = dict(original_passes=0x3D8004, next_pass=0x3BFE18, finish_passes=0x3D8020,
            return_a=0x3E17FC, return_b=0x3E17C4, return_c=0x3E1700, return_d=0x3E0BFC,
            return_e=0x3E10EC, return_f=0x3E1110, return_g=0x3E0A74, return_h=0x3E0AA8,
            stock_ceq=0x41DAAC, stock_tone=0x41E6E8, curves_done=0x3D7954,
            stock_low=0x41F334, words_done=0x3D6AD0, raw_tail_done=0x28FE5C,
            raw_ring_orig=0x290698, raw_ring_store=0x2906C8, half_done=0x36E3A4,
            stock_exposure_check=0x359F68, monitor_flag_info=0x195B78, monitor_sync=0x2DC26C)


def hooks_for(meta):
    hooks = HOOKS.copy()
    if meta.get('live_ceq'):
        hooks.update(CEQ_HOOKS)
    if meta.get('live_release'):
        require(meta.get('live_ceq'), 'Incomplete live pipeline')
        hooks.update(RELEASE_HOOKS)
    if meta.get('live_raw'):
        require(meta.get('live_release'), 'Missing live release update')
        hooks.update(RAW_HOOKS)
    if meta.get('live_half'):
        require(meta.get('live_raw'), 'Missing photo monitor guard')
        hooks.update(HALF_HOOKS)
    return hooks


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--upstream', type=Path, default=base.ROOT)
    ap.add_argument('--v1', type=Path, required=True, help='Full ISP v1 firmware.bin')
    ap.add_argument('--out', type=Path, required=True, help='New simulator output directory')
    older = ap.add_mutually_exclusive_group()
    older.add_argument('--gain-only', action='store_true', help='Rebuild v1.1 for comparison')
    older.add_argument('--v12', action='store_true', help='Rebuild v1.2 for comparison')
    older.add_argument('--v14', action='store_true', help='Experimental three-slot photo monitor guard')
    older.add_argument('--v15', action='store_true', help='Photo monitor guard plus half-press synchronization')
    args = ap.parse_args()
    require(__debug__, 'Assertions are required')
    upstream, out = args.upstream.resolve(), args.out.resolve()
    sys.path.insert(0, str(upstream/'tools'))
    import bulk, cc, m1codec as mc, m1patch as mp, rescue_check

    raw = args.v1.read_bytes()
    require(sha(raw) == V1 and not out.exists(), 'Need the exact full ISP v1 and a new directory')
    orig = (upstream/'work/32plus_orig/firmware.bin').read_bytes()
    pack.verify(mc, raw, orig)
    v1, stock = mc.Firmware(raw), mc.Firmware(orig)
    release = not (args.gain_only or args.v12)
    flags = dict(live_ceq=not args.gain_only, live_release=release)
    if args.v14 or args.v15:
        flags['live_raw'] = True
    if args.v15:
        flags['live_half'] = True
    hooks = hooks_for(flags)
    sources = ['isp_live_gain.S'] if args.gain_only else ['isp_live_gain.S', 'isp_live_ceq.S']
    if flags.get('live_raw'):
        sources.append('isp_live_raw.S')
    if args.v15:
        sources.append('isp_live_half.S')
    obj = cc.build([str(base.ROOT/'src/firmware'/f) for f in sources], START, SYMS,
                   defines={'LIVE_RELEASE': 1} if release else {}, keep=[name for _, _, name in hooks.values()])
    require(not obj.bss[1] and START+len(obj.data) <= base.DMA, 'Live code overflow')
    if args.v15:
        require(obj.sym['live_half'] == 0x924e88, 'Unexpected v1.4 boundary')
    ranges = [(pc, 4) for pc in hooks] + [(START, len(obj.data))]
    require(all(level == 'free' for _, _, level, _ in rescue_check.check(ranges)), 'Update path overlap')
    # Recover the original v1 branch targets from this exact image. Neither
    # a historical module nor a sidecar manifest supplies any firmware bytes.
    st = mp.Stream('text', v1.stream('text'))
    edits, symbols = [], {'isp_matrix': 0x924188}
    for pc, (old, op, name) in base.HOOKS.items():
        word, = struct.unpack_from('<I', st.raw, pc-st.va)
        dest = pc+8+4*(word & 0xffffff)
        require(word >> 24 == op and base.AREA <= dest < START, name)
        edits.append((pc, old, word))
        symbols[name] = dest
    replacements = []
    for pc, (old, op, name) in hooks.items():
        require(struct.unpack_from('<I', st.raw, pc-st.va)[0] == old, f'Unexpected word: {pc:#x}')
        delta = obj.sym[name]-pc-8
        require(delta % 4 == 0 and 0 <= delta < 1 << 25, 'ARM branch range')
        word = op << 24 | (delta >> 2)
        replacements.append((pc-st.va, struct.pack('<I', word)))
        edits.append((pc, old, word))
        symbols[name] = obj.sym[name]
    symbols['live_sample'] = obj.sym['live_sample']
    if release:
        symbols['release_sample'] = obj.sym['release_sample']
    text, _ = mp.patch(st, replacements)
    del st

    # Reuse the f3 compression budget for the same 48 KiB as v1. The new
    # instructions must fit in zero padding without altering a single table.
    st = mp.Stream('rodata', stock.stream('rodata'))
    lo, gamma = base.AREA-st.va, base.DMA-st.va
    hi = gamma+10*4096
    ro = bytearray(mc.decode(mc.parse(v1.stream('rodata'))[0]))
    require(ro[:lo] == st.raw[:lo] and ro[hi:] == st.raw[hi:], 'Unexpected v1 rodata')
    p = START-st.va
    require(not any(ro[p:gamma]), 'Not v1 padding')
    ro[p:p+len(obj.data)] = obj.data
    packed, report = bulk.replace(st, [(lo, ro[lo:hi])])
    main_rec = v1.rec('MAIN')
    for seg, data in [('text', text), ('rodata', packed)]:
        info = mc.STREAMS[seg]
        require(len(data) == info['clen'], 'Stream length changed')
        main_rec.body[info['off']:info['off']+len(data)] = data
    package = base.main_only(mc, main_rec)
    meta = dict(base=base.F3, spec=base.SPEC, gain_base=V1, sha256=sha(package), **flags,
                start=base.AREA, size=hi-lo, code=START-base.AREA+len(obj.data),
                gain_start=START, gain_bytes=len(obj.data), gamma=base.DMA,
                gamma_sha256=sha(ro[gamma:gamma+4096]), packing=report, edits=edits, symbols=symbols)
    out.mkdir(parents=True, exist_ok=False)
    (out/'build').mkdir()
    (out/'build/live_gain.lst').write_text(cc.listing(obj), encoding='utf8')
    (out/'build/manifest.json').write_text(json.dumps(meta, indent=2), encoding='utf8')
    with (out/base.SIM_IMAGE).open('xb') as f:
        f.write(package)
    version = 'v1.1' if args.gain_only else 'v1.2' if args.v12 else 'v1.5' if args.v15 else 'v1.4' if args.v14 else 'v1.3'
    print('Offline ISP', version, 'MAIN:', sha(package), 'added code:', len(obj.data), 'bytes')


if __name__ == '__main__':
    main()
