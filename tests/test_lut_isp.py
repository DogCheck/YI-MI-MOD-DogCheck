#!/usr/bin/env python3
"""Offline 3.2-f3 + M1PLUS.BIN: compare M9 to cube2look B and every old look to SP2.

Run: python -B tests/test_lut_isp.py. No device, image writes or firmware cache.
Unicorn checks the real setter, selector, three ISP bridges and 0x3D7FA0 writes;
it does not model sensor data, DMA timing or the colour of the resulting pixels.
"""
import json
import os
import struct
import sys
from pathlib import Path

from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.getenv('M1_LUT_TEST', ROOT.parents[1] / 'outputs' / 'lut_m9'))
sys.path.insert(0, str(ROOT / 'tools'))
import m1codec as mc  # noqa: E402

BASE, PRIMARY, GAMMA = 0x015DA000, 0x0164D1B0, 0x0164DF00
MARK, KEY, ROLL, CURRENT = 0xC1411088, 0x314C394D, 0xC1411090, 0xC140108C
RETURN, CTX, STACK = 0x01720000, 0x01721000, 0xF0080000
ORIGINAL_GAMMA = (0xC09EF75C, 0xC09F075C)
PRESETS = (0x29, 0x2A, 0x2B, 0x2C, 0x2D, 0x30, 0x2E, 0x2F)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def firmware():
    fw = mc.Firmware((ROOT / 'work/32plus_orig/firmware.bin').read_bytes())
    return {mc.STREAMS[k]['va']: bytes(mc.decode(mc.parse(fw.stream(k))[0]))
            for k in ('text', 'rodata', 'data')}


class Camera:
    def __init__(self, fw, path=None):
        self.m = m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for a, size in ((0, 0x1800000), (0xC0900000, 0xE00000), (0x40000000, 0x1800000),
                        (0x20000000, 0x800000), (0x30000000, 0x400000),
                        (0x5F000000, 0x1000000), (0xF0000000, 0x100000)):
            m.mem_map(a, size)
        for a, data in fw.items():
            m.mem_write(a, data)
        if path is not None:
            image = path.read_bytes()
            for view in (0, 0x40000000, 0xC0000000):
                m.mem_write(BASE + view, image)
            # Install only the eleven colour-related branches from the author's own table.
            for i in range(11):
                at, old, op, dest = struct.unpack_from('<4I', image, 0x0160C9E4 - BASE + 16*i)
                assert self.u32(at) == old, f'wrong 3.2-f3 word at {at:#x}'
                self.put(at, op | (((dest - at - 8) >> 2) & 0xFFFFFF))
        self.put(0x240C00, 0xE12FFF1E)  # no hardware synchronisation, as in t_regs.py
        self.pages = None
        m.hook_add(UC_HOOK_MEM_WRITE, self.write)
        m.hook_add(UC_HOOK_CODE, self.gamma, begin=0x3E6DA0, end=0x3E6DA0)

    def u32(self, addr):
        return struct.unpack('<I', self.m.mem_read(addr, 4))[0]

    def put(self, addr, value):
        self.m.mem_write(addr, struct.pack('<I', value))

    def reg(self, i):
        return self.m.reg_read(UC_ARM_REG_R0 + i)

    def call(self, pc, **args):
        m = self.m
        for i in range(13):
            m.reg_write(UC_ARM_REG_R0 + i, args.get(f'r{i}', 0x40000000 + i))
        m.reg_write(UC_ARM_REG_LR, RETURN)
        m.reg_write(UC_ARM_REG_SP, STACK)
        try:
            m.emu_start(pc, RETURN, count=2_000_000)
        except UcError as exc:
            raise RuntimeError(f'{pc:#x} stopped at {m.reg_read(UC_ARM_REG_PC):#x}') from exc
        assert m.reg_read(UC_ARM_REG_PC) == RETURN, f'{pc:#x}: instruction limit'
        assert m.reg_read(UC_ARM_REG_SP) == STACK, f'{pc:#x}: stack imbalance'
        # The in-function setter veneer intentionally rewrites r4 and r1 to Standard.
        for i in range(5 if pc == 0x015DA654 else 4, 12):
            assert self.reg(i) == args.get(f'r{i}', 0x40000000 + i), f'{pc:#x}: r{i} clobbered'
        return self.reg(0)

    def write(self, m, access, a, n, v, user):
        if self.pages is None or STACK - 0x10000 <= a < STACK:
            return
        if 0x20000000 <= a < 0x40000000:
            self.io.append((a, n, v))
        # Restore every touched page after this call, including shadow registers.
        page = a & ~0xFFF
        if page not in self.pages:
            self.pages[page] = bytes(m.mem_read(page, 4096))

    def gamma(self, m, pc, n, user):
        self.gammas.append((self.reg(0), self.reg(1)))

    def setup(self, kind, mode, state):
        self.m.mem_write(STACK - 0x10000, bytes(0x10000))
        self.m.mem_write(CTX, bytes(0x200))
        self.put(CTX + 0x70, 200)
        self.put(CTX + 0x44, mode)
        for offset, value in state.items():
            self.put(CTX + offset, value)
        self.io, self.gammas, self.pages = [], [], {}
        try:
            ret = self.call(0x3D7FA0, r0=kind, r1=CTX)
            assert self.io and len(self.gammas) == 1, (kind, mode, state, self.gammas)
            return self.io, self.gammas[0], ret
        finally:
            for page, data in self.pages.items():
                self.m.mem_write(page, data)
            self.pages = None

    def setter(self, value):
        self.call(0x015DA654, r4=value)
        assert all(self.reg(i) == 0x40000000 + i for i in (0, 2, 3, 12))
        assert self.reg(1) == self.reg(4) == 0, f'official property not Standard for {value}'
        return self.u32(MARK)


def bl_target(cam, addr):
    op = cam.u32(addr)
    assert op >> 24 == 0xEB, f'expected ARM BL at {addr:#x}, got {op:#x}'
    return addr + 8 + (((op & 0xFFFFFF) ^ 0x800000) - 0x800000) * 4


def check_selector(old, new, sym):
    assert bl_target(old, 0x015DA65C) == 0x015E1010
    assert bl_target(new, 0x015DA65C) == sym['lut_set']
    # A cold start must resolve a saved marker, without a preceding UI action.
    assert new.u32(sym['lut_live']) == 0
    new.put(MARK, KEY)
    assert new.call(0x015E0F80, r0=0x69, r1=4) == 0x28
    assert new.u32(sym['lut_live']) == PRIMARY
    assert new.call(0x015E0F80, r0=0x68, r1=4) == 0
    for v in (0, 1, 2, 3, 4, 5, *range(6, 14), 14, 15, 0xFFFFFFFF):
        before, after = old.setter(v), new.setter(v)
        mode = PRESETS[v-6] if 6 <= v <= 13 else 0
        assert before == (0x314B4F4C + ((mode-0x28) << 24) if mode else 0)
        assert after == (KEY if v == 14 else before), (v, hex(before), hex(after))
        for slot in range(8):
            got = new.call(0x015E0F80, r0=0x69, r1=slot)
            want = (0x28 if v == 14 else mode) if slot <= 4 else 0
            assert got == want, (v, slot, got, want)
    assert new.setter(14) == KEY
    for bits in (0, 0x40, 0x80, 0xC0, 0x20, 0x60, 0xA0, 0xE0, 0x800000, 0x800020):
        for cam in (old, new):
            cam.put(ROLL, 0x52030001 | bits)
        result = new.call(0x015E0F80, r0=0x69, r1=4)
        assert result == old.call(0x015E0F80, r0=0x69, r1=4) != 0x28, hex(bits)
    for cam in (old, new):
        cam.put(ROLL, 0)
    assert new.setter(0) == 0 and new.setter(14) == KEY
    new.call(0x041464, r0=0x69, r1=4)
    assert new.u32(CURRENT) == new.reg(2) == 0x28 and new.u32(sym['lut_live']) == PRIMARY
    print('[PASS] BL setter, old presets, 8 dials, roll priority, M9 -> Standard -> M9')


def check_profile(cam, fit):
    assert cam.m.mem_read(PRIMARY, 89) == bytes.fromhex(fit['record_hex'])
    assert cam.m.mem_read(PRIMARY + 89, 1)[0] == 9
    black, matrix, gamma, mode, key = struct.unpack('<5I', cam.m.mem_read(PRIMARY + 92, 20))
    assert (black, gamma, mode, key) == (fit.get('black', 0), GAMMA, 0x28, KEY)
    assert cam.m.mem_read(matrix, 18) == struct.pack('<9H', *(x & 0x7FF for x in fit['matrix_B_words']))
    s = fit['gamma_slopes']
    points = [0]
    for a, b in zip(s, s[1:]):
        points.append(points[-1] + 2 * (a + b))
    cam.put(CTX + 0x44, 0x28)
    for j, src in enumerate(ORIGINAL_GAMMA):
        expected = []
        for x, in struct.iter_unpack('<H', cam.m.mem_read(src, 4096)):
            k = min(x >> 9, 15)
            d = x - (k << 9)
            expected.append(min(8190, points[k] + ((s[k]*d + ((s[k+1]-s[k])*d*d >> 10)) >> 7)))
        ptr = cam.call(0x015DA5C0, r1=0x877DC8, r4=j, r5=CTX)
        assert ptr == 0xC0000000 + GAMMA + 4096*j and cam.reg(1) == 0x877DC8
        assert cam.m.mem_read(ptr, 4096) == struct.pack('<2048H', *expected), f'gamma bank {j}'
        assert expected == sorted(expected) and expected[-1] == 8190
    print('[PASS] B record, 9 signed matrix coefficients, both gamma pointers and 4096 samples')


def expected_regs(fit):
    # Independent of module bytes; register layout follows tests/t_regs.py.
    w = {}
    for i, p in enumerate(fit['nodes']):
        a, stride = (0x3011D0E0 + 4*i, 0x40) if i < 16 else (0x3011D560 + 4*(i-16), 0x20)
        w[a] = 4 * p['luma']
        w[a+stride] = 32 * p['chroma']
        w[a+2*stride] = (p['hue_origin'] + 32 * p['turn']) & 0xFFFFFFFF
    s, y = fit['slopes'], [fit.get('black', 0)]
    for i in range(16):
        y.append(y[-1] + s[i] + s[i+1])
    assert y[-1] == 4095 and y == fit['curve_points']
    w[0x3011D5C0] = 1 | (y[0] << 16)
    for i in range(1, 16, 2):
        w[0x3011D604 + 2*(i-1)] = y[i] | (y[i+1] << 16 if i < 15 else 0)
    for i in range(0, 17, 2):
        w[0x3011D624 + 2*i] = s[i] | (s[i+1] << 16 if i < 16 else 0)
    rr, rg, rb, gg, gr, gb, bb, br, bg = (v & 0x7FF for v in fit['matrix_B_words'])
    w.update({0x30115118: rr, 0x3011511C: rg | rb << 16, 0x30115120: gg,
              0x30115124: gr | gb << 16, 0x30115128: bb, 0x3011512C: br | bg << 16,
              0x30116010: rg})
    assert len(w) == 97
    return w


def check_native_grades(cam, sym, name):
    # This emulator maps the uncached view separately. Mirror the publication
    # performed by dcache_drop before the ISP reads the compact record.
    def publish(m, pc, size, user):
        start, end = cam.reg(0), cam.reg(1)
        assert start in (0x15FAA18, 0x15FAAB0) and end == start + 111
        m.mem_write(start, bytes(m.mem_read(0x40000000 + start, 112)))
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

    drop = sym['dcache_drop']
    cam.m.hook_add(UC_HOOK_CODE, publish, begin=drop, end=drop)
    # A red edit may reach its neighbouring colour sectors, not blues, greens,
    # the tone curve, matrices, gamma, or any unrelated ISP register.
    allowed = {name(a + 4*i) for i in range(2, 8) for a in (0x3011D0E0, 0x3011D120, 0x3011D160)}
    red = {name(a + 3*4) for a in (0x3011D0E0, 0x3011D120, 0x3011D160)}
    for value, mode in zip((0, *range(6, 15)), (0, *PRESETS, 0x28)):
        key = cam.setter(value)
        slot = cam.call(sym['grade_slot'], r0=key)
        cam.call(0x041464, r0=0x69, r1=1)
        before = [cam.setup(kind, mode, {}) for kind in (0, 1)]
        cam.m.mem_write(sym['grades'] + (slot - 1)*23, bytes((5, 10, 4)))
        cam.m.mem_write(sym['edited'] + slot - 1, b'\1')
        cam.put(sym['grade_rev'], slot)
        cam.call(0x041464, r0=0x69, r1=1)
        assert cam.u32(CURRENT) == mode and cam.u32(MARK) == key
        for kind, (ref, gamma, result) in enumerate(before):
            io, after_gamma, ret = cam.setup(kind, mode, {})
            assert (after_gamma, ret) == (gamma, result)
            assert [w[:2] for w in io] == [w[:2] for w in ref]
            changed = {name(a) for (a, _, v), (_, _, w) in zip(io, ref) if v != w}
            assert red <= changed <= allowed, (kind, mode, 'unexpected changes', changed - allowed, red - changed)
        if mode != 0x28:
            for addr, value in ((0xC09C3038, 5), (ROLL, 0x52030001)):
                cam.put(addr, value)
                assert cam.setup(0, mode, {}) == before[0], 'grade leaked into scene or roll'
                cam.put(addr, 0)
        cam.m.mem_write(sym['edited'] + slot - 1, b'\0')
        cam.call(0x041464, r0=0x69, r1=1)
        assert cam.setup(0, mode, {}) == before[0], 'reset did not restore original ISP writes'
    print('[PASS] Standard, eight native films and M9: live and still HSL, original IDs, isolated colour edits and reset')


def test_lut_isp():
    if not __debug__:
        raise RuntimeError('Assertions must be enabled; run Python without -O')
    sym = read_json(OUT / 'build/symbols.json')
    fit = read_json(OUT / 'fit/徕卡M9.json')['B']
    fw = firmware()
    old = Camera(fw, Path(os.getenv('M1_SP2_BACKUP', OUT / 'sp2_backup/M1PLUS.BIN')))
    new = Camera(fw, OUT / 'build/M1PLUS.BIN')
    check_selector(old, new, sym)
    check_profile(new, fit)
    shadow = {int(k, 16): int(v, 16) for k, v in read_json(ROOT / 'data/shadowmap.json')['registers'].items()}

    def name(a):
        a = a - 0x30000 if 0x30240000 <= a < 0x30248000 else a
        return shadow.get(a, a)

    want = {name(a): v for a, v in expected_regs(fit).items()}
    assert len(want) == 97
    states = ({}, {0x70: 6400}, {0x13C: 1}, {0x13C: 2}, {0x50: 0x31}, {0x178: 10})
    modes = (0, *PRESETS, 1, 2, 0x18, 0x26, 0x27, 0x31, 0x3F, 0xFFFFFFFF)
    for kind in (0, 1, 3):
        for state in states:
            ref, (ptr, base), ret = old.setup(kind, 0x28, state)
            io, gamma, result = new.setup(kind, 0x28, state)
            desc = f'kind={kind} state={state}'
            assert ret == result and base == 0x877DC8, desc
            assert gamma == (0xC0000000 + GAMMA + 4096 * ORIGINAL_GAMMA.index(ptr), base), (desc, gamma)
            assert [w[:2] for w in io] == [w[:2] for w in ref], f'IO order {desc}'
            got = {name(a): v for a, _, v in io}
            miss = [(hex(a), got.get(a), v) for a, v in want.items() if got.get(a) != v]
            assert not miss, (desc, 'wrong M9 shadow regs (addr, got, expected)', miss[:8])
            extra = [(hex(a), v, z) for (a, _, v), (_, _, z) in zip(ref, io) if v != z and name(a) not in want]
            assert not extra, (desc, 'unexpected IO changes', extra[:8])
            # Keep lut_live set: stale state must not override any non-0x28 picture.
            for mode in modes:
                assert new.setup(kind, mode, state) == old.setup(kind, mode, state), (desc, hex(mode), 'SP2 differs')
        print(f'[PASS] kind={kind}: {len(states)} x 97 M9 registers; {len(states)*len(modes)} SP2 traces unchanged')
    check_native_grades(new, sym, name)


if __name__ == '__main__':
    test_lut_isp()
