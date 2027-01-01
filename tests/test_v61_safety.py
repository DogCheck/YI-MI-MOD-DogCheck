"""Run the linked ARM handlers with bounded, fault-injected file services."""
import base64
import json
import struct
import unittest

import test_lut_page as p
from test_lut_page import S, T


@unittest.skipUnless('ota_io_pending' in S and 'share_tick' in S, 'requires V61 compact build')
class Safety(unittest.TestCase):
    put, word, call, reg, val = p.Page.put, p.Page.word, p.Page.call, p.Page.reg, p.Page.val
    attach, ret = p.Page.attach, p.Page.ret

    def setUp(self):
        T.SoftPeak.setUp(self)
        self.jobs = []
        self.mode = 'reject'
        self.reads = []
        for name in ('file_size', 'file_read', 'file_close', 'file_seek', 'api_write'):
            self.attach(S[name])

    def service(self, u, pc, size, data):
        if not hasattr(self, 'jobs'):
            return T.SoftPeak.service(self, u, pc, size, data)
        if pc == S['file_job']:
            proc, arg = self.reg(0), self.word(self.reg(1))
            self.jobs.append((proc, arg))
            if self.mode == 'late':
                return self.ret(0)
            if self.mode == 'reject_commit' and proc == S['ota_io_worker']:
                self.put(S['ota_io_rc'], 1)
                self.put(S['ota_io_pending'], 0)
                return self.ret(0)
            return self.ret(0xffffffff)
        if pc == S['file_seek']:
            return self.ret(int(self.mode == 'bad_seek'))
        if hasattr(self, 'idx') and pc == S['file_read']:
            self.reads.append((self.reg(1), self.reg(2)))
            if self.mode == 'short_idx' and len(self.reads) == 2:
                return self.ret(0)  # no fresh length from the file service
        if self.mode in ('copy', 'short', 'bad_seek', 'bad_write', 'bad_close'):
            if pc == S['file_open']:
                return self.ret(0)
            if pc == S['file_size']:
                return self.ret(8192)
            if pc == S['file_read']:
                self.reads.append(self.reg(2))
                if self.mode != 'short' or len(self.reads) == 1:
                    self.put(self.reg(0)+12, self.reg(2))
                return self.ret(0)
            if pc == S['whole_file']:
                return self.ret(1)
            if pc == S['api_write']:
                self.put(self.reg(0)+12, self.reg(2) - int(self.mode == 'bad_write'))
                return self.ret(0)
            if pc == S['file_close']:
                return self.ret(int(self.mode == 'bad_close'))
        return p.Page.service(self, u, pc, size, data)

    def request(self, query=b'', path=b'/up'):
        self.response = None
        self.u.mem_write(0x1746000, path+b'\0'+query+b'\0')
        self.assertEqual(self.call(S['dev_http_request'], 73, 0x1746000), 1)
        return self.response

    def test_upload_bounds(self):
        self.assertEqual(self.request(b'o=0&d=YWJj'), b'ERR_RESET\n')
        self.assertEqual(self.request(b'reset=1'), b'OK RESET\n')
        for offset in (b'', b'-1', b'0x0', b'4294967296'):
            self.assertEqual(self.request(b'o='+offset+b'&d=YWJj'), b'ERR_CHUNK\n')
        for data in (b'', bytes(1025), bytes(1030)):
            self.assertEqual(self.request(b'o=0&d='+base64.b64encode(data)), b'ERR_CHUNK\n')
            self.assertEqual(self.val('ota_len'), 0)
        self.assertEqual(self.request(b'o=0&d='+base64.b64encode(bytes(1024))), b'OK\n')
        self.assertEqual(self.request(b'o=0&d=YWJj'), b'ERR_CHUNK\n')
        self.put(S['ota_len'], 0xfd000-2)
        self.assertEqual(self.request(b'o=%d&d=YWJj' % (0xfd000-2)), b'ERR_CHUNK\n')
        self.assertEqual(self.val('ota_len'), 0xfd000-2)
        self.assertFalse(self.jobs)

    def test_job_rejection(self):
        for mode, jobs in (('reject', 1), ('reject_commit', 2)):
            self.mode = mode
            self.jobs.clear()
            self.assertEqual(self.request(b'reset=1'), b'OK RESET\n')
            self.put(S['ota_len'], 64)
            self.assertEqual(self.request(b'commit=64'), b'ERR_WR\n')
            self.assertEqual(len(self.jobs), jobs)
            self.assertEqual((self.val('ota_st'), self.val('ota_io_pending')), (3, 0))

    def test_late_worker_keeps_ownership(self):
        self.mode = 'late'
        self.assertEqual(self.request(b'reset=1'), b'OK RESET\n')
        self.assertEqual(self.request(b'commit=0'), b'ERR_WR\n')
        self.assertEqual(self.val('ota_io_pending'), 1)
        self.assertEqual(self.request(b'reset=1'), b'ERR_BUSY\n')
        self.assertEqual(self.request(path=b'/sdlog'), b'busy\n')
        (proc, arg), = self.jobs
        self.put(0x1747000, arg)
        self.call(proc, 0x1747000)
        self.assertEqual(self.val('ota_io_pending'), 0)
        self.assertEqual(self.request(b'reset=1'), b'OK RESET\n')

    def test_copy_requires_complete_io(self):
        for mode in ('short', 'bad_seek', 'bad_write', 'bad_close', 'copy'):
            with self.subTest(mode=mode):
                self.mode = mode
                self.reads.clear()
                self.put(S['ota_commit_len'], 8192)
                self.put(S['ota_active'], 1)
                self.put(S['ota_st'], 1)
                self.call(S['ota_commit_tmp_worker'], 0)
                self.assertEqual(self.val('ota_st'), 2 if mode=='copy' else 3)
                self.assertEqual(self.val('ota_active'), 0)

    def test_large_index_and_short_read(self):
        self.idx = struct.pack('<II', 42, 1234) + bytes(131072-8)
        self.u.mem_write(0x1746000, b'\\M1LUT.IDX\0')
        # The top half of the 8 KiB file workspace ends at the V61 code tag.
        self.u.mem_write(0x41623600, b'\xa5'*4096)
        self.assertEqual(self.call(S['disk_key'], 42, 0x1746000), 1234)
        self.assertEqual(self.reads, [(0x41622600, 4096)]*32)
        self.assertEqual(self.u.mem_read(0x41623600, 4096), b'\xa5'*4096)
        self.reads.clear()
        self.mode = 'short_idx'
        self.assertEqual(self.call(S['disk_key'], 42, 0x1746000), 0)
        self.assertEqual(len(self.reads), 2)
        self.assertNotEqual(self.val('read_failed'), 0)

    def test_peak_last_cell(self):
        line, own = p.FB+640, 0x4164c660+5*4
        self.u.mem_write(line, b'\x18'*128)
        self.put(own, 0xfff00000)
        bad = []
        self.u.hook_add(T.uc.UC_HOOK_MEM_READ | T.uc.UC_HOOK_MEM_WRITE,
                        lambda u, op, addr, *args: bad.append(addr), begin=line+80, end=line+127)
        self.assertEqual(self.call(S['merge'], line, 5, 0xfff80000, 0x010101), 1)
        self.assertEqual(self.word(own), 1<<19)
        self.assertFalse(bad)

    def test_batch_table_bounds(self):
        self.assertEqual(self.call(S['mta_http_send_zip'], 0, 11), 0xfffffffe)
        self.assertFalse(self.reads)

    def test_message_number_bounds(self):
        self.u.mem_write(0x1746100, b'type\0')
        for number in (1, 2147483647, -2147483648, 2147483648, -2147483649, 4294967297):
            self.u.mem_write(0x1746000, b'{"type":%d}\0' % number)
            self.put(0x1746200, 77)
            result = self.call(S['mta_json_get_int'], 0x1746000, 0x1746100, 0x1746200)
            valid = -(1<<31) <= number < (1<<31)
            self.assertEqual(result == 0, valid)
            self.assertEqual(self.word(0x1746200), number & 0xffffffff if valid else 77)

    def test_status_long_counters(self):
        for addr in (0xc146184c, 0xc159c90c, 0xc159c8e4, 0xc140e8a8, 0xc140e894,
                     0xc14e10b4, 0xc159c7cc, 0xc1510e90, 0xc159c944, 0x21000148):
            self.put(addr, 0xffffffff)
        for name in ('g_uvc_tx_cnt', 'g_uvc_tx_ok', 'g_uvc_tx_len', 'g_uvc_last_frm'):
            self.put(S[name], 0xffffffff)
        self.put(S['g_uvc_tx_rc'], 0x80000000)
        result = json.loads(self.request(path=b'/status'))
        self.assertEqual((result['tx_rc'], result['ota_chunk']), (-2147483648, 1024))
        self.assertLess(len(self.response), 512)
