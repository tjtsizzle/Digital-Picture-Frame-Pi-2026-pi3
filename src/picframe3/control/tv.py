"""Switching a television itself off and on, over the HDMI cable (CEC).

Cutting the HDMI signal is enough for a monitor.  A television answers that
with a *no signal* screen, and one that does give up and switch off will not
come back on when the signal does.  So with ``power.tv_cec`` on, the set is
told: standby when the screen goes off, wake when it comes back.

Everything goes through ``cec-ctl`` (package v4l-utils), on a thread of its
own: a set may take ten seconds to answer, and the slideshow must not wait.
Only the latest wish counts, so off-and-straight-back-on ends up on.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
from collections.abc import Callable

_log = logging.getLogger(__name__)

DEVICE = "/dev/cec0"
_STATE = re.compile(r"pwr-state:\s*([\w-]+)")
_ADDRESS = re.compile(r"Physical Address\s*:\s*([0-9a-fA-F](?:\.[0-9a-fA-F]){3})")


def available() -> bool:
    return shutil.which("cec-ctl") is not None


class Television:
    """The set on the other end of the cable.  Every call here blocks."""

    def __init__(self, device: str = DEVICE):
        self.device = device or DEVICE

    def _run(self, *args: str, timeout: float = 12.0) -> str:
        try:
            done = subprocess.run(["cec-ctl", "-d", self.device, *args],
                                  capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            _log.warning("cec-ctl %s: %s", " ".join(args), exc)
            return ""
        out = done.stdout + done.stderr
        if done.returncode:
            lines = out.strip().splitlines()
            _log.warning("cec-ctl %s failed: %s", " ".join(args),
                         lines[-1] if lines else done.returncode)
        _log.debug("cec-ctl %s -> %s", " ".join(args), out.strip())
        return out

    def register(self) -> None:
        """Announce the frame as a player.  Lost at every boot of the Pi."""
        self._run("-s", "--playback", "--cec-version-1.4", "--osd-name", "PictureFrame")

    def address(self) -> str:
        """Which HDMI socket the set says we are in, or "" if it does not."""
        found = _ADDRESS.search(self._run())
        if found is None or found[1].lower() in ("f.f.f.f", "0.0.0.0"):
            return ""
        return found[1]

    def power(self) -> str:
        """on, standby, to-on, to-standby -- or "" from a set that won't say."""
        found = _STATE.search(self._run("-s", "--to", "0", "--give-device-power-status"))
        return found[1] if found else ""

    def standby(self) -> None:
        self._run("-s", "--to", "0", "--standby")

    def wake(self) -> None:
        self._run("-s", "--to", "0", "--image-view-on")

    def select_us(self) -> None:
        """Ask for the set to switch to our HDMI socket."""
        address = self.address()
        if address:
            self._run("-s", "--to", "0", "--active-source", f"phys-addr={address}")


class TvControl:
    """Carries out the latest on/off wish in the background."""

    #: Seconds between looks at the set, and how many of them.
    poll = 2.0
    tries = 8

    def __init__(self, device: str = DEVICE):
        self.tv = Television(device)
        self._wish: tuple[bool, Callable[[], None] | None] | None = None
        self._changed = threading.Condition()
        self._closing = False
        self._thread = threading.Thread(target=self._work, name="tv-cec", daemon=True)
        self._thread.start()

    def request(self, on: bool, done: Callable[[], None] | None = None) -> None:
        """``done`` is called, on this thread, when the set has been told to go
        off, or once it has come on -- unless a newer wish overtook this one."""
        with self._changed:
            self._wish = (on, done)
            self._changed.notify_all()

    def close(self) -> None:
        with self._changed:
            self._closing = True
            self._changed.notify_all()

    def _pause(self, seconds: float) -> bool:
        """Wait; True if there is something newer to do."""
        with self._changed:
            return self._changed.wait_for(
                lambda: self._closing or self._wish is not None, timeout=seconds)

    def _work(self) -> None:
        self.tv.register()
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._closing or self._wish is not None)
                if self._closing:
                    return
                (on, done), self._wish = self._wish, None
            try:
                if on:
                    self._turn_on(done)
                else:
                    self._turn_off(done)
            except Exception:
                _log.exception("could not switch the television %s", "on" if on else "off")

    def _turn_off(self, done) -> None:
        self.tv.standby()
        # The signal is cut only now: some sets stop listening without one.
        if done is not None:
            done()
        if self._pause(6.0):
            return
        if self.tv.power() == "on":
            _log.info("the television is still on; asking again")
            self.tv.register()
            self.tv.standby()
        else:
            _log.info("television told to switch off")

    def _turn_on(self, done) -> None:
        self.tv.register()
        self.tv.wake()
        state = ""
        for attempt in range(self.tries):
            if self._pause(self.poll):
                return
            state = self.tv.power()
            if state == "on":
                break
            if attempt in (2, 5) and state != "to-on":
                self.tv.register()
                self.tv.wake()
        if state != "on":
            _log.warning("the television did not say that it came on (%s)",
                         state or "no answer")
        # A set that has only just woken forgets an input change it is sent
        # too early, so give it a moment first.
        if self._pause(2.0):
            return
        self.tv.select_us()
        if done is not None:
            done()
        _log.info("television told to switch on")
