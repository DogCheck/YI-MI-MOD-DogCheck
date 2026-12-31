"""Build V57/V59 (TNCS f3), or historical f3/ISP v1/v1.3 variants. SD module only."""
import argparse, hashlib, json, os, struct, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import build_32plus_mta as b
os.environ['M1_FIRMWARE']=str(Path(b.ORIG_DIR)/'firmware.bin')
from pack_m1_lut import item, K, name_mask
import f2image, look_data

ISP_V1='ea24c1f97a845f4d9ab1653b86ba766cec9e4e0c541863928dcf1ebb957d0e6c'
ISP_V13='00e12a3c58a0fd3708497db86499a96dbffd51315eb3f39bc201015859d8a6e7'

def build_builtin_profiles():
    # Menu identity only. Both ISP banks use the camera's own monochrome data.
    mask=','.join(map(str,name_mask('高反差黑白',1)))
    (Path(b.OUT)/'lut_builtin.h').write_text(
        'static const struct profile builtin[]={\n'
        '{.mode=38,.key=0x5742314d,.label={%s}}\n};\n' % mask,encoding='ascii')

def build_settings_font(image):
    """Rasterize the four extra rows with v149's ND1 style, scale and ink ramp."""
    import m1codec, nd1res
    from PIL import Image
    nd=bytes(m1codec.Firmware(image.read_bytes()).rec('ND1').body)
    slots=nd1res.fonts(nd,'CHS')[2]
    start=0x160f2a6-b.PLUS_LOW
    ramp=(Path(b.ORIG_DIR)/'M1PLUS.BIN').read_bytes()[start:start+182]
    font=os.getenv('M1_FONT','C:/Windows/Fonts/msyhl.ttc')
    rows=('扩展功能','软件峰值','实时预览','半按对焦灯常亮')
    data=bytearray()
    offsets=[]
    for text in rows:
        offsets.append(len(data))
        # A 25-pixel cell includes the native one-pixel space. Resample the
        # complete string so the pitch keeps its fractional part at 5:4.
        src=Image.new('L',(25*len(text),24))
        for i,ch in enumerate(text):
            if ch in slots:
                g=nd1res.glyph(nd,'CHS',slots[ch]);h,w,px=g.h,g.w,g.px
            else:
                h,w,px=nd1res.draw_glyph(nd,'CHS',2,ch,font)
            if (w,h)!=(24,24):raise ValueError(f'Unexpected menu glyph {ch}: {w}x{h}')
            ink=bytes(ramp[v-38] if 38<=v<=219 else 0 for v in px)
            src.paste(Image.frombytes('L',(w,h),ink),(25*i,0))
        width=(len(text)*125+3)//4
        dst=src.resize((width,30),Image.Resampling.BILINEAR)
        # Four pixels per byte. Reserve the rare 0xCx patterns for blank
        # runs (1..15 groups), and 0xC0 for escaped literal 0xCx bytes.
        padded=Image.new('L',((width+3)&~3,30));padded.paste(dst)
        px=padded.point(lambda v:(v>=70)+(v>=120)+(v>=168)).tobytes()
        data.append(padded.width//4)
        run=0
        for i in range(0,len(px),4):
            v=px[i]|px[i+1]<<2|px[i+2]<<4|px[i+3]<<6
            if not v and run<15:
                run+=1;continue
            if run:data.append(0xc0+run);run=0
            if v:
                if v&0xf0==0xc0:data.append(0xc0)
                data.append(v)
            else:run=1
        if run:data.append(0xc0+run)
    (Path(b.OUT)/'settings_font.h').write_text(
        'static const unsigned short settings_offsets[]={%s};\n'
        'static const u8 settings_pixels[]={%s};\n' %
        (','.join(map(str,offsets)),','.join(map(str,data))),encoding='ascii')
    print('Settings labels:',len(data),'bytes')

def build_hud_font(version):
    # Generate the header and the in-module prefix together, outside the source tree.
    import gen_zh_font as font
    source=(Path(b.ROOT)/'src/mta/lut_page.c').read_text(encoding='utf8')
    if version == 59:
        for name in ('ext32plus.c','ratio_menu.inc','share_menu.inc'):
            source += (Path(b.ROOT)/'src/mta'/name).read_text(encoding='utf8')
    font.CODEPOINTS=sorted(set(font.CODEPOINTS) | {ord(c) for c in source+'实时预览' if '\u4e00'<=c<='\u9fff'})
    font.mono=True
    Path(b.OUT).mkdir(parents=True,exist_ok=True)
    font.OUT_H=str(Path(b.OUT)/'hud_zh_font.h')
    font.main()

class LutPage:
    symbols=dict(lm_done=0x015E0FFC,lm_next=0x015E0FC4,le_old=0x015DA4B4,le_use=0x015DA4CC,
                 std_record=0x015FB558,le_standard=0x003E686C,
                 lb_old=0x015DA574,lb_use=0x015DA58C,lg_old=0x015DA5C4,lg_use=0x015DA5DC,
                 l_done=0x015F7534,l_swipe_next=0x015F76B0,l_tap_next=0x015F77A4)
    # Patches within the removable v149 module, not in firmware.bin.
    calls={
        0x015da274:(0xeb0012d9,'lut_exposure',0xeb),
        0x015df274:(0xfa001f2e,'lut_closed',0xeb),
        0x015f00fc:(0xebffc35b,'lut_read_v',0xeb),
        0x015f0418:(0xeb000098,'playback_label_v',0xeb),
        0x015E85A8:(0x1B004A51,'hud_window',0x1B),
        0x015E87D8:(0xEB0049E4,'hud_zoom_window',0xEB),
        0x015E0FC0:(0xE3A00007,'lut_mode_v',0xEA),
        0x015DA65C:(0xEB001A6B,'lut_set',0xEB),
        0x015DA4B0:(0xE1A00008,'lut_eq_v',0xEA),
        0x015DA570:(0xE5920044,'lut_mat_v',0xEA),
        0x015DA5C0:(0xE5950044,'lut_gamma_v',0xEA),
        0x015F2A64:(0xFA000009,'lut_cell',0xEB),
        0x015F6248:(0x0B0054E2,'lut_cell',0x0B),
        0x015F765C:(0xFAFFF05F,'lut_gesture',0xEB),
        0x015F76AC:(0xE2860009,'lut_swipe_v',0xEA),
        0x015F77A0:(0xE2404001,'lut_tap_v',0xEA),
        0x015F8870:(0xEBFFFFE7,'lut_index',0xEB),
        0x015F9230:(0xE3550000,'hud_dirty_v',0xEB),
        0x015F9338:(0xE3500001,'hud_gate_v',0xEB),
        0x015F9388:(0xE59F70B8,'lut_hud',0xEB),
    }
    entries=tuple(sorted({x[1] for x in calls.values()}))
    def __init__(self,fit,fast=False,stall_trial=False,isp_image=None,stock_on_isp=None,sync=False,lensless=False,tncs_image=None):
        if sync and not isp_image:
            raise ValueError('--isp-sync requires --isp-f3')
        if sum(bool(x) for x in (isp_image, stock_on_isp, tncs_image))>1:
            raise ValueError('Choose one colour pipeline')
        self.tncs=bool(tncs_image)
        self.version=None
        image=isp_image or stock_on_isp
        digest=hashlib.sha256(image.read_bytes()).hexdigest() if image else None
        self.main_isp=digest==ISP_V13
        if lensless and not (self.main_isp or self.tncs):
            raise ValueError('--lensless-focus requires ISP v1.3 or TNCS')
        self.lensless=lensless
        if self.main_isp and (stock_on_isp or sync):
            raise ValueError('ISP v1.3 owns live gain and NR. Use --isp-f3 alone, without RAM overrides.')
        if image and digest not in (ISP_V1,ISP_V13):
            raise ValueError('Expected the full 3.2-f3 ISP v1 or v1.3 image (read-only input)')
        self.sync=sync
        self.fast=fast
        self.stall_trial=stall_trial
        self.isp=None
        self.restore=None
        # Share the space before the ZIP buffer with the read-only shutter labels.
        self.guides=b.cc.build([b.ROOT+'src/mta/'+f for f in ('photo_guides.c','shutter_labels.c')],
            0x164d400,dict(line=0x15fa75c,get_prop=0x15728c),keep=['photo_guides','shutter_names'],
            defines={'SHUTTER_12500':'1'} if stock_on_isp or sync or self.main_isp or self.tncs else {})
        if self.guides.base+len(self.guides.data)>0x164d780 or self.guides.bss[1]:
            raise ValueError('Guides or shutter labels overlap ZIP buffer')
        self.symbols={**self.symbols,'shutter_names':self.guides.sym['shutter_names']}
        if image or self.tncs:
            # Apply the same readiness check to the native film dial and the custom grid.
            self.calls={**self.calls,0x15f88a0:(0xeba8b8f9,'lut_refresh',0xeb)}
        if stock_on_isp:
            # Leave 512 bytes for ZIP streaming and both 4 KiB M9 tables intact.
            exports=['stock_isp_match','stock_isp_resume','shutter_codes','preview_code']
            self.restore=b.cc.build([b.ROOT+'src/mta/lut_f3.c'],0x164d980,
                dict(b.SYMS,try_dis_dsp=b.SYMS['dis_dsp']),defines={'LUT_STOCK_RESTORE':'1'},
                keep=exports,extra_flags=['-Xclang','-Oz'])
            self.symbols={**self.symbols,**{name:self.restore.sym[name] for name in exports}}
        if fit['source']!='徕卡M9.cube': raise ValueError('Wrong primary profile')
        if self.tncs:
            import tncs_adapter
            self.text,self.version=tncs_adapter.layout(tncs_image,b.OUT,K.NODES)
            self.d=bytearray(576)
            self.d[:89]=item('徕卡M9',fit['A'])[:89]
            struct.pack_into('<II',self.d,104,40,0x314c394d)
            self.d[132:572]=name_mask('徕卡M9',2)
            self.calls={k:v for k,v in self.calls.items() if k not in (0x15da570,0x15da5c0)}
            self.entries=tuple(sorted({v[1] for v in self.calls.values()}))
            if self.version == 59:
                build_builtin_profiles()
                build_settings_font(tncs_image)
                self.entries+=('settings_dirs','settings_scroll','settings_hit','settings_transition','settings_press')
                self.calls.update({0x15f0a48:(0xebffffd8,'settings_dirs',0xeb),
                                   0x15f0c60:(0xfa0001f5,'settings_press',0xeb),
                                   0x15fdc38:(0xebffcb5c,'settings_dirs',0xeb),
                                   0x15fdfa4:(0xebffca81,'settings_dirs',0xeb)})
                self.entries+=('zoom_window','album_wheel')
                self.calls.update({0x15daf94:(0xeb00356e,'zoom_window',0xeb),
                                   0x15f3ca4:(0xebffd22a,'zoom_window',0xeb)})
                self.entries+=('card_msg','card_idle','playback_stamp','playback_queue')
                self.entries+=('ratio_shot','ratio_dev','ratio_enc','ratio_date','settings_menu_draw')
                self.calls.update({0x15da718:(0xeb001ae7,'ratio_shot',0xeb),
                                   0x15da730:(0xeb001e78,'ratio_dev',0xeb),
                                   0x15da6fc:(0xeb001b41,'ratio_date',0xeb),
                                   0x15da704:(0xeb001f1b,'ratio_enc',0xeb)})
                self.calls.update({0x15f0284:(0xeb0000fd,'playback_stamp',0xeb),
                                   0x15f0034:(0xeba8db14,'playback_queue',0xeb)})
            self.symbols={k:v for k,v in self.symbols.items() if not k.startswith(('lb_', 'lg_', 'le_'))}
            self.symbols['le_old']=0x15da564
        else:
            self.d=item('徕卡M9',fit['B'],True)
        if not (isp_image or self.tncs):
            self.gamma=b''.join(struct.pack('<2048H',*look_data.gamma_table(f2image.image().read(a,4096),fit['B']['gamma_slopes'])) for a in (0xC09EF75C,0xC09F075C))
            return
        # The retired M9 gamma pages now contain code and zeroed work RAM.
        # Never leave a DMA pointer to code, even on a mismatched MAIN.
        self.d=self.d[:100]+bytes(4)+self.d[104:]
        bridge=['isp1_bound','isp1_prepare','isp1_eq','isp1_request','isp1_tick','isp1_ceq','isp1_roll','isp1_status','isp1_press','isp1_exposure_key']
        bridge.append('tncs_match' if self.tncs else 'isp13_match' if self.main_isp else 'isp1_live_nr')
        sources=['lut_tncs.c' if self.tncs else 'lut_isp_v1.c']
        if self.version!=59:
            bridge+=['photo_id','disk_key']
            sources.append('lut_history.c')
        defines={'LUT_TNCS':str(self.version)} if self.tncs else {'LUT_ISP_V1':'1'}
        if sync or self.main_isp or self.tncs:
            sources.append('shutter_tables.c')
            bridge+=['shutter_codes','preview_code']
        if self.main_isp:
            defines['LUT_ISP_MAIN']='1'
        if self.lensless:
            defines['LENSLESS_FOCUS']='1'
        if sync:
            defines['LUT_ISP_SYNC']='1'
            bridge+=['isp_sync']
        exports=bridge+['isp1_active','isp1_updates']
        links=dict(b.SYMS,ceq_end=0x3e68a8,le_old=self.symbols['le_old'],std_record=self.symbols['std_record'])
        if not self.tncs:
            links.update(tone_write=0x41e6e8,v1_nr=0x924034,stock_nr=0x3e5ad0)
        self.isp=b.cc.build([b.ROOT+'src/mta/'+f for f in sources],0x164d980 if sync or self.main_isp or self.tncs else 0x164db80,
            links,ram=0x4164f800,ram_size=0x700,defines=defines,keep=bridge,extra_flags=['-I',b.OUT,'-Xclang','-Oz'])
        if self.isp.base+len(self.isp.data)>0x164f800 or self.isp.bss[0]!=0x4164f800:
            raise ValueError(f'ISP code ends at {self.isp.base+len(self.isp.data):#x}; expected RAM at 0x164f800')
        self.symbols={**self.symbols,**{k:self.isp.sym[k] for k in exports}}
        self.gamma=self.isp.data.ljust(0x164ff00-self.isp.base,b'\0')
        print('TNCS grade:' if self.tncs else 'ISP v1 bridge:',len(self.isp.data),'/',0x164f800-self.isp.base,'bytes; RAM:',self.isp.bss[1],'/ 1792 bytes')
    @staticmethod
    def thumb_call(combined,va,expected,dest):
        off=va-b.PLUS_LOW
        if struct.unpack_from('<I',combined,off)[0]!=expected:
            raise ValueError(f'Unexpected v149 Thumb call at {va:x}')
        disp=dest-((va+4)&~3)
        if disp&3 or not 0<=disp<0x400000:raise ValueError('Thumb to ARM range')
        struct.pack_into('<HH',combined,off,0xF000|((disp>>12)&2047),0xE800|((disp>>1)&2046))

    def install(self,combined,o,orig):
        if hashlib.sha256(orig).hexdigest()!='99a838893d2635713c2570c36df8e3847f59fbac1080806389069c1becc501da':raise ValueError('Require original v149')
        if self.version == 59:
            for ptr in (0x1607bbc,0x1607dd4):
                if struct.unpack_from('<I',combined,ptr-b.PLUS_LOW)[0]!=0x1604664:
                    raise ValueError('Unexpected v149 playback page handler')
                struct.pack_into('<I',combined,ptr-b.PLUS_LOW,o.sym['album_wheel'])
            if struct.unpack_from('<I',combined,0x15f004c-b.PLUS_LOW)[0]!=0x15f0058:
                raise ValueError('Unexpected v149 playback file job')
            # v149: storage (0x31) owns format and delete-all. Reset (0x32,
            # action 0x46) shares the code but must keep the original handler.
            for action,header in ((0x44,0x31008d),(0x45,0x310075)):
                entry,=struct.unpack_from('<I',combined,0x160f088+(action-0x40)*4-b.PLUS_LOW)
                if struct.unpack_from('<I',combined,entry-b.PLUS_LOW)[0]!=header:
                    raise ValueError('Unexpected v149 card menu entry')
                off=entry+0x18-b.PLUS_LOW
                if struct.unpack_from('<I',combined,off)[0]!=0x15ecdf9:
                    raise ValueError('Unexpected v149 card confirmation handler')
                struct.pack_into('<I',combined,off,o.sym['card_msg'])
            self.thumb_call(combined,0x15efda0,0xfd1af000,o.sym['card_idle'])
            if combined[0x160ed90-b.PLUS_LOW:0x160ed98-b.PLUS_LOW]!=bytes.fromhex('0325040135044200'):
                raise ValueError('Unexpected aspect menu')
            # Remove only the nested launcher. The four native detail entries
            # still need their 0x32 parent on return from the detail screen.
            last=0x160f66e-b.PLUS_LOW
            if combined[last:last+4]!=bytes.fromhex('41003200'):
                raise ValueError('Unexpected v149 settings tab')
            combined[last:last+4]=bytes(4)
            # Let v149 prepare, drag, commit or cancel the adjacent page. Only
            # replace its vertical tab +/- 1 calculation (r7=tab, fp=sub).
            site=0x15f0a90
            off=site-b.PLUS_LOW
            if struct.unpack_from('<4I',combined,off)!=(0xe3560001,0xe1a0b004,0x13e06000,0xe08a7006):
                raise ValueError('Unexpected v149 vertical scroll target')
            delta=o.sym['settings_scroll']-site-12
            if delta&3 or not 0<=delta<0x2000000:raise ValueError('Settings scroll branch range')
            struct.pack_into('<4I',combined,off,0xe1a00006,0xeb000000|(delta>>2),0xe1a07000,0xe1a0b001)
            self.thumb_call(combined,0x15edb92,0xeec2f010,o.sym['settings_transition'])
            for va,word in ((0x15f6836,0xf9d5f000),(0x15f6934,0xf956f000),(0x15f6956,0xf945f000)):
                self.thumb_call(combined,va,word,o.sym['settings_hit'])
            draw=o.sym['settings_menu_draw']
            for va,word in ((0x15ed34e,0xfe83f7fc),(0x15ed2a8,0xfed6f7fc),(0x15f19c0,0xfb4af7f8)):
                self.thumb_call(combined,va,word,draw)
            for va,word in ((0x15f0f2c,0xfaffe449),(0x15e9f1c,0xfa00004d)):
                off=va-b.PLUS_LOW
                if struct.unpack_from('<I',combined,off)[0]!=word:
                    raise ValueError('Unexpected v149 settings transition')
                struct.pack_into('<I',combined,off,0xeb000000|((draw-va-8)//4&0xffffff))
        if self.stall_trial:
            # Exactly the two V33 monitor branches. Keep the progress counters and logs.
            for va,expected in ((0x160990a,0xe0b2),(0x1609a6e,0xd800)):
                off=va-b.PLUS_LOW
                if struct.unpack_from('<H',combined,off)[0]!=expected:raise ValueError(hex(va))
                struct.pack_into('<H',combined,off,0x46c0)
        start=0x164D1B0-b.PLUS_LOW;bank=0x164D3F0-b.PLUS_LOW;gamma=(self.isp.base if self.isp else 0x164DF00)-b.PLUS_LOW
        if self.fast:
            # 120 rows of 180 independent stamps, padded to six words.
            map=0x164C660
            map_size=120*24
            if o.base+len(o.data)>map or map+map_size>0x164D1B0:
                raise ValueError(f'No space for SP3 ownership map (extension ends at 0x{o.base+len(o.data):X})')
            if any(combined[map-b.PLUS_LOW:start]):raise ValueError('SP3 map must start empty')
            print('SP5 map',map_size,'B, remaining headroom:',map-o.base-len(o.data))
        if o.base+len(o.data)>0x164D1B0 or any(combined[start:b.ADRP_OFF]):raise ValueError('LUT region overlap; do not publish')
        assert start+len(self.d)==bank and gamma+len(self.gamma)==b.ADRP_OFF
        combined[start:bank]=self.d;combined[gamma:b.ADRP_OFF]=self.gamma
        if self.restore:
            pos=self.restore.base-b.PLUS_LOW
            end=pos+len(self.restore.data)
            if self.isp or self.restore.bss[1] or end>gamma or any(combined[pos:end]):
                raise ValueError('Startup guard overlaps M9 gamma or ZIP buffer')
            combined[pos:end]=self.restore.data
            o.sym['shutter_codes']=self.restore.sym['shutter_codes']
            print('ISP v1 startup guard:',end-pos,'/',gamma-pos,'bytes')
        if self.isp:
            if self.tncs:
                import tncs_adapter
                tncs_adapter.retire_legacy(combined,b.PLUS_LOW,self.text,o.base)
            if self.main_isp or self.sync or self.tncs:
                o.sym['shutter_codes']=self.isp.sym['shutter_codes']
            for name in ('layers','refresh','queued','completed','serial','changed_at','pair'):
                o.sym['isp1_'+name]=self.isp.sym[name]
            (Path(b.OUT)/('tncs_grade.lst' if self.tncs else 'isp1.lst')).write_text(b.cc.listing(self.isp),encoding='utf8')
        for va,(expected,name,op) in self.calls.items():
            off=va-b.PLUS_LOW
            if struct.unpack_from('<I',combined,off)[0]!=expected:raise ValueError(f'Unexpected v149 code: {va:x}')
            delta=o.sym[name]-va-8
            if (delta&3) or not 0<=delta<0x2000000: raise ValueError('ARM branch outside range')
            struct.pack_into('<I',combined,off,(op<<24)|(delta>>2))
        # Keep the native plane-2 transaction. The old grid location holds font data.
        guides=self.guides
        pos=guides.base-b.PLUS_LOW
        combined[pos:pos+len(guides.data)]=guides.data
        for i in range(8):
            mode,key=struct.unpack_from('<II',orig,0x160c3b4-b.PLUS_LOW+i*112+104)
            if (mode,key)!=(0x29+i,0x324b4f4c+(i<<24)):raise ValueError('Unexpected native look order')
        draw=0xeb000000|((guides.sym['photo_guides']-0x15f92d0)>>2)
        for va,old,new in [(0x15FB614,0xe2400054,0xe3a00000), # no legacy hit
                           (0x15FB618,0xe1a02140,0xe12fff1e),
                           (0x15F92BC,0x8a000002,0xe1a00000), # meter independent of grid
                           (0x15F92C8,0xeb00015c,draw),
                           (0x15F938C,0xe3a04000,0xe3150a01)]: # tst r5,#0x1000
            off=va-b.PLUS_LOW
            if struct.unpack_from('<I',combined,off)[0]!=old:raise ValueError(hex(va))
            struct.pack_into('<I',combined,off,new)
        # Skip v149's separate right-edge MF button mapping.
        off=0x15fb2a0-b.PLUS_LOW
        if struct.unpack_from('<H',combined,off)[0]!=0xd011:raise ValueError('MF hit map')
        struct.pack_into('<H',combined,off,0xe011)
        # Menu transition uses a second OSD transaction on plane 3. Retain
        # its conditional clear and balanced end, not the duplicate renderer.
        def retire(start,end):
            combined[start-b.PLUS_LOW:end-b.PLUS_LOW]=bytes(end-start)
        struct.pack_into('<I',combined,0x15fae18-b.PLUS_LOW,0xea00002b)
        retire(0x15fae1c,0x15faecc)
        # Widget 12's old address now holds font data. Relocate just its
        # snapshot gate, native histogram call and clear path, including literals.
        src,dst=0x15f9fe4,0x15fae1c
        code=bytearray(combined[src-b.PLUS_LOW:0x15fa054-b.PLUS_LOW])
        for pc,target in [(0x15fa014,0x15eb2c),(0x15fa024,0x5a000),(0x15fa040,0x15fa26c)]:
            insn=struct.unpack_from('<I',code,pc-src)[0]
            if (pc+8+4*insn)&0x3ffffff!=target:raise ValueError('Histogram branch changed')
            struct.pack_into('<I',code,pc-src,(insn&0xff000000)|(((target-pc-8+src-dst)>>2)&0xffffff))
        combined[dst-b.PLUS_LOW:dst-b.PLUS_LOW+len(code)]=code
        retire(0x15faee4,0x15faef4)
        retire(0x15f9390,0x15f93b8)
        # BLNE histogram; skip the remaining widgets and commit as before.
        struct.pack_into('<II',combined,0x15f9390-b.PLUS_LOW,0x1b000000|((dst-0x15f9398)>>2),0xea000007)
        # No film gesture, prefetch, shortcut or animation. Keep the native
        # menu transition at 15FABB0 and shared state readers at 15FA7BC.
        retire(0x15fa5a8,0x15fa6f0)
        off=0x15fa5b0-b.PLUS_LOW
        combined[off:off+220]=name_mask('LUT',1)
        retire(0x15fa828,0x15fabb0)
        retire(0x15fb54c,0x15fb5cc)
        for entry in (0x15fa5a8,0x15fa828,0x15fa890,0x15fa8d4,0x15fa90c,0x15faa10,0x15fab5c,0x15fb54c):
            struct.pack_into('<II',combined,entry-b.PLUS_LOW,0xe3a00000,0xe12fff1e)
        # The native fallback applies an index even when animation is off.
        struct.pack_into('<H',combined,0x15fb4d8-b.PLUS_LOW,0xe00c)
        retire(0x15fb4da,0x15fb4f4)
        labels=b''.join(struct.pack(f'{width}s',s.encode('ascii')) for width,items in (
            (12,['STANDARD','PORTRA 400','ULTRA 400','GOLD 200','FUJI CC','FUJI NC','VELVIA','RICOH +','RICOH -']),
            (7,'4K30P - - - 2K30P FHD60P FHD30P FHD24P HD60P HD30P HD24P VGA240'.split()),
            (5,'4:3 16:9 3:2 1:1'.split()),(4,'50M - 20M 16M - 8M 3M VGA'.split())) for s in items)
        off=0x15fa918-b.PLUS_LOW
        if len(labels)!=244 or any(combined[off:off+244]):raise ValueError('film region occupied')
        combined[off:off+244]=labels
        # The two HSL records at 15FAA18 and 15FAAB0 must stay writable.
        # Put Standard's CEQ after the retired hit-test stub, not in either buffer.
        standard=K.record(*K.to_units(K.Look())).ljust(112,b'\0')
        addr=self.symbols['std_record']
        pos=addr-b.PLUS_LOW
        if not 0x15fb554<=addr<=0x15fb5cc-len(standard) or any(combined[pos:pos+len(standard)]):
            raise ValueError('Standard CEQ record overlap')
        combined[pos:pos+len(standard)]=standard
        if any(combined[0x15faa18-b.PLUS_LOW:0x15fab20-b.PLUS_LOW]):
            raise ValueError('HSL scratch space occupied')
        retire(0x15fb61c,0x15fb680)
        retire(0x160f96c,0x160f9a8)
        retire(0x15f9840,0x15fa26c)
        font=(Path(b.OUT)/'hud_zh_font.bin').read_bytes()
        if not 2500<=len(font)<=0x15fa26c-0x15f9840:raise ValueError('font prefix size')
        off=0x15f9840-b.PLUS_LOW
        combined[off:off+len(font)]=font
        # v149 red accent, sampled from the supplied mode tile.
        off=0x160d48a-b.PLUS_LOW+8
        if combined[off:off+4]!=bytes((222,214,20,44)):raise ValueError('red CLUT entry')
        combined[off+1:off+4]=bytes((180,32,43))
        # Photo and panel render through the same cached snapshot. Give its
        # dirty test a logical ID, but leave the native film-roll getter alone.
        self.thumb_call(combined,0x015F970E,0xE882F7FF,o.sym['lut_index'])
        print('Page 4003:', 'TNCS M9 A' if self.tncs else 'M9 B', '+ 26 optional slots; free bytes before LUT:',hex(0x164D1B0-(o.base+len(o.data))))

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('cube',type=Path,nargs='?');ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--stall-trial',action='store_true',help='opt in to V33 stall behavior (manual recovery may be necessary)')
    ap.add_argument('--fit',type=Path,help='reuse an existing cube2look --front result from this source')
    colour=ap.add_mutually_exclusive_group()
    colour.add_argument('--tncs-f3',type=Path,help='V57/V59: full TNCS 3.2-f3 image (read-only input)')
    colour.add_argument('--isp-f3',type=Path,help='Full 3.2-f3 ISP v1 or v1.3 image; v1.3 selects V54 (no RAM colour restore)')
    ap.add_argument('--isp-sync',action='store_true',help='V53: use with --isp-f3 for live gain snapshots and V52 shutter limits')
    ap.add_argument('--lensless-focus',action='store_true',help='V55: allow AF-S/AF-C selection without a lens on the photo HUD')
    colour.add_argument('--stock-on-isp-f3',type=Path,help='V52: RAM colour restore, M meter, 1/12500 stills with or without flash (read-only full image)')
    ap.add_argument('--fast-peaking',action='store_true',help='use SP3; omit for the LUT-only SP2 reference build')
    a=ap.parse_args();root=a.out.resolve();cube=a.cube
    if cube:
        if cube.name!='徕卡M9.cube' or hashlib.sha256(cube.read_bytes()).hexdigest()!='74b47ede05919f9e73142a420915e7fce6bdc07b36d5df1baf51e2c8cb38c31a':raise ValueError('Unexpected M9 cube')
    elif not a.fit or hashlib.sha256(a.fit.read_bytes()).hexdigest()!='da6c1c1b9ff729640020c6522b2faa5962562e123b6dd5c6affd38d2ee4ee1e3':
        ap.error('Supply the original M9 CUBE or the verified V32 --fit file')
    if hashlib.sha256(Path(os.environ['M1_FIRMWARE']).read_bytes()).hexdigest()!='c3fbfc8875e734e68c2e18688a6dd17ddfe3687257bf85c9c72da93ac5a2d84a':raise ValueError('Expected 3.2-f3')
    if a.fit:
        fit=json.loads(a.fit.read_text(encoding='utf8'))
        dst=root/'fit'/'徕卡M9.json'
        if dst.resolve()!=a.fit.resolve():
            dst.parent.mkdir(parents=True,exist_ok=True)
            dst.write_bytes(a.fit.read_bytes())
    else:
        fit=dict(source=cube.name)
        fit['A' if a.tncs_f3 else 'B']=K.describe(*K.convert(K.lut.Cube.read(str(cube)),not a.tncs_f3))
        (root/'fit').mkdir(parents=True,exist_ok=True)
        (root/'fit'/f'{cube.stem}.json').write_text(json.dumps(fit,indent=2),encoding='utf8')
    b.OUT=str(root/'build')+'/';b.FINAL=str(root/'trial')+'/'
    Path(b.OUT).mkdir(parents=True,exist_ok=True)
    page=LutPage(fit,a.fast_peaking,a.stall_trial,a.isp_f3,a.stock_on_isp_f3,a.isp_sync,a.lensless_focus,a.tncs_f3)
    build_hud_font(page.version)
    b.main(lut=page)
    print('SHA-256',hashlib.sha256((root/'trial/M1PLUS.BIN').read_bytes()).hexdigest())

if __name__=='__main__':main()
