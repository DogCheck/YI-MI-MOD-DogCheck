'''Package a tested ISP MAIN with the untouched f3 records. Offline only.'''
import argparse
import json
import sys
from pathlib import Path

import build_isp_f3 as build
from build_isp_f3 import require, sha

IMAGE = 'firmware.bin'
TESTED = 'd82964fab7295a62a48ecf13c6f755fe5887aed5a6d5c1dab3f99ebfb66e1ee3'
V1 = 'ea24c1f97a845f4d9ab1653b86ba766cec9e4e0c541863928dcf1ebb957d0e6c'
V13 = '00e12a3c58a0fd3708497db86499a96dbffd51315eb3f39bc201015859d8a6e7'
V14 = 'e299792ec342bc483dc52c91406a9d98ffad9256a74e38e9ffa9f7ab4b7e4b6c'
TESTED_GAIN = '43d0310e8204d966038d7727595de458e4608109d7383d21c7295df8e00004f1'
TESTED_CEQ = '4163e3cea19a46ea86dc2dcf20278b3cb77086182979f03c91b83722624a3fd2'
TESTED_RELEASE = '6a36cfb712c632a827a545dec75462adc196dfbe5c1da56a29482a40936fdc6a'
TESTED_RAW = '7720aac73ebf00b4eea3603bc721c386afe983315e2213d4fa35e0a2f8695da3'
TESTED_HALF = 'b46a14a47559ce36b4ae156a8a67e073b44fe0c413602d29d316af2763f1fd15'
LAYOUT = [('MAIN', 7370752), ('ND1', 4197888), ('IPL', 131072), ('PTBL', 4096)]


def verify(mc, raw, orig):
    require(sha(orig) == build.F3 and len(raw) == len(orig) == 11704832, 'Wrong base or length')
    fw = mc.Firmware(raw)
    require([(r.rid, len(r.body)) for r in fw.records] == LAYOUT, 'Record layout')
    require(all(a == b for _, a, b in fw.check()), 'Record SUM')
    main = fw.rec('MAIN')
    require(sha(build.main_only(mc, main)) in (TESTED, TESTED_GAIN, TESTED_CEQ, TESTED_RELEASE, TESTED_RAW, TESTED_HALF),
            'Not a tested MAIN')
    # Compare the complete tail, including all headers and padding.
    end = mc.HDR + len(main.body)
    require(raw[end:] == orig[end:], 'Ancillary records differ from f3')
    old = mc.Firmware(orig).rec('MAIN')
    old.body[:] = main.body
    require(main.header == old.with_sum() and b'LOADADDRESS' not in main.header, 'Unexpected header')
    return [dict(name=r.rid, size=len(r.body), sum=r.sum_field, body_sha256=sha(r.body)) for r in fw.records]


def check_half(report):
    require(report['sha256'] == TESTED_HALF and report['reference'] == V14 and
            report['module'] is None and report['bank'] is None and
            report.get('meter_bv') is None and not report.get('first_only') and
            not report.get('failed_comparisons') and
            report['arm']['unchanged'] >= 648 and report['arm']['synchronized'] >= 512 and
            len(report['results']) == 3, 'Run the firmware-only half-press drill first')
    for offset, pair in enumerate(report['results']):
        old, new = pair['reference'], pair['candidate']
        require(old['offset'] == new['offset'] == offset and old['jpeg'] == new['jpeg'] and
                new['jpeg'].upper().endswith('.JPG') and old['capture_waits'] == new['capture_waits'],
                'Half-press phase or capture mismatch')
        require(pair.get('profile', 'dial') == 'dial' and not pair['differences'] and
                len(old['rows']) == len(new['rows']) == 13,
                'Missing half-press cycles or different exposure')
        for run in (old, new):
            used, total = run['stack']
            require(0 < used < total == 21504, 'Unexpected half-press task stack')
        for i, (a, b) in enumerate(zip(old['rows'], new['rows'])):
            mode, us = ('P', 3125) if i == 12 else ('PASM'[i//3], (3125, 269, 10000)[i%3])
            fast = mode != 'M' and us == 269
            values = b['submitted']
            require(len(values) == 3 and a['submitted'] == values and
                    a['at_site'] == b['at_site'] == (None if fast else values) and
                    a['after_ae'] == b['after_ae'] == values[0] and 80 <= values[0] <= 60000000,
                    'Half-press exposure mismatch')
            require(a['mode'] == b['mode'] == mode and a['input_us'] == b['input_us'] == us and
                    a['raw'] == b['raw'] == int(fast) and a['sync'] == ([2, 0] if fast else [0]) and
                    a['updates'] == (8 if fast else 0) and
                    b['sync'] == ([2, 0] if fast else [1, 0]) and b['updates'] == (8 if fast else 5) and
                    (i == 12 or a['release'] == b['release'] == [1, 0]), 'Half-press mismatch')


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
    tested = TESTED
    if meta.get('live_half'):
        require(meta.get('live_raw'), 'Missing photo monitor guard')
        check_half(json.loads((args.source/'half_drill.json').read_text(encoding='utf8')))
    if meta.get('live_raw'):
        require(meta.get('live_release') and 'gain_base' in meta, 'Missing live release update')
    if 'gain_base' in meta:
        require(meta['gain_base'] == V1, 'Unknown gain patch base')
        tested = TESTED_CEQ if meta.get('live_ceq') else TESTED_GAIN
        if meta.get('live_release'):
            require(meta.get('live_ceq'), 'Missing CEQ update')
            tested = TESTED_RELEASE
        if meta.get('live_raw'):
            tested = TESTED_HALF if meta.get('live_half') else TESTED_RAW
            raw_report = json.loads((args.source/'raw_drill.json').read_text(encoding='utf8'))
            require(raw_report['sha256'] == tested and raw_report['reference'] == V13 and
                    raw_report['module'] is None and raw_report['ring_checks'] >= 384 and
                    raw_report['tail_checks'] >= 16 and raw_report['fallbacks'] >= 37 and
                    raw_report['bounded'] > 0 and raw_report['original_invalid_stores'] > 0 and
                    raw_report['new_invalid_stores'] == 0, 'Run the photo monitor tests first')
        if tested in (TESTED_CEQ, TESTED_RELEASE, TESTED_RAW, TESTED_HALF):
            report = json.loads((args.source/'gain_drill.json').read_text(encoding='utf8'))
            require(report['sha256'] == tested and report['module'] is None and
                    report['ceq']['new_invalid_stores'] == 0 and report['ceq']['warm_switches'] >= 98,
                    'Run the firmware-only live tests first')
            if tested in (TESTED_RELEASE, TESTED_RAW, TESTED_HALF):
                trial = report['partial']
                require(trial['single_changes'] >= 72 and trial['warm_updates'] >= 54 and
                        trial['original_transients'] > 0 and trial['fixed_transients'] == 0 and
                        trial['callback_reads'] == 1 and trial['writes'] == 4,
                        'Run the partial monitor tests first')
    require(sha(single) == meta['sha256'] == tested and meta['spec'] == build.SPEC, 'Wrong ISP input')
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
    meta.update(sha256=sha(raw), source_sha256=tested, records=records, size_bytes=len(raw),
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
