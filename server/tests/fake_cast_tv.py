"""A stand-in for a Cast TV: takes a mirroring session, loses packets on
purpose, asks for them again, and keeps the frames it could put together.

Written from the protocol's documents and not from providers/hardware/cast,
with its own reading of every packet, so that the two check each other."""

import json
import random
import socket
import ssl
import struct
import subprocess
import threading
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

APP = "0F5096E8"
RECEIVER = "urn:x-cast:com.google.cast.receiver"
WEBRTC = "urn:x-cast:com.google.cast.webrtc"
HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"


def certificate(folder):
    cert, key = str(folder / "tv.crt"), str(folder / "tv.key")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                    "-subj", "/CN=tv", "-keyout", key, "-out", cert],
                   check=True, capture_output=True)
    return cert, key


def fields(data):
    """The strings of a protobuf message, by field number."""
    out, at = {}, 0

    def number():
        nonlocal at
        value = shift = 0
        while True:
            b = data[at]
            at += 1
            value |= (b & 127) << shift
            shift += 7
            if b < 128:
                return value
    while at < len(data):
        key = number()
        size = number()
        if key & 7 == 2:
            out[key >> 3] = data[at:at + size].decode("utf-8", "replace")
            at += size
    return out


def message(source, to, namespace, payload):
    out = b"\x08\x00"
    for tag, text in ((2, source), (3, to), (4, namespace), (6, json.dumps(payload))):
        raw, size = text.encode(), b""
        n = len(raw)
        while n > 127:
            size, n = size + bytes([n & 127 | 128]), n >> 7
        out += bytes([tag * 8 + 2]) + size + bytes([n]) + raw
        if tag == 4:
            out += b"\x28\x00"
    return struct.pack("!I", len(out)) + out


class FakeTv:
    def __init__(self, cert, key, loss=0.0, refuse="", seed=1, host="127.0.0.1"):
        self.loss, self.refuse, self.random = loss, refuse, random.Random(seed)
        self.frames, self.offers, self.launches, self.stops = [], [], 0, 0
        self.reports, self.timestamps, self.nacks = 0, [], 0
        self.app = None        # what is shown: an app id
        self.mute = False      # sends no reports
        self._links = []
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self._context, self._host = context, host
        self._server = socket.create_server((host, 0))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self._server.close()
        self.drop()

    def drop(self):
        """The TV loses power: every connection ends."""
        links, self._links, self.app = self._links, [], None
        for link in links:
            try:
                link.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _accept(self):
        while True:
            try:
                raw, _ = self._server.accept()
                link = self._context.wrap_socket(raw, server_side=True)
            except OSError:
                if self._server.fileno() < 0:
                    return
                continue
            self._links.append(link)
            threading.Thread(target=self._serve, args=(link,), daemon=True).start()

    def status(self, request=0):
        app = {"appId": self.app, "transportId": "app-1", "sessionId": "session-1"}
        return {"type": "RECEIVER_STATUS", "requestId": request,
                "status": {"applications": [app] if self.app else []}}

    def show(self, app):
        """Somebody casts something else."""
        self.app = app
        for link in self._links:
            link.sendall(message("receiver-0", "*", RECEIVER, self.status()))

    def _serve(self, link):
        buffer = b""
        while True:
            try:
                data = link.recv(65536)
            except OSError:
                return
            if not data:
                return
            buffer += data
            while len(buffer) >= 4:
                size = struct.unpack("!I", buffer[:4])[0]
                if len(buffer) < 4 + size:
                    break
                one, buffer = fields(buffer[4:4 + size]), buffer[4 + size:]
                try:
                    self._answer(link, one[2], one[3], one[4], json.loads(one[6]))
                except OSError:
                    return  # the sender is gone
                except (KeyError, ValueError):
                    pass    # not a message in words: another sender's, on a real network

    def _answer(self, link, sender, to, namespace, payload):
        kind, request = payload["type"], payload.get("requestId", 0)

        def reply(ns, body, source=to):
            link.sendall(message(source, sender, ns, body))
        if kind == "PING":
            reply(HEARTBEAT, {"type": "PONG"})
        elif kind == "GET_STATUS":
            reply(RECEIVER, self.status(request))
        elif kind == "LAUNCH":
            self.launches += 1
            if self.refuse == "launch":
                reply(RECEIVER, {"type": "LAUNCH_ERROR", "requestId": request,
                                 "reason": "NOT_ALLOWED"})
                return
            self.app = payload["appId"]
            reply(RECEIVER, self.status(request))
        elif kind == "STOP":
            self.stops += 1
            self.app = None
            reply(RECEIVER, self.status(request))
        elif kind == "OFFER":
            assert to == "app-1"
            self.offers.append(payload["offer"])
            if self.refuse == "offer":
                reply(WEBRTC, {"type": "ANSWER", "seqNum": 1, "result": "error",
                               "error": {"code": 1, "description": "no"}})
                return
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp.bind((self._host, 0))
            udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 21)
            stream = payload["offer"]["supportedStreams"][0]
            reply(WEBRTC, {"type": "ANSWER", "seqNum": payload["seqNum"], "result": "ok",
                           "answer": {"udpPort": udp.getsockname()[1], "sendIndexes": [0],
                                      "ssrcs": [stream["ssrc"] + 1]}})
            threading.Thread(target=self._receive, args=(udp, link, stream),
                             daemon=True).start()

    def _receive(self, udp, link, stream):
        key, mask = bytes.fromhex(stream["aesKey"]), bytes.fromhex(stream["aesIvMask"])
        ssrc, parts, complete, sender = stream["ssrc"], {}, -1, None
        udp.settimeout(0.02)
        report_at = 0
        while link in self._links:
            try:
                data, sender = udp.recvfrom(2048)
            except TimeoutError:
                data = b""
            if len(data) >= 28 and data[1] == 200:
                assert struct.unpack("!HI", data[2:8]) == (6, ssrc)
                ntp = struct.unpack("!I", data[8:12])[0] - 2208988800
                assert abs(ntp - time.time()) < 5
                self.reports += 1
            elif data and self.random.random() >= self.loss:
                assert data[0] == 0x80 and data[1] & 127 == 96 and data[12] & 0x40
                assert struct.unpack("!I", data[8:12])[0] == ssrc
                # A frame's number is cut to 8 bits: the nearest to what we have
                frame = complete + 1 + ((data[13] - complete - 1 + 128) & 255) - 128
                number, last = struct.unpack("!HH", data[14:18])
                assert bool(data[1] & 128) == (number == last)
                refers = frame if data[12] & 0x80 else frame - 1
                assert data[18] == refers & 255
                if frame > complete:
                    got = parts.setdefault(frame, {"last": last, "at": {}})
                    got["key"] = bool(data[12] & 0x80)
                    got["time"] = struct.unpack("!I", data[4:8])[0]
                    got["at"][number] = data[19:]
            while complete + 1 in parts and \
                    len(parts[complete + 1]["at"]) == parts[complete + 1]["last"] + 1:
                complete += 1
                got = parts.pop(complete)
                nonce = bytearray(16)
                nonce[8:12] = struct.pack("!I", complete)
                nonce = bytes(a ^ b for a, b in zip(nonce, mask))
                plain = Cipher(algorithms.AES(key), modes.CTR(nonce)).decryptor().update(
                    b"".join(got["at"][n] for n in range(got["last"] + 1)))
                self.frames.append((got["key"], plain))
                self.timestamps.append(got["time"])
            if sender and not self.mute and time.monotonic() > report_at:
                report_at = time.monotonic() + 0.03
                losses = b""
                count = 0
                for frame in range(complete + 1, max(parts, default=complete) + 1):
                    if count > 200:
                        break
                    if frame not in parts:
                        losses += struct.pack("!BHB", frame & 255, 0xFFFF, 0)
                        count += 1
                        continue
                    missing = [n for n in range(parts[frame]["last"] + 1)
                               if n not in parts[frame]["at"]]
                    while missing and count < 200:
                        first = missing.pop(0)
                        bits = sum(1 << n - first - 1 for n in missing if n <= first + 8)
                        missing = [n for n in missing if n > first + 8]
                        losses += struct.pack("!BHB", frame & 255, first, bits)
                        count += 1
                self.nacks += count
                body = struct.pack("!II4sBBH", ssrc + 1, ssrc, b"CAST",
                                   complete & 255, count, 400) + losses
                udp.sendto(struct.pack("!BBHI", 0x80, 201, 1, ssrc + 1)
                           + struct.pack("!BBH", 0x8F, 206, len(body) // 4) + body, sender)
        udp.close()
