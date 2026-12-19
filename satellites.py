"""SGP4 satellites, local horizon coordinates, and a cached CelesTrak catalog."""
from dataclasses import dataclass, field
from concurrent.futures import CancelledError
from datetime import datetime, timedelta
import csv
from http.client import HTTPException
import io
from itertools import islice
import json
import inspect
import math
import time
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Lock, Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from astronomy import UTC, local_sidereal_degrees, observer_coordinates

CATALOG_GROUPS = {
    "visual": "Bright satellites",
    "active": "All active satellites",
    "stations": "Space stations",
    "weather": "Weather satellites",
    "gnss": "Navigation satellites",
    "last-30-days": "Recent launches",
    "analyst": "Public analyst objects",
    "fengyun-1c-debris": "Fengyun 1C debris",
    "iridium-33-debris": "Iridium 33 debris",
    "cosmos-2251-debris": "Cosmos 2251 debris",
    "historical": "Retired and revived examples",
    "combined": "All loaded catalogs",
    "imported": "Imported orbit file",
}
DOWNLOAD_GROUPS = frozenset(("visual", "active", "stations", "weather", "gnss", "last-30-days", "analyst",
                             "fengyun-1c-debris", "iridium-33-debris", "cosmos-2251-debris"))
MAX_CATALOG_RECORDS = 100_000
MAX_CATALOG_BYTES = 64_000_000
MAX_CACHE_BYTES = MAX_CATALOG_BYTES*2
CACHE = Path(__file__).with_name(".satellites.json")
UPDATE_INTERVAL = timedelta(hours=2)
ORBIT_AGE_NOTICE = timedelta(days=7)


def nearest_satellites(positions, above_horizon=False):
    """Return the rows nearest zenith and nearest observer in a positioned catalog.

    Rows are (satellite, azimuth, elevation, slant_range_km). Zenith distance
    is 90 - elevation; physical distance is the observer-to-satellite range.
    Search text and servo reach do not change these geometric comparisons.
    """
    candidates = [row for row in positions if not above_horizon or row[2] >= 0]
    if not candidates:
        return None, None
    zenith = min(candidates, key=lambda row: (-row[2], row[3], row[0].norad))
    distance = min(candidates, key=lambda row: (row[3], -row[2], row[0].norad))
    return zenith, distance


def _sgp4():
    try:
        from sgp4.api import Satrec, jday, SGP4_ERRORS
        from sgp4 import omm
    except ImportError as exc:
        raise ValueError("Install requirements.txt in this Python environment to enable satellites (sgp4).") from exc
    return Satrec, jday, SGP4_ERRORS, omm


def utc(moment):
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("An explicit time zone is required.")
    return moment.astimezone(UTC)


@dataclass(frozen=True)
class Satellite:
    norad: int
    name: str
    epoch: datetime
    model: object
    _model_lock: object = field(default_factory=Lock, compare=False, repr=False)

    def position(self, latitude, longitude, moment):
        """Azimuth/elevation in degrees and slant range in km; sea-level WGS84.

        TEME rotates with GMST into an approximate Earth-fixed frame. UTC
        approximates UT1 and polar motion is omitted. No optical visibility
        (sunlight/shadow/daylight), refraction or light-time model is applied.
        """
        return OrbitFrame(latitude, longitude, moment).position(self)


class HorizonFrame:
    """Cache time and observer geometry for a whole catalog snapshot."""
    def __init__(self, latitude, longitude, moment):
        lat, lon = observer_coordinates(latitude, longitude)
        angle = math.radians(local_sidereal_degrees(moment, 0) + lon)
        self.cos, self.sin = math.cos(angle), math.sin(angle)
        lat = math.radians(lat)
        self.clat, self.slat = math.cos(lat), math.sin(lat)
        e2 = 6.69437999014e-3
        n = 6378.137/math.sqrt(1-e2*self.slat*self.slat)
        self.meridian, self.height = n*self.clat, n*(1-e2)*self.slat

    def project(self, position, minimum_up=None):
        x, y, z = position
        # Rotate straight from TEME to the observer's meridian.
        along = self.cos*x+self.sin*y-self.meridian
        dz = z-self.height
        up = self.clat*along+self.slat*dz
        if minimum_up is not None and up < minimum_up:
            return None
        east = -self.sin*x+self.cos*y
        north = -self.slat*along+self.clat*dz
        return (math.degrees(math.atan2(east, north)) % 360,
                math.degrees(math.atan2(up, math.hypot(east, north))), math.hypot(along, east, dz))


class OrbitFrame(HorizonFrame):
    def __init__(self, latitude, longitude, moment):
        moment = utc(moment)
        super().__init__(latitude, longitude, moment)
        _, jday, self.errors, _ = _sgp4()
        self.jd, self.fraction = jday(moment.year, moment.month, moment.day, moment.hour, moment.minute,
                                      moment.second + moment.microsecond/1e6)

    def position(self, satellite, minimum_up=None):
        with satellite._model_lock:
            error, position, _ = satellite.model.sgp4(self.jd, self.fraction)
        if error or not all(map(math.isfinite, position)):
            raise ValueError("Satellite position unavailable: " + self.errors.get(error, "invalid orbit"))
        return self.project(position, minimum_up)


def teme_to_horizontal(position, latitude, longitude, moment):
    return HorizonFrame(latitude, longitude, moment).project(position)


class DeferredOrbit:
    """Keep cached elements without allocating a native SGP4 model until used."""
    __slots__ = ('fields', 'model')

    def __init__(self, fields):
        self.fields, self.model = fields, None

    def initialize(self):
        if self.model is None:
            Satrec, _, _, omm = _sgp4()
            model = Satrec()
            try:
                omm.initialize(model, self.fields)
            except (TypeError, KeyError, OverflowError) as exc:
                raise ValueError("Invalid orbital elements.") from exc
            self.model, self.fields = model, None
        return self.model

    def sgp4(self, jd, fraction):
        return self.initialize().sgp4(jd, fraction)


def _parse_catalog_data(records, tolerant=False, *, defer_models=False):
    Satrec, _, _, omm = _sgp4()
    if not isinstance(records, list) or not records or len(records) > MAX_CATALOG_RECORDS:
        raise ValueError("Expected a nonempty CelesTrak OMM JSON catalog (up to 100,000 satellites).")
    satellites = {}
    accepted, skipped = [], 0
    for index, row in enumerate(records):
        if tolerant and index and index % 256 == 0:
            time.sleep(.001)
        try:
            if not isinstance(row, dict):
                raise ValueError()
            for key, expected in (("CENTER_NAME", "EARTH"), ("REF_FRAME", "TEME"),
                                  ("TIME_SYSTEM", "UTC"), ("MEAN_ELEMENT_THEORY", "SGP4")):
                if row.get(key, expected) != expected:
                    raise ValueError("Unsupported orbit frame or theory.")
            for key in ("MEAN_MOTION", "ECCENTRICITY", "INCLINATION", "RA_OF_ASC_NODE",
                        "ARG_OF_PERICENTER", "MEAN_ANOMALY", "BSTAR", "MEAN_MOTION_DOT", "MEAN_MOTION_DDOT"):
                if not math.isfinite(float(row[key])):
                    raise ValueError()
            if not 0 < float(row["MEAN_MOTION"]) < 20 or not 0 <= float(row["ECCENTRICITY"]) < 1:
                raise ValueError()
            if not 0 <= float(row["INCLINATION"]) <= 180:
                raise ValueError()
            epoch = datetime.fromisoformat(str(row["EPOCH"]).replace("Z", "+00:00"))
            epoch = epoch.replace(tzinfo=UTC) if epoch.tzinfo is None else utc(epoch)
            fields = dict(row, EPOCH=epoch.replace(tzinfo=None).isoformat(timespec="microseconds"))
            for key, fallback in (("CLASSIFICATION_TYPE", "U"), ("OBJECT_ID", ""),
                                  ("EPHEMERIS_TYPE", 0), ("ELEMENT_SET_NO", 0), ("REV_AT_EPOCH", 0)):
                fields[key] = fields.get(key) or fallback
            norad = int(row["NORAD_CAT_ID"])
            if norad <= 0:
                raise ValueError()
            if defer_models:
                # Check the optional integers now, so a defective saved record
                # can still be skipped before it reaches either renderer.
                for key in ('EPHEMERIS_TYPE', 'ELEMENT_SET_NO', 'REV_AT_EPOCH'):
                    int(fields[key])
                model = DeferredOrbit(fields)
            else:
                model = Satrec()
                omm.initialize(model, fields)
            satellite = Satellite(norad, str(row.get("OBJECT_NAME") or f"NORAD {norad}")[:80], epoch, model)
            if norad not in satellites or epoch > satellites[norad].epoch:
                satellites[norad] = satellite
            fields["OBJECT_NAME"] = satellite.name
            accepted.append(fields)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            if tolerant:
                skipped += 1
                continue
            raise ValueError("Invalid or unsupported satellite data in the OMM catalog.") from exc
    if not satellites:
        raise ValueError("No usable satellite data in the OMM catalog.")
    return satellites, accepted, skipped


def parse_catalog(records):
    """Strict parser for a complete OMM record list, retaining newest duplicates."""
    return _parse_catalog_data(records)[0]


def _read_bounded(path, limit=MAX_CATALOG_BYTES):
    with Path(path).open("rb") as source:
        data = source.read(limit+1)
    if len(data) > limit:
        raise ValueError(f"Orbit file is too large ({limit//1_000_000} MB maximum).")
    return data.decode("utf-8-sig")


def import_records(path):
    """Read OMM JSON/CSV, or convert a legacy 2/3-line TLE file to OMM records."""
    text = _read_bounded(path)
    if text.lstrip().startswith(('[', '{')):
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    if Path(path).suffix.lower() == '.csv':
        return _csv_records(text)
    Satrec, _, _, _ = _sgp4()
    from sgp4.exporter import export_omm
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    records, name, index = [], None, 0
    while index < len(lines):
        line = lines[index]
        if not line.startswith('1 '):
            name, index = line.removeprefix('0 '), index+1
            continue
        if index+1 >= len(lines) or not lines[index+1].startswith('2 '):
            raise ValueError("A TLE needs matching lines 1 and 2.")
        # Use the strict Python parser first; the accelerated parser is lenient.
        from sgp4.io import twoline2rv, verify_checksum
        from sgp4.earth_gravity import wgs72
        verify_checksum(line, lines[index+1])
        twoline2rv(line, lines[index+1], wgs72)
        model = Satrec.twoline2rv(line, lines[index+1])
        records.append(export_omm(model, name or f"NORAD {model.satnum}"))
        name, index = None, index+2
    parse_catalog(records)
    return records


def _csv_records(text):
    try:
        reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
        if not {'EPOCH', 'NORAD_CAT_ID', 'MEAN_MOTION'}.issubset(reader.fieldnames or ()):
            raise ValueError('Expected CelesTrak orbit data in CSV format.')
        return list(reader)
    except csv.Error as exc:
        raise ValueError('Malformed satellite CSV data.') from exc


def download_records(group="visual"):
    if group not in DOWNLOAD_GROUPS:
        raise ValueError("Choose a downloadable CelesTrak catalog.")
    url = f"https://celestrak.org/NORAD/elements/gp.php?FORMAT=csv&GROUP={group}"
    request = Request(url, headers={"User-Agent": "StarPointer/1.0 (desktop satellite map)"})
    try:
        with urlopen(request, timeout=30) as response:
            data = response.read(MAX_CATALOG_BYTES+1)
            if len(data) > MAX_CATALOG_BYTES:
                raise ValueError("Satellite catalog exceeds 64 MB.")
            return _csv_records(data.decode("utf-8-sig"))
    except HTTPError as exc:
        raise ValueError(f"CelesTrak returned HTTP {exc.code}. Try again later or import recent orbit data.") from exc
    except (OSError, HTTPException) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, TimeoutError):
            raise ValueError("CelesTrak did not respond in time. Try again later or import recent orbit data.") from exc
        raise ValueError("Could not reach CelesTrak. Check the connection or import recent orbit data.") from exc


@dataclass(frozen=True)
class CatalogResult:
    records: object = None
    satellites: object = None
    downloaded: datetime = None
    error: str = ""
    group: str = "visual"
    skipped: int = 0
    attempted: datetime = None


@dataclass
class _CatalogEntry:
    records: list = field(default_factory=list)
    satellites: dict = field(default_factory=dict)
    downloaded: datetime = None
    attempted: datetime = None
    skipped: int = 0
    message: str = ""


def _write_catalog(path, data, *, cooperative=False):
    temporary = path.with_name(path.name + ".tmp")
    try:
        if cooperative:
            parts = json.JSONEncoder(separators=(',', ':')).iterencode(data)
            with temporary.open("w", encoding="utf-8") as stream:
                while chunk := ''.join(islice(parts, 2048)):
                    stream.write(chunk)
        else:
            temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(path)
        return True
    except OSError:
        return False


class _CatalogWriter:
    """Write the newest queued cache without holding up the serial heartbeat."""
    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.latest = None
        self.running = False
        self.failed = False

    def queue(self, data):
        with self.lock:
            self.latest = data
            if not self.running:
                self.running = True
                Thread(target=self._write, daemon=True).start()

    def _write(self):
        while True:
            with self.lock:
                data, self.latest = self.latest, None
                if data is None:
                    self.running = False
                    return
            self.failed = not _write_catalog(self.path, data, cooperative=True)


class SatelliteCatalog:
    """Offline-selectable catalogs with per-source download limits and one cache."""
    def __init__(self, path=CACHE, download=None, clock=lambda: datetime.now(UTC), *,
                 defer_models=False, background_saves=False, bundled=None):
        self.path, self.download, self.clock = Path(path), download or download_records, clock
        self.defer_models = defer_models
        self._writer = _CatalogWriter(self.path) if background_saves else None
        self.group = "visual"
        self._entries = {}
        self.satellites, self.records = {}, []
        self.downloaded = self.attempted = None
        self.skipped = 0
        self.pending = False
        self.message = "Update or import orbit data to show satellites."
        self.results = SimpleQueue()
        self.available = True
        try:
            _sgp4()
        except ValueError as exc:
            self.available = False
            self.message = str(exc)
            return
        try:
            data = json.loads(_read_bounded(self.path, MAX_CACHE_BYTES))
            if not isinstance(data, dict):
                raise ValueError()
            groups = data.get("groups") if data.get("version") == 2 else {"visual": data}
            if not isinstance(groups, dict):
                raise ValueError()
            for group, saved in groups.items():
                if group not in CATALOG_GROUPS or group == "combined":
                    continue
                try:
                    self._entries[group] = self._read_entry(saved, defer_models=self.defer_models)
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue  # One damaged group must not hide other saved data.
            selected = data.get("selected_group", "visual")
            self.group = selected if selected in CATALOG_GROUPS else "visual"
        except (OSError, ValueError, TypeError, KeyError):
            pass
        if bundled:
            for group, saved in bundled.items():
                self._entries[group] = self._read_entry(saved, defer_models=self.defer_models)
        self._activate(self.group)

    @staticmethod
    def _read_entry(saved, *, defer_models=False):
        entry = _CatalogEntry()
        for name in ("downloaded", "attempted"):
            value = saved.get(name)
            setattr(entry, name, utc(datetime.fromisoformat(value)) if value else None)
        if saved.get("records"):
            entry.satellites, entry.records, rejected = _parse_catalog_data(saved["records"], tolerant=True,
                                                                           defer_models=defer_models)
            entry.skipped = max(0, int(saved.get("skipped", 0))) + rejected
            entry.message = "Loaded saved orbit data."
            if entry.skipped:
                entry.message += f" Skipped {entry.skipped} invalid/unsupported records."
        return entry

    @property
    def group_counts(self):
        return {key: len(entry.satellites) for key, entry in self._entries.items()}

    def saved_orbit(self, norad, through_date):
        """Find the newest saved elements for an object on or before a UTC date."""
        matches = (row for entry in tuple(self._entries.values()) for row in entry.records
                   if int(row['NORAD_CAT_ID']) == norad and row['EPOCH'][:10] <= through_date)
        return max(matches, key=lambda row: row['EPOCH'], default=None)

    @property
    def cache_write_failed(self):
        return bool(self._writer and self._writer.failed)

    @property
    def cache_write_pending(self):
        return bool(self._writer and self._writer.running)

    def _store_current(self):
        if self.group != "combined":
            self._entries[self.group] = _CatalogEntry(
                self.records, self.satellites, self.downloaded, self.attempted, self.skipped, self.message)

    def _combined(self):
        satellites, selected_records = {}, {}
        for entry in self._entries.values():
            records_by_id = {}
            for row in entry.records:
                norad = int(row["NORAD_CAT_ID"])
                previous = records_by_id.get(norad)
                if previous is None or row["EPOCH"] > previous["EPOCH"]:
                    records_by_id[norad] = row
            for norad, satellite in entry.satellites.items():
                if norad not in satellites or satellite.epoch > satellites[norad].epoch:
                    satellites[norad] = satellite
                    if norad in records_by_id:
                        selected_records[norad] = records_by_id[norad]
        count = sum(bool(entry.satellites) for entry in self._entries.values())
        return _CatalogEntry(list(selected_records.values()), satellites,
                             message=f"Combined {len(satellites)} satellites from {count} loaded catalogs.")

    def _activate(self, group):
        entry = self._combined() if group == "combined" else self._entries.setdefault(group, _CatalogEntry())
        self.group = group
        self.records, self.satellites = entry.records, entry.satellites
        self.downloaded, self.attempted, self.skipped = entry.downloaded, entry.attempted, entry.skipped
        self.message = entry.message or f"No saved data for {CATALOG_GROUPS[group]}. Update or import orbit data."

    def select_group(self, group, *, persist=True):
        """Switch cached view without a network request or dropping other catalogs."""
        if group not in CATALOG_GROUPS:
            raise ValueError("Unknown satellite catalog.")
        self._store_current()
        self._activate(group)
        if not self.available:
            try:
                _sgp4()
            except ValueError as exc:
                self.message = str(exc)
        if persist:
            self._save()

    def _save(self):
        self._store_current()
        groups = {}
        for group, entry in self._entries.items():
            groups[group] = dict(records=entry.records, skipped=entry.skipped,
                                 downloaded=entry.downloaded.isoformat() if entry.downloaded else None,
                                 attempted=entry.attempted.isoformat() if entry.attempted else None)
        data = dict(version=2, selected_group=self.group, groups=groups)
        if self._writer:
            self._writer.queue(data)
            return True
        return _write_catalog(self.path, data)

    def request(self, import_path=None, *, automatic=False):
        if self.pending or not self.available:
            return False
        if import_path is not None:
            sources = ('imported',)
        else:
            if self.group == 'combined':
                sources = tuple(group for group in CATALOG_GROUPS if group in DOWNLOAD_GROUPS
                                and group in self._entries and self._entries[group].records)
                if not sources:
                    if not automatic:
                        self.message = 'Choose a source catalog and Update to load orbit data.'
                    return False
            elif self.group in DOWNLOAD_GROUPS:
                sources = (self.group,)
            else:
                if not automatic:
                    self.message = ('Use Import to load an orbit file into this catalog.' if self.group == 'imported'
                                    else 'This example catalog is bundled with the controller.')
                return False
            now = self.clock()
            sources = tuple(group for group in sources if self._entries[group].attempted is None
                            or now-self._entries[group].attempted >= UPDATE_INTERVAL)
            if not sources:
                if not automatic:
                    saved = "Using saved data." if self.satellites else "No saved orbit data; Import is available."
                    self.message = saved + " CelesTrak updates are limited to once every 2 hours per catalog."
                return False
            for group in sources:
                self._entries[group].attempted = now
            if self.group in sources:
                self.attempted = now
            self._save()
        self.pending = True
        self.message = (f'Loading {CATALOG_GROUPS[sources[0]]}…' if len(sources) == 1
                        else f'Refreshing {len(sources)} loaded catalogs…')
        Thread(target=self._load, args=(import_path, sources, self.group), daemon=True).start()
        return True

    def _download(self, group):
        # Keep zero-argument injected providers usable in tests and integrations.
        candidate = getattr(self.download, "side_effect", None)
        candidate = candidate if callable(candidate) else self.download
        try:
            inspect.signature(candidate).bind(group)
        except (TypeError, ValueError):
            return self.download()
        return self.download(group)

    def _load(self, import_path, sources, requested_view):
        results = []
        for source in sources:
            attempted = self.clock() if import_path is None else None
            try:
                records = import_records(import_path) if import_path is not None else self._download(source)
                satellites, accepted, skipped = _parse_catalog_data(records, tolerant=True, defer_models=self.defer_models)
                results.append(CatalogResult(accepted, satellites, self.clock() if import_path is None else None,
                                             group=source, skipped=skipped, attempted=attempted))
            except Exception as exc:
                results.append(CatalogResult(error=str(exc), group=source, attempted=attempted))
        self.results.put((requested_view, results))

    def poll(self):
        try:
            requested_view, results = self.results.get_nowait()
        except Empty:
            return False
        self.pending = False
        self._store_current()
        view, failures = self.group, []
        for result in results:
            entry = self._entries.setdefault(result.group, _CatalogEntry())
            if result.attempted is not None:
                entry.attempted = result.attempted
            name = CATALOG_GROUPS[result.group]
            if result.error:
                entry.message = result.error  # Keep the source's previous usable data.
                failures.append(f'{name}: {result.error}')
                continue
            entry.records, entry.satellites = result.records, result.satellites
            entry.downloaded, entry.skipped = result.downloaded, result.skipped
            entry.message = f"Loaded {len(entry.satellites)} satellites from {name}."
            if result.skipped:
                entry.message += f" Skipped {result.skipped} invalid/unsupported records."
            if result.group == 'imported' and view == requested_view:
                view = 'imported'
        self._activate(view)
        if failures and (view == 'combined' or view == requested_view and results[0].group == 'imported'):
            self.message = ' · '.join(failures)
        if not self._save():
            self.message += " Could not save the cache; data remains available in this session."
        return True


@dataclass(frozen=True)
class SatellitePass:
    rise: object
    peak: datetime
    setting: object
    maximum_elevation: float
    track: tuple


def next_pass(satellite, latitude, longitude, start, hours=24, cancel=None, step_seconds=10,
              foreground_busy=None):
    """Next geometric horizon pass, including a pass already in progress.

    Scan at the chosen interval (10 seconds by default), refining horizon
    crossings to <1 second. Maximum elevation is sampled, and grazing passes
    shorter than the sampling interval can
    be missed. No prediction of naked-eye visibility is made.
    """
    start = utc(start)
    try:
        seconds = float(step_seconds)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError()
        step = timedelta(seconds=seconds)
        if step <= timedelta(0):
            raise ValueError()
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Pass sampling interval must be a finite positive duration.") from exc
    finish = start + timedelta(hours=hours)
    first = satellite.position(latitude, longitude, start)
    track = [(start, *first[:2])] if first[1] >= 0 else []
    rise = None
    best = (first[1], start) if track else (-90, start)
    previous = start
    def crossing(a, b, rising):
        while (b-a).total_seconds() > .5:
            middle = a+(b-a)/2
            above = satellite.position(latitude, longitude, middle)[1] >= 0
            if above == rising:
                b = middle
            else:
                a = middle
        return b
    moment = start
    steps = 0
    while moment < finish:
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        if steps % 128 == 0 and (cancel is not None or foreground_busy is not None):
            # Tk releases the GIL on each canvas call. A tight CPU worker can
            # otherwise repeatedly win it back and starve drawing/heartbeats.
            time.sleep(.001)
            while foreground_busy is not None and foreground_busy.is_set():
                if cancel is not None and cancel.is_set():
                    raise CancelledError()
                time.sleep(.002)
        steps += 1
        moment = min(finish, moment+step)
        az, el, distance = satellite.position(latitude, longitude, moment)
        if el >= 0:
            if not track:
                rise = crossing(previous, moment, True)
            track.append((moment, az, el))
            if el > best[0]:
                best = (el, moment)
        elif track:
            setting = crossing(previous, moment, False)
            return SatellitePass(rise, best[1], setting, best[0], tuple(track))
        previous = moment
    return SatellitePass(rise, best[1], None, best[0], tuple(track)) if track else None


def all_pass_tracks(satellites, latitude, longitude, start, cancel=None, step_seconds=10, progress=None):
    """Next 24 h horizon pass for every usable satellite, sampled for display."""
    satellites = tuple(satellites)
    tracks = {}
    last_progress = float('-inf')
    total = len(satellites)
    for processed, satellite in enumerate(satellites, 1):
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        try:
            prediction = next_pass(satellite, latitude, longitude, start, cancel=cancel, step_seconds=step_seconds)
        except ValueError:
            prediction = None
        if prediction is not None:
            track = prediction.track
            stride = max(1, (len(track)+118)//119)
            tracks[satellite.norad] = track[::stride] + (track[-1],)
        if progress is not None and processed % 20 == 0:
            now = time.monotonic()
            if processed < total and now-last_progress >= .5:
                progress(dict(tracks), processed, total)
                last_progress = now
    if progress is not None:
        progress(dict(tracks), total, total)
    return tracks
