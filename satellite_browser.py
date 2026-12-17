"""Live satellite list and pass preview; all downloads/pass searches run off Tk."""
from queue import Empty, SimpleQueue
from concurrent.futures import CancelledError
from threading import Event, Thread
from datetime import timedelta
import tkinter as tk
import math
from tkinter import filedialog, ttk

from satellites import CATALOG_GROUPS, ORBIT_AGE_NOTICE, SatelliteCatalog, all_pass_tracks, nearest_satellites, next_pass
from satellite_positions import PositionWorker
from sky_geometry import is_reachable
from pass_preview import analyze_pass
from ui_activity import foreground_work, wheel_direction
from satellite_tracking import GAP_WAIT_SECONDS


FOLLOW_MODES = {"Selected satellite": "selected", "Nearest zenith": "nearest_zenith",
                "Nearest distance": "nearest_distance"}


class SatelliteBrowser(ttk.Frame):
    def __init__(self, parent, plot, observer, on_select, on_refresh, catalog=None, live=lambda: True,
                 on_track=None, on_context_change=None, auto_refresh=None,
                 automatic_allowed=lambda: True, following=lambda: False, compact=False):
        super().__init__(parent, style="Card.TFrame", padding=(12, 8))
        self.plot, self.observer = plot, observer
        self.on_select, self.on_refresh = on_select, on_refresh
        self.live = live
        self.auto_refresh = auto_refresh
        self.automatic_allowed, self.following = automatic_allowed, following
        self.list_expanded = not compact
        self._automatic_pending = False
        self.on_context_change = on_context_change or (lambda: None)
        self.follow_mode = tk.StringVar(value="Selected satellite")
        self.gap_wait = tk.StringVar(value=f"{GAP_WAIT_SECONDS:g}")
        self.follow_status = tk.StringVar(value="Live time + enabled servos → Start following.")
        self.forecast_summary = tk.StringVar()
        self._tracking_speed = None
        self._preview_key = self._preview = None
        self.catalog = catalog if catalog is not None else SatelliteCatalog()
        self.selected, self.alignment = None, None
        self.positions = ()
        self.catalog_choice = tk.StringVar(value=CATALOG_GROUPS[self.catalog.group])
        self._page = 0
        self._page_size = 200
        self._filtered_count = 0
        self._reveal_selected = False
        self.page_status = tk.StringVar()
        self._position_worker = PositionWorker()
        self._position_context = None
        self._position_time = None
        self._older_orbits = 0
        self._position_error = ""
        self._positions_dirty = False
        self.search = tk.StringVar()
        self.above_horizon = tk.BooleanVar(value=False)
        self.zenith_summary = tk.StringVar()
        self.distance_summary = tk.StringVar()
        self.comparison_scope = tk.StringVar()
        self._nearest_zenith = self._nearest_distance = None
        self._sort_mode = "default"
        self.status = tk.StringVar()
        self.details = tk.StringVar(value="Select a satellite for its range and next pass.")
        self._key = None
        self._pass_key = None
        self._pass_pending = False
        self._pass_results = SimpleQueue()
        self._pass = None
        self._pass_error = ""
        self._revision = 0
        self._overview_context = None
        self._overview_done = None
        self._overview_pending = False
        self._overview_cancel = Event()
        self._overview_results = SimpleQueue()
        self.plot.on_paths_change = self._update_overview

        sources = ttk.Frame(self, style="Card.TFrame")
        sources.pack(fill="x", pady=(0, 6))
        ttk.Label(sources, text="Catalog", style="CardMuted.TLabel").pack(side="left", padx=(0, 6))
        self.catalog_box = ttk.Combobox(sources, textvariable=self.catalog_choice,
                                        values=tuple(CATALOG_GROUPS.values()), state="readonly", width=22)
        self.catalog_box.pack(side="left", fill="x", expand=True)
        self.catalog_box.bind("<<ComboboxSelected>>", self._catalog_changed)
        tools = ttk.Frame(self, style="Card.TFrame")
        tools.pack(fill="x")
        ttk.Label(tools, text="Search", style="CardMuted.TLabel").pack(side="left")
        ttk.Entry(tools, textvariable=self.search, width=9).pack(side="left", fill="x", expand=True, padx=5)
        self.update_button = ttk.Button(tools, text="Update", command=self.update_catalog)
        self.update_button.pack(side="left")
        self.import_button = ttk.Button(tools, text="Import…", command=self.import_catalog)
        self.import_button.pack(side="left", padx=(4, 0))
        filters = ttk.Frame(self, style="Card.TFrame")
        filters.pack(fill="x", pady=3)
        ttk.Checkbutton(filters, text="Above horizon", variable=self.above_horizon,
                        style="Card.TCheckbutton").pack(side='left')
        if self.auto_refresh is not None:
            ttk.Checkbutton(filters, text='Auto refresh', variable=self.auto_refresh,
                            style='Card.TCheckbutton').pack(side='right')
        following = ttk.Frame(self, style="Card.TFrame")
        following.pack(fill="x", pady=(2, 5))
        ttk.Label(following, text="Continuous following", style="CardMuted.TLabel").pack(anchor="w")
        follow_row = ttk.Frame(following, style="Card.TFrame")
        follow_row.pack(fill="x", pady=3)
        self.follow_box = ttk.Combobox(follow_row, textvariable=self.follow_mode,
                                       values=tuple(FOLLOW_MODES), state="readonly", width=18)
        self.follow_box.pack(side="left", fill="x", expand=True, padx=(0, 5))
        self.follow_box.bind("<<ComboboxSelected>>", lambda event: self.on_context_change())
        self.follow_button = ttk.Button(follow_row, text="Start", width=6, command=on_track)
        self.follow_button.pack(side="right")
        gap_row = ttk.Frame(following, style="Card.TFrame")
        gap_row.pack(fill="x", pady=(2, 0))
        ttk.Label(gap_row, text="Bridge gaps up to", style="CardMuted.TLabel").pack(side="left")
        ttk.Spinbox(gap_row, from_=0, to=60, increment=1, textvariable=self.gap_wait, width=4).pack(side="left", padx=5)
        ttk.Label(gap_row, text="s · 0 = off", style="CardMuted.TLabel").pack(side="left")
        self.gap_wait.trace_add("write", lambda *_:self.on_context_change())
        self.follow_status_label = ttk.Label(self, textvariable=self.follow_status, style="CardMuted.TLabel", wraplength=360)
        self.follow_status_label.pack(anchor="w", pady=(0, 5))
        self.forecast_label = ttk.Label(self, textvariable=self.forecast_summary, style="CardMuted.TLabel", wraplength=360)
        nearest = ttk.Frame(self, style="Card.TFrame")
        nearest.pack(fill="x", pady=(0, 5))
        nearest.columnconfigure(1, weight=1)
        self.zenith_button = ttk.Button(nearest, text="Nearest zenith", style="Disclosure.TButton",
                                        command=lambda: self._select_nearest("zenith"))
        self.distance_button = ttk.Button(nearest, text="Nearest distance", style="Disclosure.TButton",
                                          command=lambda: self._select_nearest("distance"))
        self._summary_labels = []
        for row, (button, variable) in enumerate(((self.zenith_button, self.zenith_summary),
                                                  (self.distance_button, self.distance_summary))):
            button.grid(row=row, column=0, sticky="nw", padx=(0, 6), pady=2)
            label = ttk.Label(nearest, textvariable=variable, style="CardMuted.TLabel", wraplength=230)
            label.grid(row=row, column=1, sticky="w", pady=2)
            self._summary_labels.append(label)
        self.scope_label = ttk.Label(nearest, textvariable=self.comparison_scope, style="CardMuted.TLabel", wraplength=360)
        self.scope_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(3, 0))
        nearest.bind("<Configure>", self._wrap_summaries)
        self.list_toggle = ttk.Button(self, text="▸ Satellite list", style="Disclosure.TButton", command=self.toggle_list)
        if compact:
            self.list_toggle.pack(anchor="w", pady=(0, 4))
        self.list_panel = ttk.Frame(self, style="Card.TFrame")
        if self.list_expanded:
            self.list_panel.pack(fill="both", expand=True)
        rows = ttk.Frame(self.list_panel, style="Card.TFrame")
        rows.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(rows, columns=("name", "el", "distance", "reach"), show="headings", height=4,
                                 selectmode="browse")
        for key, title, width in (("name", "Satellite", 135), ("el", "El °", 40),
                                  ("distance", "Distance km", 85), ("reach", "Reach", 55)):
            self.tree.heading(key, text=title, command=lambda column=key: self._sort_by(column))
            self.tree.column(key, width=width, minwidth=35, stretch=key == "name")
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(rows, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<<TreeviewSelect>>", self._row_selected)
        self.tree.bind("<MouseWheel>", self._wheel)
        self.tree.bind("<Button-4>", self._wheel)
        self.tree.bind("<Button-5>", self._wheel)
        pages = ttk.Frame(self.list_panel, style="Card.TFrame")
        pages.pack(fill="x", pady=(4, 0))
        self.previous_button = ttk.Button(pages, text="‹", width=2, command=lambda: self._change_page(-1))
        self.previous_button.pack(side="left")
        self.next_button = ttk.Button(pages, text="›", width=2, command=lambda: self._change_page(1))
        self.next_button.pack(side="right")
        ttk.Label(pages, textvariable=self.page_status, style="CardMuted.TLabel").pack(side="left", padx=6)
        self.details_label = ttk.Label(self, textvariable=self.details, style="CardMuted.TLabel", wraplength=360)
        self.details_label.pack(anchor="w", pady=(5, 0))
        ttk.Label(self, textvariable=self.status, style="CardMuted.TLabel", wraplength=360).pack(anchor="w", pady=(4, 0))
        for variable in (self.search, self.above_horizon):
            variable.trace_add("write", self._filter_changed)
        self.bind("<Configure>", lambda event: self._wrap(event.width))
        self.bind("<Destroy>", self._destroyed, add=True)
        self._timer = self.after(250, self._tick)
        self.refresh_positions()

    def _wrap(self, width):
        for widget in self.winfo_children():
            if isinstance(widget, ttk.Label):
                widget.configure(wraplength=max(180, width-24))

    def _wrap_summaries(self, event):
        width = event.width
        button_width = max(self.zenith_button.winfo_reqwidth(), self.distance_button.winfo_reqwidth())
        for label in self._summary_labels:
            label.configure(wraplength=max(90, width-button_width-6))
        self.scope_label.configure(wraplength=max(180, width))

    def toggle_list(self):
        self.list_expanded = not self.list_expanded
        if self.list_expanded:
            self.list_panel.pack(fill="both", expand=True, before=self.details_label)
            self._populate()
        else:
            self.list_panel.pack_forget()
        self.list_toggle.configure(text="▾ Satellite list" if self.list_expanded else "▸ Satellite list")

    def _sort_by(self, mode):
        self._sort_mode = mode
        self._page = 0
        self._populate()

    def _filter_changed(self, *_):
        self._page = 0
        if not self.list_expanded and self.search.get().strip():
            self.toggle_list()
        else:
            self._populate()

    def _change_page(self, delta):
        last = max(0, (self._filtered_count-1)//self._page_size)
        self._page = max(0, min(last, self._page+delta))
        self._populate()
        self.tree.yview_moveto(0)

    def _catalog_changed(self, event=None):
        label = self.catalog_choice.get()
        group = next(key for key, value in CATALOG_GROUPS.items() if value == label)
        self.catalog.select_group(group)
        self._invalidate_catalog()
        self.refresh_positions()
        self.on_refresh()

    def _invalidate_catalog(self):
        if hasattr(self, "on_context_change"):
            self.on_context_change()
        self._revision += 1
        self._page = 0
        self._position_worker.cancel()
        self._position_context = self._key = None
        self.positions = ()
        self._position_time = None
        self._position_error = ""
        self._pass_key = None
        self._pass, self._pass_error = None, ""
        self._populate()
        self._update_map()

    def _update_nearest(self):
        above_horizon = self.above_horizon.get()
        self._nearest_zenith, self._nearest_distance = nearest_satellites(self.positions, above_horizon)
        self.plot.set_path_highlights(
            zenith=self._nearest_zenith[0].norad if self._nearest_zenith else None,
            distance=self._nearest_distance[0].norad if self._nearest_distance else None)
        empty = "None above the horizon" if above_horizon else "No current positions"
        for row, variable, button, kind in ((self._nearest_zenith, self.zenith_summary, self.zenith_button, "zenith"),
                                             (self._nearest_distance, self.distance_summary, self.distance_button, "distance")):
            if row is None:
                variable.set(empty)
                button.configure(state="disabled")
            else:
                satellite, az, el, distance = row
                value = f"{90-el:.1f}° from zenith" if kind == "zenith" else f"{distance:,.0f} km (straight line)"
                below = " · below horizon" if el < 0 else ""
                variable.set(f"{satellite.name} · {value}{below}")
                button.configure(state="normal")
        count = sum(row[2] >= 0 for row in self.positions) if above_horizon else len(self.positions)
        scope = "above horizon" if above_horizon else "all directions"
        self.comparison_scope.set(f"Comparing {count} positioned objects in the loaded catalog · {scope}")

    def _select_nearest(self, kind):
        # Calculate from the newest displayed positions, rather than a saved
        # selection. Choosing a summary only previews; Aim remains explicit.
        self._update_nearest()
        row = self._nearest_zenith if kind == "zenith" else self._nearest_distance
        if row is not None:
            self.search.set("")
            self.on_select(row[0].norad)
            if self.tree.exists(str(row[0].norad)):
                self.tree.see(str(row[0].norad))

    def update_catalog(self):
        self.catalog.request()
        self._update_status()

    def import_catalog(self):
        path = filedialog.askopenfilename(parent=self, title="Import satellite orbit data",
                                          filetypes=(("Orbit data", "*.csv *.json *.tle *.txt"), ("All files", "*.*")))
        if path:
            self.catalog.request(import_path=path)
            self._update_status()

    def direction(self, norad):
        satellite = self.catalog.satellites.get(norad)
        if satellite is None:
            raise ValueError("Selected satellite is missing. Update or import its orbit data.")
        return satellite.position(*self.observer())[:2]

    def select(self, norad, reveal=True):
        changed = norad != self.selected
        if changed or norad is not None:
            self.selected = norad
            self._reveal_selected = reveal and norad is not None
            if changed:
                self._pass_key = None
                self._pass, self._pass_error = None, ""
            self._populate()
            self._update_map()
            self._update_details()

    def set_alignment(self, alignment):
        if alignment != self.alignment:
            self.alignment = alignment
            self._populate()
            self._update_details()

    def set_tracking_speed(self, speed):
        if speed != self._tracking_speed:
            self._tracking_speed = speed
            self._update_details()

    def tracking_mode(self):
        return FOLLOW_MODES[self.follow_mode.get()]

    def gap_seconds(self):
        try:
            seconds = float(self.gap_wait.get())
            if not math.isfinite(seconds) or not 0 <= seconds <= 60:
                raise ValueError()
            return seconds
        except ValueError as exc:
            raise ValueError("Gap window must be between 0 and 60 seconds.") from exc

    def show_tracking(self, tracker, can_start, *, other_source=False):
        active = tracker.active and not other_source
        self.follow_button.configure(text="Stop" if active else "Start",
                                     state="normal" if active or can_start else "disabled")
        self.follow_status.set('Following a deep-space probe.' if other_source and tracker.active else tracker.status)

    def show_forecast(self, message):
        if message != self.forecast_summary.get():
            self.forecast_summary.set(message)
        if message and not self.forecast_label.winfo_manager():
            self.forecast_label.pack(anchor="w", pady=(0, 5), after=self.follow_status_label)
        elif not message and self.forecast_label.winfo_manager():
            self.forecast_label.pack_forget()

    @foreground_work
    def refresh_positions(self):
        changed = getattr(self, "_positions_dirty", False)
        try:
            latitude, longitude, moment = self.observer()
            key = (latitude, longitude, moment.replace(microsecond=0), self._revision)
            context = (latitude, longitude, self._revision, self.live(), None if self.live() else moment)
            if context != self._position_context:
                self._position_worker.cancel()
                self._position_context = context
                self._key = None
                self._position_error = ""
                self.positions = ()
                self._position_time = None
                changed = True
            if len(self.catalog.satellites) > 1000:
                if self.poll_positions():
                    changed = True
                if key != self._key and not self._position_worker.pending:
                    self._position_worker.request((context, key), self.catalog.satellites.values(),
                                                   latitude, longitude, moment)
            elif key != self._key:
                positions = []
                for satellite in self.catalog.satellites.values():
                    try:
                        positions.append((satellite, *satellite.position(latitude, longitude, moment)))
                    except ValueError:
                        pass
                self.positions = tuple(positions)
                self._key = key
                self._position_time = moment
                changed = True
            if changed:
                self._older_orbits = (sum(abs(self._position_time - sat.epoch) > ORBIT_AGE_NOTICE
                                          for sat in self.catalog.satellites.values())
                                      if self._position_time is not None else 0)
                self._populate()
                self._update_map()
                self._update_details()
                self._positions_dirty = False
        except ValueError:
            self._position_worker.cancel()
            self._position_context = None
            self.positions = ()
            self._position_time = None
            self._key = None
            self._populate()
            self._update_map()
            self.details.set("Enter valid observer coordinates and time.")
            changed = True
        self._update_status()
        self._update_overview()
        return changed

    def poll_positions(self):
        """Consume a completed snapshot without waiting for a list/map redraw."""
        result = self._position_worker.poll()
        if result is None or result.key[0] != self._position_context:
            return False
        if result.positions is not None:
            self.positions = result.positions
            self._key = result.key[1]
            self._position_time = result.at or self._key[2]
            self._position_error = ""
            self._positions_dirty = True
            return True
        if result.error:
            self._position_error = result.error
        return False

    @staticmethod
    def _overview_worker(results, key, satellites, start, cancel):
        def publish(tracks, processed=0, total=0, *, done=False, error=""):
            # Keep only the newest partial snapshot; a large catalog must not
            # build a backlog of thousands of obsolete UI updates.
            try:
                while True:
                    results.get_nowait()
            except Empty:
                pass
            results.put((key, tracks, error, done, processed, total))
        try:
            step = 60 if len(satellites) > 1000 else 10
            tracks = all_pass_tracks(satellites, key[0], key[1], start, cancel=cancel,
                                     step_seconds=step, progress=publish)
            publish(tracks, len(satellites), len(satellites), done=True)
        except CancelledError:
            publish(None, done=True)
        except Exception as exc:
            publish(None, done=True, error=str(exc))

    def _update_overview(self):
        desired, moment, idle_notice = None, None, ""
        if self.plot.show_all_paths.get() and self.plot.show_satellites.get():
            try:
                lat, lon, moment = self.observer()
                live = self.live()
                bucket = moment.replace(minute=moment.minute//5*5, second=0, microsecond=0) if live else moment
                if self.catalog.satellites:
                    previous = self._overview_context[0] if self._overview_context else None
                    if live and previous is not None and (previous[0], previous[1], previous[3], previous[4]) == (lat, lon, self._revision, live):
                        until = getattr(self, "_overview_next_refresh", None)
                        if self._overview_pending or (until is not None and moment < until):
                            bucket = previous[2]
                    desired = (lat, lon, bucket, self._revision, live)
                else:
                    idle_notice = "Update or import orbit data to show satellite paths."
            except ValueError:
                idle_notice = "Enter a valid location and time to show satellite paths."
        context = (desired, idle_notice)
        if context != self._overview_context:
            self._overview_context = context
            self._overview_cancel.set()
            self._overview_done = None
            self._overview_next_refresh = None
            self.plot.set_overview_paths({}, "Calculating all next-pass paths (24 h)…" if desired else idle_notice)
        try:
            result = self._overview_results.get_nowait()
            key, tracks, error = result[:3]
            done, processed, total = result[3:] if len(result) > 3 else (True, 0, 0)
            if done:
                self._overview_pending = False
            if key == desired:
                if tracks is not None:
                    if done:
                        self._overview_done = key
                        self._overview_next_refresh = moment+timedelta(minutes=5) if moment is not None else None
                    notice = (f"Satellite paths: {len(tracks)} passes cached · showing above horizon only" if done else
                              f"Satellite paths: {processed:,}/{total:,} checked · showing above horizon only")
                    if len(self.catalog.satellites) > 1000:
                        notice += " · overview sampled every 60 s"
                    self.plot.set_overview_paths(tracks, notice)
                elif error:
                    self._overview_done = key
                    self.plot.set_overview_paths({}, "Satellite paths unavailable: " + error)
        except Empty:
            pass
        if desired is not None and self._overview_done != desired and not self._overview_pending:
            self._overview_pending = True
            self._overview_cancel = Event()
            # The worker owns only a catalog snapshot, cancellation event and
            # result queue. No Tk objects are touched from the worker thread.
            Thread(target=self._overview_worker,
                   args=(self._overview_results, desired, tuple(self.catalog.satellites.values()),
                         moment, self._overview_cancel), daemon=True).start()

    @foreground_work
    def _populate(self):
        self._update_nearest()
        if not getattr(self, 'list_expanded', True):
            return
        query = self.search.get().casefold().strip()
        above_horizon = self.above_horizon.get()
        alignment = self.alignment
        positions = {sat.norad: (az, el, distance) for sat, az, el, distance in self.positions}

        def reachability(position):
            if position is None:
                return "Old/error"
            az, el, _ = position
            if el < 0:
                return "Below"
            return "Yes" if alignment is not None and is_reachable(az, el, alignment) else "Limit"

        rows = []
        for satellite in self.catalog.satellites.values():
            if query and query not in f"{satellite.name} {satellite.norad}".casefold():
                continue
            position = positions.get(satellite.norad)
            if above_horizon and (position is None or position[1] < 0):
                continue
            rows.append((satellite, position))
        reach_by_id = None
        if self._sort_mode == "distance":
            rows.sort(key=lambda row: (row[1] is None, row[1][2] if row[1] else float("inf"), row[0].norad))
        elif self._sort_mode == "el":
            rows.sort(key=lambda row: (row[1] is None, -(row[1][1] if row[1] else -90), row[0].norad))
        elif self._sort_mode == "name":
            rows.sort(key=lambda row: (row[0].name.casefold(), row[0].norad))
        elif self._sort_mode == "reach":
            reach_by_id = {sat.norad: reachability(position) for sat, position in rows}

            def reach_order(row):
                reach = reach_by_id[row[0].norad]
                return reach != "Yes", reach, row[0].name

            rows.sort(key=reach_order)
        else:
            rows.sort(key=lambda row: (row[0].norad != 25544, row[1] is None, -(row[1][1] if row[1] else -90), row[0].name))
        self._filtered_count = len(rows)
        if self._reveal_selected:
            index = next((index for index, row in enumerate(rows) if row[0].norad == self.selected), None)
            if index is not None:
                self._page = index//self._page_size
            self._reveal_selected = False
        last_page = max(0, (len(rows)-1)//self._page_size)
        self._page = min(self._page, last_page)
        start = self._page*self._page_size
        page = rows[start:start+self._page_size]
        self.page_status.set(f"{start+1}–{start+len(page)} of {len(rows):,}" if page else "No matching satellites")
        self.previous_button.configure(state="normal" if self._page else "disabled")
        self.next_button.configure(state="normal" if self._page < last_page else "disabled")
        new_order = tuple(str(sat.norad) for sat, _ in page)
        wanted = set(new_order)
        old_order = self.tree.get_children()
        existing = set(old_order)
        for key in old_order:
            if key not in wanted:
                self.tree.delete(key)
        for key, (satellite, position) in zip(new_order, page):
            reach = reachability(position) if reach_by_id is None else reach_by_id[satellite.norad]
            values = (satellite.name, f"{position[1]:.1f}" if position else "—",
                      f"{position[2]:,.0f}" if position else "—", reach)
            if key in existing:
                self.tree.item(key, values=values)
            else:
                self.tree.insert("", "end", iid=key, values=values)
        if old_order != new_order:
            self.tree.set_children("", *new_order)
        if str(self.selected) in wanted:
            if self.tree.selection() != (str(self.selected),):
                self.tree.selection_set(str(self.selected))
        elif self.tree.selection():
            self.tree.selection_remove(self.tree.selection())

    def _update_map(self):
        track = self._pass.track if self._pass is not None else ()
        if len(track) > 360:
            # A continuously above-horizon object can fill the 24 h search
            # window. Keep drawing work bounded on the heartbeat/UI thread.
            stride = (len(track)+359)//360
            track = track[::stride] + (track[-1],)
        self.plot.set_satellites(self.positions, selected=self.selected, track=track,
                                 sample_time=self._position_time, context=self._position_context)

    def _update_status(self):
        state = "disabled" if self.catalog.pending else "normal"
        self.update_button.configure(state=state)
        self.import_button.configure(state=state)
        above = sum(row[2] >= 0 for row in self.positions)
        count = len(self.catalog.satellites)
        suffix = f" · {len(self.positions):,}/{count:,} positioned · {above:,} above horizon" if count else ""
        if self._position_time is not None and self._older_orbits:
            suffix += f" · {self._older_orbits:,} orbit epochs over {ORBIT_AGE_NOTICE.days} days from view time. Estimates may be inaccurate."
        if len(self.catalog.satellites) > 1000 and self._position_time is not None:
            suffix += f" · positions {self._position_time:%H:%M:%S} UTC"
        if self._position_worker.pending and self._position_time is None:
            suffix += " · calculating positions…"
        if self._position_error:
            suffix += " · " + self._position_error
        if getattr(self.plot, "satellite_labels_limited", False):
            suffix += " · up to 100 map names (all markers retained)"
        if self.catalog.downloaded is not None:
            suffix += f" · fetched {self.catalog.downloaded:%d %b %H:%M} UTC"
        self.status.set(self.catalog.message + suffix)

    def _update_details(self):
        sat = self.catalog.satellites.get(self.selected)
        if sat is None:
            self.details.set("Select a satellite for its range and next pass.")
            return
        try:
            lat, lon, moment = self.observer()
            az, el, distance = sat.position(lat, lon, moment)
            age = (moment-sat.epoch).total_seconds()/3600
            text = f"NORAD {sat.norad} · straight-line distance {distance:,.0f} km · orbit epoch {sat.epoch:%d %b %H:%M} UTC ({age:+.1f} h)"
            if abs(moment-sat.epoch) > ORBIT_AGE_NOTICE:
                text += "\nOlder orbit estimate · use Update or import matching orbit data."
            if self._pass is not None:
                p = self._pass
                rise = p.rise.strftime("%d %b %H:%M:%S UTC") if p.rise else "in progress"
                setting = p.setting.strftime("%H:%M:%S UTC") if p.setting else "beyond search window"
                text += f"\nPass: {rise} · max {p.maximum_elevation:.1f}° · ends {setting}"
                preview_key = (self.alignment, getattr(self, "_tracking_speed", None))
                if p is not getattr(self, "_preview_pass", None) or preview_key != getattr(self, "_preview_key", None):
                    self._preview_pass = p
                    self._preview_key = preview_key
                    self._preview = analyze_pass(p.track, self.alignment, getattr(self, "_tracking_speed", None))
                text += "\n" + self._preview.summary
                windows = self._preview.reachable_windows
                if windows:
                    text += "\nSampled reachable windows: " + "; ".join(
                        f"{start:%H:%M:%S}–{end:%H:%M:%S}" for start, end in windows[:3]) + " UTC"
                    if len(windows) > 3:
                        text += f" (+{len(windows)-3} more)"
            elif self._pass_error:
                text += "\n" + self._pass_error
            else:
                text += "\nFinding next geometric pass (24 h)…"
            self.details.set(text)
        except ValueError as exc:
            self.details.set(str(exc))

    def _desired_pass_key(self):
        if self.selected not in self.catalog.satellites:
            return None
        try:
            lat, lon, moment = self.observer()
            live = self.live()
            time_key = moment.replace(second=0, microsecond=0) if live else moment
            return (self.selected, lat, lon, time_key, self._revision, live)
        except ValueError:
            return None

    @staticmethod
    def _pass_worker(results, key, satellite, start, foreground_busy=None):
        try:
            result = next_pass(satellite, key[1], key[2], start, foreground_busy=foreground_busy)
            results.put((key, result, "" if result else "No horizon pass in the next 24 h."))
        except Exception as exc:
            results.put((key, None, str(exc)))

    def _tick(self):
        # Applying a different catalog resets pass and tracking context. Let a
        # follow session finish if it started while an auto download ran.
        if (not self._automatic_pending or not self.following()) and self.catalog.poll():
            self._automatic_pending = False
            self.catalog_choice.set(CATALOG_GROUPS[self.catalog.group])
            self._invalidate_catalog()
            self.refresh_positions()
            self.on_refresh()
        elif self.refresh_positions():
            self.on_refresh()
        if (self.auto_refresh is not None and self.auto_refresh.get() and self.live() and
                self.automatic_allowed() and not self.following() and self.catalog.request(automatic=True)):
            self._automatic_pending = True
            self._update_status()
        desired = self._desired_pass_key()
        if self._pass is not None and self._pass.setting is not None:
            try:
                if self._pass.setting < self.observer()[2]:
                    self._pass_key = None
            except ValueError:
                pass
        try:
            key, prediction, error = self._pass_results.get_nowait()
            self._pass_pending = False
            if key == desired:
                self._pass, self._pass_error = prediction, error
                self._update_map()
                self._update_details()
        except Empty:
            pass
        if desired != self._pass_key:
            self._pass, self._pass_error = None, ""
            self._update_map()
            if desired is not None and not self._pass_pending:
                self._pass_key, self._pass_pending = desired, True
                Thread(target=self._pass_worker,
                       args=(self._pass_results, desired, self.catalog.satellites[desired[0]], self.observer()[2],
                             getattr(self, 'foreground_busy', None)),
                       daemon=True).start()
        self._update_overview()
        self._timer = self.after(250, self._tick)

    def _row_selected(self, event):
        rows = self.tree.selection()
        if rows and int(rows[0]) != self.selected:
            self.on_select(int(rows[0]))

    def _wheel(self, event):
        self.tree.yview_scroll(wheel_direction(event), "units")
        return "break"

    def _destroyed(self, event):
        if event.widget is self:
            self._position_worker.cancel()
            self._overview_cancel.set()
            self.plot.on_paths_change = lambda: None
            self.after_cancel(self._timer)
