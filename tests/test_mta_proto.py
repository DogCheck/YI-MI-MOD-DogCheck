#!/usr/bin/env python3
"""Native PC interoperability test for src/mta/{mta_crypto,mta_tls,mta_proto}.c:
1. ECDH P-256 + AES-256-CTR DeviceInfo/P2pInfo encryption round-trip (matching est/mtapy).
2. Real Python ssl.SSLContext TLS 1.2 handshake with C mta_tls server (0xC02B).
3. Real RFC 6455 WebSocket upgrade + MTA versionNegotiation + sendRequest + status ACK.
4. Concurrent HTTPS download, fixed-length ZIP Store and full Live JPEG comparison.
Set M1_LIVE_JPG to the simulated file produced by test_mta_live.py for end-to-end coverage.
"""
import base64
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SENDER = 'aabbccddeeffa1b2'


def compile_server(exe):
    cmd = [
        sys.executable, "-m", "ziglang", "cc",
        "-O2", "-Wall", "-Wextra",
        os.path.join(ROOT, "tests", "mta_pc_test.c"),
        os.path.join(ROOT, "src", "mta", "mta_crypto.c"),
        os.path.join(ROOT, "src", "mta", "mta_tls.c"),
        os.path.join(ROOT, "src", "mta", "mta_proto.c"),
        "-lws2_32",
        "-o", exe,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("COMPILE STDOUT:\n", r.stdout)
        print("COMPILE STDERR:\n", r.stderr)
        sys.exit(1)
    print("Compiled native PC test server OK")


def ws_send_masked(sock, text):
    payload = text.encode("utf-8")
    mask = b"\x37\xfa\x21\x3d"
    hdr = bytearray([0x81])
    if len(payload) < 126:
        hdr.append(0x80 | len(payload))
    else:
        hdr.append(0x80 | 126)
        hdr.extend(len(payload).to_bytes(2, "big"))
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    sock.sendall(bytes(hdr) + mask + masked)


def ws_recv_text(sock):
    def exact(n):
        buf = b""
        while len(buf) < n:
            d = sock.recv(n - len(buf))
            assert d, "EOF in ws_recv"
            buf += d
        return buf
    h = exact(2)
    ln = h[1] & 0x7F
    if ln == 126:
        ln = int.from_bytes(exact(2), "big")
    return exact(ln).decode("utf-8")


def read_http_headers(sock):
    buf = b""
    while b"\r\n\r\n" not in buf:
        d = sock.recv(1)
        assert d, "EOF in headers"
        buf += d
    i = buf.index(b"\r\n\r\n") + 4
    return buf[:i].decode("latin1"), buf[i:]


def check_p2p_crypto(exe):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    peer = ec.generate_private_key(ec.SECP256R1())
    spki = peer.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    result = subprocess.run([exe, 'p2p', base64.b64encode(spki).decode('ascii')],
                            capture_output=True, text=True, check=True)
    info = json.loads(result.stdout)
    assert (info['id'], info['port'], info['freq'], info['name'], info['count']) == (SENDER, 8443, 2437, 'YI M1', 2)
    remote = serialization.load_der_public_key(base64.b64decode(info['key']))
    key = peer.exchange(ec.ECDH(), remote)
    for field, plain in [('ssid', b'DIRECT-M1-YIM1'), ('psk', b'12345678'), ('mac', b'aa:bb:cc:dd:ee:ff')]:
        dec = Cipher(algorithms.AES(key), modes.CTR(b'0102030405060708')).decryptor()
        assert dec.update(base64.b64decode(info[field])) + dec.finalize() == plain, field
    print('P2P offer fields and interoperability OK')


def live_sample():
    if os.getenv('M1_LIVE_JPG'):
        blob = Path(os.environ['M1_LIVE_JPG']).read_bytes()
        assert blob[-1024:-1020] == blob[-8:-4] == b'M1LV'
        return blob
    # Minimal M1LV container with a JPEG end marker before its motion and PCM data.
    photo = b'\xff\xd8' + bytes(range(251))*59 + b'\xff\xd9'
    frame = b'\xff\xd8frame\xff\xd9'
    audio = bytes(range(96))*100
    payload = photo.ljust((len(photo)+511) & ~511, b'\0') + frame.ljust(512, b'\0') + audio
    index = [0]*256
    index[:10] = [0x564c314d, 2, 0x10001, 720, 480, len(photo), 512, len(audio), len(frame), 0]
    index[200:202] = [48000, 1]
    index[253:] = [len(payload)+1024-len(photo), index[0], 0xd9ff0000]
    return payload + struct.pack('<256I', *index)


def check_tls_ws_zip(exe, tmp):
    live = live_sample()
    (tmp/'live.jpg').write_bytes(live)
    proc = subprocess.Popen([exe, '0'], cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        ready = proc.stdout.readline().strip()
        assert ready.startswith('READY '), f'Server failed to start: {ready} / {proc.stderr.read()}'
        port = int(ready.split()[1])

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers("ECDHE-ECDSA-AES128-GCM-SHA256")

        # 1. Connect WebSocket over real TLS 1.2
        raw_ws = socket.create_connection(("127.0.0.1", port), timeout=10)
        ws = ctx.wrap_socket(raw_ws, server_hostname="127.0.0.1")
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        exp_acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        ws.sendall((
            f"GET /websocket HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii"))
        hdr, _ = read_http_headers(ws)
        assert "101 Switching Protocols" in hdr and exp_acc in hdr, hdr

        m0 = ws_recv_text(ws)
        assert m0 == 'action:0:versionNegotiation?{"version":1,"versions":[1]}', m0
        ws_send_masked(ws, 'ack:0:versionNegotiation?{"version":1}')

        m1 = ws_recv_text(ws)
        assert m1.startswith("action:1:sendRequest?"), m1
        req = json.loads(m1.split("?", 1)[1])
        assert req['taskId'] == '123456' and req['fileCount'] == 2 and req['totalSize'] == len(live) + 8192, req
        assert (req['senderId'], req['senderName'], req['fileName']) == (SENDER, 'YI M1', 'YI000001.JPG')
        ws_send_masked(ws, 'ack:1:sendRequest')

        # 2. Download ZIP over a second concurrent real TLS 1.2 connection
        raw_dl = socket.create_connection(("127.0.0.1", port), timeout=10)
        dl = ctx.wrap_socket(raw_dl, server_hostname="127.0.0.1")
        dl.sendall(f"GET /download?taskId=123456 HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
        response = http.client.HTTPResponse(dl)
        response.begin()
        assert response.status == 200 and response.getheader('Content-Type') == 'application/zip'
        assert not response.getheader('Transfer-Encoding')
        zbytes = response.read()
        assert len(zbytes) == int(response.getheader('Content-Length'))
        dl.close()

        zf = zipfile.ZipFile(io.BytesIO(zbytes))
        names = zf.namelist()
        assert names == ["0/YI000001.JPG", "1/YI000002.MP4"], names
        d0 = zf.read("0/YI000001.JPG")
        d1 = zf.read("1/YI000002.MP4")
        for f in zf.infolist():
            assert f.flag_bits == 0 and f.compress_type == zipfile.ZIP_STORED
            assert struct.unpack_from('<HH', zbytes, f.header_offset + 6) == (0, 0)
            assert struct.unpack_from('<III', zbytes, f.header_offset + 14) == (f.CRC, f.file_size, f.file_size)
        exp1 = bytes((i * 91 + 7) & 0xFF for i in range(8192))
        assert d0 == live and d1 == exp1, (len(d0), len(d1))

        # 3. Send completion status over WebSocket & verify ACK
        ws_send_masked(ws, 'action:0:status?{"taskId":"123456","id":"123456","type":1,"reason":"ok"}')
        m2 = ws_recv_text(ws)
        assert m2 == "ack:0:status", m2
        print(f'TLS 1.2 + WS + ZIP Store OK: cipher={ws.cipher()[0]}, Live={len(live)} bytes, 2 files verified byte-for-byte')
        ws.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()


@unittest.skipUnless(sys.platform == 'win32', 'native fixture uses Winsock')
class TestMtaProtocol(unittest.TestCase):
    def test_receiver(self):
        if not __debug__:
            self.fail('Assertions must be enabled')
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            exe = tmp/'mta_pc_test.exe'
            compile_server(exe)
            check_p2p_crypto(exe)
            check_tls_ws_zip(exe, tmp)


if __name__ == '__main__':
    unittest.main()
