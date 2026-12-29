#!/usr/bin/env python3
"""Send one Cast TV a test pattern, and say what the TV answers at each step.

For the first try on a hotel's TVs, from a laptop that a person has paired with
one on the hotel's own page (nothing here pairs, and nothing here looks for TVs
other than by asking the network who is a Cast device). It uses the dashboard's
own sender (providers/hardware/cast.py), so what works here is what the
dashboard does. The picture is ffmpeg's test pattern with a running clock: no
photo, and nothing from the dashboard.

    server/scripts/cast_test.py                  look for TVs, ask which, send for 30 s
    server/scripts/cast_test.py --list           only look
    server/scripts/cast_test.py --tv 2           the second one listed, or part of a name
    server/scripts/cast_test.py --address 192.0.2.3[:8009]    a TV not found by looking
    server/scripts/cast_test.py --address 192.0.2.3 --name "Living Room"
    server/scripts/cast_test.py --address 192.0.2.3 --address 192.0.2.4    one after the other
    server/scripts/cast_test.py --seconds 120    send for longer

Behind a travel router the TVs' announcements do not arrive, so looking finds
nothing there even when the router is paired: give each TV by --address. After
a second TV is paired, name both: the first is tried again, which shows whether
its pairing is still good.

The steps: 1 connect, 2 ask what the TV is showing (and, on the side, its own
name), 3 start the mirroring app, 4 agree on the picture, 5 send it and hear
the TV's reports. For each TV a RESULT line says whether it took the mirror, or
at which step it stopped and what was said there, and the last line is the
`tvs =` line for dashboard.conf with the TVs that took it. All of it is also
written to a file, named at the end.

Needs ffmpeg with libx264, and dns-sd (macOS) or avahi-browse (Linux) unless
--address is given. Started by an older Python, it runs itself again with
server/.venv.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if sys.version_info < (3, 10):
    _venv = os.path.join(HERE, "..", ".venv", "bin", "python")
    if not os.path.exists(_venv):
        sys.exit("Needs Python 3.10 or newer (or server/.venv).")
    os.execv(_venv, [_venv] + sys.argv)

import argparse
import json
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

sys.path.insert(0, os.path.join(HERE, ".."))
from providers.hardware import cast  # noqa: E402

SERVICE = "_googlecast._tcp"
INFO_PORT = 8008  # where a Cast device says its own name, over plain HTTP
STEPS = {1: "connect", 2: "ask what the TV is showing", 3: "start the mirroring app",
         4: "agree on the picture", 5: "send the picture"}


# ------------------------------------------------------------------ looking


def run_for(command: List[str], seconds: float, until: str = "") -> str:
    """What a command that never ends by itself says in that time, or until
    it has said a line with `until` in it and the one after."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True)
    said: List[str] = []

    def read() -> None:
        after = False
        for line in process.stdout:
            said.append(line)
            if after:
                return
            after = bool(until) and until in line
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(seconds)
    process.terminate()
    reader.join(2)
    return "".join(said)


def parse_dns_sd_browse(output: str) -> List[str]:
    """Instance names in the output of `dns-sd -B`."""
    names: List[str] = []
    for line in output.splitlines():
        found = re.match(r"\s*\S+\s+Add\s+\S+\s+\S+\s+\S+\s+\S+\s+(.*\S)\s*$", line)
        if found and found.group(1) not in names:
            names.append(found.group(1))
    return names


def parse_dns_sd_lookup(output: str) -> Optional[Dict]:
    """{"host", "port", "said"} from the output of `dns-sd -L`: where the
    instance is, and its TXT record."""
    lines = output.splitlines()
    for at, line in enumerate(lines):
        found = re.search(r"can be reached at (\S+):(\d+)", line)
        if not found:
            continue
        said: Dict[str, str] = {}
        for item in re.findall(r"(?:\\.|[^\\\s])+", " ".join(lines[at + 1:at + 3])):
            key, equals, value = re.sub(r"\\(.)", r"\1", item).partition("=")
            if equals:
                said[key] = value
        return {"host": found.group(1), "port": int(found.group(2)), "said": said}
    return None


def parse_dns_sd_address(output: str) -> str:
    found = re.search(r"\sAdd\s+\S+\s+\S+\s+\S+\s+(\d+\.\d+\.\d+\.\d+)\s", output)
    return found.group(1) if found else ""


def _resolve(name: str, service: str) -> Optional[Dict]:
    where = parse_dns_sd_lookup(run_for(["dns-sd", "-L", name, service, "local."], 3,
                                        "can be reached at"))
    if not where:
        return None
    address = parse_dns_sd_address(
        run_for(["dns-sd", "-G", "v4", where["host"]], 3, " Add "))
    said = where["said"]
    try:
        screen = "ca" not in said or bool(int(said["ca"]) & 1)
    except ValueError:
        screen = True
    return {"id": said.get("id") or name, "name": said.get("fn") or said.get("md") or name,
            "model": said.get("md", ""), "address": address, "port": where["port"],
            "screen": screen, "host": where["host"]}


def find_tvs(seconds: float, service: str = SERVICE) -> List[Dict]:
    if shutil.which("dns-sd"):
        names = parse_dns_sd_browse(run_for(["dns-sd", "-B", service, "local."], seconds))
        with ThreadPoolExecutor(max_workers=8) as pool:
            found = [tv for tv in pool.map(lambda n: _resolve(n, service), names) if tv]
    elif shutil.which("avahi-browse"):
        found = [{**tv, "model": "", "screen": True, "host": ""} for tv in cast.parse_browse(
            subprocess.run(["avahi-browse", "-rpt", service], capture_output=True,
                           text=True, timeout=seconds + 6).stdout)]
    else:
        sys.exit("Neither dns-sd nor avahi-browse is here: give the TV with --address.")
    return sorted(found, key=lambda tv: tv["name"].lower())


def way_out() -> str:
    """The router this computer sends through, to have on record where it stood."""
    try:
        if sys.platform == "darwin":
            said = subprocess.run(["route", "-n", "get", "default"], capture_output=True,
                                  text=True, timeout=3).stdout
            found = (re.search(r"gateway:\s*(\S+)", said), re.search(r"interface:\s*(\S+)", said))
            return f"{found[0].group(1)} on {found[1].group(1)}" if all(found) else ""
        said = subprocess.run(["ip", "route", "show", "default"], capture_output=True,
                              text=True, timeout=3).stdout
        found = re.search(r"default via (\S+) dev (\S+)", said)
        return f"{found.group(1)} on {found.group(2)}" if found else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_own_name(text: str) -> Dict:
    """What is worth keeping of a Cast device's answer at /setup/eureka_info."""
    try:
        said = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(said, dict):
        return {}
    parts = [said] + [said[k] for k in ("net", "device_info") if isinstance(said.get(k), dict)]

    def first(*keys: str) -> str:
        return next((str(part[key]) for key in keys for part in parts if part.get(key)), "")

    kept = {"name": first("name"), "model": first("model_name"),
            "address": first("ip_address"), "hardware address": first("mac_address"),
            "network": first("ssid")}
    return {key: value for key, value in kept.items() if value}


def tvs_line(tvs: List[Dict]) -> str:
    """The line for [tv-cast] in dashboard.conf that names these TVs."""
    def one(number: int, tv: Dict) -> str:
        name = re.sub(r"[,=]+", " ", tv.get("name") or "").strip()
        if not name or name == tv["id"]:
            name = f"TV {number}"
        port = "" if tv["port"] == cast.CAST_PORT else f":{tv['port']}"
        return f"{name}={tv['address']}{port}"
    return "tvs = " + ", ".join(one(n, tv) for n, tv in enumerate(tvs, 1))


# ------------------------------------------------------------------ telling


class Teller:
    """Prints each line with the seconds since the start, and keeps a copy."""

    def __init__(self):
        self.path = os.path.join(tempfile.gettempdir(),
                                 time.strftime("cast-test-%Y%m%d-%H%M%S.log"))
        self._file = open(self.path, "w")
        self._start = time.monotonic()
        self._lock = threading.Lock()

    def __call__(self, text: str = "") -> None:
        with self._lock:
            for line in text.splitlines() or [""]:
                line = f"{time.monotonic() - self._start:6.1f}  {line}"
                print(line, flush=True)
                self._file.write(line + "\n")
            self._file.flush()

    def step(self, number: int) -> None:
        self(f"\n--- Step {number}: {STEPS[number]} ---")


def short(payload: Dict, limit: int = 900) -> str:
    """A message as one line, with the keys of the picture left out."""
    def hide(value):
        if isinstance(value, dict):
            return {k: "(left out)" if k in ("aesKey", "aesIvMask") else hide(v)
                    for k, v in value.items()}
        return [hide(v) for v in value] if isinstance(value, list) else value
    text = json.dumps(hide(payload), separators=(",", ":"))
    return text if len(text) <= limit else f"{text[:limit]}... ({len(text)} characters)"


def pattern_command(width: int, height: int, rate: int, megabits: float) -> List[str]:
    """ffmpeg's test pattern, with a clock that counts from the start, as the
    H.264 the dashboard sends: no B frames, a key frame every 2 s."""
    bits = int(megabits * 1_000_000)
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-re",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={rate}",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
        "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
        "-b:v", str(bits), "-maxrate", str(bits * 3 // 2), "-bufsize", str(bits),
        "-g", str(rate * 2), "-x264-params", "aud=1:repeat-headers=1",
        "-f", "h264", "-",
    ]


# --------------------------------------------------------------------- test


def ask(tv: Dict, tell: Teller) -> int:
    """Steps 1 and 2. The step it stopped at, or 0."""
    tell.step(1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((tv["address"], tv["port"]))
            tell(f"From {probe.getsockname()[0]} (this computer) to "
                 f"{tv['address']}:{tv['port']}, TCP with TLS.")
        channel = cast.Channel(tv["address"], tv["port"])
    except OSError as e:
        tell(f"No connection: {type(e).__name__}: {e}")
        return 1
    tell(f"Connected ({channel._socket.version()}).")

    tell.step(2)
    try:
        channel.send(cast.NS_CONNECTION, {"type": "CONNECT", "origin": {}})
        channel.request(cast.NS_RECEIVER, {"type": "GET_STATUS"})
        channel.request(cast.NS_RECEIVER, {
            "type": "GET_APP_AVAILABILITY", "appId": [cast.MIRRORING_APP]})
        status = available = None
        deadline = time.monotonic() + cast.CONNECT_TIMEOUT
        while time.monotonic() < deadline and (status is None or available is None):
            message = channel.receive(0.5)
            if not message or message[2].get("type") in ("PING", "PONG"):
                continue
            tell(f"TV: {short(message[2])}")
            if message[2].get("type") == "RECEIVER_STATUS" and status is None:
                status = message[2].get("status") or {}
                deadline = min(deadline, time.monotonic() + 2)  # for the other answer
            elif "availability" in message[2]:
                available = message[2]["availability"]
    except (OSError, ValueError) as e:
        tell(f"The connection broke: {type(e).__name__}: {e}")
        return 2
    finally:
        channel.close()
    if status is None:
        tell("The TV did not say what it is showing.")
        return 2
    apps = status.get("applications") or []
    showing = [a for a in apps if not a.get("isIdleScreen")]
    tell("Showing now: " + (", ".join(
        f"{a.get('displayName') or '?'} ({a.get('appId')})" for a in showing)
        or "nothing (its waiting screen)") + ".")
    tell("Does it have the mirroring app (" + cast.MIRRORING_APP + ")? "
         + (str(available.get(cast.MIRRORING_APP)) if available else "It did not say."))
    ask_name(tv, tell)
    return 0


def ask_name(tv: Dict, tell: Teller) -> None:
    """The TV's own name and address, as it gives them itself. On the side: the
    mirror does not need it, and a hotel's TV may not answer."""
    url = (f"http://{tv['address']}:{INFO_PORT}/setup/eureka_info"
           "?params=name,device_info,net&options=detail")
    try:
        with urllib.request.urlopen(url, timeout=2) as answer:
            said = parse_own_name(answer.read(20000).decode("utf-8", "replace"))
    except (OSError, ValueError) as e:
        tell(f"Its own name: no answer on port {INFO_PORT} ({type(e).__name__}). "
             "Not needed for the mirror.")
        return
    if not said:
        tell(f"Its own name: port {INFO_PORT} answered, but not with a name.")
        return
    tell("It says of itself: " + ", ".join(f"{key} {value}" for key, value in said.items()) + ".")
    if said.get("address") and said["address"] != tv["address"]:
        tell(f"Its own address is not the one it was reached at ({tv['address']}): "
             "something between here and the TV passes this on.")
    if said.get("name") and tv["name"] == tv["id"]:
        tv["name"] = said["name"]


def mirror(tv: Dict, seconds: float, tell: Teller) -> int:
    """Steps 3 to 5, by the dashboard's own session. The step it stopped at, or 0."""
    size = (1920, 1080, 30, 8.0)
    seen = {"launch": False, "app": False, "offer": False, "answer": False,
            "reports": 0, "acked": -1, "sent": -1, "missing": 0, "told": 0.0}
    sending = threading.Lock()

    def step_5() -> None:
        with sending:
            if not seen.get("step 5"):
                seen["step 5"] = True
                tell.step(5)
                tell(f"Sending the test pattern for {seconds:.0f} s. Its clock counts from "
                     "0; the seconds at the left of these lines count from the start of "
                     "this test.")

    def trace(what: str, said: Dict) -> None:
        kind = said.get("type")
        if what == "report":
            step_5()
            seen["reports"] += 1
            seen.update(acked=said["acked"], sent=said["sent"], missing=len(said["missing"]))
            now = time.monotonic()
            if seen["reports"] <= 5 or now - seen["told"] >= 1:
                seen["told"] = now
                tell(f"TV report {seen['reports']}: it has all of the first "
                     f"{said['acked'] + 1} frames, of {said['sent'] + 1} sent; "
                     f"asks again for {len(said['missing'])} packets.")
            return
        if kind in ("PING", "PONG", "CONNECT"):
            return
        if what == "sent" and kind == "LAUNCH":
            tell.step(3)
            seen["launch"] = True
        if what == "sent" and kind == "OFFER":
            seen["app"] = True
            tell.step(4)
            seen["offer"] = True
        if what == "received" and kind == "ANSWER":
            seen["answer"] = said.get("result") == "ok"
        tell(f"{'We' if what == 'sent' else 'TV'}: {short(said)}")

    session = cast.TvSession(tv, size, lambda text: tell(f"({text})"), lambda: None,
                             trace=trace)
    picture = cast.Picture(pattern_command(*size), lambda text: tell(f"({text})"),
                           lambda *frame: session.media and session.media.offer(*frame))
    picture.want(True)
    session.start()
    try:
        deadline = time.monotonic() + cast.LAUNCH_TIMEOUT + 2 * cast.CONNECT_TIMEOUT + 5
        while session.status == "starting" and time.monotonic() < deadline:
            time.sleep(0.05)
        if session.status == "on":
            step_5()
            end = time.monotonic() + seconds
            while session.status == "on" and time.monotonic() < end:
                time.sleep(0.05)
        stats = dict(session.media.stats) if session.media else {}
        status, error = session.status, session.error
    except KeyboardInterrupt:
        stats, status, error = {}, "ended", "Stopped from the keyboard"
    finally:
        session.stop()
        picture.want(False)
        session._thread.join(6)
    tell("")
    if stats:
        tell(f"Sent: {json.dumps(stats)}")
    if picture.missing:
        tell("ffmpeg made no test pattern: is ffmpeg with libx264 installed?")
    if status == "on" and seen["acked"] >= 0:
        tell(f"The TV confirmed {seen['acked'] + 1} of {seen['sent'] + 1} frames sent, "
             f"in {seen['reports']} reports.")
        return 0
    tell(f"Ended as: {status}{', ' + error if error else ''}.")
    if not seen["app"]:
        return 3
    if not seen["answer"]:
        return 4
    if not seen["reports"]:
        tell("The TV agreed on the picture, and then no report came back from it on the "
             "picture's UDP port: the picture does not reach it, or its reports do not "
             "get back here.")
    elif seen["acked"] < 0:
        tell(f"The TV sent {seen['reports']} reports and could not put one frame together.")
    return 5


def choose(tvs: List[Dict], want: str) -> Optional[Dict]:
    if want.isdigit() and 1 <= int(want) <= len(tvs):
        return tvs[int(want) - 1]
    matches = [tv for tv in tvs if want and want.lower() in tv["name"].lower()]
    return matches[0] if len(matches) == 1 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--list", action="store_true", help="only look for TVs")
    parser.add_argument("--tv", default="", help="its number in the list, or part of its name")
    parser.add_argument("--address", action="append", default=[], metavar="ADDRESS",
                        help="a TV's address[:port], without looking; give it again for "
                             "each further TV, and they are tried one after the other")
    parser.add_argument("--name", action="append", default=[], metavar="NAME",
                        help="what to call the TV of the --address in the same place")
    parser.add_argument("--seconds", type=float, default=30, help="how long to send (30)")
    parser.add_argument("--look", type=float, default=5, help="how long to look for TVs (5)")
    parser.add_argument("--service", default=SERVICE, help=argparse.SUPPRESS)
    args = parser.parse_args()
    tell = Teller()
    tell(time.strftime("Cast test, %Y-%m-%d %H:%M:%S %Z"))
    out = way_out()
    if out:
        tell(f"This computer sends through the router {out}.")

    if args.address:
        chosen = []
        for place, given in enumerate(args.address):
            address, _, port = given.partition(":")
            chosen.append({"id": given, "address": address,
                           "name": args.name[place] if place < len(args.name) else given,
                           "port": int(port or cast.CAST_PORT)})
    else:
        tell(f"Looking for Cast devices for {args.look:.0f} s ...")
        tvs = find_tvs(args.look, args.service)
        for number, one in enumerate(tvs, 1):
            tell(f"  {number}. {one['name']}   {one['model']}   "
                 f"{one['address'] or 'no address found'}:{one['port']}   id {one['id']}"
                 + ("" if one["screen"] else "   (says it has no screen)"))
        if not tvs:
            tell("None found. The TVs' announcements do not cross a router, so behind a "
                 "travel router this is what to expect, paired or not: give the TV's "
                 "address with --address. On the TVs' own network it means this computer "
                 "is not paired with a TV, or the network does not pass the announcements on.")
            tell(f"\nRESULT: no TV found.   Copy of this: {tell.path}")
            return 1
        if args.list:
            with_address = [one for one in tvs if one["address"] and one["screen"]]
            if with_address:
                tell("\nFor [tv-cast] in dashboard.conf:   " + tvs_line(with_address))
            tell(f"Copy of this: {tell.path}")
            return 0
        tv = choose(tvs, args.tv or ("1" if len(tvs) == 1 else ""))
        while tv is None:
            if not sys.stdin.isatty():
                tell("Say which with --tv.")
                return 1
            tv = choose(tvs, input("Which one (number)? ").strip())
        if not tv["address"]:
            tell(f"\nRESULT: {tv['name']} was announced but its address was not found "
                 f"({tv['host']}).   Copy of this: {tell.path}")
            return 1
        chosen = [tv]

    results = []
    for tv in chosen:
        tell(f"\nTV: {tv['name']} at {tv['address']}:{tv['port']}")
        results.append((tv, ask(tv, tell) or mirror(tv, args.seconds, tell)))
    tell()
    for tv, stopped in results:
        which = "" if len(results) == 1 else (
            f"{tv['id']}: " if tv["name"] == tv["id"] else f"{tv['name']} at {tv['id']}: ")
        if stopped:
            tell(f"RESULT: {which}stopped at step {stopped} of 5 ({STEPS[stopped]}). "
                 "The lines of that step above are what the TV said.")
        else:
            tell(f"RESULT: {which}the TV took the mirror.")
    took = [tv for tv, stopped in results if not stopped]
    if took:
        tell("For [tv-cast] in dashboard.conf:   " + tvs_line(took))
    tell(f"Copy of this: {tell.path}")
    return 1 if any(stopped for _, stopped in results) else 0


if __name__ == "__main__":
    sys.exit(main())
