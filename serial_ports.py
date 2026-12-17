"""Read-only serial discovery, kept off the GUI/heartbeat thread."""
from dataclasses import dataclass
from queue import Empty, SimpleQueue
import re
import sys
from threading import Thread
import time


@dataclass(frozen=True)
class PortInfo:
    device: str
    description: str

    @property
    def label(self):
        return f"{self.device} — {self.description}" if self.description else self.device


@dataclass(frozen=True)
class PortScan:
    ports: tuple = ()
    error: str = ""


def normalize_ports(ports):
    devices = {}
    for port in ports:
        if not port.device:
            continue
        description = port.description or ""
        if description.lower() == "n/a":
            description = ""
        info = PortInfo(port.device, description)
        if info.device not in devices or not devices[info.device].description:
            devices[info.device] = info
    return tuple(sorted(devices.values(), key=lambda info: tuple(
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", info.device))))


def discover_ports():
    try:
        from serial.tools import list_ports
    except ImportError as exc:
        raise RuntimeError(
            f"pySerial is unavailable in {sys.executable}. "
            "Use the project's .venv, or install requirements.txt for this Python.") from exc
    # Enumeration does not open serial ports or reset attached boards.
    return normalize_ports(list_ports.comports())


class PortScanner:
    def __init__(self, discover=discover_ports, clock=time.monotonic, interval=2.0):
        self.discover, self.clock, self.interval = discover, clock, interval
        self.results = SimpleQueue()
        self.pending = False
        self.started = float('-inf')

    def request(self, force=False):
        now = self.clock()
        if self.pending or (not force and now - self.started < self.interval):
            return False
        self.pending = True
        self.started = now
        Thread(target=self._scan, daemon=True).start()
        return True

    def _scan(self):
        try:
            result = PortScan(ports=self.discover())
        except Exception as exc:
            result = PortScan(error=f"Port detection failed: {exc}")
        self.results.put(result)

    def poll(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            return None
        self.pending = False
        return result

    @property
    def slow(self):
        return self.pending and self.clock() - self.started >= 5
