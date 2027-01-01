"""Run the linked playback UI, thumbnail decoder and Android sender on ARM."""
import io
import json
import ssl
import struct
import unittest
import zipfile

import numpy as np
from PIL import Image
import test_lut_page as v
from test_lut_page import FB, MSG, S, T
from test_mta_proto import ws_recv_text, ws_send_masked

PICK = 0x416cdb00 if 'sound_load' in S else 0x41624600
CURSOR, LOCAL, TOTAL = 0xc14093c4, 0xc14093e8, 0xc1409408
FOLDER, CURRENT = 0xc14038d4, 0xc144b938
STATUS = S['mta_st']
SELECT, ACCEPT, RECV, SEND, CLOSE = 0x42dad8, 0x42d340, 0x42d8ac, 0x42dc30, 0x42d494


class LoopbackPhone:
    """In-memory TLS client. The camera end runs the actual linked ARM code."""
    def __init__(self, request):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # Only the simulator's self-signed fixture, no network connections.
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers('ECDHE-ECDSA-AES128-GCM-SHA256')
        self.rx, self.tx = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = ctx.wrap_bio(self.rx, self.tx, server_hostname='localhost')
        self.request = request
        self.pump()

    def pump(self):
        if self.request:
            try:
                self.tls.do_handshake()
            except ssl.SSLWantReadError:
                return
            self.sendall(self.request)
            self.request = None

    def sendall(self, data):
        assert self.tls.write(data) == len(data)

    def recv(self, size):
        return self.tls.read(size)


@unittest.skipUnless('share_tick' in S, 'V60 batch sharing')
class Picker(unittest.TestCase):
    init, put, word, call = v.Page.init, v.Page.put, v.Page.word, v.Page.call
    reg, val, attach, ret = v.Page.reg, v.Page.val, v.Page.attach, v.Page.ret
    on_call = v.Page.on_call

    def setUp(self):
        self.init()
        self.put(S['g_orig_global_msg'], 0)
        self.u.mem_map(0x5fd76000, 4096)
        self.sd, self.handles = {}, {}
        self.reads, self.scans, self.wire = [], [], bytearray()
        self.paths = []
        self.max_read = 8192
        self.reject_job = False
        self.wifi = 0
        self.net = False
        self.noops = (0x160b510, 0xf6df0, S['dev_wifi_force_stop'], S['mta_log_flush_sync'],
                      S['m1_wifi_is_stopping'], S['file_seek'])
        # Page.init may already have installed the three SD hooks for M1LUT.BIN.
        if self.offset is None:
            for name in ('file_read', 'file_size', 'file_close'):
                self.attach(S[name])
        for pc in (*self.noops, 0x51e28, 0x15fb60, 0x160b500, 0xf6d2c, 0x2bff0, S['mta_tls_write']):
            self.attach(pc)

    def service(self, u, pc, n, data):
        if not hasattr(self, 'sd'):
            return v.Page.service(self, u, pc, n, data)
        r = self.reg
        if pc in self.noops:
            return self.ret(0)
        if pc == S['m1_wifi_state']:
            return self.ret(self.wifi)
        if self.net:
            if pc == S['mta_tls_write']:
                if self.fail_send:
                    return self.ret(0xffffffff)
                return  # do not mock TLS in the transport tests
            if pc == S['m1_wifi_start_ap']:
                self.assertEqual(self.wifi, 0)
                self.wifi = 1
                return self.ret(1)
            if pc == S['m1_wifi_stop_ap']:
                self.assertEqual((self.val('g_worker_busy'),self.val('g_srv_fd'),self.val('g_ws_fd')), (0,0,0))
                self.wifi = 0
                return self.ret(0)
            if pc == S['offer']:
                self.offers.append((self.ms,r(0)))
                return self.ret(self.offer_rc & 0xffffffff)
            if pc == S['m1_tcp_listen']:
                self.listen += 1
                return self.ret(1)
            if pc == SELECT:
                self.assertEqual(self.wifi, 2)
                mask = r(1) or r(2)
                wanted = self.word(mask)
                self.polls += 1
                ready = (2 if self.incoming else 0) if r(1) else wanted
                for fd, phone in self.clients.items():
                    if phone and phone.tx.pending:
                        ready |= 1 << fd
                self.put(mask, wanted & ready)
                if not (wanted & ready):
                    self.ms += 50
                return self.ret(int(bool(wanted & ready)))
            if pc == ACCEPT:
                self.assertEqual(r(0),1)
                fd, phone = self.incoming.pop(0)
                self.clients[fd] = phone
                return self.ret(fd)
            if pc == RECV:
                data = self.clients[r(0)].tx.read(min(r(2), 97))
                self.assertTrue(data, 'blocking recv without input')
                u.mem_write(r(1), data)
                return self.ret(len(data))
            if pc == SEND:
                phone = self.clients[r(0)]
                chunk = bytes(u.mem_read(r(1), min(r(2), 139)))
                phone.rx.write(chunk)
                phone.pump()
                return self.ret(len(chunk))
            if pc == CLOSE:
                self.closed.append(r(0))
                if r(0) != 1:
                    del self.clients[r(0)]
                return self.ret(0)
        if pc == 0x51e28:
            self.assertEqual(r(0), 1)
            return self.ret((FB-0x40000000)//4)
        if pc == 0x160b500:
            self.page.append(r(1))
            return self.ret(0)
        if pc == 0x15fb60:
            u.mem_write(r(0), self.paths[self.word(CURRENT)][15:] + b'\0')
            return self.ret(0)
        if pc == 0xf6d2c:
            idx = self.word(CURSOR)
            self.assertEqual(r(0), idx)
            self.put(LOCAL, idx % 8)
            u.mem_write(FOLDER, self.paths[idx][6:14])
            return self.ret(0)
        if pc == 0x2bff0:
            idx = self.word(CURSOR)
            self.assertEqual(r(1), idx % 8)
            u.mem_write(r(0), self.paths[idx][15:].replace(b'.', b'') + bytes(9))
            return self.ret(0)
        if pc == S['file_job']:
            if self.reject_job:
                return self.ret(0xffffffff)
            self.jobs.append((r(0), bytes(u.mem_read(r(1), r(2)))))
            return self.ret(0)
        if pc == S['file_open']:
            path = bytes(u.mem_read(r(1), 28)).split(b'\0')[0]
            if path not in self.sd:
                return self.ret(0xffffffff)
            self.assertNotIn(r(0), self.handles)
            self.handles[r(0)] = (path, 0)
            return self.ret(0)
        if pc == S['file_close']:
            del self.handles[r(0)]
            return self.ret(0)
        if pc == S['file_size']:
            return self.ret(len(self.sd[self.handles[r(0)][0]]))
        if pc == S['file_read']:
            path, pos = self.handles[r(0)]
            if pos and path == getattr(self, 'short_thumb', None):
                self.assertEqual(self.word(r(0)+12), 0)
                self.short_seen = True
                return self.ret(0)
            if not pos:
                pos = self.word(r(0)+4)
            self.assertEqual(r(1), 0x41622600)
            self.assertLessEqual(r(2), 8192)
            self.reads.append((path, pos, r(2), len(self.wire)))
            chunk = self.sd[path][pos:pos+min(r(2), self.max_read)]
            u.mem_write(r(1), chunk)
            self.put(r(0)+12, len(chunk))
            self.handles[r(0)] = (path, pos+len(chunk))
            return self.ret(0)
        if pc == S['mta_tls_write']:
            self.wire.extend(u.mem_read(r(1), r(2)))
            return self.ret(r(2))
        if pc == S['m1_ble_scan']:
            self.scans.append(r(0))
            u.mem_write(S['g_devs'], struct.pack('<6sBbBBBB8s32s', b'123456', 0, -50, 0, 1, 1, 140, b'ab0d', b'Magic'))
            return self.ret(1)
        return v.Page.service(self, u, pc, n, data)

    def enter(self, count=16, current=None, pictures=False):
        self.attach(S['m1_ble_scan'])
        self.paths = [f'\\DCIM\\{100+i//8}MEDIA\\P{i%8+1:07}.JPG'.encode() for i in range(count)]
        for i, path in enumerate(self.paths):
            thumb = b''
            if pictures:
                buf = io.BytesIO()
                T.fixture().resize((160,120)).rotate(90*(i%4)).save(buf, 'JPEG', quality=80, subsampling=i%3)
                thumb = bytes(0x4000) + buf.getvalue()
            self.sd[path] = thumb + b'\xff\xd9Live\x00' + bytes([i])*500
        current = count-1 if current is None else current
        self.put(CURRENT, current); self.put(TOTAL, count); self.put(CURSOR, current)
        self.u.mem_write(FOLDER, self.paths[current][6:14])
        self.put(v.PANEL, 0x0a00)
        self.put(MSG+8, 0x400d6)
        self.call(S['ext_global_msg'], 0, MSG)
        self.assertEqual(self.page, [0x4004])
        self.put(v.PANEL, 0x4004)
        self.call(S['ext_4004_enter'])
        self.assertEqual(self.val('g_pb_mode'), 1)

    def event(self, event, x=0, y=0, delta=0):
        self.put(MSG+8, event); self.put(MSG+64, delta & 0xffffffff); self.put(MSG+68, x | (y << 16))
        self.call(S['ext_4004_msg'], 0, MSG)

    def tap(self, x, y):
        self.ms += 400
        self.event(0x400d0, x, y); self.event(0x400d1, x, y)

    def run_job(self):
        fn, buf = self.jobs.pop(0)
        self.u.mem_write(MSG+512, buf)
        if self.net and self.val('g_pending_fd'):
            # A full ARM TLS handshake exceeds the normal GUI instruction budget.
            self.u.reg_write(v.UC_ARM_REG_R0, MSG+512)
            self.u.reg_write(T.UC_ARM_REG_SP, T.SP)
            self.u.reg_write(v.UC_ARM_REG_LR, T.RET)
            self.u.emu_start(fn, T.RET, count=250_000_000)
            self.assertEqual(self.u.reg_read(v.UC_ARM_REG_PC), T.RET)
            self.assertEqual(self.u.reg_read(T.UC_ARM_REG_SP), T.SP)
        else:
            self.call(fn, MSG+512)
        self.assertFalse(self.handles)

    def begin_radio(self, batch=False):
        self.enter()
        self.net = True
        self.noops += (S['dev_diag_tick'],)
        self.clients, self.incoming, self.closed, self.offers = {}, [], [], []
        self.offer_rc = self.listen = self.polls = 0
        self.fail_send = False
        for addr in (S['dev_diag_tick'],S['m1_wifi_start_ap'],S['m1_wifi_stop_ap'],S['offer'],
                     S['m1_tcp_listen'],SELECT,ACCEPT,RECV,SEND,CLOSE):
            self.attach(addr)
        if batch:
            self.tap(490,390); self.load()
            self.tap(80,120); self.tap(260,120); self.tap(580,430)
        else:
            self.tap(319,390)
        self.run_job(); self.tap(150,150); self.run_job()
        self.assertEqual(self.word(STATUS), 2)
        self.put(0xc0a02100,0)
        self.tick()
        self.assertEqual((self.wifi,self.word(STATUS)), (1,3))

    def tick(self, elapsed=100):
        self.ms += elapsed
        self.call(S['mta_tick'],0)
        self.assertLessEqual(len(self.jobs),1)
        if self.jobs:
            self.run_job()

    def radio_ready(self):
        self.put(0xc0a02100,1)
        self.u.mem_write(0x5fd76de8,struct.pack('<6I',0,1,0x1001,0,0x50325021,0x50325021))

    def listen_for_phone(self, batch=False):
        self.begin_radio(batch)
        start = self.ms
        self.tick(333)
        self.radio_ready(); self.tick(301)
        self.assertFalse(self.offers)
        self.tick(466)
        self.assertEqual(self.offers, [(start+1100,0)])
        self.tick()
        self.assertEqual((self.listen,self.polls,self.word(STATUS)), (1,0,4))

    def join(self):
        self.wifi = 2
        self.tick()
        self.assertEqual(self.call(S['mta_requested']),0)

    def negotiate(self, batch=False):
        self.listen_for_phone(batch); self.join()
        ws = LoopbackPhone(b'GET /websocket HTTP/1.1\r\nUpgrade: websocket\r\n'
                           b'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n')
        self.incoming.append((6,ws)); self.tick(); self.tick()
        self.assertEqual(self.val('g_ws_stage'),1)
        self.assertIn(b'101 Switching Protocols', ws.recv(1024))
        self.assertTrue(ws_recv_text(ws).startswith('action:0:versionNegotiation?'))
        ws_send_masked(ws, 'ack:0:versionNegotiation?{"version":1}')
        return ws

    def test_phone_request_and_download(self):
        ws = self.negotiate(batch=True)
        self.tick()
        self.assertEqual(self.call(S['mta_requested']),1)
        action, data = ws_recv_text(ws).split('?',1)
        self.assertEqual(action,'action:1:sendRequest')
        msg = json.loads(data)
        self.assertEqual((msg['fileCount'], msg['totalSize']), (2, sum(len(self.sd[p]) for p in self.selected())))
        ws_send_masked(ws, 'ack:1:sendRequest'); self.tick()
        ws.sendall(b'\x89\x80\x01\x02\x03\x04')
        self.tick()
        self.assertEqual(ws.recv(2), b'\x8a\0')
        self.assertEqual(self.word(STATUS), 4)
        dl = LoopbackPhone(b'GET /download?taskId=1001 HTTP/1.1\r\n\r\n')
        self.incoming.append((7,dl)); self.tick(); self.tick()
        self.assertEqual(self.val('g_ws_stage'),3)
        response = b''.join(iter(lambda: dl.recv(8192), b''))
        with zipfile.ZipFile(io.BytesIO(response.split(b'\r\n\r\n',1)[1])) as z:
            self.assertEqual([z.read(k) for k in z.namelist()], [self.sd[p] for p in self.selected()])
        ws_send_masked(ws, 'action:0:status?{"type":1}'); self.tick(); self.tick()
        self.assertEqual((self.word(STATUS),self.closed,self.wifi), (5,[7,6,1],0))

    def test_unsent_request(self):
        self.negotiate()
        self.fail_send = True
        self.tick(); self.tick()
        self.assertEqual((self.call(S['mta_requested']),self.word(STATUS),self.closed,self.wifi),(0,6,[6,1],0))

    def test_join_timeout_and_retry(self):
        self.listen_for_phone(batch=True)
        wanted = self.selected()
        for _ in range(250): self.tick()
        self.assertEqual((len(self.offers),self.polls,self.word(STATUS),self.closed), (3,0,6,[1]))
        self.tick(); self.tap(330,315); self.run_job()
        self.assertEqual((self.word(STATUS),self.selected()),(2,wanted))

    def test_no_channel_or_failed_offer(self):
        self.begin_radio()
        self.tick(1200)
        self.radio_ready(); self.put(0x5fd76df0, 0)
        self.tick(3800); self.tick()
        self.assertEqual((self.offers,self.word(STATUS),self.wifi), ([],6,0))
        self.tap(330,315); self.run_job(); self.tick()
        self.offer_rc = -21
        self.radio_ready(); self.tick(1100); self.tick()
        self.assertEqual((self.listen,self.word(STATUS),self.wifi), (0,6,0))

    def test_stalled_tls(self):
        self.listen_for_phone(); self.join()
        self.incoming.append((6,None))
        self.tick()
        self.assertEqual((self.val('g_pending_fd'),self.val('g_worker_busy')), (7,0))
        for _ in range(10):
            self.tick()
            self.assertEqual((self.word(STATUS),self.val('g_worker_busy')), (4,0))
        self.tick(3500); self.tick()
        self.assertEqual((self.word(STATUS),self.closed,self.wifi), (6,[6,1],0))

    def test_late_join_and_partial_tls(self):
        self.listen_for_phone(); self.tick(19000); self.join()
        self.assertEqual(self.word(STATUS),4)
        phone = LoopbackPhone(b'')
        phone.tx.write(b'\x16\x03')
        self.incoming.append((6,phone))
        self.tick()
        start = self.ms
        self.tick(); self.tick()
        self.assertEqual((self.word(STATUS),self.closed,self.wifi), (6,[6,1],0))
        self.assertLessEqual(self.ms-start,5200)

    def test_cancel_pending_connection(self):
        self.listen_for_phone(); self.join()
        self.incoming.append((6,None)); self.tick()
        self.tap(550,85)
        self.assertEqual((self.word(STATUS),self.wifi), (6,2))
        self.run_job(); self.tick()
        self.assertEqual((self.closed,self.wifi,self.val('g_worker_busy')), ([6,1],0,0))

    def test_rescan_during_worker(self):
        self.listen_for_phone(); self.join()
        self.call(S['mta_tick'],0)
        self.assertEqual(self.val('g_worker_busy'),1)
        self.tap(90,430)
        self.assertEqual((self.wifi, self.closed), (2,[]))
        self.run_job(); self.tick()
        self.assertEqual((self.wifi,self.closed,self.scans), (0,[1],[0,4000]))

    def load(self):
        for _ in range(6):
            if not self.jobs:
                break
            self.run_job()
            self.call(S['share_tick'])
        self.assertFalse(self.jobs)
        self.draw()

    def draw(self, name=None):
        self.call(S['ext_4004_draw'], 15)
        if name:
            out = v.OUT/'preview'; out.mkdir(exist_ok=True)
            pix = np.frombuffer(self.u.mem_read(FB, T.N), np.uint8).reshape(480,720)
            Image.fromarray(T.palette()[pix]).save(out/name)

    def selected(self):
        return [bytes(self.u.mem_read(PICK+32+28*i, 28)).rstrip(b'\0') for i in range(self.word(PICK+8))]

    def test_thumbs_and_zip(self):
        self.enter(pictures=True)
        self.draw('chooser.png')
        self.tap(488,390); self.load()
        self.assertEqual(self.u.mem_read(PICK+536,8), b'\1'*8)
        self.assertEqual(self.word(CURSOR), 15)
        self.assertEqual(self.u.mem_read(FOLDER,8), b'101MEDIA')
        self.tap(90,120); self.tap(630,300); self.draw('multi.png')
        self.tap(630,300); self.tap(390,430); self.load(); self.tap(90,120)
        wanted = [self.paths[15], self.paths[7]]
        self.assertEqual(self.selected(), wanted)
        self.tap(580,430); self.run_job(); self.draw('phone.png')
        self.assertEqual(self.scans,[0])
        self.tap(320,150); self.run_job()
        size = sum(len(self.sd[path]) for path in wanted)
        self.assertEqual((self.word(STATUS),self.word(STATUS+20),self.word(STATUS+24)), (2,size,2))
        self.reads.clear(); self.max_read=3101
        self.assertEqual(self.call(S['mta_http_send_zip'], 0, 2), 0)
        self.assertEqual(self.word(STATUS+16), size)
        self.assertFalse(self.handles)
        self.assertEqual(max(e[2] for e in self.reads), 8192)
        self.assertGreater(next(e[3] for e in self.reads if e[0]==wanted[1]), len(self.sd[wanted[0]]))
        head, raw = self.wire.split(b'\r\n\r\n', 1)
        self.assertIn(b'Content-Length: '+str(len(raw)).encode(),head)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.namelist(),['0/P0000008.JPG','1/P0000008.JPG'])
            self.assertEqual([z.read(k) for k in z.namelist()], [self.sd[path] for path in wanted])
        self.tap(360,430); self.load()
        self.assertEqual(self.selected(), wanted)
        self.tap(660,30); self.tap(580,430)
        self.assertEqual((self.selected(),self.val('g_pb_mode')), ([],4))

    def test_bad_thumbnails_leave_other_tiles_intact(self):
        self.enter(count=8, pictures=True)
        self.short_thumb = self.paths[7]
        self.short_seen = False
        self.max_read = 1024
        for i, data in enumerate((b'\xff\xd8\xff\xc0\x00\x02', b'\xff\xd8\xff\xdd\x00\x02', b'')):
            self.sd[self.paths[6-i]] = bytes(0x4000) + data
        self.tap(488,390); self.load()
        self.assertTrue(self.short_seen)
        self.assertEqual(self.u.mem_read(PICK+536,8), bytes(4)+b'\1'*4)
        self.assertFalse(self.handles)

    def test_limit_swipes_and_exit(self):
        self.enter(19, 9)
        self.tap(490,390)
        self.assertEqual(self.word(PICK),1)
        self.event(0x200c1, delta=-1)
        self.tap(80,120)
        self.assertEqual(self.selected(),[])
        self.load()
        self.event(0x400d0,80,120); self.event(0x400d8,69,120); self.event(0x400d1,69,120)
        self.assertEqual((self.word(PICK),self.selected()),(0,[self.paths[-1]]))
        self.tap(80,120)
        for i in range(8):
            self.tap(80+176*(i%4),120+166*(i//4))
        self.event(0x400d0,420,100); self.event(0x400d8,140,100); self.event(0x400d1,420,100)
        self.load()
        self.assertEqual(self.word(PICK),1)
        for x in (80,256,432): self.tap(x,120)
        self.assertEqual(self.selected(), self.paths[::-1][:10])
        self.tap(80,120); self.tap(432,120)
        self.assertEqual(self.selected(), self.paths[::-1][:8]+[self.paths[9],self.paths[8]])
        self.event(0x200c1, delta=1); self.call(S['ext_4004_exit']); self.run_job()
        self.draw()
        self.assertEqual((self.val('g_pb_mode'),self.selected(),self.word(PICK+24)), (0,[],0))

    def test_missing_file_and_retry(self):
        self.enter(3); self.paths[1]=self.paths[1][:-3]+b'MP4'
        self.reject_job=True; self.tap(488,390)
        self.assertEqual(self.word(PICK+24),0)
        self.reject_job=False; self.call(S['share_tick']); self.load()
        self.assertEqual(self.word(PICK+12),3)
        for x in (80,256,432,608): self.tap(x,120)
        self.assertEqual(self.selected(), [self.paths[2], self.paths[0]])
        self.tap(580,430); self.run_job(); self.tap(120,430); self.run_job()
        self.assertEqual(self.scans,[0,4000])
        del self.sd[self.paths[0]]
        self.tap(100,150); self.run_job()
        self.assertEqual((self.word(STATUS),self.word(STATUS+24)),(6,0))
        self.sd[self.paths[0]]=b'restored'
        self.tap(330,315); self.run_job()
        self.assertEqual((self.word(STATUS),self.word(STATUS+24)),(2,2))

    def test_single_photo(self):
        self.enter(16,2); self.tap(319,390); self.run_job()
        self.tap(150,150); self.run_job()
        self.assertEqual(self.word(STATUS+24),1)
        self.assertEqual(self.u.mem_read(S['g_files'],28),self.paths[2]+b'\0')

    def test_scan_duration(self):
        for a in (0xc1559dc0,0xc1559f28,0xc1559eb4): self.put(a,1)
        for a in (0xc145070c,0xc1450710): self.put(a,0xc145070c)
        def radio(u,pc,n,data):
            if pc == 0x1b2474:
                self.ms += self.reg(0)
                if found and self.ms>=500:
                    self.put(S['g_scan_cnt'],1);u.mem_write(S['g_devs']+9,b'\1')
            self.ret(0)
        for a in (0x1b07dc,0x1b0860,0x1b2474,S['safe_me_hci']):
            self.u.hook_add(v.UC_HOOK_CODE,radio,begin=a,end=a)
        for duration,found,expected in [(0,True,1150),(4000,True,4550),(0,False,4550)]:
            self.ms=0
            self.assertEqual(self.call(S['m1_ble_scan'],duration,MSG+1024),int(found))
            self.assertEqual(self.ms,expected)
            self.assertEqual(self.word(0xc145070c),0xc145070c)
