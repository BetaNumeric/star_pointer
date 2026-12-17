#!/usr/bin/env python3
"""Sky map and pan/tilt GUI. Run: python app.py [--demo]. Python 3.9+ and Tk."""
import argparse
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk, messagebox

from controller import Controller, DEFAULT_LASER_DUTY, DEFAULT_SPEED, LIMITS, SPEED_LIMITS, validate_target
from centering import Centering
from aircraft_browser import AircraftBrowser
from simulator import SimulatedTransport
from mount_view import MountPreview
from serial_ports import PortScanner
from sky_geometry import Alignment, mount_to_sky, sky_to_mount
from sky_view import SkyPlot
from star_browser import StarBrowser
from satellite_browser import SatelliteBrowser
from probe_browser import ProbeBrowser
from deep_space import PROBES
from satellite_tracking import Tracker
from satellite_forecast import ForecastWorker, REFRESH_SECONDS
from ui_theme import get_palette
from ui_activity import foreground_work, wheel_direction
from ui_widgets import Tooltip, fit_startup_window
from slew_path import plan_slew
from viewer_sync import SyncPublisher
from aircraft_avoidance import beam_directions, blocking_aircraft
from astronomy import UTC

UI_SETTINGS = Path(__file__).with_name(".ui.json")


def load_ui_flag(name, default, path=None):
    try:
        value = json.loads(Path(path or UI_SETTINGS).read_text(encoding="utf-8"))[name]
        return value if isinstance(value, bool) else default
    except (OSError, ValueError, TypeError, KeyError):
        return default


def load_dark_mode(path=None):
    return load_ui_flag('dark_mode', True, path)


class App:
    def __init__(self, root, demo=False, control_only=False):
        self.root = root
        self.root.title("Star Pointer")
        self.root.geometry("1000x760" if control_only else "1200x800")
        self.root.minsize(960, 650)
        if sys.platform == 'win32':
            self._startup_binding = self.root.bind('<Map>', self._place_startup_window, add=True)
        self.dark_mode = tk.BooleanVar(value=load_dark_mode())
        self.show_map = tk.BooleanVar(value=not control_only)
        self.auto_refresh_catalogs = tk.BooleanVar(value=load_ui_flag('auto_refresh_catalogs', True))
        self.palette = get_palette(self.dark_mode.get())
        self.root.configure(bg=self.palette["bg"])
        self.controller = Controller(self.log)
        self.service_connection = self.controller.tick
        self.centering = Centering(self.controller)
        self._center_notice = ""
        self._poll_job = self._demo_connect_job = None
        self._closed = False
        self.tracker = Tracker(self.controller)
        self._forecast_worker = ForecastWorker()
        self.foreground_busy = self._forecast_worker.foreground_busy
        self._forecast_context = self._forecast_key = None
        self._forecast_serial = 0
        self._forecast_next = self._forecast_refresh_at = None
        self._forecast_status = ""
        self._slew_key = None
        self._tracking_context = None
        self._tracking_selection = False
        self._tracking_source = 'satellite'
        self._map_expanded = False
        self._fullscreen = False
        self._expanded_before_fullscreen = False
        self.port = tk.StringVar()
        self.port_status = tk.StringVar(value="Looking for serial ports…")
        self.port_scanner = PortScanner()
        self._port_labels = {}
        self._last_port_scan = None
        self.demo = tk.BooleanVar(value=demo)
        self.motion = tk.StringVar(value="Disconnected")
        self.targets = [tk.StringVar(value="0.0"), tk.StringVar(value="0.0")]
        self.speed = tk.StringVar(value=f"{DEFAULT_SPEED:g}")
        self.laser_blank_slew = tk.BooleanVar(value=True)
        self.laser_label = tk.StringVar(value='Laser: —')
        self.laser_duty = tk.DoubleVar(value=DEFAULT_LASER_DUTY)
        self.laser_duty_label = tk.StringVar(value=f'{DEFAULT_LASER_DUTY}%')
        self._laser_duty_change = None
        self.aircraft_guard_status = tk.StringVar(value='Off')
        self._aircraft_guard_blocked = False
        self._aircraft_clear_after = 0.
        self.sky_azimuth = tk.StringVar(value="90.0")
        self.sky_elevation = tk.StringVar(value="90.0")
        self.reference_azimuth = tk.StringVar(value="90.0")
        self.pan_clockwise = tk.BooleanVar(value=False)
        self.start_position = [tk.StringVar(value="0"), tk.StringVar(value="0")]
        self.sky_status = tk.StringVar()
        self._target_mode = "sky"
        self._selected_star = None
        self._selected_satellite = None
        self._selected_probe = None
        self.satellite_browser = None
        self.probe_browser = None
        self.aircraft_browser = None
        self._syncing_targets = False
        self._auto_enable_demo = False
        self._last_live_mode = None
        self._keyboard_navigation = False
        self._focus_reveal_job = None
        self._sidebar_canvases = []
        self._sidebar_pages = {}
        self._styling()
        self._build()
        for view in (self.sky_plot, self.star_browser, self.satellite_browser, self.aircraft_browser):
            view.service_connection = self.controller.tick
        self._apply_map_visibility()
        self.controller.before_move = lambda pan, tilt, speed:self._poll_aircraft_guard((pan, tilt), speed)
        self.controller.before_laser_on = self._poll_aircraft_guard
        self._bind_input_wheels(self.root)
        for variable in (self.star_browser.latitude, self.star_browser.longitude, self.star_browser.live):
            variable.trace_add("write", self._tracking_observer_edited)
        self.star_browser.time_text.trace_add("write", self._tracking_time_edited)
        self.dark_mode.trace_add("write", self._theme_changed)
        self.auto_refresh_catalogs.trace_add('write', self._save_ui_settings)
        for v in self.targets:
            v.trace_add("write", self._target_edited)
        for v in (self.sky_azimuth, self.sky_elevation):
            v.trace_add("write", self._sky_target_edited)
        self.speed.trace_add("write", self._update_views)
        for v in (self.reference_azimuth, self.pan_clockwise):
            v.trace_add("write", self._alignment_edited)
        self._sync_target()
        self.refresh_ports()
        self.port.trace_add("write", lambda *_: self._update_port_status())
        self.demo.trace_add("write", self._demo_changed)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", self._escape)
        self.root.bind("<F10>", lambda event: self.toggle_map_expanded())
        self.root.bind("<F11>", lambda event: self.toggle_fullscreen())
        self.viewer_sync = SyncPublisher()
        self._poll_job = self.root.after(20, self.poll)
        if demo:
            self._demo_connect_job = self.root.after(100, self.connect)

    def _place_startup_window(self, event):
        if event.widget is self.root:
            self.root.unbind('<Map>', self._startup_binding)
            fit_startup_window(self.root)

    def _styling(self):
        p = self.palette
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=p["bg"], foreground=p["text"], font=("Arial", 10),
                        bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"],
                        troughcolor=p["bg"], selectbackground=p["selection"], selectforeground=p["selection_text"])
        style.configure("TFrame", background=p["bg"])
        style.configure("Card.TFrame", background=p["surface"])
        style.configure("TLabel", background=p["bg"], foreground=p["text"])
        style.configure("Card.TLabel", background=p["surface"], foreground=p["text"])
        style.configure("Muted.TLabel", foreground=p["muted"])
        style.configure("CardMuted.TLabel", background=p["surface"], foreground=p["muted"], font=("Arial", 10))
        style.configure("Header.TLabel", font=("Arial", 16, "bold"))
        style.configure("Axis.TLabel", background=p["surface"], font=("Arial", 13, "bold"))
        style.configure("Value.TLabel", background=p["surface"], font=("Arial", 18, "bold"), foreground=p["accent"])
        style.configure("TButton", background=p["field"], foreground=p["text"], padding=(10, 6))
        style.map("TButton", background=[("disabled", p["surface"]), ("active", p["border"])],
                  foreground=[("disabled", p["disabled"])])
        style.configure("TMenubutton", background=p["field"], foreground=p["text"], padding=(10, 6))
        style.map("TMenubutton", background=[("disabled", p["surface"]), ("active", p["border"])],
                  foreground=[("disabled", p["disabled"])])
        style.configure("Disclosure.TButton", padding=(4, 2), background=p["bg"], foreground=p["muted"])
        style.configure("MapDisclosure.TButton", padding=(4, 2), background=p["surface"], foreground=p["muted"])
        style.configure("MapIcon.TButton", padding=(5, 2), background=p["surface"],
                        foreground=p["text"], font=("Arial", 14))
        accent_text = p["accent_text"]
        style.configure("Accent.TButton", background=p["accent"], foreground=accent_text)
        style.map("Accent.TButton", background=[("disabled", p["border"]), ("active", p["accent_active"])],
                  foreground=[("disabled", p["disabled"]), ("!disabled", accent_text)])
        style.configure("Stop.TButton", background="#a83242", foreground="#ffffff", font=("Arial", 11, "bold"))
        style.map("Stop.TButton", background=[("disabled", p["border"]), ("active", "#c43e52")],
                  foreground=[("disabled", p["disabled"]), ("!disabled", "#ffffff")])
        for name, background in (("TCheckbutton", p["bg"]), ("Card.TCheckbutton", p["surface"])):
            style.configure(name, background=background, foreground=p["text"],
                            indicatorbackground=p["field"], indicatorforeground=p["text"])
            style.map(name, background=[("active", background)], foreground=[("disabled", p["disabled"])],
                      indicatorbackground=[("selected", p["accent"]), ("!selected", p["field"])],
                      indicatorforeground=[("selected", accent_text), ("!selected", p["text"])])
        for name in ("TEntry", "TSpinbox", "TCombobox"):
            style.configure(name, padding=5, background=p["field"], fieldbackground=p["field"],
                            foreground=p["text"], insertcolor=p["text"], arrowcolor=p["text"])
            style.map(name, fieldbackground=[("disabled", p["surface"]), ("readonly", p["field"])],
                      foreground=[("disabled", p["muted"]), ("readonly", p["text"])],
                      selectbackground=[("!disabled", p["selection"])],
                      selectforeground=[("!disabled", p["selection_text"])])
        style.configure("Treeview", background=p["field"], fieldbackground=p["field"],
                        foreground=p["text"], bordercolor=p["border"], rowheight=24)
        style.map("Treeview", background=[("selected", p["selection"])],
                  foreground=[("selected", p["selection_text"])])
        style.configure("Treeview.Heading", background=p["surface"], foreground=p["muted"], font=("Arial", 9, "bold"))
        style.map("Treeview.Heading", background=[("active", p["border"])])
        style.configure("TNotebook", background=p["bg"], bordercolor=p["border"])
        style.configure("TNotebook.Tab", background=p["bg"], foreground=p["muted"], padding=(10, 6))
        style.map("TNotebook.Tab", background=[("selected", p["surface"]), ("active", p["field"])],
                  foreground=[("selected", p["text"]), ("active", p["text"])])
        style.configure("TScrollbar", background=p["field"], troughcolor=p["bg"], arrowcolor=p["muted"])
        style.map("TScrollbar", background=[("active", p["border"])])
        style.configure("Horizontal.TScale", background=p["surface"], troughcolor=p["border"])
        for option, color in (("background", p["field"]), ("foreground", p["text"]),
                              ("selectBackground", p["selection"]), ("selectForeground", p["selection_text"])):
            self.root.option_add("*TCombobox*Listbox." + option, color)

    def _theme_changed(self, *_):
        self.palette = p = get_palette(self.dark_mode.get())
        self._styling()
        self.root.configure(bg=p["bg"])
        for canvas in self._sidebar_canvases:
            canvas.configure(bg=p["bg"])
        self.sky_plot.set_theme(p)
        self.mount_preview.set_theme(p)
        self.activity.configure(bg=p["field"], fg=p["muted"], insertbackground=p["text"],
                                selectbackground=p["selection"], selectforeground=p["selection_text"])
        self.center_menu.configure(bg=p["field"], fg=p["text"], activebackground=p["selection"], activeforeground=p["selection_text"])
        # A combobox popdown that already exists keeps its native list colors.
        pending = [self.root]
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            if isinstance(widget, ttk.Combobox):
                try:
                    popdown = self.root.tk.call("ttk::combobox::PopdownWindow", str(widget))
                    self.root.tk.call(str(popdown)+".f.l", "configure", "-background", p["field"],
                                      "-foreground", p["text"], "-selectbackground", p["selection"],
                                      "-selectforeground", p["selection_text"])
                except tk.TclError:
                    pass
        self._save_ui_settings()

    def _save_ui_settings(self, *_):
        try:
            settings = dict(dark_mode=self.dark_mode.get(), auto_refresh_catalogs=self.auto_refresh_catalogs.get())
            UI_SETTINGS.write_text(json.dumps(settings) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _build(self):
        p = self.palette
        # The map and primary actions stay fixed; only supporting controls scroll.
        footer = ttk.Frame(self.root, padding=(12, 8))
        footer.pack(side="bottom", fill="x")
        footer.columnconfigure(0, weight=1)
        status = ttk.Frame(footer)
        status.grid(row=0, column=0, sticky="ew")
        self.target_readout = ttk.Label(status, textvariable=self.sky_status, wraplength=520)
        self.target_readout.pack(anchor="w")
        self.motion_readout = ttk.Label(status, textvariable=self.motion, style="Muted.TLabel", wraplength=520)
        self.motion_readout.pack(anchor="w")
        def wrap_status(event):
            for label in (self.target_readout, self.motion_readout):
                label.configure(wraplength=max(180, event.width))
        status.bind("<Configure>", wrap_status)
        self.aim_button = ttk.Button(footer, text="Aim", style="Accent.TButton", command=self.aim, width=8)
        self.aim_button.grid(row=0, column=1, padx=(10, 0))
        self.center_button = ttk.Menubutton(footer, text="Center")
        self.center_button.grid(row=0, column=2, padx=(8, 0))
        self.center_menu = tk.Menu(self.center_button, tearoff=False, bg=p["field"], fg=p["text"],
                                   activebackground=p["selection"], activeforeground=p["selection_text"])
        self.center_menu.add_command(label="Move to center", command=self.start_centering)
        self.center_menu.add_command(label="Center & close", command=lambda:self.start_centering(close_after=True))
        self.center_button.configure(menu=self.center_menu)
        self.enable_button = ttk.Button(footer, text="Enable", command=self.enable)
        self.enable_button.grid(row=0, column=3, padx=(8, 0))
        self.disable_button = ttk.Button(footer, text="Disable", command=self.disable)
        self.disable_button.grid(row=0, column=4, padx=8)
        self.laser_button = ttk.Button(footer, textvariable=self.laser_label, command=self.toggle_laser, width=13)
        self.laser_button.grid(row=0, column=5, padx=(0, 8))
        self.stop_button = ttk.Button(footer, text="STOP · Esc", style="Stop.TButton", command=self.stop)
        self.stop_button.grid(row=0, column=6)

        self.header = header = ttk.Frame(self.root, padding=(12, 10, 12, 5))
        header.pack(side="top", fill="x")
        connection = ttk.Frame(header)
        connection.pack(fill="x")
        ttk.Label(connection, text="Star Pointer", style="Header.TLabel").pack(side="left", padx=(0, 20))
        ttk.Label(connection, text="Port").pack(side="left", padx=(0, 8))
        self.port_box = ttk.Combobox(connection, textvariable=self.port, width=27,
                                    postcommand=self.refresh_ports)
        self.port_box.pack(side="left", fill="x", expand=True)
        self.connect_button = ttk.Button(connection, text="Connect", command=self.connect)
        self.connect_button.pack(side="left", padx=8)
        self.demo_check = ttk.Checkbutton(connection, text="Demo", variable=self.demo)
        self.demo_check.pack(side="left")
        self.theme_button = ttk.Checkbutton(connection, text="Dark mode", variable=self.dark_mode)
        self.theme_button.pack(side="right", padx=(18, 0))
        ttk.Checkbutton(connection, text="Sky map", variable=self.show_map,
                        command=self._apply_map_visibility).pack(side="right", padx=(12, 0))
        ttk.Label(header, textvariable=self.port_status, style="Muted.TLabel", wraplength=1100).pack(anchor="w", pady=(4, 0))

        self.workspace = workspace = ttk.Frame(self.root, padding=(12, 4, 12, 4))
        workspace.pack(side="top", fill="both", expand=True)
        workspace.rowconfigure(0, weight=1)
        workspace.columnconfigure(0, weight=1)
        workspace.columnconfigure(1, minsize=350)
        self.sky_plot = SkyPlot(workspace, on_pick=self._pick_sky_direction, on_star=self._select_star,
                                on_satellite=self._select_satellite, theme=p, on_aircraft=self._inspect_aircraft,
                                rendering=self.show_map.get())
        self.sky_plot.foreground_busy = self.foreground_busy
        self.sky_plot.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.fullscreen_button = ttk.Button(self.sky_plot.actions, text="⛶", width=2, style="MapIcon.TButton",
                                           command=self.toggle_fullscreen)
        self.fullscreen_button.pack(side="left", padx=2)
        self.fullscreen_hint = Tooltip(self.fullscreen_button, "Full screen · F11")
        self.expand_map_button = ttk.Button(self.sky_plot.actions, text="›", width=2, style="MapIcon.TButton",
                                           command=self.toggle_map_expanded)
        self.expand_map_button.pack(side="left", padx=(6, 0))
        self.panel_hint = Tooltip(self.expand_map_button, "Hide right panel · F10")
        self.sidebar_panel = right = ttk.Frame(workspace)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        speed_row = ttk.Frame(right, padding=(10, 5))
        speed_row.grid(row=0, column=0, sticky="ew")
        ttk.Label(speed_row, text="Speed °/s per axis").pack(side="left")
        self.speed_entry = ttk.Spinbox(speed_row, from_=SPEED_LIMITS[0], to=SPEED_LIMITS[1],
                                        increment=.5, textvariable=self.speed, width=8)
        self.speed_entry.pack(side="right")
        self.object_notebook = notebook = ttk.Notebook(right)
        notebook.grid(row=1, column=0, sticky="nsew")
        stars = self._sidebar_page(notebook, "Stars", stretch=True)
        spacecraft = self._sidebar_page(notebook, "Spacecraft")
        direction = self._sidebar_page(notebook, "Direction")
        setup = self._sidebar_page(notebook, "Setup")
        aircraft = self._sidebar_page(notebook, "Aircraft")
        self.aircraft_page = self.object_notebook.tabs()[4]
        if not self.show_map.get():
            notebook.select(1)
        self.sidebar_canvas, self.sidebar = self._sidebar_pages[str(notebook.tabs()[0])]
        notebook.bind("<<NotebookTabChanged>>", self._sidebar_tab_changed)
        self.root.bind("<MouseWheel>", self._scroll_sidebar)
        self.root.bind("<Button-4>", self._scroll_sidebar)
        self.root.bind("<Button-5>", self._scroll_sidebar)
        self.root.bind("<ButtonPress-1>", self._sidebar_mouse_interaction, add=True)
        self.root.bind("<KeyPress>", self._sidebar_key_interaction, add=True)
        self.root.bind("<FocusIn>", self._reveal_sidebar_focus)
        preview = ttk.Frame(right)
        preview.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.mount_preview_toggle = ttk.Button(preview, text="▸ Mount preview", style="Disclosure.TButton",
                                               command=self.toggle_mount_preview)
        self.mount_preview_toggle.pack(anchor="w")
        self.mount_preview = MountPreview(preview, height=110, theme=p, show_title=False)

        self.star_browser = StarBrowser(
            self.root, self.sky_plot, self._select_star, self._observer_refreshed,
            calculate_positions=lambda: self.show_map.get() or self.object_notebook.index("current") == 0)
        self.star_browser.foreground_busy = self.foreground_busy
        self.star_browser.pack(side="top", fill="x", before=workspace, padx=12, pady=(0, 6))

        target = ttk.Frame(direction, padding=(12, 8))
        target.pack(fill="x")
        ttk.Label(target, text="Sky direction", style="Axis.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        for col, (label, variable, low, high) in enumerate((
                ("Azimuth °", self.sky_azimuth, 0, 360),
                ("Elevation °", self.sky_elevation, 0, 90))):
            target.columnconfigure(col, weight=1)
            ttk.Label(target, text=label).grid(row=1, column=col, sticky="w")
            entry = ttk.Spinbox(target, from_=low, to=high, increment=.5,
                                textvariable=variable, width=9)
            entry.grid(row=2, column=col, sticky="ew", padx=(0, 8), pady=(3, 8))
            entry.bind("<Return>", lambda event: self.aim())
        ttk.Label(target, text="Mount angles", style="Axis.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 6))
        for axis, label in enumerate(("P1 pan °", "P3 tilt °")):
            ttk.Label(target, text=label).grid(row=4, column=axis, sticky="w")
            ttk.Spinbox(target, from_=LIMITS[axis][0], to=LIMITS[axis][1], increment=1,
                        textvariable=self.targets[axis], width=9).grid(row=5, column=axis, sticky="ew", padx=(0, 8), pady=3)
        ttk.Label(target, text="Coordinates and mount angles describe the same target. Use Aim to move.",
                  style="Muted.TLabel", wraplength=290).grid(row=6, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.star_browser.build_list(stars)
        self.space_notebook = ttk.Notebook(spacecraft)
        self.space_notebook.pack(fill='both', expand=True)
        satellites, probes = ttk.Frame(self.space_notebook), ttk.Frame(self.space_notebook)
        self.space_notebook.add(satellites, text='Earth orbit')
        self.space_notebook.add(probes, text='Deep space')
        self.satellite_browser = SatelliteBrowser(satellites, self.sky_plot, self.star_browser.observer,
                                                   self._select_satellite, self._sync_target,
                                                   live=self.star_browser.live.get, on_track=self.toggle_tracking,
                                                   on_context_change=self._tracking_settings_changed,
                                                   auto_refresh=self.auto_refresh_catalogs,
                                                   automatic_allowed=lambda: not self.demo.get(),
                                                   following=lambda: self.tracker.active,
                                                   compact=not self.show_map.get())
        self.satellite_browser.pack(fill="both", expand=True)
        self.satellite_browser.foreground_busy = self.foreground_busy
        self.probe_browser = ProbeBrowser(probes, self.sky_plot, lambda:self.star_browser.observer(),
                                         self._select_probe, self._sync_target, self.toggle_probe_follow)
        self.probe_browser.pack(fill='both', expand=True)
        self.sky_plot.on_probe = self._select_probe
        self.aircraft_browser = AircraftBrowser(aircraft,self.sky_plot,self.star_browser.observer,self.star_browser.live.get)
        self.aircraft_browser.foreground_busy = self.foreground_busy
        self.aircraft_browser.pack(fill='both',expand=True)

        setup_panel = ttk.Frame(setup, padding=(12, 8))
        setup_panel.pack(fill="x")
        setup = setup_panel
        ttk.Label(setup, text="Mount setup", style="Axis.TLabel").pack(anchor="w", pady=(0, 6))
        alignment = ttk.Frame(setup)
        alignment.pack(fill="x", pady=(4, 6))
        ttk.Label(alignment, text="P1=0, +P3 heading °").pack(side="left")
        ttk.Spinbox(alignment, from_=0, to=360, textvariable=self.reference_azimuth, width=8).pack(side="left", padx=8)
        ttk.Checkbutton(setup, text="P1 turns clockwise", variable=self.pan_clockwise).pack(anchor="w", pady=(0, 4))
        ttk.Label(setup, text="Use a level base. Set the heading and pan direction to match your mount.",
                  style="Muted.TLabel", wraplength=300).pack(anchor="w")
        posture = ttk.Frame(setup)
        posture.pack(fill="x", pady=(8, 4))
        ttk.Label(setup, text="Enable posture °").pack(anchor="w", pady=(8, 0), before=posture)
        for axis, label in enumerate(("P1", "P3")):
            ttk.Label(posture, text=label).pack(side="left")
            ttk.Spinbox(posture, from_=LIMITS[axis][0], to=LIMITS[axis][1],
                        textvariable=self.start_position[axis], width=8).pack(side="left", padx=(5, 15))

        self.laser_output_title = ttk.Label(setup, text='Laser output', style='Axis.TLabel')
        self.laser_output_title.pack(anchor='w', pady=(14, 4))
        duty_row = ttk.Frame(setup)
        duty_row.pack(fill='x', pady=(0, 6))
        ttk.Label(duty_row, text='PWM duty').pack(side='left')
        self.laser_duty_scale = ttk.Scale(duty_row, from_=1, to=100, variable=self.laser_duty,
                                         command=self._laser_duty_changed, state='disabled')
        self.laser_duty_scale.pack(side='left', fill='x', expand=True, padx=8)
        ttk.Label(duty_row, textvariable=self.laser_duty_label, width=5, anchor='e').pack(side='right')
        self.laser_blank_check = ttk.Checkbutton(setup, text='Blank while slewing / waiting', variable=self.laser_blank_slew)
        self.laser_blank_check.pack(anchor='w')
        ttk.Label(setup, text='Use the footer button to switch the laser on or off.',
                  style='Muted.TLabel', wraplength=300).pack(anchor='w', pady=(4, 0))
        self.aircraft_guard_check = ttk.Checkbutton(setup, text='Avoid aircraft', variable=self.sky_plot.avoid_aircraft,
                                                   command=self._aircraft_guard_changed)
        self.aircraft_guard_check.pack(anchor='w', pady=(8, 0))
        guard_radius = ttk.Frame(setup)
        guard_radius.pack(fill='x', pady=3)
        ttk.Label(guard_radius, text='Exclusion radius °').pack(side='left')
        self.aircraft_guard_radius_entry = ttk.Spinbox(guard_radius, from_=.5, to=30, increment=.5, width=6,
            textvariable=self.sky_plot.aircraft_exclusion_radius, state='disabled', command=self._aircraft_guard_radius_changed)
        self.aircraft_guard_radius_entry.pack(side='left', padx=8)
        self.aircraft_guard_radius_entry.bind('<Return>', lambda event:self._aircraft_guard_radius_changed())
        self.aircraft_guard_radius_entry.bind('<FocusOut>', lambda event:self._aircraft_guard_radius_changed())
        ttk.Label(setup, textvariable=self.aircraft_guard_status, style='Muted.TLabel', wraplength=300).pack(anchor='w')
        ttk.Label(setup, text='Needs live aircraft data; blanks if unavailable. ADS-B does not detect every aircraft.',
                  style='Muted.TLabel', wraplength=300).pack(anchor='w', pady=(3, 0))

        activity = self._section(setup, "Activity")
        self.activity = tk.Text(activity, width=25, height=5, wrap="word", bg=p["field"], fg=p["muted"],
                                insertbackground=p["text"], selectbackground=p["selection"], selectforeground=p["selection_text"],
                                relief="flat", padx=10, pady=8, font=("Courier", 9), state="disabled")
        self.activity.pack(fill="both", expand=True)
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.activity.bind(event, self._scroll_activity)

    def _sidebar_page(self, notebook, title, stretch=False):
        page = ttk.Frame(notebook)
        notebook.add(page, text=title)
        page.rowconfigure(0, weight=1)
        page.columnconfigure(0, weight=1)
        canvas = tk.Canvas(page, width=330, height=1, bg=self.palette["bg"], highlightthickness=0, yscrollincrement=1)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scrollbar.set)
        content = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=content, anchor="nw")
        def fit_page(event=None):
            canvas.itemconfigure(window, width=canvas.winfo_width(),
                                 height=max(canvas.winfo_height(), content.winfo_reqheight()) if stretch else 0)
            canvas.configure(scrollregion=canvas.bbox("all"))
        content.bind("<Configure>", fit_page)
        canvas.bind("<Configure>", fit_page)
        self._sidebar_canvases.append(canvas)
        self._sidebar_pages[str(page)] = (canvas, content)
        return content

    def _sidebar_tab_changed(self, event=None):
        self.sidebar_canvas, self.sidebar = self._sidebar_pages[self.object_notebook.select()]
        if self.satellite_browser is not None:self._update_views()

    def _aircraft_page_active(self):
        page = getattr(self,'aircraft_page',None)
        return page is not None and self.object_notebook.select() == page

    def _inspect_aircraft(self,icao):
        self.object_notebook.select(4)
        self.aircraft_browser.select(icao)

    def toggle_mount_preview(self):
        if self.mount_preview.winfo_manager():
            self.mount_preview.pack_forget()
            self.mount_preview_toggle.configure(text="▸ Mount preview")
        else:
            self.mount_preview.pack(fill="x", pady=(4, 0))
            self.mount_preview_toggle.configure(text="▾ Mount preview")

    def _sidebar_canvas_for(self, widget):
        while widget is not None:
            if widget in self._sidebar_canvases:
                return widget
            widget = getattr(widget, "master", None)
        return None

    def _sidebar_mouse_interaction(self, event=None):
        self._keyboard_navigation = False
        if self._focus_reveal_job is not None:
            self.root.after_cancel(self._focus_reveal_job)
            self._focus_reveal_job = None

    def _sidebar_key_interaction(self, event):
        self._keyboard_navigation = event.keysym in {"Tab", "ISO_Left_Tab"}

    def _bind_input_wheels(self, widget):
        if isinstance(widget, (ttk.Combobox, ttk.Spinbox, ttk.Scale)):
            for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                widget.bind(event, self._scroll_settings_input)
        for child in widget.winfo_children():
            self._bind_input_wheels(child)

    def _scroll_settings_input(self, event):
        # Run before the native input binding, so scrolling never edits values.
        self._scroll_sidebar(event)
        return "break"

    def _scroll_activity(self, event):
        self._sidebar_mouse_interaction()
        self.activity.yview_scroll(wheel_direction(event), "units")
        return "break"

    def _scroll_sidebar(self, event):
        self._sidebar_mouse_interaction()
        canvas = self._sidebar_canvas_for(event.widget)
        if canvas is None or not canvas.winfo_ismapped():
            return
        canvas.yview_scroll(20*wheel_direction(event), "units")
        return "break"

    def _apply_map_visibility(self):
        visible = self.show_map.get()
        if not visible:
            if self._fullscreen:
                self.toggle_fullscreen()
            if self._map_expanded:
                self._set_map_expanded(False)
        self.sky_plot.set_rendering(visible)
        if visible:
            self.sidebar_panel.grid_configure(column=1, columnspan=1)
            self.workspace.columnconfigure(1, minsize=350)
            self.sky_plot.grid()
        else:
            self.sky_plot.grid_remove()
            self.sidebar_panel.grid_configure(column=0, columnspan=2)
            self.workspace.columnconfigure(1, minsize=0)
        self.star_browser._refresh(force=True)

    def _set_map_expanded(self, expanded):
        """Collapse the right panel without hiding the observer or main actions."""
        self._map_expanded = expanded
        if expanded:
            self.sidebar_panel.grid_remove()
            self.workspace.columnconfigure(1, minsize=0)
            self.sky_plot.grid_configure(padx=0)
        else:
            self.sidebar_panel.grid()
            self.workspace.columnconfigure(1, minsize=350)
            self.sky_plot.grid_configure(padx=(0, 12))
        self.expand_map_button.configure(text="‹" if expanded else "›")
        self.panel_hint.text = ("Show" if expanded else "Hide") + " right panel · F10"
        # Move keyboard focus off controls that have just been hidden.
        self.sky_plot.canvas.focus_set()

    def toggle_map_expanded(self):
        if not self.show_map.get():
            self.show_map.set(True)
            self._apply_map_visibility()
        if self._fullscreen:
            self.toggle_fullscreen()
            if not self._fullscreen:
                self._set_map_expanded(False)
        else:
            self._set_map_expanded(not self._map_expanded)
        return "break"

    def toggle_fullscreen(self):
        if not self._fullscreen and not self.show_map.get():
            self.show_map.set(True)
            self._apply_map_visibility()
        if self._fullscreen:
            try:
                self.root.attributes("-fullscreen", False)
            except tk.TclError as exc:
                self.log("Could not leave full screen: " + str(exc))
                return "break"
            self._fullscreen = False
            self._set_map_expanded(self._expanded_before_fullscreen)
            self.header.pack(side="top", fill="x", before=self.workspace)
            self.star_browser.pack(side="top", fill="x", before=self.workspace, padx=12, pady=(0, 6))
        else:
            self._expanded_before_fullscreen = self._map_expanded
            self._set_map_expanded(True)
            try:
                self.root.attributes("-fullscreen", True)
            except tk.TclError as exc:
                self._set_map_expanded(self._expanded_before_fullscreen)
                self.log("Full screen is unavailable: " + str(exc))
                return "break"
            self._fullscreen = True
            self.header.pack_forget()
            self.star_browser.pack_forget()
        self.fullscreen_button.configure(text="⊡" if self._fullscreen else "⛶")
        self.fullscreen_hint.text = ("Exit full screen" if self._fullscreen else "Full screen") + " · F11"
        return "break"

    def _escape(self, event=None):
        self.stop()
        if self._fullscreen:
            self.toggle_fullscreen()
        elif self._map_expanded:
            self._set_map_expanded(False)
        return "break"

    def _reveal_sidebar_focus(self, event):
        if not self._keyboard_navigation:
            return
        widget = event.widget
        canvas = self._sidebar_canvas_for(widget)
        if canvas is None:
            return
        if self._focus_reveal_job is not None:
            self.root.after_cancel(self._focus_reveal_job)
        self._focus_reveal_job = self.root.after_idle(lambda: self._scroll_focus_into_view(widget, canvas))

    def _scroll_focus_into_view(self, widget, canvas):
        self._focus_reveal_job = None
        if not widget.winfo_exists() or not widget.winfo_ismapped() or self.root.focus_get() is not widget:
            return
        region = canvas.bbox("all")
        if not region or region[3]-region[1] <= canvas.winfo_height():
            return
        top = widget.winfo_rooty()-canvas.winfo_rooty()
        bottom = top+widget.winfo_height()
        offset = (top if top < 0 or widget.winfo_height() > canvas.winfo_height() else
                  bottom-canvas.winfo_height() if bottom > canvas.winfo_height() else 0)
        if offset:
            canvas.yview_scroll(int(offset), "units")

    @staticmethod
    def _section(parent, title):
        wrapper = ttk.Frame(parent)
        wrapper.pack(fill="x", pady=2)
        body = ttk.Frame(wrapper, padding=(10, 4))
        def toggle():
            if body.winfo_manager():
                body.pack_forget()
                button.configure(text="▸ " + title)
            else:
                body.pack(fill="x")
                button.configure(text="▾ " + title)
        button = ttk.Button(wrapper, text="▸ " + title, command=toggle, style="Disclosure.TButton")
        button.pack(anchor="w")
        return body

    def _demo_changed(self, *_):
        self._update_port_status()
        self._update_views()

    def _alignment_edited(self, *_):
        self._cancel_tracking("Following stopped: alignment changed.")
        self._sync_target()

    def _sky_alignment(self):
        return Alignment(self.reference_azimuth.get(), bool(self.pan_clockwise.get()))

    def _sky_coordinates(self):
        if self._target_mode in {"star", "satellite", "probe"}:
            azimuth, elevation = self._object_direction()
            if elevation < 0:
                raise ValueError(f"Selected {self._target_mode} is below the horizon at this location and time.")
            return azimuth, elevation
        try:
            azimuth, elevation = float(self.sky_azimuth.get()), float(self.sky_elevation.get())
        except ValueError as exc:
            raise ValueError("Enter azimuth and elevation.") from exc
        if not math.isfinite(azimuth) or not 0 <= azimuth <= 360:
            raise ValueError("Azimuth must be between 0° and 360°.")
        if not math.isfinite(elevation) or not 0 <= elevation <= 90:
            raise ValueError("Elevation must be between 0° and 90°.")
        return azimuth % 360, elevation

    def _preferred_pan(self):
        pose = self._commanded_pose()
        if pose is not None:
            return pose[0]
        try:
            value = float(self.targets[0].get())
            return value if math.isfinite(value) else 0
        except ValueError:
            return 0

    def _target_angles(self):
        if self._target_mode in {"sky", "star", "satellite", "probe"}:
            return sky_to_mount(*self._sky_coordinates(), self._sky_alignment(),
                                preferred_pan=self._preferred_pan())
        return validate_target(*(variable.get() for variable in self.targets))[:2]

    def _set_fields(self, variables, values):
        self._syncing_targets = True
        try:
            for variable, value in zip(variables, values):
                text = "" if value == "" else f"{float(value):.3f}".rstrip("0").rstrip(".")
                if variable.get() != text:
                    variable.set(text)
        finally:
            self._syncing_targets = False

    def _sync_target(self):
        if self._syncing_targets:
            return
        try:
            angles = self._target_angles()
            if self._target_mode in {"sky", "star", "satellite", "probe"}:
                self._set_fields(self.targets, angles)
                if self._target_mode in {"star", "satellite", "probe"}:
                    self._set_fields((self.sky_azimuth, self.sky_elevation), self._sky_coordinates())
            else:
                alignment = self._sky_alignment()
                azimuth, elevation = mount_to_sky(*angles, alignment)
                if azimuth is None:
                    sign = 1 if alignment.clockwise else -1
                    azimuth = (alignment.reference_azimuth + sign*angles[0]) % 360
                self._set_fields((self.sky_azimuth, self.sky_elevation), (azimuth, elevation))
        except ValueError:
            if self._target_mode in {"sky", "star", "satellite", "probe"}:
                self._set_fields(self.targets, ("", ""))
                if self._target_mode in {"star", "satellite", "probe"}:
                    try:
                        self._set_fields((self.sky_azimuth, self.sky_elevation),
                                         self._object_direction())
                    except ValueError:
                        self._set_fields((self.sky_azimuth, self.sky_elevation), ("", ""))
        self._update_views()

    def _sky_target_edited(self, *_):
        if not self._syncing_targets:
            self._cancel_centering()
            self._cancel_tracking("Following stopped: manual target selected.")
            self._target_mode = "sky"
            self._clear_object_selection()
            self._sync_target()

    def _target_edited(self, *_):
        if not self._syncing_targets:
            self._cancel_centering()
            self._cancel_tracking("Following stopped: manual target selected.")
            self._target_mode = "servo"
            self._clear_object_selection()
            self._sync_target()

    def _pick_sky_direction(self, azimuth, elevation):
        self._cancel_centering()
        self._cancel_tracking("Following stopped: manual direction selected.")
        self._set_fields((self.sky_azimuth, self.sky_elevation), (azimuth, elevation))
        self._target_mode = "sky"
        self._clear_object_selection()
        self._sync_target()

    def _select_star(self, hip):
        self._cancel_centering()
        self._cancel_tracking("Following stopped: star selected.")
        self.object_notebook.select(0)
        self.satellite_browser.select(None)
        if getattr(self, 'probe_browser', None) is not None: self.probe_browser.select(None)
        self._selected_star = hip
        self._target_mode = "star"
        self.star_browser.select(hip)
        self._sync_target()

    def _select_satellite(self, norad):
        automatic = getattr(self, "_tracking_selection", False)
        if not automatic:
            self._cancel_centering()
            self._cancel_tracking("Following stopped: satellite selection changed.")
            self.object_notebook.select(1)
            if hasattr(self, 'space_notebook'): self.space_notebook.select(0)
        self.star_browser.select(None)
        if getattr(self, 'probe_browser', None) is not None: self.probe_browser.select(None)
        self._selected_satellite = norad
        self._target_mode = "satellite"
        self.satellite_browser.select(norad, reveal=not automatic)
        self._sync_target()

    def _select_probe(self, target):
        if not getattr(self, '_tracking_selection', False):
            self._cancel_centering()
            self._cancel_tracking('Following stopped: deep-space selection changed.')
            self.object_notebook.select(1)
            self.space_notebook.select(1)
        self.star_browser.select(None); self.satellite_browser.select(None)
        self._selected_probe, self._target_mode = target, 'probe'
        self.probe_browser.select(target)
        self._sync_target()

    def _object_direction(self):
        if self._target_mode == 'probe':
            return self.probe_browser.direction(self._selected_probe)
        if self._target_mode == "satellite":
            return self.satellite_browser.direction(self._selected_satellite)
        return self.star_browser.direction(self._selected_star)

    def _clear_object_selection(self):
        self.star_browser.select(None)
        self.satellite_browser.select(None)
        if getattr(self, 'probe_browser', None) is not None: self.probe_browser.select(None)

    def _observer_refreshed(self):
        if self.satellite_browser is not None:
            self.satellite_browser.refresh_positions()
        if getattr(self, 'probe_browser', None) is not None: self.probe_browser.refresh_positions()
        self._sync_target()

    def _commanded_pose(self):
        c = self.controller
        if c.transport is not None and c.ready and c.state is not None and c.state.mode != "OFF":
            return c.state.pan, c.state.tilt
        return None

    def _update_views(self, *_):
        alignment = target = sky_target = None
        try:
            alignment = self._sky_alignment()
        except ValueError:
            pass
        self.star_browser.set_alignment(alignment)
        if self.satellite_browser is not None:
            self.satellite_browser.set_alignment(alignment)
        if getattr(self, 'probe_browser', None) is not None: self.probe_browser.set_alignment(alignment)
        try:
            target = self._target_angles()
            name = self.star_browser.stars[self._selected_star].name if self._target_mode == "star" else "Target"
            if self._target_mode == "satellite":
                name = self.satellite_browser.catalog.satellites[self._selected_satellite].name
            if self._target_mode == 'probe':
                name = PROBES[self._selected_probe]
            status = f"{name}: pan {target[0]:+.1f}° · tilt {target[1]:+.1f}°"
            if self._target_mode in {"sky", "star", "satellite", "probe"}:
                self._set_fields(self.targets, target)
            if alignment is not None:
                sky_target = mount_to_sky(*target, alignment)
        except ValueError as exc:
            status = str(exc)
            if self._target_mode in {"sky", "star", "satellite", "probe"}:
                try:
                    sky_target = self._sky_coordinates()
                except ValueError:
                    pass
        speed_valid = True
        preview_speed = None
        try:
            preview_speed = validate_target(0, 0, self.speed.get())[2]
        except ValueError:
            speed_valid = False
            status = f"Speed must be between {SPEED_LIMITS[0]:g}°/s and {SPEED_LIMITS[1]:g}°/s."
        self.sky_plot.set_tracking_speed(preview_speed)
        if self.satellite_browser is not None:
            self.satellite_browser.set_tracking_speed(preview_speed)
        self.sky_status.set(status)
        commanded = self._commanded_pose()
        sky_commanded = mount_to_sky(*commanded, alignment) if commanded is not None and alignment is not None else None
        self.sky_plot.set_view(alignment, commanded=sky_commanded, target=sky_target)
        self.mount_preview.set_pose(commanded, target)
        self._update_slew_preview(alignment, commanded)
        c = self.controller
        can_aim = (target is not None and speed_valid and commanded is not None
                   and not c.pending and c.state.mode in {"HOLD", "MOVING"}
                   and not getattr(getattr(self, "centering", None), "active", False)
                   and not self._aircraft_page_active())
        self.aim_button.configure(state="normal" if can_aim else "disabled")

    def _update_slew_preview(self, alignment, commanded):
        state = self.controller.state
        tracker = getattr(self, "tracker", None)
        gap = getattr(tracker, "gap_plan", None) if tracker is not None else None
        if commanded is None or alignment is None or state is None or (state.mode != "MOVING" and gap is None):
            if getattr(self, "_slew_key", None) is not None:
                self._slew_key = None
                self.sky_plot.set_slew_path()
            return
        destination = (getattr(state, "target_pan", state.pan), getattr(state, "target_tilt", state.tilt))
        speed = getattr(self.controller, "commanded_speed", None)
        if speed is None:
            try:
                speed = validate_target(0, 0, self.speed.get())[2]
            except ValueError:
                return
        key = (commanded, destination, speed, alignment, state.mode == "MOVING", gap is not None)
        if key == getattr(self, "_slew_key", None):
            return
        self._slew_key = key
        if state.mode == "MOVING":
            preview = plan_slew(commanded, destination, speed, alignment)
            self.sky_plot.set_slew_path(preview.points, mount_to_sky(*destination, alignment))
        else:
            self.sky_plot.set_slew_path((), mount_to_sky(*destination, alignment))

    def aim(self):
        if self._aircraft_page_active():
            self.sky_status.set('Aircraft are display-only. Choose Stars, Spacecraft or Direction to aim.')
            return False
        was_following = ((getattr(self, "tracker", None) is not None and self.tracker.active)
                         or getattr(getattr(self, "centering", None), "active", False))
        self._cancel_centering(halt=False)
        self._cancel_tracking("Following stopped: one-shot Aim selected.", halt=False)
        try:
            pan, tilt = self._target_angles()
            self.controller.move(*validate_target(pan, tilt, self.speed.get()))
        except (ValueError, RuntimeError) as exc:
            if was_following and self.controller.ready:
                try:
                    self.controller.stop()
                except RuntimeError:
                    pass
            self.sky_status.set(str(exc))
            return False
        self._update_views()
        return True

    def _cancel_tracking(self, reason, halt=True):
        tracker = getattr(self, "tracker", None)
        if tracker is not None and tracker.active:
            tracker.stop(reason, halt=halt)

    def _tracking_settings_changed(self):
        if getattr(self, '_tracking_source', 'satellite') == 'probe': return
        self._cancel_tracking("Following stopped: follow settings or catalog changed.")

    def _tracking_observer_edited(self, *_):
        self._cancel_tracking("Following stopped: location or time changed.")
        browser = getattr(self,'aircraft_browser',None)
        if browser is not None:browser.invalidate()

    def _tracking_time_edited(self, *_):
        if not self.star_browser.live.get():
            self._tracking_observer_edited()

    def _tracking_parameters(self):
        if not self.star_browser.live.get():
            raise ValueError("Enable Live time to follow targets.")
        latitude, longitude, moment = self.star_browser.observer()
        alignment = self._sky_alignment()
        speed = validate_target(0, 0, self.speed.get())[2]
        gap_wait = self.satellite_browser.gap_seconds()
        if getattr(self, '_tracking_source', 'satellite') == 'probe':
            browser = self.probe_browser
            if browser.selected is None:
                raise ValueError('Select a deep-space probe to follow first.')
            browser.direction(browser.selected)
            return latitude, longitude, moment, alignment, speed, (latitude, longitude, alignment, 'probe', browser.selected, gap_wait)
        context = (latitude, longitude, alignment, id(self.satellite_browser.catalog), self.satellite_browser._revision, gap_wait)
        return latitude, longitude, moment, alignment, speed, context

    def toggle_tracking(self):
        self._toggle_follow('satellite')

    def toggle_probe_follow(self):
        self._toggle_follow('probe')

    def _toggle_follow(self, source):
        was_centering = getattr(getattr(self, "centering", None), "active", False)
        was_following = self.tracker.active
        self._cancel_centering(halt=False)
        if self.tracker.active and getattr(self, '_tracking_source', 'satellite') == source:
            self._cancel_tracking("Following stopped.")
        else:
            self._cancel_tracking('Following target changed.', halt=False)
            self._tracking_source = source
            try:
                *_, self._tracking_context = self._tracking_parameters()
                if source == 'probe':
                    self._tracking_selection = True
                    try: self._select_probe(self.probe_browser.selected)
                    finally: self._tracking_selection = False
                    self.tracker.start('selected', selected=self.probe_browser.selected)
                else:
                    self.tracker.start(self.satellite_browser.tracking_mode(), selected=self.satellite_browser.selected)
            except (ValueError, RuntimeError) as exc:
                if (was_centering or was_following) and self.controller.ready:
                    try:
                        self.controller.stop()
                    except RuntimeError:
                        pass
                self.tracker.status = str(exc)
        self._tracking_tick()

    @foreground_work
    def _tracking_tick(self):
        tracker, browser = self.tracker, self.satellite_browser
        probe_follow = getattr(self, '_tracking_source', 'satellite') == 'probe'
        parameters = None
        if tracker.active:
            try:
                parameters = self._tracking_parameters()
                lat, lon, moment, alignment, speed, context = parameters
                if context != self._tracking_context:
                    self._cancel_tracking("Following stopped: location, alignment or catalog changed.")
                else:
                    if tracker.mode != "selected" and len(browser.catalog.satellites) > 1000:
                        # Ready snapshots must reach tracking before its age
                        # check, even when the map redraw callback is delayed.
                        browser.poll_positions()
                    tracker.tick(satellites=self.probe_browser.models if probe_follow else browser.catalog.satellites, positions=browser.positions,
                                 positions_time=browser._position_time, latitude=lat, longitude=lon,
                                 moment=moment, alignment=alignment, speed=speed,
                                 gap_wait_seconds=browser.gap_seconds())
                    if not probe_follow and tracker.active and tracker.target_id is not None and (
                            self._target_mode != "satellite" or self._selected_satellite != tracker.target_id):
                        self._tracking_selection = True
                        try:
                            self._select_satellite(tracker.target_id)
                        finally:
                            self._tracking_selection = False
            except (ValueError, RuntimeError) as exc:
                self._cancel_tracking(str(exc))
        c = self.controller
        can_start = (self.star_browser.live.get() and c.ready and c.state is not None
                     and c.state.mode in {"HOLD", "MOVING"} and not c.pending)
        if probe_follow: browser.show_tracking(tracker, can_start, other_source=True)
        else: browser.show_tracking(tracker, can_start)
        if getattr(self, 'probe_browser', None) is not None:
            self.probe_browser.show_tracking(tracker, can_start, following=probe_follow)
        self._forecast_tick(parameters)

    def _forecast_tick(self, parameters):
        tracker, browser = self.tracker, self.satellite_browser
        context = None
        gap_plan = getattr(tracker, "gap_plan", None)
        map_option = getattr(self, 'show_map', None)
        if (tracker.active and tracker.mode != "selected" and parameters is not None and gap_plan is None
                and (map_option is None or map_option.get())):
            lat, lon, moment, alignment, speed, _ = parameters
            context = (self._tracking_context, tracker.mode, tracker.target_id, speed)
        if context != self._forecast_context:
            self._forecast_worker.cancel()
            self._forecast_context = context
            self._forecast_key = None
            self._forecast_next = self._forecast_refresh_at = None
            self._forecast_status = "Predicting next target…" if context is not None else ""
        result = self._forecast_worker.poll()
        if context is not None and result is not None and result.key == self._forecast_key and not result.cancelled:
            self._forecast_next = result.prediction
            self._forecast_refresh_at = moment+timedelta(seconds=REFRESH_SECONDS)
            if result.error:
                self._forecast_status = "Next forecast unavailable: " + result.error
            elif result.prediction is None:
                self._forecast_status = "Next forecast: no handoff found within 5 min (sampled)."
            else:
                prediction = result.prediction
                satellite = browser.catalog.satellites.get(prediction.norad)
                self._forecast_status = f"Predicted next: {satellite.name} · ~{prediction.at:%H:%M:%S} UTC" if satellite else ""
                self._forecast_refresh_at = min(self._forecast_refresh_at, max(moment+timedelta(seconds=2), prediction.at))
        if context is not None and not self._forecast_worker.pending and (
                self._forecast_key is None or self._forecast_refresh_at is None or moment >= self._forecast_refresh_at):
            self._forecast_serial += 1
            self._forecast_key = (context, self._forecast_serial)
            self._forecast_worker.request(self._forecast_key, satellites=browser.catalog.satellites,
                                          mode=tracker.mode, current_id=tracker.target_id, latitude=lat, longitude=lon,
                                          start=moment, alignment=alignment, speed=speed,
                                          preferred_pan=self.controller.state.pan, gap_wait_seconds=browser.gap_seconds())
        following = tracker.target_id if tracker.active else None
        next_marker = None
        if self._forecast_next is not None:
            satellite = browser.catalog.satellites.get(self._forecast_next.norad)
            if satellite is not None:
                next_marker = (satellite, self._forecast_next)
        self.sky_plot.set_tracking_state(following, next_marker)
        browser.show_forecast('' if getattr(self, '_tracking_source', 'satellite') == 'probe' else
                             f"Reserved re-entry · ~{gap_plan.at:%H:%M:%S} UTC" if gap_plan is not None else self._forecast_status)

    def log(self, text):
        if not hasattr(self, "activity"):
            return
        self.activity.configure(state="normal")
        self.activity.insert("end", text + "\n")
        if int(self.activity.index("end-1c").split('.')[0]) > 150:
            self.activity.delete("1.0", "30.0")
        self.activity.see("end")
        self.activity.configure(state="disabled")

    def refresh_ports(self):
        if self.controller.transport is None:
            self.port_scanner.request(force=True)

    def _selected_port(self):
        text = self.port.get().strip()
        return self._port_labels.get(text, text)

    def _apply_port_scan(self, result):
        previous = self._last_port_scan
        self._last_port_scan = result
        if not result.error and self.controller.transport is None:
            current = self._selected_port()
            text = self.port.get()
            old_labels = self._port_labels
            self._port_labels = {info.label: info.device for info in result.ports}
            self.port_box["values"] = tuple(self._port_labels)
            match = next((info for info in result.ports if info.device == current), None)
            if text in old_labels:
                # Keep a disappearing selected device usable as a manually
                # entered port; never pass its description to pySerial.
                self.port.set(match.label if match else current)
            elif not text.strip() and len(result.ports) == 1:
                self.port.set(result.ports[0].label)
        self._update_port_status()
        if result != previous:
            self.log(self.port_status.get())

    def _update_port_status(self):
        if self.demo.get():
            message = "Demo · no Arduino required."
        elif self.controller.transport is not None:
            message = f"Connected · {self._selected_port()}"
        elif self.port_scanner.slow:
            message = "Port scan is taking longer than expected. You can still type a port name."
        else:
            result = self._last_port_scan
            if result is None:
                message = "Looking for serial ports…"
            elif result.error:
                message = result.error
            elif not result.ports:
                device_list = "Device Manager" if sys.platform == "win32" else "your system's USB device list"
                message = f"No serial ports detected. Retrying automatically; check the USB data cable and {device_list}. A known port can also be typed."
            else:
                selected = self._selected_port()
                match = next((info for info in result.ports if info.device == selected), None)
                if match:
                    message = match.label
                elif selected:
                    message = f"{selected} not found. Choose a listed port or keep a known port entered manually."
                else:
                    message = f"{len(result.ports)} serial ports found · choose the Arduino's port."
        if self.port_status.get() != message:
            self.port_status.set(message)

    def _poll_ports(self):
        result = self.port_scanner.poll()
        if result is not None:
            self._apply_port_scan(result)
        if self.controller.transport is None and not self.demo.get():
            self.port_scanner.request()
        self._update_port_status()

    def _cancel_centering(self, halt=True):
        job = getattr(self, "centering", None)
        if job is not None and job.active:
            job.cancel(halt=halt)
        self._center_notice = ""

    def start_centering(self, close_after=False):
        self._cancel_centering(halt=False)
        self._cancel_tracking("Following stopped: centering selected.", halt=False)
        try:
            if self.controller.state is not None and getattr(self.controller.state, 'laser_requested', False):
                self.controller.laser(False, self.laser_blank_slew.get())
            self.centering.start(self.speed.get(), close_after=close_after)
        except (ValueError, RuntimeError) as exc:
            self._center_notice = str(exc)
            if self.controller.ready and self.controller.state is not None and self.controller.state.mode in {"HOLD", "MOVING"}:
                try:
                    self.controller.stop()
                except RuntimeError:
                    pass
            return
        # Update the preview without canceling the newly started centering job.
        self._set_fields(self.targets, (0, 0))
        self._target_mode = "servo"
        self._clear_object_selection()
        self._sync_target()

    def connect(self):
        self._cancel_centering(halt=False)
        self._cancel_tracking("Following stopped: connection changed.", halt=False)
        if self.controller.transport:
            self.controller.disconnect("Disconnected. STOP sent; the Uno may reset when the port closes.")
            return
        try:
            if self.demo.get():
                transport = SimulatedTransport()
            else:
                device = self._selected_port()
                if not device:
                    raise ValueError("Select or type the Uno's serial port first.")
                try:
                    import serial
                except ImportError as exc:
                    raise RuntimeError(f"pySerial is not installed in {sys.executable}. Use the project's .venv, or install requirements.txt for this Python.") from exc
                kwargs = dict(port=device, baudrate=115200, timeout=0, write_timeout=0.05)
                if sys.platform != "win32":
                    kwargs["exclusive"] = True
                try:
                    transport = serial.Serial(**kwargs)
                except serial.SerialException as exc:
                    raise RuntimeError(
                        f"Could not open {device}: {exc}\n\n"
                        "Close Arduino Serial Monitor/Plotter and other Star Pointer windows. "
                        "If the board was reconnected, wait for the port list to refresh and select its current port.") from exc
            self.controller.connect(transport)
            self._auto_enable_demo = bool(self.demo.get())
        except Exception as exc:
            messagebox.showerror("Connection", str(exc), parent=self.root)

    def enable(self):
        try:
            if self.controller.state and self.controller.state.mode == "PAUSED":
                self.controller.resume()
                return
            pan, tilt, _ = validate_target(*(v.get() for v in self.start_position))
            text = (f"Enable at P1 {pan:+.1f}°, P3 {tilt:+.1f}°?\n\n"
                    "These angles must match the mount's current posture. "
                    "Change them in Setup if needed.")
            if self.demo.get() or messagebox.askokcancel("Enable servos", text, parent=self.root):
                self.controller.arm(pan, tilt)
        except (ValueError, RuntimeError) as exc:
            self.motion.set(str(exc))

    def stop(self):
        self._cancel_centering(halt=False)
        self._cancel_tracking("Following stopped by STOP.", halt=False)
        if self.controller.ready:
            try:
                self.controller.stop()
            except RuntimeError as exc:
                self.log(str(exc))

    def toggle_laser(self):
        c = self.controller
        try:
            requested = bool(c.state and getattr(c.state, 'laser_requested', False))
            if not requested and self._laser_duty_change is not None:
                raise RuntimeError('Wait for the new duty cycle before turning the laser on.')
            c.laser(not requested, self.laser_blank_slew.get())
        except (ValueError, RuntimeError) as exc:
            self.log(str(exc))

    def _laser_duty_changed(self, value):
        if self.controller.laser_pwm:
            percent = round(float(value))
            self.laser_duty_label.set(f'{percent}%')
            self._laser_duty_change = percent, self.controller.clock() + .15

    def _poll_laser_settings(self):
        c = self.controller
        if not c.ready or c.state is None:
            self._laser_duty_change = None
            return
        if c.pending:
            return
        blank = self.laser_blank_slew.get()
        try:
            if getattr(c.state, 'blank_on_slew', True) != blank:
                c.laser_blanking(blank)
                return
            duty = c.state.laser_duty
            if duty is None:
                self._laser_duty_change = None
            elif self._laser_duty_change is not None:
                percent, deadline = self._laser_duty_change
                if c.clock() >= deadline:
                    self._laser_duty_change = None
                    if percent != duty:
                        c.laser_duty(percent)
            else:
                if self.laser_duty.get() != duty:
                    self.laser_duty.set(duty)
                self.laser_duty_label.set(f'{duty}%')
        except (ValueError, RuntimeError) as exc:
            self.log(str(exc))

    def _aircraft_guard_changed(self):
        self.aircraft_guard_radius_entry.configure(state='normal' if self.sky_plot.avoid_aircraft.get() else 'disabled')
        self._poll_aircraft_guard()

    def _aircraft_guard_radius_changed(self):
        if not self.sky_plot.winfo_exists():
            return
        self.sky_plot.set_exclusion_radius()
        self._poll_aircraft_guard()

    def _poll_aircraft_guard(self, destination=None, speed=None):
        c, plot = self.controller, self.sky_plot
        enabled = plot.avoid_aircraft.get() is True
        blocked, reason = False, 'Off'
        now = c.clock()
        if enabled:
            try:
                browser = self.aircraft_browser
                lat, lon, _ = self.star_browser.observer()
                at = browser._observation_time
                moment = datetime.now(UTC)
                if (not self.star_browser.live.get() or browser._context is None or
                        browser._context[:2] != (lat, lon) or at is None or
                        not -5 <= (moment-at).total_seconds() <= 15):
                    raise ValueError('Waiting for live aircraft data')
                if any(not -5 <= (moment-plane.observed).total_seconds() <= 30 for plane in browser._observations):
                    raise ValueError('Aircraft positions stale')
                if not c.ready or c.state is None:
                    raise ValueError('Waiting for pointer position')
                rays = beam_directions(c.state, self._sky_alignment(), speed or c.commanded_speed, destination)
                # Also cover the displayed beam while its short report tween settles.
                if plot.commanded is not None:
                    rays += (plot._display_direction('commanded', 'pointer', plot.commanded),)
                contact = blocking_aircraft(browser.positions, rays, plot._exclusion_radius)
                if contact is None:
                    displayed = tuple((plane, *plot._display_direction('aircraft', plane.icao, (az, el, distance)))
                                      for plane, az, el, distance in browser.positions)
                    contact = blocking_aircraft(displayed, rays, plot._exclusion_radius)
                blocked = contact is not None
                reason = f'Aircraft: {contact.name}' if contact is not None else 'Clear in current feed'
            except (ValueError, TypeError) as exc:
                blocked, reason = True, str(exc)
            if blocked:
                self._aircraft_clear_after = now+.3
            elif now < self._aircraft_clear_after:
                blocked, reason = True, 'Clearing aircraft zone'
        else:
            self._aircraft_clear_after = 0.
        self._aircraft_guard_blocked = blocked
        if self.aircraft_guard_status.get() != reason:
            self.aircraft_guard_status.set(reason)
        if c.ready and c.state is not None and (c.state.laser_inhibited != blocked or
                                                (c.laser_inhibit_target is not None and c.laser_inhibit_target != blocked)):
            if c.pending and (not blocked or (c.pending[0] == 'INHIBIT' and c.laser_inhibit_target is True)):
                return
            try:
                c.laser_inhibit(blocked)
            except RuntimeError as exc:
                self.log(str(exc))

    def disable(self):
        self._cancel_centering(halt=False)
        self._cancel_tracking("Following stopped: outputs disabled.", halt=False)
        if self.controller.ready:
            try:
                pose = self._commanded_pose()
                if pose is not None:
                    self._set_fields(self.start_position, pose)
                self.controller.disable()
            except RuntimeError as exc:
                self.log(str(exc))

    @foreground_work
    def _render(self):
        c = self.controller
        connected = c.transport is not None
        self.connect_button.configure(text="Disconnect" if connected else "Connect")
        self.port_box.configure(state="disabled" if connected else "normal")
        self.demo_check.configure(state="disabled" if connected else "normal")
        state = c.state
        live = c.ready and state is not None
        laser_title = 'Laser output'
        if c.laser_pin is not None:
            laser_title += f' · D{c.laser_pin}' + (' · 100 Hz' if c.laser_pwm else ' · on/off')
        self.laser_output_title.configure(text=laser_title)
        self.laser_duty_scale.configure(state='normal' if live and c.laser_pwm else 'disabled')
        job = getattr(self, "centering", None)
        requested = live and getattr(state, 'laser_requested', False)
        on = live and getattr(state, 'laser_on', False)
        self.laser_label.set('Laser: —' if not live else 'Laser: blocked' if requested and getattr(state, 'laser_inhibited', False) else
                             'Laser: ON' if on else 'Laser: blanked' if requested else 'Laser: OFF')
        self.laser_button.configure(style='Accent.TButton' if on else 'TButton',
            state='normal' if live and (requested or (state.mode in {'HOLD', 'MOVING'} and not c.pending
                                                     and self._laser_duty_change is None
                                                     and not (job is not None and job.active))) else 'disabled')
        self.center_button.configure(state="normal" if live and state.mode in {"HOLD", "MOVING"}
                                     and not (job is not None and job.active) else "disabled")
        if live and state.mode == "OFF" and self._last_live_mode in {"HOLD", "MOVING", "PAUSED"}:
            # The disable acknowledgement contains a fresher pose than the
            # last periodic report, especially when disabling during a move.
            self._set_fields(self.start_position, (state.pan, state.tilt))
        self._last_live_mode = state.mode if live else None
        self._update_views()
        self.stop_button.configure(state="normal" if live and state.mode != "OFF" else "disabled")
        self.disable_button.configure(state="normal" if live and state.mode != "OFF" else "disabled")
        self.enable_button.configure(text="Resume" if live and state.mode == "PAUSED" else "Enable",
                                     state="normal" if live and not c.pending and state.mode in {"OFF", "PAUSED"} else "disabled")
        if not live:
            message = c.message
        elif state.mode == "OFF":
            message = f"Outputs off · enable at P1 {self.start_position[0].get()}°, P3 {self.start_position[1].get()}°"
        else:
            message = {"HOLD": "Holding", "MOVING": "Moving", "PAUSED": "Paused · press Resume"}[state.mode]
        tracker = getattr(self, "tracker", None)
        if tracker is not None and tracker.active:
            message += " · " + {"waiting": "Following armed · waiting for a reachable target",
                                "repositioning": "Repositioning for satellite re-entry",
                                "gap_wait": "Waiting for satellite re-entry"}.get(tracker.phase, "Following satellite")
            if getattr(self, '_tracking_source', 'satellite') == 'probe':
                message = message.replace('Following satellite', tracker.status)
        if job is not None and job.active:
            message = job.status
        elif getattr(self, "_center_notice", ""):
            message += " · " + self._center_notice
        if requested and getattr(self, '_aircraft_guard_blocked', False):
            message += ' · ' + self.aircraft_guard_status.get()
        self.motion.set(("Demo · " if self.demo.get() else "") + message)

    def poll(self):
        self._poll_job = None
        self.controller.tick()
        self._poll_aircraft_guard()
        self._poll_laser_settings()
        was_centering = self.centering.active
        if self.centering.tick():
            if self.centering.close_after:
                self.close()
                return
            self._center_notice = "Centered."
        elif was_centering and not self.centering.active:
            self._center_notice = self.centering.status
            self.log(self._center_notice)
        self._poll_ports()
        c = self.controller
        if self._auto_enable_demo and c.ready and c.state is not None and c.state.mode == "OFF" and not c.pending:
            self._auto_enable_demo = False
            c.arm(0, 0)
        self._tracking_tick()
        self.viewer_sync.publish_app(self)
        self._render()
        self._poll_job = self.root.after(20, self.poll)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._cancel_centering(halt=False)
        self._cancel_tracking("Following stopped: app closed.", halt=False)
        self._forecast_worker.cancel()
        if self._focus_reveal_job is not None:
            self.root.after_cancel(self._focus_reveal_job)
        for job in (self._poll_job, self._demo_connect_job):
            if job is not None:
                self.root.after_cancel(job)
        self.controller.disconnect()
        if getattr(self, 'viewer_sync', None) is not None:
            self.viewer_sync.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="open an offline simulation, no serial hardware required")
    parser.add_argument("--control-only", action="store_true", help="start with the sky map disabled and satellite controls visible")
    args = parser.parse_args()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise SystemExit("A desktop display and Tk are required. On Debian/Raspberry Pi OS install python3-tk. " + str(exc))
    App(root, demo=args.demo, control_only=args.control_only)
    root.mainloop()


if __name__ == "__main__":
    main()
