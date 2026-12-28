"""Read-only snapshot of an M1 connected over its Wi-Fi hotspot."""
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

FIELDS = ('page_ptr lut input_count key0 key1 key2 key3 shutter_ms drawer dial plane '
          'peak_on peak_state frames marks cost_ms wait_ms flushed_offset progress0 progress1').split()


def decode(text):
    for line in text.splitlines():
        match = re.fullmatch(r'\[(\d+)\] V(?:3[2-9]|40) ((?:0x[0-9A-Fa-f]{8}){20})', line)
        if not match:
            continue
        row = dict(zip(FIELDS, (int(x, 16) for x in match[2].split('0x')[1:])))
        n = row['input_count']
        keys = [row.pop(f'key{i}') for i in range(4)]
        row['inputs'] = [hex(keys[i % 4]) for i in range(max(0, n-4), n)]
        row['page_ptr'] = hex(row['page_ptr'])
        yield dict(ms=int(match[1]), **row)


def main():
    out = Path('M1_logs') / datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    out.mkdir(parents=True)
    print(out.resolve())
    client = build_opener(ProxyHandler({}))
    for key in ('errorlog', 'sdlog', 'extlog', 'lut', 'sp', 'status'):
        for attempt in range(3):
            try:
                with client.open('http://192.168.0.10/' + key, timeout=4) as response:
                    data = response.read(65536)
                if data.strip() not in (b'busy', b'unavailable'):
                    break
            except OSError as exc:
                data = str(exc).encode()
            time.sleep(.4)
        (out / (key + '.txt')).write_bytes(data)
        text = data.decode('utf8', 'replace')
        print(key, len(data), text[:120])
        if key in ('sdlog', 'extlog'):
            (out / (key + '.json')).write_text(json.dumps(list(decode(text)), indent=2))
        if key == 'errorlog' and '== M1 ERROR ==' in text:
            print(text.rsplit('== M1 ERROR ==', 1)[1][:480])


if __name__ == '__main__':
    main()
