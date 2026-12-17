"""One-shot Windows location lookup, kept off the Tk/servo heartbeat thread."""
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
from threading import Thread

from astronomy import observer_coordinates


# Windows PowerShell/.NET Framework are shipped with supported desktop Windows.
# TryStart(false, ...) allows the normal Windows permission prompt; this never
# changes location/privacy settings or falls back to an IP-geolocation service.
WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$watcher = $null
try {
    Add-Type -AssemblyName System.Device
    $watcher = New-Object System.Device.Location.GeoCoordinateWatcher
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    $null = $watcher.TryStart($false, [TimeSpan]::FromSeconds(15))
    while ($watcher.Position.Location.IsUnknown -and
           $watcher.Permission -ne 'Denied' -and $deadline.Elapsed.TotalSeconds -lt 15) {
        Start-Sleep -Milliseconds 200
    }
    if ($watcher.Permission -eq 'Denied') {
        @{error='denied'} | ConvertTo-Json -Compress
    } elseif ($watcher.Position.Location.IsUnknown) {
        @{error='unavailable'} | ConvertTo-Json -Compress
    } elseif (([DateTimeOffset]::UtcNow - $watcher.Position.Timestamp).TotalMinutes -gt 5) {
        @{error='stale'} | ConvertTo-Json -Compress
    } else {
        $coordinate = $watcher.Position.Location
        @{latitude=$coordinate.Latitude; longitude=$coordinate.Longitude;
          accuracy=$coordinate.HorizontalAccuracy} | ConvertTo-Json -Compress
    }
} catch {
    @{error='unavailable'} | ConvertTo-Json -Compress
} finally {
    if ($null -ne $watcher) { $watcher.Stop(); $watcher.Dispose() }
}
"""


@dataclass(frozen=True)
class LocationFix:
    latitude: float
    longitude: float
    accuracy: float = None


@dataclass(frozen=True)
class LocationResult:
    fix: LocationFix = None
    error: str = ""


def read_device_location():
    if sys.platform != "win32":
        raise RuntimeError("Device location is available on Windows. Enter coordinates manually on this system.")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        completed = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", WINDOWS_SCRIPT],
            capture_output=True, text=True, timeout=25,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Location lookup timed out. Try again or enter coordinates manually.") from exc
    except OSError as exc:
        raise RuntimeError("Windows location could not start. Enter coordinates manually.") from exc
    if completed.returncode:
        raise RuntimeError("Windows location could not start. Enter coordinates manually.")
    try:
        data = json.loads(completed.stdout)
        if not isinstance(data, dict):
            raise ValueError()
        error = data.get("error")
        if error:
            messages = {
                "denied": "Location access denied. Check Windows Settings > Privacy & security > Location, including desktop app access.",
                "unavailable": "Windows could not find a location. Check Location services or enter coordinates manually.",
                "stale": "Windows only has an old location. Try again or enter coordinates manually.",
            }
            raise RuntimeError(messages.get(error, messages["unavailable"]))
        lat, lon = observer_coordinates(data["latitude"], data["longitude"])
        accuracy = data.get("accuracy")
        accuracy = float(accuracy) if accuracy is not None else float("nan")
        if not math.isfinite(accuracy) or accuracy < 0:
            accuracy = None
        return LocationFix(lat, lon, accuracy)
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("Windows returned an invalid location. Enter coordinates manually.") from exc


class LocationRequest:
    def __init__(self, locate=read_device_location):
        self.locate = locate
        self.pending = False
        self.results = SimpleQueue()

    def request(self):
        if self.pending:
            return False
        self.pending = True
        Thread(target=self._lookup, daemon=True).start()
        return True

    def _lookup(self):
        try:
            result = LocationResult(fix=self.locate())
        except Exception as exc:
            result = LocationResult(error=str(exc))
        self.results.put(result)

    def poll(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            return None
        self.pending = False
        return result
