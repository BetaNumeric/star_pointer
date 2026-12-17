"""Control-only startup, following, and optional map rendering without hardware."""
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import UTC
from gui_tracking_smoke import MovingSatellite
from ui_fixture import demo_app


def main():
    satellite = MovingSatellite(1001, datetime.now(UTC), [False])
    with demo_app(satellites={1001: satellite}, control_only=True) as session:
        app, pump = session.app, session.pump
        pump(1500)
        assert not app.sky_plot.winfo_ismapped()
        assert app.sky_plot._animation_job is None
        assert app.star_browser._position_future is None
        assert app.object_notebook.index('current') == 1
        assert not app.satellite_browser.list_expanded
        app.satellite_browser.toggle_list()
        assert app.satellite_browser.tree.get_children()
        app.satellite_browser.toggle_list()
        app.satellite_browser._select_nearest('distance')
        assert not app.satellite_browser.list_expanded
        assert app.satellite_browser.selected == 1001
        assert app.controller.ready and app.controller.state.mode == 'HOLD'
        app.satellite_browser.follow_mode.set('Nearest distance')
        app.toggle_tracking()
        pump(1200)
        assert app.tracker.active and app.tracker.target_id == 1001

        app.show_map.set(True)
        app._apply_map_visibility()
        pump(2200)
        assert app.sky_plot.winfo_ismapped() and app.sky_plot._animation_job is not None
        assert app.star_browser.positions
        assert app.tracker.active

        app.show_map.set(False)
        app._apply_map_visibility()
        pump(700)
        assert app.sky_plot._animation_job is None and app.sky_plot._geometry is None
        assert app.tracker.active and app.controller.state.mode in {'HOLD', 'MOVING'}
        app.stop()
        pump(300)
        assert not app.tracker.active
    print('PASS: control-only startup, continuous following, optional map on/off, and STOP.')


if __name__ == '__main__':
    main()
