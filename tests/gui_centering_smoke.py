"""Real-Tk defaults and explicit centering/close, with demo servos only."""
from pathlib import Path
import sys
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ui_fixture import demo_app


def scenario(close_success):
    with demo_app(pump_ms=100) as session:
        root, app, pump = session.root, session.app, session.pump
        destroy = root.destroy = Mock(wraps=root.destroy)

        def offset():
            app.targets[0].set('60');app.targets[1].set('-30')
            assert app.aim()
            pump(1400)
            assert app.controller.state.mode == 'HOLD'

        pump(500)
        assert app.speed.get() == '60'
        assert not app.sky_plot.show_star_labels.get() and not app.sky_plot.show_satellite_labels.get()
        root.geometry('960x650');pump(300)
        assert app.center_button.winfo_ismapped()
        assert app.center_button.winfo_rootx()+app.center_button.winfo_width() <= root.winfo_rootx()+root.winfo_width()
        assert app.center_button.winfo_rooty()+app.center_button.winfo_height() <= root.winfo_rooty()+root.winfo_height()
        offset()
        if close_success:
            app.center_menu.invoke(1)
            pump(1800)
            assert destroy.called
            assert (app.controller.state.pan,app.controller.state.tilt) == (0,0)
            assert app.controller.transport is None
        else:
            app.center_menu.invoke(0);pump()
            assert app.centering.active and not app.centering.close_after
            for _ in range(18):
                pump()
                if not app.centering.active:break
            assert not destroy.called
            assert (app.controller.state.pan,app.controller.state.tilt) == (0,0)
            offset()
            app.center_menu.invoke(1);pump()
            assert app.centering.active and app.centering.close_after
            app.stop_button.invoke();pump(300)
            assert not app.centering.active and not app.centering.close_after and not destroy.called
            assert app.controller.state.mode == 'HOLD'
            pump(500)
            assert not destroy.called
            app.controller.move = Mock(wraps=app.controller.move)
            app.close()
            assert destroy.called
            app.controller.move.assert_not_called()


if __name__ == '__main__':
    scenario(False)
    scenario(True)
    print('PASS: labels off/default60, accessible Center menu, center without closing, STOP cancellation, confirmed center-and-close and immediate normal close.')
