"""Isolated saved-orbit server for the optional WebGL browser regression check."""
import argparse
import json
from pathlib import Path
import sys
import time
from datetime import timedelta
from threading import Thread
from uuid import uuid4
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orbit_visualizer import OrbitStore, VisualizerServer
from satellites import parse_catalog
from aircraft import AircraftFeed, parse_aircraft

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--port', type=int, default=8876)
args = parser.parse_args()
sample = Path(__file__).resolve().parents[1]/'visualizer/data/sample-orbits.json'
records = json.loads(sample.read_text())['records']
epochs = sorted(s.epoch for s in parse_catalog(records).values())
started = time.monotonic()
def fixture_clock():
    return epochs[len(epochs)//2] + timedelta(seconds=time.monotonic()-started)

def fixture_aircraft(lat, lon, radius):
    now = fixture_clock()
    return parse_aircraft(dict(now=now.timestamp()*1000, ac=[dict(hex='abcdef', flight='DEMO123', r='D-TEST', t='A320',
        lat=lat+.01, lon=lon+(time.monotonic()-started)*.0003, alt_geom=32808.4, alt_baro=32000, seen_pos=.2, gs=300)]))
review = sample.parents[2]/'.review'
review.mkdir(exist_ok=True)
token = uuid4().hex
desktop, cache = (review/f'render-server-{token}-{name}.json' for name in ('desktop', 'viewer'))
server = None
try:
    store = OrbitStore(desktop_cache=desktop, cache=cache, sample=sample, clock=fixture_clock)
    server = VisualizerServer(('127.0.0.1', args.port), store, aircraft_feed=AircraftFeed(download=fixture_aircraft), aircraft_clock=fixture_clock)
    worker = Thread(target=server.serve_forever, daemon=True); worker.start()
    print(f'Isolated render test: http://127.0.0.1:{server.server_port} (Enter stops)', flush=True)
    sys.stdin.readline()
finally:
    if server is not None:
        server.shutdown(); server.server_close(); worker.join(2)
    for path in (desktop, cache):
        path.unlink(missing_ok=True)
        path.with_name(path.name+'.tmp').unlink(missing_ok=True)
