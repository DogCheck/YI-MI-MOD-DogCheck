"""Read M1 status over Wi-Fi, or summarize a saved EXT.LOG offline."""
import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

FIELDS = ('page_ptr lut input_count key0 key1 key2 key3 shutter_ms drawer dial plane '
          'peak_on peak_state frames marks cost_ms wait_ms flushed_offset progress0 progress1').split()
SNAPSHOT = re.compile(r'(V(?:3[2-9]|4[0-6]|5[34579]))(?: (.*))?')
BOOT = 'BOOT [1] EXT_BEGIN'


def records(text):
    # The SD log is appended across boots, sometimes after an incomplete line.
    for number, line in enumerate(text.splitlines(), 1):
        for part in re.split(r'(?<=.)(?=\[\d+\] BOOT \[1\] EXT_BEGIN)', line):
            match = re.fullmatch(r'\[([0-9]{1,10})\] (.*)', part)
            if match:
                yield number, int(match[1]), match[2]


def analyze(text):
    rows, sessions = [], []
    for number, ms, body in records(text):
        if body.startswith(BOOT) or not sessions or ms < sessions[-1]['last_ms']:
            reason = 'boot' if body.startswith(BOOT) else 'clock_reset' if sessions else 'fragment'
            sessions.append(dict(session=len(sessions)+1, start=reason, first_ms=ms,
                                 snapshots=0, invalid_lines=[], last_snapshot=None))
        session = sessions[-1]
        session['last_ms'] = ms
        snapshot = SNAPSHOT.fullmatch(body)
        if not snapshot:
            continue
        data = snapshot[2] or ''
        if not re.fullmatch(r'(?:0x[0-9A-Fa-f]{8}){20}', data):
            session['invalid_lines'].append(number)
            continue
        row = dict(zip(FIELDS, (int(x, 16) for x in data.split('0x')[1:])))
        n = row['input_count']
        keys = [row.pop(f'key{i}') for i in range(4)]
        row['inputs'] = [hex(keys[i % 4]) for i in range(max(0, n-4), n)]
        row['page_ptr'] = hex(row['page_ptr'])
        row = dict(session=session['session'], ms=ms, version=snapshot[1], **row)
        session['snapshots'] += 1
        session['last_snapshot'] = row
        rows.append(row)
    return sessions, rows


def decode(text):
    yield from analyze(text)[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', type=Path, help='Summarize a local EXT.LOG without connecting to the camera')
    args = parser.parse_args()
    if args.file:
        sessions, _ = analyze(args.file.read_text(encoding='utf-8-sig', errors='replace'))
        print(json.dumps(sessions, indent=2))
        return
    out = Path('M1_logs') / datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    out.mkdir(parents=True)
    print(out.resolve())
    client = build_opener(ProxyHandler({}))
    for key in ('lut', 'sp', 'status', 'errorlog', 'sdlog', 'extlog'):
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
            sessions, rows = analyze(text)
            (out / (key + '.json')).write_text(json.dumps(rows, indent=2))
            (out / (key + '_sessions.json')).write_text(json.dumps(sessions, indent=2))
        if key == 'errorlog' and '== M1 ERROR ==' in text:
            print(text.rsplit('== M1 ERROR ==', 1)[1][:480])


if __name__ == '__main__':
    main()
