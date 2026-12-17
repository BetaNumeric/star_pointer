"""Cancellable position snapshots for large catalogs; no Tk or serial access."""
from array import array
from contextlib import ExitStack
from dataclasses import dataclass
import math
from queue import Empty, SimpleQueue
from threading import Event, Thread
import time

from satellites import DeferredOrbit, OrbitFrame


def _native_batch(satrec_array, satellites, frame, minimum_up):
    valid, models = [], []
    with ExitStack() as locks:
        for lock in sorted({satellite._model_lock for satellite in satellites}, key=id):
            locks.enter_context(lock)
        for satellite in satellites:
            model = satellite.model
            try:
                models.append(model.initialize() if isinstance(model, DeferredOrbit) else model)
                valid.append(satellite)
            except ValueError:
                continue
        if not models:
            return
        batch = satrec_array(models)
    count = len(valid)
    errors = bytearray(count)
    positions = array('d', [0]) * (3*count)
    velocities = array('d', [0]) * (3*count)
    # sgp4 2.27's native routine uses writable buffers. Large scans can use
    # the same routine as SatrecArray.sgp4 without installing NumPy on the Pi.
    batch._sgp4(array('d', [frame.jd]), array('d', [frame.fraction]), errors, positions, velocities)
    for i, satellite in enumerate(valid):
        if errors[i]:
            continue
        offset = 3*i
        xyz = positions[offset], positions[offset+1], positions[offset+2]
        if all(map(math.isfinite, xyz)):
            row = frame.project(xyz, minimum_up)
            if row is not None:
                yield satellite, *row


@dataclass(frozen=True)
class PositionSnapshot:
    key: tuple
    positions: object = None
    error: str = ""
    at: object = None
    candidate_order: tuple = None


class PositionWorker:
    def __init__(self):
        self.pending = False
        self.results = SimpleQueue()
        self._cancel = Event()

    def request(self, key, satellites, latitude, longitude, moment, *, minimum_up=None, rank=None):
        if self.pending:
            return False
        self.pending = True
        self._cancel = Event()
        Thread(target=self._calculate,
               args=(self.results, key, tuple(satellites), latitude, longitude, moment, self._cancel, minimum_up, rank),
               daemon=True).start()
        return True

    @staticmethod
    def _calculate(results, key, satellites, latitude, longitude, moment, cancel, minimum_up=None, rank=None):
        try:
            frame = OrbitFrame(latitude, longitude, moment) if minimum_up is not None else None
            batched = None
            if frame and len(satellites) >= 128:
                from sgp4.api import SatrecArray, accelerated
                if accelerated and hasattr(SatrecArray, '_sgp4'):
                    batched = SatrecArray
            positions = []
            if batched:
                for index in range(0, len(satellites), 128):
                    if cancel.is_set():
                        results.put(PositionSnapshot(key))
                        return
                    positions.extend(_native_batch(batched, satellites[index:index+128], frame, minimum_up))
                    time.sleep(.001)
            else:
                for index, satellite in enumerate(satellites):
                    if cancel.is_set():
                        results.put(PositionSnapshot(key))
                        return
                    if index % 128 == 0:
                        time.sleep(.001)
                    try:
                        row = frame.position(satellite, minimum_up) if frame else satellite.position(
                            latitude, longitude, moment)
                        if row is not None:
                            positions.append((satellite, *row))
                    except ValueError:
                        continue
            rows = tuple(positions)
            order = rank(rows) if rank is not None and not cancel.is_set() else None
            results.put(PositionSnapshot(key) if cancel.is_set() else PositionSnapshot(key, rows, at=moment, candidate_order=order))
        except Exception as exc:
            results.put(PositionSnapshot(key, error=str(exc)))

    def poll(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            return None
        self.pending = False
        return result

    def cancel(self):
        self._cancel.set()
