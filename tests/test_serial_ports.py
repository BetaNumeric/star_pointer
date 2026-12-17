"""Discovery and selection tests without opening any hardware serial ports."""
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App
from serial_ports import PortInfo, PortScan, PortScanner, discover_ports, normalize_ports


class DiscoveryTests(unittest.TestCase):
    def test_names_are_sorted_naturally_and_duplicates_keep_description(self):
        ports = [SimpleNamespace(device=device, description=description) for device, description in
                 [('COM10', 'Serial adapter'), ('COM2', None), ('COM2', 'Arduino'),
                  ('COM1', 'n/a'), ('', 'not a port')]]
        self.assertEqual(normalize_ports(ports),
                         (PortInfo('COM1', ''), PortInfo('COM2', 'Arduino'),
                          PortInfo('COM10', 'Serial adapter')))

    def test_missing_pyserial_identifies_the_interpreter(self):
        with patch.dict(sys.modules, {'serial': None, 'serial.tools': None}):
            with self.assertRaises(RuntimeError) as caught:
                discover_ports()
        self.assertIn(sys.executable, str(caught.exception))
        self.assertIn('.venv', str(caught.exception))

    def test_slow_discovery_is_nonblocking_and_does_not_overlap(self):
        entered, release = Event(), Event()
        now = [0.0]
        def discover():
            entered.set()
            release.wait(timeout=2)
            return (PortInfo('COM4', 'Arduino'),)
        scanner = PortScanner(discover=discover, clock=lambda: now[0])
        try:
            self.assertTrue(scanner.request())
            self.assertTrue(entered.wait(timeout=1))
            self.assertIsNone(scanner.poll())
            self.assertFalse(scanner.request(force=True))
            now[0] = 5
            self.assertTrue(scanner.slow)
        finally:
            release.set()
        result = scanner.results.get(timeout=1)
        self.assertEqual(result.ports, (PortInfo('COM4', 'Arduino'),))

    def test_transient_enumeration_error_recovers_on_a_later_scan(self):
        now = [0.0]
        discover = Mock(side_effect=[OSError('USB enumeration failed'),
                                    (PortInfo('COM4', 'Arduino'),)])
        scanner = PortScanner(discover=discover, clock=lambda: now[0])
        self.assertTrue(scanner.request())
        first = scanner.results.get(timeout=1)
        scanner.results.put(first)
        self.assertIn('USB enumeration failed', scanner.poll().error)
        self.assertFalse(scanner.request())
        now[0] = 2
        self.assertTrue(scanner.request())
        second = scanner.results.get(timeout=1)
        scanner.results.put(second)
        self.assertEqual(scanner.poll().ports, (PortInfo('COM4', 'Arduino'),))


class PortSelectionTests(unittest.TestCase):
    def setUp(self):
        root = tk.Tcl()
        self.app = App.__new__(App)
        self.app.root = root
        self.app.port = tk.StringVar(root)
        self.app.demo = tk.BooleanVar(root, value=False)
        self.app.port_status = tk.StringVar(root)
        self.app.port_box = {}
        self.app._port_labels = {}
        self.app._last_port_scan = None
        self.app.port_scanner = Mock(slow=False)
        self.app.controller = SimpleNamespace(transport=None)
        self.app.log = Mock()

    def test_late_board_is_selected_and_description_is_not_used_as_device(self):
        self.app._apply_port_scan(PortScan())
        self.assertIn('No serial ports', self.app.port_status.get())
        self.app._apply_port_scan(PortScan((PortInfo('COM4', 'USB-SERIAL CH340'),)))
        self.assertEqual(self.app.port_box['values'], ('COM4 — USB-SERIAL CH340',))
        self.assertEqual(self.app._selected_port(), 'COM4')
        self.assertIn('CH340', self.app.port_status.get())

    def test_multiple_boards_require_a_selection(self):
        self.app._apply_port_scan(PortScan((PortInfo('COM4', 'USB serial'),
                                           PortInfo('COM5', 'USB serial'))))
        self.assertEqual(self.app.port.get(), '')
        self.assertIn('2 serial ports', self.app.port_status.get())

    def test_connect_passes_only_the_device_name_to_pyserial(self):
        self.app._apply_port_scan(PortScan((PortInfo('COM4', 'USB-SERIAL CH340'),)))
        serial = SimpleNamespace(Serial=Mock(return_value=object()), SerialException=OSError)
        self.app.controller.connect = Mock()
        with patch.dict(sys.modules, {'serial': serial}):
            self.app.connect()
        self.assertEqual(serial.Serial.call_args.kwargs['port'], 'COM4')
        self.app.controller.connect.assert_called_once_with(serial.Serial.return_value)

    def test_open_failure_shows_how_to_resolve_a_busy_or_missing_port(self):
        self.app.port.set('COM4')
        serial = SimpleNamespace(Serial=Mock(side_effect=OSError('access denied')),
                                 SerialException=OSError)
        with patch.dict(sys.modules, {'serial': serial}), patch('app.messagebox.showerror') as show:
            self.app.connect()
        message = show.call_args.args[1]
        self.assertIn('COM4', message)
        self.assertIn('Serial Monitor', message)
        self.assertIn('current port', message)

    def test_typed_port_survives_empty_and_changed_lists(self):
        self.app.port.set('COM9')
        for result in (PortScan(), PortScan((PortInfo('COM4', 'Arduino'),))):
            self.app._apply_port_scan(result)
            self.assertEqual(self.app._selected_port(), 'COM9')
        self.assertIn('not found', self.app.port_status.get())

    def test_selected_port_survives_disappearance_and_return(self):
        board = PortScan((PortInfo('COM4', 'Arduino'),))
        self.app._apply_port_scan(board)
        self.app._apply_port_scan(PortScan())
        self.assertEqual(self.app.port.get(), 'COM4')
        self.app._apply_port_scan(board)
        self.assertEqual(self.app._selected_port(), 'COM4')

    def test_scan_error_preserves_existing_options_and_is_logged_once(self):
        self.app._apply_port_scan(PortScan((PortInfo('COM4', 'Arduino'),)))
        options = self.app.port_box['values']
        self.app.log.reset_mock()
        failed = PortScan(error='Port detection failed: driver error')
        self.app._apply_port_scan(failed)
        self.app._apply_port_scan(failed)
        self.assertEqual(self.app.port_box['values'], options)
        self.assertEqual(self.app._selected_port(), 'COM4')
        self.assertIn('driver error', self.app.port_status.get())
        self.app.log.assert_called_once()

    def test_completed_scan_cannot_change_an_active_port(self):
        self.app._apply_port_scan(PortScan((PortInfo('COM4', 'Arduino'),)))
        selected = self.app.port.get()
        self.app.controller.transport = object()
        self.app._apply_port_scan(PortScan((PortInfo('COM5', 'Different board'),)))
        self.assertEqual(self.app.port.get(), selected)
        self.assertEqual(self.app._selected_port(), 'COM4')

    def test_automatic_scans_stop_while_connected_or_in_demo(self):
        self.app.port_scanner.poll.return_value = None
        self.app._poll_ports()
        self.app.port_scanner.request.assert_called_once_with()
        for connected, demo in ((True, False), (False, True)):
            self.app.port_scanner.request.reset_mock()
            self.app.controller.transport = object() if connected else None
            self.app.demo.set(demo)
            self.app._poll_ports()
            self.app.port_scanner.request.assert_not_called()


if __name__ == '__main__': unittest.main()
