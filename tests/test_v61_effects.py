"""V61 effects: touch and card services, then the linked ARM JPEG filter.

Use the same build and base image as test_soft_peak. Set M1_VIDEO_IMAGE to
the V61 CAnyLens 4K100 image for the optional RTOS cold boot and shot tests.
"""
import gc
import os
from pathlib import Path
import struct
import unittest

import numpy as np
from PIL import Image
import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

import test_soft_peak as t

S = t.SYMS
SETUP, FILE = 0xc141107c, b'\\M1FX.BIN'


@unittest.skipUnless('fx_msg' in S, 'requires V61 effects sliders')
class Sliders(unittest.TestCase):
    put, word, val = t.SoftPeak.put, t.SoftPeak.word, t.SoftPeak.val
    reg, call, service = t.SoftPeak.reg, t.SoftPeak.call, t.SoftPeak.service

    def setUp(self):
        t.SoftPeak.setUp(self)
        self.card, self.jobs, self.locked = {}, [], False
        for pc in (S['file_size'], S['file_read'], S['file_close'], 0x15e0998,
                   0x15e6bb0, 0x191bf0, 0x15e63d4, 0x14b544):
            self.u.hook_add(uc.UC_HOOK_CODE, self.service, begin=pc, end=pc)
        self.put(t.PAGE, 0x416d45ac)
        self.put(0x416d6ac4, 0)
        self.put(0x416d6e5c, 0)
        self.put(0xc14010d0, 1)
        self.put(SETUP, 0x58000221)
        self.assertEqual(self.word(0x160b600), S['fx_msg'])

    def touch(self, event, x, y):
        buf = 0x1740000
        self.u.mem_write(buf, struct.pack('<10I', 0, 0, event, buf+16, event, buf+32, 0, 0, 1, x | y << 16))
        self.call(self.word(0x160b600), buf)

    def slide(self, x, y):
        old, jobs = self.val('fx_saved'), len(self.jobs)
        self.touch(0x400d0, 220, y)
        self.touch(0x400d3, x, y)
        self.assertNotEqual(self.val('fx_drag'), 0)
        self.assertEqual((self.val('fx_saved'), len(self.jobs)), (old, jobs))
        self.touch(0x400d1, x, y)
        self.assertEqual(self.val('fx_drag'), 0)

    def prepare_flush(self):
        self.put(t.MASK, 1)
        self.put(0x416d6ad0, 0x43218000)
        self.put(0xc09b2c40, 0x03020100)
        self.call(0x15db234, 1)
        self.copies.clear()

    def frame(self):
        self.assertEqual(self.requests, [(S['fx_redraw'], 1)])
        self.call(*self.requests.pop())
        self.call(0x15db234, 1)
        self.assertEqual(self.copies, [(12320000, 13143296, 25920)])
        self.copies.clear()
        return bytes(self.u.mem_read(0x43218000 + 87*720, 720))

    def test_visible_before_release(self):
        self.prepare_flush()
        self.touch(0x400d0, 404, 87)
        first = self.frame()
        self.assertEqual(first[404], 0xdb)
        self.touch(0x400d3, 580, 87)
        second = self.frame()
        self.assertEqual((second[404], second[580]), (0xe3, 0xdb))
        self.assertNotEqual(first[630:696], second[630:696])
        self.assertFalse(self.jobs)
        self.assertEqual(self.val('fx_saved'), 0)
        self.touch(0x400d1, 580, 87)
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(self.val('fx_saved') & 255, 93)

    def test_slow_drag_without_move_messages(self):
        from touchsim import Sim
        sim = Sim()
        self.prepare_flush()
        sizes, events = [], []
        for i in range(102):
            self.ms = 1000 + i*10
            state = 1 if i == 0 else 3 if i == 101 else 2
            sim.report(self.ms, (state, min(608, 208+i*4), 137))
            self.u.mem_write(0xc1469c48, bytes(sim.e.read_bytes(0xc1469c48, 28)))
            for _, event, _, x, y, _, _ in sim.out:
                events.append(event)
                self.touch(event, x, y)
            sim.out.clear()
            if i % 10 == 0:
                self.call(S['fx_tick'], self.ms)
            if self.requests:
                self.frame()
                sizes.append(self.val('fx_drawn') >> 8 & 255)
            if state != 3:
                self.assertFalse(self.jobs)
        self.assertNotIn(0x400d3, events)
        self.assertIn(0x400d1, events)
        self.assertEqual(sorted(set(sizes)), list(range(7)))
        self.assertEqual(self.val('fx_saved') >> 8 & 255, 6)
        self.assertEqual(len(self.jobs), 1)

    def test_full_width_quick_grid(self):
        self.put(t.PAGE, 0x1741000)
        self.put(0x1741000, 0x4002)
        self.put(0x416d6b18, 0)
        self.put(0x416d5b40, 0)
        for y, action in ((59, 100), (60, 0), (83, 0)):
            for x in (0, 79, 719):
                self.assertEqual(self.call(0x15f7195, x | y << 16), action)
        for y in (84, 215, 216, 347, 348, 479):
            for x in range(720):
                self.assertEqual(self.call(0x15f7195, x | y << 16),
                                 1 + 4*((y-84)//132) + x//180, (x, y))
        for index in range(12):
            self.call(0x15f1551, index+1)
            self.assertEqual(struct.unpack('<4I', self.u.mem_read(0x416d6d34, 16)),
                             (180*(index % 4), 86+132*(index//4), 178, 130))

    def test_options_shared_with_settings(self):
        self.put(t.PAGE, 0x1741000)
        for sub, columns, settings_width in ((2, 3, 173), (3, 2, 260), (4, 1, 520)):
            self.put(0x416d6b18, sub)
            for page in (0x4002, 0xb00, 0xb01):
                self.put(0x1741000, page)
                x, width = (0, 720//columns) if page == 0x4002 else (176, settings_width)
                for col in range(columns):
                    self.call(0x15ea961, 0x160ed50+(sub-1)*8, col, 0x1742000)
                    left, top, w, h = struct.unpack('<4I', self.u.mem_read(0x1742000, 16))
                    self.assertEqual((left, w), (x+col*width, width), (sub, page, col))
                    for tx in (left, left+w-1):
                        self.assertEqual(self.call(0x15f7195, tx | (top+h//2) << 16), col+1)

    def test_pull_down_tabs_and_buttons(self):
        filters, pair, film = 0x160f684, 0x160f720, 0x160f798
        for table in (filters, pair, film):
            for x in (0, 79, 80, 719):
                self.assertEqual(self.call(0x15f3cc0, table, x | 20 << 16), 20)
                self.assertEqual(self.call(0x15f3cc0, table, x | 380 << 16), 16)
            self.assertEqual(self.call(0x15f3cc0, table, 150 << 16), 0)
        for table, x, y, action in ((filters, 24, 290, 49), (filters, 359, 290, 49),
                                    (filters, 360, 290, 50), (filters, 695, 290, 50),
                                    (filters, 368, 238, 44), (filters, 369, 238, 45),
                                    (filters, 534, 238, 46), (pair, 64, 307, 30),
                                    (pair, 420, 155, 24), (film, 64, 240, 8),
                                    (film, 600, 240, 14), (film, 64, 306, 15)):
            self.assertEqual(self.call(0x15f3cc0, table, x | y << 16), action, (table, x, y))

    def test_full_width_animation(self):
        for i in (0, 1, 5, 6, 7, 8, 9, 10, 13, 14, 15):
            x, y, w, h, distance, flags, page = struct.unpack('<7H', self.u.mem_read(0x160feec+i*14, 14))
            self.assertEqual((x, w), (176, 520) if 7 <= i <= 10 else (0, 720))
            self.assertEqual(distance, w if flags & 1 else h)
        for start, end in ((24, 116), (116, 24)):
            self.assertEqual([self.call(0x15e7c37, start, end, d) for d in range(0, 721, 180)],
                             [start+(end-start)*i//4 for i in range(5)])
        self.put(t.PAGE, 0x1741000)
        self.put(0x1741000, 0x4000)
        self.put(t.VIEW+0xd0, (t.DEST-0x40000000) >> 2)
        self.put(t.VIEW+0x250, (t.MENU-0x40000000) >> 2)
        src = bytes(range(256))*(t.N//256)
        self.u.mem_write(t.MENU, src)
        expected = bytearray(self.u.mem_read(t.DEST, t.N))
        for top, bottom in ((0, 60), (356, 380)):
            expected[top*720:bottom*720] = src[top*720:bottom*720]
        self.call(0x15f4781)
        self.assertTrue(self.u.mem_read(t.DEST, t.N) == expected)

    def test_drag_save_reload(self):
        self.slide(404, 87)
        self.assertEqual(self.val('fx_saved'), 0x61000631)
        self.slide(336, 137)
        self.slide(532, 187)
        self.assertEqual(self.val('fx_saved'), 0x61510231)
        self.assertEqual(self.word(SETUP), 0x58011221)
        self.assertEqual(len(self.jobs), 3)
        # Late file jobs must not overwrite a newer choice.
        for proc, arg in reversed(self.jobs):
            self.assertEqual(proc, S['fx_store'])
            self.put(0x1742000, arg)
            self.call(proc, 0x1742000)
        self.assertEqual(self.card[FILE], struct.pack('<II', 0x61510231, 0x9eaefdce))
        self.put(S['fx_saved'], 0)
        self.call(S['fx_load'])
        self.assertEqual(self.val('fx_saved'), 0x61510231)
        self.assertEqual(self.requests, [(S['fx_redraw'], 1)])
        self.put(t.PAGE, t.PHOTO)
        self.call(*self.requests.pop())
        self.assertEqual(self.val('fx_queued'), 0)
        self.assertFalse(self.copies)

    def test_endpoints_and_invalid_card(self):
        for bad in (0x61000700, 0x61650000, 0x61000065, 0x62000000):
            self.card[FILE] = struct.pack('<II', bad, bad ^ 0xffffffff)
            self.call(S['fx_load'])
            self.assertFalse(self.val('fx_saved'))
        for data in (b'', b'\xff'*7, b'\x01\x02\x03\x61'*2, b'\0'*9):
            self.card[FILE] = data
            self.call(S['fx_load'])
            self.assertFalse(self.val('fx_saved'))
        self.put(0xc14010d0, 0)
        self.slide(690, 87)
        self.slide(690, 187)
        for r in range(7):
            self.slide(208 + round(400*r/6), 137)
            self.assertEqual(self.val('fx_saved'), 0x61640064 | r << 8)
        self.slide(180, 187)
        self.slide(180, 87)
        self.assertEqual(self.val('fx_saved'), 0x61000600)
        self.assertEqual(self.word(SETUP), 0x58000221)
        self.assertFalse(self.jobs)

    def test_exposure_latch(self):
        self.assertEqual(self.word(0x15e1358), t.bl(0x15e1358, S['fx_exposure']))
        self.put(0x416d6a6c, 0xfff8)
        self.put(SETUP, 0x58011221)
        queued = []
        for i in range(16):
            self.put(S['fx_saved'], 0x61000000 | (100-i) << 16 | (i % 7) << 8 | (i+1))
            queued.append(self.call(S['fx_exposure']))
        self.put(S['fx_saved'], 0)
        for i, how in enumerate(queued):
            self.call(S['fx_strength'], 0x1741000, how)
            expected = (4+(176*(i+1)+50)//100, i % 7, (560*(100-i)+50)//100)
            self.assertEqual(tuple(self.word(0x1741000+j) for j in (0, 4, 12)), expected)


@unittest.skipUnless('fx_strength' in S, 'requires V61 effects sliders')
class JpegEffects(unittest.TestCase):
    def setUp(self):
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        for base, size in ((t.BASE, 0xd0000), (0xc1b40000, 0xa0000), (0x416a0000, 0x40000),
                           (0xc15bc000, 0x1000), (0x2000, 0x1000), (0x2000000, 0x10000),
                           (0x47000000, 0x400000), (0x49000000, 0x400000), (0x4a000000, 0xa000)):
            u.mem_map(base, size)
        u.mem_write(t.BASE, t.MODULE)
        self.write(0x2bf0, 0xe12fff1e)  # hardware service
        self.write(0xc15bc210, 0x2001000)
        u.mem_write(0x2001021, b'\x14')

    def write(self, addr, *words):
        self.u.mem_write(addr, struct.pack('<%dI' % len(words), *words))

    def execute(self, addr, *args, stop=0x200f000):
        sp, u = 0x200e000, self.u
        for i, v in enumerate(args[:4]):
            u.reg_write(UC_ARM_REG_R0+i, v)
        if len(args) > 4:
            self.write(sp, *args[4:])
        u.reg_write(UC_ARM_REG_SP, sp)
        u.reg_write(UC_ARM_REG_LR, stop)
        u.emu_start(addr, stop, timeout=15_000_000)
        self.assertEqual((u.reg_read(UC_ARM_REG_PC), u.reg_read(UC_ARM_REG_SP)), (stop, sp))

    def render(self, w, h, grain, radius, halo=0, expired=0, highlights=False):
        st, pm, pv = 0x200e070, 0x2000200, 0x2000300
        main, view, thumb = 0x47000000, 0x49000000, 0x4a000000
        self.write(st, 0, 0, 0, 0, 0, 0, expired, 175, 0)
        self.write(S['fx_shots']+4, 0x61000000 | grain | radius << 8 | halo << 16)
        self.write(0x200e03c, 0x10004)
        self.execute(0x15e67eb, stop=0x15e67f2)
        self.assertEqual(struct.unpack('<9I', self.u.mem_read(st, 36)),
                         (4+(176*grain+50)//100 if grain else 0, radius, 0,
                          (560*halo+50)//100, 0, 0, expired, 175, 1))
        for desc, addr, width, height in ((pm, main, w, h), (pv, view, 640, 480)):
            self.write(desc, addr, width, height, width//2)
            val = np.full((height, width*2), 128, np.uint8)
            if highlights:
                val[:, ::2] = 52
                val[height//4:height*3//4, width//2:width*3//2:2] = 250
            self.u.mem_write(addr, val.tobytes())
        ends = (main+2*w*h, view+2*640*480, thumb+2*160*120)
        guard = b'\xbb'*256
        for addr in ends:
            self.u.mem_write(addr, guard)
        self.execute(0x15e3b2c, 0xc1b40000, st, pm, pv, thumb, 160, 120, 0)
        for addr in ends:
            self.assertEqual(self.u.mem_read(addr, len(guard)), guard)
        return np.frombuffer(self.u.mem_read(main, 2*w*h), np.uint8).reshape(h, w*2)

    def test_grain_sizes(self):
        for w, expired in ((3072, 0), (1024, 0), (1024, 2)):
            textures, amps, samples = [], [], []
            for radius in range(7):
                pixels = self.render(w, 128, 80, radius, expired=expired)
                # The M1 stores adjacent lumas in reverse order.
                y = pixels[:, ::2].reshape(128, -1, 2)[:, :, ::-1].reshape(128, w).astype(float)
                amps.append(y.std())
                textures.append(sum(np.diff(y, axis=i).std() for i in (0, 1))/amps[-1])
                if w == 3072 and radius in (0, 3, 6):
                    samples.append(y[:, 320:448].astype(np.uint8))
            self.assertTrue(np.all(np.diff(textures) < 0), (w, expired, textures))
            self.assertLess(max(amps)/min(amps), 1.1, (w, expired, amps))
            if samples and t.SHOTS:
                Path(t.SHOTS).mkdir(parents=True, exist_ok=True)
                im = Image.fromarray(np.concatenate(samples, axis=1))
                im.resize((1152, 384), Image.Resampling.NEAREST).save(Path(t.SHOTS)/'grain.png')

    def test_grain_and_halo_strength(self):
        off = self.render(1024, 768, 0, 3, highlights=True).astype(int)
        grain, halo = [], []
        for value in (0, 1, 10, 25, 50, 75, 100):
            grain.append(self.render(1024, 128, value, 3)[:, ::2].std())
            bright = self.render(1024, 768, 0, 3, value, highlights=True)
            halo.append(np.abs(bright-off).sum())
        for series in (grain, halo):
            self.assertEqual(series[0], 0)
            self.assertTrue(np.all(np.diff(series) > 0), series)


@unittest.skipUnless(os.getenv('M1_VIDEO_IMAGE') and 'fx_strength' in S, 'requires V61 RTOS image')
class EffectsCard(unittest.TestCase):
    def write_sliders(self, image, card, reader):
        import test_tncs_fhd as video
        c = video.boot(image, t.MODULE, card)
        c.w32(t.PAGE, 0x416d45ac)
        c.w32(0x416d6ac4, 0)
        c.call_gui(0x14b544)
        c.run(150)
        c.w32(0x416d6acc, 1)
        c.w32(0x416d6ad0, 0x43218000)
        c.w32(0x416d5b30, 1)
        c.skip(0x4b5b8, 'display flush', ret=0)
        for x, y in ((404, 87), (336, 137), (532, 187)):
            for event in (0x400d0, 0x400d3, 0x400d1):
                down, tx = event != 0x400d1, 220 if event == 0x400d0 else x
                touch = c.block(1, tx | y << 16, 0xffffffff, 0xffffffff, 0, 0)
                c.w32(0xc1469c4c, (tx if down else 65535) << 16)
                c.w32(0xc1469c50, y if down else 65535)
                c.w32(0xc1469c58, int(down) << 16)
                c.call_gui(0x1499cc, 0xc09bbf58, c.block(0, 0, event, c.block(event, touch)))
                c.run(38)
            c.run(150)
        r = reader(c.disk)
        files = r.tree()
        data = r.read(files['/M1FX.BIN'])
        self.assertEqual(data, struct.pack('<II', 0x61510231, 0x9eaefdce))
        self.assertEqual(c.r32(SETUP) & 0x13000, 0x11000)
        self.assertFalse(c.errors or r.problems)
        return c.r32(SETUP), data

    def shot(self, card, reader):
        import camera
        from f3_camera_drill import virtual_module
        image = Path(os.environ['M1_VIDEO_IMAGE'])
        setup, data = self.write_sliders(image, card, reader)
        gc.collect()
        c = camera.Camera(file=str(image), card=card, verbose=False)
        virtual_module(c, t.MODULE)
        virtual_module(c, data, 'M1FX.BIN')
        before = reader(c.disk).tree()
        c.boot()
        c.settings()
        c.w32(SETUP, setup)  # flash settings service isn't modeled
        c.card_in()
        c.liveview()
        c.run(1400)
        self.assertEqual(c.r32(S['fx_saved']), 0x61510231)
        calls = []

        def trace(m):
            calls.append(m.r[15])
            if m.r[15] == 0x15e3b2c:
                self.assertEqual(struct.unpack('<4I', m.read_bytes(m.r[1], 16)), (90, 2, 0, 454))

        path = [S['fx_exposure'], S['fx_strength'], 0x15e3b2c, 0x15e6852]
        for pc in path:
            c.code_hooks[pc] = trace
        c.gui(0x7d09c, c.block(0, 0, 0))
        c.run(700)
        c.gui(0x7d14c, c.block(0, 0, 0, 0))
        c.after(150, lambda m: m.gui(0x7d198, m.block(0, 0, 0, 0)))
        c.run(7400)
        self.assertEqual(calls, path)
        self.assertFalse(c.errors or c.r32(0xc1513908) or c.r32(0xc14098a0))
        r = reader(c.disk)
        after = r.tree()
        self.assertEqual(r.read(after['/M1PLUS.BIN']), t.MODULE)
        self.assertEqual(r.read(after['/M1FX.BIN']), data)
        name, = [key for key in after.keys()-before.keys() if key.endswith('.JPG')]
        encoded = r.read(after[name])  # hardware encoder supplies a mock payload
        self.assertEqual((encoded[:2], encoded[-2:]), (b'\xff\xd8', b'\xff\xd9'))
        self.assertFalse(r.problems)

    def test_fat32(self):
        import cardread
        self.shot('fat32', cardread.Fat32Reader)

    def test_exfat(self):
        import cardread
        self.shot('exfat', cardread.ExFatReader)
