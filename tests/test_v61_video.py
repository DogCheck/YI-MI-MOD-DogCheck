"""Offline V61 recording profiles. M1_VIDEO_IMAGE and M1_PEAK_BUILD required.

Observe still/movie sensor window requests and native ISP and encoder setup.
The model has no optics. PyAV supplies synthetic AVC/AAC to the ARM MP4
writers and checks a remuxed file, not physical field of view or bitrate.
"""
import gc
import io
import json
import os
from pathlib import Path
import struct
import unittest

import numpy as np
import test_tncs_fhd as t

BUILD = Path(os.getenv('M1_PEAK_BUILD', '.'))
IMAGE = os.getenv('M1_VIDEO_IMAGE')
CONSUMED = 0xc159d0cc
START = b'\0\0\0\1'


def sample(w, h, fps=30):
    import av
    dst = io.BytesIO()
    with av.open(dst, 'w', format='mp4') as output:
        video = output.add_stream('libx264', rate=fps)
        ctx = video.cctx
        ctx.width, ctx.height, ctx.pix_fmt = w, h, 'yuv420p'
        ctx.options = dict(profile='baseline', tune='zerolatency', preset='ultrafast')
        audio = output.add_stream('aac', rate=48000)
        output.start_encoding()
        header = ctx.extradata
        assert header[-8:-4] == START and header[-4] & 31 == 8
        raw = np.full((h*3//2, w), 128, np.uint8)
        raw[:h] = ((np.arange(w)//32*19 + np.arange(h)[:,None]//16*7) % 213+20).astype(np.uint8)
        frame = av.VideoFrame.from_ndarray(raw, format='yuv420p')
        frame.pts = 0
        for packet in video.encode(frame)+video.encode():
            output.mux(packet)
        pcm = av.AudioFrame.from_ndarray(np.zeros((2, 48000//fps), np.float32), format='fltp', layout='stereo')
        pcm.sample_rate = 48000
        pcm.pts = 0
        for packet in audio.encode(pcm)+audio.encode():
            output.mux(packet)
    return header, dst.getvalue()


def remux(src, track, entry):
    # The fixture uses moov after mdat. Preserve the original video timestamps,
    # sample offsets, compressed packets and audio track, replacing only the
    # ARM writer's tkhd dimensions and video sample entry (including avcC).
    assert src.index(b'mdat') < src.index(b'moov')
    def boxes(buf, video=False):
        pos = 0
        while pos < len(buf):
            n, name = struct.unpack_from('>I4s', buf, pos)
            assert 8 <= n <= len(buf)-pos
            data = buf[pos+8:pos+n]
            pos += n
            if name in (b'moov', b'trak', b'mdia', b'minf', b'stbl'):
                data = b''.join(boxes(data, b'vide' in data if name == b'trak' else video))
            elif name == b'tkhd' and video:
                data = data[:-8]+track[-8:]
            elif name == b'stsd' and video:
                assert data[4:8] == START and data[12:16] == b'avc1'
                data = data[:8]+entry
            yield struct.pack('>I4s', len(data)+8, name)+data
    return b''.join(boxes(src))


@unittest.skipUnless(IMAGE, 'requires V61-CAnyLens-4K100 firmware')
class Video(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.symbols = json.loads((BUILD/'symbols.json').read_bytes())
        cls.module = (BUILD/'M1PLUS.BIN').read_bytes()

    def boot(self, card='exfat'):
        c = t.boot(Path(IMAGE), self.module, card)
        self.assertEqual(c.r32(self.symbols['movie_available']), 1)
        self.assertEqual(c.r32(self.symbols['movie_flags']), 0)
        for pc, word in ((0x331608,0xe1d599bc), (0x331e94,0xe1d6a6b8), (0x332d58,0xeb031586)):
            self.assertEqual(c.r32(pc), word)
        self.assertTrue({'movie_header','movie_track','movie_avc','movie_width'}.isdisjoint(self.symbols))
        return c

    def test_profiles(self):
        for card in ('exfat', 'fat32'):
            c = self.boot(card)
            desc, cap = c.alloc(0x500), c.alloc(8)
            for low in (False, True, False):
                if low != bool(c.r32(self.symbols['movie_flags']) & 1):
                    c.call_gui(self.symbols['backup_tap'], 3)
                for k in t.MODES:
                    with self.subTest(card=card, low=low, mode=k):
                        rate = t.configure(c, k, desc, original=low, uhd=True)
                        t.check_capacity(c, k, cap, rate)
                        self.assertFalse(c.errors)
            for busy in (0xc1401123, 0xc14098a0, 0xc15147c8):
                c.w8(busy, 1)
                c.call_gui(self.symbols['backup_tap'], 3)
                self.assertEqual(c.r32(self.symbols['movie_flags']), 0)
                c.w8(busy, 0)
            del c
            gc.collect()

    def test_encoder_config(self):
        for k in (0, 5, 6, 7):
            for low in (False, True):
                with self.subTest(low=low, mode=k):
                    c = self.boot()
                    if low:
                        c.call_gui(self.symbols['backup_tap'], 3)
                    rate = t.configure(c, k, c.alloc(0x500), original=low, uhd=True)
                    received = []
                    def capture(m):
                        received.append(m.r32(m.r[1]+8))
                        m.r[0] = 0
                        return True
                    c.skip(0x40cba0, 'encoder device init', ret=0)
                    c.hooks[0x40d130] = capture
                    self.assertEqual(c.call_gui(0x32ce4c, t.CONTROL, limit=500), 0)
                    self.assertEqual(received, [rate])
                    self.assertFalse(c.errors)
                    del c
                    gc.collect()

    def writer(self, c, header, w, h):
        buf, ctx, out = c.alloc(1024), c.alloc(0x500), c.alloc(1024)
        c.write_bytes(buf, header+START+b'\x65\x88\x84\x44'+START+b'\x41\x99')
        c.w32(0xc15b2d18, buf)
        c.w32(0xc15b2d24, 0)
        c.w32(0xc15b2d28, 1)
        self.assertEqual(c.call_gui(0x332d08, 0, buf), 0)
        self.assertEqual(c.r32(CONSUMED), len(header))
        self.assertEqual(bytes(c.read_bytes(buf, len(header))), header)
        self.assertEqual(c.r32(t.CONTROL+0x50), h << 16 | w)
        c.w32(ctx+0x12c, h << 16 | w)
        def write(fn):
            # call_gui supplies r0..r3. Pass the output pointer and track ID
            # as the two stack words expected by both MP4 callbacks.
            thunk = c.block(0xe92d4010, 0xe59f4014, 0xe3a0c001, 0xe92d1010,
                            0xe59fc00c, 0xe12fff3c, 0xe28dd008, 0xe8bd8010, out, fn)
            end = c.call_gui(thunk, 0, ctx, 0, 0)
            self.assertTrue(out < end < out+1024)
            return bytes(c.read_bytes(out, end-out))
        track, entry = write(0x3315e4), write(0x331e6c)[8:]
        self.assertEqual(struct.unpack_from('>I4s', entry), (len(entry), b'avc1'))
        self.assertEqual(struct.unpack_from('>I4s', entry, 86), (len(entry)-86, b'avcC'))
        self.assertEqual(entry[-4:], header[-4:])
        self.assertEqual(c.r32(ctx+0x12c), h << 16 | w)
        self.assertFalse(c.errors)
        return track, entry

    def check_mp4(self, c, k, w, h):
        import av
        fps = {1:30, 2:60, 3:24}[t.MODES[k][1]]
        head, original = sample(w, h, fps)
        with av.open(io.BytesIO(original)) as inp:
            pixels = next(inp.decode(video=0)).to_ndarray(format='yuv420p')
        track, entry = self.writer(c, head, w, h)
        self.assertEqual(struct.unpack_from('>2I', track, -8), (w << 16, h << 16))
        self.assertEqual(struct.unpack_from('>2H', entry, 32), (w, h))
        data = remux(original, track, entry)
        with av.open(io.BytesIO(data)) as inp:
            frame = next(inp.decode(video=0))
            self.assertEqual((frame.width, frame.height), (w, h))
            self.assertEqual(inp.streams.video[0].average_rate, fps)
            np.testing.assert_array_equal(frame.to_ndarray(format='yuv420p'), pixels)
        with av.open(io.BytesIO(data)) as inp:
            audio_samples = sum(f.samples for f in inp.decode(audio=0))
            self.assertGreater(audio_samples, 0)
        return dict(menu=k, fps=fps, coded=[w,h], decoded=[frame.width,frame.height],
                    all_pixels_equal=True, audio_samples=audio_samples)

    @staticmethod
    def observe_windows(c):
        requests = []
        def seen(m):
            p = m.r[0]
            requests.append((m.r32(p), [m.r16(p+i) for i in (4,6,8,10)]))
        assert 0x242a0c not in c.code_hooks
        c.code_hooks[0x242a0c] = seen
        return requests

    def still_reference(self):
        import camera
        c = camera.Camera(file=str(IMAGE), card='exfat', verbose=False)
        c.boot();c.settings();c.card_in();c.liveview();c.run(900)
        windows = self.observe_windows(c)
        c.gui(0x7d09c, c.block(0,0,0))
        c.run(700)
        c.gui(0x7d14c, c.block(0,0,0,0))
        c.after(150, lambda m: m.gui(0x7d198, m.block(0,0,0,0)))
        c.run(4800)
        self.assertFalse(c.errors)
        self.assertGreater(c.photo_jobs, 0)
        self.assertEqual(windows, [(0,[100,5300,51,3953])])
        return windows[0][1]

    def check_mode(self, c, k, eis_off):
        fmt, fps, sub = t.MODES[k][:3]
        self.assertEqual((c.call_gui(0x15728c,0x66),c.call_gui(0x15728c,7)), (k,eis_off))
        self.assertEqual((c.r32(0xc14010ac), c.r32(t.FPS), c.r8(t.SUB)), (fmt,fps,sub))
        self.assertEqual(c.r8(0xc14c7d42), 1-eis_off)
        self.assertFalse(c.errors)

    def start(self, k, eis_off):
        c = t.boot(Path(IMAGE), None)
        for prop, value in ((0x66,k), (7,eis_off)):
            c.call_gui(0x15db34, prop, value, 0)
        c.run(120)
        self.check_mode(c, k, eis_off)
        # Use the photo-to-movie handler. Do not call configure(): it would
        # rewrite the menu value and hide a broken mode change.
        c.call_gui(0x13dc3c, 1, limit=1000)
        c.run(120)
        self.check_mode(c, k, eis_off)
        c.w32(t.MODE, 1)
        c.w32(t.FREE, 4*t.GIB)
        c.w8(0xc1401123, 1)  # recording worker active, not monitor mode
        c.skip(0x9a7cc, 'pre-recording peripheral wait')
        profile, sensor = c.call_gui(0x9c32c), c.call_gui(0x9c348)
        windows = self.observe_windows(c)
        # Stop just after AcqMov, before the physical device waits.
        c.code_hooks[0x11b39c] = lambda m:m.r.__setitem__(15,0x11b46c)
        c.code_hooks[0x11b4dc] = lambda m:m.r.__setitem__(15,0x11b554)
        c.call_gui(0x11b478, limit=1500)
        self.assertEqual(c.r32(0xc09de054), profile)
        (slot, window), = windows
        self.assertEqual(c.r32(0x870d84+56*slot), sensor)
        self.assertEqual(c.r32(0x30100024), window[2]<<16 | window[3])
        isp, desc = c.alloc(0x300), c.alloc(0x500)
        self.assertEqual(c.call_gui(0x2e9a90, isp), 0)
        process = [c.r32(isp+i) for i in (0x48,0x4c)]
        w, h = [c.r32(isp+i) for i in (0x58,0x5c)]
        self.assertEqual(c.call_gui(0xfe9bc, desc), 1)
        self.assertEqual(c.call_gui(0x32c3f4, desc), 1)
        self.assertEqual(c.r32(t.CONTROL+0x50), h<<16 | w)
        rate = c.r32(t.CONTROL+0x34)
        self.assertEqual(rate, t.MODES[k][-1])
        self.assertFalse(c.errors)
        return dict(sensor=sensor, slot=slot, window=window, isp_profile=hex(profile),
                    processing=process, output=[w,h], target_kbps=rate, mp4=self.check_mp4(c,k,w,h))

    def test_native_readout(self):
        still = self.still_reference()
        cases = {}
        for name, k, dims in [('fhd',6,[1920,1080]), ('uhd',0,[3840,2160])]:
            cases[name] = self.start(k, 1)
            self.assertEqual(cases[name]['output'], dims)
            gc.collect()
            self.assertEqual(cases[name]['window'][:2], still[:2])
            self.assertLess(cases[name]['window'][3], still[3])
        rows = []
        gc.collect()
        c = self.boot()
        desc = c.alloc(0x500)
        for k, w, h in ((5,1920,1080), (6,1920,1080), (7,1920,1080), (0,3840,2160),
                        (8,1280,720), (9,1280,720), (10,1280,720)):
            t.configure(c, k, desc, uhd=True)
            rows.append(self.check_mp4(c,k,w,h))
        if os.getenv('M1_VIDEO_REPORT'):
            report = dict(scope=__doc__, firmware=t.tn.sha(Path(IMAGE).read_bytes()), module=t.tn.sha(self.module),
                          still_window=still, acquisition=cases, mp4=rows)
            Path(os.environ['M1_VIDEO_REPORT']).write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
