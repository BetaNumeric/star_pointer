"""Read-only live-aircraft layer and inspector, independent of servo targets."""
from datetime import datetime
import math
import time
import tkinter as tk
from tkinter import ttk
import webbrowser

from aircraft import AircraftFeed, AircraftHistory, MAX_AGE_SECONDS, SOURCE, ground_distance, horizontal
from astronomy import UTC
from ui_activity import foreground_work, wheel_direction
from ui_widgets import Tooltip


class AircraftBrowser(ttk.Frame):
    def __init__(self, parent, plot, observer, live, feed=None, clock=time.monotonic):
        super().__init__(parent, style='Card.TFrame', padding=(12, 8))
        self.plot, self.observer, self.live = plot, observer, live
        self.feed, self.clock = feed or AircraftFeed(), clock
        self.radius = tk.StringVar(value='100')
        self.status, self.details = tk.StringVar(), tk.StringVar(value='Select an aircraft to inspect its data.')
        self.selected = None
        self.positions, self._observations = (), ()
        self._observation_time = None
        self._history = AircraftHistory()
        self._context = self._key = self._render_key = None
        self._generation = 0
        self._changed_at = clock()
        self._error = ''
        self._closed = False
        ttk.Label(self, text='Live aircraft', style='Axis.TLabel').pack(anchor='w')
        ttk.Label(self, text='Display only · aircraft cannot be aimed at or followed.',
                  style='CardMuted.TLabel', wraplength=300).pack(anchor='w', pady=(3, 8))
        ttk.Checkbutton(self, text='Show live aircraft', variable=plot.show_aircraft,
                        style='Card.TCheckbutton').pack(anchor='w')
        ttk.Checkbutton(self, text='Aircraft labels', variable=plot.show_aircraft_labels,
                        style='Card.TCheckbutton', command=self._redraw).pack(anchor='w')
        ttk.Checkbutton(self, text='Aircraft paths · last 5 min', variable=plot.show_aircraft_paths,
                        style='Card.TCheckbutton', command=self._redraw).pack(anchor='w')
        self.below_button = ttk.Checkbutton(self, text='Below-horizon dots', variable=plot.show_below_aircraft,
                                            style='Card.TCheckbutton', command=plot._draw_aircraft)
        self.below_button.pack(anchor='w')
        Tooltip(self.below_button, 'Bearing-only dots outside the horizon circle · airborne contacts within the search radius')
        vector_row = ttk.Frame(self, style='Card.TFrame')
        vector_row.pack(fill='x', pady=(4, 0))
        ttk.Checkbutton(vector_row, text='Motion vectors', variable=plot.show_aircraft_vectors,
                        style='Card.TCheckbutton', command=plot._draw_aircraft).pack(side='left')
        plot.vector_seconds_entry = ttk.Spinbox(vector_row, from_=5, to=300, increment=5, width=5,
                                               textvariable=plot.aircraft_vector_seconds)
        plot.vector_seconds_entry.pack(side='left', padx=(6, 3))
        plot.vector_seconds_entry.bind('<Return>', lambda event:plot._vector_time_changed())
        plot.vector_seconds_entry.bind('<FocusOut>', lambda event:plot._vector_time_changed())
        plot.vector_seconds_entry.configure(command=plot._vector_time_changed)
        ttk.Label(vector_row, text='s ahead', style='CardMuted.TLabel').pack(side='left')
        Tooltip(plot.vector_seconds_entry, 'Estimate 5–300 seconds from now at the reported ground track and speed')
        ttk.Label(self, text='Outer dots: below horizon · dashed arrows: estimate',
                  style='CardMuted.TLabel', wraplength=300).pack(anchor='w', pady=(4, 2))
        controls = ttk.Frame(self, style='Card.TFrame')
        controls.pack(fill='x', pady=6)
        ttk.Label(controls, text='Radius km', style='CardMuted.TLabel').pack(side='left')
        ttk.Spinbox(controls, from_=10, to=250, increment=10, width=5,
                    textvariable=self.radius).pack(side='left', padx=6)
        self.retry_button = ttk.Button(controls, text='Retry', command=self.retry)
        self.retry_button.pack(side='right')
        rows = ttk.Frame(self, style='Card.TFrame')
        rows.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(rows, columns=('name', 'el', 'range', 'alt'), show='headings',
                                 height=7, selectmode='browse')
        for key, title, width in (('name', 'Aircraft', 96), ('el', 'El °', 44),
                                  ('range', 'Range km', 76), ('alt', 'Alt km', 64)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=36, stretch=key == 'name')
        self.tree.pack(side='left', fill='both', expand=True)
        bar = ttk.Scrollbar(rows, orient='vertical', command=self.tree.yview)
        bar.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.bind('<<TreeviewSelect>>', self._selected)
        for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            self.tree.bind(event, self._wheel)
        ttk.Label(self, textvariable=self.details, style='CardMuted.TLabel',
                  wraplength=300).pack(anchor='w', pady=(8, 3))
        ttk.Label(self, textvariable=self.status, style='CardMuted.TLabel',
                  wraplength=300).pack(anchor='w', pady=3)
        source = ttk.Label(self, text='Data: adsb.lol · ODbL 1.0',
                           style='CardMuted.TLabel', cursor='hand2')
        source.pack(anchor='w', pady=(5, 0))
        source.bind('<Button-1>', lambda event:webbrowser.open(SOURCE))
        ttk.Label(self, text='Aircraft data sends observer coordinates to adsb.lol. Updates every 10 s; coverage may be incomplete. Turn off Aircraft and Avoid aircraft to stop requests.',
                  style='CardMuted.TLabel', wraplength=300).pack(anchor='w', pady=(5, 0))
        self._enabled_trace = plot.show_aircraft.trace_add('write', lambda *_:self._layer_changed())
        self._guard_trace = plot.avoid_aircraft.trace_add('write', lambda *_:self._guard_changed())
        self._radius_trace = self.radius.trace_add('write', lambda *_:self.invalidate())
        self.bind('<Destroy>', self._destroyed, add=True)
        self.bind('<Configure>', self._wrap)
        self._timer = self.after(250, self._tick)
        self.status.set('Waiting for aircraft data…' if plot.show_aircraft.get() else 'Aircraft layer off.')

    def _wrap(self, event):
        for widget in self.winfo_children():
            if isinstance(widget, ttk.Label):
                widget.configure(wraplength=max(180, event.width-24))

    def invalidate(self):
        if self._closed:
            return
        self._generation += 1
        self._context = self._key = self._render_key = None
        self._changed_at = self.clock()
        self.positions, self._observations = (), ()
        self._observation_time = None
        self._history.clear()
        self._error = ''
        self._redraw()

    def _guard_enabled(self):
        option = getattr(self.plot, 'avoid_aircraft', None)
        return option is not None and option.get() is True

    def _layer_changed(self):
        if self._guard_enabled():
            self._redraw()
        else:
            self.invalidate()

    def _guard_changed(self):
        if not self._guard_enabled() and not self.plot.show_aircraft.get():
            self.invalidate()
        else:
            self._redraw()

    def retry(self):
        self.feed.blocked = False
        self._error = ''
        self._changed_at = self.clock()-1
        self._render_key = None

    def _tick(self):
        context = None
        notice = 'Aircraft layer off.'
        if self.plot.show_aircraft.get() or self._guard_enabled():
            if not self.live():
                notice = 'Aircraft use live time. Enable Live to view them.'
            else:
                try:
                    lat, lon, _ = self.observer()
                    radius = float(self.radius.get())
                    if not math.isfinite(radius) or not 10 <= radius <= 250:
                        raise ValueError()
                    context = (lat, lon, radius)
                    notice = 'Waiting for aircraft data…'
                except (ValueError, TypeError):
                    notice = 'Enter valid observer coordinates and a radius of 10–250 km.'
        if context != self._context:
            self.invalidate()
            self._context = context
        result = self.feed.poll()
        if result is not None and context is not None and result.key == self._key:
            self._error = result.error
            if not result.error:
                self._observations = result.aircraft
                self._observation_time = result.at
            self._render_key = None
        if context is not None and self.clock()-self._changed_at >= .7:
            key = (self._generation, context)
            if self.feed.request(key, *context):
                self._key = key
        now = datetime.now(UTC)
        wait = max(0, math.ceil(self.feed.next_request-self.clock()))
        render_key = (context, self._generation, now.replace(microsecond=0),
                      id(self._observations), self._error, self.feed.blocked)
        if render_key != self._render_key:
            self._render_key = render_key
            self.positions = () if context is None else tuple(
                (plane, *horizontal(plane, *context[:2])) for plane in self._observations
                if -5 <= (now-plane.observed).total_seconds() <= MAX_AGE_SECONDS
                and ground_distance(plane, *context[:2]) <= context[2])
            self._history.update(self.positions, now)
            if context is not None:
                visible = sum(row[2] >= 0 for row in self.positions)
                if self._error:
                    notice = self._error+(' Use Retry.' if self.feed.blocked else f' Retrying in {wait} s.')
                elif self.feed.blocked:
                    notice = 'Aircraft feed paused. Use Retry.'
                elif self.positions:
                    notice = f'{len(self.positions)} nearby · {visible} above horizon · updates every 10 s'
                elif self._key is None and wait:
                    notice = f'Next aircraft request in {wait} s…'
                elif self._key is not None and not self.feed.pending:
                    notice = 'No recent aircraft with positions and altitude in this radius.'
                elif self.feed.pending:
                    notice = 'Loading live aircraft…'
            self.status.set(notice)
            self._redraw()
        cooldown = f' ({wait} s)' if wait and (self._error or self.feed.blocked) else ''
        self.retry_button.configure(
            text='Retry'+cooldown,
            state='disabled' if self.feed.pending or context is None or wait else 'normal')
        self._timer = self.after(250, self._tick)

    @foreground_work
    def _redraw(self):
        wanted = {row[0].icao for row in self.positions}
        for key in self.tree.get_children():
            if key not in wanted:
                self.tree.delete(key)
        for index, (plane, az, el, distance) in enumerate(sorted(self.positions, key=lambda row:-row[2])):
            values = (plane.name, f'{el:.1f}', f'{distance:.1f}', f'{plane.altitude_km:.1f}')
            if self.tree.exists(plane.icao):
                self.tree.item(plane.icao, values=values)
            else:
                self.tree.insert('', 'end', iid=plane.icao, values=values)
            self.tree.move(plane.icao, '', index)
        self.plot.set_aircraft(self.positions, self.selected, self.status.get(),
                               paths=self._history.paths(self.positions),
                               observer=self._context[:2] if self._context is not None else None)
        self._details()

    def select(self, icao):
        self.selected = icao
        if self.tree.exists(icao):
            self.tree.selection_set(icao)
            self.tree.see(icao)
        self._redraw()

    def _selected(self, event):
        rows = self.tree.selection()
        if rows and rows[0] != self.selected:
            self.select(rows[0])

    def _details(self):
        row = next((row for row in self.positions if row[0].icao == self.selected), None)
        if row is None:
            self.details.set('Selected aircraft has no recent position.' if self.selected else 'Select an aircraft to inspect its data.')
            return
        plane, az, el, distance = row
        age = max(0, (datetime.now(UTC)-plane.observed).total_seconds())
        self.details.set(f'{plane.name} · {plane.icao.upper()} · {plane.registration or "registration unknown"} · {plane.kind or "type unknown"}\n'
                         f'Az {az:.1f}° · El {el:.1f}° · straight-line range {distance:.1f} km\n'
                         f'Altitude {plane.altitude_km:.2f} km · {plane.altitude_source}\n'
                         f'Position {age:.0f} s old · display only'
                         + (f'\nGround track {plane.track_degrees:g}° · {plane.speed_knots:g} kt'
                            if plane.track_degrees is not None and plane.speed_knots is not None else '\nMotion vector unavailable: speed / track missing.')
                         + ('\nPrediction holds altitude.' if plane.vertical_rate_fpm is None
                            else f'\nVertical rate {plane.vertical_rate_fpm:+g} ft/min'))

    def _wheel(self, event):
        self.tree.yview_scroll(wheel_direction(event), 'units')
        return 'break'

    def _destroyed(self, event):
        if event.widget is self:
            self._closed = True
            self.after_cancel(self._timer)
            self.plot.show_aircraft.trace_remove('write', self._enabled_trace)
            self.plot.avoid_aircraft.trace_remove('write', self._guard_trace)
            self.radius.trace_remove('write', self._radius_trace)
