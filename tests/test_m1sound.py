"""Exercise the portable sound converter and the ARM playback task on a virtual card."""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

import numpy as np

EXE = Path(os.getenv('M1_SOUND_EXE', 'out/sound/M1声音转换工具.exe')).resolve()


def impulse(rate, bits, channels, floating=False, seconds=.5):
    n = round(rate*seconds)
    t = np.arange(n)/rate
    noise = np.random.default_rng(799).uniform(-.7, .7, n)
    y = noise*np.exp(-t*18)+noise[::-1]*np.exp(-np.abs(t-.135)*60)
    if channels == 2:
        y = np.column_stack([y, y*.65]).flatten()
    if floating:
        raw = y.astype('<f4').tobytes()
    elif bits == 8:
        raw = (y*128+128).astype('u1').tobytes()
    else:
        raw = (y*(1<<(bits-1))).astype('<i4').view('u1').reshape(-1,4)[:,:bits//8].tobytes()
    align = channels * (bits//8)
    fmt = struct.pack('<IHHIIHH',16,3 if floating else 1,channels,rate,rate*align,align,bits)
    body = b'WAVEJUNK\x01\0\0\0x\0fmt '+fmt+b'data'+struct.pack('<I',len(raw))+raw
    return b'RIFF'+struct.pack('<I',len(body))+body


@unittest.skipUnless(EXE.exists(),'build M1SoundTool first')
class Sound(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='M1 测试 ')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.s=self.root/'快门 声.wav';self.f=self.root/'合焦.wav'
        self.s.write_bytes(impulse(44100,24,2));self.f.write_bytes(impulse(96000,32,1,True))
        self.shot=self.root/'M1SHOT.BIN';self.focus=self.root/'M1FOCUS.BIN'

    def cli(self,*args,ok=True):
        r=subprocess.run([EXE,'--cli','--out',self.root,*args],capture_output=True,timeout=12)
        self.assertEqual(r.returncode,0 if ok else 1,r.stderr)

    def check(self,path,size):
        blob=path.read_bytes();pcm=blob[8:]
        self.assertEqual(blob[:8],b'Y1S1'+struct.pack('<I',zlib.crc32(pcm)))
        self.assertEqual(len(pcm),size)
        self.assertEqual(pcm[:2]+pcm[-2:],bytes(4))
        peak=np.abs(np.frombuffer(pcm,'<i2').astype(int)).max()
        self.assertTrue(50<peak<=32440,peak)
        return blob

    def test_conversion(self):
        self.cli('--shutter',self.s,'--focus',self.f)
        first=self.check(self.shot,31200);other=self.check(self.focus,15360)
        self.cli('--shutter',self.s,'--shutter-start','100','--shutter-db','12')
        self.assertNotEqual(first,self.check(self.shot,31200))
        self.assertEqual(self.shot.with_suffix('.BIN.bak').read_bytes(),first)
        self.assertEqual(other,self.focus.read_bytes())
        for bits in (8,16,24,32):
            self.f.write_bytes(impulse(8000,bits,1,seconds=.01))
            self.cli('--focus',self.f);self.check(self.focus,1920)
        for rate in (22050,32000,48000,192000):
            self.f.write_bytes(impulse(rate,16,2))
            self.cli('--focus',self.f);self.check(self.focus,15360)
        self.cli('--focus',self.f,'--focus-start','120000',ok=False)
        fixture=self.f.read_bytes();saved=self.shot.read_bytes(),self.focus.read_bytes()
        for bad in (b'',b'RIFF'+bytes(50),fixture[:-8],fixture.replace(b'fmt ',b'JUNK')):
            self.f.write_bytes(bad);self.cli('--shutter',self.s,'--focus',self.f,ok=False)
        self.f.write_bytes(fixture)
        self.cli('--shutter',self.s,'--focus',self.f,'--focus-start','900',ok=False)
        self.assertEqual(saved,(self.shot.read_bytes(),self.focus.read_bytes()))
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_window(self):
        from PIL import Image
        pic=Path(os.getenv('M1_SOUND_PNG',str(self.root/'preview.png')))
        subprocess.run([EXE,'--smoke-gui',pic,self.s,self.f],check=True,timeout=12)
        with Image.open(pic) as img:
            self.assertGreater((np.asarray(img)[:,:,0]<210).sum(),30000)

    @unittest.skipUnless(os.getenv('M1_VIDEO_IMAGE'),'requires V61 test ROM')
    def test_arm(self):
        from camsim import Cam
        from f3_camera_drill import virtual_module
        build=Path(os.environ['M1_PEAK_BUILD']);sym=json.loads((build/'symbols.json').read_bytes())
        self.cli('--shutter',self.s,'--focus',self.f)
        c=Cam(mod=False,file=os.environ['M1_VIDEO_IMAGE'],card='exfat')
        virtual_module(c,(build/'M1PLUS.BIN').read_bytes())
        for p in (self.shot,self.focus):virtual_module(c,p.read_bytes(),p.name)
        virtual_module(c,struct.pack('<2I',0x61310005,0x9ecefffa),'M1USER.BIN')
        c.boot();c.settings();c.card_in();c.call_gui(0x2ef7ec);c.photo_page();c.shown();c.liveview();c.run(1200)
        self.assertEqual(c.r32(sym['sound_valid']),3);self.assertEqual(c.r32(sym['sound_options']),5)
        for path in (self.focus,self.shot):
            begin=len(c.slog)
            if path==self.focus:c.call_gui(0x14ebb4,0)
            else:c.call_gui(0x1814c,0x6014d8,70,1,1)
            c.run(550)
            starts=[r for r in c.slog[begin:] if r[1:3]==('START','play')]
            self.assertEqual(len(starts),1,c.slog[begin:]);a,b=map(lambda s:int(s,16),starts[0][3:5])
            self.assertEqual(c.read_bytes(a,b-a),path.read_bytes()[8:])
            self.assertTrue(any(r[1:3]==('STOP','play') for r in c.slog[begin:]))
            self.assertTrue(any(r[1:3]==('START','rec') for r in c.slog[begin:]))
        self.assertFalse(c.errors)
