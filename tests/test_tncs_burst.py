"""V61 continuous WB: packaged ARM, native shutter queue, JPEG marker and DNG checks."""
import argparse
import gc
import json
from pathlib import Path
import struct
import sys

from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R6, UC_ARM_REG_SP

from test_tncs import dng_tags, expected_matrix, tn
from test_tncs_awb_sync import (BANK, CLOCK, DARK, DAY, GRID, MODE, MOVIE, SCENE, STATE, STOCK, WARM,
                                WB, Shot, grid_bytes, native)
from test_tncs_fhd import expect_fhd

DRIVE, BRACKET = 0xc1401133, 0xc143449c
FIRST, SECOND = (410, 620), (540, 493)


def boundaries(parts):
    s = Shot(parts)

    def byte(addr, value):
        s.mem.mem_write(addr, bytes([value]))

    def frame(n, sample=DAY, *, fast=False, commit=True):
        # Only the low half is initialized by the original capture dispatcher.
        s.put(s.ctx+0x50, (0xdead0000 ^ (n << 16)) | n)
        s.solve(sample, fast=fast)
        if commit:
            return s.output()

    def begin(drive=1, mode=0, bracket=0, pair=FIRST):
        s.reset(mode)
        byte(DRIVE, drive)
        byte(BRACKET, bracket)
        s.press(*pair)
        assert frame(1, WARM, fast=True) == native(pair)

    for drive in (1, 2):
        for mode in (0, 39, 48):
            begin(drive, mode)
            for n in range(2, 65):
                s.put(CLOCK, 100+n)
                assert frame(n, DARK if n % 2 else DAY, fast=True) == native(FIRST)
            s.press(*SECOND)
            assert frame(1, WARM, fast=True) == frame(2, fast=True) == native(SECOND)

    for drive, bracket in ((0, 0), (3, 0), (1, 1), (2, 1)):
        begin(drive, bracket=bracket)
        assert frame(2, DARK) == STOCK
    for addr, value in ((WB, 1), (SCENE, 5), (MOVIE, 1), (s.ctx+0x130, 1), (s.ctx+0x134, 4),
                        (s.ctx+0x138, 1), (s.ctx+0x158, 1), (s.ctx+0x54, 39)):
        begin()
        s.put(addr, value)
        assert frame(2, fast=True) == STOCK and not s.get(STATE+4)
    for n in (1, 3, 65535):
        begin()
        assert frame(n) == native((512, 561))
    begin()
    byte(DRIVE, 2)
    assert frame(2) == native((512, 561))
    begin()
    frame(2, fast=True, commit=False)
    assert frame(3) == native((512, 561))
    begin()
    s.press(*SECOND)
    assert frame(2, fast=True) == native(SECOND)
    s.press(256, 256)
    assert frame(1) == frame(2, WARM, fast=True) == native((512, 561))
    assert frame(0, DARK) == STOCK
    print('[PASS] 64-shot sequences, new S2, grid fallback, lost/aborted frames, presets and bracketing')
    return dict(drives=[1, 2], modes=[0, 39, 48], sequence_length=64, fast_instruction_budget=160)


def queued_frames(parts):
    """A delayed frame has its own WB, not necessarily the most recent solver result."""
    s = Shot(parts)
    m, buf = s.mem, s.ctx
    cfg = buf+0x144
    cases = 0
    for drive in (1, 2):
        for mode in (0, 39, 48):
            s.reset(mode)
            m.mem_write(DRIVE, bytes([drive]))
            m.mem_write(BRACKET, b'\0')
            s.press(*FIRST)
            s.put(buf+0x50, 1)
            s.solve(WARM, fast=True)
            assert s.output() == native(FIRST)
            tag = s.get(STATE+112)
            for case in ({}, dict(rb=(1100, 225)), dict(rb=(224, 620)), dict(rb=(1101, 620)),
                         dict(rb=(410, 224)), dict(rb=(410, 1101)), dict(index=0), dict(override=1),
                         dict(tag=0), dict(mode=mode+1), dict(bracket=1), dict(drive=3-drive), dict(drive=0)):
                r, b = case.get('rb', SECOND)
                s.put(STATE+104, 0)
                s.put(STATE+112, case.get('tag', tag))
                s.put(cfg+0x38, 0xff000000 | case.get('index', 1))
                s.put(cfg+0x3c, case.get('override', 0))
                s.put(cfg+0x44, case.get('mode', mode))
                s.put(buf+0x2c0, r)
                s.put(buf+0x2cc, b)
                m.mem_write(BRACKET, bytes([case.get('bracket', 0)]))
                m.mem_write(DRIVE, bytes([case.get('drive', drive)]))
                for reg, val in ((UC_ARM_REG_R0, 1), (UC_ARM_REG_R1, cfg), (UC_ARM_REG_R6, buf), (UC_ARM_REG_SP, s.stack)):
                    m.reg_write(reg, val)
                kept = (0, 1, *range(4, 12))
                regs = [s.cam.reg(i) for i in kept]
                expected = m.mem_read(STATE, 128)
                if not case or case == dict(rb=(1100, 225)):
                    struct.pack_into('<I', expected, 104, r | b << 16)
                m.emu_start(0x11ffcc, 0x355c88, count=60)
                assert m.reg_read(UC_ARM_REG_PC) == 0x355c88 and m.reg_read(UC_ARM_REG_LR) == 0x11ffd0
                assert m.reg_read(UC_ARM_REG_SP) == s.stack and [s.cam.reg(i) for i in kept] == regs
                assert m.mem_read(STATE, 128) == expected, case
                cases += 1
    print('[PASS] Queued per-frame WB, range, context and call preservation:', cases)
    return cases


def shots(image, module, spec, fixed):
    import camera
    import cardread
    from f3_camera_drill import virtual_module
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    if module:
        virtual_module(c, module)
    c.boot()
    c.settings()
    c.card_in()
    c.liveview()
    c.run(900)
    assert c.ready and c.r32(0xc14c21e0) == int(bool(module))
    for a in (MODE, camera.UI+0x18, WB):
        c.w32(a, 0)
    for a in (0xc1401117, 0xc14011ab):
        c.w8(a, 0)

    def observe(m):
        pc = m.r[15]
        if pc == 0x3ce10c:
            assert m.r[4] == GRID
            indices.append(m.r32(m.r[5]+0x50) & 65535)
            costs.append(m.icount)
            m.write_bytes(GRID+40, grid)
        elif pc == 0x3cdcb4:
            costs[-1] = m.icount-costs[-1]
        elif pc == 0x426718 and m.r[14] == 0x3cdb44:
            writers.append((m.r[0], m.r[3]))
        elif pc == 0x3d751c and m.r[0] == 1:
            pending.append(m.r32(STATE+104))
            gains.append(m.r32(m.r[2]+0x70))
        elif pc == 0x41c980 and m.r[14] == 0x3d7530 and m.r[1] == 1:
            matrices.append(struct.unpack('<18i', m.read_bytes(m.r[0], 72)))

    for pc in (0x3ce10c, 0x3cdcb4, 0x426718, 0x3d751c, 0x41c980):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = observe
    groups = [(1, 0, 2200, FIRST, WARM)]
    if fixed:
        groups += [(2, 2, 1850, SECOND, DAY), (1, 2, 2200, (418, 645), WARM)]
    rows = []
    for drive, raw, hold, pair, sample in groups:
        indices, costs, writers, pending, gains, matrices = [], [], [], [], [], []
        grid = grid_bytes([sample]*256)
        c.w8(DRIVE, drive)
        c.w8(camera.CAM+0x24, raw)
        before = cardread.ExFatReader(c.disk).tree()
        c.gui(0x7d09c, c.block(0, 0, 0))
        c.run(700)
        c.w32(BANK, pair[0] | 512 << 16)
        c.w32(BANK+4, 512 | pair[1] << 16)
        c.gui(0x7d14c, c.block(0, 0, 0, 0))
        c.after(hold, lambda m: m.gui(0x7d198, m.block(0, 0, 0, 0)))
        c.run(13000)
        disk = cardread.ExFatReader(c.disk)
        after = disk.tree()
        added = sorted(after.keys()-before.keys())
        jpg = [p for p in added if p.endswith('.JPG')]
        dng = [p for p in added if p.endswith('.DNG')]
        for p in jpg:
            data = disk.read(after[p])
            assert data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9')
        neutral = [dng_tags(disk.read(after[p]))[2] for p in dng]
        assert c.ready and c.lv_on and not c.errors and not disk.problems
        # camsim.idle() and the native busy check use a signed pending count.
        queued = int.from_bytes(c.read_bytes(0xc1513908, 4), 'little', signed=True)
        assert queued <= 0 and not any(c.r32(a) for a in (0xc14098a0, STATE, STATE+8, STATE+104))
        if module:
            assert disk.read(after['/M1PLUS.BIN']) == module
        n = len(jpg)
        assert indices == list(range(1, n+1)) and n >= (4 if raw else 6), (indices, added)
        assert len(writers) == len(pending) == len(matrices) == n
        match = [m == expected_matrix(spec, g, *rb) for m, g, rb in zip(matrices, gains, writers, strict=True)]
        if fixed:
            assert all(match) and writers == [pair]*n and pending == [pair[0] | pair[1] << 16]*n
            assert [p[:-4] for p in dng] == ([p[:-4] for p in jpg] if raw else [])
            assert neutral == [(256, pair[0], 512, 512, 256, pair[1])]*len(dng)
        else:
            assert writers[0] == pair and writers[-1][1] > pair[1] and not all(match)
        rows.append(dict(drive=drive, raw=raw, live=pair, indices=indices, writer_rb=writers, matrix_match=match,
                         matrix_input=pending, dng_neutral=neutral, solve_instructions=costs, queue_after=queued))
        print('[PASS]', c.sha[:8], 'module', bool(module), 'drive', drive, 'RAW', raw, 'RB', writers, 'matrix', match)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'prior', 'module', 'spec'):
        ap.add_argument('--'+name, type=Path, required=True)
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/d) for d in ('tools', 'tests', 'sim'))
    import m1codec as mc
    import test_isp_f3 as isp
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    image, module = args.out/meta['image'], args.module.read_bytes()
    before, actual = args.prior.read_bytes(), image.read_bytes()
    assert tn.sha(before) == tn.FHD_IMAGE and tn.sha(actual) == meta['sha256']
    old, new = (isp.decode(mc, data) for data in (before, actual))
    assert new.keys() == old.keys()
    for base, data in old.items():
        expected = bytearray(data)
        expect_fhd(base, expected, new[base], meta, from_fhd=True)
        assert new[base] == expected, hex(base)
    spec = tn.read_spec(args.spec)
    report = dict(model=__doc__+' Synthetic sensor inputs, no pixel rendering.', firmware=meta['sha256'],
                  prior=tn.FHD_IMAGE, module=tn.sha(module), arm=boundaries(new), queued_checks=queued_frames(new))
    del old, new
    for label, path, mod in (('before', args.prior, None), ('standalone', image, None), ('paired', image, module)):
        report[label] = shots(path, mod, spec, label != 'before')
        gc.collect()
    assert report['before'][0]['queue_after'] == report['standalone'][0]['queue_after']
    (args.out/'burst.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
