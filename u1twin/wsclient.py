"""A small websocket client (RFC 6455, text frames) on the standard library only,
so the recorder has no dependencies an owner must install."""
import base64
import os
import socket
import struct
import urllib.parse


def encode_frame(payload, opcode=0x1, mask=None):
    """Client frames are always masked."""
    mask = mask if mask is not None else os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def decode_frames(buf):
    """Return ([(fin, opcode, payload)], rest) for every complete frame in buf."""
    out = []
    while True:
        if len(buf) < 2:
            return out, buf
        fin, opcode = buf[0] & 0x80, buf[0] & 0x0F
        masked, n = buf[1] & 0x80, buf[1] & 0x7F
        pos = 2
        if n == 126:
            if len(buf) < 4:
                return out, buf
            n = struct.unpack(">H", buf[2:4])[0]; pos = 4
        elif n == 127:
            if len(buf) < 10:
                return out, buf
            n = struct.unpack(">Q", buf[2:10])[0]; pos = 10
        key = b""
        if masked:
            key = buf[pos:pos + 4]; pos += 4
        if len(buf) < pos + n:
            return out, buf
        data = buf[pos:pos + n]
        if masked:
            data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
        out.append((bool(fin), opcode, data))
        buf = buf[pos + n:]


class WSClient:
    def __init__(self, url, timeout=5):
        u = urllib.parse.urlparse(url)
        if u.scheme != "ws":
            raise ValueError("only ws:// is supported")
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
                           % (u.path or "/", u.netloc, key)).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake failed")
            head += chunk
        head, self.buf = head.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError("websocket refused: %r" % head.split(b"\r\n")[0])
        self.partial = b""

    def send_text(self, text):
        self.sock.sendall(encode_frame(text.encode()))

    def recv_texts(self, wait=0.2):
        """Texts that arrived within `wait` seconds (may be empty)."""
        self.sock.settimeout(wait)
        try:
            data = self.sock.recv(65536)
            if not data:
                raise ConnectionError("websocket closed")
            self.buf += data
        except socket.timeout:
            pass
        frames, self.buf = decode_frames(self.buf)
        texts = []
        for fin, opcode, data in frames:
            if opcode == 0x9:
                self.sock.sendall(encode_frame(data, 0xA))
            elif opcode == 0x8:
                raise ConnectionError("websocket closed by server")
            elif opcode in (0x0, 0x1):
                self.partial += data
                if fin:
                    texts.append(self.partial.decode("utf-8", "replace")); self.partial = b""
        return texts

    def close(self):
        try:
            self.sock.sendall(encode_frame(b"", 0x8)); self.sock.close()
        except OSError:
            pass
