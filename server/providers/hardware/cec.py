"""
The input of a television on the box's second display, switched over HDMI-CEC.

Wraps `cec-ctl` (Debian package v4l-utils) on /dev/cec0. Two fixed actions:

    dashboard   put the TV on this box's port
    previous    send it back to the port it was on before

What the TV shows is only known from what is said on the CEC bus, so a
`cec-ctl --monitor` runs while a TV is connected. It listens and never sends.
Nothing here sends a message unless switch() is called.

Off unless `[tv-input] enabled = true`. Every command that switch() runs is
logged with its output under "[tv-input]".
"""

import glob
import json
import os
import re
import subprocess
import threading
import time
from typing import Callable, Dict, List, Optional

TO_DASHBOARD = "dashboard"
TO_PREVIOUS = "previous"
ACTIONS = (TO_DASHBOARD, TO_PREVIOUS)

DEFAULT_PREVIOUS = "1.0.0.0"
OSD_NAME = "Dashboard"
COMMAND_TIMEOUT = 6
# How long the TV or the other box has to answer a step of the way back
ANSWER_SECONDS = 2.5

_ADDRESS = re.compile(r"[0-9a-f]\.[0-9a-f]\.[0-9a-f]\.[0-9a-f]")
_NO_ADDRESS = "f.f.f.f"  # what an adapter with nothing plugged in reports
_TV_ITSELF = "0.0.0.0"
_MESSAGE = re.compile(r"(Received from|Transmitted by) .*\(\d+ to \d+\): ([A-Z_]+) \(0x")
_MESSAGE_ADDRESS = re.compile(r"^\s*(orig-|new-)?phys-addr: ([0-9a-f.]+)\s*$")


def is_address(text: Optional[str]) -> bool:
    return bool(text) and _ADDRESS.fullmatch(text) is not None and text != _NO_ADDRESS


def connected_displays(drm_dir: str = "/sys/class/drm") -> int:
    """Displays the kernel sees as plugged in. Needs no X session."""
    count = 0
    for path in glob.glob(os.path.join(drm_dir, "card*-*", "status")):
        try:
            with open(path) as f:
                count += f.read().strip() == "connected"
        except OSError:
            pass
    return count


class TvInput:
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It reads and switches the TV's input over the cable."
        ),
    }
    def __init__(self, device: str = "/dev/cec0", previous: str = "",
                 previous_name: str = "Previous", state_file: str = "",
                 drm_dir: str = "/sys/class/drm",
                 log: Callable[[str], None] = lambda msg: None):
        self._device = device
        self._configured_previous = previous if is_address(previous) else ""
        self._previous_name = previous_name
        self._state_file = state_file
        self._drm_dir = drm_dir
        self._log = lambda msg: log(f"[tv-input] {msg}")
        if previous and not self._configured_previous:
            self._log(f"previous_address {previous!r} is not a CEC address, ignored")

        self._switching = threading.Lock()   # one switch at a time
        self._looking = threading.Lock()     # one look at the hardware at a time
        self._heard = threading.Condition()  # guards what follows
        self._own: Optional[str] = None      # our address while a TV is connected
        self._active: Optional[str] = None   # the address the TV shows, if known
        self._confirmed = False              # said on the bus, not just asked for
        self._announced: Optional[str] = None  # last one said on the bus
        self._remembered = self._load()
        self._monitor: Optional[subprocess.Popen] = None
        #: Called with the new state when something on the bus changes it
        self.on_change: Callable[[Dict], None] = lambda state: None

    # ----------------------------------------------------------------- state

    def state(self) -> Dict:
        """Look at the hardware, and return what the frontend shows."""
        self._look()
        return self.snapshot()

    def _look(self) -> Optional[Dict]:
        with self._looking:
            adapter = self._probe()
            with self._heard:
                self._own = adapter["address"] if adapter else None
                if not self._own:
                    self._active, self._confirmed = None, False
            if adapter:
                self._start_monitor()
            else:
                self._stop_monitor()
            return adapter

    def snapshot(self) -> Dict:
        """The state as last seen, without a look at the hardware."""
        with self._heard:
            if not self._own:
                return {"connected": False}
            target = self._target()
            if self._active is None:
                current = None
            elif self._active == self._own:
                current = TO_DASHBOARD
            elif self._active == target:
                current = TO_PREVIOUS
            else:
                current = "elsewhere"
            return {
                "connected": True,
                "current": current,
                "confirmed": self._confirmed,
                "address": self._own,
                "active_address": self._active,
                "previous_address": target,
                "previous_name": self._previous_name,
            }

    def _probe(self) -> Optional[Dict]:
        """Our address and whether we hold a logical one, or None without a
        second display on a CEC adapter. Reads the adapter, sends nothing."""
        if connected_displays(self._drm_dir) < 2 or not os.path.exists(self._device):
            return None
        info = self._run([], quiet=True)
        if info is None:
            return None
        address = re.search(r"^\s*Physical Address\s*:\s*(\S+)", info, re.M)
        if not address or not is_address(address.group(1)):
            return None
        mask = re.search(r"^\s*Logical Address Mask\s*:\s*0x([0-9a-fA-F]+)", info, re.M)
        return {"address": address.group(1),
                "registered": bool(mask and int(mask.group(1), 16))}

    def _target(self) -> Optional[str]:
        """Where "previous" goes. None when all we have is our own port."""
        for address in (self._configured_previous, self._remembered, DEFAULT_PREVIOUS):
            if address and address != self._own:
                return address
        return None

    # -------------------------------------------------------------- commands

    def _run(self, args: List[str], quiet: bool = False) -> Optional[str]:
        """One cec-ctl command. Its output, or None if it did not run or the
        message did not get through (cec-ctl exits 0 even then)."""
        command = ["cec-ctl", "-d", self._device, *args]
        try:
            done = subprocess.run(command, capture_output=True, text=True,
                                  timeout=COMMAND_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as e:
            if not quiet:
                self._log(f"$ {' '.join(command)} -> {type(e).__name__}: {e}")
            return None
        output = f"{done.stdout}\n{done.stderr}"
        lost = "Tx, " in output and "Tx, OK" not in output
        if not quiet:
            said = " | ".join(line.strip() for line in output.splitlines() if line.strip())
            self._log(f"$ {' '.join(command)} -> exit {done.returncode}"
                      f"{', NOT DELIVERED' if lost else ''}: {said}")
        return None if done.returncode != 0 or lost else output

    def switch(self, action: str) -> Dict:
        """Do one of ACTIONS. {"ok": bool, "state": ..., "error"?: str}"""
        if action not in ACTIONS:
            return {"ok": False, "error": "unknown action"}
        if not self._switching.acquire(blocking=False):
            return {"ok": False, "error": "busy"}
        try:
            adapter = self._look()  # our address as it is now; the monitor runs
            if not adapter:
                self._log(f"switch to {action}: no second display on a CEC adapter")
                return {"ok": False, "error": "no TV connected", "state": self.snapshot()}
            own = adapter["address"]
            self._log(f"switch to {action}: we are {own}, TV shows "
                      f"{self._active or 'unknown'}, previous is {self._target() or 'unknown'}")
            if not adapter["registered"]:
                self._run(["-s", "--playback", "-o", OSD_NAME])
            ok = self._take(own) if action == TO_DASHBOARD else self._give_back(own)
            state = self.snapshot()
            self._log(f"switch to {action}: {'sent' if ok else 'FAILED'}, "
                      f"TV now on {state.get('active_address') or 'unknown'} "
                      f"({'heard on the bus' if state.get('confirmed') else 'not confirmed'})")
            return {"ok": ok, "state": state}
        finally:
            self._switching.release()

    def _take(self, own: str) -> bool:
        # Where to go back to. Asked only here, where the TV is about to be
        # switched anyway: a box that answers may pull the TV to itself.
        if self._active is None:
            reply = self._run(["-s", "--request-active-source"]) or ""
            found = re.search(r"^\s*phys-addr: (\S+)", reply, re.M)
            if found:
                self._remember(found.group(1), own)
        self._run(["-s", "--to", "0", "--image-view-on"])
        sent = self._run(["-s", "--active-source", f"phys-addr={own}"]) is not None
        if sent:
            # Being the active source is ours to announce: nobody answers it
            self._set_active(own, confirmed=True)
        return sent

    def _give_back(self, own: str) -> bool:
        target = self._target()
        # 1. The standard way: tell the TV we have nothing to show
        steps = [["-s", "--to", "0", "--inactive-source", f"phys-addr={own}"]]
        if target:
            # 2. Ask the device on that port to show itself
            steps.append(["-s", "--set-stream-path", f"phys-addr={target}"])
            # 3. Announce that port as the one with the picture, in its place
            steps.append(["-s", "--active-source", f"phys-addr={target}"])
        sent = False
        for number, args in enumerate(steps, 1):
            with self._heard:
                self._announced = None
            sent = self._run(args) is not None or sent
            with self._heard:
                heard = self._heard.wait_for(
                    lambda: target is not None and self._announced == target,
                    timeout=ANSWER_SECONDS)
                other = self._announced
            if heard:
                self._log(f"step {number} of {len(steps)}: {target} is now the source")
                return True
            self._log(f"step {number} of {len(steps)}: {target or 'the other port'} not "
                      f"announced within {ANSWER_SECONDS} s"
                      f"{f' (heard {other})' if other else ''}")
        if sent:
            self._set_active(target, confirmed=False)
        return sent

    # ---------------------------------------------------- what the bus says

    def _set_active(self, address: Optional[str], confirmed: bool) -> None:
        with self._heard:
            before = (self._active, self._confirmed)
            self._active, self._confirmed = address, confirmed and address is not None
            changed = before != (self._active, self._confirmed)
        if changed:
            self.on_change(self.snapshot())

    def _hear(self, sent_by_us: bool, message: str, which: str, address: str) -> None:
        """One address in a message on the bus."""
        if not is_address(address):
            return
        own = self._own
        if message == "INACTIVE_SOURCE":
            if not sent_by_us and address == self._active:
                self._set_active(None, confirmed=False)
            return
        says_source = (message in ("ACTIVE_SOURCE", "SET_STREAM_PATH")
                       or (message == "ROUTING_CHANGE" and which == "new-"))
        # What we send for another device is a request, not news
        if not says_source or (sent_by_us and (message != "ACTIVE_SOURCE" or address != own)):
            return
        self._remember(address, own)
        with self._heard:
            self._announced = address
            self._heard.notify_all()
        if address != self._active:
            self._log(f"heard {message}: TV on {address}")
        self._set_active(address, confirmed=True)

    def _listen(self, monitor: subprocess.Popen) -> None:
        sent_by_us, message = False, ""
        for line in monitor.stdout:
            header = _MESSAGE.search(line)
            if header:
                sent_by_us, message = header.group(1) == "Transmitted by", header.group(2)
                continue
            address = _MESSAGE_ADDRESS.match(line)
            if address and message:
                self._hear(sent_by_us, message, address.group(1) or "", address.group(2))
        monitor.wait()

    def _start_monitor(self) -> None:
        if self._monitor and self._monitor.poll() is None:
            return
        try:
            self._monitor = subprocess.Popen(
                ["cec-ctl", "-d", self._device, "-s", "--monitor"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError as e:
            self._log(f"cannot listen on {self._device}: {e}")
            return
        self._log(f"TV connected at {self._own}, listening on {self._device}")
        threading.Thread(target=self._listen, args=(self._monitor,), daemon=True).start()

    def _stop_monitor(self) -> None:
        if self._monitor:
            if self._monitor.poll() is None:
                self._monitor.terminate()
            self._monitor = None
            self._log("TV gone")

    # -------------------------------------------- the way back, remembered

    def _remember(self, address: str, own: Optional[str]) -> None:
        if not is_address(address) or address in (own, _TV_ITSELF, self._remembered):
            return
        self._remembered = address
        self._log(f"previous input is {address}")
        if not self._state_file:
            return
        try:
            tmp = f"{self._state_file}.tmp"
            with open(tmp, "w") as f:
                json.dump({"previous_address": address,
                           "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S")}, f)
            os.replace(tmp, self._state_file)
        except OSError as e:
            self._log(f"previous input not saved: {e}")

    def _load(self) -> str:
        try:
            with open(self._state_file) as f:
                address = json.load(f).get("previous_address", "")
        except (OSError, ValueError, AttributeError):
            return ""
        return address if isinstance(address, str) and is_address(address) else ""


def tv_input_from_config(config, log) -> Optional[TvInput]:
    """The TV input of this dashboard, or None where it is not turned on."""
    if not config.get_bool("tv-input.enabled", False):
        return None
    cache_dir = config.get("paths.cache_dir", "/var/cache/dashboard")
    return TvInput(
        device=config.get("tv-input.device", "/dev/cec0"),
        previous=config.get("tv-input.previous_address", ""),
        previous_name=config.get("tv-input.previous_name", "Previous"),
        state_file=os.path.join(cache_dir, "tv-input.json"),
        log=log,
    )
