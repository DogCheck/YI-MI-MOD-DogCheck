"""Offline ISP v1 regression: packaged firmware, real v149 settings and SD records.

Run in the upstream tree with --image <full firmware.bin> --out <matched module directory>
--v37 <V37 directory> --bank <single non-neutral Windows converter M1LUT.BIN>.
The simulators model instructions and peripheral requests, not displayed pixels.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import struct
import sys

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

import test_isp_f3 as isp
import test_lut_isp as hw
from f3_camera_drill import virtual_module
import build_lut_page as build
import m1codec

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'sim'))
PHOTO, PAGE, MONITOR = 0xc09b8088, 0xc09bc0dc, 0xc1469728
SHUTTER, NR_SITE = 0xc15147c8, 0x3d6cbc
ENDED_ROLL = 0x52241200  # v149 keeps the size and photo count after roll_end()


def load(cam, sym, data):
    pos = 0

    def io(m, pc, size, user):
        nonlocal pos
        if pc == sym['file_read']:
            n = cam.reg(2)
            m.mem_write(cam.reg(1), data[pos:pos+n])
            cam.put(cam.reg(0)+12, n)
            pos += n
        elif pc == sym['dcache_drop']:
            start, end = cam.reg(0), cam.reg(1)
            allowed = {0x16a8400: len(data)}
            if 'isp1_bound' not in sym:
                # V37 and V46 also publish the two compact HSL records.
                allowed.update({0x15faa18: 112, 0x15faab0: 112})
            assert start in allowed and end-start+1 == allowed[start]
            m.mem_write(start, bytes(m.mem_read(0x40000000+start, end-start+1)))
        m.reg_write(UC_ARM_REG_R0, len(data) if pc == sym['file_size'] else 0)
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

    for name in ('dcache_drop', 'file_open', 'file_size', 'file_read', 'file_close',
                 'dev_log_begin', 'dev_log_u32', 'dev_log_end'):
        pc = sym[name]
        cam.m.hook_add(UC_HOOK_CODE, io, begin=pc, end=pc)
    cam.call(sym['lut_load_bank'])
    assert pos == len(data) and cam.u32(sym['loaded']) == (len(data)-16)//352


def select(cam, sym, value, edits=None):
    key = cam.setter(value)
    if edits is not None:
        slot = cam.call(sym['grade_slot'], r0=key)-1
        cam.m.mem_write(sym['grades']+slot*23, struct.pack('23b', *edits))
        if 'edited' in sym:
            cam.m.mem_write(sym['edited']+slot, bytes([any(edits)]))
        cam.put(sym['grade_rev'], cam.u32(sym['grade_rev'])+1)
    cam.call(0x41464, r0=0x69, r1=1)
    mode = cam.u32(hw.CURRENT)
    assert mode == (40 if value>=14 else hw.PRESETS[value-6] if value else 0)
    return mode


def check_curve(t):
    planes = isp.columns(t)
    assert all(0 < a < b <= 65535 for a, b in zip(planes[5], planes[5][1:]))
    assert max(planes[3]) < 4096 and max(planes[4]) < 8192
    y = t['ceq'][158:]
    if y[0]:
        assert y[0] == 1 and all(0 <= v <= 255 for v in y[17:])
        assert all(y[j+2] == y[j+1]+y[17+j]+y[18+j] for j in range(15))


def check_registers(read, channel, expected):
    for word in (0x30210020,0x30210024):
        assert read(word+0x30000*channel) & (1<<20), f'CEQ or clip disabled at {word:x}'
    for k, col in enumerate(isp.columns(expected)):
        for i, v in enumerate(col):
            addr = 0x30211d28+64*k+4*i if i<16 else 0x30211ec8+32*k+4*(i-16)
            got = read(addr+0x30000*channel)
            assert got == v, (channel, k, i, hex(addr), got, v)


def roll_history(cam, sym, clean):
    for word in (0, ENDED_ROLL, 0x52800001, 0x53240001, 0x52ff1840):
        cam.put(hw.ROLL,word)
        assert not cam.call(0x15e6a75)
        assert cam.call(sym['isp1_roll']) == (2 if word>>24==0x52 else 0)
        for v in (0,15):
            mode=select(cam,sym,v)
            for ch in (0,1):
                t=isp.capture(cam,ch,mode,{0x148:ch,0x10:2,0x13c:1})
                assert t['ceq']==clean[v]['ceq'], (hex(word),v,ch)
                writes={a:x for a,_,x in t['writes']}
                check_registers(writes.__getitem__,ch,clean[v])
    # A genuine roll still owns the colour choice, even if the previous
    # selection had the same enum as the roll and an additional HSL edit.
    cam.put(hw.ROLL,0)
    select(cam,sym,0,[5,10,4]+[0]*20)
    assert isp.columns(isp.capture(cam,0,0,{}))!=isp.columns(clean[0])
    for state in (1,2,3):
        cam.put(hw.ROLL,ENDED_ROLL|state)
        assert cam.call(0x15e6a75) and cam.call(sym['isp1_roll'])==1
        for ch in (0,1):
            assert isp.columns(isp.capture(cam,ch,0,{0x148:ch}))==isp.columns(clean[0])
        cam.setter(15)
        cam.call(0x41464,r0=0x69,r1=1)
        assert cam.u32(hw.CURRENT)!=40
    cam.put(hw.ROLL,0)
    select(cam,sym,0,[0]*23)
    print('[PASS] Ended rolls: all 144 live/still CEQ registers and tone match; active rolls retain priority')


def full_bank(segs,module,sym,identity):
    # All 26 slots use the same firmware enum. Give each one a different
    # valid chroma response so a stale snapshot cannot pass by matching mode.
    from pack_m1_lut import bank as pack
    entries=[]
    for i in range(26):
        rec=bytearray(identity)
        rec[1:72:3]=bytes([98+2*i])*24
        struct.pack_into('<I',rec,108,0x6c000001+i)
        entries.append(rec)
    cam=isp.instrument(hw,segs,module)
    load(cam,sym,pack(entries))

    def read(slot,edit=None):
        mode=select(cam,sym,14+slot,edit)
        t=isp.capture(cam,0,mode,{0x13c:1})
        check_curve(t)
        assert mode==40 and t['gamma']==0xc0926000
        return isp.columns(t)

    tables=[read(i) for i in range(1,27)]
    assert all(a[4][0]<b[4][0] for a,b in zip(tables,tables[1:]))
    edited=read(26,[6,10,2]+[0]*20)
    assert edited!=tables[-1]
    for i in (1,9,18,25,10,2,19):
        assert read(i)==tables[i-1]
    assert read(26)==edited
    print('[PASS] 26 distinct external LUTs on mode 40; page changes preserve isolated grades')


def ordered_switches(segs,module,sym,bank,clean):
    cam=isp.instrument(hw,segs,module)
    load(cam,sym,bank)
    for a,v in ((PAGE,PHOTO),(0xc14c76d2,1),(0xc14696e0,2),(0xc14697d8,200)):
        cam.put(a,v)
    expected={v:{a:w for a,_,w in row['writes']} for v,row in clean.items()}
    hue=[[a+4*i for i in range(16)]+[b+4*i for i in range(8)]
         for a,b in ((0x30211da8,0x30211f08),(0x30211e68,0x30211f68))]
    curve=list(range(0x30211f88,0x30211fd0,4))
    token=0
    def step(v,prev=None):
        nonlocal token
        token+=1
        select(cam,sym,v)
        cam.put(sym['isp1_serial'],token)
        cam.m.mem_write(hw.STACK-0x10000,bytes([(0,0xaa,0x55,0xff)[token%4]])*0x10000)
        cam.trace,cam.pages,cam.io,cam.gammas={},{},[],[]
        cam.call(sym['isp1_refresh'],r0=sym['isp1_serial'])
        cam.pages=None
        assert cam.u32(sym['isp1_updates'])==cam.u32(sym['isp1_completed'])==token
        assert all(not 0x30240000<=a<0x30270000 for a,_,_ in cam.io)
        check_registers(cam.u32,0,clean[v])
        if 'tncs_match' in sym:
            assert not cam.gammas and not {'mat','nr','gamma'}.intersection(cam.trace)
            assert not any(0x30210c90<=a<0x30210cc0 or a==0x30210eac for a,_,_ in cam.io)
        else:
            assert cam.u32(0x30210eac)==(cam.u32(0x30210cb0)&0x7ff)==expected[v][0x30210eac]
        assert not any(cam.m.mem_read(0x3021216c,72))
        assert all(cam.u32(a)==expected[v][a] for a in curve)
        if prev is None:return
        # Replay individual shadow stores, not just settled endpoints.
        shadow=expected[prev].copy()
        allowed=[tuple(expected[i][a] for a in curve) for i in (prev,v)]
        for a,n,w in cam.io:
            shadow[a]=w
            for plane in hue:
                if a in plane:
                    assert all(shadow[x]<shadow[y] for x,y in zip(plane,plane[1:])), (prev,v,hex(a))
            if a in curve and shadow[curve[0]]&1:
                assert tuple(shadow[k] for k in curve) in allowed, (prev,v,hex(a))
    for v in clean:
        for w in clean:
            if v!=w:
                step(v);step(w,v)
    print('[PASS] 110 ordered switches: every hue/tone store, disabled scratch, matrix policy and bank isolation')


def interrupted_switches(segs,module,sym,bank,clean):
    # A key event may arrive *inside* a native writer, not just before the
    # file worker wakes. Finish that writer, but do not start the next one.
    phases=(0x3d8a08,0x3d8110) if 'tncs_match' in sym else (0x3d8a08,0x3d748c,0x3d7714,0x3d8110)
    cam=isp.instrument(hw,segs,module)
    load(cam,sym,bank)
    for a,v in ((PAGE,PHOTO),(0xc14c76d2,1),(0xc14696e0,2),(0xc14697d8,200)):
        cam.put(a,v)
    calls=[]
    def interrupt(m,pc,size,user):
        calls.append(pc)
        if pc==where:
            cam.put(event,value)
    for pc in phases:
        cam.m.hook_add(UC_HOOK_CODE,interrupt,begin=pc,end=pc)
    def apply():
        calls.clear()
        cam.put(sym['isp1_queued'],1)
        cam.trace,cam.pages,cam.io,cam.gammas={},{},[],[]
        cam.call(sym['isp1_refresh'],r0=sym['isp1_serial'])
        cam.pages=None
        assert not cam.u32(sym['isp1_queued'])
        assert not any(0x30240000<=a<0x30270000 for a,_,_ in cam.io)
    serial=sym['isp1_serial']
    n=0
    for event in (SHUTTER,0xc1513908,serial):
        for index,where in enumerate(phases):
            n+=1
            v=14 if n%2 else 6
            token=n*2
            value=token+1 if event==serial else 1
            select(cam,sym,v)
            cam.put(serial,token)
            apply()
            assert calls==list(phases[:index+1]),(hex(where),hex(event),calls)
            assert cam.u32(sym['isp1_updates'])==n-1 and cam.u32(sym['isp1_completed'])<token
            if not index:assert not cam.io
            where=None
            if event==serial:
                # Replace an in-flight request with a different enum-40 layer.
                v=15 if v==14 else 0
                select(cam,sym,v)
            else:
                cam.put(event,4 if event==SHUTTER else 0)
            apply()
            assert cam.u32(sym['isp1_updates'])==n and cam.u32(sym['isp1_completed'])==cam.u32(serial)
            check_registers(cam.u32,0,clean[v])
            if 'tncs_match' in sym:
                assert not cam.gammas and not cam.u32(0xc1573f88)
            else:
                assert cam.u32(0xc1573f88)==clean[v]['gamma']>>2
    print(f'[PASS] {n} in-flight interruptions: shutter, busy card and superseded profile')


def light_paths(segs,module,sym,bank):
    cam=isp.instrument(hw,segs,module)
    load(cam,sym,bank)
    for v in (0, *range(6,16)):
        mode=select(cam,sym,v)
        for gain,ext,wb in ((100,10,(256,512)),(100,0,(512,256)),(400,0,(410,512)),(1600,0,(300,400))):
            state={0x10:2,0x70:gain,0x13c:1,0x178:ext}
            a,b=[isp.capture(cam,i,mode,{**state,0x148:i},wb) for i in (0,1)]
            assert all(a[k]==b[k] for k in ('gamma','mat','ceq','wb')), (v,gain,ext)
            # YCMAT luma weights, Y_GAMMA and the full CEQ tone curve.
            rows=[{p-i*0x30000:x for p,_,x in row['writes']} for i,row in enumerate((a,b))]
            for lo,hi in ((0xdd0,0xddc),(0xe4c,0xe94),(0x1f88,0x1fd0)):
                for off in range(lo,hi,4):
                    assert rows[0][0x30210000+off]==rows[1][0x30210000+off], (v,hex(off))
            assert b['threshold']==0 and 'threshold' not in a
            assert [r[0x30211170]&0xffff for r in rows]==[712,128]
    print('[PASS] 44 live/still pairs incl. extended ISO: identical gamma, luma weights, matrices and tone; C_SAT_C differs')


def nr_branch(sym):
    offset=sym['isp1_live_nr']-NR_SITE-8
    assert not offset%4 and 0<offset<0x2000000
    return 0x1b000000 | (offset>>2)


def live_restore(segs,module,sym,bank):
    # Legacy adapters change the low gain path in ext_begin. V54 must
    # instead agree with bare v1.3 at every gain, including 100 and 200.
    main_isp='isp13_match' in sym
    cam=isp.instrument(hw,segs,module)
    ref=isp.instrument(hw,segs,None if main_isp else module)
    assert cam.u32(NR_SITE)==0x1b1534dc
    load(cam,sym,bank)
    select(cam,sym,0)
    if not main_isp:
        factory=isp.instrument(hw,hw.firmware())
        cam.put(NR_SITE,nr_branch(sym))
        load(ref,sym,bank)
        select(ref,sym,0)
    for kind in (0,1,3):
        for ch in (0,1):
            for gain in (100,200,201,3200):
                state={0x10:2,0x70:gain,0x148:ch,0x13c:1}
                got,want=(isp.capture(m,kind,0,state) for m in (cam,ref))
                if not main_isp and kind==ch==0 and gain<=200:
                    assert want['nr'][0]==0
                    want['nr']=isp.capture(factory,kind,0,state)['nr']
                    assert want['nr'][0]==1 and len(got['writes'])==len(want['writes'])
                    for a,b in zip(got['writes'],want['writes']):
                        assert a==b or (a[:2]==b[:2]==(0x30210020,4) and a[2]^b[2]==0x40), (a,b)
                    assert got['writes']!=want['writes']
                    del got['writes'],want['writes']
                assert got==want,(kind,ch,gain,[k for k in got if got[k]!=want[k]])
    for v in (0,14,15):
        mode=select(cam,sym,v)
        # Camera.setup normally clears the stack, masking a stale curve on
        # a native full monitor restart. Reuse a dirty one deliberately.
        for fill in (0x55,0xaa,0xff):
            cam.m.mem_write(hw.STACK-0x10000,bytes([fill])*0x10000)
            cam.m.mem_write(hw.CTX,bytes(0x200))
            for off,value in ((0x10,2),(0x44,mode),(0x70,100),(0x13c,1)):
                cam.put(hw.CTX+off,value)
            cam.trace,cam.pages,cam.io,cam.gammas={},{},[],[]
            cam.call(0x3d7fa0,r0=0,r1=hw.CTX)
            cam.pages=None
            assert cam.call(sym['isp1_ceq'])&1
            assert not any(cam.m.mem_read(0x3021216c,72)),(v,fill)
    note='identical to standalone v1.3' if main_isp else 'only low-gain live bank 0 uses stock NR'
    print(f'[PASS] 24 NR paths: {note}; 9 dirty-stack monitor restarts clean')


def arm(image, old, module, sym, bank):
    segs = isp.decode(m1codec, image.read_bytes())
    new, ref = (isp.instrument(hw, segs, m) for m in (module, old))
    assert new.call(sym['isp1_bound']) == 1
    if 'isp13_match' in sym:
        assert not {'stock_isp_match','stock_isp_resume','isp_sync','isp1_live_nr','lut_live','lut_aux'}.intersection(sym)
        sites = [*isp.build.HOOKS, *isp.gain.HOOKS, *isp.gain.CEQ_HOOKS,
                 *isp.gain.RELEASE_HOOKS, 0x92477c, 0x924898]
        assert len(set(sites)) == 20 and new.call(sym['isp13_match']) == 1
        for addr in sites:
            original = new.u32(addr)
            new.put(addr, original ^ 1)
            assert new.call(sym['isp13_match']) == 0, hex(addr)
            new.put(addr, original)
        assert new.call(sym['isp13_match']) == 1
        print('[PASS] MAIN guard: 18 ISP branches and both CEQ endpoints checked individually, no restore or sync')
    # A warm module entry must not expose an old snapshot to the installer.
    new.m.mem_write(0x4164f800, b'\xaa'*0x700)
    adrp = bytes(new.m.mem_read(0x4164ff00, 32))
    new.call(sym['lut_bss_begin'])
    assert new.m.mem_read(0x4164f800,0x700)==bytes(0x700)
    assert new.m.mem_read(0x4164ff00,32)==adrp
    assert new.u32(hw.PRIMARY+100) == 0  # not a pointer into the executable pages
    assert new.u32(0x3e68a4) == 0xea14f606 and new.u32(0x3e6da0) == 0xea14f4d5
    # The real neutral reference is not 24 copies of (128,128,0).
    neutral = build.K.record(*build.K.to_units(build.K.Look()))
    assert new.m.mem_read(sym['std_record'], 89) == neutral
    assert neutral[33:36] == bytes((128,150,65))
    from pack_m1_lut import bank as pack
    identity = neutral.ljust(104, b'\0')+struct.pack('<II',40,0x6c000001)+bytes(240)
    assert len(bank)==368 and pack([bank[16:]]) == bank
    data = pack([bank[16:],identity])
    for cam, folder in ((new,module),(ref,old)):
        load(cam, json.loads(folder.with_name('symbols.json').read_text()), data)
    baseline = isp.capture(isp.instrument(hw, segs), 0, 0, {})
    for cam in (ref,new):
        select(cam, sym, 16)
    wrong = isp.capture(ref, 0, 40, {})
    exact = isp.capture(new, 0, 40, {})
    changed = sum(a!=b for c,d in zip(isp.columns(wrong),isp.columns(baseline)) for a,b in zip(c,d))
    assert changed and wrong['ceq'][158] == 1
    for k in ('mat','gamma','ceq','nr'):
        assert exact[k] == baseline[k], k
    print(f'[PASS] Identity vs new Standard: V37 differs in {changed} CEQ words + tone enable; adapter zero differences')
    clean = {}
    for v in (0,*range(6,16)):
        mode = select(new, sym, v)
        select(ref, sym, v)
        ptr = new.u32(sym['isp1_active'])
        assert ptr in (sym['isp1_layers'],sym['isp1_layers']+720)
        assert new.u32(new.u32(ptr)+108) == new.u32(hw.MARK)
        for kind in (0,1):
            for iso in (200,1600):
                state = {0x70:iso, 0x148:kind, 0x13c:1}
                t = isp.capture(new,kind,mode,state)
                other = isp.capture(ref,kind,mode,state)
                assert [t[k] for k in ('gamma','mat','nr')] == [other[k] for k in ('gamma','mat','nr')], v
                assert t['ceq'][:7] == other['ceq'][:7] and t['ceq'][158:] == other['ceq'][158:], v
                assert isp.columns(t)[:3] == isp.columns(baseline)[:3]
                assert (isp.columns(t)==isp.columns(baseline)) == (v==0)
                assert t['gamma'] == 0xc0926000 + (mode-39 if v and v!=15 else 0)*4096
                assert not t.get('green')
                check_curve(t)
                if iso==200:
                    if not kind:
                        clean[v]=t
                    else:
                        assert isp.columns(t)==isp.columns(clean[v]) and t['gamma']==clean[v]['gamma']
        # Change one channel and verify no change to other ISP blocks.
        red=[5,10,4]+[0]*20
        select(new, sym, v, red)
        for k in (0,1):
            t = isp.capture(new,k,mode,{0x148:k,0x13c:1})
            delta={i for a,b in zip(isp.columns(t),isp.columns(clean[v])) for i in range(24) if a[i]!=b[i]}
            assert 4 in delta and delta<=set(range(2,10)), (v,delta)
            assert t['gamma']==clean[v]['gamma'] and t['ceq'][158:]==clean[v]['ceq'][158:]
        select(new,sym,v,red[:-1]+[-20])
        zero = isp.capture(new,0,mode,{0x13c:1})
        want = clean[0 if v==15 else v]
        assert all(zero[k]==want[k] for k in ('gamma','mat','ceq','nr')), v
        select(new,sym,v,[0]*23)
        assert isp.capture(new,0,mode,{0x13c:1}) == clean[v]
    print('[PASS] 11 styles: live + still, ISO 200/1600, hue, saturation, lightness, zero and reset')
    roll_history(new,sym,clean)
    rng=random.Random(38)
    for i in range(84):
        g=[rng.choice((-x,x)) for x in [20,20,15]*7+[20]]+[-(i%21)]
        select(new,sym,15,g)
        t=isp.capture(new,i%2,40,{0x148:i%2})
        check_curve(t)
        y=t['ceq'][158:]
        assert (y[0]==0 and i%21==20) or y[16]+y[-2]+y[-1]==4095
    for i in range(7):
        g=[0]*23
        g[3*i+1]=8
        select(new,sym,0,g)
        c = isp.columns(isp.capture(new,0,0,{}))
        assert c[4]!=isp.columns(baseline)[4] and c[3]==isp.columns(baseline)[3] and c[5]==isp.columns(baseline)[5]
    for mode,st in [(0,{0x10:5}), (1,{}), (0x18,{}), (0x26,{}), (0x27,{}), (0x31,{})]:
        assert isp.capture(new,0,mode,st)==isp.capture(ref,0,mode,st), mode
    print('[PASS] 84 extreme edits, all 21 strengths, 7 sectors, non-target and scene fallbacks')
    full_bank(segs,module,sym,identity)
    live_restore(segs,module,sym,bank)
    light_paths(segs,module,sym,bank)
    ordered_switches(segs,module,sym,bank,clean)
    interrupted_switches(segs,module,sym,bank,clean)
    return clean


def drill(image, module, bank, clean=None):
    import camera
    from pack_m1_lut import bank as pack
    sym=json.loads(module.with_name('symbols.json').read_text())
    c = camera.Camera(file=str(image),card='exfat',verbose=False)
    if clean is not None:
        # A second, deliberately monochrome, SD entry has the same enum 40.
        mono=bytearray(bank[16:])
        mono[1:72:3]=bytes(24)
        mono[108]^=1
        bank=pack([bank[16:],mono])
        key=struct.unpack_from('<I',bank,16+108)[0]

        def restore(m):
            # Model the saved marker being restored before the card is read,
            # while the display task has not yet published the photo page.
            m.w32(hw.MARK,key)
            m.w32(hw.ROLL,ENDED_ROLL)
            m.w32(PAGE,0)

        c.code_hooks[sym['lut_load_bank']]=restore
    virtual_module(c,module.read_bytes())
    virtual_module(c,bank,'M1LUT.BIN')
    c.boot();c.settings();c.card_in();c.liveview();c.run(900)
    assert c.r32(0xc14c21e0)==1 and not c.errors
    tncs='tncs_match' in sym
    if tncs:
        import tncs_adapter as adapter
        expected=adapter.IMAGES[59 if 'assist_keys' in sym else 57]
        assert c.sha==expected and c.r32(NR_SITE)==0x1b1535c9
        # Camera.liveview() supplies IRQs but omits the display task's full
        # monitor setup. V56 deliberately never loads gamma on a dial edit.
        ctx=c.block(*([0]*96))
        c.call_gui(0x3d8a08,ctx)
        assert c.r32(ctx+0x148)==0
        c.call_gui(0x3d7fa0,0,ctx)
        assert c.r32(0xc1573f88)==0xc0926000>>2 and not c.errors
    else:
        assert c.r32(NR_SITE)==(nr_branch(sym) if clean is not None and 'isp1_live_nr' in sym else 0x1b1534dc)
    if tncs or 'isp13_match' in sym:
        guard=sym['tncs_match' if tncs else 'isp13_match']
        assert c.call_gui(guard)==1
        assert c.r32(0x262f8)==(0xeb000000|((sym['ext_tick_v']-0x26300)>>2))
    if clean is not None:
        assert c.r32(sym['preview_ready'])==c.r32(sym['preview_on'])==1
        if 'isp_sync' in sym:
            assert c.r32(sym['isp_sync']+24)==1 and not c.r32(sym['isp_sync'])
    # No real settings flash or UI acknowledgement in camera.Camera. Leave
    # the actual queue, selector, ISP, card and sensor frame interrupts running.
    c.skip(0xf479c,'settings flash',ret=1)
    c.skip(0x2866c,'UI acknowledgement',ret=0)
    if not c.r32(sym['loaded']):
        c.run(1400)
    assert c.r32(sym['loaded'])==(len(bank)-16)//352, (c.r32(sym['attempts']), c.errors)
    c.w32(PAGE,PHOTO)
    if clean is not None:
        assert c.r32(hw.MARK)==key and not c.r32(sym['isp1_updates'])
        scene=c.r32(0xc14696e0)
        c.w32(0xc14696e0,5)
        c.run(220)
        assert c.r32(sym['isp1_completed'])!=c.r32(sym['isp1_serial']) and not c.r32(sym['isp1_updates'])
        c.w32(0xc14696e0,scene)
        c.run(240)
        assert c.r32(hw.CURRENT)==c.r32(MONITOR)==40 and c.r32(sym['isp1_updates'])==1
        assert c.call_gui(sym['isp1_roll'])==2 and c.call_gui(sym['isp1_ceq'])==1
        check_registers(c.r32,0,clean[15])
        print('[PASS] Boot with saved SD key before photo page: transition defers, then applies once without a tap')
    calls, ceq, dma, matrices = Counter(), [], [], []

    def hit(m):
        pc=m.r[15]
        calls[pc]+=1
        if pc==0x41daac:
            ceq.append(struct.unpack('<192I',m.read_bytes(m.r[0],768)))
        elif pc==0x22f7a0:
            dma.append(m.r32(m.r[0]+32))
        elif pc==0x41c980:
            matrices.append(struct.unpack('<18I',m.read_bytes(m.r[0],72)))

    for pc in (0x81f04,0x3d7fa0,0x41daac,0x22f7a0,0x41c980,0x41cd0c):
        assert pc not in c.code_hooks
        c.code_hooks[pc]=hit
    for i in (9,1,2,0):
        c.call_gui(0x15f8840,i)
        c.run(20)
    c.run(200)
    print('Burst (M9 / Portra / Ultra / Standard):', {hex(a):v for a,v in calls.items()})
    assert not c.errors and c.r32(hw.CURRENT)==c.r32(MONITOR)==0
    if clean is None:
        assert calls[0x81f04]==calls[0x3d7fa0]==4
        return
    assert not calls[0x3d7fa0] and not calls[0x81f04] and not calls[0x41cd0c]
    assert len(ceq)==1 and c.r32(sym['isp1_updates'])==2
    for i in (1,2,3,4,5,6,7,8,9,10,0,10):
        before=len(ceq)
        c.call_gui(0x15f8840,i)
        c.run(180)
        assert len(ceq)==before+1 and c.r32(hw.CURRENT)==c.r32(MONITOR), (i,c.errors,len(ceq),before)
        ref=clean[5+i if i else 0]
        assert isp.columns(dict(ceq=ceq[-1]))==isp.columns(ref),i
        check_registers(c.r32,0,ref)
        assert ceq[-1][158:]==ref['ceq'][158:],i
        if tncs:
            assert not dma and not matrices, (i,dma,matrices)
        else:
            assert dma[-1]==ref['gamma'] and matrices[-1][9:]==ref['mat'][9:],i
            assert c.r32(0x30210eac)==matrices[-1][10]&0x7ff,i
    assert not calls[0x3d7fa0] and not calls[0x41cd0c]
    assert not c.errors
    print('[PASS] Real settings queue + SD loader: 12 selections including SD to Standard, correct CEQ, B and gamma')
    print('UI colour calls:', {hex(a):v for a,v in calls.items()})

    def tap(x,y):
        for event in (0x400d0,0x400d1):
            assert c.call_gui(sym['lut_input'],c.block(0,0,event,0),x,y)==1

    def wheel(delta):
        data=c.block(delta & 0xffffffff)
        msg=c.block(0,0,0x200c1,c.block(0,data))
        assert c.call_gui(sym['lut_input'],msg,0,0)==1

    def hud():
        # camera.Camera omits the screen task. Mark one committed photo HUD;
        # handle the gestures and the subsequent timed work in the real code.
        c.w32(PAGE,PHOTO)
        c.w32(0xc09c306c,1)
        c.w8(0xc09b7ee8,1)
        c.w32(sym['painted'],129)

    hud()
    start=calls.copy()
    tap(140,24)
    for delta in (1,-1,1,-1):
        wheel(delta)
        c.run(200)
        assert c.r32(hw.CURRENT)==c.r32(MONITOR)==40
        assert c.r32(hw.MARK)==(key^1 if delta==1 else key)
        assert c.call_gui(sym['isp1_ceq'])==1
        if delta==1:
            assert isp.columns(dict(ceq=ceq[-1]))[4]==[0]*24
        else:
            assert ceq[-1][158:]==clean[15]['ceq'][158:]
            assert isp.columns(dict(ceq=ceq[-1]))==isp.columns(clean[15])
        check_registers(c.r32,0,dict(ceq=ceq[-1]))
    assert calls-start=={0x41daac:4},calls-start
    print('[PASS] Wheel SD A -> B -> A twice: distinct keys and live colours on enum 40, only four CEQ calls')
    start=calls.copy()
    tap(700,120)
    for _ in range(5):
        wheel(1)
        c.run(20)
    assert calls==start
    c.run(260)
    assert calls-start=={0x41daac:1},calls-start
    assert isp.columns(dict(ceq=ceq[-1]))!=isp.columns(clean[15])
    tap(400,144);tap(684,192);tap(684,240);tap(684,288);tap(684,336);tap(684,94)
    c.run(200)
    assert calls-start=={0x41daac:2},calls-start
    before=isp.columns(dict(ceq=ceq[-1]))
    assert before!=isp.columns(clean[15])
    print('[PASS] Actual palette, wheel and HSL taps: CEQ only, no additional gamma DMA or NR')

    import cardread
    reader=cardread.ExFatReader(c.disk)
    files=reader.tree()
    shots=[]

    def sample(m):
        ctx=m.r32(m.r[13]+20)
        if m.r32(ctx+0x148)==1:
            shots.append((m.r32(ctx+0x44),isp.columns(dict(ceq=struct.unpack('<192I',m.read_bytes(m.r[7],768))))))

    c.code_hooks[0x3e68a8]=sample
    c.w32(SHUTTER,1)
    c.gui(0x7d09c,c.block(0,0,0))
    c.run(700)
    # The simulator omits the real button dispatcher. Send its full-press
    # event to the HUD before submitting the normal shutter request.
    assert not c.call_gui(sym['lut_input'],c.block(0,0,0x10032,0),0,0)
    seq=c.r32(sym['isp1_pair'])
    assert seq and not c.r32(sym['isp1_pair']+32)
    c.w32(SHUTTER,2)
    c.gui(0x7d14c,c.block(0,0,0,0))
    c.after(150,lambda m:m.gui(0x7d198,m.block(0,0,0,0)))
    c.after(180,lambda m:m.w32(SHUTTER,4))
    c.run(4800)
    assert not c.errors and not c.r32(0xc1513908) and not c.r32(0xc14098a0), c.errors
    if 'isp_sync' in sym:
        cfg=sym['isp_sync']
        assert not c.r32(cfg)
        print('[SYNC] After simulated shutter: configs, changed, deferred:',*[c.r32(cfg+i) for i in (16,12,20)])
    assert shots and all(mode==40 and values==before for mode,values in shots), [m for m,_ in shots]
    pair=struct.unpack('<16I',c.read_bytes(sym['isp1_pair'],64))
    assert pair[0]==pair[8]==seq and pair[6]==pair[13]==0 and pair[14:]==(480 if tncs else 128,40), pair
    assert pair[11:13]==((256,256) if tncs else (512,256)), pair
    assert c.call_gui(sym['isp1_ceq'])==3
    reader=cardread.ExFatReader(c.disk)
    after=reader.tree()
    first,=[p for p in after.keys()-files.keys() if p.upper().endswith('.JPG')]
    jpg=reader.read(after[first])
    assert jpg.startswith(b'\xff\xd8') and jpg.endswith(b'\xff\xd9') and jpg[0x1390]==40
    index=reader.read(after['/M1LUT.IDX'])
    assert len(index)==8 and struct.unpack('<II',index)[1]==key
    assert reader.read(after['/M1LUT.BIN'])==bank and reader.read(after['/M1PLUS.BIN'])==module.read_bytes()
    assert not reader.problems
    hud()
    tap(700,120);tap(584,94);tap(684,94)
    c.run(230)
    assert isp.columns(dict(ceq=ceq[-1]))==isp.columns(clean[15])
    tap(140,24);wheel(1);c.run(200);wheel(1);c.run(200)
    assert c.r32(hw.CURRENT)==c.r32(MONITOR)==0 and isp.columns(dict(ceq=ceq[-1]))==isp.columns(clean[0])
    assert not c.errors
    print('[PASS] Simulated shutter, JPEG card write, same SD grade on still, reset, wheel back to Standard')

    def drained():
        return not c.r32(sym['isp1_queued']) and c.r32(sym['isp1_completed'])==c.r32(sym['isp1_serial'])

    # Simulate a late scene transition after the worker's readiness check.
    # The writer runs but does not read the SD layer on its first pass.
    def skip_once(m):
        m.w32(m.r[1]+0x10,5)
        del m.code_hooks[0x3d8110]

    assert 0x3d8110 not in c.code_hooks
    c.code_hooks[0x3d8110]=skip_once
    count=len(ceq)
    applied=c.r32(sym['isp1_updates'])
    c.call_gui(0x15f8840,10)
    c.run(420)
    assert len(ceq)==count+2 and drained() and not c.errors
    assert c.r32(sym['isp1_updates'])==applied+1 and c.call_gui(sym['isp1_ceq'])==1
    check_registers(c.r32,0,clean[15])
    print('[PASS] Skipped CEQ copy: bounded retry reapplies the requested SD profile, counts only the success')

    # Keep the card busy longer than the old timeout. Only the last wheel
    # position may run after the card finishes, even if an old job wakes.
    count=len(ceq)
    c.w32(0xc1513908,1)
    c.call_gui(0x15f8840,9)
    obsolete=c.r32(sym['isp1_serial'])
    c.run(110)
    c.call_gui(0x15f8840,10)
    c.run(1600)
    assert len(ceq)==count and not drained(), (c.errors,len(ceq),count)
    c.call_gui(sym['isp1_refresh'], c.block(obsolete))
    assert len(ceq)==count and not drained()
    c.w32(0xc1513908,0)
    c.run(250)
    assert len(ceq)==count+1 and drained() and not c.errors
    assert isp.columns(dict(ceq=ceq[-1]))==isp.columns(clean[15])
    print('[PASS] Busy card for 1.6 s: no mid-write refresh, stale callback ignored, newest LUT applied once')

    # A queued edit may wake after half-press. The v149 selector ignores
    # taps during focus. Only the last pre-press request may run on release.
    count=len(ceq)
    start=calls.copy()
    c.call_gui(0x15f8840,9)
    c.w32(SHUTTER,1)
    token=c.r32(sym['isp1_serial'])
    c.w32(sym['isp1_queued'],1)
    c.call_gui(sym['isp1_refresh'],c.block(token))
    assert not c.r32(sym['isp1_queued']) and not drained()
    c.call_gui(0x15f8840,10)
    assert c.r32(sym['isp1_serial'])==token and c.r32(hw.MARK)==0x314c394d
    assert c.call_gui(sym['isp1_exposure_key'],c.r32(hw.MARK))==key
    for state in (1,2,3):
        c.w32(SHUTTER,state)
        c.run(350)
        assert not drained() and calls==start and not c.errors,(state,calls-start,c.errors)
    c.w32(SHUTTER,4)
    c.run(300)
    assert drained() and len(ceq)==count+1 and isp.columns(dict(ceq=ceq[-1]))==isp.columns(clean[14])
    print('[PASS] No colour writes in shutter states 1..3; last pre-press selection applied once on release')

    jobs=[]
    c.code_hooks[sym['isp1_refresh']]=lambda m: jobs.append(m.r32(m.r[0]))
    c.w32(hw.MARK,0x6cfffffe)
    c.call_gui(sym['isp1_request'],1)
    c.run(300)
    assert drained() and len(jobs)==1 and c.r32(hw.MARK)==0x6cfffffe
    assert c.r32(hw.CURRENT)==c.r32(MONITOR)==0 and isp.columns(dict(ceq=ceq[-1]))==isp.columns(clean[0])
    count=len(ceq)
    jobs.clear()
    c.w32(hw.MARK,0x12345678)
    c.call_gui(sym['isp1_request'],1)
    c.run(700)
    assert drained() and len(jobs)==3 and len(ceq)==count and not c.errors, (jobs,c.errors)
    c.call_gui(0x15f8840,9)
    c.run(230)
    assert drained() and len(ceq)==count+1 and isp.columns(dict(ceq=ceq[-1]))==isp.columns(clean[14])
    print('[PASS] Missing SD key falls back to Standard; invalid request bounded, next M9 selection works')

    # Same JPEG mode, different SD key. No 0x10032 UI notification this time.
    hud()
    c.call_gui(0x15f8840,11)
    c.run(250)
    assert drained() and c.r32(hw.MARK)==key^1 and c.r32(hw.CURRENT)==40
    c.w32(SHUTTER,1)
    c.gui(0x7d09c,c.block(0,0,0))
    c.run(700)
    c.w32(SHUTTER,2)
    c.gui(0x7d14c,c.block(0,0,0,0))
    c.after(150,lambda m:m.gui(0x7d198,m.block(0,0,0,0)))
    c.after(180,lambda m:m.w32(SHUTTER,4))
    c.run(4800)
    reader=cardread.ExFatReader(c.disk)
    end=reader.tree()
    second,=[p for p in end.keys()-after.keys() if p.upper().endswith('.JPG')]
    assert reader.read(end[second])[0x1390]==40 and reader.read(end[first])==jpg
    records=reader.read(end['/M1LUT.IDX'])
    assert records[:8]==index and struct.unpack('<4I',records)[1::2]==(key,key^1),records.hex()
    assert not reader.problems and not c.errors
    # Supply the browser's directory and filename. Let v149 open the JPEG,
    # identify mode 40 and seek the SD index with the RAM history cleared.
    c.w32(sym['head'],0);c.w32(sym['tail'],0)
    def browser(m):
        m.write_bytes(m.r[0],path.rsplit('/',1)[1].encode()+b'\0')
        m.r[0]=0
        return True
    assert 0x15fb60 not in c.hooks
    c.hooks[0x15fb60]=browser
    for path,slot in ((second,2),(first,1)):
        directory,name=path.split('/')[-2:]
        assert len(directory)==len(name.split('.')[0])==8
        photo=5381
        for byte in (directory+name[:8]).encode():
            photo=(photo*33+byte)&0xffffffff
        assert struct.unpack_from('<I',records,8*(slot-1))[0]==photo,(path,hex(photo),records.hex())
        c.write_bytes(0xc14038d4,directory.encode())
        c.w32(sym['pb_key'],0)
        if 'playback_fetch' in sym:
            token=slot | (2<<16)
            c.w32(0xc144b938,slot-1);c.w32(0xc144b93c,2);c.w32(0x416d6bc0,token)
            c.call_gui(sym['playback_fetch'],c.block(token))
            assert c.r32(0x416d6bbc)==token
        else:c.call_gui(0x15f0058,c.block(slot))
        got=(c.r32(0x416d6bc8),c.r32(sym['pb_id']),c.r32(sym['pb_key']),c.call_gui(sym['pb_slot']))
        assert got==(9,photo,key^(slot-1),slot) and not c.errors,(path,got,records.hex(),c.errors)
    if tncs or 'isp13_match' in sym:
        assert c.call_gui(guard)==1 and not c.errors
    print('[PASS] Two SD LUTs with identical JPEG mode, with and without HUD press, resolve from disk in reverse order')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('image','out','v37','bank'):
        parser.add_argument('--'+k,type=Path,required=True)
    args=parser.parse_args()
    if not __debug__:
        raise RuntimeError('Assertions required')
    image=args.image
    old, module=[folder/'build/M1PLUS.BIN' for folder in (args.v37,args.out)]
    sym=json.loads(module.with_name('symbols.json').read_text())
    main_isp='isp13_match' in sym
    assert hashlib.sha256(image.read_bytes()).hexdigest()==(build.ISP_V13 if main_isp else build.ISP_V1)
    assert hashlib.sha256(old.read_bytes()).hexdigest() in isp.build.V37
    build.b.verify_32f3_image(module.read_bytes())
    if main_isp:
        for opts in (dict(stock_on_isp=image), dict(isp_image=image,sync=True)):
            try:
                build.LutPage({},**opts)
            except ValueError as exc:
                assert 'ISP v1.3 owns' in str(exc)
            else:
                raise AssertionError('Unexpected v1.3 RAM override build')
        print('[PASS] Builder rejects restore and duplicate gain hooks on v1.3')
    bank=args.bank.read_bytes()
    clean=arm(image,old,module,sym,bank)
    drill(image,old,bank)
    drill(image,module,bank,clean)
    if main_isp:
        from test_isp_gain import shutter_cycles
        shutter_cycles(image,build.ISP_V13,True,module)


if __name__=='__main__':
    main()
