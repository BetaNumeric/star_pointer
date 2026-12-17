"""Tcl-only target fixtures and isolated real-Tk demo sessions."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from app import App
from satellites import SatelliteCatalog
from star_browser import StarBrowser
from viewer_sync import SyncPublisher
from deep_space import ProbeLoader


def offline_aircraft_feed():
    """Keep real-Tk smoke tests independent of public network services."""
    from datetime import datetime
    from aircraft import AircraftFeed
    from astronomy import UTC
    return AircraftFeed(download=lambda *_:((),datetime.now(UTC)))


@contextmanager
def demo_app(satellites=None, feed=None, pump_ms=250, control_only=False):
    """Run demo servos with temporary preferences, synthetic data and no network."""
    token = uuid4().hex
    files = [Path(tempfile.gettempdir())/f'star-pointer-gui-{token}-{name}.json'
             for name in ('observer', 'ui', 'catalog', 'pointer-state', 'pointer-catalog', 'deep-space')]
    observer, preferences, catalog_path, sync_state, sync_catalog, probe_cache = files
    catalog = SatelliteCatalog(catalog_path)
    if satellites is not None:
        catalog.satellites = dict(satellites)
    feed = feed if feed is not None else offline_aircraft_feed()
    root = app = None
    errors = []
    with ExitStack() as patches:
        patches.enter_context(patch('app.UI_SETTINGS', preferences))
        patches.enter_context(patch('app.SyncPublisher', lambda:SyncPublisher(sync_state, sync_catalog)))
        patches.enter_context(patch('satellite_browser.SatelliteCatalog', return_value=catalog))
        patches.enter_context(patch('app.StarBrowser', lambda *args, **kwargs:StarBrowser(*args, settings_path=observer, **kwargs)))
        patches.enter_context(patch('aircraft_browser.AircraftFeed', return_value=feed))
        patches.enter_context(patch('probe_browser.ProbeLoader', lambda:ProbeLoader(probe_cache,
            download=Mock(side_effect=OSError('Offline test fixture')))))
        patches.enter_context(patch('app.PortScanner', return_value=Mock(slow=False, poll=Mock(return_value=None))))
        try:
            root = tk.Tk()
            root.report_callback_exception = lambda *args:errors.append(args)
            app = App(root, demo=True, control_only=control_only)

            def pump(milliseconds=pump_ms):
                timer = root.after(milliseconds, root.quit)
                try:
                    root.mainloop()
                finally:
                    root.after_cancel(timer)
                    if not app._closed:
                        root.update_idletasks()

            yield SimpleNamespace(root=root, app=app, catalog=catalog,
                                  preferences=preferences, pump=pump, sync_state=sync_state, sync_catalog=sync_catalog)
        finally:
            try:
                if app is not None:
                    app.close()
                elif root is not None:
                    root.destroy()
            finally:
                for path in files:
                    path.unlink(missing_ok=True)
                    path.with_name(path.name+'.tmp').unlink(missing_ok=True)
        assert not errors, errors


def make_app(testcase):
    root = tk.Tcl()
    app = App.__new__(App)
    app.root = root
    app.demo = tk.BooleanVar(root, value=True)
    app.targets = [tk.StringVar(root, value='0'), tk.StringVar(root, value='0')]
    app.start_position = [tk.StringVar(root, value='0'), tk.StringVar(root, value='0')]
    app.sky_azimuth = tk.StringVar(root, value='90')
    app.sky_elevation = tk.StringVar(root, value='90')
    app.reference_azimuth = tk.StringVar(root, value='90')
    app.pan_clockwise = tk.BooleanVar(root, value=False)
    app.speed = tk.StringVar(root, value='8')
    app.laser_blank_slew = tk.BooleanVar(root, value=True)
    app.laser_label = tk.StringVar(root, value='Laser: OFF')
    app._laser_duty_change = None
    app.laser_output_title, app.laser_duty_scale = Mock(), Mock()
    app.sky_status = tk.StringVar(root)
    app.motion = tk.StringVar(root)
    app._target_mode = 'sky'
    app._selected_star = None
    app._selected_satellite = None
    app.satellite_browser = Mock()
    app.star_browser = Mock()
    app.object_notebook = Mock()
    app._syncing_targets = False
    app._last_live_mode = None
    app.sky_plot = Mock()
    app.mount_preview = Mock()
    app.aim_button = Mock()
    for name in ('connect_button', 'port_box', 'demo_check', 'center_button', 'enable_button', 'disable_button', 'laser_button', 'stop_button'):
        setattr(app, name, Mock())
    app.controller = SimpleNamespace(
        transport=object(), ready=True, pending=None,
        state=SimpleNamespace(mode='HOLD', pan=0, tilt=0),
        move=Mock(), arm=Mock(), resume=Mock(), stop=Mock(), disable=Mock())
    app.log = Mock()
    traces = []
    for variables, callback in ((app.targets, app._target_edited),
                                ((app.sky_azimuth, app.sky_elevation), app._sky_target_edited),
                                ((app.reference_azimuth, app.pan_clockwise), app._alignment_edited),
                                ((app.speed,), app._update_views)):
        for variable in variables:
            traces.append((variable, variable.trace_add('write', callback)))
    def cleanup():
        for variable, token in traces:
            variable.trace_remove('write', token)
    testcase.addCleanup(cleanup)
    app._sync_target()
    return app
