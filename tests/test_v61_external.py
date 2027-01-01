"""Native DCF scanner on virtual cards with out-of-camera short names."""
import json
import os
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

import test_tncs_fhd as t
from test_v61_video import sample


@unittest.skipUnless(os.getenv('M1_VIDEO_IMAGE'), 'requires V61 firmware and PyAV')
class External(unittest.TestCase):
    def exercise(self, kind):
        import vdisk
        old = vdisk.example_card
        _, video = sample(1280, 720)
        build = Path(os.environ['M1_PEAK_BUILD'])
        sym = json.loads((build/'symbols.json').read_bytes())

        def card(*args, **kw):
            fs, dirs, files = old(*args, **kw)
            for folder, name in [('DCIM','CLIP.MP4'), ('EXTRA_A','TRIP.MP4'),
                                 ('603YICAM','TESTME12.MP4'), ('603YICAM','VID_0082.MP4'),
                                 ('EXTRA__B','OTHER.MOV'), ('EXTRA_A','IMG_0010.JPG'),
                                 (None,'OUTSIDE.MP4')]:
                cl = fs.addfile(dirs[folder] if folder else fs.root, name, len(video))
                fs.d.put(fs.c2l(cl[0]), video)
            fs.flush([fs.root, *dirs.values()])
            return fs, dirs, files

        with patch.object(vdisk,'example_card',card):
            c = t.boot(Path(os.environ['M1_VIDEO_IMAGE']), (build/'M1PLUS.BIN').read_bytes(), kind)
        # Same bulk-clear DMA as the upstream two-card drill.
        c.code_hooks[0x218734] = lambda m: m.write_bytes(0x40000000 | ((m.r[0]<<2)&0x1fffffff),
                                                        struct.pack('<I', m.r[2])*m.r[1])
        c.w32(0xc09bc0dc,0xc09cc7f0)
        self.assertEqual(c.call_gui(0xf36a8,0),0)
        def state():
            return (c.r32(0xc1409408), c.r32(0xc1409418), c.r32(0xc14093ac),
                    bytes(c.read_bytes(0xc14c3ac4,8)),bytes(c.read_bytes(0xc14c41cc,8)))
        orig = state()
        self.assertEqual(orig[1:3],(4,603))
        scan = sym['video_count']
        self.assertEqual((0x76488+(c.r32(0x76480)&0xffffff)*4)&0x3ffffff,scan)
        c.w32(sym['sound_options'],16)
        self.assertEqual(c.call_gui(scan,1),0)
        self.assertEqual(c.r32(0xc1409408),orig[0]+3,state())
        self.assertEqual(c.r32(0xc14093ac),603)
        ptr = c.alloc(256)
        last_folder = orig[0] - struct.unpack_from('<H',orig[3],6)[0] + 2
        for index, name in [(0,b'CLIP'),(1,b'TRIP'),(last_folder,b'TESTME12'),
                            (orig[0]+2,b'VID_0082'),(0,b'CLIP')]:
            c.call_gui(0xf6d2c,index)
            c.call_gui(0xf6df0)
            c.call_gui(0x2bff0,ptr,c.r32(0xc14093e8))
            self.assertEqual(bytes(c.read_bytes(ptr,8)).rstrip(b' \0'),name, (index, state()))
            self.assertEqual(c.call_gui(0x3107c,ptr),2)
            self.assertEqual(c.call_gui(0xf011c,ptr,0),0)
            self.assertEqual(c.call_gui(0xf2000,ptr+48,32),1)
            self.assertEqual(c.read_bytes(ptr+48,32),video[:32])
            c.call_gui(0xf0190,ptr+120)
        self.assertEqual(c.call_gui(0xf36a8,1),0)  # next still save
        self.assertEqual(state(),orig)
        self.assertEqual(c.r32(0xc1409404),82)
        self.assertEqual(c.call_gui(scan,1),0)
        c.w32(sym['sound_options'],0)
        self.assertEqual(c.call_gui(scan,1),0)
        self.assertEqual(state(),orig)
        self.assertFalse(c.errors)

    def test_exfat(self):
        self.exercise('exfat')

    def test_fat32(self):
        self.exercise('fat32')

    def test_video_only(self):
        import camera, vdisk
        from f3_camera_drill import virtual_module
        build = Path(os.environ['M1_PEAK_BUILD'])
        sym = json.loads((build/'symbols.json').read_bytes())
        fs = vdisk.ExFat()
        dcim = fs.mkdir(fs.root,'DCIM')
        _, data = sample(1280,720)
        clusters = fs.addfile(dcim,'SCENE.MP4',len(data))
        fs.d.put(fs.c2l(clusters[0]),data)
        fs.flush([fs.root,dcim])
        with patch.object(vdisk,'example_card',return_value=(fs,{'DCIM':dcim},[])):
            c = camera.Camera(file=os.environ['M1_VIDEO_IMAGE'],card='exfat',verbose=False)
        virtual_module(c,(build/'M1PLUS.BIN').read_bytes())
        # Allow the simulator's main queue to settle before the short mount.
        c.boot(); c.settings(); c.run(100); c.card_in(); c.liveview(); c.run(1100)
        c.code_hooks[0x218734] = lambda m: m.write_bytes(0x40000000 | ((m.r[0]<<2)&0x1fffffff),
                                                        struct.pack('<I', m.r[2])*m.r[1])
        c.w32(0xc09bc0dc,0xc09cc7f0)
        c.w32(sym['sound_options'],16)
        c.skip(0x20d30,'network playback',ret=1)
        self.assertEqual(c.call_gui(sym['video_count'],0),0)
        self.assertEqual(c.r32(0xc1409408),0)
        c.skip(0x20d30,'local playback',ret=0)
        self.assertEqual(c.call_gui(sym['video_count'],1),0)
        self.assertEqual(c.r32(0xc1409408),1)
        c.call_gui(0xf6d2c,0)
        c.call_gui(0xf6df0)
        ptr = c.alloc(256)
        c.call_gui(0x2bff0,ptr,c.r32(0xc14093e8))
        self.assertEqual(bytes(c.read_bytes(ptr,8)).rstrip(b' \0'),b'SCENE')
        self.assertEqual(c.call_gui(0xf011c,ptr,0),0)
        c.call_gui(0xf0190,ptr+120)
        self.assertEqual(c.call_gui(0xf36a8,1),0)
        self.assertEqual(c.r32(0xc1409408),0)
        self.assertFalse(c.errors)
