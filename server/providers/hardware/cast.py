"""A mirror of the box's second display on Google Cast TVs, several at once.

The picture is taken once and encoded once, by the graphics card that drives
the second display (ffmpeg: kmsgrab, then h264_vaapi), and the same frames go
to every TV. Each TV gets its own Cast Streaming session, the protocol Chrome
uses to mirror a tab: a TLS control channel to port 8009 that starts the
mirroring app and agrees on keys, then encrypted RTP over UDP with the TV's
loss reports coming back on the same socket. Everything is sent outwards; the
TV never opens a connection to this box.

Protocol: https://chromium.googlesource.com/openscreen, cast/protocol/
streaming_session_protocol.md and cast/streaming/impl/rtp_defines.h.

Pairing with a hotel's guest casting is not done here: a person does that on
the hotel's own page. Off unless `[tv-cast] enabled = true`, and nothing is
sent to a TV until it is asked for. Logged under "[tv-cast]".
"""

import ctypes
import json
import os
import queue
import re
import secrets
import select
import socket
import ssl
import struct
import subprocess
import threading
import time
from collections import OrderedDict
from typing import Callable, Dict, List, Optional, Tuple

CAST_PORT = 8009
MIRRORING_APP = "0F5096E8"
MAX_TVS = 4

NS_CONNECTION = "urn:x-cast:com.google.cast.tp.connection"
NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
NS_WEBRTC = "urn:x-cast:com.google.cast.webrtc"

#: How far behind the picture runs on the TVs; room to resend what is lost
TARGET_DELAY_MS = 800
#: What Chrome sends for every video stream; some receivers insist on it
PAYLOAD_TYPE = 96
RTP_CLOCK = 90000
MAX_PAYLOAD = 1500 - 20 - 8 - 23  # Ethernet, less IP, UDP and Cast RTP headers
#: Frames sent and not acknowledged before a slow TV waits for a key frame
MAX_IN_FLIGHT = 45
#: Packets in one go, and the rest between: about 60 Mbit/s at most
BURST_PACKETS, BURST_REST = 20, 0.004
ALL_LOST = 0xFFFF
#: A packet is not sent again this soon after its frame went out: the TV's
#: report may only have been written before the packet arrived
RESEND_REST = 0.05

CONNECT_TIMEOUT = 6
LAUNCH_TIMEOUT = 20
SILENT_SECONDS = 12     # no word from the TV for this long: the session is dead
RETRY_SECONDS = (5, 10, 20, 40, 60)
FORGET_SECONDS = 600    # a TV not seen for this long is no longer listed
NO_PICTURE_REST = 3
GIVE_UP_SECONDS = 24 * 3600  # no answer for this long: not tried any more


class CastError(Exception):
    """Something the person at the screen can be told in a few words."""


class TakenOver(CastError):
    """Something else was cast to the TV, or it was stopped there."""


# ------------------------------------------------------------------ control


def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def encode_message(source: str, destination: str, namespace: str, payload: str) -> bytes:
    """A CastMessage (cast_channel.proto) with a text payload."""
    def text(tag: int, value: str) -> bytes:
        raw = value.encode()
        return bytes([tag << 3 | 2]) + _varint(len(raw)) + raw
    return (b"\x08\x00" + text(2, source) + text(3, destination)
            + text(4, namespace) + b"\x28\x00" + text(6, payload))


def decode_message(data: bytes) -> Dict:
    names = {2: "source", 3: "destination", 4: "namespace", 6: "payload"}
    message: Dict = {}
    at = 0

    def varint() -> int:
        nonlocal at
        value = shift = 0
        while True:
            byte = data[at]
            at += 1
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
            shift += 7

    while at < len(data):
        key = varint()
        if key & 7 == 0:
            varint()
        elif key & 7 == 2:
            size = varint()
            if key >> 3 in names:
                message[names[key >> 3]] = data[at:at + size].decode("utf-8", "replace")
            at += size
        else:
            raise ValueError("unexpected field in a CastMessage")
    return message


class Channel:
    """The control channel. Used by one thread only."""

    def __init__(self, address: str, port: int = CAST_PORT,
                 trace: Callable[[str, Dict], None] = lambda what, said: None):
        # A Cast device shows a certificate made by itself, for no host name
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        raw = socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
        try:
            self._socket = context.wrap_socket(raw)
        except BaseException:
            raw.close()
            raise
        self._trace = trace
        self._buffer = b""
        self._request = 0
        self.source = f"sender-{secrets.token_hex(4)}"

    def send(self, namespace: str, payload: Dict, to: str = "receiver-0") -> None:
        self._trace("sent", payload)
        data = encode_message(self.source, to, namespace, json.dumps(payload))
        self._socket.settimeout(CONNECT_TIMEOUT)
        self._socket.sendall(struct.pack("!I", len(data)) + data)

    def request(self, namespace: str, payload: Dict, to: str = "receiver-0") -> int:
        self._request += 1
        self.send(namespace, {**payload, "requestId": self._request}, to)
        return self._request

    def receive(self, timeout: float) -> Optional[Tuple[str, str, Dict]]:
        """(namespace, source, payload) of the next message, None if none came.
        Answers pings by itself."""
        deadline = time.monotonic() + timeout
        while True:
            if len(self._buffer) >= 4:
                size = struct.unpack("!I", self._buffer[:4])[0]
                if size > 1 << 20:
                    raise ConnectionError("a message too long to be one")
                if len(self._buffer) >= 4 + size:
                    raw, self._buffer = self._buffer[4:4 + size], self._buffer[4 + size:]
                    message = decode_message(raw)
                    try:
                        payload = json.loads(message.get("payload", ""))
                    except ValueError:
                        continue
                    if not isinstance(payload, dict):
                        continue
                    source = message.get("source", "")
                    self._trace("received", payload)
                    if payload.get("type") == "PING":
                        self.send(NS_HEARTBEAT, {"type": "PONG"}, source)
                    return message.get("namespace", ""), source, payload
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            self._socket.settimeout(left)
            try:
                data = self._socket.recv(65536)
            except (TimeoutError, ssl.SSLWantReadError):
                return None
            if not data:
                raise ConnectionError("the TV closed the connection")
            self._buffer += data

    def close(self) -> None:
        try:
            self._socket.close()
        except OSError:
            pass


# -------------------------------------------------------------------- media


def _libcrypto():
    for name in ("libcrypto.so.3", "/opt/homebrew/opt/openssl@3/lib/libcrypto.3.dylib"):
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            continue
        lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
        lib.EVP_aes_128_ctr.restype = ctypes.c_void_p
        lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
        lib.EVP_EncryptInit_ex.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_char_p] * 2
        lib.EVP_EncryptUpdate.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int),
            ctypes.c_char_p, ctypes.c_int]
        return lib
    raise CastError("no OpenSSL 3 library")


class FrameCipher:
    """AES-128 in counter mode, as Cast Streaming uses it: the counter starts
    at the frame's number, masked. (No Python package for it on the box.)"""

    def __init__(self, key: bytes, mask: bytes):
        self._key, self._mask = key, mask
        self._lib = _libcrypto()

    def encrypt(self, frame_id: int, data: bytes) -> bytes:
        nonce = bytes(a ^ b for a, b in zip(
            struct.pack("!8xI4x", frame_id & 0xFFFFFFFF), self._mask))
        context = self._lib.EVP_CIPHER_CTX_new()
        try:
            out = ctypes.create_string_buffer(len(data) + 16)
            size = ctypes.c_int(0)
            if not (self._lib.EVP_EncryptInit_ex(
                        context, self._lib.EVP_aes_128_ctr(), None, self._key, nonce)
                    and self._lib.EVP_EncryptUpdate(
                        context, out, ctypes.byref(size), data, len(data))):
                raise CastError("encryption failed")
            return out.raw[:size.value]
        finally:
            self._lib.EVP_CIPHER_CTX_free(context)


def packetize(frame_id: int, key_frame: bool, timestamp: int, ssrc: int,
              sequence: int, data: bytes) -> List[bytes]:
    """The RTP packets of one encrypted frame."""
    count = max(1, -(-len(data) // MAX_PAYLOAD))
    refers_to = frame_id if key_frame else frame_id - 1
    packets = []
    for number in range(count):
        last = number == count - 1
        packets.append(struct.pack(
            "!BBHIIBBHHB", 0x80, (0x80 if last else 0) | PAYLOAD_TYPE,
            (sequence + number) & 0xFFFF, timestamp & 0xFFFFFFFF, ssrc,
            (0x80 if key_frame else 0) | 0x40, frame_id & 0xFF,
            number, count - 1, refers_to & 0xFF,
        ) + data[number * MAX_PAYLOAD:(number + 1) * MAX_PAYLOAD])
    return packets


def sender_report(ssrc: int, now: float, timestamp: int, packets: int, octets: int) -> bytes:
    """Ties the RTP clock to the time of day, for the TV to time frames by."""
    seconds = int(now)
    return struct.pack(
        "!BBHIIIIII", 0x80, 200, 6, ssrc, (seconds + 2208988800) & 0xFFFFFFFF,
        int((now - seconds) * (1 << 32)) & 0xFFFFFFFF, timestamp & 0xFFFFFFFF,
        packets & 0xFFFFFFFF, octets & 0xFFFFFFFF)


def parse_feedback(data: bytes, sender_ssrc: int, receiver_ssrc: int,
                   newest: int) -> Optional[Dict]:
    """What the TV says in one RTCP packet: `acked`, the frame up to which it
    has everything (its 8 bits widened to at most `newest`), and `missing`,
    (frame, packet) pairs. None if there is no such report in it."""
    found = None
    while len(data) >= 4:
        kind, size = data[1], struct.unpack("!H", data[2:4])[0] * 4
        body, subtype, data = data[4:4 + size], data[0] & 0x1F, data[4 + size:]
        if len(body) < size:
            return found
        if (kind, subtype) != (206, 15) or size < 16 or body[8:12] != b"CAST":
            continue
        if struct.unpack("!II", body[:8]) != (receiver_ssrc, sender_ssrc):
            continue
        acked = newest - ((newest - body[12]) & 0xFF)
        missing = []
        for number in range(body[13]):
            field = body[16 + number * 4:20 + number * 4]
            if len(field) < 4:
                break
            low, packet, bits = struct.unpack("!BHB", field)
            frame = acked + 1 + ((low - acked - 1) & 0xFF)
            missing.append((frame, packet))
            if packet != ALL_LOST:
                missing += [(frame, packet + 1 + n) for n in range(8) if bits >> n & 1]
        found = {"acked": acked, "missing": missing}
    return found


class MediaStream:
    """Sends the frames to one TV, and again what it says it is missing."""

    def __init__(self, address: str, port: int, ssrc: int, receiver_ssrc: int,
                 key: bytes, mask: bytes,
                 trace: Callable[[str, Dict], None] = lambda what, said: None):
        self._trace = trace
        self._ssrc, self._receiver_ssrc = ssrc, receiver_ssrc
        self._cipher = FrameCipher(key, mask)
        self._socket = socket.socket(
            socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.connect((address, port))
        self._socket.setblocking(False)
        self._frames: "queue.Queue" = queue.Queue(maxsize=90)
        self._kept: "OrderedDict[int, List[bytes]]" = OrderedDict()
        self._resent: Dict[Tuple[int, int], float] = {}
        self._sent_at: Dict[int, float] = {}  # when a frame's last packet went out
        self._next_id = 0
        self._sequence = secrets.randbelow(1 << 16)
        self._start = time.monotonic()
        self._last_timestamp = -1
        self._waiting = True  # for a key frame
        self._stop = threading.Event()
        self.heard = time.monotonic()
        self.stats = {"frames": 0, "skipped": 0, "packets": 0, "octets": 0, "resent": 0}
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.ident and self._thread is not threading.current_thread():
            self._thread.join(2)
        self._socket.close()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def offer(self, at: float, key_frame: bool, data: bytes) -> None:
        """A frame from the encoder, taken at `at` (monotonic). Never waits."""
        try:
            self._frames.put_nowait((at, key_frame, data))
        except queue.Full:
            self._waiting = True
            self.stats["skipped"] += 1

    def _clock(self, at: float) -> int:
        return max(0, int((at - self._start) * RTP_CLOCK))

    def _put(self, packet: bytes) -> None:
        try:
            self._socket.send(packet)
        except BlockingIOError:
            select.select([], [self._socket], [], 0.05)
            try:
                self._socket.send(packet)
            except OSError:
                return  # the TV will ask for it again
        except ConnectionRefusedError:
            return
        self.stats["packets"] += 1
        self.stats["octets"] += len(packet) - 12

    def _run(self) -> None:
        report_at = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= report_at:
                self._put(sender_report(self._ssrc, time.time(), self._clock(now),
                                        self.stats["packets"], self.stats["octets"]))
                report_at = now + 0.5
            try:
                self._send_frame(*self._frames.get(timeout=0.01))
            except queue.Empty:
                pass
            self._read_reports()

    def _send_frame(self, at: float, key_frame: bool, data: bytes) -> None:
        if len(self._kept) >= MAX_IN_FLIGHT:
            self._waiting = True
        if self._waiting and (not key_frame or len(self._kept) >= MAX_IN_FLIGHT):
            self.stats["skipped"] += 1
            return
        self._waiting = False
        timestamp = max(self._clock(at), self._last_timestamp + 1)
        self._last_timestamp = timestamp
        frame_id, self._next_id = self._next_id, self._next_id + 1
        packets = packetize(frame_id, key_frame, timestamp, self._ssrc, self._sequence,
                            self._cipher.encrypt(frame_id, data))
        self._sequence += len(packets)
        self._kept[frame_id] = packets
        self.stats["frames"] += 1
        for first in range(0, len(packets), BURST_PACKETS):
            if first:
                self._stop.wait(BURST_REST)
                self._read_reports()
            for packet in packets[first:first + BURST_PACKETS]:
                self._put(packet)
        self._sent_at[frame_id] = time.monotonic()

    def _read_reports(self) -> None:
        while True:
            try:
                data = self._socket.recv(4096)
            except OSError:
                return
            report = parse_feedback(data, self._ssrc, self._receiver_ssrc,
                                    self._next_id - 1)
            if report is None:
                continue
            now = self.heard = time.monotonic()
            self._trace("report", {**report, "sent": self._next_id - 1})
            for frame_id in [f for f in self._kept if f <= report["acked"]]:
                del self._kept[frame_id]
                self._sent_at.pop(frame_id, None)
            self._resent = {k: t for k, t in self._resent.items() if k[0] > report["acked"]}
            for frame_id, number in report["missing"][:200]:
                packets = self._kept.get(frame_id)
                # Not while the frame is still going out, or has only just gone
                if packets is None or now - self._sent_at.get(frame_id, now) < RESEND_REST:
                    continue
                for one in range(len(packets)) if number == ALL_LOST else (number,):
                    # Already on its way: the same loss is reported many times
                    if one >= len(packets) or now - self._resent.get((frame_id, one), 0) < 0.06:
                        continue
                    self._resent[(frame_id, one)] = now
                    self._put(packets[one])
                    self.stats["resent"] += 1


# ------------------------------------------------------------------ picture


def split_frames(buffer: bytes) -> Tuple[List[bytes], bytes]:
    """Whole frames of an H.264 stream in which each starts with an access
    unit delimiter, and what is left over."""
    starts = [m.start() for m in re.finditer(rb"\x00\x00\x00\x01\x09", buffer)]
    if not starts:
        return [], buffer
    return ([buffer[a:b] for a, b in zip(starts, starts[1:])], buffer[starts[-1]:])


def is_key_frame(frame: bytes) -> bool:
    return any(m.group(1)[0] & 0x1F == 5
               for m in re.finditer(rb"\x00\x00\x01(.)", frame, re.S))


class Picture:
    """The second display as H.264, for as long as somebody watches it."""

    def __init__(self, command: List[str], log: Callable[[str], None],
                 on_frame: Callable[[float, bool, bytes], None],
                 changed: Callable[[], None] = lambda: None):
        self._command, self._log, self._on_frame = command, log, on_frame
        self._changed = changed
        self._lock = threading.Lock()
        self._process: Optional[subprocess.Popen] = None
        self._wanted = False
        self.missing = False  # wanted, and there is none to take

    def _set_missing(self, missing: bool) -> None:
        if missing != self.missing:
            self.missing = missing
            self._changed()

    def want(self, wanted: bool) -> None:
        with self._lock:
            if wanted == self._wanted:
                return
            self._wanted = wanted
            if wanted:
                threading.Thread(target=self._run, daemon=True).start()
            elif self._process:
                self._process.terminate()

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._wanted or self._process:
                    return
                try:
                    process = self._process = subprocess.Popen(
                        self._command, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                except OSError as e:
                    self._wanted, self.missing = False, True
                    self._log(f"no picture: {e}")
                    return
            self._log(f"$ {' '.join(self._command)}")
            said: List[bytes] = []
            reader = threading.Thread(
                target=lambda: said.extend(process.stderr.readlines()[-3:]), daemon=True)
            reader.start()
            left = b""
            while True:
                chunk = process.stdout.read1(1 << 18)
                if not chunk:
                    break
                frames, left = split_frames(left + chunk)
                for frame in frames:
                    self._set_missing(False)
                    self._on_frame(time.monotonic(), is_key_frame(frame), frame)
            code = process.wait()
            reader.join(1)
            with self._lock:
                self._process = None
                again = self._wanted
            self._set_missing(again)
            if again:
                self._log(f"the picture stopped (exit {code}): "
                          f"{b' | '.join(s.strip() for s in said).decode('utf-8', 'replace')}")
                time.sleep(NO_PICTURE_REST)


def picture_command(card: str, width: int, height: int, rate: int, megabits: float) -> List[str]:
    bits = int(megabits * 1_000_000)
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-device", card, "-f", "kmsgrab", "-framerate", str(rate), "-i", "-",
        "-vf", f"hwmap=derive_device=vaapi,scale_vaapi=w={width}:h={height}:format=nv12",
        "-c:v", "h264_vaapi", "-profile:v", "high", "-bf", "0", "-g", str(rate * 3),
        "-b:v", str(bits), "-maxrate", str(bits * 3 // 2), "-bufsize", str(bits),
        "-bsf:v", "dump_extra=freq=keyframe,h264_metadata=aud=insert",
        "-flush_packets", "1", "-f", "h264", "-",
    ]


# ----------------------------------------------------------------- sessions


class TvSession:
    """Keeps the mirror up on one TV until it is stopped, or the TV is given
    something else to show."""

    def __init__(self, tv: Dict, size: Tuple[int, int, int, float],
                 log: Callable[[str], None], changed: Callable[[], None],
                 resumed: bool = False,
                 trace: Callable[[str, Dict], None] = lambda what, said: None):
        self.tv, self._size, self._changed, self._trace = tv, size, changed, trace
        self._resumed = resumed  # not asked for just now: take a TV from nobody
        self._log = lambda text: log(f"{tv['name']}: {text}")
        self.status = "starting"  # starting | on | waiting | ended
        self.error = ""
        self.media: Optional[MediaStream] = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _set(self, status: str, error: str = "") -> None:
        if (status, error) != (self.status, self.error):
            self.status, self.error = status, error
            self._changed()

    def _run(self) -> None:
        tries = 0
        answered = time.monotonic()
        while not self._stop.is_set():
            began = time.monotonic()
            try:
                self._mirror()
                break
            except TakenOver as e:
                self._log(f"{e}, leaving it alone")
                self._set("ended", str(e))
                return
            except CastError as e:
                problem = str(e)
            except (OSError, ValueError, LookupError) as e:
                problem = "No answer" if isinstance(e, OSError) else "Unclear answer"
                self._log(f"{type(e).__name__}: {e}")
            now = time.monotonic()
            if now - began > 60:
                tries, answered = 0, now
            if now - answered > GIVE_UP_SECONDS:
                self._log(f"{problem}; not tried any more")
                self._set("ended", problem)
                return
            self._resumed = True
            rest = RETRY_SECONDS[min(tries, len(RETRY_SECONDS) - 1)]
            tries += 1
            self._log(f"{problem}; again in {rest} s")
            self._set("waiting", problem)
            self._stop.wait(rest)
        self._set("ended")

    def _launch(self, channel: Channel) -> Tuple[str, str]:
        channel.send(NS_CONNECTION, {"type": "CONNECT", "origin": {}})
        if self._resumed:
            self._check_free(channel)
        asked = channel.request(NS_RECEIVER, {
            "type": "LAUNCH", "appId": MIRRORING_APP, "language": "en-US"})
        deadline = time.monotonic() + LAUNCH_TIMEOUT
        while time.monotonic() < deadline and not self._stop.is_set():
            message = channel.receive(1)
            if not message or message[0] != NS_RECEIVER:
                continue
            answer = message[2]
            if answer.get("type") == "LAUNCH_ERROR" and answer.get("requestId") == asked:
                self._log(f"LAUNCH_ERROR {answer.get('reason')}")
                raise CastError("Mirroring refused")
            app = self._our_app(answer)
            if app and app.get("transportId"):
                return app["transportId"], app.get("sessionId", "")
        raise CastError("Mirroring did not start")

    def _check_free(self, channel: Channel) -> None:
        """Raise if the TV has been given something else to show meanwhile."""
        channel.request(NS_RECEIVER, {"type": "GET_STATUS"})
        deadline = time.monotonic() + CONNECT_TIMEOUT
        while time.monotonic() < deadline and not self._stop.is_set():
            message = channel.receive(1)
            if message and message[2].get("type") == "RECEIVER_STATUS":
                apps = (message[2].get("status") or {}).get("applications") or []
                if any(not a.get("isIdleScreen") and a.get("appId") != MIRRORING_APP
                       for a in apps):
                    raise TakenOver("Showing something else")
                return
        raise CastError("No answer")

    @staticmethod
    def _our_app(answer: Dict) -> Optional[Dict]:
        if answer.get("type") != "RECEIVER_STATUS":
            return None
        for app in (answer.get("status") or {}).get("applications") or []:
            if app.get("appId") == MIRRORING_APP:
                return app
        return None

    def _agree(self, channel: Channel, transport: str) -> MediaStream:
        width, height, rate, megabits = self._size
        ssrc = secrets.randbelow(500_000) + 50_001
        key, mask = secrets.token_bytes(16), secrets.token_bytes(16)
        channel.send(NS_CONNECTION, {"type": "CONNECT", "origin": {}}, transport)
        channel.send(NS_WEBRTC, {"type": "OFFER", "seqNum": 1, "offer": {
            "castMode": "mirroring", "supportedStreams": [{
                "index": 0, "type": "video_source", "codecName": "h264",
                "codecParameter": "avc1.640028", "rtpProfile": "cast",
                "rtpPayloadType": PAYLOAD_TYPE, "ssrc": ssrc,
                "targetDelay": TARGET_DELAY_MS, "timeBase": f"1/{RTP_CLOCK}",
                "aesKey": key.hex(), "aesIvMask": mask.hex(),
                "maxFrameRate": f"{rate}000/1000", "maxBitRate": int(megabits * 1.5e6),
                "resolutions": [{"width": width, "height": height}],
                "errorRecoveryMode": "castv2", "receiverRtcpEventLog": False,
            }]}}, transport)
        deadline = time.monotonic() + CONNECT_TIMEOUT
        while time.monotonic() < deadline and not self._stop.is_set():
            message = channel.receive(1)
            if not message or message[2].get("type") != "ANSWER":
                continue
            reply = message[2]
            answer = reply.get("answer") or {}
            if reply.get("result") != "ok" or 0 not in answer.get("sendIndexes", []):
                self._log(f"offer turned down: {json.dumps(reply)[:400]}")
                raise CastError("Picture turned down")
            at = answer["sendIndexes"].index(0)
            self._log(f"agreed: UDP {answer['udpPort']}, "
                      f"limits {json.dumps(answer.get('constraints'))[:300]}")
            return MediaStream(self.tv["address"], int(answer["udpPort"]), ssrc,
                               int(answer["ssrcs"][at]), key, mask, self._trace)
        raise CastError("Mirroring did not start")

    def _mirror(self) -> None:
        """One session, from connecting to its end. Returns when stopped."""
        channel = Channel(self.tv["address"], self.tv.get("port", CAST_PORT), self._trace)
        session = ""
        try:
            transport, session = self._launch(channel)
            media = self._agree(channel, transport)
            media.start()
            self.media = media
            self._set("on")
            self._watch(channel, transport, media)
        finally:
            if self.media:
                self._log(f"sent {json.dumps(self.media.stats)}")
                self.media.stop()
                self.media = None
            if session and self._stop.is_set():
                try:
                    channel.request(NS_RECEIVER, {"type": "STOP", "sessionId": session})
                    channel.receive(1)
                except OSError:
                    pass
            channel.close()

    def _watch(self, channel: Channel, transport: str, media: MediaStream) -> None:
        ping_at, heard = 0.0, time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= ping_at:
                channel.send(NS_HEARTBEAT, {"type": "PING"})
                ping_at = now + 5
            message = channel.receive(0.5)
            if message:
                heard = time.monotonic()
                namespace, source, payload = message
                if namespace == NS_CONNECTION and payload.get("type") == "CLOSE" \
                        and source in (transport, "receiver-0"):
                    # Either end of the app says so; the status says why
                    channel.request(NS_RECEIVER, {"type": "GET_STATUS"})
                if payload.get("type") == "RECEIVER_STATUS" and not self._our_app(payload):
                    raise TakenOver("Showing something else")
            if time.monotonic() - heard > SILENT_SECONDS:
                raise CastError("No answer")
            if time.monotonic() - media.heard > SILENT_SECONDS or not media.alive:
                raise CastError("Picture not arriving")


# --------------------------------------------------------------------- TVs


def _unescape(text: str) -> str:
    """avahi-browse writes a character it cannot print as \\ and 3 digits."""
    raw = re.sub(rb"\\(\d{3})", lambda m: bytes([int(m.group(1)) & 0xFF]), text.encode())
    return re.sub(rb"\\(.)", rb"\1", raw).decode("utf-8", "replace")


def parse_browse(output: str, interface: str = "") -> List[Dict]:
    """The Cast devices with a picture in `avahi-browse -rpt _googlecast._tcp`."""
    found: Dict[str, Dict] = {}
    for line in output.splitlines():
        part = line.split(";", 9)
        if len(part) < 10 or part[0] != "=" or part[2] != "IPv4":
            continue
        if interface and part[1] != interface:
            continue
        said = dict(item.split("=", 1) for item in re.findall(r'"((?:[^"\\]|\\.)*)"', part[9])
                    if "=" in item)
        try:
            if "ca" in said and not int(said["ca"]) & 1:
                continue  # a speaker
            port = int(part[8])
        except ValueError:
            continue
        device = said.get("id") or part[7]
        found.setdefault(device, {
            "id": device, "address": part[7], "port": port,
            "name": _unescape(said.get("fn") or said.get("md") or part[3])})
    return list(found.values())


class CastMirror:
    """The TVs that can show the second display, and which of them do."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It sends the second display's picture to the TVs it is told of."
        ),
    }

    def __init__(self, command: List[str], size: Tuple[int, int, int, float],
                 interface: str = "", fixed: Optional[List[Dict]] = None,
                 state_file: str = "", log: Callable[[str], None] = lambda text: None):
        self._size, self._interface, self._fixed = size, interface, fixed or []
        self._state_file = state_file
        self._log = lambda text: log(f"[tv-cast] {text}")
        self._lock = threading.RLock()
        self._tvs: Dict[str, Dict] = {}
        self._sessions: Dict[str, TvSession] = {}
        self._picture = Picture(command, self._log, self._frame, self._session_changed)
        #: Called with the new state when a TV's session changes by itself
        self.on_change: Callable[[Dict], None] = lambda state: None
        for tv in self._load():
            self._tvs[tv["id"]] = {**tv, "seen": time.monotonic()}
            self._start(tv["id"], resumed=True)

    # -- the picture goes to every session that is ready for it

    def _frame(self, at: float, key_frame: bool, data: bytes) -> None:
        for session in list(self._sessions.values()):
            media = session.media
            if media:
                media.offer(at, key_frame, data)

    # -- state

    def look(self) -> Dict:
        """Look for TVs, and return what the frontend shows."""
        found = self._find()  # takes seconds: a press must not wait for it
        now = time.monotonic()
        with self._lock:
            for tv in found:
                self._tvs[tv["id"]] = {**tv, "seen": now}
                if tv["id"] in self._sessions:
                    self._sessions[tv["id"]].tv = tv  # it may have a new address
            for key in [k for k, tv in self._tvs.items()
                        if now - tv["seen"] > FORGET_SECONDS and k not in self._sessions]:
                del self._tvs[key]
        return self.snapshot()

    def _find(self) -> List[Dict]:
        if self._fixed:
            return self._fixed
        try:
            done = subprocess.run(["avahi-browse", "-rpt", "_googlecast._tcp"],
                                  capture_output=True, text=True, timeout=8)
        except (OSError, subprocess.TimeoutExpired) as e:
            self._log(f"cannot look for TVs: {type(e).__name__}")
            return []
        return parse_browse(done.stdout, self._interface)

    def snapshot(self) -> Dict:
        with self._lock:
            tvs = []
            for key, tv in sorted(self._tvs.items(), key=lambda item: item[1]["name"]):
                session = self._sessions.get(key)
                tvs.append({"id": key, "name": tv["name"],
                            "status": session.status if session else "off",
                            "error": session.error if session else ""})
            return {"tvs": tvs, "max": MAX_TVS, "picture": not self._picture.missing}

    # -- control

    def set(self, key: str, on: bool) -> Dict:
        """Start or stop one TV, or stop "all". {"ok", "state", "error"?}"""
        with self._lock:
            if key == "all" and not on:
                keys = list(self._sessions)
            elif key in self._tvs:
                keys = [key]
            else:
                return {"ok": False, "error": "unknown TV", "state": self.snapshot()}
            running = [k for k, s in self._sessions.items() if s.status != "ended"]
            if on and key not in running and len(running) >= MAX_TVS:
                return {"ok": False, "error": f"no more than {MAX_TVS}",
                        "state": self.snapshot()}
            for one in keys:
                if on and one not in running:
                    self._start(one)
                elif not on and one in self._sessions:
                    self._sessions.pop(one).stop()
            self._settle()
            self._save()
            return {"ok": True, "state": self.snapshot()}

    def _start(self, key: str, resumed: bool = False) -> None:
        session = TvSession(self._tvs[key], self._size, self._log,
                            self._session_changed, resumed)
        self._sessions[key] = session
        self._picture.want(True)
        session.start()

    def _settle(self) -> None:
        # Not for a TV that does not answer: it is tried for a day
        self._picture.want(any(s.status in ("starting", "on")
                               for s in self._sessions.values()))

    def _session_changed(self) -> None:
        with self._lock:
            self._settle()
            self._save()
            state = self.snapshot()
        self.on_change(state)

    # -- what was on, over a restart

    def _save(self) -> None:
        if not self._state_file:
            return
        on = [{k: self._tvs[key][k] for k in ("id", "name", "address", "port")}
              for key, s in self._sessions.items() if s.status != "ended"]
        try:
            tmp = f"{self._state_file}.tmp"
            with open(tmp, "w") as f:
                json.dump({"on": on}, f)
            os.replace(tmp, self._state_file)
        except OSError as e:
            self._log(f"not saved: {e}")

    def _load(self) -> List[Dict]:
        try:
            with open(self._state_file) as f:
                saved = json.load(f)["on"]
            return [{"id": str(t["id"]), "name": str(t["name"]), "address": str(t["address"]),
                     "port": int(t["port"])} for t in saved][:MAX_TVS]
        except (OSError, ValueError, KeyError, TypeError):
            return []


def cast_mirror_from_config(config, log) -> Optional[CastMirror]:
    """The mirror of this dashboard, or None where it is not turned on."""
    if not config.get_bool("tv-cast.enabled", False):
        return None

    def number(name: str, default: float) -> float:
        try:
            return float(config.get(f"tv-cast.{name}", "") or default)
        except ValueError:
            return default

    width, height = 1920, 1080
    rate, megabits = int(number("frame_rate", 30)), number("megabits", 8)
    fixed = []
    for item in (config.get("tv-cast.tvs", "") or "").split(","):
        name, _, where = item.strip().rpartition("=")
        address, _, port = where.strip().partition(":")
        if name and address:
            fixed.append({"id": where.strip(), "name": name.strip(), "address": address,
                          "port": int(port) if port.isdigit() else CAST_PORT})
    return CastMirror(
        picture_command(config.get("tv-cast.card", "/dev/dri/card1"),
                        width, height, rate, megabits),
        (width, height, rate, megabits),
        interface=config.get("tv-cast.interface", "") or "",
        fixed=fixed,
        state_file=os.path.join(
            config.get("paths.cache_dir", "/var/cache/dashboard"), "tv-cast.json"),
        log=log,
    )
