"""Background next-target forecasts. Forecasts never command the controller."""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from datetime import timedelta
from queue import Empty, SimpleQueue
from threading import Event, Thread
import time

from satellite_tracking import GAP_WAIT_SECONDS, _solution, find_reentry, rank_candidates
from sky_geometry import UnreachableDirection


HORIZON_SECONDS = 300
SAMPLE_SECONDS = 5
REFRESH_SECONDS = 15


@dataclass(frozen=True)
class NextTarget:
    norad: int
    at: object
    azimuth: float
    elevation: float
    distance: float


@dataclass(frozen=True)
class ForecastResult:
    key: object
    prediction: object = None
    error: str = ""
    cancelled: bool = False


def forecast_next(satellites, mode, current_id, latitude, longitude, start,
                  alignment, speed, preferred_pan=0, cancel=None,
                  foreground_busy=None,
                  gap_wait_seconds=GAP_WAIT_SECONDS,
                  horizon_seconds=HORIZON_SECONDS, step_seconds=SAMPLE_SECONDS):
    """First different feasible winner in sampled future tracking rankings.

    Search every five seconds, then refine a detected change to a one-second
    bracket. Short transitions between coarse samples can be missed. The
    forecast estimates rankings/coverage, without modelling acquisition lag.
    """
    if mode not in {"nearest_zenith", "nearest_distance"}:
        return None
    if step_seconds <= 0 or horizon_seconds < 0:
        raise ValueError("Forecast sampling and horizon must be positive.")
    satellites = dict(satellites)

    def cooperate():
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        while foreground_busy is not None and foreground_busy.is_set():
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            time.sleep(.002)
        # Short CPU bursts prevent this optional forecast from repeatedly
        # winning the GIL while Tk draws individual map items.
        time.sleep(.001)

    def winner(moment, pan):
        positions = []
        for index, satellite in enumerate(satellites.values()):
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            if index % 128 == 0:
                cooperate()
            try:
                positions.append((satellite, *satellite.position(latitude, longitude, moment)))
            except ValueError:
                continue
        positioned = {row[0].norad:row for row in positions}
        if current_id in satellites and gap_wait_seconds > 0:
            try:
                _solution(satellites[current_id], latitude, longitude, moment, alignment, pan, speed)
            except UnreachableDirection:
                reentry = find_reentry(satellites[current_id], latitude, longitude, moment, alignment, pan,
                                       speed, gap_wait_seconds, cooperate)
                if reentry is not None and current_id in positioned:
                    _, az, el, distance = positioned[current_id]
                    return NextTarget(current_id, moment, az, el, distance), reentry.angles[0]
            except ValueError:
                pass
        for index, norad in enumerate(rank_candidates(positions, mode, alignment, satellites, cooperate)):
            if index % 16 == 0:
                cooperate()
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            try:
                angles = _solution(satellites[norad], latitude, longitude, moment, alignment, pan, speed)
            except ValueError:
                continue
            _, az, el, distance = positioned[norad]
            return NextTarget(norad, moment, az, el, distance), angles[0]
        return None, pan

    previous = start
    for seconds in range(0, horizon_seconds+1, step_seconds):
        moment = start+timedelta(seconds=seconds)
        result, next_pan = winner(moment, preferred_pan)
        if result is not None and result.norad != current_id:
            # Refine the first sampled handoff, while keeping forecast work
            # bounded and checking the entire catalog at each refined instant.
            left, right = previous, moment
            while (right-left).total_seconds() > 1:
                middle = left+(right-left)/2
                candidate, _ = winner(middle, preferred_pan)
                if candidate is not None and candidate.norad != current_id:
                    right, result = middle, candidate
                else:
                    left = middle
            return result
        previous, preferred_pan = moment, next_pan
    return None


class ForecastWorker:
    def __init__(self):
        self.pending = False
        self.results = SimpleQueue()
        self._cancel = Event()
        self.foreground_busy = Event()

    def request(self, key, **kwargs):
        if self.pending:
            return False
        self.pending = True
        self._cancel = Event()
        kwargs = dict(kwargs, satellites=dict(kwargs["satellites"]), cancel=self._cancel,
                      foreground_busy=self.foreground_busy)
        Thread(target=self._calculate, args=(self.results, key, kwargs), daemon=True).start()
        return True

    @staticmethod
    def _calculate(results, key, kwargs):
        try:
            results.put(ForecastResult(key, forecast_next(**kwargs)))
        except CancelledError:
            results.put(ForecastResult(key, cancelled=True))
        except Exception as exc:
            results.put(ForecastResult(key, error=str(exc)))

    def poll(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            return None
        self.pending = False
        return result

    def cancel(self):
        self._cancel.set()
