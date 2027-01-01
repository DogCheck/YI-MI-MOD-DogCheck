"""Portable converter, ARM decoder, and V61 screen task on a virtual SD card."""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

import numpy as np
from PIL import Image

EXE=Path(os.getenv('M1_OFF_EXE','out/shutdown/M1关机动画工具.exe')).resolve()
FB=0x43218000
N=720*480
DATA=0x41612200


def wrap(body):
    body+=bytes(-len(body)%4)
    return b'M1O1'+struct.pack('<I',zlib.crc32(body))+body


def decode(blob):
    assert 16<=len(blob)<=65536 and len(blob)%4==0
    assert blob==wrap(blob[8:])
    scale,count,reserved=struct.unpack_from('<BBH',blob,8)
    assert scale in (1,2,3,4,5,6,8,10,12) and 1<=count<=12 and not reserved
    pos=12
    frames=[]
    for _ in range(count):
        length,ms=struct.unpack_from('<HH',blob,pos)
        assert ms>=80
        pos+=4
        end=pos+length
        out=bytearray()
        for _ in range(480//scale):
            row=bytearray()
            while len(row)<720//scale:
                t=blob[pos];pos+=1
                n=(t&127)+1
                if t&128:
                    row.extend(bytes([blob[pos]])*n);pos+=1
                else:
                    row.extend(blob[pos:pos+n]);pos+=n
            assert len(row)*scale==720
            out.extend(row)
        assert pos==end
        a=np.frombuffer(out,np.uint8).reshape(480//scale,720//scale)
        frames.append((ms,a.repeat(scale,0).repeat(scale,1).tobytes()))
    assert len(blob)-pos<4 and not any(blob[pos:]) and sum(t for t,_ in frames)<=1500
    return frames


@unittest.skipUnless(EXE.exists(),'build M1OffTool and set M1_OFF_EXE')
class OffTool(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='M1 动画 ')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.file=self.root/'M1OFF.BIN'

    def run_tool(self,*args,ok=True):
        r=subprocess.run([EXE,'--cli','--out',self.root,*args],capture_output=True,timeout=30)
        self.assertEqual(r.returncode==0,ok,r.stderr)
        if ok:return decode(self.file.read_bytes())

    def test_still_crop_and_backup(self):
        png=self.root/'白 色.png'
        Image.new('RGB',(140,140),'white').save(png)
        fade=self.run_tool(png)
        self.assertGreater(len(fade),2)
        self.assertEqual(fade[0][1][0],0x57)
        self.assertEqual(fade[0][1][240*720+360],0xdb)
        self.assertEqual(fade[-1][1],b'\x57'*N)
        old=self.file.read_bytes()
        frames=self.run_tool('--hold','--crop','--ms','600',png)
        self.assertEqual(frames,[(600,b'\xdb'*N)])
        self.assertEqual((self.root/'M1OFF.BIN.bak').read_bytes(),old)
        current=self.file.read_bytes()
        bad=self.root/'bad.jpg';bad.write_bytes(b'corrupt image file')
        for args in [(bad,),('--ms','1501',png),(self.root,),('--ms','0',png)]:
            self.run_tool(*args,ok=False)
        self.assertEqual(current,self.file.read_bytes())
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_gif_sequence_and_budget(self):
        f=[Image.new('RGB',(180,120),c) for c in ('red','white','black')]
        gif=self.root/'三帧.gif'
        f[0].save(gif,save_all=True,append_images=f[1:],duration=[300,600,300])
        frames=self.run_tool(gif)
        self.assertEqual([px[0] for _,px in frames],[0xf3,0xdb,0x57])
        self.assertGreater(frames[1][0],frames[0][0]);self.assertEqual(sum(t for t,_ in frames),1200)
        files=[self.root/name for name in ('01.bmp','02.jpg','03.png')]
        for im,path in zip(f,files):im.save(path)
        frames=self.run_tool(*reversed(files))
        self.assertEqual([px[0] for _,px in frames],[0xf3,0xdb,0x57])
        rng=np.random.default_rng(8231)
        paths=[]
        for i in range(12):
            path=self.root/f'frame{i:02d}.png';paths.append(path)
            Image.fromarray(rng.integers(0,256,(80,120,3),dtype=np.uint8)).save(path)
        self.assertEqual(len(self.run_tool(*paths)),12)
        self.assertGreater(self.file.read_bytes()[8],1)

    def test_preview(self):
        capture=self.root/'preview.png'
        subprocess.run([EXE,'--smoke-gui',capture],check=True,timeout=15)
        with Image.open(capture) as pic:
            a=np.asarray(pic.convert('RGB'))
            self.assertGreater((a.max(2)<10).sum(),110000)
            self.assertGreater(((a[:,:,0]>200)&(a[:,:,1]>100)&(a[:,:,2]<50)).sum(),90)

    @unittest.skipUnless(os.getenv('M1_VIDEO_IMAGE'),'requires paired V61 ROM')
    def test_screen_task(self):
        import camera
        from f3_camera_drill import virtual_module
        build=Path(os.environ['M1_PEAK_BUILD']);s=json.loads((build/'symbols.json').read_bytes())
        frames=self.run_tool('--example')
        c=camera.Camera(file=os.environ['M1_VIDEO_IMAGE'],card='exfat',verbose=False)
        virtual_module(c,(build/'M1PLUS.BIN').read_bytes())
        virtual_module(c,self.file.read_bytes(),'M1OFF.BIN')
        c.boot();c.settings();c.card_in();c.liveview();c.run(1200)
        self.assertEqual(c.r32(s['off_bytes']),self.file.stat().st_size)
        self.assertEqual(bytes(c.read_bytes(DATA,c.r32(s['off_bytes']))),self.file.read_bytes())
        self.assertEqual(c.r32(0x148f88),0xeb0011bf)  # first-boot image untouched
        self.assertEqual(c.r32(0x25c08),0x15f869d)
        self.assertEqual(0x28998+(c.r32(0x28990)&0xffffff)*4,s['shutdown_wait'])
        c.call_gui(0x12725c,0xc140f52c)
        c.call_gui(0x214f74,720);c.call_gui(0x214f7c,480);c.w32(0xc1417dc8,255)
        c.w8(0xc09b5210,255);c.call_gui(0x5270c)
        c.skip(0x59ee0,'model AF rectangle acknowledgement',ret=0)
        c.w32(0x416d6acc,1);c.w32(0x416d6ad0,FB);c.w32(0x416d5b30,1)
        c.w32(0xc1417dcc,c.r32(0x25c08));c.w32(0xc1417dd0,255);c.w8(0xc1417dd4,0)
        c.w32(s['sp_on'],1)
        def dma(m):
            dst,src,n=m.r[:3]
            if src==0xc86000:
                self.assertEqual((dst,n),(0xbbd000,N//4))
                sent.append(bytes(m.read_bytes(FB,n*4)))
            m.r[0]=1
            return True
        sent=[];stock=[]
        c.hooks[0x1afc4]=dma
        c.code_hooks[0x148ef8]=lambda m:stock.append(m.ms())
        # Exercise the original 0x80 event (including both branches) between
        # the display task's receive and the next loop iteration.
        saved={};start=[]
        def enter(m):
            for i in (4,5,6,14):saved[i]=m.r[i]
            m.r[6]=0xc140f52c
        def leave(m):
            for i,value in saved.items():m.r[i]=value
            return True
        c.code_hooks[0x28960]=enter
        c.hooks[0x289c8]=leave
        c.code_hooks[s['shutdown_wait']]=lambda m:start.append((m.ms(),len(sent)))
        ms=c.r32(0xc140f594)
        self.assertEqual(ms,2000)
        c.call_gui(0x28960,0x80)
        self.assertEqual([n for _,n in start],[1])
        self.assertAlmostEqual(c.ms()-start[0][0],ms,delta=10)
        self.assertEqual(c.r32(s['off_pending']),0)
        self.assertFalse(stock);self.assertFalse(c.errors)
        self.assertEqual(len(sent),len(frames))
        for i,(buf,(_,expected)) in enumerate(zip(sent,frames)):
            self.assertTrue(buf==expected,f'LCD frame {i} mismatch')


@unittest.skipUnless(os.getenv('M1_PEAK_BUILD'),'requires built module')
class OffARM(unittest.TestCase):
    def setUp(self):
        import test_soft_peak as t
        self.t=t
        self.s=t.SYMS
        class WithClock(t.SoftPeak):
            def service(self,u,pc,size,data):
                if pc==t.SYMS['dly_tsk']:self.ms+=self.reg(0)
                super().service(u,pc,size,data)
        c=self.c=WithClock();c.setUp()
        c.card={};c.put(0x25c08,0x15f869d)
        for name in ['file_size','file_read','file_close']:
            a=self.s[name];c.u.hook_add(t.uc.UC_HOOK_CODE,c.service,begin=a,end=a)
        self.body=bytes([12,2,0,0])+b''.join(struct.pack('<HH',80,200)+bytes([187,color])*40 for color in (0xdc,0xdb))

    def load(self,data):
        c=self.c
        c.card[b'\\M1OFF.BIN']=data
        c.call(self.s['shutdown_load']);c.call(self.s['shutdown_install'])
        return c.val('off_bytes')

    def test_fail_closed(self):
        c=self.c;b=self.body;a=wrap(b)
        bad=[None,b'',a[:-1],a[:-4],a+b'\0'*4,b'X'*65540,a[:19]+b'X'+a[20:]]
        for idx,value in [(0,0),(0,7),(1,13),(1,1),(2,1),(4,0),(5,255),(6,0),(7,6),(8,188),(8,186),(8,120)]:
            bad.append(wrap(b[:idx]+bytes([value])+b[idx+1:]))
        for malformed in bad:
            self.assertEqual(self.load(malformed),0)
            self.assertEqual((c.word(0x1272dc),c.word(0x28990)),(0xea008705,0xeb05b795))
        c.put(0x28970,0);self.assertEqual(self.load(a),len(a))
        self.assertEqual((c.word(0x1272dc),c.word(0x28990)),(0xea008705,0xeb05b795))

    def test_screen_guards_and_one_shot(self):
        s=self.s;c=self.c;t=self.t
        a=wrap(self.body);self.assertEqual(self.load(a),len(a))
        self.assertEqual(c.word(0x28990),t.bl(0x28990,s['shutdown_wait']))
        stock=[];self.busy=False
        def service(u,pc,size,data):
            if pc==0x148ef8:stock.append(1)
            c.service(u,pc,size,data)
            if pc==s['sem_take'] and self.busy:u.reg_write(t.UC_ARM_REG_R0,0xffffffff)
        for pc in [0x148ef8,0x14d730,0x14d74c,0x14d81c,0x129390,s['osd_begin'],s['osd_end'],s['sem_take'],s['sem_give']]:
            c.u.hook_add(t.uc.UC_HOOK_CODE,service,begin=pc,end=pc)
        for addr,value in [(0xc09d0628,1920),(0xc09d062c,1080),(0xc150b2bc,1),(0xc09b2c40,4)]:
            old=c.word(addr);c.put(addr,value);c.call(0x1272dc);c.put(addr,old)
            self.assertFalse(c.val('off_pending'))
        self.assertEqual(len(stock),4)
        c.put(FB-4,0x76543210);c.put(FB+N,0xff001122);c.put(0x41622600,0x89abcdef)
        for busy,warning in [(True,False),(False,True),(False,False)]:
            self.busy=busy;c.copies.clear();c.put(0x416d6b0c,int(warning));c.call(0x1272dc)
            self.assertEqual(c.word(FB),0xdcdcdcdc)
            start=c.ms
            c.call(0x28990,2000,until=0x28994)
            self.assertEqual(c.ms-start,2000)
            self.assertEqual(len(c.copies),int(not busy))
            self.assertEqual(c.word(FB),0xdcdcdcdc if busy else 0xdbdbdbdb)
            self.assertEqual(c.word(FB+N-4),0xdcdcdcdc if busy or warning else 0xdbdbdbdb)
            c.call(0x28990,2000,until=0x28994)
            self.assertEqual(len(c.copies),int(not busy))
        self.assertEqual([c.word(i) for i in (FB-4,FB+N,0x41622600)],[0x76543210,0xff001122,0x89abcdef])


if __name__=='__main__':unittest.main()
