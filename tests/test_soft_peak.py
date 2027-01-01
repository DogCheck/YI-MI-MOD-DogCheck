"""Run the linked ARM overlay and settings code, not a Python edge detector.

Run after tools/build_32plus_mta.py --module-only. M1_PEAK_BUILD may point
to an isolated build folder. Set M1_PEAK_SHOTS to save ARM-rendered previews.
Only simulated hardware, no camera/network I/O.
"""
import ctypes
import io
import json
import os
from pathlib import Path
import struct
import sys
import unittest

import numpy as np
from PIL import Image, ImageFilter
import unicorn as uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R0

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.getenv('M1_PEAK_BUILD', ROOT / 'build' / '7_32plus_mta'))
SHOTS = os.getenv('M1_PEAK_SHOTS')
os.environ['M1_FIRMWARE'] = str(ROOT / 'work/32plus_orig/firmware.bin')
sys.path[:0] = [str(ROOT/'tools'), str(ROOT/'sim')]
import f2image
import yuv

BASE, SITE, RET, SP = 0x15DA000, 0x5A4BC, 0x1610000+0x180000, 0x17E0000
PHOTO, PAGE, MASK = 0xC09B8088, 0xC09BC0DC, 0xC1417DC8
MENU, DEST, FRAME = 0x432E1000, 0x43345800, 0x435A1000
VIEW, REPEAT, N = 0x30190000, 0x12AAB8, 720*480
INK = (0xED, 0xDC, 0xEA, 0xF3, 0xDB)
MODULE = (BUILD/'M1PLUS.BIN').read_bytes()
SYMS = json.loads((BUILD/'symbols.json').read_bytes())
TNCS = 'tncs_match' in SYMS
TNCS_VERSION = 59 if 'assist_keys' in SYMS else 57
if TNCS:
    import m1codec as mc
    from tncs_adapter import IMAGES, tn
    from test_isp_f3 import decode
    raw = Path(os.environ['M1_ISP_IMAGE']).read_bytes()
    tn.require(tn.sha(raw) == IMAGES[TNCS_VERSION], 'Expected matching TNCS MAIN')
    segs = decode(mc, raw)
    FW = f2image.Image({k: segs[mc.STREAMS[k]['va']] for k in ('text', 'rodata', 'data')})
else:
    FW = f2image.image()


def palette():
    lut = [(0, 0, 0)] * 256
    for i in range(20, 256):
        lut[i] = tuple(FW.read(0x54E234+(i-20)*4, 3))
    for start, count in ((0x160D48A, 18), (0x160EC4B, 28)):
        for j in range(count):
            k, r, g, b = struct.unpack_from('4B', MODULE, start-BASE+4*j)
            lut[k] = r, g, b
    return np.array(lut, dtype=np.uint8)


def fixture():
    # The same subject, sharp on the left and synthetically blurred on the right.
    a, n = FW.u32(0x6E68E4), FW.u32(0x6E68E8)
    im = Image.open(io.BytesIO(FW.read(a, n))).convert('RGB').resize((360, 480))
    result = Image.new('RGB', (720, 480))
    result.paste(im, (0, 0))
    result.paste(im.filter(ImageFilter.GaussianBlur(3)), (360, 0))
    return result


def bl(site, dest):
    return 0xEB000000 | ((dest-site-8)//4 & 0xFFFFFF)


class SoftPeak(unittest.TestCase):
    def put(self, addr, value):
        self.u.mem_write(addr, struct.pack('<I', value))

    def word(self, addr):
        return int.from_bytes(self.u.mem_read(addr, 4), 'little')

    def val(self, sym):
        return self.word(SYMS[sym])

    def reg(self, i):
        return self.u.reg_read(UC_ARM_REG_R0+i)

    def call(self, addr, *args, until=RET):
        u = self.u
        for i, v in enumerate(args):
            u.reg_write(UC_ARM_REG_R0+i, v)
        u.reg_write(UC_ARM_REG_SP, SP)
        u.reg_write(UC_ARM_REG_LR, RET)
        try:
            u.emu_start(addr, until, count=12_000_000)
        except uc.UcError as e:
            raise AssertionError(f'{addr:x}: {e} at {u.reg_read(UC_ARM_REG_PC):x}, LR {u.reg_read(UC_ARM_REG_LR):x}') from e
        self.assertEqual(u.reg_read(UC_ARM_REG_PC), until)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), SP)
        return self.reg(0)

    def service(self, u, addr, size, _):
        value = 0
        if addr == SYMS['now_ms']:
            value = self.ms
        elif addr == SYMS['cur_frame']:
            # cur_frame returns the physical word address, not the CPU alias.
            value = (self.source - 0x40000000) >> 2
        elif addr == SYMS['frame_size']:
            self.put(self.reg(0), self.width)
            self.put(self.reg(1), 480)
        elif addr == SYMS['get_prop']:
            value = self.props.get(self.reg(0), 0)
        elif hasattr(self,'card') and addr in (SYMS['file_job'],0x254e8):
            self.jobs.append((self.reg(0),self.word(self.reg(1))))
        elif hasattr(self,'card') and addr in (SYMS['file_open'],SYMS['whole_file']):
            opening=addr==SYMS['file_open']
            path=bytes(u.mem_read(self.reg(int(opening)),16)).split(b'\0')[0]
            if opening:
                self.opened=self.card.get(path);value=int(self.opened is None)
            elif not self.locked:
                self.card[path]=bytes(u.mem_read(self.reg(1),self.reg(2)));value=1
        elif addr == SYMS['file_open']:
            value = 0xffffffff   # Optional M1LUT.BIN absent on an SP2-only card.
        elif hasattr(self,'card') and addr == SYMS['file_size']:
            value=len(self.opened)
        elif hasattr(self,'card') and addr == SYMS['file_read']:
            self.assertEqual(self.reg(2),len(self.opened));u.mem_write(self.reg(1),self.opened)
            self.put(self.reg(0)+12,len(self.opened))
        elif addr==0x1597ec:value=int(self.reg(0)!=0x26)
        elif addr==0x15db34:self.props[self.reg(0)]=self.reg(1)
        elif addr == SYMS['osd_request']:
            self.requests.append((self.word(self.reg(0)), self.word(self.reg(0)+4)))
        elif addr == 0x15F8798:
            value = 1
        elif addr == 0x1AFC4:
            # intercept the plane DMA only; run the author's actual dirty-row logic
            self.copies.append(tuple(self.reg(i) for i in range(3)))
        elif addr == SYMS['http_send']:
            head = self.reg(0)
            self.response = bytes(u.mem_read(self.word(head+4), self.word(head+8)))
        elif addr in (0x15EA04, 0x214F68, 0x214F6C, 0x524A4, 0x52564):
            self.fail('Native peak/CLUT modification at %x' % addr)
        u.reg_write(UC_ARM_REG_R0, value)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def setUp(self):
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        self.ms, self.width, self.source = 1000, 720, FRAME
        self.scan_cost = 0
        self.props, self.requests, self.copies = {11: 1, 13: 0}, [], []
        # Share the code and uncached aliases, as on 3.2-f3.
        self.ram = ctypes.create_string_buffer(0x1800000)
        for a in (0, 0x40000000, 0xC0000000):
            u.mem_map_ptr(a, len(self.ram), uc.UC_PROT_ALL, ctypes.addressof(self.ram))
        for name, addr, data in getattr(self, 'firmware_segments', FW.segs):
            u.mem_write(addr, bytes(data))
        u.mem_write(BASE, MODULE)
        u.mem_map(0x43210000, 0x200000)
        u.mem_map(FRAME, 0xA9000)
        u.mem_map(VIEW, 0x1000)
        u.mem_map(0x21000000, 0x1000)
        for key in ['now_ms','cur_frame','frame_size','get_prop','osd_request','whole_file',
                    'file_job','file_open','dly_tsk','dis_dsp','ena_dsp','dcache_drop','icache_flush',
                    'm1_wifi_state','http_send']:
            a = SYMS[key]
            u.hook_add(uc.UC_HOOK_CODE, self.service, begin=a, end=a)
        for a in (0x15F8798, 0x4B5B8, 0x1AFC4, 0x15EA04, 0x214F68, 0x214F6C, 0x524A4, 0x52564):
            u.hook_add(uc.UC_HOOK_CODE, self.service, begin=a, end=a)
        u.mem_write(0x15ED2D0, b'\x70\x47')  # Thumb return from full settings redraw
        self.put(0x262F8, bl(0x262F8,0x15DA36C))
        for off in (0x160D654, 0x1610094, 0x16100C4):
            a, expected, op, dest = struct.unpack_from('<4I', MODULE, off-BASE)
            self.assertEqual(self.word(a), expected)
            self.put(a, op | ((dest-a-8)//4 & 0xFFFFFF))
        self.call(SYMS['ext_begin'])
        self.assertEqual(self.val('sp_on'), 0)
        self.assertEqual(self.val('sp_level'), 2)
        self.assertEqual(self.val('sp_color'), 0)
        self.call(SYMS['ext_wait_worker'], 0)
        self.assertEqual(self.word(SITE), bl(SITE, SYMS['sp_post_v']))
        self.assertEqual(self.val('sp_ready'), 1)
        self.put(PAGE, PHOTO)
        self.put(0xC09B7EE8,1)
        self.put(0x416D6ACC,1)
        self.put(0xC09D0628, 720)
        self.put(0xC09D062C, 480)
        self.put(0x416D6C2C, 1)
        self.put(0xC14C76D2, 1)
        self.put(0xC1513614, 1)
        self.put(VIEW+0x80, 360)
        self.put(VIEW+0xA0, 0x006A027F)
        self.put(VIEW+0xA4, 0x000E01E1)
        self.put(VIEW+0xA8, 0x10000480)
        self.put(VIEW+0xAC, 0x10000400)
        self.u.mem_write(DEST, bytes([20])*N)
        self.u.mem_write(MENU, bytes([22])*N)
        self.put(0x416D5B40, 0x32)
        self.put(0x416D6B24, 5)

    def tap(self, x, y, end=None, gesture=None):
        buf = 0x1740000
        events=[(0x400D0,(x,y)),(0x400D1,end or (x,y))]
        if gesture:events.insert(1,(gesture,(x,y)))
        for event, (tx,ty) in events:
            self.put(buf+8,event)
            self.put(buf+12,buf+16)
            self.put(buf+20,buf+32)
            self.put(buf+36,tx | ty<<16)
            self.call(SYMS['ext_global_msg'],0,buf)
        for cb, arg in self.requests:
            self.assertEqual(cb,SYMS['ext_osd_draw_cb'])
            self.call(cb,arg)
        self.requests.clear()

    def screen(self, fn=REPEAT, dt=180):
        self.ms += dt
        self.put(MASK, 1)
        vals = [0x200+i for i in range(13)]
        vals[4], vals[6] = fn, MASK
        self.call(SITE, *vals, until=SITE+4)
        self.assertEqual(self.reg(0), self.word(MASK))
        self.assertEqual([self.reg(i) for i in range(1,13)], vals[1:])
        return np.frombuffer(self.u.mem_read(DEST,N), np.uint8).reshape(480,720)

    def save_menu(self, name):
        if SHOTS:
            path=Path(SHOTS);path.mkdir(parents=True,exist_ok=True)
            pix=np.frombuffer(self.u.mem_read(MENU,N),np.uint8).reshape(480,720)[:,176:]
            Image.fromarray(palette()[pix]).save(path/name)

    def test_ratio_keyboard(self):
        if 'ratio_choice' not in SYMS:self.skipTest('V59 only')
        self.put(PAGE,0x1741000);self.put(0x1741000,0xb00)
        for addr,n in [(0x416d5b40,9),(0x416d6b18,9),(0x416d6b24,2)]:self.put(addr,n)
        self.call(SYMS['ext_osd_draw_cb'],15)
        self.save_menu('ratio.png')
        self.tap(600,30)
        for key in '2.34D5:1<>':
            k='123<456>789:0.DK'.index(key)
            self.tap(244+136*(k%4),182+85*(k//4))
        self.save_menu('keyboard.png')
        self.assertEqual(bytes(self.u.mem_read(SYMS['input'],7)),b'2.35:1\0')
        self.tap(652,437)
        self.assertEqual(self.val('ratio_choice'),10)
        self.save_menu('custom.png')
        self.tap(407,96)
        self.assertEqual(self.val('ratio_choice'),0)

    @unittest.skipUnless('settings_scroll' in SYMS,'native settings')
    def test_settings_pages(self):
        sub,tab=0x416d5b40,0x416d6b24
        self.put(SYMS['g_orig_global_msg'],0)
        self.put(PAGE,0x1741000);self.put(0x1741000,0xb00);self.put(sub,0)
        self.assertEqual(self.word(0x160f66e),0)
        self.assertEqual([self.call(0x15edbd5,a) for a in (0x29,0x43,0x46,0x47)],[0x32]*4)
        route=[]
        def switch(u,pc,size,data):
            route.append((self.reg(0),self.reg(1)))
            self.put(sub,self.reg(1));self.service(u,pc,size,data)
        self.u.hook_add(uc.UC_HOOK_CODE,switch,begin=0x15edac4,end=0x15edac4)
        self.call(SYMS['ext_osd_draw_cb'],15)
        def track():return [self.u.mem_read(MENU+y*720+705,1)[0] for y in (60,180,300,420)]
        self.assertEqual(track(),[0xc6,22,22,22])
        def state():return self.word(sub),self.val('g_panel_open')
        for swipe in (True,False):
            self.tap(610,440,(610,90),0x400d6 if swipe else None)
            self.assertEqual(state(),(0x32,0))
            self.call(SYMS['ext_osd_draw_cb'],15)
            self.assertEqual(track(),[22,0xc6,22,22])
            self.tap(610,30);self.tap(205,30)  # no previous/next header here
            self.tap(625,410,(625,414))  # don't toggle across rows
            self.assertEqual(state(),(0x32,0))
            self.assertEqual((self.val('preview_on'),self.val('assist_on')),(1,0))
            self.tap(622,445,(622,164),0x400d6 if swipe else None)
            self.assertEqual(state(),(0x30,0));self.call(SYMS['ext_osd_draw_cb'],15)
            self.assertEqual(track(),[22,22,0xc6,22])
            self.tap(622,445,(622,164),0x400d6 if swipe else None)
            self.assertEqual(state(),(0x33,0));self.call(SYMS['ext_osd_draw_cb'],15)
            self.assertEqual(track(),[22,22,22,0xc6])
            self.tap(622,445,(622,164),0x400d6)
            self.assertEqual(state(),(0x33,0))
            self.tap(410,94,(410,375),0x400d7 if swipe else None)
            self.assertEqual(state(),(0x30,0))
            self.tap(410,94,(410,375),0x400d7 if swipe else None)
            self.assertEqual(state(),(0x32,0))
            self.tap(410,94,(410,375),0x400d7 if swipe else None)
            self.assertEqual(state(),(0,0))
        self.assertEqual(route,[(5,0x32),(5,0x30),(5,0x33),(5,0x30),(5,0x32),(5,0)]*2)
        self.put(0x416d6e5c,3)  # v149 owns a live drag; don't dispatch twice
        self.tap(610,440,(610,90),0x400d6)
        self.put(0x416d6e5c,0);self.put(tab,4)
        self.tap(610,440);self.tap(410,352,(410,95),0x400d6)
        self.assertEqual(len(route),12)
        self.put(tab,5)
        self.tap(400,150,(400,370),0x400d7)
        self.assertEqual(route[12:],[(4,0)])

    @unittest.skipUnless('settings_scroll' in SYMS,'V60 native scroll')
    def test_settings_native_drag(self):
        sub,tab=0x416d6b18,0x416d6b1c
        self.put(tab,5);self.put(sub,0)
        # Run the real v149 drag prepare/finish handlers; stub only external
        # drawing, option enumeration and menu persistence on the test CPU.
        for pc in (0x15e09bc,0x15ed0e0,0x15edc40,0x15f1998):
            self.u.mem_write(pc,b'\x70\x47')
        def pos():return self.word(tab),self.word(sub)
        def hit(y,x=412):return self.call(SYMS['settings_hit'],x|y<<16)
        self.assertEqual([hit(y) for y in (0,399,400,479)],[11,15,0,0])
        for start,dir,dest in ((0,1,50),(50,1,48),(48,1,51),(51,2,48),(48,2,50),(50,2,0),(0,2,0)):
            next_tab=4 if start==0 and dir==2 else 5
            self.assertEqual(self.call(SYMS['settings_dirs']),2 if start==51 else 3)
            for commit in (0,1):
                self.call(0x15f09f8,dir)
                self.assertEqual((self.word(0x416d4548),self.word(0x416d454c)),(next_tab,dest))
                self.assertEqual(pos(),(5,start))
                self.call(0x15f17f8,commit)
                self.assertEqual(pos(),(next_tab,dest) if commit else (5,start))
            if dest in (48,51):
                self.assertEqual([hit(y) for y in (0,34,102,171,479)],[0]*5)
            if dest==50:
                self.assertEqual([hit(y) for y in (0,68,69,138,206,274,275,479)],[11,11,12,13,14,14,0,0])
                self.assertEqual(hit(20,105),1)
        self.assertEqual(self.call(SYMS['settings_dirs']),3)
        self.put(tab,5);self.put(sub,0x47)
        self.assertEqual(self.call(SYMS['settings_dirs']),8)
        self.put(0x416d6b14,4)
        self.assertEqual(self.call(SYMS['settings_dirs']),4)

    @unittest.skipUnless('settings_press' in SYMS,'V60 touch feedback')
    def test_settings_feedback(self):
        self.assertEqual(self.word(0x15f0c60),bl(0x15f0c60,SYMS['settings_press']))
        for i,(top,end) in enumerate(((0,69),(69,138),(138,206),(206,275))):
            self.assertEqual(self.call(SYMS['settings_press'],11+i),22)
            self.assertEqual([self.word(0x416d6d34+4*j) for j in range(4)],[176,top,520,end-top])
        self.put(0x416d5b40,0x31)
        self.call(SYMS['settings_press'],11)
        self.assertEqual((self.word(0x416d6d38),self.word(0x416d6d40)),(60,70))
        self.put(0x416d4554,5);self.put(0x416d6b1c,5)
        self.put(0x15fe6c0,0xe12fff1e)  # report native effect number, no display task
        for old,new,dir,effect in ((0,50,4,7),(50,48,4,7),(48,51,4,7),(51,48,8,8),
                                   (48,50,8,8),(50,0,8,8),(50,0x47,4,9),(0x47,50,8,10)):
            self.put(0x416d4550,old);self.put(0x416d6b18,new);self.put(0x416d6b14,dir)
            self.assertEqual(self.call(SYMS['settings_transition'],dir),effect)
            self.assertEqual(self.word(0x416d6b14),1<<(effect-7))

    @unittest.skipUnless('version_hit' in SYMS,'V61 firmware information')
    def test_version_update_entry(self):
        self.put(PAGE,0x1741000);self.put(0x1741000,0xb00)
        for addr in (0x416d5b40,0x416d6b18,0x416d6bcc):self.put(addr,0x47)
        self.put(0x416d6b1c,5)
        desc=self.word(0x160f088+4*7)
        self.assertEqual(self.word(desc+16),SYMS['version_hit'])
        tap,key=self.word(desc+20),self.word(desc+24)
        self.assertEqual((tap,key),(SYMS['version_tap'],0x15ec7c5))
        def hit(x,y):return self.call(SYMS['settings_hit'],x|y<<16)
        for x in (176,203,204,300,450,620,695):
            button=22 if x>=204 else 0
            self.assertEqual([hit(x,y) for y in (59,199,200,269,270,333,395,396,438)],
                             [20,0,21,21,button,button,button,0,0])
        self.assertEqual(hit(696,305),0)
        for row,box in ((21,[176,200,520,70]),(22,[204,270,492,126])):
            self.call(SYMS['settings_press'],row)
            self.assertEqual([self.word(0x416d6d34+4*i) for i in range(4)],box)
        # Run the menu renderer on the actual plane, isolating the native rows.
        self.u.mem_write(0x15ea058,b'\x70\x47')
        self.put(0x416d6acc,3);self.put(0x416d6ad0,MENU)
        def render(sub):
            self.u.mem_write(MENU,b'\x16'*N);self.put(0x1743000,sub)
            self.call(SYMS['settings_menu_draw'],0x1743000,5,1)
            return np.frombuffer(self.u.mem_read(MENU,N),np.uint8).reshape(480,720)
        self.assertTrue((render(0x46)==0x16).all())
        plane=render(0x47);button=plane[270:396,204:696]
        self.assertEqual(np.count_nonzero(plane!=0x16),np.count_nonzero(button!=0x16))
        self.assertEqual((button[0,0],button[0,246],button[63,0]),(0x16,0xe3,0xe3))
        self.assertTrue(np.array_equal(button==0x16,(button==0x16)[::-1,::-1]))
        # All four glyphs occupy one centered line, not two stacked words.
        label=button[48:78,184:308]
        self.assertEqual((button==0x14).sum(),(label==0x14).sum())
        for glyph in np.hsplit(label,4):self.assertGreater((glyph==0x14).sum(),40)
        self.assertEqual(self.call(SYMS['settings_press'],22),0xe3)
        routes=[];switches=[]
        def action(u,pc,size,data):
            if pc==0x15ec780:switches.append(self.reg(0))
            else:routes.append((self.reg(0),self.reg(1)))
            self.service(u,pc,size,data)
        for pc in (0x15ec780,0x160b500):
            self.u.hook_add(uc.UC_HOOK_CODE,action,begin=pc,end=pc)
        self.call(tap,1);self.call(tap,3)
        self.assertEqual(switches,[1]);self.assertFalse(routes)
        self.call(tap,2)
        self.assertEqual(routes,[(0xc09bbf58,0x2800)])
        # Run the unchanged PLAY + Q callback and compare the page and context.
        msg=0x1742000
        for event in (0x10050,0x10054,0x1005b,0x10051,0x10055):
            self.put(msg+8,event);self.call(key,msg)
        self.assertEqual(routes,[routes[0]]*2);self.assertEqual(switches,[1])
        self.put(0x416d6b18,0x32);self.call(tap,2)
        self.assertEqual(len(routes),2)

    def backup_menu(self):
        self.put(SYMS['g_orig_global_msg'],0)
        self.put(PAGE,0x1741000);self.put(0x1741000,0xb00);self.put(0x416d5b40,0x30)

    @unittest.skipUnless('backup_tap' in SYMS,'V61 third page')
    def test_electronic_shutter(self):
        self.backup_menu();setup=0xc141107c;other=0x58073221;commits=[]
        def commit(u,pc,size,data):
            commits.append((self.reg(0),self.word(self.reg(1)),self.reg(2)))
            self.service(u,pc,size,data)
        self.u.hook_add(uc.UC_HOOK_CODE,commit,begin=0x160b3cc,end=0x160b3cc)
        self.put(setup,other)
        def check(on):
            self.assertEqual(self.call(0x15ed875,24),on)
            self.assertEqual(self.word(setup),other | (on<<21))
            self.assertEqual(self.u.mem_read(MENU+377*720+(677 if on else 635),1)[0],0xdb)
        self.tap(640,377);check(1)
        self.put(0x1741000,0x4002);self.put(0x416d6b18,0)
        hit=self.call(0x15f7195,630 | 410<<16);self.assertEqual(hit,12)
        self.call(0x15f6d4d,hit)
        self.backup_menu();self.call(SYMS['ext_osd_draw_cb'],15);check(0)
        self.tap(260,377);check(1)
        self.tap(630,341,(630,345));check(1)
        for flag in (0xc1401123,0xc14098a0,0xc15147c8):
            self.put(flag,1);self.tap(640,377);self.put(flag,0);check(1)
        self.tap(640,377);check(0)
        self.assertEqual(commits,[(0x15e6bc9,0,4)]*4)
        self.put(setup,0);self.tap(640,377)
        self.assertEqual(self.word(setup),0x58200221)

    @unittest.skipUnless('sound_load' in SYMS,'V61 sound page')
    def test_sound(self):
        import zlib
        self.backup_menu();self.jobs=[];self.locked=False;self.put(0xc14010d0,1)
        shot,focus,settings=b'\\M1SHOT.BIN',b'\\M1FOCUS.BIN',b'\\M1USER.BIN'
        def sample(n):
            pcm=b'\x01\xff'*(n//2)
            return b'Y1S1'+struct.pack('<I',zlib.crc32(pcm))+pcm
        self.card={shot:sample(31200),focus:sample(15360)}
        for a in (SYMS['file_size'],SYMS['file_read'],SYMS['file_close'],0x1000ac):
            self.u.hook_add(uc.UC_HOOK_CODE,self.service,begin=a,end=a)
        buf=0x1742000
        def play(src):
            self.put(buf,src);self.put(buf+4,70);self.call(0x18224,buf,until=0x18228)
            self.assertEqual(self.word(buf+4),70)
            return self.word(buf)
        def flush():
            while self.jobs:
                fn,arg=self.jobs.pop(0);self.put(buf,arg);self.call(fn,buf)
        self.call(SYMS['sound_load']);self.assertEqual(self.val('sound_valid'),3)
        self.assertEqual(play(0x6014d8),0x6014d8)
        self.tap(440,445);self.assertEqual(self.val('sound_options'),16)
        self.assertEqual(self.val('g_panel_open'),0)
        self.put(0x416d5b40,0x33)
        self.tap(440,69);self.tap(440,450);self.tap(440,66,(440,70))
        self.assertEqual((self.val('sound_options'),self.val('g_panel_open')),(16,0))
        self.tap(440,34);self.assertEqual(self.val('g_panel_open'),4)
        self.tap(430,95);self.assertEqual(self.val('sound_options'),17)
        self.assertEqual(play(0x61ceb0),0x61ceb0)
        self.tap(430,234);flush();self.assertEqual(self.val('sound_options'),21)
        self.put(SYMS['sound_options'],0);self.call(SYMS['sound_load']);self.assertEqual(self.val('sound_options'),21)
        for addr,path in ((0x6014d8,shot),(0x6041e0,shot),(0x61ceb0,focus)):
            wav=play(addr);n=len(self.card[path])-8
            self.assertEqual(self.word(wav+40),n);self.assertEqual(self.word(wav+24),48000)
            self.assertEqual(self.u.mem_read(wav+44,n),self.card[path][8:])
        quiet=play(0x610262);self.assertEqual(self.u.mem_read(quiet+44,1920),bytes(1920))
        self.tap(430,95);self.assertEqual(play(0x6014d8),quiet);self.assertNotEqual(play(0x61ceb0),quiet)
        self.assertEqual(play(0x657890),0x657890)
        self.tap(430,450);self.assertEqual(self.val('g_panel_open'),0)
        self.assertEqual(self.word(0x416d5b40),0x33)
        for invalid in (sample(1920)[:-1]+b'X',sample(15364),sample(1916),b'',None):
            self.card[focus]=invalid;self.call(SYMS['sound_load']);self.assertEqual(self.val('sound_valid'),1)
            self.assertEqual(play(0x61ceb0),0x61ceb0)
        self.put(SYMS['sound_options'],0);self.card[settings]=bytes(8)
        self.call(SYMS['sound_load']);self.assertEqual(self.val('sound_options'),0)

    @unittest.skipUnless('hdmi_tick' in SYMS,'V61 HDMI monitor')
    def test_hdmi_rebind(self):
        self.u.mem_map(0x30220000,0x1000)
        calls=[]
        def monitor(u,pc,size,data):
            calls.append(tuple(self.reg(i) for i in range(4)));self.service(u,pc,size,data)
        self.u.hook_add(uc.UC_HOOK_CODE,monitor,begin=0x3778c,end=0x3778c)
        def route(mode,enabled=1):
            self.put(SYMS['dev_hdmi_live'],enabled);self.put(0xc15719b4,mode)
            self.put(0xc150b2bc,1);self.put(0xc150b2d8,19)
            self.call(SYMS['hdmi_route_v'],0,0,0,0,0,0xc09bbf58,until=0x150d40 if enabled else 0x150cec)
        def tick(dt=100):
            self.ms+=dt;self.call(SYMS['hdmi_tick'],self.ms)
        for mode in (25,26):
            calls.clear();route(mode)
            self.put(0x30220044,480);self.put(0x30220048,360);tick()
            self.put(0x30220044,1080);tick()
            self.put(0x30220048,720);self.put(0xc15147c8,1);tick()
            self.assertFalse(calls);self.put(0xc15147c8,0);tick();tick()
            self.assertEqual(calls,[(mode,1440,1080,1)])
        calls.clear()
        for other in (1,23,24,30,31):route(other);tick()
        route(25,0);tick()
        route(25);self.put(0xc150b2d8,23);tick()
        route(25);self.put(PAGE,0x1741000);self.put(0x1741000,0xa00);tick()
        self.put(PAGE,PHOTO);tick(1600)
        for connected,dest in ((0,0x150d34),(1,0x150d40)):
            route(25);self.put(0xc150b2bc,connected)
            self.assertEqual(self.call(SYMS['hdmi_remove_v'],1,0,0,0,0,0xc09bbf58,until=dest),0)
            self.assertEqual(self.val('hdmi_live_session'),0)
            tick()
        self.assertFalse(calls)
        self.jobs=[];self.card={}
        self.u.hook_add(uc.UC_HOOK_CODE,monitor,begin=0x9a8cc,end=0x9a8cc)
        def worker():
            self.assertEqual(len(self.jobs),1)
            fn,stamp=self.jobs.pop();self.put(0x1742000,stamp);self.call(fn,0x1742000)
        self.put(0x30220044,480);self.put(0x30220048,360)
        route(25);tick(299);self.assertFalse(self.jobs);tick();tick()
        route(25);worker()  # stale monitor request after hotplug
        tick(310);self.put(0xc15147c8,1);worker();self.assertFalse(calls)
        self.put(0xc15147c8,0);route(26);tick(310);worker();tick(300)
        self.assertFalse(self.jobs);self.assertEqual([v[:2] for v in calls],[(4,0)])
        self.put(0x30220044,1080);self.put(0x30220048,720);tick()
        self.assertEqual(calls[-1],(26,1440,1080,1))
        self.put(0xc150b2bc,0);self.put(0xc15719b4,1);self.put(0xc150b2d8,4)
        self.call(SYMS['hdmi_remove_v'],until=0x150d34);tick(320);worker()
        self.assertEqual(calls[-1][:2],(4,0))
        self.put(0x30220044,480);self.put(0x30220048,360);tick();tick()
        self.assertEqual(calls[-1],(1,720,480,1));self.assertEqual(len(calls),4)

    @unittest.skipUnless('movie_limit' in SYMS,'V61 recording switch')
    def test_movie_limit(self):
        self.backup_menu();stops=[]
        def stop(u,pc,size,data):
            stops.append(self.reg(0));self.service(u,pc,size,data)
        self.u.hook_add(uc.UC_HOOK_CODE,stop,begin=0x13e170,end=0x13e170)
        for enabled in (0,1,0):
            self.assertEqual(self.val('movie_unlocked'),enabled)
            for limit,t in ((1800,1799),(1800,1800),(1800,1801),(1800,3600),(2,2)):
                stops.clear();self.u.reg_write(UC_ARM_REG_R0+4,t)
                self.call(0x13e3ac,limit,until=0x13e3b4)
                self.assertEqual(stops,[limit] if t>=limit and not(enabled and limit==1800) else [])
            self.tap(645,171)

    @unittest.skipUnless('backup_tap' in SYMS,'V61 settings backup')
    def test_card_settings(self):
        import zlib
        self.backup_menu();self.card={};self.jobs=[];self.locked=False
        for a in (SYMS['file_size'],SYMS['file_read'],SYMS['file_close'],0x254e8,0x1597ec,0x15db34,0x14ea88,0x160b3cc):
            self.u.hook_add(uc.UC_HOOK_CODE,self.service,begin=a,end=a)
        def state():return self.u.mem_read(SYMS['backup_state'],1)[0]
        def run_job():
            self.assertEqual(len(self.jobs),1)
            proc,arg=self.jobs.pop();self.put(0x1742000,arg);self.call(proc,0x1742000)
        def action(y):
            self.tap(400,y);self.tap(400,y);run_job()
        def tick():
            self.ms+=201;self.call(SYMS['backup_tick'],self.ms)
        def restore():
            action(102);self.tap(400,102)
            for _ in range(3):
                tick();run_job()
                if state()!=6:break
        main,old=b'\\M1SET.BIN',b'\\M1SET.BAK'
        self.put(0xc14010d0,0);self.tap(400,34);self.assertEqual(state(),10);self.assertFalse(self.jobs)
        self.put(0xc14010d0,1);action(102);self.assertEqual(state(),9)
        self.props.update({6:5,24:37,0x80:4,14:3,0x66:5,7:0});self.tap(650,171);action(34)
        first=self.card[main];self.assertEqual(len(first),48);self.assertEqual(state(),3)
        if 'movie_flags' in SYMS:
            self.assertEqual(self.val('movie_available'),0)  # V59 never receives V61 hooks
            self.put(SYMS['movie_available'],1)
            flags=1
            self.tap(640,240);self.assertEqual(self.val('movie_flags'),flags)
            if 'portrait_on' in SYMS:
                self.put(SYMS['album_native'],1)
                self.tap(640,308);self.assertEqual(self.val('portrait_on'),1)
                self.tap(640,377);self.assertEqual(self.val('portrait_on'),1)
            action(34);updated=self.card[main];self.assertEqual(updated[-7],(flags<<1) | 17)
            self.assertEqual(updated[13:15],bytes([5,0]))
            self.tap(640,377);self.assertEqual(self.call(0x15ed875,24),0)
            if 'portrait_on' in SYMS:
                self.assertEqual(updated[-8],131)
                self.put(SYMS['album_native'],0)
                self.tap(640,308);self.assertEqual(self.val('portrait_on'),0)
            self.ms+=610;self.tap(640,240);self.assertEqual(self.val('movie_flags'),0)
            self.assertEqual((self.props[0x66],self.props[7]),(5,0))
            restore()
            self.assertEqual((state(),self.val('movie_flags')),(7,flags))
            self.assertEqual((self.props[0x66],self.props[7]),(5,0))
            self.assertEqual(self.call(0x15ed875,24),1)
            if 'portrait_on' in SYMS:
                self.assertEqual((self.val('portrait_on'),self.val('album_native')),(1,1))
            self.card[main]=first
            restore()
            self.assertEqual((state(),self.val('movie_flags')),(7,0))
            self.assertEqual(self.call(0x15ed875,24),0)
            legacy=first[:-8]+bytes([first[-8]&3,(first[-7]&7)|4])+first[-6:-4]
            self.card[main]=legacy+struct.pack('<I',zlib.crc32(legacy))
            self.tap(640,377);action(102);self.tap(400,102);tick();run_job()
            self.assertEqual((state(),self.call(0x15ed875,24)),(7,1))
            retired=legacy[:13]+bytes([4])+legacy[14:]
            self.card[main]=retired+struct.pack('<I',zlib.crc32(retired));restore()
            self.assertEqual((state(),self.val('movie_flags'),self.props[0x66],self.props[7]),(8,0,5,0))
            self.tap(640,377);self.card[main]=first
            self.tap(400,102);self.put(0x416d5b40,0x32);tick();self.backup_menu();run_job()
            self.assertEqual(state(),0)
            if 'portrait_on' in SYMS:
                self.assertEqual((self.val('portrait_on'),self.val('album_native')),(0,0))
        self.assertEqual(first[4+27],3)  # slow-sync flash
        self.assertEqual(zlib.crc32(first[:-4]),int.from_bytes(first[-4:],'little'))
        self.props[24]=41;self.locked=True;action(34);self.assertEqual(state(),9);self.assertEqual(self.card[main],first)
        self.locked=False;action(34);self.assertEqual(self.card[old],first)
        self.card[main]=first[:-1]+bytes([first[-1]^1]);self.props.update({6:0,24:0,0x80:1})
        self.tap(650,133);action(102);self.assertEqual(state(),5);self.assertEqual(self.props[6],0)
        self.tap(400,102)
        for _ in range(4):tick();tick();run_job()
        self.assertEqual((state(),self.props[6],self.props[24],self.props[0x80],self.val('movie_unlocked')),(7,5,37,4,1))
        self.put(0xc1411084,0x46464f4c);self.put(0xc141108c,0x45544144)
        for a in (0x15e6a74,0x15e6e18,0x160b3cc):self.u.hook_add(uc.UC_HOOK_CODE,self.service,begin=a,end=a)
        action(102);self.tap(400,102)
        for _ in range(3):tick();run_job()
        self.assertEqual((state(),self.word(0xc1411084),self.word(0xc141108c)),(7,0,0))
        self.card[main]=first;self.props[0x80]=1;action(102);self.assertEqual(state(),4)
        self.tap(400,102);tick();self.put(0x416d5b40,0x32);run_job()
        self.assertEqual(self.props[0x80],1);self.assertEqual(state(),8)
        self.put(0x416d5b40,0x30);self.card[old]=first[:-1]
        invalid=first[:4]+b'\x7f'+first[5:-4]
        self.card[main]=invalid+struct.pack('<I',zlib.crc32(invalid))
        action(102);self.assertEqual(state(),9);self.assertFalse(self.jobs)
        invalid=first[:-8]+b'\x04'+first[-7:-4]
        self.card[main]=invalid+struct.pack('<I',zlib.crc32(invalid))
        action(102);self.assertEqual(state(),9);self.assertFalse(self.jobs)

    def test_settings(self):
        flat='settings_scroll' in SYMS
        self.put(SYMS['g_orig_global_msg'],0)
        self.put(PAGE, 0x1741000);self.put(0x1741000,0xB00)
        self.call(SYMS['ext_osd_draw_cb'],15)
        self.save_menu('entry.png')
        self.tap(400,375,end=(400,446))
        self.assertEqual(self.val('g_panel_open'),0)
        self.tap(440,308 if flat else 444)
        self.assertEqual(self.val('g_panel_open'),2)
        self.save_menu('peak-off.png')
        self.assertEqual(self.u.mem_read(MENU+94*720+635,1)[0],0xdb)
        self.tap(635,96)
        self.assertEqual(self.val('sp_on'),1)
        self.assertEqual(self.u.mem_read(MENU+94*720+677,1)[0],0xdb)
        self.assertEqual(self.u.mem_read(MENU+94*720+635,1)[0],0x9e)
        self.save_menu('menu.png')
        for i,ink in enumerate(INK):
            self.tap(246+100*i,224);self.tap(246+100*i,380)
            self.assertEqual((self.val('sp_color'),self.val('sp_level')),(i,i))
            self.assertEqual(self.u.mem_read(MENU+230*720+246+i*100,1)[0], ink)
            self.assertEqual(self.u.mem_read(MENU+255*720+246+i*100,1)[0],0xDB)
        self.tap(342,235);self.tap(541,380)
        self.assertEqual((self.val('sp_color'),self.val('sp_level')),(1,3))
        self.tap(402,96);self.assertEqual(self.val('sp_on'),0)
        self.tap(220,442);self.assertEqual(self.val('g_panel_open'),0)
        if flat:self.put(0x416d5b40,0)
        self.tap(403,440 if flat else 375);self.assertEqual(self.val('g_panel_open'),1)
        if 'hdmi_choose' in SYMS:
            self.save_menu('r3-hdmi.png')
            for n,expected in enumerate(((30,31),(25,26),(23,24))):
                self.assertEqual(self.val('hdmi_resolution'),n)
                for region,mode in enumerate(expected):
                    self.assertEqual(self.call(SYMS['hdmi_choose'],0xffff,0,region),mode)
                    self.assertEqual(self.call(SYMS['hdmi_choose'],8,0,region),23)
                self.tap(513,237)
            self.tap(472,306);self.tap(472,365)
            self.assertEqual(self.val('hdmi_resolution'),0)
        self.tap(223,31);self.assertEqual(self.val('g_panel_open'),0)
        if flat:self.put(0x416d5b40,0x32)
        self.tap(403,308 if flat else 445);self.assertEqual(self.val('g_panel_open'),2)
        self.assertEqual((self.val('sp_color'),self.val('sp_level')),(1,3))
        self.assertEqual(self.val('dev_usb_mode'),0)

    @unittest.skipUnless('preview_ready' in SYMS,'exposure preview')
    def test_preview_switch(self):
        flat='settings_scroll' in SYMS
        self.put(SYMS['g_orig_global_msg'],0)
        installed=int(TNCS or 'stock_isp_match' in SYMS)
        self.assertEqual((self.val('preview_ready'),self.val('preview_on')),(installed,installed))
        self.put(SYMS['preview_ready'],0);self.put(SYMS['preview_on'],0)
        self.put(PAGE,0x1741000);self.put(0x1741000,0xB00)
        self.call(SYMS['ext_osd_draw_cb'],15)
        if not flat:self.tap(620,30)
        self.assertEqual(self.val('g_panel_open'),0 if flat else 3)
        y=377 if flat else 94
        self.tap(410,y)  # unavailable hook must not be enabled by a tap
        self.assertEqual(self.val('preview_on'),0)
        if not flat:self.tap(220,30)
        # Both targets run the same menu once the installer succeeds.
        self.put(SYMS['preview_ready'],1);self.put(SYMS['preview_on'],1)
        self.put(SYMS['preview_delta'],1024)
        if flat:self.call(SYMS['ext_osd_draw_cb'],15)
        else:self.tap(420,369,(410,94),0x400D6)
        self.assertEqual(self.val('g_panel_open'),0 if flat else 3)
        self.assertEqual(self.status('/lut')['aeOn'],1)
        self.assertEqual(self.u.mem_read(MENU+y*720+677,1)[0],0xdb)
        self.save_menu('preview-on.png')
        self.tap(260,y)
        info=self.status('/lut')
        self.assertEqual((info['aeOn'],info['aeQ10']),(0,0))
        self.assertEqual(self.u.mem_read(MENU+y*720+635,1)[0],0xdb)
        self.save_menu('preview-off.png')
        if not flat:self.tap(380,y,(0,0),0x400D6)
        self.assertEqual((self.val('g_panel_open'),self.val('preview_on')),(0 if flat else 3,0))
        # Simulate a native row repaint.
        for pc in (SYMS['mta_tick'],SYMS['ensure_dynamic_hooks']):
            self.u.hook_add(uc.UC_HOOK_CODE,self.service,begin=pc,end=pc)
        self.u.mem_write(MENU+(y-34)*720,b'\x16'*(68*720))
        self.ms+=250
        self.call(SYMS['ext_tick'])
        self.assertEqual(self.requests,[(SYMS['ext_osd_draw_cb'],15)])
        self.call(*self.requests.pop())
        self.assertEqual(self.u.mem_read(MENU+y*720+635,1)[0],0xdb)
        self.ms+=250
        self.call(SYMS['ext_tick'])
        self.assertFalse(self.requests)
        self.tap(620,y,(500,y+1))  # horizontal drag, not a tap
        if flat:
            self.assertEqual(self.val('preview_on'),0)
            self.tap(640,y,(0,0))
            self.assertEqual((self.val('preview_on'),self.val('assist_on')),(1,0))
            return
        self.tap(380,90,(0,0),0x400D7)
        self.assertEqual((self.val('g_panel_open'),self.val('preview_on')),(0,0))
        self.tap(381,444,(375,96))  # coordinates-only swipe
        self.assertEqual((self.val('g_panel_open'),self.val('preview_on')),(3,0))
        self.tap(214,445)
        self.assertEqual(self.val('g_panel_open'),0)
        self.tap(605,30)
        self.tap(640,90,(0,0))
        self.assertEqual(self.val('preview_on'),1)
        self.assertEqual((self.val('sp_on'),self.val('dev_usb_mode')),(0,0))
        self.tap(342,100,(342,300))
        self.assertEqual((self.val('g_panel_open'),self.val('preview_on')),(0,1))

    @unittest.skipUnless('assist_keys' in SYMS,'TNCS V59')
    def test_assist_switch(self):
        flat='settings_scroll' in SYMS
        pwm=[]
        self.u.mem_map(0x30210000,0x3000)  # full press samples the ISP registers
        def driver(u,addr,size,data):
            pwm.append((self.reg(0),self.reg(1)))
            self.service(u,addr,size,data)
        self.u.hook_add(uc.UC_HOOK_CODE,driver,begin=0x240ac0,end=0x240ac0)
        self.put(SYMS['g_orig_global_msg'],0)
        def key(k):
            self.put(0x1740008,0x10030+k)
            self.assertEqual(self.call(SYMS['ext_global_msg'],0,0x1740000),1)
        self.put(PAGE,0x1741000);self.put(0x1741000,0xb00)
        self.call(SYMS['ext_osd_draw_cb'],15)
        if not flat:self.tap(620,30)
        self.assertEqual(self.val('assist_on'),0)
        key(0);key(1)
        self.assertEqual(pwm,[])
        self.call(0x37579c,1);self.call(0x37579c,0)
        self.assertEqual(pwm,[(0,100),(0,0)])
        y=445 if flat else 164
        self.tap(250,y)
        self.assertEqual((self.val('assist_on'),self.val('preview_on')),(1,1))
        self.assertEqual(self.u.mem_read(MENU+y*720+677,1)[0],0xdb)
        self.save_menu('assist-on.png')
        for lens,focus in ((0,0),(0,2),(1,1),(1,2)):
            self.put(PAGE,PHOTO)
            self.u.mem_write(0xc151477d,bytes([lens]))
            self.put(0xc15147b0,lens)
            self.u.mem_write(0xc14c76d2,bytes([focus]))
            pwm.clear()
            key(0);key(0);self.call(0x37579c,0)  # AF lock should not turn it off
            key(2);self.call(0x37579c,1)  # late AF request during exposure
            key(3);key(1);key(3)
            self.assertEqual(pwm,[(0,v) for v in (100,100,0,0,100,0)])
        self.put(PAGE,0x1741000)
        key(0);self.tap(675,y)
        self.assertEqual((self.val('assist_on'),self.val('assist_keys')),(0,0))
        self.assertEqual(pwm[-2:],[(0,100),(0,0)])

    @unittest.skipUnless('card_msg' in SYMS,'TNCS V59')
    def test_card_confirmation(self):
        progress,stamp,busy=0x416d6b10,0x416d6bb4,0x416d5b90
        dialog,selected=0x416d6bcc,0x416d6b18
        down,up,double,timer=0x400d0,0x400d1,0x400d2,0x7e575
        buf,page=0x1740000,0x1741000
        self.put(PAGE,page);self.put(page,0xb00)
        self.put(0xc1469c4c,400<<16);self.put(0xc1469c50,260)
        self.put(0xc1469c58,1<<16)
        commits=[]
        protected=0

        jobs=(0x15edcd0,0x15edd0c,0x14e7d4,0x15ede8,0x43a40,0x7781c,0x15dd90,0x15eddac,0x43710,0x2f910)
        def intercept(u,addr,size,data):
            if addr==0x15ecebc:
                # Stop before any storage or reset job, then emulate the busy state.
                commits.append((self.word(dialog),self.word(progress)))
                self.put(stamp,0);self.put(busy,1)
                u.reg_write(UC_ARM_REG_PC,0x15ecf05)
                return
            if addr in jobs:
                self.fail('Unexpected storage or reset operation at %x'%addr)
            self.service(u,addr,size,data)
            if addr==0x14e780:u.reg_write(UC_ARM_REG_R0,1)
            if addr==0x163a54:u.reg_write(UC_ARM_REG_R0,protected)
        for a in (0x15ecebc,*jobs,0x14e780,0x163a54,0x14defc):
            self.u.hook_add(uc.UC_HOOK_CODE,intercept,begin=a,end=a)

        def handler(action):
            return self.word(self.word(0x160f088+(action-0x40)*4)+0x18)
        def send(event):
            self.put(buf+8,event)
            self.call(handler(action),buf)
        def tick(count):
            for _ in range(count):
                self.ms+=31
                if self.ms%100<31:
                    # Execute the actual Thumb call site from the background poll.
                    self.call(0x15efda1,self.ms,until=0x15efda4)
                send(timer)

        # The third dialog is under reset (0x32), not card settings (0x31).
        for action,header in ((0x44,0x31008d),(0x45,0x310075),(0x46,0x320073)):
            self.assertEqual(self.word(self.word(0x160f088+(action-0x40)*4)),header)
            self.put(0x416d5b88,2 if action==0x45 else 0)
            self.put(0x416d5b8c,int(action==0x45))
            self.assertEqual(handler(action),SYMS['card_msg'])
            for a in (dialog,selected,0x416d5b40):self.put(a,action)
            self.put(busy,0);commits.clear()
            send(down);tick(3)
            self.assertEqual(self.word(progress),93)
            self.call(0x15f07d9,self.ms)  # unmodified v149 clears the same word
            self.assertEqual(self.word(progress),0)
            send(up);send(double);tick(36)
            self.assertEqual(self.word(stamp),0)
            for a,value in ((0xc1469c4c,203<<16),(0xc1469c50,308),
                            (0xc1469c58,2<<16),(0x416d6e5c,2),(busy,1),
                            (PAGE,PHOTO),(selected,action^1),(0x416d6d78,1)):
                with self.subTest(action=action,changed=hex(a)):
                    old=self.word(a)
                    send(down);tick(24)
                    self.put(a,value);tick(1);self.put(a,old);tick(36)
                    self.assertEqual(self.word(stamp),0)
                    self.assertEqual(commits,[])
            send(down);tick(25);send(up);tick(36)
            if action!=0x46:
                protected=1;send(down);tick(36);protected=0
            if action==0x45:
                self.put(0x416d5b88,0);send(down);tick(36);self.put(0x416d5b88,2)
            send(down);tick(33)
            self.assertEqual((self.word(progress),commits),(1023,[]))
            tick(1);tick(36)
            self.assertEqual(commits,[(action,1054)])
        self.put(page,0x4004);self.put(progress,1)
        self.assertEqual(self.call(0x15efda1,self.ms,until=0x15efda4),1)
        self.put(page,0xb00);self.put(dialog,0x47);self.put(selected,0x47)
        self.assertEqual(self.call(0x15efda1,self.ms,until=0x15efda4),0)
        self.assertEqual(self.word(progress),0)

    def status(self, uri='/sp'):
        self.response = b''
        self.u.mem_write(0x1742000, uri.encode()+b'\0\0')
        self.assertEqual(self.call(SYMS['dev_http_request'], 73, 0x1742000), 1)
        return json.loads(self.response)

    @unittest.skipUnless('isp1_pair' in SYMS,'requires colour diagnostics')
    def test_meter_and_lines(self):
        self.u.mem_map(0x30210000,0x3000)
        if TNCS:
            self.assertEqual(self.call(SYMS['tncs_match']),1)
            self.assertEqual(self.status('/lut')['pipeline'],f'TNCS-{TNCS_VERSION}')
        else:
            self.assertFalse(self.status('/lut')['isp'])
            for addr,word in ((0x3e68a4,0xea14f606),(0x3e6da0,0xea14f4d5),(0x3d751c,0x1b1532b7),
                              (0x92477c,2337|(2072<<16)),(0x924898,22|(3788<<16))):
                self.put(addr,word)
        self.put(0x30210730,(512<<16 | 451) if TNCS else 451<<16);self.put(0x30210734,513<<16)
        self.put(0xc1573f88,0xc0927000>>2);self.put(0x30211170,712)
        self.put(0xc14697d8,100);self.put(0xc1406890,600)
        src=np.full((480,360),0x3c505a78,dtype='<u4')
        self.u.mem_write(FRAME,src.tobytes())
        clean=self.status('/lut')
        self.assertEqual((clean['liveY'],clean['lines'],clean['bands']),(100,0,0))
        self.assertNotIn('pre',clean)
        msg=0x1740000
        self.put(msg+8,0x10032)
        self.call(SYMS['lut_input'],msg,0,0)
        pair=SYMS['isp1_pair']
        self.assertEqual(struct.unpack('<8I',self.u.mem_read(pair,32)),(1,100,600,100,451,513,1,712))
        self.assertNotIn('shot',self.status('/lut'))
        self.u.mem_write(pair+32,struct.pack('<8I',1,0,200,425,499,1,128,40))
        shutter=0xc15147c8
        def tick(state):
            self.put(shutter,state)
            self.call(SYMS['lut_tick'])
        expected=55 if 'lensless_focus' in SYMS else 54 if 'isp13_match' in SYMS else 53 if 'isp_sync' in SYMS else 45
        self.assertEqual(clean['hud'],TNCS_VERSION if TNCS else expected)
        if TNCS or 'isp13_match' in SYMS:
            self.assertEqual(clean['isp'],1)
            self.assertIn('mMeter',clean)
        self.assertEqual((clean['aeFrames'],clean['aeQ10']),(0,0))
        self.put(SYMS['preview_frames'],123)
        for delta in (-3072,0,1024):
            self.put(SYMS['preview_delta'],delta & 0xffffffff)
            info=self.status('/lut')
            self.assertEqual((info['aeFrames'],info['aeQ10']),(123,delta))
        self.assertNotIn('af',clean)
        self.assertNotIn('lastBands',clean)
        tick(1)
        self.assertEqual(self.status('/lut')['af'],[0])
        counts=[0]
        for spacing in (8,9):
            frame=src.copy();frame[::spacing]=0x80ff80ff
            self.u.mem_write(FRAME,frame.tobytes())
            tick(1)
            d=self.status('/lut')
            self.assertEqual(d['pre'],[1,100,600,100,451,513,1,712])
            self.assertEqual(d['shot'],[1,0,200,425,499,1,128,40])
            self.assertGreaterEqual(d['lines'],21)
            self.assertEqual(d['bands'],d['lines']-1)
            counts.append(d['bands'])
            self.assertEqual(d['af'],counts)
            self.assertEqual(d['lastBands'],[self.ms,d['bands'],1])
            self.assertEqual(self.u.mem_read(FRAME,N*2),frame.tobytes())
        for _ in range(15):tick(1)
        tick(4)
        self.assertEqual(self.status('/lut')['af'],counts+[counts[-1]]*7)
        self.put(SYMS['isp1_updates'],1)
        tick(4)
        last=[self.ms,counts[-1],0]
        self.assertEqual(self.status('/lut')['lastBands'],last)
        self.u.mem_write(FRAME,src.tobytes())
        self.put(SYMS['isp1_serial'],1)
        tick(1)
        self.assertEqual(self.status('/lut')['af'],[0])
        self.assertEqual(self.status('/lut')['lastBands'],last)
        self.put(SYMS['isp1_serial'],0)
        self.u.mem_protect(FRAME,0xa9000,uc.UC_PROT_NONE)
        self.put(SYMS['isp1_updates'],2)
        self.ms+=1600
        for state in (2,3):
            tick(state)
            info=self.status('/lut')
            self.assertNotIn('liveY',info)
            self.assertEqual(info['lastBands'],last)
        tick(4)
        for a,v in ((PAGE,0),(0xc1513908,1),(0xc1514764,1),(SYMS['isp1_queued'],1)):
            old=self.word(a);self.put(a,v)
            tick(1)
            self.assertEqual(self.status('/lut')['af'],[255])
            tick(4)
            self.assertNotIn('liveY',self.status('/lut'))
            self.put(a,old)
        for self.source,self.width in ((FRAME,352),(FRAME+4,720)):
            d=self.status('/lut')
            self.assertEqual(d['liveY'],256)
            self.assertNotIn('lines',d)
        self.call(SYMS['lut_input'],msg,0,0)
        self.assertNotIn('shot',self.status('/lut'))
        self.assertEqual(self.word(pair+4),256)

    def test_read_only_status(self):
        before = self.status()
        fast='sp_gap_ms' in SYMS
        self.assertEqual((before['v'],before['wait']), (5 if fast else 2,0))
        self.assertEqual((before['ready'],before['on'],before['level'],before['color']), (1,0,3,1))
        self.put(SYMS['sp_on'],1)
        self.screen()
        first=self.status()
        self.assertEqual((first['frames'],first['state'],first['marks']), (1,0,0))
        self.u.mem_write(FRAME,yuv.words(fixture()).tobytes()); self.screen()
        second=self.status()
        self.assertGreater(second['marks'],0)
        self.assertEqual(second['frames'],2)
        if fast:self.assertEqual(second['gap'],180)
        self.assertEqual(self.status(),second)
        self.props[13]=1;self.screen()
        self.assertEqual((self.status()['state'],self.status()['wait']),(2,0))
        self.props[11]=0;self.screen()
        self.assertEqual(self.status()['state'],1)
        self.put(0xC146184C,4)
        self.put(0xC159C90C,123456)
        self.put(0xC159C8E0,0xabcde012)
        self.put(0xC159C944,512)
        self.put(SYMS['ota_len'],833764)
        self.put(SYMS['ota_st'],2)
        status=self.status('/status')
        self.assertEqual((status['ota_chunk'],status['ota'],status['ota_st']),(1024,833764,2))
        self.assertEqual((status['usb_cur'],status['uvc_rtp'],status['uvc_st'],status['uvc_mps']),
                         (4,123456,0x12,512))
        self.assertLess(len(self.response),512)

    def test_other_aspects_and_grain(self):
        self.put(SYMS['sp_on'],1)
        # 3:2 and square on the 3.2+ UI, including cropped source.
        for x,y,w,h,offset,step,expected in [(80,54,640,426,0,1152,400), (160,0,480,480,120,1024,400)]:
            self.put(VIEW+0xA0,((26+x)<<16)|(w-1))
            self.put(VIEW+0xA4,((14+y)<<16)|(h+1))
            self.put(VIEW+0x84,offset*1024)
            self.put(VIEW+0xA8,0x10000000|step)
            self.u.mem_write(FRAME, (bytes(720)+bytes([255])*720)*480)
            mask=self.screen()==INK[0];yy,xx=np.where(mask)
            self.assertGreater(len(xx),200)
            self.assertLessEqual(abs(float(xx.mean())-expected),5)
        self.put(VIEW+0x84,0)
        noise=np.random.default_rng(510).normal(116,3,(480,720)).astype('uint8')
        self.u.mem_write(FRAME,yuv.words(Image.fromarray(noise).convert('RGB')).tobytes())
        self.assertLess(int((self.screen()==INK[0]).sum()),30)

    def test_adaptive_wait_and_cleanup(self):
        self.put(SYMS['sp_on'],1)
        def spend_time(uc, pc, size, user):
            self.ms += self.scan_cost
        self.u.hook_add(uc.UC_HOOK_CODE,spend_time,begin=SYMS['sp_edges'],end=SYMS['sp_edges'])
        cases=[(21,33),(32,33),(33,66),(47,66),(56,99),(84,165),(22,33)]
        if 'sp_gap_ms' in SYMS:
            cases=[(21,5),(26,5),(27,8),(32,8),(33,8),(36,8),(37,12),(47,12),(56,24),(61,52),(84,150),(22,5)]
        for n,(cost,expected) in enumerate(cases,1):
            self.scan_cost=cost
            self.screen(dt=33)
            self.assertEqual(self.val('sp_frames'),n)
            self.assertEqual(self.val('sp_cost'),cost)
            self.assertEqual(self.val('sp_wait_ms'),expected)
        self.put(SYMS['sp_on'],0)
        self.screen()
        self.assertEqual(self.val('sp_wait_ms'),0)

    def test_high_contrast_defocus(self):
        self.put(SYMS['sp_on'],1)
        y,x=np.mgrid[:480,:720]
        chart=Image.fromarray(((((x+y//5)//23+(y+x//8)//37)%2)*255).astype('uint8'))
        for level in (0,2):
            self.put(SYMS['sp_level'],level)
            counts=[]
            for radius in (0,1,1.5):
                pic=chart.filter(ImageFilter.GaussianBlur(radius)).convert('RGB')
                self.u.mem_write(FRAME,yuv.words(pic).tobytes())
                self.screen();counts.append(self.val('sp_marks'))
            self.assertGreater(counts[0],1000)
            self.assertLess(counts[1],counts[0]//20)
            self.assertEqual(counts[2],0)
            print('high contrast (sharp / blur 1 / blur 1.5)',level+1,counts)

    def test_exit_without_live_scaler(self):
        self.put(SYMS['sp_on'], 1)
        self.u.mem_write(FRAME, yuv.words(fixture()).tobytes())
        self.assertTrue((self.screen()==INK[0]).any())
        self.put(PAGE,0x1741000)
        self.u.mem_protect(VIEW,0x1000,uc.UC_PROT_NONE)
        self.u.mem_protect(FRAME,0xA9000,uc.UC_PROT_NONE)
        self.assertTrue((self.screen(fn=0x12A3EC)==20).all())
        self.assertEqual(self.word(MASK),9)

    def test_slow_pan_across_pair_boundaries(self):
        self.put(SYMS['sp_on'],1)
        self.put(SYMS['sp_level'],0)
        self.put(VIEW+0xA0,0x006A027F)
        self.put(VIEW+0xA8,0x10000480)
        for k in range(351,369):
            raw=np.zeros((480,720),dtype=np.uint8)
            raw[:,k:]=255
            self.u.mem_write(FRAME,yuv.words(Image.fromarray(raw).convert('RGB')).tobytes())
            yy,xx=np.where(self.screen()==INK[0])
            self.assertEqual(len(np.unique(yy)),118, k)
            self.assertLessEqual(float(np.max(abs(xx-(80+k*8/9)))),5,k)
        self.u.mem_write(FRAME,bytes(N*2))
        self.assertTrue((self.screen()==20).all())

    def test_full_screen_corners(self):
        self.put(SYMS['sp_on'],1)
        self.put(VIEW+0xA0,(26<<16)|719);self.put(VIEW+0xA8,1024)
        raw=np.zeros((480,720),dtype=np.uint8);raw[:,16:704]=255
        self.u.mem_write(FRAME,yuv.words(Image.fromarray(raw).convert('RGB')).tobytes())
        mask=self.screen()==INK[0]
        for band in (mask[:20],mask[224:256],mask[-20:]):
            self.assertTrue(band[:,:32].any() and band[:,-32:].any())
        self.put(SYMS['sp_on'],0);self.assertTrue((self.screen()==20).all())

    def test_edge_response_and_cleanup(self):
        im = fixture(); raw = yuv.words(im).tobytes()
        self.u.mem_write(FRAME,raw)
        self.u.mem_protect(FRAME,0xA9000,uc.UC_PROT_READ)
        base = self.screen();self.assertTrue((base==20).all())
        self.put(SYMS['sp_on'],1)
        counts=[]
        for i,ink in enumerate(INK):
            self.put(SYMS['sp_level'],i);self.put(SYMS['sp_color'],i)
            overlay = self.screen()
            self.assertTrue(set(np.unique(overlay)) <= {20,249,ink})
            mask = overlay==ink
            l,r = mask[:,92:392].sum(), mask[:,408:708].sum()
            print('level',i+1,'sharp pixels',l,'soft pixels',r,'marks',self.val('sp_marks'))
            self.assertGreater(l,r*2)
            self.assertEqual(mask.sum(),self.val('sp_marks')*2)
            self.assertEqual(self.word(MASK),9)
            self.assertFalse(mask[:,:80].any()) # outside the simulated scaler
            counts.append(int(mask.sum()))
            if i==2 and SHOTS:
                path=Path(SHOTS);path.mkdir(parents=True,exist_ok=True)
                self.put(SYMS['sp_color'],0); overlay=self.screen()
                img = Image.new('RGB',(720,480),(18,18,18));img.paste(im.resize((640,480)),(80,0))
                rgb = np.array(img); rgb[overlay==INK[0]]=palette()[INK[0]]
                Image.fromarray(rgb).save(path/'overlay.png')
        self.assertTrue(all(a<b for a,b in zip(counts,counts[1:])))
        self.assertEqual(self.u.mem_read(FRAME,2*N),raw)
        self.put(SYMS['sp_on'],0);self.assertTrue(np.array_equal(base,self.screen()))
        self.assertEqual(self.val('sp_marks'),0)

    def test_guards_and_copy(self):
        self.put(SYMS['sp_on'],1)
        white=bytes([0xff,0x80,0xff,0x80]);black=bytes([0x00,0x80,0,0x80])
        raw=(black*180+white*180)*480
        self.u.mem_write(FRAME,raw)
        old=np.full((480,720),20,dtype=np.uint8)
        old[90:146,100:660]=0x18;old[200:242,92:660]=0xf9;old[250:279,300:508]=0x35
        self.u.mem_write(DEST,old.tobytes())
        filled=self.screen(); yy,xx=np.where(filled==INK[0]);self.assertGreater(len(xx),90)
        self.assertLessEqual(abs(float(np.mean(xx))-400),5)
        self.assertTrue((filled[250:279,300:508]==0x35).all())
        self.assertNotEqual(self.word(0x416D61C4+16),0)
        # Actual 3.2+ dispatch and transfer, no simulated register writes to camera.
        self.call(0x15DB234,8)
        self.assertTrue(any(src==0xCD1600 and size>=720*320//4 for _,src,size in self.copies),self.copies)
        self.assertTrue(np.array_equal(filled,self.screen(dt=15)))
        for field, bad in [(0xC14C76D2,0),(0xC1513614,0),(0xC14C8DCC,1), (0xC1513908,1),
                           (0xC1424B10,1),(0xC1401123,1),(0xC15147B8,1),
                           (0xC15147B4,1),(0xC1514787,1),(0xC15147C0,2),
                           (PAGE,0x1741000),(VIEW+0xA8,0),(VIEW+0x80,720)]:
            saved=self.word(field);self.put(field,bad)
            self.assertTrue(np.array_equal(old,self.screen()),hex(field))
            self.put(field,saved);self.assertTrue(np.array_equal(filled,self.screen()))
        for prop,bad in [(11,0),(13,1)]:
            self.props[prop]=bad;self.assertTrue(np.array_equal(old,self.screen()));self.props[prop]=1-bad
            self.assertTrue(np.array_equal(filled,self.screen()))
        self.source=0x44000000;self.assertTrue(np.array_equal(old,self.screen()))
        self.source=FRAME;self.width=800;self.assertTrue(np.array_equal(old,self.screen()))
        self.width=720;self.u.mem_write(FRAME,bytes([73,30,73,220])*360*480)
        self.assertTrue(np.array_equal(old,self.screen()))

    def test_peak_persists_across_redraws_and_magnifier(self):
        self.put(SYMS['sp_on'],1)
        self.u.mem_write(FRAME,yuv.words(fixture()).tobytes())
        normal=self.screen(fn=REPEAT,dt=180)
        self.assertGreater(int((normal==INK[0]).sum()),100)
        # Mode dial / full redraws and partial refresh functions must repaint
        # the same overlay immediately, not wait for a playback round-trip.
        for fn in (0x12C8D8,0x12A3EC,0x12CB4C,0x12EA9C,0x12B500,0x12AAB8):
            got=self.screen(fn=fn,dt=1)
            self.assertGreater(int((got==INK[0]).sum()),100,hex(fn))
            self.assertTrue(np.array_equal(got,normal),hex(fn))
        # O-key manual-focus magnifier flag must no longer suppress it.
        self.put(0xC1514764,1)
        mag=self.screen(fn=0x12AAB8,dt=180)
        self.assertGreater(int((mag==INK[0]).sum()),100)
        self.put(0xC1514764,0)

    def test_zoom_pan_and_reused_frame(self):
        if 'sp_gap_ms' not in SYMS:self.skipTest('fast only')
        self.put(SYMS['sp_on'],1)
        for mag in range(1,6):
            self.put(0xC1514764,mag)
            dx,dy=1152//(2*mag),1024//(2*mag)
            self.put(VIEW+0xA8,dx);self.put(VIEW+0xAC,dy)
            self.put(VIEW+0x88,240*1024-240*dy)
            for center in (400,320):
                self.put(VIEW+0x84,360*1024-(center-80)*dx)
                self.u.mem_write(FRAME,(bytes(720)+bytes([255])*720)*480)
                yy,xx=np.where(self.screen(dt=20)==INK[0])
                self.assertGreater(len(xx),150)
                self.assertLess(abs(xx.mean()-center),5)
                self.assertEqual(self.status()['mag'],mag)
                self.u.mem_write(FRAME,bytes(2*N))
                self.assertTrue((self.screen(dt=20)==20).all())
        self.put(VIEW+0xA8,95);self.screen()
        self.assertEqual(self.val('sp_state'),6)

    def test_peak_without_live_confirmation(self):
        self.put(0xc09c306c,0)
        self.put(SYMS['sp_on'],1)
        self.u.mem_write(FRAME,yuv.words(fixture()).tobytes())
        self.screen(fn=0x12C8D8);self.assertEqual(self.val('sp_frames'),0)
        self.screen();self.assertGreater(self.val('sp_marks'),0)
        self.put(0xC09B7EE8,0);self.screen();self.assertEqual(self.val('sp_wait_ms'),0)
        self.put(0xC09B7EE8,1);self.screen(fn=0x12A3EC);self.assertEqual(self.val('sp_frames'),1)
        self.screen();self.assertEqual(self.val('sp_frames'),2)
        self.put(0x416d6c2c,0);self.screen()
        self.assertEqual(self.val('sp_frames'),2);self.assertEqual(self.val('sp_marks'),0)

    def test_peak_after_review(self):
        self.put(SYMS['sp_on'],1);self.put(0xc09c306c,1)
        self.u.mem_write(FRAME,yuv.words(fixture()).tobytes())
        original=self.screen()
        for fn in (0x12a3ec,0x12cb4c,0x12c8d8,REPEAT):
            self.put(0xc1513908,1);self.put(0x416d6c2c,0);self.screen()
            self.assertEqual(self.val('sp_wait_ms'),0)
            self.put(PAGE,0x1741000);self.put(0xc1513908,0);self.screen(fn=fn)
            self.assertEqual(self.val('sp_marks'),0)
            self.put(PAGE,PHOTO);self.assertTrue(np.array_equal(self.screen(fn=fn),original))
            self.assertGreater(self.val('sp_marks'),100);self.assertEqual(self.val('sp_on'),1)

    def test_sparse_map_ownership(self):
        if 'sp_gap_ms' not in SYMS:self.skipTest('SP3 only')
        self.put(SYMS['sp_on'],1)
        self.u.mem_write(FRAME,yuv.words(fixture()).tobytes())
        before=self.u.mem_read(0x4164D190,0x2d70)
        fg=self.screen(); yy,xx=np.where(fg[:,::4]==INK[0]);self.assertGreater(len(xx),50)
        i=int(yy[0])*720+int(xx[0])*4
        self.put(DEST+i,0xdbdbdbdb)
        # A different element with the exact same marker bytes is not ours.
        self.put(DEST+60*720+84,0x14f9eded)
        self.put(SYMS['sp_on'],0)
        clear=self.screen()
        self.assertEqual(self.word(DEST+i),0xdbdbdbdb)
        self.assertEqual(self.word(DEST+60*720+84),0x14f9eded)
        self.assertEqual(int((clear==INK[0]).sum()),2)
        self.assertEqual(self.u.mem_read(0x4164c660,2880),bytes(2880))
        self.assertEqual(self.u.mem_read(0x4164D190,0x2d70),before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
