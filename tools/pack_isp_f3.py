"""Package the tested v1 MAIN with the untouched f3 records. Offline only."""
import argparse
import json
import sys
from pathlib import Path

import build_isp_f3 as build
from build_isp_f3 import require, sha

IMAGE = 'firmware.bin'
TESTED = 'd82964fab7295a62a48ecf13c6f755fe5887aed5a6d5c1dab3f99ebfb66e1ee3'
LAYOUT = [('MAIN', 7370752), ('ND1', 4197888), ('IPL', 131072), ('PTBL', 4096)]


def verify(mc, raw, orig):
    require(sha(orig) == build.F3 and len(raw) == len(orig) == 11704832, 'Wrong base or length')
    fw = mc.Firmware(raw)
    require([(r.rid, len(r.body)) for r in fw.records] == LAYOUT, 'Record layout')
    require(all(a == b for _, a, b in fw.check()), 'Record SUM')
    main = fw.rec('MAIN')
    require(sha(build.main_only(mc, main)) == TESTED, 'Not the tested MAIN')
    # Compare the complete tail, including all headers and padding.
    end = mc.HDR + len(main.body)
    require(raw[end:] == orig[end:], 'Ancillary records differ from f3')
    old = mc.Firmware(orig).rec('MAIN')
    old.body[:] = main.body
    require(main.header == old.with_sum() and b'LOADADDRESS' not in main.header, 'Unexpected header')
    return [dict(name=r.rid, size=len(r.body), sum=r.sum_field, body_sha256=sha(r.body)) for r in fw.records]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'source', 'out'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    require(__debug__, 'Assertions are required')
    sys.path.insert(0, str(args.upstream.resolve()/'tools'))
    import m1codec as mc
    orig = (args.upstream/'work/32plus_orig/firmware.bin').read_bytes()
    official = (args.upstream/'official/firmware_3.2-cn.bin').read_bytes()
    single = (args.source/build.SIM_IMAGE).read_bytes()
    meta = json.loads((args.source/'build/manifest.json').read_text(encoding='utf8'))
    require(sha(orig) == meta['base'] == build.F3 and sha(official) == mc.OFFICIAL_SHA256, 'Wrong base')
    require(sha(single) == meta['sha256'] == TESTED and meta['spec'] == build.SPEC, 'Wrong ISP input')
    require(orig[len(single):] == official[len(single):], 'Nonstandard ND1, IPL or PTBL')
    base = mc.Firmware(orig)
    require(all(a == b for _, a, b in base.check()), 'Base SUM')
    main = mc.Firmware(single).rec('MAIN')
    old = base.rec('MAIN')
    require(old.body[:0x2000] == main.body[:0x2000] and old.body[0x6ea800:] == main.body[0x6ea800:],
            'Vectors, section descriptors or .data changed')
    old.body[:] = main.body
    raw = base.build()
    records = verify(mc, raw, orig)
    meta.update(sha256=sha(raw), source_sha256=TESTED, records=records, size_bytes=len(raw),
                status='experimental, offline only')
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    (out/'build').mkdir()
    with (out/'build/manifest.json').open('x', encoding='utf8') as f:
        json.dump(meta, f, indent=2)
    with (out/IMAGE).open('xb') as f:
        f.write(raw)
    require((out/IMAGE).read_bytes() == raw, 'Output readback failed')
    print(out/IMAGE, len(raw), 'bytes, SHA-256', sha(raw))
    for record in records:
        print(record)
    print('Experimental full package. Not approved for hardware use.')


if __name__ == '__main__':
    main()
