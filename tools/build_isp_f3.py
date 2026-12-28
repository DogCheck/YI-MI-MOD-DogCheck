"""Build a MAIN-only ISP image from the local f3 base, verified V37 and the user's spec. No device I/O."""
import argparse
import bisect
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Do not give an offline candidate the camera's automatic update filename.
SIM_IMAGE = 'M1-ISP-f3.SIM-ONLY.bin'
F3 = 'c3fbfc8875e734e68c2e18688a6dd17ddfe3687257bf85c9c72da93ac5a2d84a'
SPEC = 'abda137a8e99cfe15c08ecb6a4b56cd60749c78329f53bca3ff56b427bd34d07'
V37 = ('0803e25a77c2f5120c8013da2c6b72b5aba7fbf6fa126d444b12fb89e2229df1',
       '1981f217099fca9cb1d7ca154970ff31e0bb41a0fd0646a86e447e31f6fa8761')
G0 = 'cdae7dfb072fcaa9a012f55c01b1ed9d82ee5c6203b906f4112d86d6b87f29cf'
# Verified unused main-CPU duplicate (notes/net_space.md). The f3 loader
# occupies 91b860..91bb53, and CPU2's active firmware is elsewhere.
AREA, DMA, END = 0x924000, 0x926000, 0x944000
OLD_H = (2000,7983,13513,19673,23125,23441,23613,24563,25913,28125,29563,32925,
         34735,41233,51291,55819,57555,57679,59749,59885,60365,62165,62259,64843)
HOOKS = {
    0x3D6CBC: (0x1B003B83, 0x1B, 'nr_v'),
    0x3D751C: (0x1B0039BD, 0x1B, 'matrix_v'),
    0x3E5F1C: (0xE59F2288, 0xEB, 'sat_v'),
    0x3E6874: (0xEB0001B6, 0xEB, 'green_v'),
    0x3E68A4: (0xE59D2014, 0xEA, 'ceq_v'),
    0x3E6DA0: (0xE58D0020, 0xEA, 'gamma_v'),
}
SYMS = dict(stock_matrix=0x3E5C18, matrix_end=0x3D7520, stock_nr=0x3E5AD0,
            nr_end=0x3D6CC0, stock_green=0x3E6F54, ceq_join=0x3E68A4,
            ceq_end=0x3E68A8, gamma_end=0x3E6DA4, gamma_dma=DMA | 0xC0000000)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def main_only(mc, record):
    # Leave the installed languages, boot loader and partition table alone.
    require(record.rid == 'MAIN' and record.line.endswith(' ND1 IPL PTBL'), 'Unexpected MAIN header')
    head = record.with_sum().replace(b' ND1 IPL PTBL', b'', 1).ljust(mc.HDR)
    require(len(head) == mc.HDR and b'LOADADDRESS' not in head, 'Unexpected routing')
    package = head + record.body
    check = mc.Firmware(package)
    require([r.rid for r in check.records] == ['MAIN'] and all(a == b for _, a, b in check.check()),
            'MAIN package sum')
    return package


def read_spec(path):
    raw = path.read_bytes()
    require(sha(raw) == SPEC, 'Unrecognized specification; review the tables before porting')
    text = re.sub(r'/\*.*?\*/', '', raw.decode('utf-8'), flags=re.S)

    def array(name, count):
        body, = re.findall(r'\bM1_' + name + r'(?:\[\d+\])+\s*=\s*\{(.*?)\};', text, re.S)
        values = [int(v) for v in re.findall(r'-?\d+', body)]
        require(len(values) == count, name)
        return values

    d, a = (array('RGBLMAT_' + lamp + '_W', 36) for lamp in ('D65', 'STDA'))
    alpha = array('MIRED_ALPHA_LUT_W', 16)
    for w in alpha:
        m = [(x*w + y*(256-w) + 128) >> 8 for x, y in zip(d, a)]
        require(all(-1024 <= x < 1024 for x in m) and
                all(sum(m[i:i+3]) == 512 for i in range(0, 36, 3)), 'Invalid RGBLMAT')
    cols = [[] for _ in range(6)]
    for part, size in ((1, 16), (2, 8)):
        plane = array('CEQ_BLK' + str(part), size*6)
        for i, col in enumerate(cols):
            col.extend(plane[i*size:(i+1)*size])
    require(cols[0] == [2048]*24 and cols[1] == [4096]*24, 'CEQ units')
    for c in (cols[2], cols[5]):
        require(0 < c[0] and c[-1] < 65536 and all(x < y for x, y in zip(c, c[1:])), 'CEQ order')
    return d, a, alpha, cols, array('GAMMA_LOW256', 256)


def header(d, a, alpha, cols):
    def line(typ, name, values):
        return f'static const {typ} {name}[] = {{' + ','.join(map(str, values)) + '};\n'

    result = line('int16_t', 'd65', d) + line('int16_t', 'stda', a) + line('u16', 'mired', alpha)
    result += 'static const struct node nodes[] = {\n'
    for h, luma, chroma, hue in zip(*cols[2:]):
        index = (bisect.bisect_right(OLD_H, hue)-1) % 24
        width = (OLD_H[(index+1) % 24] - OLD_H[index]) % 65536
        frac = (((hue-OLD_H[index]) % 65536)*4096 + width//2)//width
        require(0 <= frac <= 4096, 'CEQ interpolation')
        result += f'    {{{h},{luma},{chroma},{hue},{index},{frac}}},\n'
    return result + '};\n'


def curves(g0, low, module):
    require(sha(g0) == G0, 'Unexpected factory gamma table')
    source = list(struct.unpack('<2048H', g0))
    base = low + source[256:]
    require([base[i] for i in [255, 256, 512, 1024, 1536, 2047]] == [5744, 5754, 7098, 7778, 8082, 8190],
            'Gamma splice or highlights changed')
    tables = [base]
    # V37 contains sampled tone maps, not the original curves. Resample the
    # toe against g0, leaving every authored highlight sample byte-identical.
    # The eight native tables start in the source of v149's upper copy.
    for addr in [0x164DF00] + [0x1610B8C + 0x11A50 + i*8192 for i in range(8)]:
        old = struct.unpack_from('<2048H', module, addr-0x15DA000)
        toe = []
        for v in low:
            j = bisect.bisect_left(source, v)
            if not j:
                toe.append(old[0])
                continue
            width = source[j]-source[j-1]
            toe.append(old[j-1] + ((v-source[j-1])*(old[j]-old[j-1])+width//2)//width)
        tables.append(toe + list(old[256:]))
    for t in tables:
        require(len(t) == 2048 and t == sorted(t) and t[-1] == 8190, 'Invalid gamma bank')
    return b''.join(struct.pack('<2048H', *t) for t in tables)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--upstream', type=Path, default=ROOT)
    ap.add_argument('--spec', type=Path, required=True)
    ap.add_argument('--v37', type=Path, required=True, help='V37 M1PLUS.BIN, read only')
    ap.add_argument('--out', type=Path, required=True)
    args = ap.parse_args()
    require(__debug__, 'Run without -O: upstream checks use assertions')
    upstream, out = args.upstream.resolve(), args.out.resolve()
    sys.path.insert(0, str(upstream/'tools'))
    import bulk, cc, m1codec as mc, m1patch as mp, rescue_check

    orig = (upstream/'work/32plus_orig/firmware.bin').read_bytes()
    module = args.v37.read_bytes()
    require(sha(orig) == F3 and sha(module) in V37, 'Need the exact 3.2-f3 and V37 inputs')
    require(not any((out/n).exists() for n in ('firmware.bin', SIM_IMAGE)), 'Use a new output directory')
    tables = read_spec(args.spec)
    fw = mc.Firmware(orig)
    require(all(a == b for _, a, b in fw.check()), 'Input record sum')
    data = mc.decode(mc.parse(fw.stream('data'))[0])
    offset = 0xC09EF75C-mc.STREAMS['data']['va']
    gamma = curves(data[offset:offset+4096], tables[-1], module)
    build = out/'build'
    build.mkdir(parents=True, exist_ok=True)
    (build/'isp_tables.h').write_text(header(*tables[:-1]), encoding='ascii')
    obj = cc.build([str(ROOT/'src/firmware/isp_f3.c')], AREA, SYMS,
                   keep=[name for _, _, name in HOOKS.values()], extra_flags=['-I', str(build)])
    require(not obj.bss[1] and AREA + len(obj.data) <= DMA and DMA + len(gamma) <= END, 'ISP region overflow')
    (build/'isp.lst').write_text(cc.listing(obj), encoding='utf-8')
    blob = obj.data.ljust(DMA-AREA, b'\0') + gamma
    edits = []
    for addr, (old, opcode, name) in HOOKS.items():
        delta = obj.sym[name] - addr - 8
        require(delta % 4 == 0 and -(1<<25) <= delta < (1<<25), 'ARM branch range')
        edits.append((addr, old, opcode << 24 | ((delta >> 2) & 0xffffff)))
    ranges = [(addr, 4) for addr in HOOKS] + [(AREA, END-AREA)]
    require(all(level == 'free' for _, _, level, _ in rescue_check.check(ranges)), 'Update path overlap')
    main_rec = fw.rec('MAIN')
    for seg in ('text', 'rodata'):
        st = mp.Stream(seg, fw.stream(seg))
        if seg == 'text':
            for addr, old, _ in edits:
                require(struct.unpack_from('<I', st.raw, addr-st.va)[0] == old, f'Unexpected instruction {addr:#x}')
            packed, _ = mp.patch(st, [(va-st.va, struct.pack('<I', new)) for va, _, new in edits])
        else:
            require(sha(st.raw[AREA-st.va:END-st.va]) == '1fa2db4e93039320b3baa7a8696ccbbd1a2dc136d3ac90958b214790bb6308ee',
                    'Reserved region is not the expected f3 duplicate')
            packed, report, filler = bulk.fit(st, AREA-st.va, END-st.va, blob)
        off = mc.STREAMS[seg]['off']
        require(len(packed) == mc.STREAMS[seg]['clen'], 'Packed stream length')
        main_rec.body[off:off+len(packed)] = packed
        print(f'{seg}: verified {len(packed)} compressed bytes', flush=True)
        del st

    package = main_only(mc, main_rec)
    manifest = dict(base=F3, spec=SPEC, v37=sha(module), sha256=sha(package), edits=edits,
                    start=AREA, size=len(blob)+filler, code=len(obj.data), gamma=DMA,
                    gamma_sha256=sha(gamma[:4096]), packing=report, symbols=obj.sym)
    (build/'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    with (out/SIM_IMAGE).open('xb') as f:
        f.write(package)
    print('Offline only, not approved for flashing:', out/SIM_IMAGE, len(package), 'bytes, SHA-256', sha(package))


if __name__ == '__main__':
    main()
