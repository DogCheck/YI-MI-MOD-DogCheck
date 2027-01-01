"""Capture a Live JPEG on a virtual SD with the actual V52 module and PCM model."""
import json
import os
from pathlib import Path
import unittest


@unittest.skipUnless(os.getenv('M1_ISP_IMAGE') and os.getenv('M1_PEAK_BUILD'), 'needs f3 + built module')
class TestLiveTransfer(unittest.TestCase):
    def test_live_file(self):
        from camsim import Cam, files, index, half, press, release
        from f3_camera_drill import virtual_module

        build = Path(os.environ['M1_PEAK_BUILD'])
        sym = json.loads((build/'symbols.json').read_text(encoding='utf8'))
        self.assertIn('ext_snd_pcm_buf', sym)
        module = (build/'M1PLUS.BIN').read_bytes()
        c = Cam(mod=False, file=os.environ['M1_ISP_IMAGE'], card='exfat')
        virtual_module(c, module)
        c.boot()
        c.settings()
        c.card_in()
        c.call_gui(0x2EF7EC)
        c.photo_page()
        c.shown()
        c.w32(0xC1411084, 0)  # LIVE on
        c.w32(0xC1411090, 0x52241200)  # no film roll active
        c.liveview()
        c.run(900)
        self.assertEqual(c.r32(sym['preview_ready']), 1)
        c.skip(0xF479C, 'settings flash', ret=1)
        c.skip(0x2866C, 'UI acknowledgement', ret=0)
        _, before = files(c)
        shutter = 0xC15147C8
        c.w32(shutter, 1)
        half(c)
        c.run(2200)
        c.w32(shutter, 2)
        press(c)
        c.after(150, release)
        c.after(180, lambda m: m.w32(shutter, 4))
        c.run(4800)
        self.assertFalse(c.errors)
        reader, after = files(c)
        path, = [p for p in after.keys()-before.keys() if p.upper().endswith('.JPG')]
        jpeg = reader.read(after[path])
        self.assertEqual(reader.read(after['/M1PLUS.BIN']), module)
        self.assertFalse(reader.problems)
        clip = index(jpeg)
        self.assertIsNotNone(clip, (len(jpeg), len(c.jpgs), c.slog[:3]))
        self.assertEqual(clip['ver'], 2)
        self.assertTrue(clip['ok'] and clip['okpics'] and clip['n'] > 0)
        self.assertEqual((clip['rate'], clip['ch']), (48000, 1))
        self.assertTrue(any(clip['snd']), c.slog[:3])
        starts = [row[3:5] for row in c.slog if row[1:3] == ('START', 'rec')]
        self.assertTrue(starts)
        self.assertEqual(set(starts), {('0x1d4b0000', '0x1d4dee00')})

        # Ask the linked transfer engine for the size of this exact SD file.
        c.write_bytes(sym['g_target_path'], path.replace('/', '\\').encode('ascii') + b'\0')
        self.assertEqual(c.call_gui(sym['scan_latest_dcim_files'], 1), 1)
        layout = build/'memory.json'
        stride = json.loads(layout.read_text())['mta_file_item_bytes'] if layout.exists() else 156
        self.assertEqual(c.r32(sym['g_files'] + stride - 12), len(jpeg))
        self.assertLess(clip['photo'], len(jpeg))
        # LTO drops the unused context argument. Seek to PCM + both index sectors.
        scratch = 0x41622600 if 'share_open' in sym else 0x4164D780
        for offset in range(len(jpeg)-1536, len(jpeg), 512):
            self.assertEqual(c.call_gui(sym['m1_file_rd'], 0, offset, scratch, 512), 512)
            self.assertEqual(c.read_bytes(scratch, 512), jpeg[offset:offset+512])
        c.write_bytes(sym['g_target_path'], b'\\DCIM\\604YICAM\\GONE.JPG\0')
        self.assertEqual(c.call_gui(sym['scan_latest_dcim_files'], 1), 0)
        self.assertEqual(c.r32(sym['mta_st'] + 24), 0)
        if 'share_open' in sym:
            # Cam has no playback display interrupts. Seed the mounted index
            # as in sim/job.py, then use the stock lookup and file-task queue.
            pick = 0x416cdb00 if 'sound_load' in sym else 0x41624600
            folder, name = path.split('/')[-2:]
            c.write_bytes(0xc14038d4, folder.encode('ascii') + b'\0')
            c.w32(0xc1409418, 1)
            c.w32(0xc1409414, 0)
            c.w16(0xc14c48d4, 1)
            c.w32(0xc14093ec, 0)
            c.w32(0xc1409408, 1)
            c.w32(0xc14093c4, 0)
            c.w32(0xc1700100, 0)
            c.write_bytes(0x42b7f400, name.replace('.', '').encode('ascii')+b' '+bytes(8))
            c.call_gui(sym['share_open'])
            c.run(800)
            self.assertEqual(c.r32(pick+4), 1)
            self.assertEqual(c.r32(pick+28), 1)
            self.assertEqual(c.r32(0xc14093c4), 0)
            self.assertEqual(c.read_bytes(pick+312, 28).rstrip(b'\0'), path.replace('/', '\\').encode('ascii'))
        self.assertFalse(c.errors)
        print('Live:', path, len(jpeg), 'bytes, frames:', clip['n'], 'PCM:', len(clip['snd']))
        target = build.parent/'qa'/'live.jpg'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(jpeg)


if __name__ == '__main__':
    unittest.main()
