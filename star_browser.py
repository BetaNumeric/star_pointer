"""Observer controls and a small searchable bright-star browser for Tk."""
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from astronomy import (CONSTELLATIONS, UTC, load_stars, observer_coordinates, parse_utc,
                       sky_positions, star_direction)
from sky_geometry import is_reachable
from device_location import LocationRequest
from ui_activity import foreground_work, wheel_direction

SETTINGS = Path(__file__).with_name(".observer.json")
SITES = {"Bremen": (53.073635, 8.806422), "Berlin": (52.52, 13.405), "London": (51.5074, -.1278),
         "New York": (40.7128, -74.006), "Sydney": (-33.8688, 151.2093)}
DEFAULT_SITE = "Bremen"


class StarBrowser(ttk.Frame):
    def __init__(self, parent, plot, on_select, on_refresh, settings_path=SETTINGS,
                 calculate_positions=lambda: True):
        super().__init__(parent, style="Card.TFrame", padding=(12, 8))
        self.plot, self.on_select, self.on_refresh = plot, on_select, on_refresh
        self.calculate_positions = calculate_positions
        self.settings_path = Path(settings_path)
        self.stars = {star.hip: star for star in load_stars()}
        self.positions = ()
        self.selected = None
        self.alignment = None
        self._key = None
        self._position_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="star-positions")
        self._position_future = None
        self._position_request = None
        self._position_context = None
        self._save_job = None
        self._table_values = {}
        self._updating = False
        self.location_request = LocationRequest()
        self._location_notice = ""
        self._location_revision = 0
        self._location_revision_at_request = None
        self.latitude = tk.StringVar(value=str(SITES[DEFAULT_SITE][0]))
        self.longitude = tk.StringVar(value=str(SITES[DEFAULT_SITE][1]))
        self.site = tk.StringVar(value=DEFAULT_SITE)
        self.live = tk.BooleanVar(value=True)
        self.time_text = tk.StringVar(value=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"))
        self.status = tk.StringVar()
        self.search = tk.StringVar()
        self.constellation = tk.StringVar(value="All constellations")
        self.above_horizon = tk.BooleanVar(value=True)
        self._load_settings()

        self.columnconfigure(6, weight=1)
        preset = ttk.Combobox(self, textvariable=self.site, values=tuple(SITES),
                              state="readonly", width=12)
        preset.grid(row=0, column=0, padx=(0, 8))
        preset.bind("<<ComboboxSelected>>", self._choose_site)
        ttk.Label(self, text="Lat °N", style="Card.TLabel").grid(row=0, column=1)
        ttk.Entry(self, textvariable=self.latitude, width=9).grid(row=0, column=2, padx=(4, 10))
        ttk.Label(self, text="Lon °E", style="Card.TLabel").grid(row=0, column=3)
        ttk.Entry(self, textvariable=self.longitude, width=9).grid(row=0, column=4, padx=(4, 14))
        self.location_button = ttk.Button(self, text="Use current location", command=self.use_current_location)
        self.location_button.grid(row=0, column=5, padx=(0, 12))
        time_row = ttk.Frame(self, style="Card.TFrame")
        time_row.grid(row=0, column=6, sticky="e")
        ttk.Label(time_row, text="UTC", style="Card.TLabel").pack(side="left", padx=(0, 5))
        self.time_entry = ttk.Entry(time_row, textvariable=self.time_text, width=21)
        self.time_entry.pack(side="left")
        ttk.Checkbutton(time_row, text="Live", variable=self.live, style="Card.TCheckbutton").pack(side="left", padx=(7, 0))
        ttk.Label(self, textvariable=self.status, style="CardMuted.TLabel", wraplength=940).grid(
            row=1, column=0, columnspan=7, sticky="w", pady=(5, 0))
        for variable in (self.latitude, self.longitude):
            variable.trace_add("write", self._coordinates_changed)
        for variable in (self.time_text, self.live):
            variable.trace_add("write", self._changed)
        self._timer = self.after(1000, self._tick)
        self.bind("<Destroy>", self._destroyed, add=True)

    def build_list(self, parent):
        panel = ttk.Frame(parent, style="Card.TFrame", padding=(12, 8))
        panel.pack(fill="both", expand=True, pady=(8, 0))
        filters = ttk.Frame(panel, style="Card.TFrame")
        filters.pack(fill="x", pady=(0, 6))
        ttk.Label(filters, text="Stars", style="Axis.TLabel").pack(side="left")
        ttk.Entry(filters, textvariable=self.search, width=12).pack(side="right", fill="x", expand=True, padx=(5, 0))
        ttk.Label(filters, text="Search", style="CardMuted.TLabel").pack(side="right", padx=(8, 0))
        self._constellation_choices = {f"{CONSTELLATIONS[con]} ({con})": con
                                       for con in {s.constellation for s in self.stars.values()}}
        choices = ("All constellations",) + tuple(sorted(self._constellation_choices))
        constellation = ttk.Combobox(panel, textvariable=self.constellation, values=choices,
                                     state="readonly", width=18)
        constellation.pack(fill="x")
        ttk.Checkbutton(panel, text="Above horizon", variable=self.above_horizon,
                        style="Card.TCheckbutton").pack(anchor="w", pady=3)
        rows = ttk.Frame(panel, style="Card.TFrame")
        rows.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(rows, columns=("name", "alt", "reach"), show="headings", height=4,
                                 selectmode="browse")
        for key, title, width in (("name", "Star · constellation", 155), ("alt", "El °", 45), ("reach", "Reach", 55)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=35, stretch=key == "name")
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(rows, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<<TreeviewSelect>>", self._row_selected)
        self.tree.bind("<MouseWheel>", self._list_wheel)
        self.tree.bind("<Button-4>", self._list_wheel)
        self.tree.bind("<Button-5>", self._list_wheel)
        for variable in (self.search, self.constellation, self.above_horizon):
            variable.trace_add("write", lambda *_: self._populate())
        self._refresh(force=True)

    def observer(self):
        lat, lon = observer_coordinates(self.latitude.get(), self.longitude.get())
        moment = datetime.now(UTC) if self.live.get() else parse_utc(self.time_text.get())
        return lat, lon, moment

    def direction(self, hip):
        return star_direction(self.stars[hip], *self.observer())

    def select(self, hip):
        self.selected = hip
        self.plot.select_star(hip)
        if hasattr(self, "tree"):
            self._populate()

    def set_alignment(self, alignment):
        if alignment != self.alignment:
            self.alignment = alignment
            self._populate()

    def _changed(self, *_):
        if self._updating:
            return
        self._refresh(force=True)
        if self._save_job is not None:
            self.after_cancel(self._save_job)
        self._save_job = self.after(700, self._save_settings)

    def _coordinates_changed(self, *_):
        if not self._updating:
            self._location_revision += 1
            self._location_notice = ""
            self.site.set("Coordinates")
            self._changed()

    def _choose_site(self, event=None):
        site = self.site.get()
        self._updating = True
        self.latitude.set(str(SITES[site][0]))
        self.longitude.set(str(SITES[site][1]))
        self._updating = False
        self._coordinates_changed()
        self.site.set(site)

    def use_current_location(self):
        if self.location_request.request():
            self._location_revision_at_request = self._location_revision
            self._location_notice = "Finding device location…"
            self.location_button.configure(text="Finding location…", state="disabled")
            self._refresh()

    def _poll_location(self):
        result = self.location_request.poll()
        if result is None:
            return
        self.location_button.configure(text="Use current location", state="normal")
        if self._location_revision != self._location_revision_at_request:
            self._location_notice = "Kept the coordinates you selected while location was loading."
        elif result.error:
            self._location_notice = result.error
        else:
            self._updating = True
            self.latitude.set(f"{result.fix.latitude:.6f}")
            self.longitude.set(f"{result.fix.longitude:.6f}")
            self._updating = False
            self._coordinates_changed()
            self.site.set("Device location")
            accuracy = result.fix.accuracy
            self._location_notice = (f"Device location · accuracy about {accuracy:,.0f} m"
                                     if accuracy is not None else "Using device location")

    def _tick(self):
        self._poll_location()
        self._refresh()
        self._timer = self.after(1000, self._tick)

    @foreground_work
    def _refresh(self, force=False):
        self.time_entry.configure(state="disabled" if self.live.get() else "normal")
        if self.live.get():
            self._updating = True
            self.time_text.set(datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"))
            self._updating = False
        try:
            lat, lon, moment = self.observer()
            if not self.calculate_positions():
                self.status.set('')
                self.on_refresh()
                return
            live = self.live.get()
            context = (lat, lon, live, None if live else moment)
            self.plot.set_observer_context(context)
            if context != self._position_context:
                self._position_context = context
                self._key = None
                self.positions = ()
                self.plot.set_stars(())
                self._populate()
            key = (lat, lon, moment.replace(microsecond=0))
            future = self._position_future
            if future is not None and future.done():
                self._position_future = None
                requested_context, requested_key, sampled_at = self._position_request
                if requested_context == context:
                    positions = future.result()
                    self.positions, self._key = positions, requested_key
                    self.plot.set_stars(positions, sample_time=sampled_at)
                    self._populate()
            if self._position_future is None and (force or key != self._key):
                self._position_request = (context, key, moment)
                self._position_future = self._position_executor.submit(
                    sky_positions, lat, lon, moment, foreground_busy=getattr(self, 'foreground_busy', None))
            count = sum(el >= 0 for _, az, el in self.positions)
            self.status.set(f"{count} stars above horizon" if self.positions else "Updating stars…")
        except ValueError as exc:
            self.plot.set_observer_context(None)
            self._key = None
            self.positions = ()
            self.plot.set_stars(())
            self._populate()
            self.status.set(str(exc))
        if self._location_notice:
            self.status.set(self.status.get() + " · " + self._location_notice)
        self.on_refresh()

    @foreground_work
    def _populate(self):
        if not hasattr(self, "tree"):
            return
        query = self.search.get().casefold().strip()
        con = self._constellation_choices.get(self.constellation.get())
        above_horizon = self.above_horizon.get()
        rows = []
        for star, az, el in self.positions:
            if above_horizon and el < 0:
                continue
            if con is not None and con != star.constellation:
                continue
            if query and query not in f"{star.name} {CONSTELLATIONS[star.constellation]} {star.constellation} {star.hip}".casefold():
                continue
            reach = el >= 0 and self.alignment is not None and is_reachable(az, el, self.alignment)
            rows.append((str(star.hip), (f"{star.name} · {star.constellation}", f"{el:.1f}",
                                        "Yes" if reach else "Below" if el < 0 else "Limit")))
        # Update existing rows in place so a live clock does not reset scrolling.
        new_order = tuple(key for key, values in rows)
        wanted = set(new_order)
        old_order = self.tree.get_children()
        existing = set(old_order)
        for key in old_order:
            if key not in wanted:
                self.tree.delete(key)
        for key, values in rows:
            if key in existing:
                if self._table_values.get(key) != values:
                    self.tree.item(key, values=values)
            else:
                self.tree.insert("", "end", iid=key, values=values)
        if old_order != new_order:
            self.tree.set_children("", *new_order)
        self._table_values = dict(rows)
        selected = str(self.selected)
        if selected in wanted and self.tree.selection() != (selected,):
            self.tree.selection_set(selected)
        elif selected not in wanted and self.tree.selection():
            self.tree.selection_remove(self.tree.selection())

    def _row_selected(self, event):
        rows = self.tree.selection()
        if rows and int(rows[0]) != self.selected:
            self.on_select(int(rows[0]))

    def _list_wheel(self, event):
        self.tree.yview_scroll(wheel_direction(event), "units")
        return "break"

    def _load_settings(self):
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            lat, lon = observer_coordinates(data["latitude"], data["longitude"])
            self.latitude.set(str(lat))
            self.longitude.set(str(lon))
            self.site.set(next((name for name, coordinates in SITES.items()
                                if coordinates == (lat, lon)), "Coordinates"))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _save_settings(self):
        self._save_job = None
        try:
            lat, lon = observer_coordinates(self.latitude.get(), self.longitude.get())
            self.settings_path.write_text(json.dumps({"latitude": lat, "longitude": lon}) + "\n", encoding="utf-8")
        except (OSError, ValueError):
            pass

    def _destroyed(self, event):
        if event.widget is self:
            self._position_executor.shutdown(wait=False, cancel_futures=True)
            self.after_cancel(self._timer)
            if self._save_job is not None:
                self.after_cancel(self._save_job)
