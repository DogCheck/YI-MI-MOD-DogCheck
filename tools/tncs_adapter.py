"""Generate the TNCS LUT grid and boot guard from the verified, packaged MAIN."""
from bisect import bisect_right
from pathlib import Path
import struct

import build_tncs as tn

IMAGE = 'f4a7708480a7a2b5f0385f78373a08b3478bf5c925d6a7fea0a014abe1126c80'
V59_IMAGE = '834c48f086efb3c7eb9cb5ada38517172db403dfc92a8037ae39d20e73f898eb'
IMAGES = {57: IMAGE, 59: V59_IMAGE}
# Cr/Cb angles of red, orange, yellow, green, cyan, blue and magenta.
CENTRES = (109, 139, 171, 232, 289, 351, 412, 469)


def layout(image, output, input_hues):
    import m1codec as mc
    raw = image.read_bytes()
    digest = tn.sha(raw)
    version = next((v for v, sha in IMAGES.items() if digest == sha), None)
    tn.require(version, 'Expected the full TNCS 3.2-f3 V57 or V59 image')
    fw = mc.Firmware(raw)
    text, ro = (mc.decode(mc.parse(fw.stream(k))[0]) for k in ('text', 'rodata'))
    sites = {va: tn.word(text, va) for va in tn.V57_HOOKS}
    base = mc.STREAMS['rodata']['va']
    if version == 59:
        tn.require(ro[0x52a59a-base:0x52a59f-base] == bytes([0,24,39,1,38]),
                   'Unexpected photo style mapping')
    area = ro[tn.AREA-base:tn.DMA+4096-base]
    check = 0
    for word, in struct.iter_unpack('<I', area):
        check = (((check << 5) | (check >> 27)) ^ word) & 0xffffffff
    lines = [f'#define TNCS_CHECK {check:#x}u',
             f'#define TNCS_CEQ {sites[0x3e68a4]:#x}u',
             f'#define TNCS_GAMMA {sites[0x3e6da0]:#x}u',
             f'#define TNCS_MATRIX {sites[0x3d751c]:#x}u',
             'static const struct {u32 address,word;} tncs_sites[]={']
    lines.extend(f'    {{{a:#x}u,{b:#x}u}},' for a, b in sites.items())
    lines += ['};', 'struct node {u16 h,luma,chroma,hue,index,weight;};',
              'static const struct node NODES[]={']
    # Locate the grid by its two constant input planes in the pinned image.
    marker = struct.pack('<32I', *([2048]*16 + [4096]*16))
    tn.require(area.count(marker) == 1, 'Ambiguous TNCS grid')
    cells = struct.unpack_from('<144I', area, area.index(marker))
    planes = [cells[i*16:i*16+16]+cells[96+i*8:104+i*8] for i in range(6)]
    tn.require(planes[:2] == [(2048,)*24, (4096,)*24], 'Unexpected CEQ input planes')
    src = tuple(map(int, input_hues))
    tn.require(len(src) == 24 and tuple(sorted(set(src))) == src, 'Bad converter grid')
    sectors = []
    for h, luma, chroma, hue in zip(*planes[2:]):
        i = (bisect_right(src, hue)-1) % 24
        step = (src[(i+1)%24]-src[i]) % 65536
        weight = ((hue-src[i]) % 65536 * 4096 + step//2)//step
        lines.append(f'    {{{h},{luma},{chroma},{hue},{i},{weight}}},')
        angle = hue * 360
        if angle < CENTRES[0]*65536:
            angle += 360*65536
        s = bisect_right(CENTRES, angle//65536)-1
        width = (CENTRES[s+1]-CENTRES[s])*65536
        sectors.append((32*s+((angle-CENTRES[s]*65536)*32+width//2)//width) % 224)
    lines += ['};', 'static const u8 sector[24]={'+','.join(map(str, sectors))+'};']
    (Path(output)/'tncs_layout.h').write_text('\n'.join(lines)+'\n', encoding='ascii')
    return text, version


def retire_legacy(module, base, text, extension=0x1632600):
    # Preserve the 11 installer checks and the two displaced instructions.
    # Only CEQ retains a module callback. Gamma and matrix use stock stubs.
    for i in range(11):
        offset = 0x160c9e4-base+16*i
        va, before, op, dest = struct.unpack_from('<4I', module, offset)
        tn.require(tn.word(text, va) == before, f'v149 installer conflict at {va:#x}')
        if i in (1, 2):
            target, old, stub = {1: (0x3e5c18, 0x15da570, 0x15da5b4),
                                 2: (0x3e6d9c, 0x15da5c0, 0x15da5f4)}[i]
            tn.require((va, dest) == (target, old), 'Unknown v149 colour hook')
            struct.pack_into('<I', module, offset+12, stub)
    for i in range(8):
        p = 0x160c3b4-base+112*i
        matrix, gamma = struct.unpack_from('<2I', module, p+96)
        tn.require((matrix, gamma) == (0x160c294+36*i, 0x16c1a50+8192*i), 'Unexpected film tables')
        module[p+89:p+92] = bytes(3)
        module[p+96:p+104] = bytes(8)
    # v149 copies a fixed-size block up to 0x416b0000. Do not shift its
    # other contents or the ADRP overlay. Erase the 8 pairs of DMA tables.
    for a, b in ((0x15da4b4, 0x15da564), (0x15da56c, 0x15da5b4),
                 (0x15da5bc, 0x15da5f4), (0x15da5fc, 0x15da604),
                 (0x160c294, 0x160c3b4), (0x16225dc, 0x16325dc)):
        b = min(b, extension)
        tn.require(b >= a, 'Extension overlaps live v149 data')
        module[a-base:b-base] = bytes(b-a)
