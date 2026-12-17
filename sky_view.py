"""Display-only polar sky coverage and direction picking for the Tk interface."""
import math
import time
from datetime import datetime
import tkinter as tk
from tkinter import ttk

from astronomy import PATTERNS
from aircraft import TRAIL_GAP_SECONDS
from aircraft_prediction import prediction_path
from aircraft_avoidance import visible_exclusion_boundary
from astronomy import UTC
from pass_preview import analyze_pass
from sky_geometry import coverage_sectors, is_reachable
from ui_theme import get_palette
from ui_activity import foreground_work
from ui_widgets import Tooltip
from sky_legend import SkyLegend
from sky_motion import SkyMotion
from deep_space import AU_KM, distance_text, light_time_text
from sky_dots import dot_image


MAX_SATELLITE_LABELS = 100
MAX_AIRCRAFT_LABELS = 30
MAX_AIRCRAFT_VECTORS = 100


class SkyPlot(ttk.Frame):
    """North-up, east-right sky plot; clicks request a target, never motion.

    All markers are (azimuth, elevation) pairs in degrees. An azimuth of None
    is accepted at the zenith, where every azimuth denotes the same direction.
    """
    def __init__(self, parent, on_pick, on_star=None, on_satellite=None, theme=None, on_aircraft=None,
                 rendering=True):
        super().__init__(parent, style="Card.TFrame", padding=(15, 10))
        self.theme = get_palette() if theme is None else theme
        self.on_pick = on_pick
        self.on_star = on_star
        self.on_satellite = on_satellite
        self.on_aircraft = on_aircraft
        self.on_probe = None
        self.probes, self.selected_probe, self._probe_pixels = (), None, []
        self.aircraft, self.selected_aircraft = (), None
        self.aircraft_paths = {}
        self.aircraft_observer = None
        self._aircraft_vector_hits = []
        self._aircraft_vector_lines = {}
        self._exclusion_items = {}
        self._aircraft_pixels, self._aircraft_label_hits, self._aircraft_notice = [], [], ''
        self.satellites = ()
        self.selected_satellite = None
        self.tracked_satellite = None
        self.next_satellite = None
        self._next_satellite_pixel = None
        self.slew_points, self.slew_destination = (), None
        self._slew_key = None
        self.satellite_track = ()
        self.overview_paths = {}
        self._path_revision = 0
        self._path_key = None
        self._path_notice = ""
        self._tracking_speed = None
        self._path_analysis = {}
        self._path_analysis_context = None
        self._nearest_zenith = self._nearest_distance = None
        self.on_paths_change = lambda: None
        self._satellite_pixels = []
        self.satellite_label_count = 0
        self.satellite_labels_limited = False
        self.stars = ()
        self.selected_star = None
        self._star_pixels = []
        self._zoom = 1.0
        self._offset = (0.0, 0.0)
        self._drag_start = None
        self._dragged = False
        self.show_patterns = tk.BooleanVar(value=True)
        self.show_stars = tk.BooleanVar(value=True)
        self.show_star_labels = tk.BooleanVar(value=False)
        self.show_satellites = tk.BooleanVar(value=True)
        self.show_probes = tk.BooleanVar(value=True)
        self.show_probe_labels = tk.BooleanVar(value=False)
        self.show_satellite_labels = tk.BooleanVar(value=False)
        self.show_tracked_label_only = tk.BooleanVar(value=True)
        self.show_tracked_distance = tk.BooleanVar(value=True)
        self.show_all_paths = tk.BooleanVar(value=False)
        self.show_aircraft = tk.BooleanVar(value=True)
        self.show_aircraft_labels = tk.BooleanVar(value=False)
        self.show_aircraft_paths = tk.BooleanVar(value=False)
        self.show_below_aircraft = tk.BooleanVar(value=True)
        self.show_aircraft_vectors = tk.BooleanVar(value=True)
        self.aircraft_vector_seconds = tk.StringVar(value='60')
        self._aircraft_vector_horizon = 60
        self.avoid_aircraft = tk.BooleanVar(value=False)
        self.aircraft_exclusion_radius = tk.StringVar(value='5')
        self._exclusion_radius = 5.
        self.alignment = None
        self.commanded = self.target = None
        self._view = None
        self._background_key = None
        self.rendering = rendering
        self._geometry = None
        self._coverage_valid = False
        self._motion = {"star": SkyMotion(predict=True), "satellite": SkyMotion(predict=True), "probe": SkyMotion(predict=True),
                        "aircraft": SkyMotion(blend=.6, max_gap=30), "commanded": SkyMotion(blend=.12)}
        self._observer_context = self._satellite_context = None
        self._live_motion = False
        self._guide_items = []
        self._motion_items = {"star": {}, "satellite": {}, "aircraft": {}, "probe": {}}
        self._satellite_photo = None
        self._raster_satellites = False
        self._animation_last = time.monotonic()
        self._fps_since = self._animation_last
        self._fps_frames = 0
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.tools = tools = ttk.Frame(self, style="Card.TFrame")
        tools.grid(row=0, column=0, sticky="ew")
        ttk.Label(tools, text="Sky map", style="Axis.TLabel").pack(side="left")
        self.layers_toggle = ttk.Button(tools, text="▸ Layers", style="MapDisclosure.TButton", command=self.toggle_layers)
        self.layers_toggle.pack(side="left", padx=(12, 0))
        self.legend_toggle = ttk.Button(tools, text="▾ Legend", style="MapDisclosure.TButton", command=self.toggle_legend)
        self.legend_toggle.pack(side="left", padx=(6, 0))
        self.actions = ttk.Frame(tools, style="Card.TFrame")
        self.actions.pack(side="right")
        self._fps_label = ttk.Label(self.actions, text="— FPS", width=8, anchor="e", style="CardMuted.TLabel")
        self._fps_label.pack(side="left", padx=(0, 6))
        Tooltip(self._fps_label, "Sky map animation frames per second")
        for text, hint, command in (("−", "Zoom out", lambda: self.zoom(1/1.5)),
                                    ("+", "Zoom in", lambda: self.zoom(1.5)),
                                    ("⊙", "Fit sky · wheel to zoom, drag to pan", self.reset_zoom)):
            button = ttk.Button(self.actions, text=text, width=2, style="MapIcon.TButton", command=command)
            button.pack(side="left", padx=2)
            Tooltip(button, hint)
        self.options = options = ttk.Frame(self, style="Card.TFrame")
        options.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        groups = []
        for col, title in enumerate(("Objects", "Labels", "Paths / range")):
            options.columnconfigure(col, weight=1)
            group = ttk.Frame(options, style="Card.TFrame")
            group.grid(row=0, column=col, sticky="nw")
            ttk.Label(group, text=title, style="CardMuted.TLabel").pack(anchor="w", pady=(0, 4))
            groups.append(group)
        layers, labels, following = groups
        star_layer_row = ttk.Frame(layers, style='Card.TFrame')
        small_label_row = ttk.Frame(labels, style='Card.TFrame')
        self.stars_button = ttk.Checkbutton(star_layer_row, text="Stars", variable=self.show_stars,
                                             style="Card.TCheckbutton", command=self._draw_stars)
        self.satellites_button = ttk.Checkbutton(layers, text="Satellites", variable=self.show_satellites,
                                                style="Card.TCheckbutton", command=self._satellites_changed)
        self.star_labels_button = ttk.Checkbutton(small_label_row, text="Stars", variable=self.show_star_labels,
                                                  style="Card.TCheckbutton", command=self._draw_stars)
        self.satellite_labels_button = ttk.Checkbutton(labels, text="Satellites", variable=self.show_satellite_labels,
                                                       style="Card.TCheckbutton", command=self._satellite_labels_changed)
        self.all_paths_button = ttk.Checkbutton(following, text="Satellites", variable=self.show_all_paths,
                                                 style="Card.TCheckbutton", command=self._paths_changed)
        self.aircraft_button = ttk.Checkbutton(layers, text="Aircraft", variable=self.show_aircraft,
                                                style="Card.TCheckbutton", command=self._draw_aircraft)
        self.tracked_distance_button = ttk.Checkbutton(following, text="Distance", variable=self.show_tracked_distance,
                                                       style="Card.TCheckbutton", command=self._distance_changed)
        self.guides_button = ttk.Checkbutton(star_layer_row, text="Guides", variable=self.show_patterns,
                                             style="Card.TCheckbutton", command=self._draw_stars)
        self.probes_button = ttk.Checkbutton(layers, text='Deep space', variable=self.show_probes,
                                             style='Card.TCheckbutton', command=self._draw_probes)
        star_layer_row.pack(anchor='w')
        for button in (self.stars_button, self.guides_button): button.pack(side='left')
        for button in (self.satellites_button, self.probes_button, self.aircraft_button):
            button.pack(anchor="w")
        self.tracked_label_button = ttk.Checkbutton(labels, text="Tracked only", variable=self.show_tracked_label_only,
                                                    style="Card.TCheckbutton", command=self._tracked_labels_changed)
        self.aircraft_labels_button = ttk.Checkbutton(small_label_row, text="Aircraft", variable=self.show_aircraft_labels,
                                                       style="Card.TCheckbutton", command=self._draw_aircraft)
        self.probe_labels_button = ttk.Checkbutton(labels, text='Deep space', variable=self.show_probe_labels,
                                                   style='Card.TCheckbutton', command=self._probe_labels_changed)
        small_label_row.pack(anchor='w')
        for button in (self.star_labels_button, self.aircraft_labels_button): button.pack(side='left')
        for button in (self.satellite_labels_button, self.probe_labels_button, self.tracked_label_button):
            button.pack(anchor="w")
        self.aircraft_paths_button = ttk.Checkbutton(following, text="Aircraft", variable=self.show_aircraft_paths,
                                                     style="Card.TCheckbutton", command=self._draw_aircraft)
        for button in (self.all_paths_button, self.aircraft_paths_button, self.tracked_distance_button):
            button.pack(anchor="w")
        self.aircraft_vectors_button = ttk.Checkbutton(following, text="Vectors", variable=self.show_aircraft_vectors,
                                                       style="Card.TCheckbutton", command=self._draw_aircraft)
        self.aircraft_vectors_button.pack(anchor="w")
        Tooltip(self.aircraft_vectors_button, 'Estimated aircraft motion · choose seconds ahead in the Aircraft tab')
        Tooltip(self.all_paths_button, "Paths of satellites currently above the horizon")
        Tooltip(self.tracked_distance_button, "Distance to the followed satellite or probe, and visible aircraft")
        self.options.grid_remove()
        self.canvas = tk.Canvas(self, width=650, height=520, bg=self.theme["plot_bg"],
                                highlightthickness=0)
        self.canvas.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        self.legend = SkyLegend(self, self.theme)
        self.legend.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        readout_row = ttk.Frame(self, style="Card.TFrame", height=32)
        readout_row.grid(row=4, column=0, sticky="ew", pady=(3, 0))
        readout_row.pack_propagate(False)
        self.readout = ttk.Label(readout_row, style="CardMuted.TLabel", wraplength=280)
        self.readout.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._resize)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Double-Button-1>", lambda event: self.zoom(1.5, event.x, event.y))
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-4>", lambda event: self._wheel(event, 1))
        self.canvas.bind("<Button-5>", lambda event: self._wheel(event, -1))
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<Leave>", lambda event: self._idle_readout())
        self._idle_readout()
        self.avoid_aircraft.trace_add('write', self._avoidance_display_changed)
        self._animation_job = self.after(33, self._animate) if rendering else None
        self.bind("<Destroy>", self._destroyed, add=True)

    def set_rendering(self, enabled):
        self.rendering = enabled
        if enabled:
            self._background_key = None
            self._draw()
            if self._animation_job is None:
                self._animation_job = self.after(33, self._animate)
        else:
            if self._animation_job is not None:
                self.after_cancel(self._animation_job)
                self._animation_job = None
            self._geometry = None

    def set_theme(self, theme):
        """Repaint the existing view while preserving geometry and selections."""
        self.theme = theme
        self.canvas.configure(bg=theme["plot_bg"])
        self.legend.set_theme(theme)
        self._background_key = self._path_key = None
        self._draw()

    def toggle_layers(self):
        showing = bool(self.options.winfo_manager())
        self.options.grid_remove() if showing else self.options.grid()
        self.layers_toggle.configure(text="▸ Layers" if showing else "▾ Layers")

    def toggle_legend(self):
        showing = bool(self.legend.winfo_manager())
        self.legend.grid_remove() if showing else self.legend.grid()
        self.legend_toggle.configure(text="▸ Legend" if showing else "▾ Legend")

    def set_observer_context(self, context):
        if context != self._observer_context:
            self._observer_context = context
            self._live_motion = bool(context and context[2])
            for motion in self._motion.values():
                motion.clear()

    @foreground_work
    def _update_motion(self, kind, positions, sample_time=None):
        if not getattr(self, 'rendering', True):
            return
        motion = getattr(self, "_motion", {}).get(kind)
        if motion is None:
            return
        attr = {"star": "hip", "satellite": "norad", "aircraft": "icao", "probe": "horizons_id"}[kind]
        if kind == "aircraft":
            # Enter/leave the bearing-only outer ring immediately, rather than
            # easing a below-horizon dot through the visible sky.
            for plane, az, el, distance in positions:
                old = motion.points.get(plane.icao)
                if old is not None and (old.position[2] >= 0) != (el >= 0):
                    del motion.points[plane.icao]
        motion.update(((getattr(row[0], attr), *row[1:]) for row in positions),
                      stamp=sample_time.timestamp() if sample_time is not None else None,
                      smooth=self._live_motion)

    def _display_direction(self, kind, key, raw):
        motion = getattr(self, "_motion", {}).get(kind)
        value = motion.sample(key) if motion is not None else None
        return (*value[:2], *raw[2:]) if value is not None else raw

    def _remember_item(self, kind, key, item):
        items = getattr(self, "_motion_items", {}).get(kind)
        if items is not None:
            items.setdefault(key, []).append(item)
        return item

    def set_stars(self, positions, *, sample_time=None):
        motion = getattr(self, "_motion", {}).get("star")
        same_visible = (getattr(self, "_live_motion", False) and motion is not None and bool(motion.points)
                        and {star.hip for star, _, el in self.stars if el >= 0}
                        == {star.hip for star, _, el in positions if el >= 0})
        self._update_motion("star", positions, sample_time)
        self.stars = positions
        # Live animation already moves retained markers, labels and constellation lines.
        if same_visible:
            # A stale snapshot snaps to its new position on the next animation frame.
            motion.active_until = max(motion.active_until, time.monotonic())
        else:
            self._draw_stars()

    def set_satellites(self, positions, selected=None, track=(), *, sample_time=None, context=None):
        if hasattr(self, "_motion") and context != self._satellite_context:
            self._satellite_context = context
            self._motion["satellite"].clear()
        self._update_motion("satellite", (row for row in positions if row[2] >= -1), sample_time)
        self.satellites, self.selected_satellite, self.satellite_track = positions, selected, track
        self._draw_satellites()

    def set_probes(self, positions, selected=None, *, sample_time=None):
        self._update_motion('probe', positions, sample_time)
        self.probes, self.selected_probe = positions, selected
        self._draw_probes()

    def set_aircraft(self, positions, selected=None, notice='', paths=None, *, observer=None):
        self._update_motion("aircraft", positions)
        self.aircraft, self.selected_aircraft, self._aircraft_notice = positions, selected, notice
        self.aircraft_paths = paths or {}
        self.aircraft_observer = observer
        self._draw_aircraft()
        self._idle_readout()

    @foreground_work
    def _animate(self):
        self._animation_job = None
        now = time.monotonic()
        if self._geometry is not None and self.winfo_viewable():
            self._fps_frames += 1
            for kind, attr, field in (("star", "hip", "_star_pixels"),
                                      ("satellite", "norad", "_satellite_pixels"),
                                      ("probe", "horizons_id", "_probe_pixels"),
                                      ("aircraft", "icao", "_aircraft_pixels")):
                motion = self._motion[kind]
                if motion.active_until < self._animation_last:
                    continue
                pixels, offsets, redraw_dots = [], {}, False
                for x, y, item, *raw in getattr(self, field):
                    key = getattr(item, attr)
                    value = motion.sample(key, now)
                    if value is None:
                        continue
                    az, el, distance = value
                    nx, ny = self._project_aircraft(az, el) if kind == "aircraft" else self._project(az, el)
                    dx, dy = nx - x, ny - y
                    # Numeric canvas IDs avoid a tag search over the whole map
                    # for every marker on every animation frame.
                    moved = max(abs(dx), abs(dy)) >= .125
                    redraw_dots = redraw_dots or moved or (el >= 0) != (raw[1] >= 0)
                    for canvas_item in self._motion_items[kind].get(key, ()):
                        if moved:
                            self.canvas.move(canvas_item, dx, dy)
                        if (el >= 0) != (raw[1] >= 0):
                            self.canvas.itemconfigure(canvas_item, state="normal" if el >= 0 else "hidden")
                    if not moved:
                        nx, ny, dx, dy = x, y, 0., 0.
                    offsets[key] = dx, dy
                    pixels.append((nx, ny, item, az, el, *raw[2:]))
                setattr(self, field, pixels)
                if kind == "satellite" and self._raster_satellites and redraw_dots:
                    self._paint_satellite_dots()
                if kind == "star":
                    guides = []
                    for line, first, second, previous, visible in self._guide_items:
                        a, b = motion.sample(first, now), motion.sample(second, now)
                        if a is not None and b is not None:
                            coords = (*self._project(*a[:2]), *self._project(*b[:2]))
                            if max(abs(p-q) for p, q in zip(previous, coords)) >= .125:
                                self.canvas.coords(line, *coords)
                                previous = coords
                            above = min(a[1], b[1]) >= 0
                            if above != visible:
                                self.canvas.itemconfigure(line, state="normal" if above else "hidden")
                            guides.append((line, first, second, previous, above))
                    self._guide_items = guides
                elif kind == "satellite" and self._next_satellite_pixel is not None:
                    x, y, sat, forecast, future = self._next_satellite_pixel
                    if not future and sat.norad in offsets:
                        dx, dy = offsets[sat.norad]
                        value = motion.sample(sat.norad, now)
                        self._next_satellite_pixel = (x+dx, y+dy, sat, forecast, future) if value[1] >= 0 else None
                elif kind == "aircraft":
                    hits = []
                    for box, plane, az, el, distance in self._aircraft_label_hits:
                        dx, dy = offsets.get(plane.icao, (0, 0))
                        value = motion.sample(plane.icao, now)
                        if value is not None:
                            hits.append(((box[0]+dx, box[1]+dy, box[2]+dx, box[3]+dy), plane, *value[:2], distance))
                    self._aircraft_label_hits = hits
                    for plane, coords, az, el, distance in self._aircraft_vector_hits:
                        dx, dy = offsets.get(plane.icao, (0, 0))
                        if dx or dy:
                            coords[0] += dx; coords[1] += dy
                            self.canvas.coords(self._aircraft_vector_lines[plane.icao], *coords)
            if self._motion["commanded"].active_until >= self._animation_last:
                self._draw_markers()
            self._draw_aircraft_exclusions()
            elapsed = now - self._fps_since
            if elapsed >= 1:
                self._fps_label.configure(text=f"{self._fps_frames / elapsed:.0f} FPS")
                self._fps_since, self._fps_frames = now, 0
        else:
            self._fps_since, self._fps_frames = now, 0
        self._animation_last = now
        elapsed = (time.monotonic() - now) * 1000
        self._animation_job = self.after(max(16, 33 - int(elapsed), int(elapsed)), self._animate)

    def _destroyed(self, event):
        if event.widget is self and self._animation_job is not None:
            self.after_cancel(self._animation_job)
            self._animation_job = None

    def _paint_satellite_dots(self):
        """Batch dense catalogs into one image instead of thousands of GDI shapes."""
        photo = self._satellite_photo
        width, height = photo.width(), photo.height()
        points = ((x, y) for x, y, _, az, el, distance in self._satellite_pixels if el >= 0)
        photo.configure(data=dot_image(width, height, points, self.theme["satellite"]), format="png")

    def _below_aircraft_visible(self):
        option = getattr(self, 'show_below_aircraft', None)
        return option is not None and option.get()

    def _avoidance_display_changed(self, *_):
        self.legend.set_exclusion_visible(self.avoid_aircraft.get())
        self._draw_aircraft_exclusions()

    def set_exclusion_radius(self):
        try:
            radius = float(self.aircraft_exclusion_radius.get())
            if not math.isfinite(radius) or not .5 <= radius <= 30:
                raise ValueError()
            self._exclusion_radius = radius
        except ValueError:
            pass
        self.aircraft_exclusion_radius.set(f'{self._exclusion_radius:g}')
        self._draw_aircraft_exclusions()

    def _draw_aircraft_exclusions(self):
        option = getattr(self, 'avoid_aircraft', None)
        if option is None or not option.get():
            items = getattr(self, '_exclusion_items', {})
            if items:
                self.canvas.delete('aircraft-exclusion')
                items.clear()
            return
        if self._geometry is None:
            return
        wanted, changed = set(), False
        now = datetime.now(UTC)
        for plane, az, el, distance in self.aircraft:
            if el+self._exclusion_radius < 0 or not -5 <= (now-plane.observed).total_seconds() <= 30:
                continue
            az, el = self._display_direction('aircraft', plane.icao, (az, el))
            x, y = self._project(az, el)
            wanted.add(plane.icao)
            signature = self._geometry, self._exclusion_radius, self.theme['aircraft_exclusion']
            old = self._exclusion_items.get(plane.icao)
            if old is not None and old[3] == signature and math.hypot(x-old[1], y-old[2]) < .125:
                continue
            boundary = visible_exclusion_boundary(az, el, self._exclusion_radius)
            if len(boundary) < 3:
                wanted.discard(plane.icao)
                continue
            points = [v for a, e in boundary for v in self._project(a, e)]
            if old is None:
                item = self.canvas.create_polygon(points, fill=self.theme['aircraft_exclusion'],
                    stipple='gray25', outline=self.theme['aircraft_exclusion'], width=1.5, tags='aircraft-exclusion')
            else:
                item = old[0]
                self.canvas.coords(item, *points)
                self.canvas.itemconfigure(item, fill=self.theme['aircraft_exclusion'], outline=self.theme['aircraft_exclusion'])
            self._exclusion_items[plane.icao] = item, x, y, signature
            changed = True
        for key in set(self._exclusion_items)-wanted:
            self.canvas.delete(self._exclusion_items.pop(key)[0])
            changed = True
        if changed and self.canvas.find_withtag('background'):
            self.canvas.tag_raise('aircraft-exclusion', 'background')

    def _project_aircraft(self, azimuth, elevation):
        if elevation >= 0:
            return self._project(azimuth, elevation)
        cx, cy, radius = self._geometry
        angle = math.radians(azimuth)
        return cx+(radius+10)*math.sin(angle), cy-(radius+10)*math.cos(angle)

    def _vector_time_changed(self):
        if not self.winfo_exists():
            return
        try:
            seconds = int(self.aircraft_vector_seconds.get())
            if not 5 <= seconds <= 300:
                raise ValueError()
            self._aircraft_vector_horizon = seconds
        except ValueError:
            pass
        self.aircraft_vector_seconds.set(str(self._aircraft_vector_horizon))
        self._draw_aircraft()

    def _draw_aircraft_vectors(self):
        self._aircraft_vector_hits = []
        self._aircraft_vector_lines = {}
        option = getattr(self, 'show_aircraft_vectors', None)
        observer = getattr(self, 'aircraft_observer', None)
        if option is None or not option.get() or observer is None:
            return
        now = datetime.now(UTC)
        seconds = self._aircraft_vector_horizon
        rows = sorted(self._aircraft_pixels, key=lambda row:(row[2].icao != self.selected_aircraft, row[-1]))
        for x, y, plane, az, el, distance in rows[:MAX_AIRCRAFT_VECTORS]:
            prediction = prediction_path(plane, *observer, now, seconds)
            if not prediction:
                continue
            coords = [x, y]
            for predicted_az, predicted_el, _ in prediction[1:]:
                coords.extend(self._project_aircraft(predicted_az, predicted_el))
            color = self.theme['aircraft_below' if el < 0 else 'aircraft']
            line = self.canvas.create_line(coords, fill=color, dash=(6, 4), arrow='last',
                                           width=2 if plane.icao == self.selected_aircraft else 1,
                                           tags='aircraft-vector')
            self._aircraft_vector_lines[plane.icao] = line
            self._aircraft_vector_hits.append((plane, coords, az, el, distance))
            if plane.icao == self.selected_aircraft:
                self.canvas.create_text(coords[-2]+6, coords[-1]-7, text=f'+{seconds}s',
                                         anchor='w', fill=color, font=('Arial', 9), tags='aircraft-vector')

    @foreground_work
    def _draw_aircraft(self):
        if self._geometry is None:
            return
        c = self.canvas
        c.delete('aircraft')
        c.delete('aircraft-path')
        c.delete('aircraft-vector')
        self._aircraft_vector_hits = []
        self._aircraft_vector_lines = {}
        if hasattr(self, "_motion_items"):
            self._motion_items["aircraft"].clear()
        self._aircraft_pixels = []
        self._aircraft_label_hits = []
        self._draw_aircraft_exclusions()
        if not self.show_aircraft.get():return
        self._draw_aircraft_paths()
        for plane,az,el,distance in self.aircraft:
            az, el, distance = self._display_direction("aircraft", plane.icao, (az, el, distance))
            if el < 0 and not self._below_aircraft_visible():continue
            x,y = self._project_aircraft(az,el)
            if not -8 <= x <= c.winfo_width()+8 or not -8 <= y <= c.winfo_height()+8:continue
            tags = ('aircraft', f'aircraft-{plane.icao}')
            color = self.theme['aircraft_below' if el < 0 else 'aircraft']
            if el < 0:
                item = c.create_oval(x-3,y-3,x+3,y+3,fill=color,outline='',tags=(*tags, 'aircraft-below'))
            else:
                item = c.create_polygon(x,y-4,x+3,y+3,x-3,y+3,fill=color,outline='',tags=tags)
            self._remember_item("aircraft", plane.icao, item)
            if plane.icao == self.selected_aircraft:
                self._remember_item("aircraft", plane.icao,
                    c.create_oval(x-7,y-7,x+7,y+7,outline=color,width=2,tags=tags))
            self._aircraft_pixels.append((x,y,plane,az,el,distance))
        self._draw_aircraft_vectors()
        names = self.show_aircraft_labels.get()
        option = getattr(self,'show_tracked_distance',None)
        distances = option is not None and option.get()
        if names or distances:
            for x,y,plane,az,el,distance in sorted(self._aircraft_pixels,
                    key=lambda row:(row[2].icao != self.selected_aircraft,-row[4]))[:MAX_AIRCRAFT_LABELS]:
                text = plane.name if names else ''
                if distances and math.isfinite(distance) and distance >= 0:
                    text = (text+' · ' if text else '')+f'{distance:.1f} km'
                if not text:continue
                color = self.theme['aircraft_below' if el < 0 else 'aircraft']
                label = c.create_text(x+6,y-6,text=text,anchor='w',fill=color,font=('Arial',9),tags=('aircraft','aircraft-label',f'aircraft-{plane.icao}'))
                self._remember_item("aircraft", plane.icao, label)
                bbox = c.bbox(label)
                if isinstance(bbox,tuple):self._aircraft_label_hits.append((bbox,plane,az,el,distance))
        c.tag_raise('aircraft')
        c.tag_raise('marker')

    def _draw_aircraft_paths(self):
        option = getattr(self,'show_aircraft_paths',None)
        if option is None or not option.get():return
        for icao,track in self.aircraft_paths.items():
            points,previous = [],None
            def flush():
                if len(points) >= 4:
                    self.canvas.create_line(points,fill=self.theme['aircraft'],
                                            width=2 if icao == self.selected_aircraft else 1,
                                            dash=(3,3),tags='aircraft-path')
            for moment,az,el in track:
                if el < 0 or (previous is not None and (moment-previous).total_seconds() > TRAIL_GAP_SECONDS):
                    flush();points = []
                if el >= 0:points.extend(self._project(az,el))
                previous = moment
            flush()
        self.canvas.tag_raise('aircraft-path','background')

    def _distance_changed(self):
        self._draw_satellites()
        self._draw_aircraft()
        self._draw_probes()

    def _satellites_visible(self):
        option = getattr(self,'show_satellites',None)
        return option is None or option.get()

    def _satellites_changed(self):
        self._draw_satellites()
        self.on_paths_change()
        self._idle_readout()

    def _aircraft_at(self,x,y):
        for (left,top,right,bottom),plane,az,el,distance in getattr(self,'_aircraft_label_hits',()):
            if left-2 <= x <= right+2 and top-2 <= y <= bottom+2:
                return plane,az,el,distance
        candidates = [(math.hypot(x-sx,y-sy),plane,az,el,distance)
                      for sx,sy,plane,az,el,distance in getattr(self,'_aircraft_pixels',())]
        nearest = min(candidates,key=lambda row:row[0],default=None)
        if nearest is not None and nearest[0] <= 10:
            return nearest[1:]
        for plane, coords, az, el, distance in getattr(self, '_aircraft_vector_hits', ()):
            for i in range(0, len(coords)-2, 2):
                ax, ay, bx, by = coords[i:i+4]
                dx, dy = bx-ax, by-ay
                t = max(0, min(1, ((x-ax)*dx+(y-ay)*dy)/(dx*dx+dy*dy))) if dx or dy else 0
                if math.hypot(x-ax-t*dx, y-ay-t*dy) <= 5:
                    return plane, az, el, distance
        return None

    def set_tracking_state(self, tracked=None, next_satellite=None):
        """Display active tracking and a (satellite, forecast) pair without aiming."""
        if (tracked, next_satellite) != (self.tracked_satellite, self.next_satellite):
            self.tracked_satellite, self.next_satellite = tracked, next_satellite
            self._draw_satellites()
            self._draw_probes()

    def set_slew_path(self, points=(), destination=None):
        points = tuple(points)
        if (points, destination) != (self.slew_points, self.slew_destination):
            self.slew_points, self.slew_destination = points, destination
            self._draw_slew()

    def _satellite_labels_changed(self):
        if self.show_satellite_labels.get():
            self.show_tracked_label_only.set(False)
        self._draw_satellites()
        self._draw_probes()

    def _tracked_labels_changed(self):
        if self.show_tracked_label_only.get():
            self.show_satellite_labels.set(False)
            if hasattr(self, 'show_probe_labels'): self.show_probe_labels.set(False)
        self._draw_satellites()
        self._draw_probes()

    def _probe_labels_changed(self):
        if self.show_probe_labels.get(): self.show_tracked_label_only.set(False)
        self._draw_probes()
        self._draw_satellites()

    def set_overview_paths(self, paths, notice=""):
        self.overview_paths = paths
        self._path_revision += 1
        self._path_notice = notice
        self._draw_paths()
        self._idle_readout()

    def set_path_highlights(self, zenith=None, distance=None):
        if (zenith, distance) != (self._nearest_zenith, self._nearest_distance):
            self._nearest_zenith, self._nearest_distance = zenith, distance
            self._draw_paths()

    def set_tracking_speed(self, speed):
        """Show sampled axis-speed gaps alongside geometric servo limits."""
        try:
            speed = float(speed) if speed is not None else None
            if speed is not None and (not math.isfinite(speed) or speed <= 0):
                speed = None
        except (TypeError, ValueError):
            speed = None
        if speed != self._tracking_speed:
            self._tracking_speed = speed
            self._path_key = None
            self._draw_paths()

    def _path_style(self, norad, selected=False):
        zenith = norad is not None and norad == self._nearest_zenith
        distance = norad is not None and norad == self._nearest_distance
        if zenith or distance:
            return (self.theme["path_both"] if zenith and distance else
                    self.theme["path_zenith"] if zenith else self.theme["path_nearest"],
                    3 if selected else 2)
        return (self.theme["path_selected"], 2) if selected else (self.theme["path_other"], 1)

    def _paths_changed(self):
        self._draw_paths()
        self.on_paths_change()

    def select_star(self, hip):
        if hip != self.selected_star:
            self.selected_star = hip
            self._draw_stars()

    def reset_zoom(self):
        self._zoom, self._offset = 1.0, (0.0, 0.0)
        self._draw()

    def zoom(self, factor, x=None, y=None):
        if self._geometry is None:
            return
        cx, cy, radius = self._geometry
        x = self.canvas.winfo_width()/2 if x is None else x
        y = self.canvas.winfo_height()/2 if y is None else y
        new_zoom = min(8.0, max(1.0, self._zoom*factor))
        ratio = new_zoom/self._zoom
        base_radius = radius/self._zoom
        self._offset = (self._offset[0] + (x-cx)*(1-ratio)/base_radius,
                        self._offset[1] + (y-cy)*(1-ratio)/base_radius)
        self._zoom = new_zoom
        if new_zoom == 1:
            self._offset = (0.0, 0.0)
        self._draw()

    def _wheel(self, event, direction=None):
        direction = direction if direction is not None else event.delta
        self.zoom(1.25 if direction > 0 else 1/1.25, event.x, event.y)
        return "break"

    def _press(self, event):
        self._drag_start = (event.x, event.y, self._offset)
        self._dragged = False

    def _drag(self, event):
        if self._drag_start is None:
            return
        x, y, offset = self._drag_start
        dx, dy = event.x-x, event.y-y
        if math.hypot(dx, dy) < 4 and not self._dragged:
            return
        self._dragged = True
        radius = self._geometry[2]/self._zoom
        self._offset = (offset[0]+dx/radius, offset[1]+dy/radius)
        self.canvas.configure(cursor="fleur")
        self._draw()

    def _release(self, event):
        if not self._dragged:
            self._pick(event)
        self._drag_start = None
        self.canvas.configure(cursor="")

    @staticmethod
    def _marker(value):
        if value is None:
            return None
        try:
            azimuth, elevation = value
            elevation = float(elevation)
            if not math.isfinite(elevation) or not 0 <= elevation <= 90:
                return None
            if azimuth is None:
                return (None, 90.0) if abs(elevation - 90) <= 1e-8 else None
            azimuth = float(azimuth)
            if not math.isfinite(azimuth) or not 0 <= azimuth <= 360:
                return None
            return (azimuth % 360, elevation)
        except (TypeError, ValueError):
            return None

    def set_view(self, alignment, commanded=None, target=None):
        commanded, target = (self._marker(value) for value in (commanded, target))
        view = (alignment, commanded, target)
        if view == self._view:
            return
        alignment_changed = alignment != self.alignment
        motion = getattr(self, "_motion", {}).get("commanded")
        if motion is not None:
            if alignment_changed:
                motion.clear()
            motion.update((("pointer", *commanded),) if commanded is not None else ())
        self._view = view
        self.alignment = alignment
        self.commanded, self.target = commanded, target
        self._draw()
        if alignment_changed:
            self._idle_readout()

    def _resize(self, event):
        self.readout.configure(wraplength=max(180, event.width))
        self._draw()
        self._idle_readout()

    def _project(self, azimuth, elevation):
        cx, cy, radius = self._geometry
        distance = radius * (90 - elevation) / 90
        angle = math.radians(azimuth or 0)
        return (cx + distance * math.sin(angle),
                cy - distance * math.cos(angle))

    @foreground_work
    def _draw(self):
        if not getattr(self, 'rendering', True):
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 80 or height < 140:
            return
        background_key = (width, height, self.alignment, self._zoom, self._offset)
        if background_key != self._background_key:
            self._background_key = background_key
            self._slew_key = None
            self._draw_background(width, height)
            self._draw_stars()
            self._draw_satellites()
            self._draw_probes()
            self._draw_aircraft()
        self._draw_slew()
        self._draw_markers()

    @foreground_work
    def _draw_slew(self):
        if self._geometry is None:
            return
        track = getattr(self, "slew_points", ())
        destination = getattr(self, "slew_destination", None)
        key = (self._geometry, track, destination, self.theme["slew"])
        if key == getattr(self, "_slew_key", None):
            return
        self._slew_key = key
        c = self.canvas
        c.delete("planned-slew")
        if len(track) > 1:
            points = [value for az, el in track for value in self._project(az, el)]
            c.create_line(points, fill=self.theme["slew"], width=2, dash=(8, 3), arrow="last", tags="planned-slew")
        if destination is not None:
            x, y = self._project(*destination)
            c.create_oval(x-6, y-6, x+6, y+6, outline=self.theme["slew"], width=2, tags="planned-slew")
        c.tag_raise("planned-slew")
        c.tag_raise("satellite")
        c.tag_raise("aircraft-vector")
        c.tag_raise("aircraft")
        c.tag_raise("marker")

    def _draw_background(self, width, height):
        c = self.canvas
        c.delete("all")
        getattr(self, '_exclusion_items', {}).clear()
        self._path_key = None
        cx, cy = width / 2, height / 2
        base_radius = max(20, min(width / 2 - 35, height / 2 - 35))
        cx += self._offset[0]*base_radius
        cy += self._offset[1]*base_radius
        radius = base_radius*self._zoom
        self._geometry = (cx, cy, radius)
        sectors = ()
        self._coverage_valid = False
        if self.alignment is not None:
            try:
                sectors = coverage_sectors(self.alignment)
                self._coverage_valid = True
            except (TypeError, ValueError):
                pass
        c.create_oval(cx-radius, cy-radius, cx+radius, cy+radius,
                      fill=self.theme["limit"] if self._coverage_valid else self.theme["unknown"],
                      outline="")
        for start, span, minimum_elevation in sectors:
            steps = max(2, math.ceil(abs(span) / 2))
            points = [cx, cy]
            for step in range(steps + 1):
                points.extend(self._project(start + span * step / steps, minimum_elevation))
            c.create_polygon(points, fill=self.theme["reachable"], outline="")
        if self._coverage_valid:
            # Pan is undefined at the zenith. All sectors meet at this single
            # physically reachable direction, including inside an azimuth gap.
            c.create_oval(cx-2, cy-2, cx+2, cy+2, fill=self.theme["reachable"], outline="")
        for elevation in (0, 30, 60):
            ring_radius = radius * (90 - elevation) / 90
            c.create_oval(cx-ring_radius, cy-ring_radius, cx+ring_radius, cy+ring_radius,
                          outline=self.theme["ring"] if elevation == 0 else self.theme["minor_ring"],
                          width=1, dash=() if elevation == 0 else (2, 3))
            if elevation:
                c.create_text(cx+ring_radius+3, cy-5, text=f"{elevation}°",
                              fill=self.theme["muted"], anchor="sw", font=("Arial", 9))
        for azimuth, label in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            x, y = self._project(azimuth, 0)
            c.create_line(cx, cy, x, y, fill=self.theme["grid"], dash=(2, 4))
            angle = math.radians(azimuth)
            c.create_text(x+23*math.sin(angle), y-23*math.cos(angle),
                          text=label, fill=self.theme["muted"], font=("Arial", 9, "bold"))
        c.create_text(cx-5, cy+8, text="90°", anchor="ne", fill=self.theme["muted"],
                      font=("Arial", 9))
        if not self._coverage_valid:
            c.create_text(cx, cy-20, text="Set valid alignment", fill=self.theme["muted"],
                          font=("Arial", 10), width=max(80, radius*1.5))

        c.addtag_all("background")
        self._idle_readout()

    @foreground_work
    def _draw_stars(self):
        if self._geometry is None:
            return
        c = self.canvas
        c.delete("star")
        if hasattr(self, "_motion_items"):
            self._motion_items["star"].clear()
        self._star_pixels = []
        self._guide_items = []
        if not self.show_stars.get():
            return
        visible = {}
        for star, az, el in self.stars:
            az, el = self._display_direction("star", star.hip, (az, el))
            if el >= 0:
                visible[star.hip] = star, az, el
        width, height = c.winfo_width(), c.winfo_height()
        if self.show_patterns.get():
            for name, paths in PATTERNS.items():
                for path in paths:
                    for first, second in zip(path, path[1:]):
                        if first in visible and second in visible:
                            line = c.create_line(*self._project(*visible[first][1:]),
                                          *self._project(*visible[second][1:]),
                                          fill=self.theme["guide"], width=1, tags="star")
                            self._guide_items.append((line, first, second,
                                (*self._project(*visible[first][1:]), *self._project(*visible[second][1:])), True))
        occupied = []
        show_labels = self.show_star_labels.get()
        for hip, (star, az, el) in visible.items():
            x, y = self._project(az, el)
            if not -8 <= x <= width+8 or not -8 <= y <= height+8:
                continue
            selected = hip == self.selected_star
            r = max(.75, min(2.0, 1.9 - .3*star.magnitude))
            tags = ("star", f"star-{hip}")
            self._remember_item("star", hip, c.create_oval(x-r, y-r, x+r, y+r, fill=self.theme["star"], outline="", tags=tags))
            self._star_pixels.append((x, y, star, az, el))
            if selected:
                self._remember_item("star", hip, c.create_oval(x-6, y-6, x+6, y+6, outline=self.theme["target"], width=2, tags=tags))
            if show_labels and (selected or star.magnitude < (2.1 if self._zoom < 2 else 3.5)):
                text = star.name
                box = (x+6, y-13, x+8+len(text)*6, y+2)
                if selected or not any(box[0] < b[2] and box[2] > b[0] and box[1] < b[3] and box[3] > b[1]
                                       for b in occupied):
                    self._remember_item("star", hip,
                        c.create_text(x+6, y-5, text=text, fill=self.theme["target"] if selected else self.theme["star"],
                                      anchor="w", font=("Arial", 9), tags=("star", "star-label", f"star-{hip}")))
                    occupied.append(box)
        c.tag_raise("satellite")
        c.tag_raise("aircraft-vector")
        c.tag_raise("aircraft")
        c.tag_raise("marker")

    @foreground_work
    def _draw_probes(self):
        if getattr(self, '_geometry', None) is None:
            return
        c = self.canvas; c.delete('probe')
        if 'probe' in getattr(self, '_motion_items', {}): self._motion_items['probe'].clear()
        self._probe_pixels = []
        if not getattr(self, 'show_probes', None) or not self.show_probes.get(): return
        for probe, az, el, distance in self.probes:
            if el < 0: continue
            az, el, distance = self._display_direction('probe', probe.horizons_id, (az, el, distance))
            if el < 0: continue
            x, y = self._project(az, el)
            tags = ('probe', f'probe-{probe.horizons_id}')
            self._remember_item('probe', probe.horizons_id, c.create_polygon(x, y-4, x+4, y, x, y+4, x-4, y,
                                outline=self.theme['probe'], fill=self.theme['plot_bg'], width=1.5, tags=tags))
            if probe.horizons_id == self.selected_probe:
                self._remember_item('probe', probe.horizons_id, c.create_oval(x-7, y-7, x+7, y+7,
                                    outline=self.theme['target'], width=2, tags=tags))
            tracked = probe.horizons_id == self.tracked_satellite
            named = self.show_probe_labels.get() or tracked and self.show_tracked_label_only.get()
            ranged = tracked and self.show_tracked_distance.get()
            if named or ranged:
                label = probe.name if named else ''
                if ranged: label += (' · ' if label else '') + f'{distance/AU_KM:.2f} AU'
                self._remember_item('probe', probe.horizons_id, c.create_text(x+9, y-7, text=label,
                                    fill=self.theme['probe'], anchor='sw', font=('Arial', 9), tags=tags))
            self._probe_pixels.append((x, y, probe, az, el, distance))
        c.tag_raise('probe')
        c.tag_raise('marker')

    def _probe_at(self, x, y):
        rows = [(math.hypot(x-sx, y-sy), probe, az, el, distance)
                for sx, sy, probe, az, el, distance in getattr(self, '_probe_pixels', ()) if el >= 0]
        closest = min(rows, key=lambda row: row[0], default=None)
        return closest[1:] if closest and closest[0] <= 9 else None

    def _draw_satellites(self):
        if self._geometry is None:
            return
        c = self.canvas
        c.delete("satellite")
        if hasattr(self, "_motion_items"):
            self._motion_items["satellite"].clear()
        self._satellite_pixels = []
        self.satellite_label_count = 0
        self.satellite_labels_limited = False
        self._next_satellite_pixel = None
        self._raster_satellites = False
        self._draw_paths()
        if not self._satellites_visible():return
        width, height = c.winfo_width(), c.winfo_height()
        if hasattr(self, "_motion_items") and len(self.satellites) > 1000:
            self._raster_satellites = True
            if self._satellite_photo is None or (self._satellite_photo.width(), self._satellite_photo.height()) != (width, height):
                self._satellite_photo = tk.PhotoImage(master=self, width=width, height=height)
            c.create_image(0, 0, anchor="nw", image=self._satellite_photo, tags=("satellite", "satellite-dots"))
        for sat, az, el, distance in self.satellites:
            if el < -1:
                continue
            az, el, distance = self._display_direction("satellite", sat.norad, (az, el, distance))
            if el < 0:
                continue
            x, y = self._project(az, el)
            if not -8 <= x <= width+8 or not -8 <= y <= height+8:
                continue
            selected = sat.norad == self.selected_satellite
            tags = ("satellite", f"satellite-{sat.norad}")
            if not self._raster_satellites:
                self._remember_item("satellite", sat.norad,
                    c.create_rectangle(x-2, y-2, x+2, y+2, fill=self.theme["satellite"], outline=self.theme["plot_bg"], tags=tags))
            if selected:
                self._remember_item("satellite", sat.norad,
                    c.create_oval(x-6, y-6, x+6, y+6, outline=self.theme["target"], width=2, tags=tags))
            self._satellite_pixels.append((x, y, sat, az, el, distance))
        if self._raster_satellites:
            self._paint_satellite_dots()
        prediction = getattr(self, "next_satellite", None)
        if prediction is not None:
            satellite, forecast = prediction
            current = next((row for row in self.satellites if row[0].norad == satellite.norad), None)
            future = current is None or current[2] < 0
            az, el = (forecast.azimuth, forecast.elevation) if future else current[1:3]
            if not future:
                az, el = self._display_direction("satellite", satellite.norad, (az, el))
            x, y = self._project(az, el)
            if el >= 0 and -10 <= x <= width+10 and -10 <= y <= height+10:
                item = c.create_polygon(x, y-9, x+9, y, x, y+9, x-9, y, fill="", outline=self.theme["forecast"],
                                 width=2, dash=(3, 3), tags=("satellite", "next-satellite", "future-next" if future else f"satellite-{satellite.norad}"))
                if not future:
                    self._remember_item("satellite", satellite.norad, item)
                self._next_satellite_pixel = (x, y, satellite, forecast, future)
        only = getattr(self, "show_tracked_label_only", None)
        tracked_only = only is not None and only.get()
        tracked = getattr(self, "tracked_satellite", None)
        labels = []
        if tracked_only:
            labels = [row for row in self._satellite_pixels if row[2].norad == tracked]
        elif self.show_satellite_labels.get():
            def label_priority(row):
                norad, elevation = row[2].norad, row[4]
                rank = (0 if norad == tracked else 1 if norad == self.selected_satellite else
                        2 if norad == self._nearest_zenith else
                        3 if norad == self._nearest_distance else 4)
                return rank, -elevation, norad
            labels = sorted(self._satellite_pixels, key=label_priority)[:MAX_SATELLITE_LABELS]
            self.satellite_labels_limited = len(self._satellite_pixels) > len(labels)
        named = {row[2].norad for row in labels}
        distance_option = getattr(self, "show_tracked_distance", None)
        show_distance = distance_option is not None and distance_option.get()
        if show_distance and tracked not in named:
            labels += [row for row in self._satellite_pixels if row[2].norad == tracked]
        self.satellite_label_count = len(labels)
        for x, y, sat, az, el, distance in labels:
            text = sat.name if sat.norad in named else ""
            if show_distance and sat.norad == tracked and math.isfinite(distance) and distance >= 0:
                text = (text+" · " if text else "")+f"{distance:,.0f} km"
            if not text:
                continue
            self._remember_item("satellite", sat.norad, c.create_text(x+7, y-7, text=text, anchor="w",
                          fill=self.theme["commanded"] if sat.norad == tracked else self.theme["satellite"],
                          font=("Arial", 9), tags=("satellite", "satellite-label", f"satellite-{sat.norad}")))
        c.tag_raise("aircraft-vector")
        c.tag_raise("aircraft")
        c.tag_raise("marker")

    @foreground_work
    def _draw_paths(self):
        if self._geometry is None:
            return
        above_horizon = frozenset(sat.norad for sat,az,el,distance in self.satellites if el >= 0)
        key = (self._geometry, self._satellites_visible(), self.show_all_paths.get(), self._path_revision,
               above_horizon, self.selected_satellite, self.satellite_track, self._nearest_zenith, self._nearest_distance,
               getattr(self, "alignment", None), getattr(self, "_tracking_speed", None))
        if key == self._path_key:
            return
        self._path_key = key
        c = self.canvas
        c.delete("satellite-path")
        if not self._satellites_visible():return
        analysis_context = (getattr(self, "alignment", None), getattr(self, "_tracking_speed", None))
        if analysis_context != getattr(self, "_path_analysis_context", None):
            self._path_analysis_context = analysis_context
            self._path_analysis = {}
        cache = self._path_analysis
        keep = set()
        def draw_segment(track, color, width, tag, blocked=False):
            points = []
            tags = ("satellite-path", tag, "unreachable-satellite-path") if blocked else ("satellite-path", tag)
            for moment, az, el in track:
                if el >= 0:
                    points.extend(self._project(az, el))
                else:
                    if len(points) >= 4:
                        c.create_line(points, fill=color, width=width, dash=(2, 4) if blocked else (4, 4), tags=tags)
                    points = []
            if len(points) >= 4:
                c.create_line(points, fill=color, width=width, dash=(2, 4) if blocked else (4, 4), tags=tags)
        def draw_track(track, color, width, tag, cache_key):
            alignment = getattr(self, "alignment", None)
            if alignment is None:
                draw_segment(track, color, width, tag)
                return
            keep.add(cache_key)
            cached = cache.get(cache_key)
            if cached is not None and cached[0] == track:
                preview = cached[1]
            else:
                preview = analyze_pass(track, alignment, getattr(self, "_tracking_speed", None))
                cache[cache_key] = (track, preview)
            for segment in preview.segments:
                draw_segment(segment.points, color if segment.reachable else self.theme["unreachable"],
                             width, tag, blocked=not segment.reachable)
        if self.show_all_paths.get():
            visible_paths = {norad:track for norad,track in self.overview_paths.items() if norad in above_horizon}
            # Bound projection work even for a large imported catalog.
            per_track = max(2, min(120, 20000//max(1, len(visible_paths))))
            highlights = {self._nearest_zenith, self._nearest_distance}
            for norad, track in sorted(visible_paths.items(), key=lambda item: item[0] in highlights):
                if norad == self.selected_satellite and self.satellite_track:
                    continue  # Its more detailed pass is drawn below.
                stride = max(1, (len(track)+per_track-2)//(per_track-1))
                sampled = track[::stride] + (track[-1],) if track else ()
                color, width = self._path_style(norad)
                draw_track(sampled, color, width, "all-satellite-path", norad)
        color, width = self._path_style(self.selected_satellite, selected=True)
        if self.selected_satellite in above_horizon:
            draw_track(self.satellite_track, color, width, "selected-satellite-path", "selected")
        self._path_analysis = {key: cache[key] for key in keep}
        c.tag_raise("satellite-path", "background")

    def _satellite_at(self, x, y):
        candidates = [(math.hypot(x-sx, y-sy), sat, az, el, distance)
                      for sx, sy, sat, az, el, distance in self._satellite_pixels if el >= 0]
        forecast_pixel = getattr(self, "_next_satellite_pixel", None)
        if forecast_pixel is not None and forecast_pixel[4]:
            sx, sy, satellite, forecast, _ = forecast_pixel
            candidates.append((math.hypot(x-sx, y-sy), satellite, forecast.azimuth, forecast.elevation, forecast.distance))
        closest = min(candidates, key=lambda row: row[0], default=None)
        return closest[1:] if closest and closest[0] <= 9 else None

    def _star_at(self, x, y):
        candidates = [(math.hypot(x-sx, y-sy), star, az, el)
                      for sx, sy, star, az, el in self._star_pixels if el >= 0]
        closest = min(candidates, key=lambda row: row[0], default=None)
        return closest[1:] if closest and closest[0] <= 9 else None

    def _reachable(self, marker):
        if not self._coverage_valid:
            return False
        try:
            return is_reachable(marker[0] or 0, marker[1], self.alignment)
        except (TypeError, ValueError):
            return False

    def _draw_markers(self):
        if self._geometry is None:
            return
        c = self.canvas
        c.delete("marker")
        if self.target is not None:
            x, y = self._project(*self.target)
            color = self.theme["target"] if self._reachable(self.target) else self.theme["unreachable"]
            c.create_polygon(x, y-7, x+7, y, x, y+7, x-7, y,
                             fill=self.theme["plot_bg"], outline=color, width=2, tags="marker")
        if self.commanded is not None:
            value = self._display_direction("commanded", "pointer", self.commanded)
            x, y = self._project(*value)
            c.create_oval(x-5, y-5, x+5, y+5, fill=self.theme["commanded"],
                          outline=self.theme["plot_bg"], width=1.5, tags="marker")

    def _direction_at(self, x, y):
        if self._geometry is None or not self._coverage_valid:
            return None
        cx, cy, radius = self._geometry
        dx, dy = x-cx, y-cy
        distance = math.hypot(dx, dy)
        if distance > radius:
            return None
        if distance <= 2:
            # Match the visible zenith dot, including fractional-pixel centres.
            # Otherwise an odd-sized canvas makes its nearest pixel a direction
            # just below zenith that can fall inside a missing pan slice.
            return (0.0, 90.0)
        azimuth = math.degrees(math.atan2(dx, -dy)) % 360 if distance else 0.0
        return (azimuth, max(0.0, min(90.0, 90*(1-distance/radius))))

    def _idle_readout(self):
        aircraft_on = getattr(self,'show_aircraft',None)
        notices = []
        if not self._coverage_valid:
            notices.append("Enter valid alignment to show reachability.")
        if aircraft_on is not None and aircraft_on.get() and getattr(self, '_aircraft_notice', ''):
            notices.append(self._aircraft_notice)
        if self._satellites_visible() and self.show_all_paths.get() and self._path_notice:
            notices.append(self._path_notice)
        self.readout.configure(text=' · '.join(notices))

    def _hover(self, event):
        aircraft = self._aircraft_at(event.x,event.y)
        if aircraft is not None:
            plane,az,el,distance = aircraft
            horizon = ' · below horizon' if el < 0 else ''
            self.readout.configure(text=f'Aircraft {plane.name} · {distance:.1f} km · altitude {plane.altitude_km:.1f} km ({plane.altitude_source}) · El {el:.1f}°{horizon} · display only')
            return
        probe = self._probe_at(event.x, event.y)
        if probe is not None:
            item, az, el, distance = probe
            self.readout.configure(text=f'{item.name} · {distance_text(distance)} · light time {light_time_text(distance)} · Az {az:.1f}° · El {el:.1f}°')
            return
        predicted = getattr(self, "_next_satellite_pixel", None)
        if predicted is not None and math.hypot(event.x-predicted[0], event.y-predicted[1]) <= 10:
            _, _, satellite, forecast, future = predicted
            position = "predicted handoff position" if future else "marked at its current position"
            self.readout.configure(text=f"Predicted next: {satellite.name} · ~{forecast.at:%H:%M:%S} UTC · {position}")
            return
        satellite = self._satellite_at(event.x, event.y)
        if satellite:
            item, az, el, distance = satellite
            reach = "reachable" if self._reachable((az, el)) else "servo limit"
            self.readout.configure(text=f"{item.name} · NORAD {item.norad} · {distance:,.0f} km · Az {az:.1f}° · El {el:.1f}° · {reach}")
            return
        star = self._star_at(event.x, event.y)
        if star:
            item, az, el = star
            reach = "reachable" if self._reachable((az, el)) else "servo limit"
            self.readout.configure(text=f"{item.name} · {item.constellation} · Az {az:.1f}° · El {el:.1f}° · {reach}")
            return
        direction = self._direction_at(event.x, event.y)
        if direction is None:
            self._idle_readout()
            return
        azimuth, elevation = direction
        reach = "reachable" if self._reachable(direction) else "outside servo reach"
        self.readout.configure(text=f"Az {azimuth:.1f}° · El {elevation:.1f}° · {reach}")

    def _pick(self, event):
        aircraft = self._aircraft_at(event.x,event.y)
        if aircraft is not None:
            if self.on_aircraft is not None:self.on_aircraft(aircraft[0].icao)
            return  # An aircraft click must never fall through to sky aiming.
        probe = self._probe_at(event.x, event.y)
        if probe is not None and self.on_probe is not None:
            self.on_probe(probe[0].horizons_id)
            return
        satellite = self._satellite_at(event.x, event.y)
        if satellite and self.on_satellite:
            self.on_satellite(satellite[0].norad)
            return
        star = self._star_at(event.x, event.y)
        if star and self.on_star:
            self.on_star(star[0].hip)
            return
        direction = self._direction_at(event.x, event.y)
        if direction is not None:
            self.on_pick(*direction)
