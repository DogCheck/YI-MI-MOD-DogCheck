"""Port the supplied TNCS specification to 3.2-cn or loader-compatible 3.2-f3. Offline only."""
import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import zipfile
from fractions import Fraction
from itertools import pairwise
from math import floor
from pathlib import Path

import build_isp_gain as gain

ROOT = Path(__file__).resolve().parents[1]
SPEC = '963d4295b61be339475271a7b3e21fba070d59bbc74a1673198773c775530133'
BASE = '92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4'
F3 = 'c3fbfc8875e734e68c2e18688a6dd17ddfe3687257bf85c9c72da93ac5a2d84a'
LOADER = 'e251d1c0a93f03f3b98caf9838a7def227a8c6cf85f30e5686eace22c81909dc'
F3_STATE = 0xc14c3400
OLD = '97dfa394efc91f8643c3b1a0673be2dd96590754b29080ce60d3498ebe3d15be'
REF = '0b31ecf9b13140c629abf52211a8d7807d325c3a'
REF_TABLE = 'e7468e47e675070b8bbaa2bfda3644922512eb35bce0ca3718c216205feef321'
AREA, DMA, END = 0x924000, 0x926000, 0x944000
STATE, STATE_SIZE = 0xc14c2800, 0x80
ANCHORS = {0: 0, 16: 836, 64: 2531, 128: 3962, 256: 5712, 512: 7098,
           1024: 7778, 1536: 8054, 2047: 8190}
DC1 = 'DogCheck DC1: natural cubic through 9 TNCS anchors; not the author table'
DC1_HEADER = 'm1_32cn_tncs_dc1.h'
AUTHOR = 'f24931592f6c9171de1548e2e6c6fddc9584a910c3b5a4743d13af99c0faa836'
AUTHOR_GAMMA = '1710c9487721743e4faeff86a4d6ebb05e64b1252f8814e13787ff6ff7010a0f'
V56_IMAGE = '3b10b56ffe49250397379e3cb17f49f1cbdbbb21d37fa6e87ca5444148ef9add'

# 3.2 VA: (3.1 VA, original instruction, ARM branch opcode, symbol).
# Both AWB addresses in the document are offsets within .text (VA = offset + 0x2000).
# Keep the startup-sensitive BL at 3cdb40 intact. Intercept the 16-byte result
# shared by still-image WB and the DNG writer, before those consumers diverge.
HOOKS = {
    0x3e5f1c: (0x3e5f30, 0xe59f2288, 0xea, 'sat'),
    0x3e6874: (0x3e6888, 0xeb0001b6, 0xeb, 'green'),
    0x3d751c: (0x3d7530, 0x1b0039bd, 0x1b, 'matrix'),
    0x3e6d9c: (0x3e6db0, 0xe7910104, 0xea, 'gamma_load'),
    0x3d7920: (0x3d7934, 0x1b003b49, 0x1b, 'ceq'),
    0x3d6cbc: (0x3d6cd0, 0x1b003b83, 0x1b, 'nr'),
    0x3d70f4: (0x3d7108, 0x1b003af2, 0x1b, 'csup2'),
    0x3d706c: (0x3d7080, 0x1b003b13, 0x1b, 'csup1'),
    # The factory fast paths bypass the two BLNEs above on stock 3.2-cn.
    0x3d70d4: (0x3d70e8, 0xeb010944, 0xeb, 'fast_csup2'),
    0x3d704c: (0x3d7060, 0xeb010955, 0xeb, 'fast_csup1'),
    0x3d6d94: (0x3d6da8, 0x1b003b74, 0x1b, 'apsup'),
    0x3d7668: (0x3d767c, 0x1b003987, 0x1b, 'ycmat'),
    0x0b9a04: (0x0b99c8, 0x03a0cc01, 0x0a, 'black'),
    0x0b8d2c: (0x0b8cf0, 0xe59fc7ec, 0xea, 'matrix1'),
    0x0b8dc8: (0x0b8d8c, 0xe5943008, 0xea, 'matrix2'),
    0x3ce110: (0x3ce108, 0xebfffee7, 0xeb, 'awb_solve'),
    0x3ce15c: (0x3ce154, 0xebf6fe8a, 0xeb, 'awb_output'),
}
SYMS = dict(stock_sat=0x3e5f20, copy_sat=0x3e5f2c, stock_green=0x3e6f54, skip_green=0x3e68a4,
            stock_matrix=0x3e5c18, gamma_end=0x3e6da0, stock_ceq=0x3e664c, ceq_end=0x3d7924,
            stock_nr=0x3e5ad0, stock_sharp=0x3e5b6c, stock_yc=0x3e5c8c, black_end=0xb9a08,
            stock_fast1=0x4195a8, stock_fast2=0x4195ec, write_low=0x42016c, write_high=0x420220,
            stock_m1=0xb8d30, end_m1=0xb8d88, stock_m2=0xb8dcc, end_m2=0xb8e18,
            stock_stats=0x3cdcb4, stock_copy=0x18db8c, gamma_dma=0xc0000000 | DMA, state=STATE)

# v149 checks the instruction at 3e6d9c before installing. Select gamma at
# the following store. Both full setup and local edits pass through 3e68a4.
F3_HOOKS = {k: v for k, v in HOOKS.items() if k not in (0x3e6d9c, 0x3d7920)}
F3_HOOKS.update({
    0x3e6da0: (0x3e6db4, 0xe58d0020, 0xea, 'gamma_load'),
    0x3e68a4: (0x3e68b8, 0xe59d2014, 0xea, 'ceq'),
    0x3d7928: (0x3d793c, 0xeb01185f, 0xeb, 'live_ceq'),
    0x3d7948: (0x3d795c, 0xeb011b66, 0xeb, 'live_curves'),
})
F3_SYMS = dict(SYMS, state=F3_STATE, gamma_end=0x3e6da4, ceq_end=0x3e68a8,
               stock_ceq=0x41daac, stock_tone=0x41e6e8, curves_done=0x3d7954)
V57_HOOKS = {**F3_HOOKS, **{va: (va+0x14, *entry) for va, entry in
                            (gain.HOOKS | gain.RELEASE_HOOKS).items()}}
V57_SYMS = {**F3_SYMS, **{k: v for k, v in gain.SYMS.items()
                          if k.startswith('return_') or k in ('original_passes', 'next_pass',
                              'finish_passes', 'stock_low', 'words_done')}}
# V57 M1PLUS checks the original 12 KiB, including padding and gamma.
AF_START = DMA + 4096
V57_REGION = 'ec0d3b5b893a64d42b0a5b8a55001b1dd9c344424ef466f55db83917f4ff575c'
AF_HOOKS = {
    0x3d8de8: (0x3d8dfc, 0xe59f081c, 0xea, 'af_enter'),
    0x3d8e1c: (0x3d8e30, 0xe3a00016, 0xea, 'af_return'),
    0x3d6abc: (0x3d6ad0, 0xe28d0014, 0xea, 'af_words'),
    0x3d6cb4: (0x3d6cc8, 0xe3a0c008, 0xea, 'af_nr'),
}
AF_SYMS = dict(select_bank=0x3d8d10, set_bank=0x3dd510, isp_config=0x3d7fa0,
               enter_original=0x3d8dec, return_original=0x3d8e20, words_original=0x3d6ac0,
               nr_original=0x3d6cb8, stock_nr=SYMS['stock_nr'], nr_done=0x3d6cc0)
V58_IMAGE = '50bc31b65f97447d55ea0dfa0037251434d201d5c5f266f5e9dbc3a2128e29b3'
V58_AF = 'fcb220d35630124778ec1000d4722c07c99151ce11d3079fea3c9e73f996f2b7'
UI_START = AF_START + 268
UI_HOOKS = {
    0x5a494: (0x5a43c, 0xeb04fa8c, 0xeb, 'ui_screen_wait'),
}
UI_SYMS = dict(dis_dsp=0x5118, ena_dsp=0x515c, create_dma=0x19511c,
               wait_sem=0x198ecc, delete_flag=0x195740)
V59_UI = 'ae4a8e6b7251fc5806ff1ac254f86f9cc2d85c78ec18042e41c5b413027e40ef'
AWB_SPEC = 'aa8b5788ec5dd1383be40dd2e28e7dd52d2048d3d79bf890518080e63e3d7a17'
AWB_START = UI_START + 240
AWB_HOOKS = {
    0x7d154: (0x7d110, 0xeb0b612d, 0xeb, 'wb_capture'),
    0x3ce10c: (0x3ce104, 0xebf7076d, 0xeb, 'wb_solve'),
}
V59_AWB = 'e89ac5e29f07e67524094efc8557b3673c49df74313b4c3fa8ca9ca010d868f9'
MOVIE_START = AWB_START + 1852
MOVIE_HOOKS = {
    0x3d6cb8: (0x3d6ccc, 0xeb001948, 0xeb, 'movie_nr'),
}


def image_hooks(meta):
    if meta['base'] != F3:
        return HOOKS
    if meta.get('af_bytes'):
        require(meta['header'] == AUTHOR, 'AF needs the V57 base')
        hooks = V57_HOOKS | AF_HOOKS | (UI_HOOKS if meta.get('ui_bytes') else {})
        if meta.get('awb_bytes'):
            hooks |= AWB_HOOKS
        return hooks | MOVIE_HOOKS if meta.get('movie_bytes') else hooks
    return V57_HOOKS if meta['header'] == AUTHOR else F3_HOOKS


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def word(buf, va):
    return struct.unpack_from('<I', buf, va-0x2000)[0]


def compare31(mc, refs, text, hooks=HOOKS):
    with zipfile.ZipFile(refs/'stock31.zip') as z:
        name, = [n for n in z.namelist() if n.endswith('/firmware.bin')]
        stock = z.read(name)
    require(sha(stock) == OLD, 'Unrecognized 3.1 reference')
    old = mc.decode(mc.parse(mc.Firmware(stock).rec('MAIN').body[0x2000:0x2000+0x2f91f7])[0])
    require(sha((refs/'addresses.csv').read_bytes()) == REF_TABLE, 'Expected 3.1base research31/addresses.csv')
    with (refs/'addresses.csv').open(encoding='utf-8-sig', newline='') as f:
        pairs = {(r['VA32'], r['candidate31']) for r in csv.DictReader(f)}
    for a, b in ((0x3e6d9c, 0x3e6db0), (0x3e68a4, 0x3e68b8), (0x3caf68, 0x3caf60)):
        require((f'{a:08X}', f'{b:08X}') in pairs, 'Unexpected 3.1base address table')

    def masked(buf, va):
        v = word(buf, va)
        if va in (0x3ce114, 0x3ce10c) and v & 0xffff0000 == 0xe59f0000:
            return v >> 12, word(buf, va + 8 + (v & 4095))
        return v & 0xff000000 if (v >> 25 & 7) == 5 else v

    sites = {a: v[0] for a, v in hooks.items()}
    sites[0x3cdb40] = 0x3cdb38
    old_bl = {0x5a494: 0xeb04fa92, 0x3cdb40: 0xeb0162ec, 0x3ce15c: 0xebf6fe7d,
              0x7d154: 0xeb0b6127, 0x3ce10c: 0xebf70760,
              0x3d70d4: 0xeb010935, 0x3d704c: 0xeb010946,
              0x3d7928: 0xeb011850, 0x3d7948: 0xeb011b57, 0x3d6ac0: 0xeb01220c}
    for va, prev in sites.items():
        require(all(masked(text, va+i) == masked(old, prev+i)
                    for i in range(-16, 16, 4)), f'3.1 context mismatch: {va:#x}')
        expected = old_bl[va] if va in old_bl else hooks[va][1]
        require(word(old, prev) == expected, f'3.1 opcode mismatch: {prev:#x}')
    require(word(text, 0x3cdb40) == 0xeb0162f4, 'Unexpected stock WB output')
    return {hex(a): [hex(b), hex(word(old, b)), hex(word(text, a))] for a, b in sites.items()}


def read_spec(path):
    from pypdf import PdfReader
    require(sha(path.read_bytes()) == SPEC, 'Expected the final 12-page TNCS PDF')
    pages = [p.extract_text().replace('\n', '') for p in PdfReader(path).pages]
    require(len(pages) == 12, 'PDF incomplete')
    # Check both rows in the final PDF, not just our own generated header.
    samples = pages[4].split('M1_MAIN_GAMMA_2048', 1)[1].split('idx', 1)[1]
    values = re.findall(r'\d+', samples.split('C_SAT_C', 1)[0])
    require(list(map(int, values[:2*len(ANCHORS)])) == [*ANCHORS, *ANCHORS.values()],
            'TNCS gamma anchor mismatch')

    def array(page, name, n):
        src, = re.findall(r'M1_' + name + r'(?:\[\d+\])+\s*=\s*\{(.*?)\};', pages[page-1])
        values = list(map(int, re.findall(r'-?\d+', re.sub(r'/\*.*?\*/', '', src))))
        require(len(values) == n, name)
        return values

    d, a = (array(2, 'RGBLMAT_'+s+'_W', 36) for s in ('D65', 'STDA'))
    alpha = array(3, 'MIRED_ALPHA_LUT_W', 16)
    csat = array(6, 'CSATC_25', 25)
    pl = array(9, 'AWB_PL_BG_LUT_Q10', 19)
    rows = re.findall(r'(\d+)\s+(\d+)\s+[\d.]+\u00b0\s+(\d+)\s+[\d.]+\s+(\d+)\s+[\d.]+\s+(\d+)\s+[-+][\d.]+\u00b0',
                      ' '.join(pages[2:5]))
    idx, h, l, c, out_h = [list(map(int, col)) for col in zip(*rows)]
    require(idx == list(range(24)), 'Missing CEQ nodes')
    for hue in (h, out_h):
        require(0 < hue[0] and hue[-1] < 65536 and sorted(set(hue)) == hue, 'Invalid CEQ hue')
    for w in range(257):
        for j in range(0, 36, 3):
            row = [(d[i]*w+a[i]*(256-w)+128) >> 8 for i in range(j, j+3)]
            require(abs(sum(row)-512) <= 1 and (w not in (0, 256) or sum(row) == 512), 'RGB neutrality')
            row[0] += 512-sum(row)
            require(min(row) >= -338 and max(row) <= 974, 'RGB range')
    return dict(d65=d, stda=a, mired=alpha, csat=csat, planck=pl,
                planes=[[2048]*24, [4096]*24, h, l, c, out_h])


def check_awb_spec(path, planck):
    from pypdf import PdfReader
    require(sha(path.read_bytes()) == AWB_SPEC, 'Expected the final 3-layer AWB PDF')
    pdf = PdfReader(path)
    require(len(pdf.pages) == 8, 'Incomplete AWB PDF')
    page = re.sub(r'\s+', '', pdf.pages[2].extract_text())
    samples, = re.findall(r'M1_AWB_PL_BG_LUT_Q10\[19\]=\{([\d,]+)\};', page)
    require(list(map(int, samples.split(','))) == planck, 'AWB and TNCS tables differ')


def dc1_curve():
    """Natural cubic in the ISP's index domain. Exact arithmetic, build time only."""
    x, y = zip(*ANCHORS.items())
    widths = [b-a for a, b in pairwise(x)]
    slopes = [Fraction(b-a, w) for (a, b), w in zip(pairwise(y), widths)]

    # Solve for knot second derivatives, with zero curvature at both ends.
    upper = [Fraction(0)] * len(x)
    curvature = upper.copy()
    for i in range(1, len(x)-1):
        left, right = widths[i-1:i+1]
        pivot = 2*(left+right) - left*upper[i-1]
        upper[i] = right/pivot
        curvature[i] = (6*(slopes[i]-slopes[i-1]) - left*curvature[i-1])/pivot
    for i in range(len(x)-2, 0, -1):
        curvature[i] -= upper[i]*curvature[i+1]

    # Curvature is linear between knots. If nonpositive throughout, the
    # derivative is smallest at white. Reject unsuitable anchors, never clip.
    last_slope = slopes[-1] + widths[-1]*curvature[-2]/6
    require(max(curvature) <= 0 and last_slope > 0, 'DC1 lost monotonic highlight roll-off')
    values = []
    for i, width in enumerate(widths):
        left, right = curvature[i:i+2]
        a = (right-left)/(6*width)
        b = left/2
        c = slopes[i] - width*(2*left+right)/6
        # Floor instead of rounding to reserve 8190 for the last input code.
        values.extend(floor(y[i] + t*(c + t*(b + t*a))) for t in range(width))
    values.append(y[-1])
    return values


def ceq_nodes(t):
    return [x for start, end in ((0, 16), (16, 24)) for col in t['planes'] for x in col[start:end]]


def dc1_header(t):
    def array(typ, name, values):
        rows = ['    ' + ', '.join(map(str, values[i:i+16])) + ',' for i in range(0, len(values), 16)]
        return f'static const {typ} M1_{name}[{len(values)}] = {{\n' + '\n'.join(rows) + '\n};\n'

    nodes = ceq_nodes(t)
    return '\n'.join([
        '/* DogCheck DC1 for YI M1 3.2-cn. Generated by build_tncs.py --dogcheck-gamma.',
        ' * CEQ24: TNCS specification. Gamma: independent fit to its nine samples,',
        ' * not the original 2048-entry table. No fitting is performed on camera. */',
        '#ifndef M1_32CN_TNCS_DC1_H', '#define M1_32CN_TNCS_DC1_H', '#include <stdint.h>', '',
        array('uint32_t', 'CEQ_BLK1', nodes[:96]), array('uint32_t', 'CEQ_BLK2', nodes[96:]),
        array('uint16_t', 'MAIN_GAMMA_2048', dc1_curve()), '#endif', ''])


def gamma(samples):
    if samples is None:
        # Explicit simulator fixture only. Never borrow a previous version's curve.
        values = []
        points = list(ANCHORS.items())
        for (i, a), (j, b) in zip(points, points[1:]):
            values.extend(a+((k-i)*(b-a)+(j-i)//2)//(j-i) for k in range(i, j))
        values.append(points[-1][1])
    else:
        src = re.sub(r'/\*.*?\*/|//[^\n]*', '', samples.read_text(encoding='utf-8-sig'), flags=re.S)
        body, = re.findall(r'\bM1_MAIN_GAMMA_2048\s*\[\s*(?:2048)?\s*\]\s*=\s*\{([^{}]*)\}\s*;', src)
        tokens = [v.strip() for v in body.rstrip().rstrip(',').split(',')]
        require(all(re.fullmatch(r'(?:0[xX][0-9a-fA-F]+|[0-9]+)[uU]?', v) for v in tokens), 'Gamma literals only')
        values = [int(v.rstrip('uU'), 16 if v.lower().startswith('0x') else 10) for v in tokens]
    require(len(values) == 2048 and values == sorted(values) and
            all(values[i] == v for i, v in ANCHORS.items()), 'Gamma size, order or anchor mismatch')
    return struct.pack('<2048H', *values)


def table_source(t):
    tables = {k: v for k, v in t.items() if k != 'planes'}
    tables['nodes'] = ceq_nodes(t)
    return '.section .rodata\n.balign 4\n' + ''.join(
        f'{name}:\n    .word '+','.join(map(str, values))+'\n' for name, values in tables.items())


def compile_code(cc, out, tables, f3, hooks):
    out.mkdir(exist_ok=True, parents=True)
    (out/'tables.inc').write_text(table_source(tables), encoding='ascii')
    symbols = F3_SYMS if f3 else SYMS
    flags = {'TNCS_F3': '1'} if f3 else {}
    if hooks == V57_HOOKS:
        flags.update(TNCS_V57='1', LIVE_RELEASE='1')
        symbols = V57_SYMS
    obj = cc.build([str(ROOT/'src/firmware/tncs.S')], AREA, symbols,
                   defines=flags, keep=[v[3] for v in hooks.values()],
                   extra_flags=['-I', str(out)])
    require(not obj.bss[1] and len(obj.data) <= DMA-AREA and DMA+4096 <= END, 'Invalid placement')
    listing = cc.listing(obj)
    (out/'tncs.lst').write_text(listing, encoding='ascii')
    for section in ('isp_zero', 'awb_zero'):
        code = listing.split(section+'_begin:', 1)[1].split(section+'_end:', 1)[0]
        if f3 and section == 'isp_zero':
            # Original gamma store and two reads of the CEQ caller's ctx.
            code = re.sub(r'(?m)^.*\b(?:e58d0020|e59d2014|e59dc014)\b.*$', '', code)
        require(code.strip() and not re.search(r'\b(?:push|pop|sp|r13)\b', code), 'Unexpected stack use: '+section)
    return obj


def build(args):
    require(__debug__, 'Upstream tools need assertions')
    upstream, out = args.upstream.resolve(), args.out.resolve()
    sys.path.insert(0, str(upstream/'tools'))
    import bulk, cc, m1codec as mc, m1patch as mp, rescue_check
    require(not list(out.glob('*.bin')), 'Use a new output directory')
    v57 = args.f3 and args.header is not None
    require(not args.af or v57, 'AF requires --f3 and the author --header')
    require(not args.ui_sync or args.af, 'UI synchronization requires --af')
    require(not args.awb_spec or args.ui_sync, 'V59 AWB requires --ui-sync')
    require(not args.movie or args.awb_spec, 'V60 movie NR requires the full V59 --awb-spec build')
    hooks = V57_HOOKS if v57 else F3_HOOKS if args.f3 else HOOKS
    state = F3_STATE if args.f3 else STATE
    orig = (upstream/('work/32plus_orig/firmware.bin' if args.f3 else 'official/firmware_3.2-cn.bin')).read_bytes()
    require(sha(orig) == (F3 if args.f3 else BASE), 'Unexpected base firmware')
    if args.f3:
        require(args.dogcheck_gamma or v57, 'f3 needs DC1 or the original TNCS tables')
        if v57:
            require(sha(args.header.read_bytes()) == AUTHOR, 'Expected the supplied M1 31cn Isp Color Nr.c')
        require(0xc14c325c <= state and state+STATE_SIZE <= 0xc14c3ab0, 'v149 workspace collision')
    fw = mc.Firmware(orig)
    require(all(a == b for _, a, b in fw.check()), 'Stock checksum')
    tables = read_spec(args.spec)
    if args.awb_spec:
        check_awb_spec(args.awb_spec, tables['planck'])
    header = args.header
    if args.dogcheck_gamma:
        out.mkdir(exist_ok=True, parents=True)
        header = out/DC1_HEADER
        with header.open('x', encoding='ascii', newline='\n') as f:
            f.write(dc1_header(tables))
        image, source = 'M1-TNCS-32cn.DC1.OFFLINE.bin', DC1
    elif header:
        image, source = 'M1-TNCS-32cn.HEADER.SIM-ONLY.bin', 'header'
    else:
        image, source = 'M1-TNCS-32cn.INTERPOLATED.SIM-ONLY.bin', '9 anchors; linear interpolation; NOT final'
    table = gamma(header)
    if v57:
        require(sha(table) == AUTHOR_GAMMA, 'Original 2048-point TNCS gamma mismatch')
        image, source = 'M1-TNCS-32f3.V57.OFFLINE.bin', 'TNCS author 2048 (M1 31cn Isp Color Nr.c)'
    elif args.f3:
        image = 'M1-TNCS-32f3.DC1.OFFLINE.bin'
    obj = compile_code(cc, out/'build', tables, args.f3, hooks)
    blob = obj.data.ljust(DMA-AREA, b'\0') + table
    symbols = obj.sym.copy()
    if args.af:
        require(sha(blob) == V57_REGION and AREA+len(blob) == AF_START, 'V57 module region changed')
        af = cc.build([str(ROOT/'src/firmware/tncs_af.S')], AF_START,
                      dict(AF_SYMS, live_publish=symbols['live_publish']),
                      keep=[v[3] for v in AF_HOOKS.values()])
        require(not af.bss[1] and 0 < len(af.data) <= 0x400, 'AF code overflow')
        (out/'build/af.lst').write_text(cc.listing(af), encoding='ascii')
        symbols.update({k: v for k, v in af.sym.items() if k.startswith('af_')})
        blob += af.data
        hooks = hooks | AF_HOOKS
        image = 'M1-TNCS-32f3.V58-AF.OFFLINE.bin'
        print('AF bytes:', len(af.data), 'V57 module region:', V57_REGION)
    if args.ui_sync:
        require(sha(af.data) == V58_AF and AREA+len(blob) == UI_START, 'V58 AF changed')
        ui = cc.build([str(ROOT/'src/firmware/tncs_ui_sync.S')], UI_START, UI_SYMS,
                      keep=sorted({v[3] for v in UI_HOOKS.values()}))
        require(not ui.bss[1] and 0 < len(ui.data) <= 256, 'UI sync code overflow')
        (out/'build/ui_sync.lst').write_text(cc.listing(ui), encoding='ascii')
        symbols.update({k: v for k, v in ui.sym.items() if k.startswith('ui_')})
        blob += ui.data
        hooks = hooks | UI_HOOKS
        image = 'M1-TNCS-32f3.V59-UI.OFFLINE.bin'
        print('UI sync bytes:', len(ui.data))
    if args.awb_spec:
        require(sha(ui.data) == V59_UI and AREA+len(blob) == AWB_START, 'V59 display code changed')
        wb = cc.build([str(ROOT/'src/firmware/tncs_awb_sync.S')], AWB_START,
                      dict(state=state, stock_s2=0x355610, stock_stats=SYMS['stock_stats'],
                           quotient=symbols['quotient'], locus=symbols['locus']),
                      defines={'TNCS_F3': '1', 'TNCS_AWB59': '1'}, keep=[v[3] for v in AWB_HOOKS.values()])
        require(not wb.bss[1] and 0 < len(wb.data) <= 0x1000 and AWB_START+len(wb.data) <= END,
                'AWB code overflow')
        listing = cc.listing(wb)
        require(not re.search(r'\b(?:push|pop|sp|r13)\b', listing), 'Unexpected AWB stack use')
        (out/'build/awb_sync.lst').write_text(listing, encoding='ascii')
        symbols.update({k: v for k, v in wb.sym.items() if k.startswith('wb_')})
        blob += wb.data
        hooks = hooks | AWB_HOOKS
        image = 'M1-TNCS-32f3.V59.OFFLINE.bin'
        print('AWB sync bytes:', len(wb.data))
    if args.movie:
        require(sha(wb.data) == V59_AWB and AREA+len(blob) == MOVIE_START, 'V59 AWB changed')
        movie = cc.build([str(ROOT/'src/firmware/tncs_movie.S')], MOVIE_START,
                         dict(native_args=0x3dd1e0, nr_done=AF_SYMS['nr_done']),
                         keep=[v[3] for v in MOVIE_HOOKS.values()])
        require(not movie.bss[1] and len(movie.data) == 12 and MOVIE_START+len(movie.data) <= END,
                'Unexpected movie NR code size')
        (out/'build/movie_nr.lst').write_text(cc.listing(movie), encoding='ascii')
        symbols['movie_nr'] = movie.sym['movie_nr']
        blob += movie.data
        hooks = hooks | MOVIE_HOOKS
        image = 'M1-TNCS-32f3.V60.OFFLINE.bin'
        print('Movie NR bytes:', len(movie.data))
    print('ARM bytes including constants:', len(obj.data), 'Gamma:', sha(table))
    ranges = [(a, 4) for a in hooks] + [(AREA, END-AREA), (state, STATE_SIZE)]
    require(all(level == 'free' for _, _, level, _ in rescue_check.check(ranges)), 'Recovery path overlap')
    st = mp.Stream('text', fw.stream('text'))
    compare = compare31(mc, args.refs, st.raw, hooks)
    if args.f3:
        require(word(st.raw, 0x262d4) == 0xeb23d561, 'Missing f3 loader branch')
    edits = []
    for va, (_, old, op, name) in hooks.items():
        require(word(st.raw, va) == old, f'Unexpected word at {va:#x}')
        delta = symbols[name]-va-8
        require(delta % 4 == 0 and 0 < delta < 1 << 25, 'Branch out of range')
        edits.append((va, old, op << 24 | delta >> 2))
    require(word(st.raw, 0x3e61ac) == 0x298c, 'C_SAT_C shared threshold')
    print('Validated 3.1 -> 3.2 contexts:', len(compare))
    main = fw.rec('MAIN')
    for seg in ('text', 'rodata'):
        if seg == 'text':
            packed, _ = mp.patch(st, [(a-st.va, struct.pack('<I', v)) for a, _, v in edits])
        else:
            st = mp.Stream(seg, fw.stream(seg))
            if args.f3:
                require(sha(st.raw[0x91b860-st.va:0x91bb54-st.va]) == LOADER, 'Unknown f3 loader')
            require(sha(st.raw[AREA-st.va:END-st.va]) == '1fa2db4e93039320b3baa7a8696ccbbd1a2dc136d3ac90958b214790bb6308ee',
                    'Unexpected contents in reserved copy')
            packed, report, filler = bulk.fit(st, AREA-st.va, END-st.va, blob)
            require(not args.ui_sync or not filler, 'Unexpected V59 filler')
        off = mc.STREAMS[seg]['off']
        require(len(packed) == mc.STREAMS[seg]['clen'], 'Stream length changed')
        main.body[off:off+len(packed)] = packed
        print(seg, len(packed), 'compressed bytes')
        del st
    raw = fw.build()
    tail = mc.HDR + len(main.body)
    require(len(raw) == len(orig) and raw[tail:] == orig[tail:] and all(a == b for _, a, b in mc.Firmware(raw).check()),
            'Package invariant failed')
    manifest = dict(base=sha(orig), old=OLD, reference=REF, address_table=REF_TABLE, spec=SPEC, image=image, sha256=sha(raw),
                    header=sha(header.read_bytes()) if header else None, gamma_source=source,
                    gamma_sha256=sha(table), gamma=DMA, start=AREA, code=len(obj.data), code_sha256=sha(obj.data),
                    size=len(blob)+filler, edits=edits, symbols=symbols, packing=report, comparison=compare)
    if args.af:
        manifest.update(af_bytes=len(af.data), af_sha256=sha(af.data))
    if args.ui_sync:
        manifest.update(ui_bytes=len(ui.data), ui_sha256=sha(ui.data))
    if args.awb_spec:
        manifest.update(awb_bytes=len(wb.data), awb_sha256=sha(wb.data), awb_spec=AWB_SPEC)
    if args.movie:
        manifest.update(movie_bytes=len(movie.data), movie_sha256=sha(movie.data))
    (out/'build/manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    with (out/image).open('xb') as f:
        f.write(raw)
    print('OFFLINE ONLY:', out/image, len(raw), sha(raw))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--f3', action='store_true', help='Shared TNCS: V57 with --header, V56 with --dogcheck-gamma')
    parser.add_argument('--af', action='store_true', help='V58 MAIN only: isolate photo AF on V57 f3')
    parser.add_argument('--ui-sync', action='store_true', help='V59 MAIN only: serialize photo screen DMA first use')
    parser.add_argument('--awb-spec', type=Path, help='Combined V59: final 3-layer AWB PDF, requires --ui-sync')
    parser.add_argument('--movie', action='store_true', help='V60 MAIN: keep native video NR, requires --awb-spec')
    for opt in ('upstream', 'spec', 'refs', 'out'):
        parser.add_argument('--'+opt, type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--header', type=Path, help='m1_31cn_isp_color_nr.h')
    source.add_argument('--dogcheck-gamma', action='store_true', help='Generate and embed the custom DC1 curve')
    source.add_argument('--simulate-interpolated', action='store_true', help='Only for offline bring-up without header')
    build(parser.parse_args())
