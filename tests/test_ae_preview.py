"""P/A/S/M exposure preview on the matching packaged MAIN, no camera I/O.

Set M1_ISP_IMAGE to the full image, M1_PEAK_BUILD to the module build.
Use actual monitor dispatch, prologues, ISO conversion and feedback arithmetic.
The integration tests supply simulated lens, meter and camera settings.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import unittest

from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP
from test_fast_meter import TestFastMeter as _Base, BUILD, ALIAS, DIAL, MODE, PAGE, STATE, SP

SITE, ORIGINAL = 0x3635C8, 0xE1D500F0
LINE, LIVE, TARGET = 0xC146F80C, 0xC1470010, 0xC09E06C0
CAPTURE, ISO, SET_ISO = 0xC146F5AC, 0xC1469708, 0xC1401124
RAW_TARGET, METER = 0xC159D74C, 0xC14C71F6
HUD_AUTO_ISO = 0xC150F9F0
SETTINGS, INPUT = SP+8, SP+0x2F8
KEY, USEC, F10 = 0xC15147C8, 0xC1469704, 0xC1469738
Q = 1024
CODES = (3,4,5,6,7,8,9,31,36)
FLASH_SITES = (0x12D030,0x12D034,0x15D1D0,0x15D1D4,0x368468,0x367C78,0x367738)


@unittest.skipUnless(os.getenv('M1_ISP_IMAGE'), 'requires matching 3.2-f3 firmware.bin')
class TestPreview(unittest.TestCase):
    init_arm, init_hooks = _Base.setUp, _Base.install
    put, word, reg, run_arm = _Base.put, _Base.word, _Base.reg, _Base.run_arm

    @classmethod
    def setUpClass(cls):
        import m1codec as mc
        from build_lut_page import ISP_V1, ISP_V13
        from build_isp_f3 import F3
        cls.sym = json.loads((BUILD/'symbols.json').read_text(encoding='utf8'))
        raw = Path(os.environ['M1_ISP_IMAGE']).read_bytes()
        expected = F3 if 'stock_isp_match' in cls.sym else ISP_V13 if 'isp13_match' in cls.sym else ISP_V1
        if 'tncs_match' in cls.sym:
            from tncs_adapter import IMAGES
            expected = IMAGES[59 if 'assist_keys' in cls.sym else 57]
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError('Wrong colour pipeline for this M1PLUS build')
        fw = mc.Firmware(raw)
        cls.stock, cls.rodata, cls.data = (bytes(mc.decode(mc.parse(fw.stream(k))[0]))
                                           for k in ('text','rodata','data'))
        cls.img = (BUILD/'M1PLUS.BIN').read_bytes()

    def setUp(self):
        self.init_arm()
        u = self.u
        u.mem_map(0x500000,0x500000)
        u.mem_map(ALIAS+0x900000,0x100000)
        u.mem_map(0xC09D0000,0x40000)
        u.mem_write(0xC09D0000,self.data[0x20000:])
        for a in (0,ALIAS):
            u.mem_write(a+0x43F800,self.rodata)
        self.assertEqual(self.word(SITE),ORIGINAL)
        self.put(ISO,6)
        self.put(SET_ISO,6)
        self.put(STATE+0xC4,3224)
        self.put(METER-2,0x10000000)
        self.program(LINE,8*Q)
        self.program(LIVE,5*Q,high=16*Q,low=-14*Q)

    def program(self, base, sv, high=12*Q, low=-4*Q):
        for i,tv in enumerate((high,4*Q,low)):
            av=4*Q
            self.u.mem_write(base+20*i,struct.pack('<6hII',av+tv-sv,av,tv,sv,0,0,0,0))
        self.u.mem_write(base+60,bytes(20))

    def install(self):
        self.init_hooks()
        for addr in (0x861CFC,0x861D04,0x861D0C,0x86424C,0x86458C,0x861D28,
                     0x52A728,0x52A72C,0x52A730,0x12D6E8,0x864590,*FLASH_SITES):
            self.put(addr,self.word(ALIAS+addr))
        insn = self.word(ALIAS+SITE)
        self.put(SITE,insn)
        self.u.ctl_flush_tb()
        return insn

    def half(self, addr):
        return struct.unpack('<h',self.u.mem_read(addr,2))[0]

    def meter_index(self):
        return self.u.mem_read(self.sym['manual_meter'],1)[0]

    def call(self, pc, *args):
        u=self.u
        u.reg_write(UC_ARM_REG_SP,SP-0x500)
        u.reg_write(UC_ARM_REG_LR,0x4242C)
        for i,v in enumerate(args):
            u.reg_write(UC_ARM_REG_R0+i,v & 0xffffffff)
        self.run_arm(pc,0x4242C)
        return self.reg(0)

    def start(self, target, current=None, ev=0, sensor=None):
        u=self.u
        current=target if current is None else current
        u.mem_write(TARGET,struct.pack('<h',current))
        def regs(*args):
            for i,x in enumerate(args):
                u.reg_write(UC_ARM_REG_R0+i,x & 0xffffffff)
        u.reg_write(UC_ARM_REG_SP,SP)
        self.put(0xC14696F4,ev & 0xffffffff)
        # Snapshot the actual program, EV and ISO, then build monitor input.
        regs(SETTINGS)
        self.run_arm(0x36E8B8,0x36E990)
        u.reg_write(UC_ARM_REG_SP,SP)
        regs(INPUT,SETTINGS)
        self.run_arm(0x361AD4,0x361AF8)
        self.run_arm(0x361B14,0x361B20)
        self.run_arm(0x361B9C,0x361BC4)
        u.reg_write(UC_ARM_REG_SP,SP)
        self.run_arm(0x36203C,0x362044)
        self.run_arm(0x362088,0x3653B0)
        u.mem_write(STATE+0xE1,b'\x01')
        self.run_arm(0x3653B4,0x363524)
        # A prior sensor frame may have translated across this breakpoint.
        u.ctl_remove_cache(0x363560,SITE+4)
        self.run_arm(0x363560,0x36356C)
        if sensor is not None:
            # Supply only the sensor statistics and current controls. Run
            # both native Bv conversions and the complete monitor target.
            us,gain,f10,y=sensor
            u.mem_write(STATE+0x38,struct.pack('<3I',us,gain,f10))
            self.put(STATE+0xC8,y)
            self.put(INPUT+0x40,3)
            self.run_arm(0x36356C,0x3635B8)
            self.assertEqual(self.reg(4),current & 0xffffffff)
        else:
            u.mem_write(METER,struct.pack('<h',target))
            regs(target)
            u.reg_write(UC_ARM_REG_R0+4,current & 0xffffffff)
        self.run_arm(0x3635B8,SITE)
        self.assertEqual((self.reg(5),self.reg(6),self.reg(7)),(TARGET,INPUT,STATE))
        self.assertEqual(self.half(RAW_TARGET),target)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP),SP-120)

    def apply(self):
        u=self.u
        def saved():
            return ([self.reg(i) for i in range(1,13)],u.reg_read(UC_ARM_REG_SP),
                    u.reg_read(UC_ARM_REG_LR),u.reg_read(UC_ARM_REG_CPSR),
                    *(u.mem_read(a,n) for a,n in ((0xC1469694,0x400),(CAPTURE,20),
                      (LINE,0x1000),(METER,4),(RAW_TARGET,2),(TARGET,2),(SP,0x374))))
        old=saved()
        # The ratio test executes the instruction at our next breakpoint.
        # Do not reuse its translated block when stepping the next frame.
        u.ctl_remove_cache(SITE,SITE+0x40)
        self.run_arm(SITE,SITE+4)
        self.assertEqual(saved(),old)
        return struct.unpack('<i',struct.pack('<I',self.reg(0)))[0]

    def test_install(self):
        if 'tncs_match' in self.sym:
            # V56 verifies MAIN at ext_entry, before ext_begin runs.
            for addr in (0x3e68a4, 0x924898, 0x926ffc):
                old = self.word(addr)
                self.put(addr, old ^ 1)
                self.assertEqual(self.call(self.sym['tncs_match']), 0)
                self.put(addr, old)
            self.assertEqual(self.call(self.sym['tncs_match']), 1)
        elif 'isp1_bound' in self.sym:
            for addr in (0x3E68A4,0x924898):
                old=self.word(addr)
                self.put(addr,old^1)
                self.assertEqual(self.install(),ORIGINAL)
                self.put(addr,old)
        for pc in (0x3620AC,0x365344,0x3653C4,0x364060,0x364064,0x3640AC,
                   0x363518,0x3635B4,0x3635BC,0x3635C4,SITE+4,SITE):
            old=self.word(ALIAS+pc)
            self.put(ALIAS+pc,old^1)
            self.assertEqual(self.install(),ORIGINAL ^ (pc==SITE),hex(pc))
            self.put(ALIAS+pc,old)
        jump=self.install()
        self.assertEqual((self.word(self.sym['preview_ready']),self.word(self.sym['preview_on'])),(1,1))
        self.assertEqual(jump>>24,0xEA)
        self.assertEqual(SITE+8+4*(jump & 0xffffff),self.sym['preview_v'])
        self.assertEqual(self.install(),jump)

    def test_iso_and_both_modes(self):
        self.install()
        frames=0
        for dial in (1,2):
            self.put(DIAL,dial)
            self.put(MODE,dial+1)
            for step,iso in enumerate(CODES):
                self.put(SET_ISO,iso)
                self.put(ISO,iso)
                # Real fixed-ISO program setup passes 1024.0 in r4:r5.
                self.u.reg_write(UC_ARM_REG_SP,SP-0x500)
                self.put(SP-0x500+0x20,1)
                self.put(SETTINGS+0x44,iso)
                for i,v in ((4,0),(5,0x40900000),(6,INPUT),(7,SETTINGS)):
                    self.u.reg_write(UC_ARM_REG_R0+i,v)
                self.run_arm(0x367524,0x367574)
                sv=(step+5)*Q
                self.assertEqual((self.reg(8),self.reg(10)),(sv,sv))
                self.program(LINE,sv)
                hi,lo=16*Q-sv,-sv
                for scene,expected in ((hi+Q,hi),(lo-Q,lo),(hi,hi),(lo,lo),
                                       (Q,Q),(hi+6*Q,hi+2*Q),(lo-6*Q,lo-2*Q)):
                    self.start(scene)
                    self.assertEqual(self.apply(),expected,(dial,iso,scene))
                    self.run_arm(SITE+4,0x3635F8)
                    self.assertEqual(self.reg(0),int(100*2**((scene-expected)/Q)+0.5))
                    frames+=1
        self.assertEqual(self.word(self.sym['preview_frames']),frames)

    def capture_line(self, dial, iso, aperture=40, positions=19, us=2000):
        # Third stops from f/2 to f/16 (19 positions) or f/22 (22).
        # The firmware builds its own capture line from the settings.
        self.put(0xC147000C,positions)
        for i in range(positions):
            av=2+i/3
            self.u.mem_write(0xC146F754+8*i,struct.pack('<Ihh',round(av*256),round(av*Q),0))
        program={0:5,1:2,2:3,3:4,4:1}[dial]
        self.put(DIAL,dial)
        self.put(MODE,program)
        self.put(ISO,iso)
        self.put(SET_ISO,iso)
        self.u.mem_write(0xC14011C6,bytes([iso==0]))
        self.put(USEC,us)
        self.put(F10,aperture)
        self.put(SETTINGS+0x1C,program)
        self.put(SETTINGS+0x20,0x7f if dial==0 else 0)  # AUTO, no special scene
        self.put(SETTINGS+0x40,us)
        self.put(SETTINGS+0x44,iso)
        self.put(SETTINGS+0x58,aperture)
        cfg=SP+0x1040
        self.u.mem_write(cfg,bytes(128))
        self.assertEqual(self.call(0x367E78,SETTINGS,cfg,1),0)
        self.assertEqual(self.call(0x368C54,cfg,LINE),0)
        self.u.ctl_flush_tb()
        return self.half(LINE),self.half(LINE+20*(self.line_length()-1))

    def line_length(self):
        for i in range(100):
            if not self.half(LINE+20*i+2) and not self.half(LINE+20*i+6):
                return i
        self.fail('unterminated capture program')

    def test_native_capture_programs(self):
        self.install()
        for dial in (1,2):
            for step,iso in enumerate(CODES):
                with self.subTest(dial=dial,iso=iso):
                    hi,lo=self.capture_line(dial,iso)
                    sv=max(6,step+5)*Q
                    self.assertEqual(self.half(LINE+6),sv)
                    self.assertEqual(hi,(8 if dial==1 else 4)*Q+(13936 if 'still_limits_v' in self.sym else 12253)-sv)
                    self.assertEqual(lo,(2 if dial==1 else 4)*Q-6049-sv)
                    if dial==1:
                        self.assertTrue(any(self.half(LINE+20*i+6)!=sv
                                            for i in range(self.line_length())))
                    for scene in (hi+Q,hi-Q,0,lo+Q,lo-Q):
                        self.call(0x3693B0,scene,LINE,CAPTURE,-32768)
                        expected=self.half(CAPTURE)
                        self.assertEqual(expected,min(hi,max(lo,scene)))
                        self.start(scene)
                        self.assertEqual(self.apply(),expected)
                        self.assertEqual(self.half(self.sym['preview_delta']),scene-expected)
        self.assertEqual(self.word(self.sym['preview_frames']),2*len(CODES)*5)

    def test_compensation_and_transition(self):
        self.install()
        for ev,delta in ((-30,0),(0,0),(10,0),(20,256),(30,512)):
            self.start(Q,ev=ev)
            self.assertEqual(self.apply(),Q-delta)
        self.put(SET_ISO,7)
        self.start(9*Q)
        self.assertEqual(self.apply(),9*Q)
        self.put(ISO,7)
        self.start(9*Q)
        self.assertEqual(self.apply(),9*Q)
        self.program(LINE,9*Q)
        self.start(9*Q)
        self.assertEqual(self.apply(),7*Q)

    def native_programs(self,dial,iso,aperture=40,positions=19,us=2000):
        self.capture_line(dial,iso,aperture,positions,us)
        # 369790 needs both program descriptors and a writable meter output.
        cfg=SP+0x1200
        self.put(SETTINGS+0x280,SP+0x2200)
        self.assertEqual(self.call(0x367E78,SETTINGS,cfg,0),0)
        self.assertEqual(self.call(0x368C54,cfg,LIVE),0)
        self.u.ctl_flush_tb()

    def test_native_ev_compensation(self):
        self.install()
        for dial in (1,2,3):
            self.native_programs(dial,4)
            for ev in (-50,-30,-10,0,10,13,17,20,23,27,30,33,37,40,43,47,50):
                with self.subTest(dial=dial,ev=ev):
                    self.put(SETTINGS+0x30,ev & 0xffffffff)
                    monitor=self.call(0x369790,6*Q,SETTINGS,0,0)
                    capture=self.call(0x369790,6*Q,SETTINGS,0,1)
                    self.call(0x3693B0,capture,LINE,CAPTURE,-32768)
                    # At the true setpoint the feedback must stop. The
                    # firmware rounds twice at intermediate EV steps.
                    self.start(monitor,self.half(CAPTURE),ev=ev)
                    self.assertLessEqual(abs(self.apply()-self.half(CAPTURE)),1)
                    self.assertLessEqual(abs(monitor-self.half(self.sym['preview_delta'])-self.half(CAPTURE)),1)

    def feedback_step(self,target,current,ev=0):
        self.start(target,current,ev=ev)
        goal=self.apply()
        self.run_arm(SITE+4,0x3635FC)
        # Keep the real return, confirmation counter, dead band, log step
        # and range limiter. Omit the hardware statistics collection.
        self.run_arm(0x3636A8,0x3631D0)
        self.run_arm(0xE310C,0x3641CC)
        return goal,self.half(TARGET)

    def test_fine_feedback(self):
        self.install()
        for dial in (1,2,3,4):
            self.native_programs(dial,6)
            high=self.half(LINE)
            for diff in (0,55,56,76,120,133,144,211,600,1024,2000,-60,-120,-144,-600):
                scene=high+diff
                controls=self.capture_controls(scene)
                goal=self.half(CAPTURE)
                # Both directions around the programmed exposure, including
                # a return from a darker monitor frame in an in-range scene.
                current=goal+diff
                values=[]
                for _ in range(24):
                    drive,current=self.feedback_step(scene,current)
                    values.append(current)
                self.assertEqual(drive,goal)
                self.assertLess(abs(current-goal),56,(dial,diff,values))
                self.assertEqual(len(set(values[-6:])),1,(dial,diff,values))
                self.assertEqual(self.capture_controls(scene),controls)
                if abs(diff)<56:self.assertEqual(set(values),{goal+diff})
        for dial in (1,2):
            self.native_programs(dial,4)
            self.put(SETTINGS+0x30,13)
            monitor=self.call(0x369790,6*Q,SETTINGS,0,0)
            shot=self.call(0x369790,6*Q,SETTINGS,0,1)
            current=monitor
            for _ in range(12):_,current=self.feedback_step(monitor,current,ev=13)
            self.assertLess(abs(current-shot),56)

    def test_toggle_bypasses_feedback(self):
        self.install()
        for dial in (1,2,3,4):
            self.native_programs(dial,6)
            goal=self.half(LINE)
            scene=goal+Q
            controls=self.capture_controls(scene)
            for key in (4,1):
                self.put(KEY,key)
                self.put(self.sym['preview_on'],0)
                frames=self.word(self.sym['preview_frames'])
                for diff in (0,120,-120,Q):
                    self.start(scene,scene+diff,ev=20)
                    self.assertEqual(self.apply(),scene)
                self.assertEqual(self.word(self.sym['preview_frames']),frames)
                self.put(self.sym['preview_on'],1)
                self.start(scene)
                self.assertEqual(self.apply(),goal)
                self.assertEqual(self.capture_controls(scene),controls)
            for sign in (-1,1):
                self.start(goal+sign*6*Q,goal+sign*(2*Q+100))
                self.assertEqual(self.apply(),goal+sign*2*Q if sign>0 or dial==4 else goal-6*Q)

    def test_closed_loop(self):
        self.install()
        for dial in (1,2):
            self.put(DIAL,dial)
            self.put(MODE,dial+1)
            for scene in (10*Q,-10*Q):
                current=scene
                values=[]
                for _ in range(24):
                    goal,current=self.feedback_step(scene,current)
                    values.append(current)
                self.assertEqual(goal,8*Q if scene>0 else -8*Q)
                self.assertEqual(values,sorted(values,reverse=scene>0))
                self.assertEqual(len(set(values[-5:])),1)
                self.assertLess(abs(current-goal),Q//8)
                self.assertEqual(self.half(RAW_TARGET),scene)

    def settle_monitor(self,scene,current):
        self.put(SETTINGS+0x30,0)
        monitor=self.call(0x369790,scene,SETTINGS,0,0)
        self.assertEqual(monitor,scene & 0xffffffff)
        capture=self.call(0x369790,scene,SETTINGS,0,1)
        self.call(0x3693B0,capture,LINE,CAPTURE,-32768)
        expected=min(scene+4*Q,max(scene-4*Q,self.half(CAPTURE)))
        self.u.ctl_flush_tb()
        for _ in range(32):
            goal,current=self.feedback_step(scene,current)
            # Native lookup and conversion into live camera controls.
            self.u.reg_write(UC_ARM_REG_R0+5,STATE)
            self.run_arm(0x3653E0,0x365430)
        self.assertEqual(goal,expected)
        self.assertLess(abs(current-goal),Q//6)
        self.assertEqual(self.half(CAPTURE+20),current)
        return current

    def test_native_iso_sweep_and_return(self):
        self.install()
        for dial in (1,2):
            current=scene=(12 if dial==1 else 8)*Q
            if 'still_limits_v' in self.sym:current=scene=scene+13936-12253
            live_bv=[]
            for iso in (4,6,7,8,9,4):  # ISO 200, 800, 1600, 3200, 6400, 200
                with self.subTest(dial=dial,iso=iso):
                    self.native_programs(dial,iso)
                    current=self.settle_monitor(scene,current)
                    live_bv.append(current)
            # Lower Bv requests brighter live view, only after AE runs out.
            self.assertEqual(live_bv[:2],[scene,scene])
            self.assertTrue(live_bv[1]>live_bv[2]>live_bv[3]>live_bv[4])
            self.assertLess(abs(live_bv[-1]-scene),Q//6)

    def test_native_aperture_priority_dark_scene(self):
        self.install()
        current=scene=-4*Q
        gains=[]
        for iso in (7,4,7):  # ISO 1600, 200, 1600 at f/22
            self.native_programs(2,iso,220,22)
            current=self.settle_monitor(scene,current)
            gains.append(self.word(STATE+0x30))
        self.assertLess(gains[1],gains[0]*0.6)
        self.assertGreater(gains[2],gains[0]*0.85)
        self.assertLess(abs(current-scene),Q//6)

    def capture_controls(self, meter):
        # Run the same lookup and Tv/Av/Sv conversion as the shot path,
        # independent of the display shutter table and the preview hook.
        shot=self.call(0x369790,meter,SETTINGS,0,1)
        self.u.mem_write(METER+2,struct.pack('<H',shot & 0xffff))
        self.call(0x35B8E4)
        return tuple(self.word(0xC1469694+i) for i in (0x130,0x144,0x14C))

    def test_manual_lens_monitor(self):
        if 'hud_auto_iso' not in self.sym:self.skipTest('V59 R2')
        self.install()
        self.put(SETTINGS+0x2c,2);self.put(SETTINGS+0xf0,36)
        self.put(HUD_AUTO_ISO,200)
        self.put(MODE+4,0x7f)  # 36E910 copies the ordinary AUTO scene into the snapshot
        for dial in (1,2,3,4,0):
            self.native_programs(dial,0,9,1)
            for enabled in (1,0):
                self.put(self.sym['preview_on'],enabled)
                for bv in (-10,12):
                    with self.subTest(dial=dial,bv=bv,enabled=enabled):
                        self.start(bv*Q);self.apply()
                        self.assertEqual(self.word(HUD_AUTO_ISO),200)
                        self.assertEqual(self.call(self.sym['hud_auto_iso']),25600 if bv<0 else 200)
                        self.put(KEY,1);self.assertEqual(self.call(self.sym['hud_auto_iso']),200);self.put(KEY,0)
                        self.put(0xc14ac70c,3);self.assertEqual(self.call(self.sym['hud_auto_iso']),200);self.put(0xc14ac70c,0)

    def test_auto_iso_without_focal_length(self):
        if 'assist_keys' not in self.sym:self.skipTest('TNCS V59')
        self.install()
        self.put(SETTINGS+0x2c,2)  # no flash
        knee=SP+0x1040+0x2c
        def measure(scene):
            us=self.capture_controls(scene*Q)[0]
            # The gain applied to the sensor is not the nominal ISO.
            return us,self.call(0x366950,self.half(CAPTURE+6))
        for dial in (0,1,2):
            for step,code in enumerate(CODES[2:]):
                with self.subTest(dial=dial,code=code):
                    cap=400<<step
                    self.put(SETTINGS+0xf0,code)
                    self.native_programs(dial,0)
                    self.assertEqual(self.word(knee),600)
                    self.assertEqual(self.word(SP+0x1200+0x2c),0)  # monitor unchanged
                    self.assertEqual(measure(10)[1],200)
                    self.assertTrue(200<measure(0)[1]<=cap)
                    dark,iso=measure(-6)
                    darker,last=measure(-10)
                    self.assertEqual((iso,last),(cap,cap))
                    self.assertGreater(darker,dark)  # still permits slow exposures
                    self.assertEqual(self.word(SETTINGS+0xec),0)
        self.put(SETTINGS+0xf0,0)
        self.native_programs(0,0)
        self.assertEqual(measure(-6)[1],3200)
        self.put(SETTINGS+0xf0,0x50024)  # ISO 400 minimum, 25600 maximum
        self.native_programs(2,0)
        self.assertEqual((measure(10)[1],measure(-6)[1]),(400,25600))
        self.put(SETTINGS+0xf0,36)
        for dial,iso in ((1,6),(2,6),(3,0),(4,0)):
            self.native_programs(dial,iso)
            self.assertEqual(self.word(knee),0)
            self.assertEqual(measure(-6)[1],800 if iso else 25600)
        self.put(0xc14ac70c,3)
        for focal in (0,50):
            self.u.mem_write(0xc14ac788+0x3a,struct.pack('<H',focal))
            self.native_programs(2,0)
            self.assertEqual(self.word(knee),1000 if focal else 600)
            self.assertEqual(measure(-6)[1],25600)

    def test_auto_fast_limit(self):
        if 'still_limits_v' not in self.sym:self.skipTest('V49 and later')
        self.install()
        for dial,iso in ((0,0),(1,0),(1,6),(2,0),(2,6)):
            self.native_programs(dial,iso)
            self.assertEqual(self.word(SP+0x1040+0x48),102 if dial==0 else 101)
            self.assertGreater(self.capture_controls(4*Q)[0],250)
            self.assertEqual(self.capture_controls(21000)[0],80)
            self.assertEqual(self.call(0x359788,self.half(CAPTURE+4),0x861B2C,self.word(0x8618F8)),125000)
            self.assertEqual(self.word(ALIAS+0x134748),124991)
            self.put(self.sym['preview_on'],0)
            self.assertEqual(self.capture_controls(21000)[0],80)
            self.put(self.sym['preview_on'],1)

    def test_mismatched_auto_table_leaves_shutters_intact(self):
        if 'still_limits_v' not in self.sym:self.skipTest('V49 and later')
        sites=(0x52A728,0x52A72C,0x52A730,0x86424C,0x86458C,0x861D28,0x134748,0x12D6E8,*FLASH_SITES)
        additional=(0x367f3c,0x864590) if 'assist_keys' in self.sym else ()
        sites+=(0x864590,)
        for bad in (0x864588,0x367854,0x367858,*FLASH_SITES,*additional):
            old=self.word(ALIAS+bad)
            self.put(ALIAS+bad,old^1)
            before=[self.word(ALIAS+addr) for addr in sites]
            self.install()
            self.assertEqual([self.word(ALIAS+addr) for addr in sites],before,hex(bad))
            self.put(ALIAS+bad,old)

    def dial_us(self,index):
        # Execute the original split property-0x13 lookup, including code 49.
        self.u.reg_write(UC_ARM_REG_R0+1,self.word(self.sym['shutter_codes']+4*index))
        self.run_arm(0x417C4,0x417F4)
        return self.reg(0)

    def test_flash_dial_and_enable(self):
        if 'still_limits_v' not in self.sym:self.skipTest('V50 and later')
        self.install()
        for index in (41,46,47,48,56,57,58,59,60):
            self.put(SP,index)
            self.u.reg_write(UC_ARM_REG_R0+4,SP)
            self.run_arm(0x12D02C,0x12D0C0 if index>59 else 0x12D040)
            self.assertEqual(self.word(SP),min(index,59))
            self.u.ctl_flush_tb()
            code=self.word(self.sym['shutter_codes']+4*index) if index<60 else 72
            self.u.reg_write(UC_ARM_REG_R0,code)
            self.u.reg_write(UC_ARM_REG_R0+1,0)
            self.run_arm(0x15D1D0,0x15D1DC)
            self.assertEqual((self.reg(0),self.reg(1)),(0x13,71) if code>71 else (code,0))
        self.assertEqual(self.dial_us(41),8000)
        self.assertEqual(self.dial_us(47),2000)
        self.assertEqual(self.dial_us(59),80)
        self.assertEqual(self.u.mem_read(self.word(self.sym['shutter_names']+4*47),4),b'500\0')
        self.assertEqual(self.u.mem_read(self.word(self.sym['shutter_names']+4*59),6),b'12500\0')

    def test_flash_capture_and_trigger(self):
        if 'still_limits_v' not in self.sym:self.skipTest('V50 and later')
        self.install()
        for mode in (2,1,2):
            self.put(SETTINGS+0x2C,mode)
            for dial,iso in ((0,0),(1,0),(1,6),(2,0),(2,6)):
                self.native_programs(dial,iso)
                self.assertEqual(self.capture_controls(21000)[0],80,(dial,iso,mode))
            for dial in (3,4):
                for us in (8000,2500,2000,1999,250,125,100,80,79):
                    self.native_programs(dial,6,us=us)
                    self.assertEqual(self.call(0x367BC8,SETTINGS,LINE,0),2 if mode==1 and us>=80 else 0,
                                     (dial,mode,us))
                    if us==80 and (mode==1 or dial==4):
                        self.assertEqual(self.capture_controls(21000)[0],80,(dial,mode))
                    if us==2000:
                        self.assertEqual(self.capture_controls(21000)[0],2001 if dial==4 else 1784)

    def test_flash_floor_and_auto_decision(self):
        if 'still_limits_v' not in self.sym:self.skipTest('V50 and later')
        self.install()
        self.put(SETTINGS+0x2C,1)
        for dial in range(5):
            for floor in (0,60,80,2000,8000):
                self.put(SETTINGS+0xEC,floor)
                self.native_programs(dial,6 if dial else 0,us=80)
                # Scan every row, not just the bright end. A conflicting
                # floor can leave faster exposures in the middle of a line.
                rows=[LINE+i*20 for i in range(self.line_length())]
                bv=[self.half(row) for row in rows]
                self.assertEqual(bv,sorted(bv,reverse=True),(dial,floor))
                self.assertLessEqual(max(self.half(row+4) for row in rows),13936,(dial,floor))
                self.assertEqual(self.capture_controls(21000)[0],80,(dial,floor))
                self.assertEqual(self.word(SETTINGS+0xEC),floor)
        self.put(SETTINGS+0x2C,0)
        self.put(SETTINGS+0xEC,0)
        for dial in (3,4):
            self.native_programs(dial,6,us=80)
            for scene,fire in ((21000,0),(-2000,1)):
                self.assertEqual(self.capture_controls(scene)[0],80)
                self.assertEqual(self.call(0x367BC8,SETTINGS,LINE,0),fire)

    def test_p_bright_scene_and_half_press(self):
        self.install()
        for iso,y,scene in ((6,3869,14300),(0,8000,15373)):
            self.native_programs(1,iso)
            us,gain,f10=self.capture_controls(scene)
            bv=self.half(CAPTURE)
            fast='still_limits_v' in self.sym
            self.assertEqual(us,(80 if iso else 121) if fast else 250)
            label=self.call(0x359788,self.half(CAPTURE+4),0x861B2C,self.word(0x8618F8))
            self.assertEqual(label,125000 if fast and iso else 80000)
            self.assertAlmostEqual(self.call(0x366A9C,3,us,f10,gain),bv,delta=2)
            self.assertGreaterEqual(scene-bv,0)
            self.u.ctl_flush_tb()
            for key in (4,1,2,3,4):
                self.put(KEY,key)
                self.start(scene,14300,sensor=(250,100,160,y))
                self.assertEqual(self.half(METER),scene)
                self.assertEqual(self.apply(),scene if key in (2,3) else bv)
            self.put(KEY,1)
            self.assertLess(abs(self.settle_monitor(scene,scene)-bv),Q//6)
            self.assertEqual(self.capture_controls(scene),(us,gain,f10))

    def test_m_shutter_aperture_and_iso(self):
        self.install()
        current=scene=5*Q
        # At f/4 and ISO 800, 1/1000 -> 1/125 adds 3 stops. Stopping
        # down to f/8 takes 2 back, doubling ISO adds one again.
        origin=None
        for us,ap,iso,stops in ((1000,40,6,0),(8000,40,6,3),(8000,80,6,1),
                                (8000,80,7,2),(1000,40,6,0)):
            self.native_programs(4,iso,ap,us=us)
            controls=self.capture_controls(scene)
            self.assertAlmostEqual(controls[0],us,delta=5)
            self.assertEqual(controls[2],ap)
            goal=self.half(CAPTURE)
            if origin is None: origin=goal
            self.assertEqual(origin-goal,stops*Q)
            current=self.settle_monitor(scene,current)
            self.assertLess(abs(origin-current-stops*Q),Q//6)
            self.assertEqual(self.capture_controls(scene),controls)
            self.assertEqual(self.meter_index(),16+round(3*(scene-goal)/Q))

    def test_s_preview(self):
        self.install()
        for us in (80,125,2000,625000,666666,1000000,30000000):
            if us==80 and 'still_limits_v' not in self.sym:continue
            for iso in (0,*CODES):
                self.native_programs(3,iso,positions=22,us=us)
                hi=self.half(LINE)
                lo=self.half(LINE+20*(self.line_length()-1))
                for key,scene in ((4,hi+Q),(1,lo-Q),(4,(hi+lo)//2)):
                    self.put(KEY,key)
                    self.call(0x3693B0,scene,LINE,CAPTURE,-32768)
                    goal=self.half(CAPTURE)
                    self.start(scene,goal)
                    self.assertEqual(self.apply(),goal,(us,iso,scene,hi,lo))
        self.put(self.sym['preview_on'],0)
        self.start(hi+Q)
        self.assertEqual(self.apply(),hi+Q)

    def test_s_dial_range(self):
        self.install()
        for i in range(2,60):  # Exclude TIME and BULB.
            us=self.dial_us(i)
            for iso in (0,3,6):
                hi,_=self.capture_line(3,iso,us=us)
                self.start(hi+Q,hi)
                self.assertEqual(self.apply(),hi,(us,iso))

    def test_s_limited_iris_and_auto_iso(self):
        if 'still_limits_v' not in self.sym:self.skipTest('1/12500')
        self.install()
        self.put(SETTINGS+0x2C,2)
        for pos,iso,limit,lock,bounds in ((1,4,0,0,0),(1,0,0,0,0),(19,6,80,0,0),
                                         (19,6,0,1,0),(19,0,0,0,0x40004),
                                         (19,0,0,0,0x30003),(1,0,80,0,0x40004)):
            with self.subTest(pos=pos,iso=iso,limit=limit,lock=lock,bounds=bounds):
                self.put(SETTINGS+0xEC,limit)
                self.put(SETTINGS+0x184,lock)
                self.put(SETTINGS+0xF0,bounds)
                self.native_programs(3,iso,positions=pos,us=80)
                lo=self.half(LINE+20*(self.line_length()-1))
                self.start(lo-2*Q)
                self.assertEqual(self.apply(),lo)
                self.assertEqual(self.half(self.sym['preview_delta']),-2*Q)

    def test_s_monitor_darkens_and_recovers(self):
        if 'still_limits_v' not in self.sym:self.skipTest('1/12500')
        self.install()
        self.put(SETTINGS+0x2C,2)
        for positions,iso,floor in ((1,4,0),(19,4,80),(19,0,0)):
            self.put(SETTINGS+0xEC,floor)
            current=scene=5*Q
            controls=[]
            for us in (2000,80,2000):
                self.native_programs(3,iso,positions=positions,us=us)
                shot=self.capture_controls(scene)
                current=self.settle_monitor(scene,current)
                t,g,a=(self.word(STATE+i) for i in (0x2C,0x30,0x34))
                controls.append(t*g/(a*a))
                self.assertEqual(self.capture_controls(scene),shot)
            if iso:
                self.assertLess(controls[1],controls[0]/8)
            else:
                # Auto ISO can still compensate in this scene.
                self.assertAlmostEqual(controls[1]/controls[0],1,delta=0.15)
            self.assertAlmostEqual(controls[2]/controls[0],1,delta=0.15)

    def test_s_alternate_programs(self):
        if 'still_limits_v' not in self.sym:self.skipTest('1/12500')
        self.install()
        for flag,extra,table in ((0x14,0,104),(0x168,0,188),(0x168,1,189),(0x184,1,180)):
            self.put(SETTINGS+flag,1)
            self.put(SETTINGS+0xF4,extra)
            self.native_programs(3,4,us=80)
            self.assertEqual(self.word(0xC1470B1C),table)
            lo=self.half(LINE+20*(self.line_length()-1))
            self.start(lo-Q)
            self.assertEqual(self.apply(),lo,table)
            self.put(SETTINGS+flag,0)

    def test_m_range_and_auto_iso(self):
        self.install()
        self.put(KEY,1)
        for iso in (*CODES,0):
            for us in ((80,100) if 'still_limits_v' in self.sym else ())+(125,2000,1000000,60000000):
                hi,lo=self.capture_line(4,iso,us=us)
                self.assertEqual(hi==lo,bool(iso))
                for scene in (hi+Q,hi,(hi+lo)//2,lo,lo-Q):
                    self.call(0x3693B0,scene,LINE,CAPTURE,-32768)
                    self.assertEqual(self.half(CAPTURE),min(hi,max(lo,scene)))
                    self.start(scene)
                    self.assertEqual(self.apply(),self.half(CAPTURE),(iso,us,scene))
                    expected=16+3*(scene-self.half(CAPTURE))//Q
                    self.assertEqual(self.meter_index(),expected)
                    self.put(self.sym['preview_on'],0)
                    self.start(hi+2*Q)
                    self.assertEqual(self.apply(),hi+2*Q)
                    self.assertEqual(self.meter_index(),22)
                    self.put(self.sym['preview_on'],1)
        self.native_programs(4,0,us=2000)
        for scene in (5*Q,9*Q,-2*Q,5*Q):
            self.settle_monitor(scene,scene)

    def test_m_meter_thirds_and_recovery(self):
        self.install()
        hi,_=self.capture_line(4,4,us=2000)
        for sign in (-1,1):
            for delta,thirds in ((0,0),(170,0),(171,1),(511,1),(512,2),(Q,3),(5*Q,15),(8*Q,15)):
                self.start(hi+sign*delta)
                self.apply()
                self.assertEqual(self.meter_index(),16+sign*thirds,(sign,delta))
        for addr,bad in ((KEY,2),(KEY,3),(DIAL,1),(LINE+6,0),(METER,0x8000)):
            self.start(hi-Q)
            prev=self.word(addr)
            self.put(addr,bad)
            self.assertEqual(self.apply(),hi-Q)
            self.assertEqual(self.meter_index(),0,hex(addr))
            self.put(addr,prev)
            self.start(hi-Q)
            self.assertEqual(self.apply(),hi)
            self.assertEqual(self.meter_index(),13)
        self.capture_line(1,4)
        self.start(hi)
        self.apply()
        self.assertEqual(self.meter_index(),0)

    def test_m_meter_auto_iso(self):
        self.install()
        hi,lo=self.capture_line(4,0,us=2000)
        self.assertEqual(self.half(LINE+6),6*Q)  # minimum ISO 200
        for value,index in ((100,13),(200,13),(250,14),(320,15),(400,16),(500,17),
                            (640,18),(800,19),(1600,22),(25600,31),(0,16),(99,16),
                            (25601,16),(0xffffffff,16)):
            self.put(HUD_AUTO_ISO,value)
            self.start(hi-Q)
            self.assertEqual(self.apply(),hi-Q)
            self.assertEqual(self.meter_index(),index,value)
        for value in (0,0xffffffff):
            self.put(HUD_AUTO_ISO,value)
            for scene,index in ((lo-Q,13),(hi+Q,19)):
                self.start(scene)
                self.apply()
                self.assertEqual(self.meter_index(),index)

    def test_m_meter_ignores_monitor_compensation(self):
        self.install()
        self.native_programs(4,4,aperture=160,us=125)
        for ev,correction in ((0,0),(10,-1024),(-10,1023),(20,-1792)):
            self.start(14300+correction,14300,ev=ev,sensor=(250,100,160,3869))
            self.assertEqual(self.half(METER),14300)
            self.apply()
            self.assertEqual(self.meter_index(),13,ev)

    def test_discrete_capture_segment(self):
        self.install()
        self.put(LINE+16,0x20)
        for scene in (3*Q,4*Q,4*Q+1,6*Q):
            self.call(0x3693B0,scene,LINE,CAPTURE,-32768)
            self.start(scene)
            self.assertEqual(self.apply(),self.half(CAPTURE))

    def test_no_stale_program_on_transitions(self):
        self.install()
        self.capture_line(1,6)
        self.put(DIAL,4)
        self.put(MODE,1)
        def bypass():
            self.start(14*Q)
            self.assertEqual(self.apply(),14*Q)
            self.assertEqual(self.word(self.sym['preview_frames']),0)
        bypass()  # Switching to M with a P program still in memory.
        self.capture_line(4,6)
        for value in (0,1,79 if 'still_limits_v' in self.sym else 124,60000001,0xffffffff):
            self.put(USEC,value)
            bypass()
        self.put(USEC,2000)
        self.put(DIAL,1)
        self.put(MODE,2)
        bypass()  # Switching back, same ISO but fixed shutter and aperture.
        self.put(ISO,0)
        self.put(SET_ISO,0)
        bypass()  # Old fixed program must not become an auto-ISO range.
        self.capture_line(1,6)
        self.put(DIAL,3)
        self.put(MODE,4)
        bypass()  # S must not reuse a P line.
        self.capture_line(4,6)
        self.put(DIAL,3)
        self.put(MODE,4)
        bypass()  # A fixed-iris S program must not admit a stale M line.
        self.capture_line(3,6)
        for dial in (1,2):
            self.put(DIAL,dial)
            self.put(MODE,dial+1)
            bypass()  # P/A must not reuse a short S line.
        self.capture_line(4,0)
        for dial in (1,2):
            self.put(DIAL,dial)
            self.put(MODE,dial+1)
            bypass()  # Auto ISO in both modes, but the old M line has fixed Tv.
        self.capture_line(4,0)
        self.start(8*Q)
        self.assertEqual(self.apply(),self.half(LINE))

    def test_incomplete_manual_program(self):
        self.install()
        self.capture_line(4,6)
        row=bytes(self.u.mem_read(LINE,20))
        for rows in (1,100):
            self.u.mem_write(LINE,row*rows+bytes(20))
            self.start(14*Q)
            self.assertEqual(self.apply(),14*Q)
            self.assertEqual(self.word(self.sym['preview_frames']),0)

    def test_guards_and_incomplete_rows(self):
        self.install()
        for addr,val in ((PAGE,0),(DIAL,2),(MODE,4),(MODE,1),(MODE,5),
                         (0xC1401123,1),(0xC140112D,0x31),(0xC1513908,1),(0xC15147C8,2),
                         (0xC15147C8,3),(0xC15147B4,1),(0xC15147B8,1),
                         (0xC15147C0,2),(0xC1514787,1),(STATE+0xE6,1),
                         (SETTINGS+0x10,1),(INPUT+0x74,1),(INPUT+0x78,0xDEADC0DE),
                         (SP-120+32,0),(SP-120+88,0),(SP-120+116,0),
                         (LINE+20,0),(LINE+26,0),(LINE+42,1),(LINE+46,0)):
            self.start(10*Q)
            prev=self.word(addr)
            self.put(addr,val)
            self.assertEqual(self.apply(),10*Q,hex(addr))
            self.put(addr,prev)
        for code in (0,1,2,10,11,12,30,32,35,37,0xffffffff):
            self.put(ISO,code)
            self.put(SET_ISO,code)
            self.start(10*Q)
            self.assertEqual(self.apply(),10*Q)
        self.assertEqual(self.word(self.sym['preview_frames']),0)

    def test_shutter_tables(self):
        self.install()
        for pc in (0x12D6E8,0x129954,0x1333E0):
            self.assertEqual(self.word(ALIAS+pc),self.sym['shutter_codes'])
        for pc in (0x129958,0x12D760,0x12F300):
            self.assertEqual(self.word(ALIAS+pc),self.sym['shutter_names'])
        tail=((0x861CFC,12100),(0x861D04,12140),(0x861D0C,12200),(0x134748,0x7fffffff))
        if 'still_limits_v' in self.sym:
            tail=((0x52A728,125),(0x52A72C,100),(0x52A730,80),(0x52A734,0xffffffff))
        for pc,v in ((0x12CF64,0xE351003C),(0x12D000,0xE351003B),(0x129848,0xE350003C),*tail):
            self.assertEqual(self.word(ALIAS+pc),v,hex(pc))

    def test_fast_shot(self):
        if 'still_limits_v' not in self.sym:self.skipTest('V48 and later')
        self.install()
        for idx,speed in enumerate((4000,8000,10000,12500),56):
            code=self.word(self.sym['shutter_codes']+4*idx)
            name=self.word(self.sym['shutter_names']+4*idx)
            self.assertEqual(bytes(self.u.mem_read(name,6)).split(b'\0')[0],str(speed).encode())
            us=self.word(ALIAS+0x52a614+4*code)
            self.native_programs(4,6,us=us)
            self.assertEqual(self.capture_controls(14000),(1000000//speed,400,40))


del _Base
if __name__=='__main__':
    unittest.main(verbosity=2)
