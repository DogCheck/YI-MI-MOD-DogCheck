"""Offline only: run the installed f3 updater and the candidate updater on RAM NAND.

Run after build_isp_f3.py, or pass --full for pack_isp_f3.py output. No device APIs.
"""
import argparse
import gc
import sys
from pathlib import Path

from test_isp_f3 import build, check_image, decode, inputs, pack


def refs(mc, segments):
    return {k: segments[s['va']][:s['size']] for k, s in mc.STREAMS.items()}


def cold_boot(b, main, ptbl, ipl, expected):
    board = b.I.Board(main, ptbl, verbose=False)
    assert board.ipl == ipl
    result = board.boot_now()
    # Even with no valid vectors the IPL can branch to 0. That is not a boot.
    assert result.startswith('jump to MAIN') and not any('STARVED' in x or 'Decode Error' in x for x in board.log)
    assert board.e.read_bytes(0, 0x44) == main[:0x44]
    for name, _, _, _, size, va in b.SEG:
        assert board.e.read_bytes(va, size) == expected[name], name
    return [x for x in board.log if x.startswith('decoder:')]


def main_writes(main):
    sectors = len(main)//512
    return (['write FIRM sector 0x0 n=0xc (all FF)'] +
            [f'write FIRM sector {i:#x} n={min(256, sectors-i):#x} (data)' for i in range(256, sectors, 256)] +
            ['write FIRM sector 0x0 n=0x100 (data)'])


def full_drill(b, mc, orig, raw, old, new, emit, source_name='f3'):
    fw = mc.Firmware(orig)
    m0, nd1, ipl, ptbl = (bytes(fw.rec(k).body) for k in ('MAIN', 'ND1', 'IPL', 'PTBL'))
    m1 = bytes(mc.Firmware(raw).rec('MAIN').body)
    # The stock updater writes one extra sector into FIRM after ND1. Compare
    # that sector against an actual official update, not just ND1's LENGTH.
    stock = b.U.official()
    assert build.sha(stock) == mc.OFFICIAL_SHA256
    stock_main = bytes(mc.Firmware(stock).rec('MAIN').body)
    a, result, ref = b.menu_update(stock, stock_main, nd1)
    assert (a, result) == (1, 'finished')
    nd_bytes = ref.firm(b.ND1_LBA, len(nd1)+512)
    assert nd_bytes == nd1 + fw.rec('IPL').header + ipl[:256]
    plan = [f'write FIRM sector {b.ND1_LBA//512:#x} n={len(nd_bytes)//512:#x} (data)'] + main_writes(m0)
    assert ref.ops == plan
    assert len(plan) == 59
    emit('Base ' + source_name + ': ' + build.sha(orig))
    emit('Full ISP candidate: ' + build.sha(raw))
    emit('ND1 write including trailing 512 bytes in FIRM checked against stock 3.2-cn.')

    # Every route gets a new in-memory NAND and a clean updater session.
    for name, pkg, source, target, running, expected in [
            (source_name+' -> ISP', raw, m0, m1, old, new), ('ISP -> '+source_name, orig, m1, m0, new, old)]:
        with b.CodeOf(running):
            for route in ('menu', 'startup'):
                if route == 'menu':
                    a, result, c = b.menu_update(pkg, source, nd1)
                    assert (a, result) == (1, 'finished') and not c.msgs, (a, result, c.msgs)
                else:
                    result, c = b.startup_update(pkg, source, nd1)
                    assert 'success' in result, result
                assert c.e.read_bytes(0x262d4, 4) == running['text'][0x242d4:0x242d8]
                assert c.e.read_bytes(0x3d751c, 4) == running['text'][0x3d551c:0x3d5520]
                assert c.e.read_bytes(0x3d7fe0, 4) == running['text'][0x3d5fe0:0x3d5fe4]
                assert c.ops == plan, c.ops
                assert bytes(c.ipl_raw) == ipl and bytes(c.ptbl) == ptbl
                assert c.firm(0, len(target)) == target and c.firm(b.ND1_LBA, len(nd_bytes)) == nd_bytes
                cold_boot(b, c.firm(0, len(target)), bytes(c.ptbl), bytes(c.ipl_raw), expected)
                emit(f'{name} ({route}): 59/59 writes (1 ND1 + 58 MAIN), full readback OK. '
                     'IPL/PTBL untouched. Cold boot vectors and all three sections match.')

    with b.CodeOf(old):
        for name, pkg, level in [('battery 49', raw, 49), ('truncated', raw[:-16], 80),
                                 ('extra bytes', raw+bytes(16), 80)]:
            c = b.U.Cam(pkg, verbose=False, battery=(level, 0), firm=[(0, m0), (b.ND1_LBA, nd1)])
            _, result, c = b.menu_update(pkg, m0, nd1, cam=c)
            assert result == (-2 if level == 49 else -1) and not c.ops, (name, result, c.ops)
            emit(f'{name}: rejected ({result}), no writes.')
        for i in (2, 30, 58):
            c = b.U.Cam(raw, verbose=False, battery=(80, 0), firm=[(0, m0), (b.ND1_LBA, nd1)], cut_after=i)
            try:
                b.menu_update(raw, m0, nd1, cam=c)
            except b.U.PowerCut:
                assert c.ops == plan[:i] and c.firm(0, 6144) == b'\xff'*6144
                assert bytes(c.ipl_raw) == ipl and bytes(c.ptbl) == ptbl
                board = b.I.Board(c.firm(0, len(m1)), ptbl, verbose=False)
                board.boot_now()
                assert any('Decode Error' in s for s in board.log) and board.e.read_bytes(0, 0x44) != m1[:0x44]
                emit(f'BLOCKER: simulated power cut after write {i}/59: invalid MAIN, IPL Decode Error.')
            else:
                raise AssertionError('Expected simulated power loss')
    emit('OFFLINE ONLY. Full update is not atomic. Rollback tests require a working MAIN.')


def drill(b, mc, out, orig, raw, old, new, emit):
    fw = mc.Firmware(orig)
    m0, nd1, ipl, ptbl = (bytes(fw.rec(k).body) for k in ('MAIN', 'ND1', 'IPL', 'PTBL'))
    m1 = bytes(mc.Firmware(raw).rec('MAIN').body)
    rollback = build.main_only(mc, fw.rec('MAIN'))
    assert len(m0) == len(m1) == 0x707800 and m0[:0x2000] == m1[:0x2000]
    assert m0[0x6ea800:] == m1[0x6ea800:]
    fw.rec('MAIN').body[:] = m1
    assert build.main_only(mc, fw.rec('MAIN')) == raw
    assert bytes(mc.Firmware(rollback).rec('MAIN').body) == m0
    official = b.U.official()
    assert build.sha(official) == mc.OFFICIAL_SHA256
    stock = mc.Firmware(official)
    assert all(bytes(stock.rec(k).body) == x for k, x in
               [('ND1', nd1), ('IPL', ipl), ('PTBL', ptbl)])
    emit('3.2-f3 base: ' + build.sha(orig))
    emit('Candidate MAIN only: ' + build.sha(raw))
    emit('Rollback MAIN only: ' + build.sha(rollback))
    emit('Identical vectors, section descriptors and compressed .data. No IPL, BOOT, ND1 or PTBL payload.')

    plan = main_writes(m0)
    assert len(plan) == 58

    def protected(c):
        assert bytes(c.ipl_raw) == ipl and bytes(c.ptbl) == ptbl
        assert c.firm(b.ND1_LBA, len(nd1)) == nd1
        assert all(op in plan for op in c.ops), c.ops

    def complete(c, target):
        protected(c)
        assert c.ops == plan and c.firm(0, len(target)) == target

    def menu(pkg=raw, battery=80, **options):
        c = b.U.Cam(pkg, verbose=False, battery=(battery, 0), firm=[(0, m0), (b.ND1_LBA, nd1)], **options)
        assert c.e.r32(0x262d4) == int.from_bytes(old['text'][0x242d4:0x242d8], 'little')
        return b.menu_update(pkg, m0, nd1, cam=c)

    # boot_check's forward run otherwise uses 3.2-cn, even when its reference is f3.
    with b.CodeOf(old):
        a, result, c = menu()
        assert (a, result) == (1, 'finished') and not c.msgs
        complete(c, m1)
        emit('3.2-f3 -> candidate: 58/58 MAIN-only writes; complete NAND readback identical.')
        for line in cold_boot(b, c.firm(0, len(m1)), ptbl, ipl, new):
            emit(line)
        emit('Cold IPL: vectors and all three decoded sections match. Execution stops at MAIN entry.')
        damaged = bytearray(raw)
        damaged[0x500001] ^= 1
        for name, pkg, battery, expected in [('battery 49', raw, 49, -2), ('truncated', raw[:-16], 80, -1),
                                              ('extra bytes', raw+bytes(16), 80, -1),
                                              ('one-bit SD error', bytes(damaged), 80, -1)]:
            a, result, c = menu(pkg, battery)
            assert result == expected and not c.ops and c.firm(0, len(m0)) == m0, name
            protected(c)
            emit(f'{name}: rejected ({result}), zero writes.')

        # Inject each fault at each call index, not by sector: sector zero is
        # written twice, with different semantics. Always start with clean f3.
        for fault in ('driver', 'readback', 'power'):
            for i in range(1, len(plan)+(fault != 'power')):
                calls = 0

                def fail(kind, rel, n):
                    nonlocal calls
                    calls += 1
                    return fault == 'driver' and calls == i

                def flip(kind, rel, data):
                    if fault == 'readback' and calls == i:
                        return bytes([data[0] ^ 1]) + data[1:]
                    return data

                c = b.U.Cam(raw, verbose=False, battery=(80, 0), firm=[(0, m0), (b.ND1_LBA, nd1)],
                            write_fail=fail, flip_on_write=flip, cut_after=i if fault == 'power' else None)
                try:
                    a, result, c = b.menu_update(raw, m0, nd1, cam=c)
                except b.U.PowerCut:
                    assert fault == 'power' and calls == i and c.ops == plan[:i]
                    protected(c)
                    assert c.firm(0, 6144) == b'\xff'*6144
                    if i in (1, 29, 57):
                        bad = b.I.Board(c.firm(0, len(m1)), ptbl, verbose=False)
                        bad.boot_now()
                        assert any('Decode Error' in s for s in bad.log) and bad.e.read_bytes(0, 0x44) != m1[:0x44]
                    continue
                assert fault != 'power' and a == 1 and calls >= i
                protected(c)
                if fault == 'readback' and i == 1:
                    # The initial FF invalidation is not verified. The final
                    # write must replace it and leave a fully matching MAIN.
                    assert result == 'finished'
                    complete(c, m1)
                else:
                    assert result == -1 and 0x171 in c.msgs, (fault, i, result, c.msgs)
                    if i == 1:
                        assert c.firm(0, len(m0)) == m0
                    else:
                        assert c.firm(0, 6144) == b'\xff'*6144
                    if i in (2, 29, 58):
                        before = len(c.ops)
                        a, result, c = b.menu_update(raw, m0, nd1, cam=c)
                        assert (a, result) == (1, 'finished') and c.ops[before:] == plan
                        assert c.firm(0, len(m1)) == m1
                        protected(c)
                if i % 10 == 0:
                    gc.collect()
            emit({'driver': '58/58 simulated driver failures reported; not an automatic rollback.',
                  'readback': '57/57 MAIN data errors detected; first FF write not checked, replaced on success. '
                              'Six selected RAM-session retries restored exact MAIN (model only).',
                  'power': 'BLOCKER: all 57 interruptions before final write leave no MAIN header. '
                           'IPL Decode Error reproduced at boundaries 1, 29 and 57.'}[fault])

    with b.CodeOf(new):
        a, result, c = b.menu_update(rollback, m1, nd1)
        assert (a, result) == (1, 'finished')
        complete(c, m0)
        cold_boot(b, c.firm(0, len(m0)), ptbl, ipl, old)
        result, c = b.startup_update(rollback, m1, nd1)
        assert 'success' in result, result
        complete(c, m0)
    emit('Candidate -> original f3 MAIN: menu + startup paths restored exact original. Requires running MAIN.')
    dest = out/'rollback/3.2-f3-main-only.bin'
    dest.parent.mkdir(exist_ok=True)
    if not dest.exists():
        with dest.open('xb') as f:
            f.write(rollback)
    assert dest.read_bytes() == rollback
    emit('OFFLINE ONLY. No release approval. NAND, physical power, real decoder and BOOT recovery not tested.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--installed', type=Path, help='Additional installed ISP v1, v1.3 or v1.4 full image to simulate')
    args = parser.parse_args()
    if not __debug__:
        raise ValueError('Assertions are required')
    out, upstream = args.out.resolve(), args.upstream.resolve()
    sys.path.insert(0, str(upstream/'tools'))
    import boot_check as b
    import m1codec as mc
    _, raw, orig, manifest = inputs(mc, upstream, out, args.full)
    old, new = decode(mc, orig), decode(mc, raw)
    check_image(mc, old, new, manifest)
    if args.installed:
        assert args.full and manifest['gain_base'] == pack.V1
        previous = args.installed.read_bytes()
        source_name = {pack.V1: 'ISP v1', pack.V13: 'ISP v1.3', pack.V14: 'ISP v1.4'}[build.sha(previous)]
        pack.verify(mc, previous, orig)
    with (out/'f3_update_drill.txt').open('w', encoding='utf8') as log:
        def emit(text):
            print(text, flush=True)
            print(text, file=log, flush=True)
        if args.full:
            full_drill(b, mc, orig, raw, refs(mc, old), refs(mc, new), emit)
            if args.installed:
                full_drill(b, mc, previous, raw, refs(mc, decode(mc, previous)), refs(mc, new), emit, source_name)
        else:
            drill(b, mc, out, orig, raw, refs(mc, old), refs(mc, new), emit)


if __name__ == '__main__':
    main()
