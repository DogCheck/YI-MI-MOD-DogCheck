"""Build the SP2 + M9 LUT page SD module in a new output directory. No camera I/O."""
import argparse, hashlib, json, os, struct, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import build_32plus_mta as b
os.environ['M1_FIRMWARE']=str(Path(b.ORIG_DIR)/'firmware.bin')
from pack_m1_lut import item, K, name_mask
import f2image, look_data

ISP_V1='ea24c1f97a845f4d9ab1653b86ba766cec9e4e0c541863928dcf1ebb957d0e6c'

def build_hud_font():
    # Generate the header and the in-module prefix together, outside the source tree.
    import gen_zh_font as font
    source=(Path(b.ROOT)/'src/mta/lut_page.c').read_text(encoding='utf8')
    font.CODEPOINTS=sorted(set(font.CODEPOINTS) | {ord(c) for c in source if '\u4e00'<=c<='\u9fff'})
    font.mono=True
    Path(b.OUT).mkdir(parents=True,exist_ok=True)
    font.OUT_H=str(Path(b.OUT)/'hud_zh_font.h')
    font.main()

class LutPage:
    symbols=dict(lm_done=0x015E0FFC,lm_next=0x015E0FC4,le_old=0x015DA4B4,le_use=0x015DA4CC,
                 std_record=0x0164D700,le_standard=0x003E686C,
                 lb_old=0x015DA574,lb_use=0x015DA58C,lg_old=0x015DA5C4,lg_use=0x015DA5DC,
                 l_done=0x015F7534,l_swipe_next=0x015F76B0,l_tap_next=0x015F77A4)
    # Patches within the removable v149 module, not in firmware.bin.
    calls={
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
    def __init__(self,fit,fast=False,stall_trial=False,isp_image=None):
        self.fast=fast
        self.stall_trial=stall_trial
        self.isp=None
        if fit['source']!='徕卡M9.cube': raise ValueError('Wrong primary profile')
        self.d=item('徕卡M9',fit['B'],True)
        if not isp_image:
            self.gamma=b''.join(struct.pack('<2048H',*look_data.gamma_table(f2image.image().read(a,4096),fit['B']['gamma_slopes'])) for a in (0xC09EF75C,0xC09F075C))
            return
        if hashlib.sha256(isp_image.read_bytes()).hexdigest()!=ISP_V1:
            raise ValueError('Expected the full 3.2-f3 ISP v1 image (read-only input)')
        # The retired M9 gamma pages now contain code and zeroed work RAM.
        # Never leave a DMA pointer to code, even on a mismatched MAIN.
        self.d=self.d[:100]+bytes(4)+self.d[104:]
        bridge=['isp1_bound','isp1_prepare','isp1_eq','isp1_request','isp1_tick','isp1_ceq','isp1_roll','isp1_status','isp1_press']
        exports=bridge+['isp1_active','isp1_updates']
        self.isp=b.cc.build([b.ROOT+'src/mta/lut_isp_v1.c'],0x164df00,
            dict(b.SYMS,ceq_end=0x3e68a8,tone_write=0x41e6e8,le_old=self.symbols['le_old'],std_record=self.symbols['std_record']),
            ram=0x4164f800,ram_size=0x700,defines={'LUT_ISP_V1':'1'},keep=bridge,extra_flags=['-Xclang','-Oz'])
        if self.isp.base+len(self.isp.data)>0x164f800 or self.isp.bss[0]!=0x4164f800:
            raise ValueError('ISP code overlaps work RAM')
        self.symbols={**self.symbols,**{k:self.isp.sym[k] for k in exports}}
        self.calls={**self.calls,0x15f88a0:(0xeba8b8f9,'lut_refresh',0xeb)}
        self.gamma=self.isp.data.ljust(8192,b'\0')
        print('ISP v1 bridge:',len(self.isp.data),'/ 6400 bytes; RAM:',self.isp.bss[1],'/ 1792 bytes')
    def install(self,combined,o,orig):
        if hashlib.sha256(orig).hexdigest()!='99a838893d2635713c2570c36df8e3847f59fbac1080806389069c1becc501da':raise ValueError('Require original v149')
        if self.stall_trial:
            # Exactly the two V33 monitor branches. Keep the progress counters and logs.
            for va,expected in ((0x160990a,0xe0b2),(0x1609a6e,0xd800)):
                off=va-b.PLUS_LOW
                if struct.unpack_from('<H',combined,off)[0]!=expected:raise ValueError(hex(va))
                struct.pack_into('<H',combined,off,0x46c0)
        start=0x164D1B0-b.PLUS_LOW;bank=0x164D3F0-b.PLUS_LOW;gamma=0x164DF00-b.PLUS_LOW
        if self.fast:
            # 120 rows of 180 independent stamps, padded to six words.
            map=0x164C640
            map_size=120*24
            if o.base+len(o.data)>map or map+map_size>0x164D1B0:
                raise ValueError(f'No space for SP3 ownership map (extension ends at 0x{o.base+len(o.data):X})')
            if any(combined[map-b.PLUS_LOW:start]):raise ValueError('SP3 map must start empty')
            print('SP5 map',map_size,'B, remaining headroom:',map-o.base-len(o.data))
        if o.base+len(o.data)>0x164D1B0 or any(combined[start:b.ADRP_OFF]):raise ValueError('LUT region overlap; do not publish')
        assert start+len(self.d)==bank and gamma+len(self.gamma)==b.ADRP_OFF
        combined[start:bank]=self.d;combined[gamma:b.ADRP_OFF]=self.gamma
        if self.isp:
            for name in ('layers','refresh','queued','completed','serial','changed_at','pair'):
                o.sym['isp1_'+name]=self.isp.sym[name]
            (Path(b.OUT)/'isp1.lst').write_text(b.cc.listing(self.isp),encoding='utf8')
        for va,(expected,name,op) in self.calls.items():
            off=va-b.PLUS_LOW
            if struct.unpack_from('<I',combined,off)[0]!=expected:raise ValueError(f'Unexpected v149 code: {va:x}')
            delta=o.sym[name]-va-8
            if (delta&3) or not 0<=delta<0x2000000: raise ValueError('ARM branch outside range')
            struct.pack_into('<I',combined,off,(op<<24)|(delta>>2))
        # Keep the native plane-2 transaction. The old grid location holds font data.
        guides=b.cc.build([b.ROOT+'src/mta/photo_guides.c'],0x164d400,
            dict(line=0x15fa75c,get_prop=0x15728c),keep=['photo_guides'])
        if guides.base+len(guides.data)>0x164d700 or guides.bss[1]:raise ValueError('Guide overlap')
        pos=guides.base-b.PLUS_LOW
        combined[pos:pos+len(guides.data)]=guides.data
        # Standard uses its actual colour nodes, not an identity LUT. Only the
        # CEQ reader consumes this record; v149 supplies the eight other looks.
        standard=K.record(*K.to_units(K.Look())).ljust(112,b'\0')
        pos=self.symbols['std_record']-b.PLUS_LOW
        if pos+len(standard)>0x164d780-b.PLUS_LOW or any(combined[pos:pos+len(standard)]):
            raise ValueError('Standard CEQ record overlap')
        combined[pos:pos+len(standard)]=standard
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
        va=0x015F970E;off=va-b.PLUS_LOW
        if struct.unpack_from('<I',combined,off)[0]!=0xE882F7FF:raise ValueError('Unexpected HUD snapshot')
        disp=o.sym['lut_index']-((va+4)&~3)
        if disp&3 or not 0<=disp<0x400000:raise ValueError('Thumb to ARM range')
        struct.pack_into('<HH',combined,off,0xF000|((disp>>12)&2047),0xE800|((disp>>1)&2046))
        print('Page 4003: M9 B + 26 optional slots; actual free bytes before LUT:',hex(0x164D1B0-(o.base+len(o.data))))

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('cube',type=Path,nargs='?');ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--stall-trial',action='store_true',help='opt in to V33 stall behavior (manual recovery may be necessary)')
    ap.add_argument('--fit',type=Path,help='reuse an existing cube2look --front result from this source')
    ap.add_argument('--isp-f3',type=Path,help='V40 for the full 3.2-f3 ISP v1 image; read only, not distributed')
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
        fit=dict(source=cube.name,B=K.describe(*K.convert(K.lut.Cube.read(str(cube)),True)))
        (root/'fit').mkdir(parents=True,exist_ok=True)
        (root/'fit'/f'{cube.stem}.json').write_text(json.dumps(fit,indent=2),encoding='utf8')
    b.OUT=str(root/'build')+'/';b.FINAL=str(root/'trial')+'/'
    build_hud_font()
    b.main(lut=LutPage(fit,a.fast_peaking,a.stall_trial,a.isp_f3))
    print('SHA-256',hashlib.sha256((root/'trial/M1PLUS.BIN').read_bytes()).hexdigest())

if __name__=='__main__':main()
