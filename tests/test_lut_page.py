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
LAMP='assist_toggle' in S
EV_DRAG='ev_sample' in S
EXTRA=1 if 'builtin' in S else 0

class Page(unittest.TestCase):
    put,word,call,reg,val=T.SoftPeak.put,T.SoftPeak.word,T.SoftPeak.call,T.SoftPeak.reg,T.SoftPeak.val

    @classmethod
    def setUpClass(cls):
        if 'isp13_match' in S and os.getenv('M1_ISP_IMAGE'):
            import build_lut_page as build
            import m1codec as mc
            import test_isp_f3 as isp
            raw=Path(os.environ['M1_ISP_IMAGE']).read_bytes()
            if isp.build.sha(raw)!=build.ISP_V13:
                raise ValueError('V54 requires the full ISP v1.3 image')
            parts=isp.decode(mc,raw)
            cls.firmware_segments=[(k,addr,parts.get(addr,data)) for k,addr,data in T.FW.segs]

    def service(self,u,pc,size,_):
        if pc==S['file_open'] and bytes(u.mem_read(self.reg(1),13)).split(b'\0')[0] in (
                b'\\M1RATIO.BIN',b'\\M1FX.BIN',b'\\M1USER.BIN',b'\\M1SHOT.BIN',b'\\M1FOCUS.BIN',b'\\M1OFF.BIN'):
            return self.ret(0xffffffff)
        if pc==S['file_close'] and hasattr(self,'append_events'):
            self.append_events.append((pc,self.word(self.reg(0))))
            return self.ret(getattr(self,'close_rc',0))
        if hasattr(self,'idx'):
            if pc==S['file_open']:
                self.assertEqual(bytes(u.mem_read(self.reg(1),10)),b'\\M1LUT.IDX')
                return self.ret(getattr(self,'open_rc',0))
            if pc==S['file_size']:return self.ret(len(self.idx))
            if pc==S['file_read']:
                pos=self.word(self.reg(0)+4)
                buf=self.idx[pos:pos+self.reg(2)]
                u.mem_write(self.reg(1),buf);self.put(self.reg(0)+12,len(buf));return self.ret(0)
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

    def live_profile(self):
        if 'isp1_active' in S and 'lut_live' not in S:
            layer=self.val('isp1_active')
            self.assertIn(layer,(S['isp1_layers'],S['isp1_layers']+720))
            return self.word(layer)
        return self.val('lut_live')

    def init(self,data=None):
        self.offset=None
        self.data=data
        T.SoftPeak.setUp(self)
        if T.TNCS or hasattr(self,'firmware_segments'):
            self.assertEqual(self.call(S['tncs_match' if T.TNCS else 'isp13_match']),1)
            self.assertEqual(self.val('preview_ready'),1)
            self.u.mem_map(0x30210000,0x3000)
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
            if r(0) in (2,3,5,6,7,8,9,11,13,14,24,0x66,0x80):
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
        self.fire(540,232);self.assertFalse(self.jobs) # empty cell
        self.fire(390,90);self.assertEqual(self.jobs,[14]);self.jobs.clear()
        self.assertEqual(self.word(MARK),0x314c394d)
        self.assertEqual(self.call(0x15e0f80,0x69,4),0x28)
        self.assertEqual(self.live_profile(),0x164d1b0)
        status=T.SoftPeak.status(self,'/lut')
        self.assertEqual(status['hud'],T.TNCS_VERSION if T.TNCS else 45 if 'isp1_bound' in S else 52 if 'stock_isp_resume' in S else 46)
        if 'stock_isp_resume' in S:
            self.assertEqual((status['baseIsp'],status['isp']),(0,0))
            for state in (1,2,0):
                self.put(S['stock_state'],state)
                self.assertEqual(T.SoftPeak.status(self,'/lut')['isp'],state)
        if 'isp1_bound' in S:
            self.assertEqual((status['roll'],status['ceq']),(0,0))
        else:
            self.assertEqual((status['isp'],status['aeOn']),(0,1))
        self.assertEqual((status['v'],status['sheet'],status['selected'],status['entries']),(2,2,1,1+EXTRA))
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

    def save_viewfinder(self,name,pix):
        rgb=T.palette()[pix];bg=np.zeros_like(rgb)
        bg[:,40:680]=np.asarray(T.fixture().resize((640,480)))
        rgb[pix==0x18]=bg[pix==0x18]
        (OUT/'preview').mkdir(exist_ok=True)
        Image.fromarray(rgb).save(OUT/'preview'/name)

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
            cell=(idx+EXTRA)%9
            if not cell:self.fire(421,290,dy=-212,gesture=6)
            self.fire(400+128*(cell%3),75+160*(cell//3))
            self.assertEqual(self.jobs,[14+idx]);self.jobs.clear()
            self.assertEqual(self.word(MARK),struct.unpack_from('<I',entries[idx-1],108)[0]);self.assertEqual(self.call(0x15e0f80,0x69,1),40)
            self.assertEqual(self.live_profile(),0x16a8410+(idx-1)*352)
        self.save('nine_test.png')

    def test_reject_bank(self):
        a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
        d=bytearray(pack.item('测试',a));d[96]=1
        self.init(pack.bank([d]));self.assertEqual(self.val('loaded'),0)
        self.fire(410,280,dy=-220,gesture=6);self.fire(537,235);self.assertFalse(self.jobs)
        self.fire(375,57);self.assertEqual(self.jobs,[14])

    def test_entry_order_and_retired_widgets(self):
        self.init();self.put(MARK,0x314c394d)
        live='isp1_active' if T.TNCS else 'lut_live'
        for v in ('loaded','second',live):self.put(S[v],0xdeadbeef)
        if 'stock_isp_match' in S:
            from build_isp_f3 import HOOKS
            for pc,(original,_,_) in HOOKS.items():
                self.assertEqual(self.word(pc),original)
                self.put(pc,original^1)
                self.assertEqual(self.call(S['ext_entry']),0)
                self.assertEqual(self.val('lut_live'),0xdeadbeef)
                self.put(pc,original)
        def author(u,pc,size,_):
            for v in ('loaded','second',live):self.assertEqual(self.val(v),0)
            self.put(S[live],0x164d1b0);self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,author,begin=0xc15da024,end=0xc15da024)
        self.call(S['ext_entry']);self.assertEqual(self.val(live),0x164d1b0)
        self.assertNotIn('lut_badge',S)
        self.assertEqual(self.u.mem_read(0x160f96c,60),bytes(60))
        font=(OUT/'build/hud_zh_font.bin').read_bytes()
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

    @unittest.skipUnless('stock_isp_resume' in S,'V47 startup timing')
    def test_hud_during_isp_wait(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO)
        self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(0),begin=0x15dede0,end=0x15dede0)
        self.call(S['lut_set'],15)
        for state in (1,2,0):
            self.put(S['stock_state'],state)
            self.u.mem_write(FB,b'\x18'*T.N)
            self.paint()
            self.assertGreater(sum(v!=0x18 for v in self.u.mem_read(FB,60*720)),500)
            self.assertEqual(self.call(S['lut_resolve']),int(state==0))
            self.call(0x15da274,until=0x15da278)
            self.assertEqual(self.val('shot_keys'),0 if state else self.word(MARK))
            self.assertEqual(bool(self.val('lut_live')),state==0)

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
        for x,y in ((71,20),(140,7),(200 if LAMP else 214,40)):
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

    def test_hud_touch_edges(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO)
        forwarded=[]
        def original(*args):
            forwarded.append(self.word(self.reg(1)+8));self.ret(0)
        self.put(S['g_orig_global_msg'],0x15ffb5c)
        self.u.hook_add(UC_HOOK_CODE,original,begin=0x15ffb5c,end=0x15ffb5c)
        self.u.hook_add(UC_HOOK_CODE,lambda *args:(self.page.append(self.reg(1)),self.ret(0)),
                        begin=0x160b500,end=0x160b500)
        icons=((201,71,1),(202,71,9),(253,0,9),(254,0,13),(305,71,13)) if LAMP else (
            (215,71,1),(216,71,9),(275,0,9),(291,30,0))
        for x,y,f in ((70,0,1),*icons,
                      (306,71,10),(397,0,10),(398,29,6),(398,30,7),
                      (457,71,7),(458,71,8),(515,0,8),(516,71,11),(573,0,11),
                      (574,71,12),(651,71,12),(712,29,0)):
            with self.subTest(x=x,y=y):
                self.page.clear()
                self.hud_msg(0x400d0,x,y);self.hud_msg(0x400d1,x,y)
                self.assertEqual(self.val('dial_selected'),f if f!=12 else 0)
                self.assertEqual(self.page,[0xb00] if f==12 else [])
                self.assertFalse(forwarded)
        self.hud_msg(0x400d0,520,20)
        self.put(MSG+12,0);self.hud_msg(0x400d1);self.put(MSG+12,MSG+32)
        self.assertEqual(self.val('dial_selected'),11)
        self.put(0xc1514764,1)
        for event in (0x400d0,0x400d1):self.hud_msg(event,520,20)
        self.put(0xc1514764,0);self.put(T.PAGE,PANEL)
        for event in (0x400d0,0x400d1):self.hud_msg(event,520,20)
        self.assertEqual(forwarded,[0x400d0,0x400d1]*2)

    def test_hud_touch_driver(self):
        from touchsim import Sim,gesture
        self.init_strip();self.put(T.PAGE,T.PHOTO)
        forwarded=[]
        def original(*args):
            forwarded.append(self.word(self.reg(1)+8));self.ret(0)
        self.put(S['g_orig_global_msg'],0x15ffb5c)
        self.u.hook_add(UC_HOOK_CODE,original,begin=0x15ffb5c,end=0x15ffb5c)
        sim=Sim()
        def reports(t,points):
            sim.out.clear();gesture(sim,t,points,10)
            events=[]
            for _,event,_,x,y,_,_ in sim.out:
                self.hud_msg(event,x,y);events.append(event)
            return events
        self.assertIn(0x400d8,reports(1000,[(312,52)]*3+[(299,63)]))
        self.assertEqual(self.val('dial_selected'),10)
        reports(2000,[(421,15)]*6)
        self.assertEqual(self.val('dial_selected'),6)
        self.assertIn(0x400d2,reports(2200,[(422,43)]*6))
        self.assertEqual(self.val('dial_selected'),7)
        self.assertIn(0x400d3,reports(2900,[(420,22)]*3+[(430,34)]*2))
        self.assertEqual(self.val('dial_selected'),6)
        self.assertIn(0x400d7,reports(3500,[(510,26)]*5+[(510,76),(510,140)]))
        self.assertEqual(self.val('dial_selected'),0)
        self.assertFalse(forwarded)
        self.hud_msg(0x400d0,380,45);self.hud_msg(0x400d3,380,150)
        self.hud_msg(0x400d1,380,45)  # stale release after a large move
        self.assertEqual(self.val('dial_selected'),0)
        self.assertFalse(forwarded)
        self.assertEqual(reports(4100,[(360,180)]*6),[0x400d0,0x400d1])
        self.assertEqual(forwarded,[0x400d0,0x400d1])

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
        self.assertEqual(self.u.mem_read(FB+6*720+517,1)[0],0xea)

    def freeze_photo_snapshot(self):
        # Keep v149's snapshot unchanged so the HUD must request its own repaint.
        def snapshot(u,pc,size,_):
            u.mem_write(self.reg(0),bytes(u.mem_read(0x416d5e60,120)));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,snapshot,begin=0x15f9490,end=0x15f9490)
        for pc in (T.REPEAT,0x15e75ac):self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(0),begin=pc,end=pc)

    def test_review_half_press(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(S['sp_on'],0);self.paint();saved=self.u.mem_read(FB,T.N)
        self.put(T.PAGE,PANEL);self.call(S['lut_tick']);self.u.mem_write(FB,b'\x18'*T.N)
        self.put(0xc14c3218,3);self.put(0xc14c3210,T.MENU);self.put(T.MASK,4)
        menu=self.u.mem_read(T.MENU,T.N)
        self.hud_msg(0x10030)
        self.put(T.PAGE,T.PHOTO);self.put(0xc1513908,1);self.put(0x416d6c2c,0)
        self.put(0xc1513614,0);self.put(0xc14c8dcc,1)
        self.freeze_photo_snapshot()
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
            self.assertEqual(self.val('sp_wait_ms'),20)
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
            if n<=6:self.hud_msg(0x400d0+(n-1)%2,*((698,240),(698,145),(606,384))[(n-1)//2])
            else:self.hud_msg(0x200c1,delta=1 if n%2 else -1)
            pc=sample(n)
            self.assertEqual(pc,0x160990c,(n,self.word(done),self.word(watch+0x19c)))
        self.assertEqual(self.word(done),32)
        self.hud_msg(0x400d0,240,180);self.hud_msg(0x400d1,240,180)
        count=self.word(done)
        self.hud_msg(0x400d0,240,180);self.hud_msg(0x400d1,240,180)
        self.assertEqual(self.word(done),count)
        self.put(0xc1514a14,1);self.hud_msg(0x400d0,698,240)
        self.assertEqual(self.word(done),count)
        # Only opt-in V33-style builds skip the two monitor branches.
        trial=T.SoftPeak.status(self,'/lut').get('stall_trial',0)
        for addr,normal in ((0x160990a,0xe0b2),(0x1609a6e,0xd800)):
            self.assertEqual(self.word(addr)&65535,0x46c0 if trial else normal)
        for n in range(33,65):
            pc=sample(n)
            if trial:self.assertEqual(pc,0x160990c)
            elif pc==0x1609a72:break
        else:self.assertTrue(trial,'missing stall detection')

    def setup_grade(self,bank=True):
        self.init_strip(bank);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0x41464,0xea000000|((0x15da604-0x4146c)>>2))
        self.call(S['lut_set'],15 if bank else 0)
        self.assertEqual(self.call(S['lut_selected']),2+EXTRA if bank else 0)
        applied=self.applied=[]
        if T.TNCS:
            self.call(S['lut_resolve'])
            def observe(u,pc,*args):
                if self.reg(0)==1:applied.append(self.reduction())
            a=S['isp1_request']
            self.u.hook_add(UC_HOOK_CODE,observe,begin=a,end=a)
        def apply(u,pc,*args):
            if pc==S['live_apply']:applied.append(self.reduction())
            self.ret(0)
        for a in (S['slot_now'],S['live_apply']):self.u.hook_add(UC_HOOK_CODE,apply,begin=a,end=a)
        self.u.mem_write(FB,b'\x18'*T.N)
        self.paint()

    def reduction(self):return -struct.unpack('b',self.u.mem_read(S['grades']+22,1))[0]

    def tncs_layer(self):
        # The unit harness stubs file_job. Run the actual ARM composer here;
        # the RTOS pair test separately drives the asynchronous worker.
        self.call(S['lut_resolve'])
        p=self.val('isp1_active')
        self.assertIn(p,(S['isp1_layers'],S['isp1_layers']+720))
        self.assertEqual(self.word(p+4),self.val('grade_rev'))
        self.assertEqual(self.word(self.word(p)+108),self.word(MARK))
        words=struct.unpack('<178I',self.u.mem_read(p+8,712))
        planes=[words[k*16:k*16+16]+words[96+k*8:104+k*8] for k in range(6)]
        self.assertEqual(planes[:2],[(2048,)*24,(4096,)*24])
        for hue in (planes[2],planes[5]):
            self.assertLessEqual(hue[-1],65535)
            self.assertTrue(all(a<b for a,b in zip(hue,hue[1:])))
        self.assertLessEqual(max(planes[3]),4095)
        self.assertLessEqual(max(planes[4]),8191)
        curve=words[144:]
        if curve[0]:
            self.assertEqual(curve[0],1)
            slopes=curve[17:]
            self.assertLessEqual(max(slopes),255)
            for i in range(15):
                self.assertEqual(curve[i+2]-curve[i+1],slopes[i]+slopes[i+1])
            if self.word(MARK)>>24==0x6c:
                self.assertEqual(sum(slopes[:-1])+sum(slopes[1:]),4095)
        else:self.assertEqual(curve,(0,)*34)
        return (*planes[3:],curve)

    def tncs_standard(self):
        self.call(S['lut_set'],0)
        standard=self.tncs_layer()
        self.assertEqual(standard[3],(0,)*34)
        self.call(S['lut_set'],15)
        return standard

    @unittest.skipUnless(T.TNCS,'TNCS curve composer')
    def test_mix_curve_precision(self):
        self.setup_grade()
        base=self.word(self.val('isp1_active'))
        slopes=(159,)+tuple(range(142,112,-2))+(96,)
        self.u.mem_write(base+72,bytes(slopes))
        for mix in range(21):
            self.u.mem_write(S['grades']+22,struct.pack('b',mix-20))
            self.put(S['grade_rev'],self.val('grade_rev')+1)
            curve=self.tncs_layer()[-1]
            std=(128,)*16+(127,)
            got=curve[17:] if curve[0] else std
            if mix in (0,20):self.assertEqual(got,slopes if mix else std)
            error=0
            for i,(x,y,z) in enumerate(zip(std,slopes,got)):
                error+=(20*z-(20-mix)*x-mix*y)*(1 if i in (0,16) else 2)
                self.assertLessEqual(abs(error),20,(mix,i))
            self.assertEqual(error,0)

    def grade_tap(self,x,y):
        for e in (0x400d0,0x400d1):self.hud_msg(e,x,y)
        self.ms+=160
        self.call(S['lut_tick'])
        self.paint()

    def check_tab(self,pix,edge,y,opened):
        # On the 4:3 live view all closed tabs fit inside the right margin.
        tab=pix[y-40:y+40,edge-40:edge]
        mask=tab!=0x18
        heights=mask.sum(axis=0)
        self.assertEqual((heights[0],heights[-1]),(56,80))
        self.assertTrue((heights[1:]>=heights[:-1]).all())
        self.assertTrue(np.array_equal(mask,mask[::-1]))
        self.assertTrue((pix[y-48:y+48,edge-72:edge-40]==0x18).all())
        self.assertTrue((pix[y-48:y-40,edge-40:edge]==0x18).all())
        self.assertTrue((pix[y+40:y+48,edge-40:edge]==0x18).all())
        mid=40 if y==240 else 57
        tip=np.flatnonzero(tab[mid]==0xdb)
        tail=np.flatnonzero(tab[mid+5]==0xdb)
        self.assertGreater(len(tip),0);self.assertGreater(len(tail),0)
        self.assertEqual(tip[0]-tail[0],5 if opened else -5)
        if y==120:self.assertGreater(np.count_nonzero(tab[:46]==0xdb),300)
        if y==360:
            self.assertGreater(np.count_nonzero(tab[:46]==0xdb),150)
            self.assertEqual((tab[36,12],tab[36,16],tab[22,26]),(0x35,0xdb,0x35))
        self.assertEqual(self.call(S['hud_changed']),0)

    def test_native_filter_tab(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(FB,b'\x18'*T.N)
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/8000\0')
        self.put(0xc150f9f0,800);self.put(0xc14010c4,72);self.put(0xc1424afc,1276)
        self.u.mem_write(0xc09b7eea,b'\1');self.props[2]=2
        def screen():return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        self.paint();original=screen()
        self.check_tab(original,720,120,False);self.check_tab(original,720,240,False)
        self.assertTrue((original[60:400,40:680]==0x18).all())
        self.save_viewfinder('handles.png',original)
        self.grade_tap(706,240);self.assertEqual(self.val('drawer'),1)
        self.check_tab(screen(),632,240,True);self.check_tab(screen(),720,120,False)
        self.save_viewfinder('date.png',screen())
        # Even the padded part opens HSL over DATE without a bank.
        self.grade_tap(675,100)
        self.assertEqual((self.val('drawer'),self.val('dial_selected')),(2,12))
        self.check_tab(screen(),368,120,True)
        self.assertNotEqual(screen()[20,77],0xea);self.assertFalse(self.sel)
        self.save_viewfinder('standard-hsl.png',screen())
        self.grade_tap(348,120);self.assertTrue(np.array_equal(screen(),original))
        for i in [*range(1,10),*range(36,36+EXTRA),0]:
            self.grade_tap(140,24)
            self.assertEqual(self.val('dial_selected'),1)
            self.hud_msg(0x200c1,delta=1);self.paint()
            self.assertEqual(self.hud_index(),i)
            self.assertTrue(np.array_equal(screen()[60:400],original[60:400]))
            self.grade_tap(706,129)
            if i==36:
                self.assertEqual(self.val('drawer'),0)
                continue
            self.assertEqual((self.val('drawer'),self.val('dial_selected')),(2,12))
            self.assertEqual(self.hud_index(),i)
            self.grade_tap(348,120)
        self.assertEqual(self.val('pending_mix'),0)
        if 'edited' in S:self.assertEqual(self.val('edited'),0)
        else:self.assertFalse(any(self.u.mem_read(S['grades'],36*23)))
        self.assertTrue(np.array_equal(screen(),original))
        self.u.mem_write(FB+120*720+717,b'\x18');self.assertEqual(self.call(S['hud_changed']),1)
        self.paint();self.assertTrue(np.array_equal(screen(),original))

    def test_grade_without_bank(self):
        self.setup_grade(bank=False)
        native=0x160c3b4
        raw=bytes(self.u.mem_read(native,8*112))
        saved={};baseline={}
        for value,mode in zip((0,*range(6,15)),(0,41,42,43,44,45,48,46,47,40)):
            self.call(S['lut_set'],value);self.paint()
            key=self.word(MARK)
            self.assertEqual(self.call(0x15e0f80,0x69,1),mode)
            if T.TNCS:baseline[value]=self.tncs_layer()
            self.grade_tap(700,120)
            self.assertEqual(self.val('drawer'),2)
            self.grade_tap(400,144);self.grade_tap(684,192)
            self.assertEqual(self.val('dial_selected'),12)
            ref=S['std_record'] if not value else 0x164d1b0 if value==14 else native+112*(mode-41)
            if T.TNCS:
                layer=self.tncs_layer()
                self.assertEqual(self.live_profile(),ref)
                self.assertNotEqual(layer[2],baseline[value][2])
                self.assertEqual(layer[:2]+layer[3:],baseline[value][:2]+baseline[value][3:])
            else:
                p=self.val('lut_live')
                self.assertIn(p,(0x15faa18,0x15faab0))
                self.assertEqual((self.word(p+104),self.word(p+108)),(mode,key))
                self.assertNotEqual(self.u.mem_read(p+11,1),self.u.mem_read(ref+11,1))
                self.assertEqual(self.u.mem_read(p+72,40),self.u.mem_read(ref+72,40))
            self.grade_tap(606,336);self.hud_msg(0x200c1,delta=1)
            self.ms+=160;self.call(S['lut_tick'])
            self.assertEqual(self.word(MARK),key)
            self.assertEqual(self.call(0x15e0f80,0x69,1),mode)
            if T.TNCS:
                saved[value]=self.tncs_layer()
                self.assertLess(sum(saved[value][1]),sum(layer[1]))
            else:
                saved[value]=bytes(self.u.mem_read(self.val('lut_live'),112))
                self.assertLess(saved[value][1],self.u.mem_read(ref+1,1)[0])
            self.hud_msg(0x10032);self.hud_msg(0x10030);self.paint()
            self.assertEqual(self.val('drawer'),0)
            self.assertEqual(self.val('shot_keys'),0) # A key event is not an exposure.
        for value,record in saved.items():
            self.call(S['lut_set'],value);self.call(S['lut_resolve'])
            self.assertEqual(self.tncs_layer() if T.TNCS else self.u.mem_read(self.val('lut_live'),112),record)
            self.grade_tap(700,120);self.grade_tap(584,94);self.grade_tap(684,94)
            if T.TNCS:self.assertEqual(self.tncs_layer(),baseline[value])
            else:self.assertEqual(self.val('lut_live'),0x164d1b0 if value==14 else 0)
        self.assertEqual(self.u.mem_read(native,8*112),raw)
        self.assertEqual(len(self.applied),30)
        self.assertFalse(self.sel)

    def test_native_mix_and_cancel(self):
        self.setup_grade(bank=False)
        def current():return self.tncs_layer() if T.TNCS else self.val('lut_live')
        def record():return self.tncs_layer() if T.TNCS else bytes(self.u.mem_read(self.val('lut_live'),112))
        for value in (0,6,14):
            self.call(S['lut_set'],value);self.call(S['lut_resolve']);self.paint()
            original=current()
            self.grade_tap(700,120)
            self.assertEqual(self.val('control'),3)
            self.hud_msg(0x200c1,delta=1)
            self.hud_msg(0x10030);self.ms+=180;self.call(S['lut_tick'])
            self.assertEqual(current(),original)
            self.grade_tap(700,120);self.grade_tap(528,336)
            adjusted=record()
            if T.TNCS:self.assertNotEqual(adjusted,original)
            self.grade_tap(606,384)
            for _ in range(20):self.hud_msg(0x200c1,delta=1)
            self.ms+=160;self.call(S['lut_tick'])
            self.assertEqual(current(),original)
            for _ in range(20):self.hud_msg(0x200c1,delta=-1)
            self.ms+=160;self.call(S['lut_tick'])
            self.assertEqual(record(),adjusted)
            self.grade_tap(348,120)
        self.roll=1;self.grade_tap(700,120)
        self.assertEqual((self.val('drawer'),self.val('dial_selected')),(0,0))

    def test_tab_touch_targets(self):
        self.setup_grade()
        def touch(start,end=None,gesture=None):
            self.hud_msg(0x400d0,*start)
            if gesture:self.hud_msg(gesture,*start)
            self.hud_msg(0x400d1,*(end or start))
            return self.val('drawer')
        for drawer,top,edge in ((2,72,368),(1,192,632)):
            # Every corner works before and after the tab moves to the left.
            for dx in (72,1):
                for y in (top,top+95):
                    self.assertEqual(touch((720-dx,y)),drawer)
                    self.assertEqual(touch((edge-dx,y)),0)
            for pos in ((647,top),(700,top-1),(700,top+96)):
                self.assertEqual(touch(pos),0)
            self.assertEqual(touch((648,top),(637,top)),0)
            self.assertEqual(touch((648,top),(638,top-10),0x400d3),drawer)
            self.assertEqual(touch((edge-20,top+48),(0,0)),0)
            self.assertEqual(touch((700,top+48),(0,0),0x400d6),0)
            self.assertEqual(touch((700,top+48),(0,0)),drawer)
            self.hud_msg(0x400d0,edge-20,top+48)
            self.put(MSG+12,0);self.hud_msg(0x400d1);self.put(MSG+12,MSG+32)
            self.assertEqual(self.val('drawer'),0)
        for y in range(168,192):self.assertEqual(touch((700,y)),0)
        self.assertEqual(touch((700,120),(700,240)),0)
        self.assertEqual(touch((700,240)),1)
        # The release halo must not capture taps on the adjacent DATE row.
        words=[self.word(addr) for addr in (0xc141108c,0xc1411084)]
        self.assertEqual(touch((700,167),(700,168)),1)
        self.assertEqual(touch((700,168),(700,167)),1)
        self.assertEqual([self.word(addr) for addr in (0xc141108c,0xc1411084)],words)
        self.assertEqual(touch((700,167)),2)
        self.assertEqual(touch((367,120),(368,120)),2)
        self.assertEqual(touch((328,120)),0)

    def test_filter_tab_switch_to_lut(self):
        self.setup_grade();self.call(S['lut_set'],14);self.paint()
        self.grade_tap(140,24);self.assertEqual(self.val('dial_selected'),1)
        for i in range(2,3+EXTRA):
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.call(S['lut_selected']),i)
        self.grade_tap(706,129);self.assertEqual(self.val('drawer'),2)
        self.hud_msg(0x200c1,delta=1)
        self.call(S['lut_set'],0);self.call(S['lut_tick']);self.paint()
        self.assertEqual((self.val('drawer'),self.val('dial_selected')),(0,0))
        self.grade_tap(706,240);self.assertEqual(self.val('drawer'),1)
        self.assertEqual(self.val('pending_mix'),0)
        self.assertFalse(self.applied)

    def test_strength(self):
        self.setup_grade()
        if T.TNCS:
            neutral=self.tncs_standard()
            full=self.tncs_layer()
            self.assertNotEqual(neutral,full)
        applied=self.applied
        def tap(y):
            # The +/- and selected value now share the MIX row of the popup.
            x,y={175:(528,384),83:(684,384),129:(606,384)}.get(y,(698,y))
            self.grade_tap(x,y)
        def arrow():return [bytes(self.u.mem_read(FB+y*720+680,40)) for y in range(200,280)]
        fixed=arrow()
        def palette(edge):return [bytes(self.u.mem_read(FB+y*720+edge-40,40)) for y in range(80,160)]
        handle=palette(720)
        tap(145);self.assertEqual(self.val('drawer'),2)
        self.assertNotEqual(arrow(),fixed)
        self.assertEqual(palette(368)[:47],handle[:47])
        tap(175);self.assertEqual(self.reduction(),1)
        tap(129);self.assertEqual(self.val('dial_selected'),12)
        self.hud_msg(0x200c1,delta=-1);self.ms+=160;self.call(S['lut_tick']);self.assertEqual(self.reduction(),0)
        for _ in range(2):self.hud_msg(0x200c1,delta=1)
        self.assertEqual(applied,[1,0]);self.ms+=160;self.call(S['lut_tick']);self.assertEqual(applied,[1,0,2])
        self.paint();self.save('strength.png')
        if T.TNCS:
            mid=self.tncs_layer()
            self.assertNotIn(mid,(neutral,full))
            for a,b,c in zip(neutral[:3],mid[:3],full[:3]):
                self.assertTrue(all(min(x,z)<=y<=max(x,z) for x,y,z in zip(a,b,c)))
        else:
            mid=bytes(self.u.mem_read(self.val('lut_live'),89))
            self.assertNotEqual(mid,self.data[16:105]);self.assertEqual(sum(mid[72:88])+sum(mid[73:89]),4095)
        for i in range(18):self.hud_msg(0x200c1,delta=1)
        self.ms+=160;self.call(S['lut_tick']);self.assertEqual(applied,[1,0,2,20])
        self.hud_msg(0x200c1,delta=-1);self.hud_msg(0x10030);self.call(S['lut_tick'])
        self.assertEqual(applied,[1,0,2,20]);tap(145)
        self.hud_msg(0x10032);self.put(0xc09c306c,0);self.call(S['lut_tick'])
        self.put(0xc1513908,1);self.put(0xc1513614,0);self.put(0xc14c8dcc,1)
        self.hud_msg(0x10030);self.put(0xc09c306c,1);self.paint();tap(145)
        self.put(0xc14098a0,1);tap(83);self.assertEqual(self.reduction(),20)
        self.put(0xc14098a0,0);self.ms+=100;self.call(S['lut_tick'])
        self.assertEqual(self.reduction(),19)
        tap(129);self.hud_msg(0x200c1,delta=-1);self.ms+=160;self.call(S['lut_tick'])
        self.assertEqual(self.reduction(),18)
        tap(175);tap(175);self.assertEqual(self.reduction(),20)
        if T.TNCS:self.assertEqual(self.tncs_layer(),neutral)
        else:self.assertEqual(bytes(self.u.mem_read(self.val('lut_live'),89)),bytes([128,128,0])*24+bytes([128])*16+b'\x7f')
        tap(83);self.assertEqual(self.reduction(),19)
        for i in range(19):tap(83)
        if T.TNCS:self.assertEqual(self.tncs_layer(),full)
        else:self.assertEqual(bytes(self.u.mem_read(self.val('lut_live'),89)),self.data[16:105])
        self.grade_tap(347,147);self.assertEqual(self.val('drawer'),0)
        self.assertEqual(arrow(),fixed)
        tap(240);self.assertEqual(self.val('drawer'),1)
        self.assertEqual(palette(720),handle)
        self.save('date_live.png')
        for _ in range(3):
            tap(145);self.assertEqual(self.val('drawer'),2)
            self.assertNotEqual(arrow(),fixed)
            self.grade_tap(347,147);self.assertEqual(self.val('drawer'),0)
            self.assertEqual(arrow(),fixed)
            tap(240);self.assertEqual(self.val('drawer'),1)
            self.assertEqual(palette(720),handle)
        applied.clear()
        for direction in (1,-1)*10:
            tap(145);tap(129)
            for _ in range(8):
                self.hud_msg(0x200c1,delta=direction);self.ms+=25
                self.call(S['lut_tick']);self.paint()
            self.assertEqual(len(applied)%2,0 if direction==1 else 1)
            self.ms+=150;self.call(S['lut_tick'])
            for e in (0x400d0,0x400d1):self.hud_msg(e,280,200)
            self.assertEqual(self.val('dial_selected'),0)
            tap(240)
        self.assertEqual(applied,[8,0]*10)

    def test_popup_owns_right_edge(self):
        self.setup_grade()
        def screen():return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        original=screen()
        self.grade_tap(698,240);self.assertEqual(self.val('drawer'),1)
        self.grade_tap(698,129);self.assertEqual(self.val('drawer'),2)
        panel=screen()
        self.assertTrue((panel[72:416,719]==0x16).all())
        self.check_tab(panel,368,120,True)
        self.assertTrue(np.array_equal(panel[80:127,328:368],original[80:127,680:720]))
        # Tap the old palette, DATE handle, DATE and LIVE switches. Only
        # foreground controls may react, even when DATE was already open.
        words=[self.word(addr) for addr in (0xc141108c,0xc1411084)]
        for xy in [(698,145),(698,240),(610,240),(680,188),(680,292)]:
            self.grade_tap(*xy);self.assertEqual(self.val('drawer'),2)
            self.assertEqual([self.word(addr) for addr in (0xc141108c,0xc1411084)],words)
        self.assertEqual(self.val('channel'),6)
        self.grade_tap(347,147)
        self.assertEqual((self.val('drawer'),self.val('dial_selected')),(0,0))
        self.assertTrue(np.array_equal(original,screen()))
        self.grade_tap(698,240);self.assertEqual(self.val('drawer'),1)

    def test_color_popup(self):
        self.setup_grade()
        tap=self.grade_tap
        def unpack(record):return (record[0:72:3],record[1:72:3],record[2:72:3],record[72:])
        def live():
            if T.TNCS:return self.tncs_layer()
            return unpack(bytes(self.u.mem_read(self.val('lut_live'),89)))
        raw=live() if T.TNCS else unpack(self.data[16:105])
        def spin(d):
            for _ in range(abs(d)):self.hud_msg(0x200c1,delta=-1 if d>0 else 1)
            self.ms+=160;self.call(S['lut_tick']);self.paint()
        tap(698,129)
        self.assertEqual((self.val('drawer'),self.val('control')),(2,4))
        for i in range(7):
            tap(400+48*i,144)
            self.assertEqual(self.val('channel'),i)
            tap(606,192);spin(10)
            edited=live()
            self.assertNotEqual(raw[2],edited[2])
            self.assertEqual(raw[:2],edited[:2])
            self.assertEqual(raw[3],edited[3])
            tap(584,94);self.assertEqual(raw,live())
        tap(448,144);tap(606,192);spin(-8)
        tap(684,240);spin(3);tap(528,288);spin(-2)
        local=live();self.assertNotEqual(local[1],raw[1])
        self.assertNotEqual(local[0],raw[0])
        self.assertEqual(raw[3],local[3])
        for k in range(3):self.assertEqual(local[k][13:],raw[k][13:])
        tap(606,336);spin(-3)
        self.assertTrue(all(a<=b for a,b in zip(live()[1],local[1])))
        tap(528,384);spin(-3);adjusted=live()
        self.assertNotEqual(adjusted,local)
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/8000\0')
        self.put(0xc150f9f0,800);self.put(0xc14010c4,72);self.put(0xc1424afc,1276)
        self.u.mem_write(0xc09b7eea,b'\1');self.props[2]=2
        tap(606,240)
        self.assertEqual(self.val('control'),1)
        pix=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        for x,y,count in [(384,82,4),(562,82,2),(660,82,2),(666,124,2)]+[
                (384,179+48*i,n) for i,n in enumerate((2,3,2,5,4))]:
            for col in range(x,x+22*count,22):
                self.assertGreater(np.count_nonzero(pix[y:y+26,col:col+22]==0xdb),45,(col,y))
        self.assertTrue((pix[169:311,498:516]==0x16).all())
        self.save_viewfinder('color.png',pix)
        tap(684,94);self.assertEqual(self.val('drawer'),0)
        self.assertEqual(self.val('dial_selected'),0)
        screen=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        self.assertTrue((screen[72:416,296:680]==0x18).all())
        for index,expected in ((16,raw if T.TNCS else unpack(self.data[368:457])),(15,adjusted)):
            self.call(S['lut_set'],index);self.call(S['lut_resolve'])
            self.assertEqual(live(),expected)
            if T.TNCS:self.assertEqual(self.live_profile(),0x16a8410+(index-15)*352)
        tap(698,129);tap(584,94);self.assertEqual(raw,live())
        self.assertEqual(self.u.mem_read(0x416a8400,len(self.data)),self.data)
        self.hud_msg(0x200c1,delta=1);self.call(S['lut_set'],16)
        self.ms+=160;self.call(S['lut_tick'])
        self.assertEqual(self.val('pending_mix'),0)
        if T.TNCS:
            self.assertEqual(live(),raw)
            self.assertFalse(any(self.u.mem_read(S['grades'],2*23)))
        else:self.assertEqual(self.val('edited'),0)

    def test_grade_confirm_and_reuse(self):
        self.setup_grade();self.grade_tap(698,129)
        self.hud_msg(0x200c1,delta=1)
        self.ms+=10;self.call(S['lut_tick']);self.assertEqual(self.applied,[])
        for e in (0x400d0,0x400d1):self.hud_msg(e,684,94)
        self.call(S['lut_tick']);self.assertEqual(self.applied,[1])
        def buffer():
            if T.TNCS:
                self.tncs_layer()
                return self.val('isp1_active')
            return self.val('lut_live')
        base=buffer()
        if not T.TNCS:self.assertIn(base,(0x15faa18,0x15faab0))
        content=self.u.mem_read(base,720 if T.TNCS else 112)
        for _ in range(3):
            self.call(S['lut_resolve']);self.assertEqual(buffer(),base)
        self.grade_tap(698,129);self.grade_tap(528,384)
        self.assertNotEqual(buffer(),base)
        self.assertEqual(self.u.mem_read(base,len(content)),content)
        self.assertEqual(self.applied,[1,2])

    def test_grade_limits(self):
        self.setup_grade()
        rng=np.random.default_rng(34)
        if T.TNCS:neutral=self.tncs_standard()
        else:self.put(S['edited'],1)
        for _ in range(120):
            settings=[int(rng.choice([-s,s])) for s in [20,20,15]*7+[20]]
            settings.append(-int(rng.integers(0,21)))
            self.u.mem_write(S['grades'],struct.pack('23b',*settings))
            self.put(S['grade_rev'],self.val('grade_rev')+1)
            if T.TNCS:
                layer=self.tncs_layer()
                if settings[-1]==-20:self.assertEqual(layer,neutral)
                else:self.assertNotEqual(layer,neutral)
                continue
            self.call(S['lut_resolve'])
            ptr=self.val('lut_live')
            self.assertIn(ptr,(0x15faa18,0x15faab0))
            self.assertEqual(self.call(S['valid'],ptr),1,settings)
            if settings[-1]==-20:self.assertEqual(self.u.mem_read(ptr,72),bytes([128,128,0])*24)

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

    @unittest.skipUnless('sender_id' in S, 'new Android sharing engine')
    def test_share_device(self):
        self.init()
        self.u.mem_map(0x5fd76000,4096)
        self.u.mem_write(0xc1557774,bytes.fromhex('10aabb09cdef'))
        self.call(S['sender_id'])
        self.assertEqual(self.u.mem_read(S['g_sender_id'],17),b'10aabb09cdefa1b2\0')
        for channel,mhz in ((1,2412),(6,2437),(11,2462),(14,2484),(0,2412)):
            self.put(0x5fd76df0,0x1000+channel)
            self.assertEqual(self.call(S['m1_wifi_get_freq_mhz']),mhz)
        dev=S['g_devs']
        self.put(S['mta_st']+8,1)
        self.u.mem_write(dev,bytes(52))
        # The service, short Honor brand and scan response arrive separately.
        for ad in (bytes.fromhex('03 03 31 33'), bytes.fromhex('07 16 8c 00 00 00 00 00'),
                   b'\x1c\x16'+bytes(10)+b'\xab\x0d'+b'Magic'.ljust(14,b' ')+b'\x01'):
            self.u.mem_write(MSG,ad)
            self.call(S['parse_ad_data'],dev,MSG,len(ad))
        self.assertEqual(self.u.mem_read(dev+9,8),b'\x01\x01\x8cab0d\0')
        self.assertEqual(self.call(S['mta_get_dev_label'],0,MSG,32),1)
        self.assertEqual(self.u.mem_read(MSG,9),b'HR Magic ')

    @unittest.skipUnless('g_reoffer_cnt' in S, 'new Android sharing engine')
    def test_share_retry(self):
        self.init()
        self.u.mem_map(0x5fd76000,4096)
        def phone(address,identity):
            return struct.pack('<6sBbBBBB8s32s',address,0,-50,0,1,1,140,identity,b'Magic')
        old=phone(b'123456',b'ab0d')
        changed=phone(b'123459',b'ab0d')
        other=phone(b'654321',b'cd01')
        offers=[]
        def handle(u,pc,n,_):
            if pc==S['offer']:
                offers.append(self.reg(0))
                return self.ret(0xfffffff4 if len(offers)<=2 else 0)
            if pc==S['m1_ble_scan']:
                u.mem_write(S['g_devs'],b''.join(devices))
                return self.ret(len(devices))
            self.ret(0)
        for name in ('offer','m1_ble_scan','mta_log_flush_sync'):
            pc=S[name]
            self.u.hook_add(UC_HOOK_CODE,handle,begin=pc,end=pc)
        for devices,expected in (([other,old],[0,0,1]),([other,changed],[0,0,1]),
                                 ([other],[0,0]),([changed,changed],[0,0])):
            offers.clear()
            self.u.mem_write(S['g_devs'],old)
            self.u.mem_write(S['g_skip_ble_scan'],b'\1')
            self.put(S['mta_st']+8,1)
            self.put(S['g_dev_idx'],0)
            self.put(S['g_job_kind'],3)
            self.call(S['mta_step'])
            self.assertEqual(offers,expected)
            self.assertEqual(self.val('g_dev_idx'),1 if len(expected)==3 else 16)

    def test_share_buffer(self):
        # The ZIP buffer neighbours M9 gamma, the v1 adapter or the cold boot guard.
        # Check the entire tail after both the length and send passes.
        import io,zipfile
        self.init()
        adapter='isp1_live_nr' in S or S.get('stock_isp_match',0)>=0x164db80
        size=512 if any(k in S for k in ('stock_isp_resume','isp_sync','isp13_match','tncs_match')) else 1024 if adapter else 1920
        start,read=0x4164d780,S['m1_file_rd']
        if 'share_tick' in S: start,size=0x41622600,8192
        payload=bytes(range(251))*69
        layout=OUT/'build'/'memory.json'
        if layout.exists() and json.loads(layout.read_text())['mta_file_item_bytes']==60:
            entry=struct.pack('<28s16sIIII',b'',b'0/P0000001.JPG',0,len(payload),0,0)
        else:
            entry=struct.pack('<64s48s32sIII',b'',b'0/P0000001.JPG',b'image/jpeg',len(payload),0,0)
        self.u.mem_write(S['g_files'],entry)
        before=self.u.mem_read(start+size,0x4164ff00-(start+size))
        streamed=bytearray()
        chunks=[]
        def transfer(u,pc,n,_):
            if pc==read:
                want=self.reg(3)
                self.assertEqual(self.reg(2),start)
                self.assertLessEqual(want,size)
                chunks.append(want)
                u.mem_write(start,payload[self.reg(1):self.reg(1)+want])
                return self.ret(want)
            streamed.extend(u.mem_read(self.reg(1),self.reg(2)))
            self.ret(self.reg(2))
        for pc in (read,S['mta_tls_write']):
            self.u.hook_add(UC_HOOK_CODE,transfer,begin=pc,end=pc)
        # LTO specializes the sender to g_files, scratch and the callbacks.
        self.assertEqual(self.call(S['mta_http_send_zip'],0,1),0)
        self.assertEqual(chunks,([size]*(len(payload)//size)+[len(payload)%size])*2)
        self.assertEqual(self.u.mem_read(start+size,len(before)),before)
        with zipfile.ZipFile(io.BytesIO(streamed.split(b'\r\n\r\n',1)[1])) as z:
            self.assertEqual(z.read('0/P0000001.JPG'),payload)

    def test_background_append_handle(self):
        self.init();self.idx=bytes(35)
        events=self.append_events=[]
        def io(u,pc,size,_):
            fh=self.reg(0)
            if pc==S['file_seek']:
                self.assertEqual(self.word(fh+4),32)
                self.put(fh,73)
                # Firmware returns a status word and a filesystem result.
                self.put(self.reg(2),8 if fail=='seek' else 0)
                self.put(self.reg(2)+4,0xffffffff if fail=='seek' else 1)
                return self.ret(8 if fail=='seek' else 0)
            self.put(fh+12,4 if fail=='short' else self.reg(2))
            events.append((pc,self.word(fh)))
            self.ret(0)
        for a in (S['file_seek'],S['api_write']):
            self.u.hook_add(UC_HOOK_CODE,io,begin=a,end=a)
        for fail in (None,'seek','short','close'):
            events.clear()
            self.close_rc=0xffffffff if fail=='close' else 0
            result=self.call(S['dev_sd_append_log'],S['lut_index_file'],MSG+64,8)
            self.assertEqual(events,([] if fail=='seek' else [(S['api_write'],73)])+[(S['file_close'],73)])
            self.assertEqual(result,0xffffffff if fail else 1)
        self.open_rc=8
        def exists(u,pc,size,_):
            self.assertEqual(self.reg(0),S['lut_index_file'])
            events.append(pc);self.ret(1)
        events.clear()
        self.u.hook_add(UC_HOOK_CODE,exists,begin=0xf07a0,end=0xf07a0)
        self.assertEqual(self.call(S['dev_sd_append_log'],S['lut_index_file'],MSG+64,8),0xffffffff)
        self.assertEqual(events,[0xf07a0])

    def exposure_setup(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        # v149 takes one record per exposure, even without a button message.
        def record(*args):
            self.put(0x416d69e0,self.word(0x416d69e0)+1);self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,record,begin=0x15dede0,end=0x15dede0)
        self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(0),begin=S['file_seek'],end=S['file_seek'])
        self.u.mem_write(0xc14038d4,b'100MEDIA')
        self.idx=b''

    def test_playback_lut(self):
        self.exposure_setup()
        self.call(S['lut_set'],15);self.hud_msg(0x10032)
        self.u.mem_write(0xc14093f0,b'PC270151JPG')
        self.call(0x15da274,until=0x15da278)
        self.call(S['lut_set'],16)
        self.u.mem_write(MSG,b'\\DCIM\\100MEDIA\\PC270151.JPG\0')
        self.assertEqual(self.call(S['lut_read'],40,MSG),9)
        self.assertEqual(self.call(S['pb_slot']),99)
        def append(*args):
            if not retry:return self.ret(0)
            self.idx=bytes(self.u.mem_read(self.reg(1),8));self.ret(1)
        retry=False
        a=S['dev_sd_append_log'];self.u.hook_add(UC_HOOK_CODE,append,begin=a,end=a)
        self.call(S['lut_closed'],1,0) # RAW of the same pair
        self.assertEqual(self.call(S['lut_pending']),0)
        self.call(S['lut_closed'],1,1)
        self.assertEqual(self.call(S['pb_slot']),1) # cached before JPEG close
        self.assertEqual(self.call(S['lut_pending']),1)
        self.call(S['lut_read'],40,MSG);self.assertEqual(self.call(S['pb_slot']),1)
        self.call(S['lut_flush']);self.assertEqual(self.call(S['lut_pending']),1)
        retry=True
        self.call(S['lut_flush']);self.assertEqual(self.call(S['lut_pending']),0)
        self.assertEqual(len(self.idx),8)
        self.idx+=bytes(160)+b'bad'
        self.put(S['head'],0);self.put(S['tail'],0)
        self.u.mem_write(0xc14038d4,b'101MEDIA')
        self.put(S['loaded'],0)
        self.assertEqual(self.call(S['lut_read_v'],40,0,0,0,0,0,MSG),9)
        self.assertEqual(self.call(S['pb_slot']),99)
        self.put(S['loaded'],8)
        self.assertEqual(self.call(S['pb_slot']),1)
        self.put(0x416d6ad0,FB);a=0x15f0680
        self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(n),begin=a,end=a)
        for n,x in [(0,56),(9,182)]:
            self.assertEqual(self.call(0x15f0418,0,0,0,0,0,0,56,until=0x15f04c4),x)
        self.assertEqual(self.u.mem_read(FB+356*720+56,1),b'\xde')
        img=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        mask=np.unpackbits(np.frombuffer(self.data[148:368],np.uint8),bitorder='little').reshape(20,88)
        self.assertTrue(np.array_equal(img[361:381,71:159]==0x16,mask))
        self.u.mem_write(MSG+22,b'2');self.call(S['lut_read'],40,MSG);self.assertEqual(self.call(S['pb_slot']),99)

    def test_playback_sequence(self):
        self.exposure_setup()
        # The shot number, not the current filter at file close, joins the two tasks.
        for i in range(8):
            self.call(S['lut_set'],14+i)
            self.call(0x15da274,until=0x15da278)
        self.call(S['lut_set'],0)
        for i in range(8):
            self.put(0x416d3d6c,i)
            self.u.mem_write(0xc14093f0,('PC27015%dJPG'%i).encode())
            self.call(S['lut_closed'],1,1)
        self.assertEqual(self.val('head'),8)
        self.put(S['tail'],8)
        for i in (5,2,4,1,0,7,3,6):
            self.u.mem_write(MSG,('\\DCIM\\100MEDIA\\PC27015%d.JPG\0'%i).encode())
            self.call(S['lut_read'],40,MSG)
            self.assertEqual(self.call(S['pb_slot']),i)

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
        tap(697,310);self.assertEqual(self.val('drawer'),0)
        tap(697,240);tap(680,188);tap(680,292)
        self.assertEqual(self.word(0xc141108c),0x45544144);self.assertEqual(self.word(0xc1411084),0x46464f4c)
        self.assertEqual(jobs,[(0x15e0d29,0x8200001f),(0x15e0d29,0x8200001d)])
        tap(680,188);tap(680,292);self.assertEqual(self.word(0xc141108c)|self.word(0xc1411084),0)
        tap(610,240);self.assertEqual(self.val('drawer'),0);tap(697,240)
        tap(320,200);self.assertEqual(self.val('drawer'),0)
        self.assertEqual(self.u.mem_read(FB+280*720+660,1)[0],0x18)

    def test_focus_selector(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(0xc09b7eeb,b'\1')
        self.put(0xc15147b0,1);self.put(0xc09b972c,0xffffffff);self.props.update({9:0,10:1,11:0})
        for pc in (0x13b168,0x15e980,0x15e9b8,0x1597ec):
            self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(1),begin=pc,end=pc)
        for e in (0x400d0,0x400d1):self.hud_msg(e,544,25)
        self.paint();self.assertEqual(self.u.mem_read(FB+6*720+517,1)[0],0xea)
        for delta,mode in ((1,1),(1,2),(1,0),(-1,2),(-1,1)):
            self.hud_msg(0x200c1,delta=delta);self.assertEqual(self.props[9],mode);self.hud_msg(0x3a)
        self.assertEqual(self.word(0xc09b972c),1)
        self.put(0xc15147b0,0);self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[9],1)

    @unittest.skipUnless('lensless_focus' in S,'V55 lensless selection')
    def test_lensless_dial(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0xc09c3038,4);self.put(0xc15147b0,0);self.u.mem_write(0xc09b7eeb,b'\0')
        self.props.update({9:2,10:0,11:1,13:0})
        allowed={0,1}
        def static_ok(*args):
            self.assertEqual(self.reg(0),9)
            self.ret(int(self.reg(1) in allowed))
        self.u.hook_add(UC_HOOK_CODE,static_ok,begin=0x159950,end=0x159950)
        self.u.hook_add(UC_HOOK_CODE,lambda *a:self.ret(int(self.reg(0)!=9)),begin=0x1597ec,end=0x1597ec)
        for pc in (0x13b168,0x15e980,0x15e9b8):
            self.u.hook_add(UC_HOOK_CODE,lambda *a:self.ret(1),begin=pc,end=pc)
        for e in (0x400d0,0x400d1):self.hud_msg(e,544,25)
        self.assertEqual(self.val('dial_selected'),11)
        self.assertEqual(T.SoftPeak.status(self,'/lut')['hud'],T.TNCS_VERSION if T.TNCS else 55)
        rows={}
        def step(delta,mode):
            self.hud_msg(0x200c1,delta=delta)
            self.assertEqual((self.props[9],self.props[11]),(mode,int(mode==2)))
            self.assertEqual(self.call(S['focus_mode']),mode)
            self.hud_msg(0x3a)
            self.paint()
            row=np.frombuffer(self.u.mem_read(FB,60*720),np.uint8).reshape(60,720)
            self.assertEqual(row[6,517],0xea)
            np.testing.assert_array_equal(row[:,517:571],rows.setdefault(mode,row)[:,517:571])
        for flag in (0xc14098a0,0xc15147c8):
            self.put(flag,1);step(1,2);self.put(flag,0)
        for delta,mode in ((1,0),(1,1),(1,2),(-1,1),(-1,0),(-1,2)):step(delta,mode)
        self.assertEqual(len({r[:,517:571].tobytes() for r in rows.values()}),3)
        preview=OUT/'preview';preview.mkdir(exist_ok=True)
        Image.fromarray(T.palette()[np.vstack([rows[m] for m in (2,0,1)])]).save(preview/'lensless.png')
        self.assertEqual(self.word(0xc15147b0),0)
        self.assertEqual(self.u.mem_read(0xc09b7eeb,1),b'\0')
        self.props[0x15]=1;step(-1,0);self.props[0x15]=0
        allowed.remove(1);step(1,2)
        self.u.mem_write(0xc09b7eeb,b'\1');self.put(0xc15147b0,1);step(1,2)

    def test_hud_menu_roundtrips(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0xc1434550,2);icon=FB+(44*720+280 if LAMP else 39*720+291)
        opens=[]
        def open_wifi(u,pc,size,_):
            opens.append(self.reg(0));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,open_wifi,begin=0x1862d4,end=0x1862d4)
        for n,style in enumerate([*range(1,10),*range(36,36+EXTRA),10]):
            self.paint()
            if LAMP:self.assertEqual(self.val('assist_on'),n%2)
            expected=(0xe3 if n else 0xdb) if LAMP else 0xed
            self.assertEqual(self.u.mem_read(icon,1)[0],expected)
            self.history.clear();self.hud_msg(0x400d0,320,200)
            self.hud_msg(0x400d3,360,200);self.hud_msg(0x400d9,480,200)
            self.assertFalse(self.history)
            self.assertEqual(self.u.mem_read(icon,1)[0],expected)
            self.hud_msg(0x400d1,480,200)
            self.put(T.PAGE,PANEL);self.put(0x416d6acc,3);self.call(S['lut_tick'])
            self.ms+=600;self.call(S['sp_post'],T.REPEAT)
            self.assertEqual(self.u.mem_read(icon,1)[0],expected)
            self.put(T.PAGE,T.PHOTO);self.put(0x416d6c2c,n%2);self.call(S['lut_tick'])
            for ev in (0x400d0,0x400d1):self.hud_msg(ev,140,20)
            self.paint()
            self.assertEqual(self.u.mem_read(FB+20*720+71,1)[0],0xea)
            self.assertEqual(len(self.sel),n)
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.hud_index(),style)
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
        for mode,x,edge,item in [(2,121,60,0xc14249a0),(4,239,170,0xc14248e0),(3,523,410,0)]:
            self.put(0xc09c3038,mode);calls.clear();self.props[5]=3
            for e in (0x400d0,0x400d1):self.hud_msg(e,x,475)
            self.call(S['lut_hud'])
            for y in (438 if item else 426,477):self.assertEqual(self.u.mem_read(FB+y*720+edge,1)[0],0xea)
            self.assertEqual(self.u.mem_read(FB+478*720+edge,1)[0],0x18)
            self.hud_msg(0x200c1,delta=1)
            if item:self.assertEqual(calls,[(0x12cc94,item),(0x12fb30,MSG)])
            else:self.assertEqual(self.props[5],2)
        self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[5],3)
        for expected in (2,1,0,0):
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[5],expected)
        self.put(0xc150f9f0,25600);self.paint()
        def digits():return np.frombuffer(self.u.mem_read(FB+446*720,32*720),np.uint8).reshape(32,720)[:,410:526]
        ink=0xe3 if LAMP else 0xdb
        auto=digits();self.assertTrue((auto[:,:18]==ink).any())
        for expected in (1,2,3,4,5,6,7,8,9,9):
            self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[5],expected)
        self.paint();manual=digits()
        self.assertGreater((auto==ink).sum(),(manual==ink).sum())
        self.put(0xc09c3038,1)
        for e in (0x400d0,0x400d1):self.hud_msg(e,100,450)
        self.assertEqual(self.val('dial_selected'),0)

    @unittest.skipUnless('wb_step' in S,'V61 WB dial')
    def test_wb_dial(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(FB,b'\x18'*T.N);self.put(0xc09c3038,1)
        self.props.update({6:0,24:0,5:0});self.put(0xc150f9f0,400)
        self.put(0xc14010c4,75);self.put(0xc1424afc,1276);self.u.mem_write(0xc09b7eea,b'\1')
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/125\0')
        def allowed(*args):self.ret(1)
        self.u.hook_add(UC_HOOK_CODE,allowed,begin=0x1597ec,end=0x1597ec)
        def tap():
            for event in (0x400d0,0x400d1):self.hud_msg(event,568,452)
        def turn(d):self.hud_msg(0x200c1,delta=d)
        def screen():
            self.paint();return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        self.hud_msg(0x400d0,568,450);self.hud_msg(0x400d3,568,300);self.hud_msg(0x400d1,568,450)
        self.assertEqual(self.val('dial_selected'),0)
        self.save_viewfinder('v61-auto.png',screen())
        tap();self.assertEqual((self.val('dial_selected'),self.props[6]),(15,0))
        for a in (0xc14098a0,0xc15147c8):
            self.put(a,1);turn(-1);self.assertEqual(self.props[6],0);self.put(a,0)
            if not self.val('dial_selected'):tap()
        for d,v in [(-1,37),(-1,38),(-1,39),(1,38)]:
            turn(d);self.assertEqual((self.props[6],self.props[24]),(5,v))
        pix=screen();self.assertGreater((pix[444:474,526:636]==0xe3).sum(),60)
        self.save_viewfinder('v61-kelvin.png',pix)
        forwarded=[]
        def original(u,pc,size,_):
            forwarded.append(self.word(self.reg(1)+8));self.ret(0)
        self.put(S['g_orig_global_msg'],0x15ffb5c)
        self.u.hook_add(UC_HOOK_CODE,original,begin=0x15ffb5c,end=0x15ffb5c)
        self.hud_msg(0x10054)
        self.assertEqual((self.props[6],self.props[24],self.val('dial_selected')),(0,38,15))
        self.save_viewfinder('v61-awb.png',screen())
        turn(-1);self.hud_msg(0x10056);self.hud_msg(0x10055)
        self.assertEqual((self.props[6],self.props[24]),(5,39));self.assertFalse(forwarded)
        self.hud_msg(0x10054);self.hud_msg(0x10030);self.hud_msg(0x10055)
        self.assertEqual(forwarded,[0x10030]);self.assertEqual(self.props[6],0)
        self.hud_msg(0x10054);self.hud_msg(0x10055)
        self.assertEqual(forwarded,[0x10030,0x10054,0x10055])
        tap();turn(1)
        for i,d in ((54,-1),(0,1)):
            self.props[24]=i;turn(d);self.assertEqual(self.props[24],i)
        tap();self.assertEqual(self.props[6],0)
        self.hud_msg(0x10030);self.assertEqual(self.val('dial_selected'),0)
        for event in (0x400d0,0x400d1):self.hud_msg(event,318,452)
        self.assertEqual(self.val('dial_selected'),4);self.save_viewfinder('v61-ev.png',screen())

    def init_ev(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.props[0x12]=0
        self.ev_writes=[]
        calls=[]
        def job(u,pc,size,_):
            self.assertEqual(self.reg(0),0x12)
            if pc==0x15a7e0:
                self.props[0x12]=self.reg(1);self.ev_writes.append(self.reg(1))
            else:calls.append((pc,self.props[0x12]))
            self.ret(0)
        for pc in (0x15a7e0,0x15a5b0,0x15ca80):self.u.hook_add(UC_HOOK_CODE,job,begin=pc,end=pc)
        return calls

    def test_ev_dial(self):
        calls=self.init_ev()
        def digits():
            return np.frombuffer(self.u.mem_read(FB+444*720,30*720),np.uint8).reshape(30,720)[:,340:408].tobytes()
        for mode in (1,2,3):
            self.put(0xc09c3038,mode);self.props[0x12]=0;calls.clear()
            for e in (0x400d0,0x400d1):self.hud_msg(e,392,450)
            self.assertEqual(self.val('dial_selected'),4)
            self.paint();self.assertEqual(self.u.mem_read(FB+426*720+325,1)[0],0xea)
            zero=digits()
            for d,v in [(1,16),(-1,0),(-1,15),(-1,14)]:
                self.ms+=20;self.hud_msg(0x200c1,delta=d);self.assertEqual(self.props[0x12],v)
                self.paint();self.assertEqual(digits()==zero,v==0)
            self.ms+=110;self.call(S['lut_tick']);self.paint()
            before=self.u.mem_read(FB+438*720,40*720)
            self.u.mem_write(0xc14248ac,b'0.0\0')
            for ms in (400,1200):self.ms+=ms;self.call(S['lut_tick']);self.paint()
            self.assertEqual(self.u.mem_read(FB+438*720,40*720),before)
            self.assertEqual(calls,[(0x15a5b0,16),(0x15a5b0,14),(0x15ca80,14)])
            self.assertEqual(self.props[0x12],14)
        self.put(0xc09c3038,4)
        for e in (0x400d0,0x400d1):self.hud_msg(e,392,450)
        self.assertEqual(self.val('dial_selected'),0)
        readings=set()
        for index in (13,16,19):
            self.u.mem_write(S['manual_meter'],bytes([index]))
            self.assertTrue(self.call(S['hud_changed']))
            self.paint();readings.add(digits())
        self.assertEqual(len(readings),3)

    @unittest.skipIf(EV_DRAG,'dial-only build')
    def test_ev_dial_only(self):
        self.init_ev()
        for mode in (1,2,3):
            self.put(0xc09c3038,mode);self.props[0x12]=0;self.ev_writes.clear()
            for x in (305,405):
                self.hud_msg(0x400d0,350,449);self.hud_msg(0x400d3,x,449)
                self.hud_msg(0x400d1,x,449);self.assertFalse(self.ev_writes)
            self.hud_msg(0x400d0,350,449);self.hud_msg(0x400d1,350,449)
            self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.ev_writes,[15])

    @unittest.skipUnless(EV_DRAG,'requires touch EV')
    def test_ev_drag(self):
        self.init_ev()
        self.u.mem_write(FB,b'\x18'*T.N);self.props.update({5:3,6:0})
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/125\0')
        self.put(0xc14010c4,75);self.put(0xc1424afc,1276);self.u.mem_write(0xc09b7eea,b'\1')
        forwarded=[]
        def original(*args):forwarded.append(self.word(self.reg(1)+8));self.ret(0)
        self.put(S['g_orig_global_msg'],0x15ffb5c)
        self.u.hook_add(UC_HOOK_CODE,original,begin=0x15ffb5c,end=0x15ffb5c)
        def view():
            self.paint()
            return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        for mode in (1,2,3):
            self.put(0xc09c3038,mode);self.props[0x12]=0;self.ev_writes.clear()
            self.hud_msg(0x400d0,300,416);self.hud_msg(0x400d1,311,419)
            self.assertEqual(self.val('dial_selected'),4);self.assertFalse(self.ev_writes)
            self.hud_msg(0x400d0,350,449)
            self.hud_msg(0x200c1,delta=1);self.assertFalse(self.ev_writes)
            for x,thirds in ((362,1),(422,6),(719,15),(350,0),(0,-15),(314,-3)):
                self.hud_msg(0x400d3,x,446)
                self.assertEqual(self.word(0xc09b7ef4),15+thirds)
                self.assertEqual(self.props[0x12],self.word(0x619d54+4*(15+thirds)))
                if mode==1:
                    self.assertTrue(self.call(S['hud_changed']))
                    pix=view();self.assertEqual(pix[465,355+3*thirds],0xe3)
                    self.assertTrue((pix[460,302:408]==0xe3).any())
                    if thirds==6:self.save_viewfinder('v61-ev-slide.png',pix)
            self.hud_msg(0x400d8,314,446);self.hud_msg(0x400d1,350,449)
            self.assertTrue(self.call(S['hud_changed']))
            self.assertEqual(self.ev_writes,[15,10,1,0,30,18])
            self.assertEqual((self.val('hud_down'),self.val('dial_selected')),(0,4))
            self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[0x12],17)
            self.hud_msg(0x400d0,409,479);self.hud_msg(0x400d1,433,475)
            self.assertEqual(self.props[0x12],0)
        self.assertEqual(self.props[5],3);self.assertFalse(forwarded)
        self.hud_msg(0x400d0,360,310);self.hud_msg(0x400d1,360,310)
        self.assertEqual(forwarded,[0x400d0,0x400d1])

    @unittest.skipUnless(EV_DRAG,'requires touch EV')
    def test_ev_drag_cancel(self):
        self.init_ev()
        def finish():
            self.hud_msg(0x400d3,490,449);self.hud_msg(0x400d1,490,449)
            self.assertEqual((self.val('hud_down'),self.val('dial_selected')),(0,0))
            self.assertFalse(self.ev_writes)
        for mode in (0,4,5):
            self.put(0xc09c3038,mode);self.hud_msg(0x400d0,352,449);finish()
        self.put(0xc09c3038,1)
        for event in (0x10030,0x10032,0x200c0,0x400da,0x400db,0x400d6,0x400d7,0x400d3):
            self.hud_msg(0x400d0,352,449);self.hud_msg(event,365,400);finish()
        for addr,v in ((0xc14098a0,1),(0xc15147c8,1),(0xc09c3038,3),(0xc1514764,1),
                       (0xc1469c58,2<<16),(0xc1401120,1<<24)):
            old=self.word(addr);self.hud_msg(0x400d0,352,449);self.put(addr,v)
            self.hud_msg(0x400d3,402,449);self.put(addr,old);finish()
        self.hud_msg(0x400d0,352,449);self.ms+=13000;finish()
        self.roll=1;self.hud_msg(0x400d0,352,449);self.roll=0;finish()
        self.props[0x12]=255;self.hud_msg(0x400d0,352,449);finish()

    @unittest.skipUnless(EV_DRAG,'requires touch EV')
    def test_ev_panel_drag(self):
        from touchsim import Sim
        calls=self.init_ev();sim=Sim();events=[];seen=[]
        def post(*args):
            self.assertEqual(self.reg(2),4)
            self.jobs.append((self.reg(0),self.word(self.reg(1))));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,post,begin=0x254e8,end=0x254e8)
        def run(job):
            fn,ticket=job;self.put(MSG+96,ticket);self.call(fn,MSG+96)
        for i in range(86):
            self.ms=1000+i*10
            sim.report(self.ms,(1 if i==0 else 3 if i==85 else 2,350+min(i,84)*2,451))
            self.u.mem_write(0xc1469c48,bytes(sim.e.read_bytes(0xc1469c48,28)))
            for _,event,_,x,y,_,_ in sim.out:
                events.append(event);self.hud_msg(event,x,y)
            sim.out.clear()
            if i%10==0:
                self.call(S['lut_tick']);self.call(S['lut_tick'])
                self.assertLessEqual(len(self.jobs),1)
                if self.jobs:run(self.jobs.pop())
                seen.append(self.props[0x12])
        self.assertNotIn(0x400d3,events);self.assertIn(0x400d1,events)
        self.assertEqual(seen,[0,15,13,11,10,8,6,5,3])
        self.assertEqual(self.props[0x12],2)  # Last panel position, not the UP midpoint.
        self.assertNotIn(0x15ca80,[pc for pc,v in calls])
        for ms in (120,400,400):self.ms+=ms;self.call(S['lut_tick'])
        self.assertEqual([v for pc,v in calls if pc==0x15ca80],[2])
        # A pending poll must not change a new touch or outlive the photo page.
        def queue():
            self.put(0xc1469c58,1<<16);self.put(0xc1469c4c,350<<16);self.put(0xc1469c50,451)
            self.hud_msg(0x400d0,350,451);self.put(0xc1469c4c,280<<16);self.call(S['lut_tick'])
            return self.jobs.pop()
        old=queue();self.hud_msg(0x10030);self.hud_msg(0x400d1,280,451)
        new=queue();run(old);self.assertEqual(self.props[0x12],2)
        self.put(T.PAGE,PANEL);self.call(S['lut_tick']);self.put(T.PAGE,T.PHOTO);run(new)
        self.assertEqual((self.val('dial_selected'),self.props[0x12]),(0,2))

    def test_ev_scale(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(FB,b'\x18'*T.N);self.props.update({5:3,6:0})
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/125\0')
        self.put(0xc14010c4,75);self.put(0xc1424afc,1276);self.u.mem_write(0xc09b7eea,b'\1')
        def draw(step):
            self.props[0x12]=self.word(0x619d54+4*(15+step));self.paint()
            return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        base=draw(0);self.save_viewfinder('v61-ev-zero.png',base)
        self.assertEqual(base[454,340],0xdb)
        self.assertFalse((base[426:478,383:410]==0xdb).any())
        for sign,name in [(1,'plus'),(-1,'minus')]:
            zero=310 if sign>0 else 400
            for n in range(1,16):
                pix=draw(sign*n)
                np.testing.assert_array_equal(pix[426:,:300],base[426:,:300])
                np.testing.assert_array_equal(pix[426:,410:],base[426:,410:])
                dots=[zero+sign*18*k for k in range(1,6)]
                self.assertTrue((pix[452,dots]==0xdb).all())
                self.assertEqual((pix[452,300:410]==0xdb).sum(),5*5+4)
                bars=[zero+sign*6*k for k in range(16)]
                np.testing.assert_array_equal(pix[466,bars]==0xdb,np.arange(16)<=n)
                if n in (2,15):self.save_viewfinder(f'v61-ev-{name}-{n}.png',pix)
            np.testing.assert_array_equal(draw(0)[426:],base[426:])
        for event in (0x400d0,0x400d1):self.hud_msg(event,350,456)
        pix=draw(2);self.assertEqual(pix[466,322],0xe3)
        self.assertFalse((pix[426:478,300:410]==0xdb).any())
        self.save_viewfinder('v61-ev-selected.png',pix)

    @unittest.skipIf('isp1_bound' in S and not T.TNCS and not ('isp13_match' in S and os.getenv('M1_ISP_IMAGE')),
                     'requires f3 AE or a matching ISP v1.3 image on the photo simulator')
    def test_manual_meter_live(self):
        import test_ae_preview as ae
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['sp_on'],0)
        self.freeze_photo_snapshot()
        self.props[5]=2
        self.u.mem_write(0xc1424a2c,b'16\0')
        self.u.mem_write(0xc142496c,b'1/8000\0')
        # Both tasks share the same physical RAM and the installed ARM module.
        a=ae.TestPreview();a.u=self.u;a.sym=S
        a.put(ae.STATE+0xc4,3224)
        a.native_programs(4,4,aperture=160,us=125)
        self.assertEqual(a.half(ae.LINE),15324)
        labels=[]
        def output(u,pc,size,_):
            if 300<=self.reg(0)<410 and self.reg(1)>=426:
                labels.append(bytes(u.mem_read(self.reg(2),5)).split(b'\0')[0])
        self.u.hook_add(UC_HOOK_CODE,output,begin=S['hud_text'],end=S['hud_text'])
        def repeat(step):
            labels.clear();self.put(T.MASK,0)
            self.call(0x15f9034,T.REPEAT,0)
            self.assertEqual(self.word(T.MASK),int(step is not None))
            pix=np.frombuffer(self.u.mem_read(FB+426*720,54*720),np.uint8).reshape(54,720)
            if step is None:self.assertEqual(labels,[])
            elif step=='unknown':self.assertEqual(labels,[b'--'])
            elif not step:self.assertEqual(labels,[b'0'])
            else:
                self.assertEqual(labels,[b'0',b'-5' if step<0 else b'+5'])
                self.assertEqual((pix[40,300:410]==0xdb).sum(),4*(1+abs(step)))
            return pix
        repeat('unknown')
        rows=[]
        for i,(y,step) in enumerate(((1934,-6),(3869,-3),(7738,0),(15476,3))):
            scene=13276+i*ae.Q
            a.start(scene,14300,sensor=(250,100,160,y))
            self.assertEqual(a.half(ae.METER),scene)
            a.apply()
            rows.append(repeat(step))
            if 'stock_isp_resume' in S or 'isp13_match' in S or T.TNCS:
                self.assertEqual(T.SoftPeak.status(self,'/lut')['mMeter'],10+3*i)
        self.assertEqual(len({row[:,340:408].tobytes() for row in rows}),4)
        # Constant light does not wake the renderer. Switching preview off
        # leaves the meter live, but the stock brightness target untouched.
        a.start(16348,14300,sensor=(250,100,160,15476));a.apply()
        np.testing.assert_array_equal(repeat(None),rows[-1])
        self.put(S['preview_on'],0)
        a.start(14300,14300,sensor=(250,100,160,3869))
        self.assertEqual(a.apply(),14300)
        np.testing.assert_array_equal(repeat(-3),rows[1])
        self.put(ae.KEY,2);a.start(14300);a.apply();repeat('unknown')
        self.put(ae.KEY,1);a.start(14300);a.apply();repeat(-3)
        a.capture_line(1,4);a.start(14300);a.apply();repeat(0)
        a.capture_line(4,4);repeat('unknown')
        preview=OUT/'preview';preview.mkdir(exist_ok=True)
        Image.fromarray(T.palette()[np.vstack(rows)]).save(preview/'m_meter.png')

    @unittest.skipUnless('painted_auto_iso' in S,'TNCS V59')
    def test_auto_iso_live(self):
        import test_ae_preview as ae
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['sp_on'],0)
        self.freeze_photo_snapshot()
        self.props[5]=0
        a=ae.TestPreview();a.u=self.u;a.sym=S
        a.put(ae.STATE+0xc4,3224)
        a.put(ae.SETTINGS+0x2c,2)
        a.put(0xc146f5d4,ae.SP+0x3900)  # AE diagnostics buffer
        labels=[]
        def output(u,pc,size,_):
            if 410<=self.reg(0)<526 and self.reg(1)==447:
                labels.append(bytes(u.mem_read(self.reg(2),7)).split(b'\0')[0])
        self.u.hook_add(UC_HOOK_CODE,output,begin=S['hud_text'],end=S['hud_text'])
        def repeat(label):
            labels.clear();self.put(T.MASK,0)
            self.call(0x15f9034,T.REPEAT,0)
            self.assertEqual(self.word(T.MASK),int(label is not None))
            self.assertEqual(labels,[] if label is None else [label])
        def meter(bv):
            a.capture_controls(bv*ae.Q)
            # Stock gain -> ISO display table -> native photo properties.
            self.u.reg_write(UC_ARM_REG_R0+4,0xc1469694)
            self.u.reg_write(T.UC_ARM_REG_SP,ae.SP-0x600)
            a.run_arm(0x35b774,0x35b784)
            a.run_arm(0x91b04,0x91b60)
            return a.word(ae.HUD_AUTO_ISO)
        for dial in (0,1,2,3,4):
            for step,code in enumerate(ae.CODES[2:]):
                a.put(ae.SETTINGS+0xf0,code)
                a.native_programs(dial,0)
                self.assertEqual(meter(10),200)
                if not dial and not step:repeat(b'A200')
                cap=400<<step
                self.assertEqual(meter(-8),cap)
                repeat(f'A{cap}'.encode());repeat(None)
                self.assertEqual(meter(10),200)
                repeat(b'A200')
        self.props[5]=2;self.put(T.MASK,1);self.call(S['lut_hud'])
        self.assertEqual(self.val('painted_auto_iso'),0xffffffff)
        self.put(ae.HUD_AUTO_ISO,800);repeat(None)

    def test_photo_controls(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.props.update({2:2,3:0,8:0})
        self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(1),begin=0x1597ec,end=0x1597ec)
        for x,y,prop,expected in [(420,15,3,2),(421,44,2,3),(482,30,8,1)]:
            prev=self.props[prop]
            for e in (0x400d0,0x400d1):self.hud_msg(e,x,y)
            self.assertEqual(self.props[prop],prev)
            self.call(S['lut_hud']);self.assertEqual(self.u.mem_read(FB+(6 if prop==8 else 30 if y==44 else 0)*720+(459 if prop==8 else 399),1)[0],0xea)
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[prop],expected)
            self.hud_msg(0x3a);self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[prop],prev)
            self.hud_msg(0x3a)
        self.props[8]=1
        for e in (0x400d0,0x400d1):self.hud_msg(e,420,15)
        self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[3],0)

    def test_ratio_dial(self):
        if 'ratio_choice' not in S:self.skipTest('V59 only')
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.props.update({2:2,3:0,8:0})
        self.put(S['ratio_choice'],4)
        for e in (0x400d0,0x400d1):self.hud_msg(e,420,15)
        for i in (5,6,7,8,9,0):
            self.hud_msg(0x200c1,delta=1)
            self.assertEqual(self.val('ratio_choice'),i)
            self.assertEqual(self.props[3],0)
        self.hud_msg(0x200c1,delta=-1)
        self.assertEqual(self.val('ratio_choice'),9)

    @unittest.skipUnless('movie_flags' in S,'V61 video menu')
    def test_video_single_dial(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.props.update({0x66:5,7:0,3:2,2:2,5:3,8:0})
        self.put(S['movie_available'],1);self.put(S['movie_flags'],1)
        self.u.hook_add(UC_HOOK_CODE,lambda *args:self.ret(1),begin=0x1597ec,end=0x1597ec)
        for y,delta,expected in [(14,1,6),(45,-1,5),(29,-1,0),(30,1,5)]:
            self.hud_msg(0x3a)
            for e in (0x400d0,0x400d1):self.hud_msg(e,350,y)
            self.assertEqual(self.val('dial_selected'),10)
            self.paint()
            pix=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
            for top in (0,30):self.assertTrue((pix[top:top+30,306:398]==0xe3).any())
            self.hud_msg(0x200c1,delta=delta)
            self.assertEqual((self.props[0x66],self.props[7],self.props[3],self.val('movie_flags')),(expected,0,2,1))

    def test_flash_video(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.props.update({14:2,0x66:0,8:1})
        def allowed(*args):self.ret(int((self.reg(0),self.reg(1))!=(14,0)))
        self.u.hook_add(UC_HOOK_CODE,allowed,begin=0x1597ec,end=0x1597ec)
        def tap(x):
            for e in (0x400d0,0x400d1):self.hud_msg(e,x,31)
        tap(245);self.call(S['lut_hud']);self.assertEqual(self.u.mem_read(FB+6*720+(203 if LAMP else 217),1)[0],0xea)
        for expected in (3,1,2):
            self.hud_msg(0x200c1,delta=1);self.assertEqual(self.props[14],expected);self.hud_msg(0x3a)
        tap(343);self.call(S['lut_hud'])
        self.assertEqual(self.u.mem_read(FB+307,1)[0],0xea)
        self.props[0x66]=4  # Previous camera setting must be escapable in either direction.
        self.hud_msg(0x200c1,delta=-1);self.assertEqual(self.props[0x66],0)
        self.props[0x66]=4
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
        for a,b in ((0,60),(60,170),(170,300),(300,410),(410,526),(526,636),(636,720)):
            self.assertTrue((pix[444:474,a:b]==0xdb).any(),a)
        self.assertTrue((pix[400:426]==0x18).all())
        self.assertTrue((pix[426:430,:300]==0x18).all())
        self.assertTrue((pix[426:430,410:]==0x18).all())
        self.assertTrue((pix[427,301:409]==(0xc6 if EV_DRAG else 0x18)).all())
        self.assertTrue((pix[430:444,446:490]==0xdb).any())
        self.assertTrue((pix[474:,:300]==0x18).all())
        self.assertTrue((pix[474:,410:]==0x18).all())
        self.assertTrue((pix[478:]==0x18).all())
        self.assertEqual(tuple(T.palette()[pix[9,10]]),(180,32,43))
        for mode in range(8):
            self.put(0xc09c3038,mode);self.paint()
            yy,xx=np.where(np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)[5:55,7:71]==0xdb)
            self.assertLessEqual(abs((xx.min()+xx.max())/2-31.5),1,mode)
            self.assertLessEqual(abs((yy.min()+yy.max())/2-24.5),1,mode)
        self.put(0xc09c3038,1);self.paint()
        self.assertEqual((pix[17,653],pix[42,653]),(24,24))
        self.assertEqual((pix[19,660],pix[30,672],pix[30,708]),(24,24,24))
        self.assertEqual((pix[17,658],pix[30,653],pix[30,704]),(0xdb,0xdb,0xdb))
        self.assertTrue((pix[80:400,:680]==0x18).all())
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

    @unittest.skipUnless(LAMP,'V60 HUD')
    def test_hud_orange(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(FB,b'\x18'*T.N)
        self.put(0xc09c3038,4);self.props[5]=3
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/125\0')
        def render():
            self.paint()
            return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        for event in (0x400d0,0x400d1):self.hud_msg(event,470,455)
        for delta in (0,-1):
            if delta:self.hud_msg(0x200c1,delta=delta)
            pix=render()
            self.assertGreater((pix[444:474,410:526]==0xe3).sum(),60)
            self.assertFalse((pix[444:474,300:410]==0xe3).any())
        self.save_viewfinder('iso-selected.png',pix)
        self.hud_msg(0x10030)
        self.assertGreater((render()[444:474,410:526]==0xdb).sum(),60)

    @unittest.skipUnless(LAMP,'V60 assist shortcut')
    def test_hud_assist(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(FB,b'\x18'*T.N)
        self.props.update({14:2,0x66:0,2:2,5:0})
        self.put(0xc14010c4,75);self.put(0xc150f9f0,400)
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/125\0')
        self.put(0xc1424afc,1276);self.u.mem_write(0xc09b7eea,b'\1')
        pwm=[]
        def driver(*args):
            pwm.append((self.reg(0),self.reg(1)));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,driver,begin=0x240ac0,end=0x240ac0)
        def render():
            self.paint()
            return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        def tap(x):
            for event in (0x400d0,0x400d1):self.hud_msg(event,x,30)
        off=render()
        for wst in range(4):
            self.put(0xc1434550,wst)
            self.assertTrue(np.array_equal(off[:60],render()[:60]))
        self.hud_msg(0x400d0,280,30);self.hud_msg(0x400d3,280,120);self.hud_msg(0x400d1,280,30)
        self.assertEqual(self.val('assist_on'),0)
        self.hud_msg(0x400d0,280,30);self.hud_msg(0x400d8,265,34);self.hud_msg(0x400d1,265,34)
        self.assertEqual((self.val('assist_on'),self.val('dial_selected')),(1,13))
        self.assertFalse(pwm)
        on=render()
        self.assertEqual((on[6,255],on[44,280],off[44,280]),(0xea,0xe3,0xdb))
        self.assertTrue(np.array_equal(off[:60,202:254],on[:60,202:254]))
        self.save_viewfinder('lamp-on.png',on)
        for delta,expect in [(1,0),(1,0),(-1,1),(-1,1)]:
            self.hud_msg(0x200c1,delta=delta);self.assertEqual(self.val('assist_on'),expect)
        self.assertEqual(self.props[14],2)
        for k in (0,2,3,1):self.hud_msg(0x10030+k)
        self.assertEqual(pwm,[(0,v) for v in (100,0,100,0)])
        self.assertEqual(self.val('dial_selected'),0)
        self.hud_msg(0x10030);tap(280);self.hud_msg(0x10031)
        self.assertEqual(self.val('assist_on'),0)
        self.assertEqual(pwm[-2:],[(0,100),(0,0)])
        tap(228);self.assertEqual(self.val('dial_selected'),9)
        self.assertEqual(self.val('assist_on'),0)

    @unittest.skipUnless('hud_icons' in S,'V61 icon masks')
    def test_hud_icons(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.u.mem_write(FB,b'\x18'*T.N);self.put(0xc09c3038,1)
        self.put(0xc14010c4,75);self.put(0xc150f9f0,400);self.put(0xc1424afc,1276)
        self.u.mem_write(0xc09b7eea,b'\1')
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/125\0')
        flashes=set();lamps=set()
        for flash,meter in enumerate((1,2,0,1)):
            self.props.update({14:flash,16:meter,2:2,5:0,0x66:0})
            self.put(S['assist_on'],flash&1);self.paint()
            p=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
            for cx,icons in ((228,flashes),(280,lamps)):
                glyph=p[10:51,cx-20:cx+21]
                self.assertTrue((glyph[[0,-1]]==0x18).all())
                self.assertTrue((glyph[:,[0,-1]]==0x18).all())
                self.assertGreater((glyph==0xdb).sum(),100);icons.add(glyph.tobytes())
            self.assertEqual(p[459,30]==0xdb,meter!=2)
            self.assertEqual(p[459,22]==0xdb,meter!=0)
            frame=p[444:475,15:46]==0xdb
            self.assertTrue(np.array_equal(frame,frame[:,::-1]))
            dot=frame[11:20,11:20]
            self.assertTrue(np.array_equal(dot,dot[::-1]))
            self.assertFalse(frame[26,15]);self.assertTrue(frame[15,1])
            self.save_viewfinder('v61-icons-%d.png'%flash,p)
        self.assertEqual((len(flashes),len(lamps)),(4,2))
        self.assertTrue((p[9:16,577:649]==0x18).all())
        self.assertTrue((p[41:51,577:649]==0x18).all())
        self.put(S['sp_on'],1);self.paint()
        peak=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        self.assertTrue((peak[43:46,592:634]==0xed).all())
        self.assertTrue(np.array_equal(peak[:42,574:652],p[:42,574:652]))
        self.save_viewfinder('v61-peak-on.png',peak)
        for event in (0x400d0,0x400d1):self.hud_msg(event,228,30)
        self.paint();p=np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        self.assertTrue((p[15:46,213:244]==0xe3).any())
        self.assertFalse((p[15:46,265:296]==0xe3).any())

    @unittest.skipIf(LAMP,'Wi-Fi status replaced by assist shortcut')
    def test_hud_wifi(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        actions=[]
        def dispatch(u,pc,size,_):
            if pc!=0x14e780:actions.append((pc,self.reg(0)))
            self.ret(1)
        for pc in (0x14e780,0x163858,0x1862d4):self.u.hook_add(UC_HOOK_CODE,dispatch,begin=pc,end=pc)
        for state,color in enumerate((0x86,0xdc,0xed)):
            self.put(0xc1434550,state);self.paint()
            self.assertEqual(self.u.mem_read(FB+39*720+291,1)[0],color)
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
            self.assertEqual(self.u.mem_read(FB+39*720+291,1)[0],0x18)
            self.put(addr,old);self.paint()
            self.assertEqual(self.u.mem_read(FB+39*720+291,1)[0],0xed)

    def test_quick_cycle(self):
        self.init_strip(True);self.put(T.PAGE,T.PHOTO)
        cycle=[*range(1,10),*range(36,36+EXTRA),*range(10,18)]
        for direction,expected in [(1,cycle+[0]),(2,cycle[::-1]+[0])]:
            for e in (0x400d0,0x400d1):self.hud_msg(e,125,30)
            for idx in expected:
                self.hud_msg(0x200c1,delta=1 if direction==1 else -1)
                self.assertEqual(self.hud_index(),idx)
                self.assertEqual(self.sel[-1],(0x69,idx+5 if idx else 0,0))
        self.assertEqual(len(self.sel),36+2*EXTRA)
        self.roll=1;self.assertEqual(self.call(S['lut_next'],2),8)
        self.roll=0;self.put(0xc15147c8,1);self.call(0x15f8840,9)
        self.assertEqual(self.hud_index(),0)

    def test_dynamic_pages(self):
        a=json.loads((OUT/'fit/徕卡M9.json').read_bytes())['A']
        entries=[pack.item('LUT %02d'%i,a) for i in range(1,27)]
        for count in (6,7,8,9,16,17,18,25,26):
            self.init(pack.bank(entries[:count]))
            for _ in range(4):self.fire(420,300,dy=-200,gesture=6)
            self.assertEqual(self.val('second'),1+(count+EXTRA)//9)
            if (count+EXTRA)%9==0:
                self.fire(530,70);self.assertFalse(self.jobs)
            k=(count+EXTRA)%9;self.fire(400+128*(k%3),75+160*(k//3))
            self.assertEqual(self.jobs,[14+count]);self.assertEqual(self.hud_index(),9+count)
            self.assertEqual(self.call(0x15e0f80,0x69,1),40)
            self.assertEqual(self.live_profile(),0x16a8410+(count-1)*352)
            self.assertEqual(self.call(S['lut_next'],1),0)
            if count==26:self.save(f'page{self.val("second")+1}.png')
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
        self.assertEqual(T.SoftPeak.status(self,'/lut')['entries'],1+EXTRA)

    @unittest.skipUnless(EXTRA,'R3 profiles')
    def test_r3_profiles(self):
        self.init();self.fire(400,290,dy=-212,gesture=6)
        self.put(MARK,0x474f4c4d)
        self.assertEqual(self.call(0x15e0f80,0x69,1),0)
        self.assertEqual(self.word(MARK),0)
        for col,mode in enumerate((40,38)):
            self.fire(400+128*col,75)
            self.assertEqual(self.jobs.pop(),(14,41)[col])
            self.assertEqual(self.call(S['lut_selected']),col+1)
            self.assertEqual(self.call(0x15e0f80,0x69,1),mode)
            self.assertEqual(self.word(self.live_profile()+104),mode)
        self.fire(656,75);self.assertFalse(self.jobs)
        self.assertEqual(self.call(S['lut_selected']),2)
        self.save('v60-lut.png')
        self.assertEqual(self.call(S['lut_read'],38,0,4),9)
        self.assertEqual(self.call(S['pb_slot']),27)

    @unittest.skipUnless(EXTRA,'R3 grades')
    def test_r3_grade_switches(self):
        import test_isp_f3 as isp
        import test_lut_isp as hw
        cam=isp.instrument(hw,T.segs,OUT/'build/M1PLUS.BIN')
        tncs=isp.instrument(hw,T.segs)
        stock=isp.instrument(hw,isp.decode(T.mc,(ROOT/'official/firmware_3.2-cn.bin').read_bytes()))
        for addr,val in ((T.PAGE,T.PHOTO),(0xc14c76d2,1),(0xc14696e0,2),(0xc14697d8,200)):
            cam.put(addr,val)
        def refresh():
            cam.trace,cam.pages,cam.io,cam.gammas={},{},[],[]
            cam.call(S['isp1_refresh'],r0=S['isp1_serial']);cam.pages=None
        for serial,(style,mode) in enumerate(((14,40),(41,38),(14,40),(41,38),(0,0),(41,38),(6,41)),1):
            cam.setter(style);cam.call(0x41464,r0=0x69,r1=1)
            self.assertEqual(cam.u32(hw.CURRENT),mode)
            for bank in (0,1):
                state={0x70:200,0x148:bank,0x13c:1}
                # Native setup preserves bits in the live enable registers.
                # Give the reference the same initial shadow as the module.
                if style==41:
                    stock.m.mem_write(0x30210000,bytes(cam.m.mem_read(0x30210000,0x3000)))
                wb=(256,256)
                got=isp.capture(cam,bank,mode,state,wb)
                ref=isp.capture(stock if mode==38 else tncs,bank,mode,state,wb)
                if bank==0: live=ref
                for key in ('mat','gamma','nr'):self.assertEqual(got[key],ref[key])
                if style in (0,41):self.assertEqual(got['ceq'],ref['ceq'])
                if style==41:self.assertEqual(got['writes'],ref['writes'])
            # v149 publishes the requested mode before dequeuing our colour job.
            cam.wb=None
            for i,gain in enumerate(wb):cam.put(0x30210730+4*i,gain<<16|0x5aa5)
            cam.put(0xc1469728,mode)
            cam.put(S['isp1_serial'],serial)
            if serial==2:
                def half(*_):cam.put(0xc15147c8,1)
                hook=cam.m.hook_add(UC_HOOK_CODE,half,begin=0x41c980,end=0x41c980)
                refresh();cam.m.hook_del(hook)
                self.assertEqual(cam.u32(S['isp1_completed']),serial-1)
                self.assertNotIn('gamma',cam.trace)
                cam.put(0xc15147c8,4)
            refresh()
            self.assertEqual(cam.u32(S['isp1_completed']),serial)
            if serial>1:
                for key in ('mat','gamma','ceq'):self.assertIn(key,cam.trace)
                self.assertEqual(cam.u32(0xc1573f88),live['gamma']>>2)
                writes={a:w&0xffffffff for a,_,w in live['writes']}
                for a in (0x30210cb0,0x30210eac):self.assertEqual(cam.u32(a),writes[a])

    @unittest.skipUnless('quick_draw' in S,'R3 controls')
    def test_r3_controls(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(S['g_orig_global_msg'],0)
        self.put(0xc150b2d8,5);refresh=[]
        def apply_window(*args):refresh.append(self.val('digital_zoom'));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,apply_window,begin=0x15f3c64,end=0x15f3c64)
        self.u.mem_write(FB,b'\x18'*T.N)
        self.u.mem_write(0xc1424a2c,b'2.8\0');self.u.mem_write(0xc142496c,b'1/8000\0')
        self.put(0xc150f9f0,800);self.put(0xc14010c4,72);self.put(0xc1424afc,1276)
        self.u.mem_write(0xc09b7eea,b'\1');self.props.update({2:2,8:0,0x80:3})
        def screen():return np.frombuffer(self.u.mem_read(FB,T.N),np.uint8).reshape(480,720)
        def wheel(d):self.hud_msg(0x200c1,delta=d)
        self.paint();original=screen();self.check_tab(original,720,360,False)
        self.save_viewfinder('r3-hud.png',original)
        self.grade_tap(700,240);self.grade_tap(690,366)
        self.assertEqual(self.val('drawer'),3);self.check_tab(screen(),480,360,True)
        self.grade_tap(662,215);wheel(-1);wheel(-1);self.paint()
        self.assertEqual(self.val('digital_zoom'),2);self.assertEqual(refresh,[1,2])
        self.assertEqual(self.call(S['hud_changed']),0)
        self.save_viewfinder('r3-quick.png',screen())
        for _ in range(7):wheel(-1)
        self.assertEqual(self.val('digital_zoom'),6)
        for _ in range(7):wheel(1)
        self.assertEqual(self.val('digital_zoom'),0)
        self.props[8]=1;wheel(-1);self.assertEqual(self.val('digital_zoom'),0);self.props[8]=0
        self.grade_tap(658,286);self.paint();self.save_viewfinder('album-scroll.png',screen())
        wheel(-1);self.assertEqual(self.val('album_native'),1)
        self.paint();self.save_viewfinder('album-zoom.png',screen())
        self.assertEqual(refresh,[1,2,3,4,5,6,5,4,3,2,1,0])
        def route(u,pc,size,_):self.ret(pc)
        for addr in (0x184ae4,0x1604664):self.u.hook_add(UC_HOOK_CODE,route,begin=addr,end=addr)
        for addr in (0x1607bbc,0x1607dd4):self.assertEqual(self.word(addr),S['album_wheel'])
        self.assertEqual(self.call(S['album_wheel'],0xc09cc7f0,MSG),0x184ae4)
        self.put(MSG+8,0x400d6)
        self.assertEqual(self.call(S['album_wheel'],0xc09cc7f0,MSG),0x184ae4)
        wheel(1);self.assertEqual(self.val('album_native'),0)
        self.assertEqual(self.call(S['album_wheel'],0xc09cc7f0,MSG),0x184ae4)
        self.grade_tap(686,366)
        for _ in range(4):wheel(-1)
        self.assertEqual(self.props[0x80],6)
        for _ in range(7):wheel(1)
        self.assertEqual(self.props[0x80],0)
        self.grade_tap(460,366);self.assertEqual(self.val('drawer'),0)
        self.assertTrue(np.array_equal(screen(),original))
        self.grade_tap(700,366);self.grade_tap(700,120);self.assertEqual(self.val('drawer'),2)
        self.grade_tap(348,120);self.assertTrue(np.array_equal(screen(),original))
        self.grade_tap(700,366);self.hud_msg(0x10030);self.paint()
        self.assertEqual(self.val('drawer'),0);self.assertEqual(self.val('dial_selected'),0)

    @unittest.skipUnless('zoom_window' in S,'R3 LCD crop')
    def test_r3_window(self):
        self.init_strip();self.put(T.PAGE,T.PHOTO);self.put(0xc150b2d8,5)
        self.u.hook_add(UC_HOOK_CODE,lambda *a:self.ret(0),begin=0x15e8554,end=0x15e8554)
        ptr=MSG+256
        def window(z):
            self.put(S['digital_zoom'],z)
            self.u.mem_write(ptr+104,struct.pack('<4H',720,426,0,27))
            self.call(S['zoom_window'],ptr)
            return struct.unpack('<4H',self.u.mem_read(ptr+104,8))
        normal=window(0);self.assertEqual(normal,(720,426,0,27))
        self.assertEqual(window(2),(360,212,180,133))
        self.put(0xc1514764,1);self.assertEqual(window(2),normal)
        self.put(0xc1514764,0);self.put(T.PAGE,PANEL);self.assertEqual(window(2),normal)

    @unittest.skipUnless('album_wheel' in S,'R3 playback')
    def test_r3_album(self):
        self.init_strip();album=0xc09cc7f0
        for addr,val in ((T.PAGE,album),(0xc144b93c,8),(0xc144b78c,100),(0xc144b82c,0),(0xc144b948,0),
                         (0xc144b94c,0),(0xc144b950,0xffffffff),(MSG+8,0x200c1),(MSG+32,0x200c1)):
            self.put(addr,val)
        seen=[]
        def hit(u,pc,size,_):
            seen.append((pc,self.reg(0)) if pc==0x183080 else pc);self.ret(0)
        for addr in (0x1602954,0x1604444,0x1820a4,0x1823a8,0x183080):
            self.u.hook_add(UC_HOOK_CODE,hit,begin=addr,end=addr)
        for native in (0,1):
            self.put(S['album_native'],native)
            for delta,zoom in ((1,0x1820a4),(0xffffffff,0x1823a8)):
                seen.clear();self.put(MSG+64,delta)
                self.call(self.word(0x1607bbc),album,MSG)
                self.assertEqual(seen,[zoom] if native else [(0x183080,int(delta==1))])
        self.put(S['album_native'],0)
        def dispatch(event,delta=1):
            self.put(MSG+8,event);self.put(MSG+32,event);self.put(MSG+64,delta&0xffffffff)
            self.call(S['album_wheel'],album,MSG)
        self.put(0xc144b78c,200);seen.clear()
        dispatch(0x200c1);dispatch(0x200c1,-1)
        self.assertEqual(seen,[0x1820a4,0x1823a8])
        self.put(0xc144b78c,100);seen.clear();self.put(0xc144b82c,1)
        dispatch(0x200c1);dispatch(0x200c1,-1)
        self.assertFalse(seen);self.assertEqual(self.val('album_pending'),2)
        self.put(0xc144b82c,0);jobs=[]
        def post(u,pc,size,_):jobs.append((self.reg(0),self.word(self.reg(1))));self.ret(0)
        self.u.hook_add(UC_HOOK_CODE,post,begin=0x254e8,end=0x254e8)
        self.call(S['album_tick'],self.ms-1);self.call(S['album_tick'],self.ms)
        self.assertEqual(len(jobs),1)
        fn,stamp=jobs.pop();self.put(MSG+96,stamp);self.call(fn,MSG+96)
        self.assertEqual(seen,[(0x183080,0)])
        self.put(0xc144b82c,1);dispatch(0x200c1);self.put(0xc144b82c,0)
        self.call(S['album_tick'],self.ms);self.assertEqual(len(jobs),1)
        seen.clear()
        self.u.hook_add(UC_HOOK_CODE,hit,begin=0x184ae4,end=0x184ae4)
        for event in (0x400d0,0x400da,0x400d3,0x400d6,0x400db,0x400d1):dispatch(event)
        self.call(fn,MSG+96);self.assertEqual(seen,[0x184ae4]*6)
        self.assertFalse(self.val('album_pending'))
        self.put(0xc144b94c,2);dispatch(0x200c1);self.assertEqual(seen[-1],0x184ae4)
        self.put(0xc144b94c,0);dispatch(0x200c1);self.assertEqual(seen[-1],(0x183080,1))
        self.put(0xc144b82c,1);dispatch(0x200c1);self.call(S['album_tick'],self.ms+400)
        self.assertFalse(self.val('album_pending'))

    @unittest.skipUnless('album_pinch' in S,'V61 native playback steps')
    def test_album_index_wrap(self):
        self.init_strip();album=0xc09cc7f0
        for addr,val in ((T.PAGE,album),(album,0xa00),(0xc144b964,0xc09bbf58),(0xc144b93c,8),
                         (0xc144b78c,100),(0xc144b950,0xffffffff),(MSG+8,0x200c1),(MSG+32,0x200c1)):
            self.put(addr,val)
        loads=[]
        # Run the stock page-step and both index handlers. Stop only at UI and file services.
        def observe(u,pc,size,_):
            if pc==0x17de20:loads.append((self.reg(0),self.reg(1),self.reg(2)))
            self.ret(0)
        for pc in (0x14b4c0,0x185224,0x17de20,0x28de4,0x14bc80):
            self.u.hook_add(UC_HOOK_CODE,observe,begin=pc,end=pc)
        for index,delta in ((0,1),(2,1),(7,-1),(4,-1)):
            self.put(0xc144b938,index);self.put(MSG+64,delta&0xffffffff)
            self.call(S['album_wheel'],album,MSG)
            target=(index-delta)%8
            self.assertEqual(self.word(0xc144b938),target)
            self.assertEqual(loads,[(target,0x182ec4,2)])
            loads.clear()

    @unittest.skipUnless('play_begin' in S,'V61 still orientation')
    def test_album_orientation(self):
        self.init_strip();album=0xc09cc7f0
        for addr,val in ((T.PAGE,album),(album,0xa00),(S['g_orig_global_msg'],0),(0xc144b93c,8),
                         (0xc144b938,3),(0xc144b78c,100),(0xc144b82c,0),(0xc144b948,0),
                         (0xc144b94c,0),(0xc144b950,0xffffffff),(0xc144b940,0)):
            self.put(addr,val)
        self.assertEqual(self.u.mem_read(S['play_ready'],1)[0],1)
        def service(u,pc,size,_):
            if pc==0x1a5b0:return self.ret(file)
            self.fail('unexpected rotation sensor or reload %#x'%pc)
        for pc in (0x125ebc,0x1a5b0,0x254e8,0x17de20):
            self.u.hook_add(UC_HOOK_CODE,service,begin=pc,end=pc)
        for enabled,hdmi in ((0,0),(1,1),(1,0),(0,1)):
            for file in (1,6,8,3,0,99):
                self.put(S['portrait_on'],enabled);self.put(0xc150b2bc,hdmi)
                self.call(S['play_begin'],3)
                expected=1 if enabled and not hdmi and file in (6,8) else file
                self.assertEqual(self.call(S['play_exif'],0),expected)
                self.assertEqual(self.call(S['play_exif'],1),file)
                self.put(S['portrait_on'],1-enabled)
                for t in (1000,1200,1400):self.call(S['album_tick'],t)
                self.assertEqual(self.call(S['play_exif'],0),expected)

    @unittest.skipUnless('play_zoom_done' in S,'V61 scroll touch')
    def test_album_touch_priority(self):
        self.init_strip();album=0xc09cc7f0
        for addr,val in ((T.PAGE,album),(album,0xa00),(S['g_orig_global_msg'],0),(0xc144b93c,8),
                         (0xc144b938,3),(0xc144b78c,100),(0xc144b82c,1),(0xc144b948,0),
                         (0xc144b94c,0),(0xc144b950,0xffffffff),(MSG+8,0x200c1),(MSG+32,0x200c1),(MSG+64,1)):
            self.put(addr,val)
        jobs=[];seen=[]
        def service(u,pc,size,_):
            if pc==0x254e8:jobs.append((self.reg(0),self.word(self.reg(1))))
            else:seen.append(pc)
            self.ret(0)
        for pc in (0x254e8,0x184ae4,0x183080):self.u.hook_add(UC_HOOK_CODE,service,begin=pc,end=pc)
        def dispatch(event):
            self.put(MSG+8,event);self.put(MSG+32,event);self.put(MSG+64,1)
            self.call(S['album_wheel'],album,MSG)
        dispatch(0x200c1);self.put(0xc144b82c,0);self.call(S['album_tick'],self.ms)
        fn,ticket=jobs.pop()
        self.hud_msg(0x400d0);dispatch(0x200c1)
        self.hud_msg(0x400db);dispatch(0x400d8);dispatch(0x200c1)
        self.put(0xc144b82c,1);self.put(0xc144b78c,200)
        for event in (0x400d1,0x400d0,0x400d2):
            self.u.mem_write(0xc144b794,b'\x23'*10)
            self.hud_msg(event)
            self.assertEqual(self.u.mem_read(0xc144b794,1)[0],0)
            self.assertEqual(struct.unpack('<4H',self.u.mem_read(0xc144b796,8)),(65535,65535,0,0))
        self.put(0xc144b82c,0);self.put(0xc144b78c,100)
        self.put(MSG+96,ticket);self.call(fn,MSG+96)
        self.assertFalse(seen)
        dispatch(0x200c1);self.assertEqual(seen,[0x183080])

    @unittest.skipUnless('album_pinch' in S,'V61 pinch guard')
    def test_album_pinch_share(self):
        self.init_strip();album=0xc09cc7f0
        for addr,val in ((T.PAGE,album),(album,0xa00),(S['g_orig_global_msg'],0),
                         (0xc144b78c,100),(0xc144b82c,0),(0xc144b948,0),(0xc144b94c,0)):
            self.put(addr,val)
        for event in (0x400d0,0x400da,0x400d6,0x400db,0x400d6,0x400d1):self.hud_msg(event)
        self.put(0xc144b78c,200);self.hud_msg(0x400d6)
        self.assertFalse(self.page)
        self.put(0xc144b78c,100);self.hud_msg(0x400d0);self.hud_msg(0x400d6)
        self.assertEqual(self.page,[0x4004])

    @unittest.skipUnless('zoom_window' in S,'R3 JPEG crop')
    def test_r3_zoom_shot(self):
        self.init_strip();self.props[8]=0
        rec,info=MSG+0x400,MSG+0x2000
        for addr in (0x15e12bc,0x15e2020):
            self.u.hook_add(UC_HOOK_CODE,lambda *a:self.ret(0),begin=addr,end=addr)
        for off,val in ((0xa50,info),(0x4c,1),(0x118c,1),(0x220,2),(0x228,5184),(0x22c,3888),
                        (0x230,5184),(0x234,3888),(0x148,1440),(0x14c,1080),(0x150,1440),(0x154,1080),
                        (0x318,160),(0x31c,120),(0x1150,1),(0x1154,1),(0x1158,T.FRAME)):
            self.put(rec+off,val)
        self.put(S['digital_zoom'],2);self.call(S['ratio_shot'],info)
        self.put(S['digital_zoom'],0)  # The next dial event must not reframe this exposure.
        self.assertEqual(self.call(S['ratio_dev'],rec,0),1)
        self.assertEqual(struct.unpack('<6I',self.u.mem_read(rec+0x228,24)),(2592,1944,5184,3888,1296,972))

if __name__=='__main__':unittest.main(verbosity=2)
