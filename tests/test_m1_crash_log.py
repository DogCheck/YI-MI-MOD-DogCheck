import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import m1_crash_log as log


def sample(ms, version='V57'):
    fields = [0xc09b8088, 2, 6, 5, 6, 3, 4, *range(7, 20)]
    return f'[{ms}] {version} ' + ''.join(f'0x{n:08X}' for n in fields)


class CrashLog(unittest.TestCase):
    def test_known_layout(self):
        for ver in ('V32', 'V46', 'V53', 'V54', 'V55', 'V57', 'V59'):
            row, = log.decode(sample(10000, ver))
            self.assertEqual(row['version'], ver)
            self.assertEqual(row['page_ptr'], '0xc09b8088')
            self.assertEqual(row['inputs'], ['0x3', '0x4', '0x5', '0x6'])
            self.assertEqual((row['frames'], row['progress1']), (13, 19))
        self.assertFalse(list(log.decode(sample(6000, 'V99'))))

    def test_truncated_append(self):
        text = ('0x0000\r\n' + sample(5000) + '\r\n' + sample(10000)[:-1] +
                '[2132] BOOT [1] EXT_BEGIN cpu2_rc=0\r\n[2500] BOOT [3] AUTHOR_READY\r\n' +
                sample(5010)[:-10])
        sessions, rows = log.analyze(text)
        self.assertEqual([s['start'] for s in sessions], ['fragment', 'boot'])
        self.assertEqual([s['invalid_lines'] for s in sessions], [[3], [5]])
        self.assertEqual(len(rows), 1)
        self.assertEqual(sessions[0]['last_snapshot']['ms'], 5000)
        self.assertIsNone(sessions[1]['last_snapshot'])

    def test_clock_discontinuity_and_boot(self):
        text = '\n'.join([sample(15000), '--- WRAP ---', sample(20000), sample(5000),
                          '[6000] BOOT [1] EXT_BEGIN', sample(11000)])
        sessions, rows = log.analyze(text)
        self.assertEqual([r['session'] for r in rows], [1, 1, 2, 3])
        self.assertEqual([s['start'] for s in sessions], ['fragment', 'clock_reset', 'boot'])

    def test_file_offline(self):
        with patch.object(sys, 'argv', ['log', '--file', 'EXT.LOG']), \
             patch.object(Path, 'read_text', return_value=sample(5001)), \
             patch.object(Path, 'mkdir') as mkdir, patch.object(log, 'build_opener') as connect, \
             patch.object(sys, 'stdout', new_callable=io.StringIO) as out:
            log.main()
            self.assertEqual(json.loads(out.getvalue())[0]['last_snapshot']['ms'], 5001)
            mkdir.assert_not_called()
            connect.assert_not_called()


if __name__ == '__main__':
    unittest.main()
