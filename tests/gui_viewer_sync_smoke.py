"""Real Tk -> status worker -> local viewer, using demo motors and saved orbits only.

Run normally for assertions, or --serve --port 8876 for browser QA (Enter stops).
"""
import argparse
from datetime import timedelta
import json
import math
from pathlib import Path
import sys
from threading import Event, Thread
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from orbit_visualizer import OrbitStore, VisualizerServer, fixed_position
from satellites import parse_catalog
from ui_fixture import demo_app
from viewer_sync import SyncReader


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serve', action='store_true')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    records = json.loads(Path(__file__).with_name('data').joinpath('satellite_omm.json').read_text())
    models = parse_catalog(records)
    moment = parse_utc('2019-12-09 20:42:00')
    x, y, z = fixed_position(next(iter(models.values())), moment)
    latitude = math.degrees(math.atan2(z, math.hypot(x, y)))
    longitude = (math.degrees(math.atan2(y, x))-3+180) % 360-180
    with demo_app() as session:
        app, root, pump = session.app, session.root, session.pump
        root.withdraw()
        catalog = session.catalog
        catalog.records, catalog.satellites, catalog.group = records, models, 'imported'
        app.satellite_browser._revision += 1
        started = time.monotonic()
        app.star_browser.latitude.set(str(latitude)); app.star_browser.longitude.set(str(longitude))
        app.star_browser.observer = lambda:(latitude, longitude, moment+timedelta(seconds=time.monotonic()-started))
        app.satellite_browser.observer = app.star_browser.observer
        app.satellite_browser.catalog_choice.set('Imported orbit file')
        app.satellite_browser._catalog_changed()
        pump(500)
        app.satellite_browser.follow_mode.set('Nearest distance')
        app.toggle_tracking(); pump(500)
        assert app.tracker.active and app.tracker.target_id in models, (app.tracker.status, app.controller.state, app.satellite_browser.positions)
        reader = SyncReader(session.sync_state, session.sync_catalog)
        state = reader.read()
        assert state['online'] and state['device']['demo']
        assert state['tracking']['target_id'] == app.tracker.target_id
        assert state['settings']['speed'] == 60 and state['settings']['gap_wait_seconds'] == 15
        assert set(reader.catalog(state)) == set(models)
        store = OrbitStore(desktop_cache=session.preferences, cache=session.sync_state.with_suffix('.unused'),
                           sample=session.sync_catalog, clock=lambda:moment)
        server = VisualizerServer(('127.0.0.1', args.port), store, sync=reader)
        thread = Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            synced, shared = server.servo()
            assert synced['online'] and shared.group == 'imported' and set(shared.models) == set(models)
            if args.serve:
                print(f'Isolated demo preview: http://127.0.0.1:{server.server_port} (Enter stops)', flush=True)
                stop = Event()
                Thread(target=lambda:(sys.stdin.readline(), stop.set()), daemon=True).start()
                def check():
                    if stop.is_set(): root.quit()
                    else: root.after(200, check)
                root.after(200, check)
                root.after(600_000, root.quit)
                root.mainloop()
            app.stop(); pump(300)
            stopped = reader.read()
            assert stopped['online'] and not stopped['tracking']['active']
            assert stopped['device']['pose']['mode'] == 'HOLD'
        finally:
            server.shutdown(); server.server_close(); thread.join(2)
    print('PASS: real Tk demo publishes the same catalog, tracked ID, pose, speed, gap settings and STOP state.')


if __name__ == '__main__': main()
