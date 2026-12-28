"""Run the actual v149 4003 handler in Unicorn, including its D1 history and repaint logic."""
import os,sys,unittest,struct,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.getenv('M1_LUT_TEST',ROOT.parents[1]/'outputs/lut_m9_v2'))
os.environ['M1_PEAK_BUILD']=str(OUT/'build')
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'tests')]
import test_soft_peak as T
import pack_m1_lut as pack
from PIL import Image
import numpy as np
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC,UC_ARM_REG_LR,UC_ARM_REG_R0

PANEL=0x416D5290
FB,MSG=0x43218000,0x1740000
MARK=0xC1411088
TAP=0x15F74F0
S=T.SYMS

class Page(unittest.TestCase):
    put,word,call,reg,val=T.SoftPeak.put,T.SoftPeak.word,T.SoftPeak.call,T.SoftPeak.reg,T.SoftPeak.val
    def service(self,u,pc,size,_):
        if pc==S['file_close'] and hasattr(self,'append_events'):
            self.append_events.append((pc,self.word(self.reg(0))))
            return self.ret(0)
        if hasattr(self,'idx'):
            if pc==S['file_open']:
                self.assertEqual(bytes(u.mem_read(self.reg(1),10)),b'\\M1LUT.IDX');return self.ret(0)
            if pc==S['file_size']:return self.ret(len(self.idx))
            if pc==S['file_read']:
                u.mem_write(self.reg(1),self.idx);self.put(self.reg(0)+12,len(self.idx));return self.ret(0)
        if pc==S['file_open']:
            self.assertEqual(bytes(u.mem_read(self.reg(1),11)),b'\\M1LUT.BIN\0')
            if self.offset is None:
                self.attach(S['file_read']);self.attach(S['file_close']);self.attach(S['file_size'])
            result=0 if self.data else 0xffffffff
            self.offset=0
        elif pc==S['file_read']:
            n=min(512,len(self.data)-self.offset)
            self.assertEqual(self.reg(2),n);self.assertEqual(self.reg(1),0x416A8400+self.offset)
            u.mem_write(self.reg(1),self.data[self.offset:self.offset+n]);self.offset+=n
            self.put(self.reg(0)+12,n);result=0
        elif pc==S['file_size']:result=len(self.data)
        elif pc==S['file_close']:result=0
        else:return T.SoftPeak.service(self,u,pc,size,_)
        self.ret(result)

    def attach(self,a):self.u.hook_add(UC_HOOK_CODE,self.service,begin=a,end=a)
    def ret(self,r):
        self.u.reg_write(UC_ARM_REG_R0,r);self.u.reg_write(UC_ARM_REG_PC,self.u.reg_read(UC_ARM_REG_LR))

    def init(self,data=None):
        self.offset=None
        self.data=data
        T.SoftPeak.setUp(self)
        u=self.u;u.mem_map(0x5de4c000,4096)
        self.put(0x5de4c834,0x5348)
        self.history=[];self.grid=[];self.sel=[];self.jobs=[];self.page=[];self.roll=0
        self.put(PANEL,0x4003);self.put(T.PAGE,PANEL);self.put(0x416D6E78,1);self.put(0xC150BD5C,1)
        self.put(MSG+12,MSG+32);self.put(MSG+36,MSG+64)
        self.u.mem_write(FB,bytes([20])*T.N)
        for a in (0x15E09BC,0x14B544,0x14930C,0x15A5B8,0x14D730,0x14C108,0x15F2A90,0x15E75AC,0x15FC864,0x15E6A74,0x15E7A08,0x15DB34):
            u.hook_add(UC_HOOK_CODE,self.on_call,begin=a,end=a)

    def on_call(self,u,pc,size,_):
        r=self.reg;val=0
        if pc==0x15E09BC:self.history.append((r(0),r(1)))
        elif pc==0x14B544:self.put(0xc142459c,0)
        elif pc==0x15F2A90:self.grid.append((r(0),r(1)))
        elif pc==0x14930C:self.page.append(r(1))
        elif pc==0x15DB34:
            if r(0)==9:self.props[11]=0
            if r(0)==11:self.props[9]=2
            if r(0) in (2,3,5,8,9,11,13,14,0x66):
                self.props[r(0)]=r(1);self.ret(0);return
            self.sel.append((r(0),r(1),r(2)))
            # Model only the property dispatcher: run the linked setter now,
            # before the native animation compares the effective selection.
            u.reg_write(UC_ARM_REG_R0,r(1));u.reg_write(UC_ARM_REG_PC,S['lut_set']);return
        elif pc==0x15E6A74:val=self.roll
        elif pc==0x14D730 and r(0)==1:self.u.mem_write(FB,bytes([20+r(1)])*T.N)
        elif pc==0x14D730 and r(0)==3:self.u.mem_write(T.MENU,b'\x18'*T.N)
        elif pc==0x14C108:
            x,y,w=r(1),r(2),r(3);sp=u.reg_read(T.UC_ARM_REG_SP)
            h,col=self.word(sp),self.word(sp+4)&255
            if r(0)==1 and x+w<=720 and y+h<=480:
                for j in range(h):u.mem_write(FB+(j+y)*720+x,bytes([(col+20)&255])*w)
        self.ret(val)

    def event(self,n,x,y):
        idx=self.word(0xC142459C);xy=x+(y<<16);event=0x400D0+n
        for k,v in [(MSG+8,event),(MSG+68,xy),(0xC142459C,idx+1),(0xC14245A0+idx*4,event),(0xC1424624+idx*16,xy)]:self.put(k,v)
        self.call(TAP,PANEL,MSG)

    def fire(self,x,y,dx=0,dy=0,gesture=0):
        self.ms+=400
        self.event(0,x,y)
        if gesture:self.event(gesture,x+dx,y+dy)
        self.event(1,x+dx,y+dy)
        self.assertEqual(self.word(0x416D6B40),0)
        self.assertEqual(self.word(0xC142459C),0)
        while self.sel:
            prop,k,m=self.sel.pop(0);self.assertEqual((prop,m),(0x69,0))
            self.jobs.append(k)
        self.grid.clear()
        for cb,m in self.history:
            if cb in (0x15f6280,0x15f619c):self.call(cb,m)
        self.history.clear()

    def test_gestures(self):
        self.init();self.call(0x15F6280,15)
        self.assertEqual(self.grid,[(i,0) for i in range(9)])
        self.fire(390,60,dy=240,gesture=7)
        self.assertEqual(self.val('second'),0);self.assertFalse(self.jobs)
        self.fire(390,300,dy=-240,gesture=6)
        self.assertEqual(self.val('second'),1);self.assertFalse(self.jobs or self.grid)
        self.assertEqual(self.word(MARK),0)
        self.assertEqual(self.u.mem_read(FB+36*720+360,1)[0],0xDB)
        self.fire(540,72);self.assertFalse(self.jobs) # empty cell
        self.fire(390,90);self.assertEqual(self.jobs,[14]);self.jobs.clear()
        self.assertEqual(self.word(MARK),0x314c394d)
        self.assertEqual(self.call(0x15e0f80,0x69,4),0x28)
        self.assertEqual(self.val('lut_live'),0x164d1b0)
        status=T.SoftPeak.status(self,'/lut')
        self.assertEqual((status['v'],status['sheet'],status['selected'],status['entries']),(2,2,1,1))
        self.assertEqual(self.u.mem_read(FB+20*720+350,1)[0],0xE3)
        self.save('selected.png')
        self.fire(400,100);self.assertFalse(self.jobs)
        self.fire(370,80,dy=230,gesture=7)
        self.assertEqual(self.val('second'),0);self.assertEqual(len(self.grid),9)
        self.assertTrue(all(i!=selected for i,selected in self.grid))
        self.fire(390,77);self.assertEqual(self.jobs,[0]);self.assertEqual(self.word(MARK),0);self.jobs.clear()
        self.fire(484,216);self.assertEqual(self.jobs,[9])
        self.assertNotEqual(self.word(MARK),0x314c394d)

    def save(self,name):
        p=OUT/'preview';p.mkdir(parents=True,exist_ok=True)
        ix=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        Image.fromarray(T.palette()[ix[:,312:]]).save(p/name)

    def test_swipes_and_exit(self):
        self.init();self.fire(411,180,dy=-75,gesture=3);self.assertEqual(self.val('second'),1)
        self.fire(400,110,dy=98,gesture=3);self.assertEqual(self.val('second'),0)
        self.fire(401,300,dy=-98,gesture=6);self.assertEqual(self.val('second'),1)
        self.roll=1;self.fire(410,88);self.assertFalse(self.jobs);self.roll=0
        self.fire(412,280,dx=200,gesture=9);self.assertEqual(self.page,[0]);self.assertFalse(self.jobs)
        self.put(T.PAGE,T.PHOTO)
        self.call(S['lut_tick'])
        self.assertEqual(self.val('second'),0)

    def test_late_card(self):
        a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
        self.init()
        self.data=pack.bank([pack.item('测试'+str(i),a) for i in range(6)])
        self.call(S['lut_flush'])
        self.assertEqual(self.val('loaded'),6)
        self.init()
        for _ in range(5):self.call(S['lut_flush'])
        self.assertEqual(self.val('attempts'),3)

    def test_optional_bank(self):
        a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
        entries=[pack.item('测试'+str(i),a) for i in range(1,9)]
        self.init(pack.bank(entries));self.assertEqual(self.val('loaded'),8)
        self.fire(421,290,dy=-212,gesture=6)
        for idx in range(1,9):
            self.fire(400+128*(idx%3),75+160*(idx//3))
            self.assertEqual(self.jobs,[14+idx]);self.jobs.clear()
            self.assertEqual(self.word(MARK),struct.unpack_from('<I',entries[idx-1],108)[0]);self.assertEqual(self.call(0x15e0f80,0x69,1),40)
            self.assertEqual(self.val('lut_live'),0x16a8410+(idx-1)*352)
        self.save('nine_test.png')

    def test_reject_bank(self):
        a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
        d=bytearray(pack.item('测试',a));d[96]=1
        self.init(pack.bank([d]));self.assertEqual(self.val('loaded'),0)
        self.fire(410,280,dy=-220,gesture=6);self.fire(537,75);self.assertFalse(self.jobs)
        self.fire(375,57);self.assertEqual(self.jobs,[14])

    def test_entry_order_and_retired_widgets(self):
        self.init();self.put(MARK,0x314c394d)
        for v in ('loaded','second','lut_live'):self.put(S[v],0xdeadbeef)
        def author(u,pc,size,_):
            for v in ('loaded','second','lut_live'):self.assertEqual(self.val(v),0)
            self.put(S['lut_live'],0x164d1b0);self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,author,begin=0xc15da024,end=0xc15da024)
        self.call(S['ext_entry']);self.assertEqual(self.val('lut_live'),0x164d1b0)
        self.assertNotIn('lut_badge',S)
        self.assertEqual(self.u.mem_read(0x160f96c,60),bytes(60))
        font=(ROOT/'src/mta/ext_zh_font_mono.bin').read_bytes()
        self.assertEqual(self.u.mem_read(0x15f9840,len(font)),font)

    def init_strip(self,full=False):
        data=None
        if full:
            a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
            data=pack.bank([pack.item('测试'+str(i+1),a) for i in range(8)])
        self.init(data)
        self.put(0xC09B7EE8,1)
        self.put(0xc09c306c,1)
        self.put(0xc09c3038,1);self.put(0xc14c3210,FB);self.put(0xc14c3218,1)
        self.put(T.MASK,1);self.put(0x30190250,0xc9f200)

    def hud_index(self):
        # Run the exact Thumb BLX and store from the v149 HUD snapshot.
        self.call(0x15f970f,0,0,0,0,0,0,0,0x416d5e60,until=0x15f9714)
        return self.word(0x416d5eac)

    def test_panel_to_live_and_redraw(self):
        self.init_strip();self.fire(410,300,dy=-224,gesture=6);self.fire(394,72)
        self.put(T.MASK,4);self.assertEqual(self.hud_index(),9)
        locks=[]
        def lock(u,pc,size,_):locks.append((self.reg(0),self.reg(1)))
        for a in (0x15fadf8,0x15faed4):self.u.hook_add(UC_HOOK_CODE,lock,begin=a,end=a)
        for partial in (0,1)*5:
            self.put(0x416d6c44,partial)
            self.u.mem_write(T.MENU,b'\x35'*T.N)
            self.call(0x15fadd8,4)
            self.assertEqual(locks,[(1,4),(0,4)]);locks.clear()
            self.assertEqual(self.u.mem_read(T.MENU,T.N),(b'\x35' if partial else b'\x18')*T.N)
        self.put(T.PAGE,T.PHOTO);self.call(S['lut_tick']);self.put(T.MASK,1)
        for _ in range(3):
            self.call(0x15f981c,1);self.assertEqual(self.hud_index(),9)
            before=self.u.mem_read(FB+200*720,80);self.paint()
            self.assertEqual(self.u.mem_read(FB+200*720,80),before)
        self.call(S['lut_set'],0);self.assertEqual(self.hud_index(),0)

    def hud_msg(self,event,x=0,y=0,delta=0):
        self.put(MSG+8,event);self.put(MSG+64,delta&0xffffffff);self.put(MSG+68,x+(y<<16))
        self.call(S['ext_global_msg'],0,MSG)

    def paint(self):
        self.put(T.MASK,1)
        self.call(0x15f9388,until=0x15f93b8)

    def test_photo_guides(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO)
        def select(*args):
            self.assertEqual(self.reg(0),2);self.ret((FB-0x40000000)//4)
        self.u.hook_add(UC_HOOK_CODE,select,begin=0x51e28,end=0x51e28)
        for aspect,(w,h) in enumerate(((640,480),(720,405),(720,480),(480,480))):
            self.put(0xc14011cc,aspect)
            for grid in range(5):
                for meter,size in ((0,42),(1,0),(2,80)):
                    self.put(0xc151493c,grid);self.props[16]=meter
                    self.u.mem_write(FB,b'\x14'*T.N)
                    self.call(0x15f92ac,until=0x15f92cc)
                    y,x=np.where(np.frombuffer(self.u.mem_read(FB,T.N),dtype='u1').reshape(480,720)==53)
                    if not grid and not size:self.assertEqual(len(x),0);continue
                    self.assertGreater(len(x),0)
                    self.assertTrue(min(x)>=(720-w)//2 and max(x)<(720-w)//2+w)
                    self.assertTrue(min(y)>=(480-h)//2 and max(y)<(480-h)//2+h)
                    if not grid:self.assertEqual((min(x),max(x),min(y),max(y)),(360-size//2,359+size//2,240-size//2,239+size//2))
                    else:self.assertGreater(len(x),700)
                    if size:self.assertEqual(self.u.mem_read(FB+240*720+360+size//2-1,1),b'5')

    def test_histogram(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO)
        calls=[]
        def draw(u,pc,*args):
            if pc==0x15eb2c:return self.ret(1)
            if pc==0x5a000:self.assertEqual(self.word(self.reg(0)),0x160fed8)
            if pc==0x15fa26c:self.assertEqual(self.reg(0),35)
            calls.append(pc);self.ret(0)
        for pc in (0x15eb2c,0x5a000,0x15fa26c):self.u.hook_add(UC_HOOK_CODE,draw,begin=pc,end=pc)
        for enabled,mask in ((1,0x1000),(1,1),(1,0xffff),(0,0x1000)):
            self.put(0x416d5ec4,enabled)
            self.call(0x15f9388,0,0,0,0,0,mask,until=0x15f93b8)
        self.assertEqual(calls,[0x5a000,0x5a000,0x15fa26c])

    def test_hud_dial(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO)
        forwarded=[]
        def original(u,pc,size,_):
            forwarded.append(self.word(self.reg(1)+8));self.ret(0)
        self.put(S['g_orig_global_msg'],0x15ffb5c)
        self.u.hook_add(UC_HOOK_CODE,original,begin=0x15ffb5c,end=0x15ffb5c)
        self.hud_msg(0x400d0,40,180);self.hud_msg(0x400d3,41,181);self.hud_msg(0x400d1,40,180)
        self.assertEqual(forwarded,[0x400d0,0x400d3,0x400d1]);self.assertEqual(self.sel,[])
        forwarded.clear();self.hud_msg(0x400d0,136,24);self.hud_msg(0x400d1,0,0)
        self.assertEqual(forwarded,[]);self.assertEqual(self.sel,[])
        self.paint()
        for x,y in ((77,20),(140,7),(224,40)):
            self.assertEqual(self.u.mem_read(FB+y*720+x,1)[0],0xea)
        for d,expect in [(-1,17),(1,0),(1,1),(-1,0)]:
            self.hud_msg(0x200c1,delta=d);self.assertEqual(self.hud_index(),expect)
        self.hud_msg(0x10030);self.hud_msg(0x200c1,delta=1)
        self.assertEqual(forwarded,[0x10030,0x200c1])
        self.assertEqual(len(self.sel),4)
    def test_left_edge_no_film(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        for y in (100,220,350,390):
            for event in (0x400d1,0x400d6,0x400d7,0x400d8,0x400d9):
                self.hud_msg(0x400d0,32,y);self.hud_msg(event,32,200);self.hud_msg(0x400d1,32,200)
                self.hud_msg(0x200c1,delta=1)
        for addr in (0x15fa828,0x15fa890,0x15fa90c,0x15faa10,0x15fab5c,0x15fb54c):
            self.assertEqual(self.call(addr,1),0)
        self.call(0x15fb4d9,until=0x15fb4f4)
        self.assertFalse(self.sel);self.assertFalse(self.history);self.assertEqual(self.val('dial_selected'),0)

    def test_photo_transaction(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['sp_on'],0)
        before=self.u.mem_read(FB,T.N)
        for fn in (0x12a3ec,T.REPEAT,0,0x15fadd8):self.call(S['sp_post'],fn)
        self.assertEqual(self.u.mem_read(FB,T.N),before)
        self.put(0xc14c3218,3);self.paint();self.assertEqual(self.u.mem_read(FB,T.N),before)
        self.put(T.MASK,0);self.put(0xc14c3210,T.MENU)
        menu=self.u.mem_read(T.MENU,T.N)
        self.call(0x15f9230,0,0,0,0,0,0,0,0,0,T.MASK,0,until=0x15f93cc)
        self.assertEqual(self.word(0xc14c3218),1);self.assertEqual(self.word(0xc14c3210),FB)
        self.assertEqual(self.u.mem_read(T.MENU,T.N),menu)
        self.assertNotEqual(self.u.mem_read(FB,T.N),before)
        self.put(T.MASK,0)
        self.call(0x15f9230,0,0,0,0,0,0,0,0,0,T.MASK,0,until=0x15f93cc)
        self.assertEqual(self.reg(5),0)
        saved=self.u.mem_read(FB,T.N)
        forwarded=[]
        def original(u,pc,size,_):
            forwarded.append(self.word(self.reg(1)+8));self.ret(0)
        self.put(S['g_orig_global_msg'],0x15ffb5c)
        self.u.hook_add(UC_HOOK_CODE,original,begin=0x15ffb5c,end=0x15ffb5c)
        for event in (0x400d6,0x400d7):
            for e in (0x400d0,0x400d3,event,0x400d1):self.hud_msg(e,320,210)
            self.assertEqual(forwarded[-4:],[0x400d0,0x400d3,event,0x400d1])
            self.assertFalse(self.history)
            self.assertEqual(self.call(S['hud_changed']),0)
        self.u.mem_write(FB,b'\x18'*T.N)
        self.call(0x15f9230,0,0,0,0,0,0,0,0,0,T.MASK,0,until=0x15f93cc)
        self.assertEqual(self.u.mem_read(FB,60*720),saved[:60*720])
        self.assertEqual(self.u.mem_read(FB+400*720,80*720),saved[400*720:])
        self.put(S['g_orig_global_msg'],0)
        for e in (0x400d0,0x400d1):self.hud_msg(e,544,25)
        self.call(0x15f9230,0,0,0,0,0,0,0,0,0,T.MASK,0,until=0x15f93cc)
        self.assertEqual(self.u.mem_read(FB+6*720+520,1)[0],0xea)

    def test_review_half_press(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(S['sp_on'],0);self.paint();saved=self.u.mem_read(FB,T.N)
        self.put(T.PAGE,PANEL);self.call(S['lut_tick']);self.u.mem_write(FB,b'\x18'*T.N)
        self.put(0xc14c3218,3);self.put(0xc14c3210,T.MENU);self.put(T.MASK,4)
        menu=self.u.mem_read(T.MENU,T.N)
        self.hud_msg(0x10030)
        self.put(T.PAGE,T.PHOTO);self.put(0xc1513908,1);self.put(0x416d6c2c,0)
        self.put(0xc1513614,0);self.put(0xc14c8dcc,1)
        def snapshot(u,pc,size,_):
            u.mem_write(self.reg(0),bytes(u.mem_read(0x416d5e60,120)));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,snapshot,begin=0x15f9490,end=0x15f9490)
        for pc in (T.REPEAT,0x15e75ac):self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(0),begin=pc,end=pc)
        self.call(0x15f9034,T.REPEAT,4)
        self.assertEqual(self.word(T.MASK),1);self.assertEqual(self.u.mem_read(T.MENU,T.N),menu)
        for a,b in ((0,60),(400,480)):
            self.assertEqual(self.u.mem_read(FB+a*720,(b-a)*720),saved[a*720:b*720])
        self.put(T.MASK,0);self.call(0x15f9034,T.REPEAT,0);self.assertEqual(self.word(T.MASK),0)

    def test_peak_direct_review_return(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(T.FRAME,T.yuv.words(T.fixture()).tobytes())
        self.put(S['sp_on'],1);self.put(S['sp_ready'],1);self.props.update({11:1,13:0})
        for half in (False,True,True):
            self.hud_msg(0x10032);self.put(0xc09c306c,0);self.put(0x416d6c2c,0)
            self.put(0xc1513908,1);self.put(0xc1513614,0);self.put(0xc14c8dcc,1)
            self.call(S['lut_tick']);self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.val('sp_wait_ms'),0)
            if half:self.hud_msg(0x10030)
            self.put(0xc09c306c,1);self.put(0xc14098a0,0);self.paint()
            self.ms+=100;before=self.val('sp_frames');self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.val('sp_frames'),before+1)
            self.assertGreater(self.val('sp_marks'),100)
            self.assertIn(bytes([T.INK[0],T.INK[0],249]),bytes(self.u.mem_read(FB,T.N)))
            self.assertEqual(self.val('sp_wait_ms'),24)
            self.ms+=10;self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.val('sp_frames'),before+1)
            self.assertEqual(self.word(T.MASK),1)
            self.put(0xc1513908,0);self.put(0xc1513614,1);self.put(0xc14c8dcc,0)
            self.put(0xc1514764,1);self.ms+=100;self.call(S['sp_post'],T.REPEAT)
            self.assertGreater(self.val('sp_marks'),100)
            self.assertNotIn(bytes([T.INK[0],T.INK[0],249]),bytes(self.u.mem_read(FB,T.N)))
            self.put(0xc1514764,0);self.paint();self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.val('target'),1)
            self.put(T.PAGE,PANEL);self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.val('sp_wait_ms'),0);self.put(T.PAGE,T.PHOTO)

    def test_no_peak_timer_requests(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.props.update({11:1,13:0})
        self.put(S['sp_ready'],1);self.put(S['sp_on'],1)
        self.put(0xc15149e0,T.REPEAT);self.put(0xc15149e8,15);self.put(0xc1417dcc,0)
        self.call(S['lut_tick']);self.ms+=600
        self.put(0xc1417dcc,0x12a3ec);self.call(S['lut_tick']);self.assertFalse(self.requests)
        self.put(0xc1417dcc,0);self.call(S['lut_tick']);self.call(S['lut_tick'])
        self.assertFalse(self.requests)
        self.ms+=600;self.put(S['sp_frames'],1);self.call(S['lut_tick'])
        self.ms+=600;self.put(T.PAGE,PANEL);self.call(S['lut_tick'])
        self.assertFalse(self.requests)

    def test_redraw_queue(self):
        self.init_strip();self.requests.clear()
        for _ in range(100):
            self.call(S['request_redraw']);self.call(S['request_pb_redraw'])
        self.assertEqual(len(self.requests),2)
        self.call(S['ext_osd_draw_cb'],15);self.call(S['request_redraw'])
        self.assertEqual(len(self.requests),3)
        self.ms+=201;self.call(S['request_pb_redraw'])
        self.assertEqual(len(self.requests),4)

    def test_fill_alignment(self):
        self.init_strip()
        for x in range(4):
            for w in (1,2,3,4,15,16,17,31,32,33,720-x):
                self.u.mem_write(FB-4,b'Z'*1448)
                self.call(S['osd_fill_rows'],FB+x,w,2,0xdb)
                row=b'Z'*x+b'\xdb'*w+b'Z'*(720-x-w)
                self.assertEqual(self.u.mem_read(FB-4,1448),b'ZZZZ'+row*2+b'ZZZZ')

    def test_dispatch_progress(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.call(S['lut_set'],15)
        u=self.u;watch=0x416d6684;done=0x416d6cd4
        # Execute v149's input progress comparison and timeout branch, with
        # the camera on, input arriving and uptime past the startup grace.
        def sample(n):
            self.put(done-4,n);self.put(0xc09b2f60,1)
            self.put(T.SP,0);self.put(T.SP+12,2);self.put(T.SP+44,5000+n*500)
            u.reg_write(UC_ARM_REG_R0+3,watch)
            u.emu_start(0x160971b,0x1609758,count=64)
            self.assertEqual(u.reg_read(UC_ARM_REG_PC),0x1609758)
            u.reg_write(UC_ARM_REG_R0+5,5000+n*500)
            u.emu_start(0x16098ef,0x160990c,count=15)
            return u.reg_read(UC_ARM_REG_PC)
        self.put(done,0);self.put(watch+0x158,0);self.put(watch+0x19c,0)
        for n in range(1,33):
            if n<=6:self.hud_msg(0x400d0+(n-1)%2,698,(240,145,129)[(n-1)//2])
            else:self.hud_msg(0x200c1,delta=1 if n%2 else -1)
            pc=sample(n)
            self.assertEqual(pc,0x160990c,(n,self.word(done),self.word(watch+0x19c)))
        self.assertEqual(self.word(done),32)
        self.hud_msg(0x400d0,340,180);self.hud_msg(0x400d1,340,180)
        count=self.word(done)
        self.hud_msg(0x400d0,340,180);self.hud_msg(0x400d1,340,180)
        self.assertEqual(self.word(done),count)
        self.put(0xc1514a14,1);self.hud_msg(0x400d0,698,240)
        self.assertEqual(self.word(done),count)
        # A real stall must still reach the original reason-10 branch.
        for n in range(33,65):
            if sample(n)==0x1609a72:break
        else:self.fail('missing stall detection')

    def test_strength(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0x41464,0xea000000|((0x15da604-0x4146c)>>2))
        self.call(S['lut_set'],15);self.assertEqual(self.call(S['lut_selected']),2)
        applied=[]
        def apply(u,pc,*args):
            if pc==S['live_apply']:applied.append(self.val('reduction'))
            self.ret(0)
        for a in (S['slot_now'],S['live_apply']):self.u.hook_add(UC_HOOK_CODE,apply,begin=a,end=a)
        def tap(y):
            for e in (0x400d0,0x400d1):self.hud_msg(e,698,y)
            self.ms+=160
            self.call(S['lut_tick'])
            self.paint()
        self.paint()
        def arrow():return [bytes(self.u.mem_read(FB+y*720+678,42)) for y in range(204,276)]
        fixed=arrow()
        def palette(x):return [bytes(self.u.mem_read(FB+y*720+x,42)) for y in range(93,165)]
        handle=palette(678)
        tap(145);self.assertEqual(self.val('drawer'),2)
        self.assertEqual(arrow(),fixed)
        tap(175);self.assertEqual(self.val('reduction'),1)
        tap(129);self.assertEqual(self.val('dial_selected'),12)
        self.hud_msg(0x200c1,delta=-1);self.ms+=160;self.call(S['lut_tick']);self.assertEqual(self.val('reduction'),0)
        for _ in range(2):self.hud_msg(0x200c1,delta=1)
        self.assertEqual(applied,[1,0]);self.ms+=160;self.call(S['lut_tick']);self.assertEqual(applied,[1,0,2])
        self.paint();self.save('strength.png')
        mid=bytes(self.u.mem_read(self.val('lut_live'),89))
        self.assertNotEqual(mid,self.data[16:105]);self.assertEqual(sum(mid[72:88])+sum(mid[73:89]),4095)
        for i in range(18):self.hud_msg(0x200c1,delta=1)
        self.ms+=160;self.call(S['lut_tick']);self.assertEqual(applied,[1,0,2,20])
        self.hud_msg(0x200c1,delta=-1);self.hud_msg(0x10030);self.call(S['lut_tick'])
        self.assertEqual(applied,[1,0,2,20]);tap(145)
        self.hud_msg(0x10032);self.put(0xc09c306c,0);self.call(S['lut_tick'])
        self.put(0xc1513908,1);self.put(0xc1513614,0);self.put(0xc14c8dcc,1)
        self.hud_msg(0x10030);self.put(0xc09c306c,1);self.paint();tap(145)
        self.put(0xc14098a0,1);tap(83);self.assertEqual(self.val('reduction'),20)
        self.put(0xc14098a0,0);self.ms+=100;self.call(S['lut_tick'])
        self.assertEqual(self.val('reduction'),19)
        tap(129);self.hud_msg(0x200c1,delta=-1);self.ms+=160;self.call(S['lut_tick'])
        self.assertEqual(self.val('reduction'),18)
        tap(175);tap(175);self.assertEqual(self.val('reduction'),20)
        self.assertEqual(bytes(self.u.mem_read(self.val('lut_live'),89)),bytes([128,128,0])*24+bytes([128])*16+b'\x7f')
        tap(83);self.assertEqual(self.val('reduction'),19)
        for i in range(19):tap(83)
        self.assertEqual(bytes(self.u.mem_read(self.val('lut_live'),89)),self.data[16:105])
        tap(240);self.assertEqual(self.val('drawer'),1)
        self.assertEqual(palette(678),handle)
        self.save('date_live.png')
        for _ in range(3):
            tap(129);self.assertEqual(self.val('drawer'),2)
            self.assertEqual(arrow(),fixed)
            tap(240);self.assertEqual(self.val('drawer'),1)
            self.assertEqual(palette(678),handle)
        applied.clear()
        for direction in (1,-1)*10:
            tap(145);tap(129)
            for _ in range(8):
                self.hud_msg(0x200c1,delta=direction);self.ms+=25
                self.call(S['lut_tick']);self.paint()
            self.assertEqual(len(applied)%2,0 if direction==1 else 1)
            self.ms+=150;self.call(S['lut_tick'])
            for e in (0x400d0,0x400d1):self.hud_msg(e,320,200)
            self.assertEqual(self.val('dial_selected'),0)
            tap(240)
        self.assertEqual(applied,[8,0]*10)

    def test_hud_bounds(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        for a in (FB-64,FB+720*480):self.u.mem_write(a,b'Z'*64)
        self.put(MSG+12,1)
        for ev in (0x400d0,0x400d1):self.hud_msg(ev)
        self.put(MSG+12,0xdead0000)
        for ev in range(0x400d2,0x400da):self.hud_msg(ev)
        for d in (0,1,2,0):
            self.put(S['drawer'],d);self.paint()
        for a in (FB-64,FB+720*480):self.assertEqual(self.u.mem_read(a,64),b'Z'*64)

    def test_background_append_handle(self):
        self.init();self.idx=bytes(32)
        self.u.mem_write(MSG,b'\\M1LUT.IDX\0')
        events=self.append_events=[]
        def io(u,pc,size,_):
            fh=self.reg(0)
            if pc==S['file_seek']:
                self.assertEqual(self.word(fh+4),32)
                self.put(fh,73)
                # Firmware returns a status word and a filesystem result.
                self.put(self.reg(2),8 if fail else 0)
                self.put(self.reg(2)+4,0xffffffff if fail else 1)
                return self.ret(8 if fail else 0)
            events.append((pc,self.word(fh)))
            self.ret(0)
        for a in (S['file_seek'],S['api_write']):
            self.u.hook_add(UC_HOOK_CODE,io,begin=a,end=a)
        for fail in (False,True):
            events.clear()
            result=self.call(S['dev_sd_append_log'],MSG,MSG+64,8)
            self.assertEqual(events,([] if fail else [(S['api_write'],73)])+[(S['file_close'],73)])
            self.assertEqual(result,0xffffffff if fail else 1)

    def test_playback_lut(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.call(S['lut_set'],15);self.hud_msg(0x10032)
        self.u.mem_write(0xc14093f0,b'PC270151JPG');self.u.mem_write(0xc14038d4,b'100MEDIA')
        def append(*args):
            if not retry:return self.ret(0)
            self.idx=bytes(self.u.mem_read(self.reg(1),8));self.ret(1)
        retry=False
        a=S['dev_sd_append_log'];self.u.hook_add(UC_HOOK_CODE,append,begin=a,end=a)
        self.call(S['lut_closed'],1,1);self.call(S['lut_set'],16)
        a=S['file_seek'];self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(0),begin=a,end=a)
        self.u.mem_write(MSG,b'\\DCIM\\100MEDIA\\PC270151.JPG\0')
        self.assertEqual(self.call(S['lut_pending']),1)
        self.call(S['lut_read'],40,MSG);self.assertEqual(self.val('pb_slot'),1)
        self.call(S['lut_flush']);self.assertEqual(self.call(S['lut_pending']),1)
        retry=True
        self.call(S['lut_flush']);self.assertEqual(self.call(S['lut_pending']),0)
        self.assertEqual(self.call(S['lut_read_v'],40,0,0,0,0,0,MSG),9)
        self.assertEqual(self.val('pb_slot'),1)
        self.put(0x416d6ad0,FB);a=0x15f0680
        self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(n),begin=a,end=a)
        for n,x in [(0,56),(9,182)]:
            self.assertEqual(self.call(0x15f0418,0,0,0,0,0,0,56,until=0x15f04c4),x)
        self.assertEqual(self.u.mem_read(FB+356*720+56,1),b'\xde')
        self.u.mem_write(MSG+22,b'2');self.call(S['lut_read'],40,MSG);self.assertEqual(self.val('pb_slot'),99)

    def test_drawer(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0xc1411084,0);self.put(0xc141108c,0);jobs=[]
        def job(u,pc,size,_):
            if pc==0x160b3cc:jobs.append((self.reg(0),self.word(self.reg(1))))
            self.ret(0)
        for pc in (0x160b3cc,0x15e6e18):self.u.hook_add(UC_HOOK_CODE,job,begin=pc,end=pc)
        def tap(x,y):
            for e in (0x400d0,0x400d1):self.hud_msg(e,x,y)
            self.paint()
        tap(697,316);self.assertEqual(self.val('drawer'),0)
        tap(697,240);tap(680,188);tap(680,292)
        self.assertEqual(self.word(0xc141108c),0x45544144);self.assertEqual(self.word(0xc1411084),0x46464f4c)
        self.assertEqual(jobs,[(0x15e0d29,0x8200001f),(0x15e0d29,0x8200001d)])
        tap(680,188);tap(680,292);self.assertEqual(self.word(0xc141108c)|self.word(0xc1411084),0)
        tap(610,240);self.assertEqual(self.val('drawer'),0);tap(697,240)
        tap(320,200);self.assertEqual(self.val('drawer'),0)
        self.assertEqual(self.u.mem_read(FB+280*720+660,1)[0],0x18)

    def test_focus_selector(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0xc15147b0,1);self.put(0xc09b972c,0xffffffff);self.props.update({9:0,10:1,11:0})
        for pc in (0x13b168,0x15e980,0x15e9b8,0x1597ec):
            self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(1),begin=pc,end=pc)
        for e in (0x400d0,0x400d1):self.hud_msg(e,544,25)
        self.paint();self.assertEqual(self.u.mem_read(FB+6*720+520,1)[0],0xea)
        for delta,mode in ((1,1),(1,2),(1,0),(-1,2),(-1,1)):
            self.hud_msg(0x200c1,delta=delta);self.assertEqual(self.props[9],mode);self.hud_msg(0x3a)
        self.assertEqual(self.word(0xc09b972c),1)
        self.put(0xc15147b0,0);self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[9],1)

    def test_hud_menu_roundtrips(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0xc1434550,2);icon=FB+41*720+292
        opens=[]
        def open_wifi(u,pc,size,_):
            opens.append(self.reg(0));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,open_wifi,begin=0x1862d4,end=0x1862d4)
        for n in range(10):
            self.paint()
            self.assertEqual(self.u.mem_read(icon,1)[0],0xed)
            self.history.clear();self.hud_msg(0x400d0,320,200)
            self.hud_msg(0x400d3,360,200);self.hud_msg(0x400d9,480,200)
            self.assertFalse(self.history)
            self.assertEqual(self.u.mem_read(icon,1)[0],0xed)
            self.hud_msg(0x400d1,480,200)
            self.put(T.PAGE,PANEL);self.put(0x416d6acc,3);self.call(S['lut_tick'])
            self.ms+=600;self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.u.mem_read(icon,1)[0],0xed)
            self.put(T.PAGE,T.PHOTO);self.put(0x416d6c2c,n%2);self.call(S['lut_tick'])
            for ev in (0x400d0,0x400d1):self.hud_msg(ev,140,20)
            self.paint()
            self.assertEqual(self.u.mem_read(FB+20*720+77,1)[0],0xea)
            self.assertEqual(len(self.sel),n)
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.hud_index(),n+1)
            for ev in (0x400d0,0x400d1):self.hud_msg(ev,292,30)
            self.ms+=1000;self.call(S['lut_tick'])
            self.assertFalse(opens)

    def test_window_and_legacy(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO)
        p=MSG+256
        self.u.mem_write(p+104,struct.pack('<4H',720,480,0,0))
        self.u.mem_write(p+122,struct.pack('<4H',640,480,40,0))
        self.call(S['hud_window'],p);self.call(S['hud_zoom_window'],p)
        self.assertEqual(struct.unpack('<4H',self.u.mem_read(p+104,8)),(720,480,0,0))
        self.assertEqual(struct.unpack('<4H',self.u.mem_read(p+122,8)),(640,480,40,0))
        for source,window in [((720,360,0,60),(720,405,0,37)),
                              ((540,480,90,0),(480,480,120,0)),
                              ((720,426,0,27),(720,480,0,0))]:
            self.u.mem_write(p+104,struct.pack('<4H',*source))
            self.u.mem_write(p+122,struct.pack('<4H',*window))
            self.call(S['hud_window'],p)
            self.assertEqual(struct.unpack('<4H',self.u.mem_read(p+104,8)),source)
            self.assertEqual(struct.unpack('<4H',self.u.mem_read(p+122,8)),window)
        for x,y in [(15,220),(140,410),(342,420),(511,405),(690,390),(540,30),(640,350)]:
            self.assertEqual(self.call(0x15fb614,x,y),0)
        self.call(0x15f9388,0,0,0,0,0,0xffff,until=0x15f93b8)

    def test_control_dial(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        calls=[]
        def record(u,pc,size,_):calls.append((pc,self.reg(0)));self.ret(1)
        for pc in [0x12cc94,0x12fb30,0x1597ec]:self.u.hook_add(UC_HOOK_CODE,record,begin=pc,end=pc)
        for mode,x,edge,item in [(2,121,60,0xc14249a0),(4,239,190,0xc14248e0),(3,523,460,0)]:
            self.put(0xc09c3038,mode);calls.clear();self.props[5]=3
            for e in (0x400d0,0x400d1):self.hud_msg(e,x,450)
            self.call(S['lut_hud']);self.assertEqual(self.u.mem_read(FB+422*720+edge,1)[0],0xea)
            self.hud_msg(0x200c1,delta=1)
            if item:self.assertEqual(calls,[(0x12cc94,item),(0x12fb30,MSG)])
            else:self.assertEqual(self.props[5],2)
        self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[5],3)
        for expected in (2,1,0,0):
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[5],expected)
        self.put(0xc150f9f0,25600);self.paint()
        def digits():return np.frombuffer(self.u.mem_read(FB+427*720,40*720),np.uint8).reshape(40,720)[:,515:621]
        auto=digits();self.assertTrue((auto[:,:18]==0xdb).any())
        for expected in (1,2,3,4,5,6,7,8,9,9):
            self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[5],expected)
        self.paint();manual=digits()
        self.assertGreater((auto==0xdb).sum(),(manual==0xdb).sum())
        self.put(0xc09c3038,1)
        for e in (0x400d0,0x400d1):self.hud_msg(e,100,450)
        self.assertEqual(self.val('dial_selected'),0)

    def test_ev_dial(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        calls=[]
        def job(u,pc,size,_):
            self.assertEqual(self.reg(0),0x12)
            if pc==0x15a7e0:self.props[0x12]=self.reg(1)
            else:calls.append((pc,self.props[0x12]))
            self.ret(0)
        for pc in (0x15a7e0,0x15a5b0,0x15ca80):self.u.hook_add(UC_HOOK_CODE,job,begin=pc,end=pc)
        for mode in (1,2,3):
            self.put(0xc09c3038,mode);self.props[0x12]=0;calls.clear()
            for e in (0x400d0,0x400d1):self.hud_msg(e,392,450)
            self.paint();self.assertEqual(self.u.mem_read(FB+422*720+325,1)[0],0xea)
            for d,v in [(1,16),(-1,0),(-1,15),(-1,14)]:
                self.ms+=20;self.hud_msg(0x200c1,delta=d);self.assertEqual(self.props[0x12],v)
            self.ms+=110;self.call(S['lut_tick']);self.paint()
            before=self.u.mem_read(FB+437*720,30*720)
            self.u.mem_write(0xc14248ac,b'0.0\0')
            for ms in (400,1200):self.ms+=ms;self.call(S['lut_tick']);self.paint()
            self.assertEqual(self.u.mem_read(FB+437*720,30*720),before)
            self.assertEqual(calls,[(0x15a5b0,16),(0x15a5b0,14),(0x15ca80,14)])
            self.assertEqual(self.props[0x12],14)

    def test_photo_controls(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.props.update({2:2,3:0,8:0})
        self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(1),begin=0x1597ec,end=0x1597ec)
        for x,y,prop,expected in [(420,15,3,2),(421,44,2,3),(482,30,8,1)]:
            prev=self.props[prop]
            for e in (0x400d0,0x400d1):self.hud_msg(e,x,y)
            self.assertEqual(self.props[prop],prev)
            self.call(S['lut_hud']);self.assertEqual(self.u.mem_read(FB+(30 if y==44 else 0)*720+(458 if prop==8 else 398),1)[0],0xea)
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[prop],expected)
            self.hud_msg(0x3a);self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[prop],prev)
            self.hud_msg(0x3a)
        self.props[8]=1
        for e in (0x400d0,0x400d1):self.hud_msg(e,420,15)
        self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[3],0)

    def test_flash_video(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.props.update({14:2,0x66:0,8:1})
        def allowed(*args):self.ret(int((self.reg(0),self.reg(1))!=(14,0)))
        self.u.hook_add(UC_HOOK_CODE,allowed,begin=0x1597ec,end=0x1597ec)
        def tap(x):
            for e in (0x400d0,0x400d1):self.hud_msg(e,x,31)
        tap(245);self.call(S['lut_hud']);self.assertEqual(self.u.mem_read(FB+5*720+224,1)[0],0xea)
        for expected in (3,1,2):
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[14],expected);self.hud_msg(0x3a)
        tap(343);self.call(S['lut_hud']);self.assertEqual(self.u.mem_read(FB+308,1)[0],0xea)
        self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[0x66],4)
        self.hud_msg(0x200c1,delta=1);self.assertEqual(self.val('pending_video'),6)
        self.hud_msg(0x10030);self.hud_msg(0x3a);self.call(S['lut_tick']);self.paint()
        self.assertEqual(self.props[0x66],5);self.assertEqual(self.val('pending_video'),0)
        tap(343)
        for expected in (6,7,8,9,10,11,0):
            self.hud_msg(0x3a);self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[0x66],expected)
        self.hud_msg(0x200c1,delta=-1);self.ms+=610;self.call(S['lut_tick'])
        self.assertEqual(self.props[0x66],11)
        self.hud_msg(0x3a);self.put(0xc14098a0,1);self.hud_msg(0x200c1,delta=1)
        self.assertEqual(self.props[0x66],11)

    def test_hud_bars(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(FB,b'\x18'*T.N)
        self.props.update({0x66:5,1:2,2:2,8:0,16:2,5:9})
        for a,v in [(0xc1424a2c,b'11.0'),(0xc142496c,b'1/32000'),(0xc14248ac,b'+0.3')]:self.u.mem_write(a,v+b'\0')
        self.put(0xc14010c4,80);self.put(0xc1424afc,9999);self.put(0xc1424b00,0x1000001)
        self.u.mem_write(0xc09b7eea,b'\1');self.put(S['sp_ready'],1);self.put(S['sp_on'],0)
        a=0x160b500
        def switch(*args):self.page.append(self.reg(1));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,switch,begin=a,end=a)
        for e in (0x400d0,0x400d1):self.hud_msg(e,607,23)
        self.assertEqual(self.page,[0xb00]);self.assertEqual(self.val('g_panel_open'),2)
        self.assertEqual(self.word(S['sp_on']),0);self.put(S['sp_on'],1)
        for e in (0x400d0,0x400d1):self.hud_msg(e,544,25)
        self.call(S['lut_hud'])
        pix=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        self.assertTrue((pix[430:,650:]==0xdb).any())
        self.assertEqual(tuple(T.palette()[pix[9,10]]),(180,32,43))
        self.assertEqual((pix[17,711],pix[42,711]),(24,24))
        self.assertEqual((pix[19,655],pix[30,668],pix[30,704]),(24,24,24))
        self.assertEqual((pix[17,655],pix[30,658]),(0xdb,0xdb))
        self.assertTrue((pix[80:400,:678]==0x18).all())
        for band in (pix[:60],pix[400:]):self.assertGreater((band==0x18).mean(),0.6)
        p=OUT/'preview';p.mkdir(exist_ok=True)
        rgb=T.palette()[pix]
        bg=np.zeros((480,720,3),dtype=np.uint8);bg[:,40:680]=np.asarray(T.fixture().resize((640,480)))
        rgb[pix==0x18]=bg[pix==0x18]
        Image.fromarray(rgb).save(p/'hud.png')
        for e in (0x400d0,0x400d1):self.hud_msg(e,698,240)
        self.paint()
        pix=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        rgb=T.palette()[pix];rgb[pix==0x18]=bg[pix==0x18]
        Image.fromarray(rgb).save(p/'drawer.png')
        for e in (0x400d0,0x400d1):self.hud_msg(e,610,240)
        for e in (0x400d0,0x400d1):self.hud_msg(e,144,22)
        self.assertFalse(self.sel);self.hud_msg(0x200c1,delta=1);self.assertEqual(self.hud_index(),1)

    def test_hud_wifi(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        actions=[]
        def dispatch(u,pc,size,_):
            if pc!=0x14e780:actions.append((pc,self.reg(0)))
            self.ret(1)
        for pc in (0x14e780,0x163858,0x1862d4):self.u.hook_add(UC_HOOK_CODE,dispatch,begin=pc,end=pc)
        for state,color in enumerate((0x86,0xdc,0xed)):
            self.put(0xc1434550,state);self.paint()
            self.assertEqual(self.u.mem_read(FB+41*720+292,1)[0],color)
            self.assertEqual(self.word(T.MASK),1)
            for e in (0x400d0,0x400d1)*3:self.hud_msg(e,292,30)
            self.assertFalse(actions)
            self.ms+=1000;self.call(S['lut_tick'])
            for e in (0x400d0,0x400d1):self.hud_msg(e,292,30)
            self.call(S['lut_tick']);self.assertFalse(actions)
        self.ms+=1200
        for e in (0x400d0,0x400d1):self.hud_msg(e,292,30)
        self.put(T.PAGE,PANEL);self.call(S['lut_tick']);self.put(T.PAGE,T.PHOTO)
        self.call(S['lut_tick'])
        for e in (0x400d0,0x400d6,0x400d1):self.hud_msg(e,292,30)
        self.put(0xC09B7EE8,0)
        for e in (0x400d0,0x400d1):self.hud_msg(e,292,30)
        self.call(S['lut_tick']);self.assertFalse(actions)
        self.put(0xC09B7EE8,1)
        for addr,value in ((T.PAGE,PANEL),(0xC151475C,0xb00),(0xC1424B10,1)):
            old=self.word(addr);self.put(addr,value)
            self.u.mem_write(FB,b'\x18'*T.N);self.u.mem_write(FB+22*720+292,b'\x35')
            self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.u.mem_read(FB+22*720+292,1)[0],0x35)
            self.assertEqual(self.u.mem_read(FB+41*720+292,1)[0],0x18)
            self.put(addr,old);self.paint()
            self.assertEqual(self.u.mem_read(FB+41*720+292,1)[0],0xed)

    def test_quick_cycle(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO)
        for direction,expected in [(1,list(range(1,18))+[0]),(2,list(range(17,-1,-1)))]:
            for e in (0x400d0,0x400d1):self.hud_msg(e,125,30)
            for idx in expected:
                self.hud_msg(0x200c1,delta=1 if direction==1 else -1)
                self.assertEqual(self.hud_index(),idx)
                self.assertEqual(self.sel[-1],(0x69,idx+5 if idx else 0,0))
        self.assertEqual(len(self.sel),36)
        self.roll=1;self.assertEqual(self.call(S['lut_next'],2),8)
        self.roll=0;self.put(0xc15147c8,1);self.call(0x15f8840,9)
        self.assertEqual(self.hud_index(),0)

    def test_dynamic_pages(self):
        a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
        entries=[pack.item('LUT %02d'%i,a) for i in range(1,27)]
        for count in (8,9,17,18,26):
            self.init(pack.bank(entries[:count]))
            for _ in range(4):self.fire(420,300,dy=-200,gesture=6)
            self.assertEqual(self.val('second'),1+count//9)
            if count%9==0:
                self.fire(530,70);self.assertFalse(self.jobs)
            k=count%9;self.fire(400+128*(k%3),75+160*(k//3))
            self.assertEqual(self.jobs,[14+count]);self.assertEqual(self.hud_index(),9+count)
            self.assertEqual(self.call(0x15e0f80,0x69,1),40)
            self.assertEqual(self.val('lut_live'),0x16a8410+(count-1)*352)
            self.assertEqual(self.call(S['lut_next'],1),0)
            if count==26:self.save('page4.png')
            for _ in range(4):self.fire(420,75,dy=210,gesture=7)
            self.assertEqual(self.val('second'),0)
            self.call(S['lut_set'],0);self.assertEqual(self.call(S['lut_next'],2),9+count)
            self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
            for e in (0x400d0,0x400d1):self.hud_msg(e,125,30)
            self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.hud_index(),9+count)
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.hud_index(),0)

    def test_bad_checksum(self):
        a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
        corrupt=bytearray(pack.bank([pack.item('明亮',a)]));corrupt[-1]^=1
        self.init(bytes(corrupt));self.assertEqual(self.val('loaded'),0)
        self.assertEqual(T.SoftPeak.status(self,'/lut')['entries'],1)

if __name__=='__main__':unittest.main(verbosity=2)
