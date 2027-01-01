"""Build V57/V59 (TNCS f3), or historical f3/ISP v1/v1.3 variants. SD module only."""
import argparse, hashlib, json, os, re, struct, sys
from collections import Counter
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

MENU_DATA=0x164d780  # TNCS 59 moved ZIP I/O to SHARE_BLOCK.
FX_OLD_DRAW=0x15f41b8
FX_DRAW_END=0x15f4310
ALBUM_FONT,ALBUM_END=0x1604e20,0x16060d0
def build_settings_font(image):
    """Rasterize the extra rows with v149's ND1 style, scale and ink ramp."""
    import m1codec, nd1res
    nd=bytes(m1codec.Firmware(image.read_bytes()).rec('ND1').body)
    slots=nd1res.fonts(nd,'CHS')[2]
    start=0x160f2a6-b.PLUS_LOW
    ramp=(Path(b.ORIG_DIR)/'M1PLUS.BIN').read_bytes()[start:start+182]
    font=os.getenv('M1_FONT','C:/Windows/Fonts/msyhl.ttc')
    rows=('扩展功能','软件峰值','实时预览','半按对焦灯常亮',
          '保存系统设置','恢复设置备份','解除视频录制时长限制','升级固件','视频码率','回放保持竖屏',
          '关闭外源视频回放限制','自定义快门声')
    # Store each 24x24 native glyph once, before the menu's 5:4 scaling.
    alphabet=sorted(set(''.join(rows)))
    glyphs=[]
    for ch in alphabet:
        if ch in slots:
            g=nd1res.glyph(nd,'CHS',slots[ch]);h,w,px=g.h,g.w,g.px
        else:
            h,w,px=nd1res.draw_glyph(nd,'CHS',2,ch,font)
        if (w,h)!=(24,24):raise ValueError(f'Unexpected menu glyph {ch}: {w}x{h}')
        ink=[ramp[v-38] if 38<=v<=219 else 0 for v in px]
        bits=[(v>=42)+(v>=110)+(v>=174) for v in ink]
        glyphs.append(bytes(sum(bits[i+j]<<(2*j) for j in range(4)) for i in range(0,len(bits),4)))
    # LSB first: zero, two 16-entry dictionaries, or an 8-bit literal.
    # Each glyph starts at a byte boundary. Check every 2bpp group against
    # the original raster before the table is installed in the module.
    common=bytes(v for v,_ in Counter(v for g in glyphs for v in g if v).most_common(32))
    data=bytearray()
    offsets=[]
    for packed in glyphs:
        offsets.append(len(data))
        stream=shift=0
        for v in packed:
            i=common.find(bytes([v]))
            if not v: code,n=0,1
            elif i<0: code,n=7+(v<<3),11
            elif i<16: code,n=1+(i<<2),6
            else: code,n=3+((i-16)<<3),7
            stream|=code<<shift
            shift+=n
        data.extend(stream.to_bytes((shift+7)//8,'little'))
        for v in packed:
            if not stream&1: decoded,n=0,1
            elif not stream&2: decoded,n=common[stream>>2&15],6
            elif not stream&4: decoded,n=common[16+(stream>>3&15)],7
            else: decoded,n=stream>>3&255,11
            assert v==decoded
            stream>>=n
    data.extend(bytes(2))  # 11-bit lookahead for the final group
    index=common+struct.pack('<%dH'%len(offsets),*offsets)
    codes=b''.join(struct.pack('12s',bytes(alphabet.index(ch)+1 for ch in text)) for text in rows)
    if max(map(len,rows))>=12:raise ValueError('Menu label needs a terminator')
    split=max(off for off in offsets if off+2<=ALBUM_END-ALBUM_FONT)
    (Path(b.OUT)/'settings_font.h').write_text(
        f'#define SETTINGS_SPLIT {split}u\n'
        'static const u8 settings_extra[]={'+','.join(map(str,data[split:]))+'};\n'+
        '#define settings_codes ((const u8 (*)[12])%#xu)\n'
        '#define settings_common ((const u8 *)%#xu)\n'
        '#define settings_offsets ((const u16 *)%#xu)\n'
        '#define settings_pixels ((const u8 *)%#xu)\n' %
        (MENU_DATA,FX_OLD_DRAW,FX_OLD_DRAW+len(common),ALBUM_FONT),encoding='ascii')
    print('Settings labels:',len(data),'bytes')
    return codes,index,bytes(data[:split])+bytes(2)

def build_hud_icons(page):
    """Pack the photo HUD at native resolution, sharing identical scanlines."""
    from PIL import Image, ImageDraw
    rows={0:0}
    icons=[]
    def pack(image,off=False):
        if off:
            pen=ImageDraw.Draw(image)
            pen.line((2,2,28,28),fill=0,width=6)
            pen.line((2,2,28,28),fill=1,width=3)
        # The renderer starts with an empty row, then looks ahead one row.
        left,top,right,bottom=image.getbbox()
        if min(left,top)<1 or max(right,bottom)>30:raise ValueError('HUD icon border')
        ids=[]
        for y in range(1,30):
            mask=sum(1<<x for x in range(1,30) if image.getpixel((x,y)))
            ids.append(rows.setdefault(mask,len(rows)))
        icons.append(bytes(ids+[0,0]))

    # Property 14: auto, forced, off, slow sync. Keep the suffix clear of the bolt.
    for mode in range(4):
        image=Image.new('1',(31,31));pen=ImageDraw.Draw(image)
        x=1 if mode in (0,3) else 5
        pen.polygon([(x+13,1),(x+20,1),(x+10,13),(x+20,13),
                     (x+5,29),(x+10,17),(x,17)],fill=1)
        if mode==0:
            pen.line((19,28,23,18,24,18,28,28),fill=1,width=2)
            pen.rectangle((21,24,26,25),fill=1)
        if mode==3:
            pen.line((28,18,21,18,20,19,20,22,21,23,27,23,28,24,28,27,27,28,20,28),fill=1,width=2)
        pack(image,mode==2)
    for on in (False,True):
        image=Image.new('1',(31,31));pen=ImageDraw.Draw(image)
        pen.ellipse((5,1,25,21),outline=1,width=2)
        pen.rectangle((9,18,21,22),fill=0)
        for x in (10,19):pen.rectangle((x,18,x+1,22),fill=1)
        pen.rectangle((10,24,20,25),fill=1);pen.rectangle((12,28,18,29),fill=1)
        pen.line((11,12,15,16,19,12),fill=1,width=2)
        pen.rectangle((14,16,16,21),fill=1)
        pack(image,not on)
    # Property 16: spot, multi, centre-weighted. All share the same open frame.
    for mode in range(3):
        image=Image.new('1',(31,31));pen=ImageDraw.Draw(image)
        pen.rounded_rectangle((1,4,29,26),radius=4,outline=1,width=2)
        pen.rectangle((14,25,16,26),fill=0)
        if mode!=0:
            pen.ellipse((7,7,23,23),outline=1,width=2)
            pen.rectangle((14,7,16,23),fill=0)
        if mode!=2:pen.ellipse((12,12,18,18),fill=1)
        pack(image)
    # Drawer handles are flat (no halo). Rasterize their original shapes
    # here, not on every live-view refresh.
    palette=Image.new('1',(31,31));wrench=palette.copy()
    for y in range(-13,14):
        for x in range(-13,14):
            if x*x+y*y<=176 and (x+8)**2+(y-9)**2>28:
                palette.putpixel((x+15,y+15),1)
            ring=(x+8)**2+(y-8)**2
            jaw=(x-6)**2+(y+6)**2
            shaft=abs(x+y)<=4 and -16<=x-y<=12
            if (shaft or ring<=25 or jaw<=52) and ring>4 and not (x-y>=11 and abs(x+y)<=5):
                wrench.putpixel((x+15,y+15),1)
    pen=ImageDraw.Draw(palette)
    for x,y in ((6,11),(13,6),(20,11)):pen.rectangle((x,y,x+3,y+3),fill=0)
    for i in range(18):pen.rectangle((8+i,25-i,10+i,27-i),fill=0)
    pack(palette);pack(wrench)
    if len(rows)>256:raise ValueError('Too many HUD icon rows')
    if page.version==59:
        page.hud_icons=MENU_DATA+len(page.menu_data)
        table='#define hud_icons ((const u8 (*)[31])%#xu)\n'%page.hud_icons
        page.menu_data+=b''.join(icons)
    else:
        table='static const u8 hud_icons[][31]={%s};\n'%(',\n'.join('{'+','.join(map(str,i))+'}' for i in icons))
    (Path(b.OUT)/'hud_icons.h').write_text(
        'enum { ICON_FLASH=0, ICON_LAMP=4, ICON_METER=6, ICON_TAB=9 };\n'
        'static const u32 hud_rows[]={%s};\n'%','.join(map(hex,rows))+table,encoding='ascii')

def build_hud_font(version):
    # Generate the header and the in-module prefix together, outside the source tree.
    import gen_zh_font as font
    source=(Path(b.ROOT)/'src/mta/lut_page.c').read_text(encoding='utf8')
    if version == 59:
        for name in ('ext32plus.c','ratio_menu.inc','share_menu.inc','settings_menu.inc','sound_menu.inc','fx_sliders.inc'):
            source += (Path(b.ROOT)/'src/mta'/name).read_text(encoding='utf8')
        # The old basic-settings pane is excluded; its labels come from ND1.
        source=re.sub(r'#if defined\(LUT_PAGE\) && LUT_TNCS != 59\b.*?#endif','',source,flags=re.S)
        source=''.join(re.findall(r'"(?:[^"\\\n]|\\.)*"',source))
    # V59 ABI includes every source that renders Chinese HUD text. Do not
    # also ship the obsolete upstream menu's unused characters.
    base={cp for cp in font.CODEPOINTS if version!=59 or cp<128}
    font.CODEPOINTS=sorted(base | {ord(c) for c in source+('' if version==59 else '实时预览') if '\u4e00'<=c<='\u9fff'})
    if font.CODEPOINTS[:59]!=list(range(32,91)):raise ValueError('HUD ASCII lookup order')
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
    def __init__(self,fit,fast=False,stall_trial=False,isp_image=None,stock_on_isp=None,sync=False,lensless=False,tncs_image=None,ev_dial_only=False):
        self.ev_dial_only=ev_dial_only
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
        self.ext_limit=0x164C660 if fast else 0x164D1B0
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
                self.menu_data,self.font_index,self.font_pixels=build_settings_font(tncs_image)
                self.entries+=('settings_dirs','settings_scroll','settings_hit','settings_transition','settings_press')
                self.entries+=('version_hit','version_tap')
                self.entries+=('fx_draw','fx_msg','fx_exposure','fx_strength')
                self.calls[0x15e1358]=(0xeb001458,'fx_exposure',0xeb)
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

    def install_effects(self,combined,o):
        def offset(va):return va-b.PLUS_LOW
        def words(va,*ops):struct.pack_into('<%dI'%len(ops),combined,offset(va),*ops)
        for lo,hi,digest in (
            (0x15e3b2c,0x15e6260,'d09b525de00c756ce46297556297ef508f1d3ed4f3bebdc8b15e307ca3c7a46d'),
            (FX_OLD_DRAW,FX_DRAW_END,'7d8d9a678cd3b7e9244bf408a68ffa2db26942b3e4ba6040b84c0da9da7876b9'),
            (0x160f684,0x160f720,'c7d27f38ad3b10760edbff7e78607f1993b5f0cb57ad427eb0623681d62fdbc8')):
            if hashlib.sha256(combined[offset(lo):offset(hi)]).hexdigest()!=digest:
                raise ValueError(f'Unexpected v149 effects block {lo:x}')
        if struct.unpack_from('<I',combined,offset(0x160b600))[0]!=0x15f7fe5:
            raise ValueError('Unexpected v149 tab message handler')
        words(0x160b600,o.sym['fx_msg'])
        self.thumb_call(combined,0x15f4016,0xf8cff000,o.sym['fx_draw'])
        # Reserve the last word before the next tab for its portrait button X.
        room=FX_DRAW_END-FX_OLD_DRAW-4
        if len(self.font_index)>room:raise ValueError('Menu font index overlaps tab literal')
        combined[offset(FX_OLD_DRAW):offset(FX_DRAW_END)]=self.font_index.ljust(room,b'\0')+struct.pack('<I',554)
        if combined[offset(0x15e67ea):offset(0x15e67ee)]!=bytes.fromhex('0f984007'):
            raise ValueError('Unexpected JPEG effect setup')
        # add r0,sp,#0x70; ldr r1,[sp,#0x3c]; blx fx_strength(s,how)
        words(0x15e67ea,0x990fa81c)
        self.thumb_call(combined,0x15e67ee,0x90240fc0,o.sym['fx_strength'])
        nop=0xe1a00000
        # Consume the actual amplitude/halo coefficient, retaining the old
        # expired-film offset, clipping, luminance curve and thumbnail code.
        words(0x15e3b70,0xe1a02001,0xe3570000,*([nop]*6))
        words(0x15e5f24,*([nop]*4))
        # v149 noise_make(work, bank, vertical passes, horizontal passes).
        # r4 = radius 0..6. Full-size bank: v=2+r, h=v>>2. Smaller image:
        # v=1+ceil(r/2), h=floor(r/2). Expired film subsamples the noise,
        # so use the full bank settings there. Horizontal gain has 4 entries.
        words(0x15e3c00,0xe2842002,0xe3a01001,0x13a07001,nop,0xe1a03122)
        words(0x15e3c30,0xe2842001,0xe1a020a2,0xe2822001,0xe1a030a4,0xe59d004c,
              0xe3570000,0x12842002,0x11a03122,0xe3a01001,*([nop]*5))
        # The old coarse preset added a second fine grain layer at v >= 5.
        # Skip that pass to avoid a jump back to finer grain halfway across.
        words(0x15e49a4,0xea000010)

    @staticmethod
    def install_panels(combined):
        """Expand v149 sheets 4000/4002 into the retired film strip's 80 pixels."""
        def replace(va,old,new,fmt='<H'):
            off=va-b.PLUS_LOW
            if struct.unpack_from(fmt,combined,off)[0]!=old:
                raise ValueError(f'Unexpected v149 panel layout at {va:x}')
            struct.pack_into(fmt,combined,off,new)

        # Sheet backdrop, separator, drag handles and native animation bounds.
        for va in (0x15f22f0,0x15f2324):replace(va,0xe3a01050,0xe3a01000,'<I')
        for va in (0x15f22f8,0x15f2318):replace(va,0xe3a03d0a,0xe3a03e2d,'<I')
        for va in (0x160d738,0x160d73c):replace(va,364,324)
        for i in (0,1,5,6,13,14,15):
            va=0x160feec+14*i
            replace(va,80,0)
            replace(va+4,640,720)
            if i in (5,6):replace(va+8,640,720)
        # Copy exactly one scanline per iteration of the outer loop. The
        # original 20 x 32 bytes at X=80 become 30 x 24 bytes at X=0.
        for va,old,new in (
            (0x15f47d4,0xe3a03014,0xe3a0301e),(0x15f47d8,0xe2822050,0xe1a00000),
            (0x15f47dc,0xe2800050,0xe1a00000),(0x15f47e0,0xe8b017f0,0xe8b003f0),
            (0x15f47e4,0xe8a217f0,0xe8a203f0),
            (0x15e7c08,0x40008d08,0x40008cb8),  # underline: row 50, X=24
            (0x15f4504,579,539),(0x15fadac,0xe3a000e0,0xe3a000b8),
            (0x15f726c,0xffffbff0,32),(0x15f7e00,0x004f0001,0)):
            replace(va,old,new,'<I')

        for va,old,new in (
            # Tab text, press feedback and four-step underline interpolation.
            (0x15e7c18,0x2468,0x2418),(0x15e7c30,0x2468,0x2418),
            (0x15e7b20,0x3868,0x3818),(0x15e7b8a,0x216b,0x211b),(0x15e7bb6,0x2967,0x2917),
            (0x15e7b3a,0x204f,0x2059),(0x15e7b44,0x30a0,0x30b4),
            (0x15e7c3e,0x2105,0x212d),(0x15e7c40,0x018a,0x00ca),(0x15e7c42,0x01c9,0x0109),
            # Centre the two 592px fixed-layout tabs; leave their widths alone.
            (0x15f4344,0x2068,0x2040),(0x15f435c,0x2196,0x216e),(0x15f436c,0x20e0,0x20b8),
            (0x15f4380,0x310e,0x391a),(0x15f439a,0x20dd,0x20b5),(0x15f43aa,0x2068,0x2040),
            (0x15f43c8,0x37c8,0x37a0),(0x15f441c,0x30c8,0x30a0),(0x15f446a,0x370d,0x3735),
            (0x15f446c,0x2068,0x2040),(0x15f447e,0x3674,0x364c),(0x15f44c6,0x3490,0x3468),
            (0x15f4050,0x2668,0x2640),(0x15f40a6,0x305c,0x3034),(0x15f40cc,0x30c9,0x30a1),
            (0x15f40f4,0x1cb8,0x4800|((FX_DRAW_END-4-0x15f40f8)//4)),
            (0x15f4112,0x2168,0x2140),(0x15f413e,0x20e0,0x20b8),
            (0x15f4166,0x20e0,0x20b8),(0x15f4188,0x2068,0x2040),
            # Quick grid: 4 x 180px with a 2px separator. For 0 <= x < 720,
            # (182*x+32)>>15 is exactly x//180, including every column edge.
            (0x15f1fa8,0x2005,0x202d),(0x15f1faa,0x01c0,0x0100),(0x15f1fc0,0x2050,0x2000),
            (0x15f1fb2,0x26ee,0x26b2),(0x15f1fda,0x36a0,0x36b4),(0x15f2056,0x25a0,0x25b4),
            (0x15f205c,0x3050,0x3000),(0x15f2068,0x229e,0x22b2),(0x15f2084,0x359f,0x3559),
            (0x15f7204,0x2f50,0x2f00),(0x15f7236,0x20cd,0x20b6),
            (0x15f1562,0x2450,0x2400),(0x15f1564,0x2505,0x252d),(0x15f1566,0x01ed,0x012d),
            (0x15f159a,0x239e,0x23b2),(0x15f15a8,0x21a0,0x21b4),(0x15f15ac,0x3150,0x3100),
            # Shared option grid. Scale 720/360/240 by 185/256 for 0B00/0B01
            # only, retaining the original settings widths 520/260/173 at X=176.
            (0x15ea996,0x2305,0x232d),(0x15ea99c,0x22d5,0x22f0),
            (0x15ea9a0,0x019a,0x00da),(0x15ea9a6,0x01da,0x011a),
            (0x15ea9f2,0x200d,0x20b9),(0x15ea9f4,0x0300,0x0200),
            (0x15eaa1c,0x2050,0x2000),(0x15f1778,0x2150,0x2100),(0x15ead7e,0x2050,0x2000),
            (0x15eaacc,0x206c,0x201c),(0x15f1f36,0x2005,0x202d),(0x15f1f38,0x01c7,0x0107),
            (0x15f1f42,0x2650,0x2600),(0x15f1f68,0x3650,0x3600),(0x15f1f6a,0x373c,0x3700),
            (0x15f226a,0x2050,0x2000),(0x15f22a0,0x2172,0x2122),(0x15f1f22,0x219c,0x214c)):
            replace(va,old,new)

        # v149 uses the same rectangles for hit testing and highlighting.
        # Drop the left-edge dismiss strip, keeping dismissal below the sheet.
        rect=struct.Struct('<6H')
        for tab,(va,count) in enumerate(((0x160f684,13),(0x160f720,10),(0x160f798,12))):
            off=va-b.PLUS_LOW
            orig=list(rect.iter_unpack(combined[off:off+count*rect.size]))
            if orig[:3]!=[(80,0,720,60,20,0),(0,0,80,480,16,0),(80,380,720,480,16,0)] or any(orig[-1]):
                raise ValueError(f'Unexpected v149 hit table {tab}')
            zones=[(0,0,720,60,20,0),(0,380,720,480,16,0)]
            if tab:
                zones.extend((x-40,y,r-40,bottom,action,flags) for x,y,r,bottom,action,flags in orig[3:-1])
            else:
                zones.extend((204+165*i,212,369+165*i,265,44+i,0) for i in range(3))
                zones.extend([(16,265,360,321,49,0),(360,265,704,321,50,0)])
            if len(zones)>=count:raise ValueError('Panel hit table lacks terminator')
            combined[off:off+count*rect.size]=b''.join(rect.pack(*z) for z in zones).ljust(count*rect.size,b'\0')

    def install_album(self,combined,o):
        # v149 has two independent display owners. Keep the normal MPF loader,
        # but never install the four pan/key/LCD/prefetch hooks. The original
        # page validation, lock and unlock still surround the dispatcher swap.
        def replace(va,expected,word):
            i=va-b.PLUS_LOW
            if struct.unpack_from('<I',combined,i)[0]!=expected:
                raise ValueError(f'Unexpected v149 album code at {va:x}')
            struct.pack_into('<I',combined,i,word)
        replace(0x1607d4c,0xe3e09007,0xea000012)  # b 0x1607d9c
        replace(0x1607da0,0xe3a01001,0xe3a01000)  # fast display inactive
        for ptr in (0x1607bbc,0x1607dd4):
            replace(ptr,0x1604664,o.sym['album_wheel'])
            replace(ptr+4,0x1607988,0x185130)
        # No periodic prefetch. Retire both callers of the decoder before
        # using its space for read-only ND1 glyphs, including any queued job.
        replace(0x1607a80,0xe92d4830,0xe12fff1e)  # bx lr
        replace(0x1604c2c,0xe92d4070,0xe12fff1e)
        replace(0x16060d0,0xe92d47f0,0xea000000 | (((0x649d4-ALBUM_END-8)>>2)&0xffffff))
        buf=memoryview(combined)[ALBUM_FONT-b.PLUS_LOW:ALBUM_END-b.PLUS_LOW]
        if hashlib.sha256(buf).hexdigest()!='da1ef27baa907aafb5679e67cee51d35c488914d5b14560c475dccd11e3512d2':
            raise ValueError('Unexpected v149 prefetch decoder')
        if len(self.font_pixels)>len(buf):raise ValueError('Settings font exceeds retired decoder')
        buf[:]=self.font_pixels.ljust(len(buf),b'\0')

    def install(self,combined,o,orig):
        if hashlib.sha256(orig).hexdigest()!='99a838893d2635713c2570c36df8e3847f59fbac1080806389069c1becc501da':raise ValueError('Require original v149')
        if self.version == 59:
            import play_geometry
            play_geometry.install(combined)
            self.install_effects(combined,o)
            self.install_panels(combined)
            self.install_album(combined,o)
            if struct.unpack_from('<I',combined,0x15f004c-b.PLUS_LOW)[0]!=0x15f0058:
                raise ValueError('Unexpected v149 playback file job')
            # All three long-press dialogs use the same v149 progress word.
            for action,header in ((0x44,0x31008d),(0x45,0x310075),(0x46,0x320073)):
                entry,=struct.unpack_from('<I',combined,0x160f088+(action-0x40)*4-b.PLUS_LOW)
                if struct.unpack_from('<I',combined,entry-b.PLUS_LOW)[0]!=header:
                    raise ValueError('Unexpected v149 confirmation menu entry')
                off=entry+0x18-b.PLUS_LOW
                if struct.unpack_from('<I',combined,off)[0]!=0x15ecdf9:
                    raise ValueError('Unexpected v149 confirmation handler')
                struct.pack_into('<I',combined,off,o.sym['card_msg'])
            self.thumb_call(combined,0x15efda0,0xfd1af000,o.sym['card_idle'])
            # Only extend the version page's hit and tap callbacks. Leave its
            # PLAY+Q handler and the entire native update page intact.
            info=0x160f18c-b.PLUS_LOW
            if struct.unpack_from('<8I',combined,info)!=(0x320040,0x15ec5f1,0x15ec5fd,0x15ec609,
                                                        0x15ec761,0x15ec781,0x15ec7c5,0):
                raise ValueError('Unexpected v149 firmware info callbacks')
            struct.pack_into('<II',combined,info+16,o.sym['version_hit'],o.sym['version_tap'])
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
            map=self.ext_limit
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
        if self.version==59:
            pos=MENU_DATA-b.PLUS_LOW
            end=pos+len(self.menu_data)
            if guides.base+len(guides.data)>MENU_DATA or end>gamma or any(combined[pos:end]):
                raise ValueError('Menu data overlaps guides or ISP')
            combined[pos:end]=self.menu_data
            o.sym['hud_icons']=self.hud_icons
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
            (7,['4K30P','-','-','-','-' if self.version==59 else '2K30P',
                'FHD60P','FHD30P','FHD24P','HD60P','HD30P','HD24P','VGA240']),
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
        print('Page 4003:', 'TNCS M9 A' if self.tncs else 'M9 B', '+ 26 optional slots; free bytes before reserved data:',hex(self.ext_limit-(o.base+len(o.data))))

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
    ap.add_argument('--ev-dial-only',action='store_true',help='select EV by tapping; adjust only with the dial')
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
    page=LutPage(fit,a.fast_peaking,a.stall_trial,a.isp_f3,a.stock_on_isp_f3,a.isp_sync,a.lensless_focus,a.tncs_f3,ev_dial_only=a.ev_dial_only)
    build_hud_icons(page)
    build_hud_font(page.version)
    b.main(lut=page)
    print('SHA-256',hashlib.sha256((root/'trial/M1PLUS.BIN').read_bytes()).hexdigest())

if __name__=='__main__':main()
