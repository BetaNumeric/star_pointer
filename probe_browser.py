"""Small deep-space target list; internet and cache work stays off Tk."""
import tkinter as tk
from tkinter import ttk

from deep_space import PROBES, ProbeLoader, distance_text, light_time_text
from sky_geometry import is_reachable


class ProbeBrowser(ttk.Frame):
    def __init__(self, parent, plot, observer, on_select, on_refresh, on_follow, loader=None):
        super().__init__(parent, style='Card.TFrame', padding=10)
        self.plot, self.observer = plot, observer
        self.on_select, self.on_refresh, self.on_follow = on_select, on_refresh, on_follow
        self.loader = loader if loader is not None else ProbeLoader()
        self.models, self.positions, self.selected = {}, (), None
        self.alignment = None
        self._context = None
        self._closed = False
        self.status = tk.StringVar(value='Load JPL data for this location and date.')
        self.details = tk.StringVar(value='Select a probe, then Aim or Follow.')
        self.follow_status = tk.StringVar()
        controls = ttk.Frame(self, style='Card.TFrame'); controls.pack(fill='x')
        self.load_button = ttk.Button(controls, text='Load / Refresh', command=self.load)
        self.load_button.pack(side='left')
        self.follow_button = ttk.Button(controls, text='Follow', command=on_follow, state='disabled')
        self.follow_button.pack(side='right')
        ttk.Label(self, textvariable=self.status, style='CardMuted.TLabel', wraplength=300).pack(fill='x', pady=8)
        self.tree = ttk.Treeview(self, columns=('name', 'elevation', 'reach'), show='headings', height=len(PROBES), selectmode='browse')
        for key, text, width in [('name', 'Probe', 125), ('elevation', 'El °', 50), ('reach', 'Reach', 65)]:
            self.tree.heading(key, text=text); self.tree.column(key, width=width, minwidth=40, stretch=key == 'name')
        self.tree.pack(fill='x')
        for target, name in PROBES.items():
            self.tree.insert('', 'end', iid=str(target), values=(name, '—', 'Load'))
        self.tree.bind('<<TreeviewSelect>>', self._selected)
        ttk.Label(self, textvariable=self.details, style='CardMuted.TLabel', wraplength=300).pack(fill='x', pady=8)
        ttk.Label(self, textvariable=self.follow_status, style='CardMuted.TLabel', wraplength=300).pack(fill='x')
        ttk.Label(self, text='NASA/JPL Horizons · predicted positions\nAirless apparent direction · cached 1-minute samples',
                  style='CardMuted.TLabel', wraplength=300).pack(fill='x', pady=(10, 0))
        self.bind('<Destroy>', self._destroyed)
        self._job = self.after(100, self._poll)
        self._load_cache()

    def _key(self):
        lat, lon, moment = self.observer()
        return (lat, lon, moment.date()), (lat, lon, moment)

    def _load_cache(self):
        try:
            key, coordinates = self._key()
            if self.loader.request(key, *coordinates): self.load_button.configure(state='disabled')
        except ValueError:
            pass

    def load(self):
        try:
            key, coordinates = self._key()
            if self.loader.request(key, *coordinates, online=True):
                self.status.set('Loading spacecraft ephemerides…')
                self.load_button.configure(state='disabled')
        except ValueError as exc:
            self.status.set(str(exc))

    def select(self, target):
        self.selected = target
        if target is None:
            if self.tree.selection(): self.tree.selection_remove(self.tree.selection())
        elif self.tree.selection() != (str(target),):
            self.tree.selection_set(str(target))
        self.plot.set_probes(self.positions, selected=target)
        self._details()

    def _selected(self, event):
        selection = self.tree.selection()
        if selection and int(selection[0]) != self.selected:
            self.on_select(int(selection[0]))

    def direction(self, target):
        probe = self.models.get(target)
        if probe is None:
            raise ValueError('Load JPL ephemerides for the selected probe.')
        return probe.position(*self.observer())[:2]

    def set_alignment(self, alignment):
        self.alignment = alignment

    def refresh_positions(self):
        positions = []
        try:
            lat, lon, moment = self.observer()
            self._context = (lat, lon, moment.date())
            for probe in self.models.values():
                try: positions.append((probe, *probe.position(lat, lon, moment)))
                except ValueError: pass
            self.positions = tuple(positions)
            self.plot.set_probes(self.positions, selected=self.selected, sample_time=moment)
        except ValueError:
            self._context = None
            self.positions = ()
            self.plot.set_probes((), selected=self.selected)
        by_id = {probe.horizons_id: (az, el, distance) for probe, az, el, distance in self.positions}
        for target, name in PROBES.items():
            row = by_id.get(target)
            reachable = row is not None and row[1] >= 0 and self.alignment is not None and is_reachable(*row[:2], self.alignment)
            self.tree.item(str(target), values=(name, f'{row[1]:.1f}' if row else '—',
                           'Yes' if reachable else 'Below' if row and row[1] < 0 else 'Limit' if row else 'Load'))
        self._details()

    def _details(self):
        row = next((row for row in self.positions if row[0].horizons_id == self.selected), None)
        if row:
            probe, az, el, distance = row
            self.details.set(f'{probe.name} · Az {az:.2f}° · El {el:.2f}°\n{distance_text(distance)}\n'
                             f'One-way light time: {light_time_text(distance)}\n'
                             f'Table valid through {probe.end:%Y-%m-%d %H:%M} UTC')
        elif self.selected is not None:
            self.details.set('Load JPL data for the selected probe, location and date.')
        else:
            self.details.set('Select a probe, then Aim or Follow.')

    def show_tracking(self, tracker, can_start, *, following=False):
        active = tracker.active and following
        self.follow_button.configure(text='Stop' if active else 'Follow', state='normal' if active or can_start and
                                     any(p.horizons_id == self.selected for p, *_ in self.positions) else 'disabled')
        self.follow_status.set(tracker.status.replace('Satellite', 'Probe').replace('satellite', 'probe') if active or following else '')

    def _poll(self):
        self._job = None
        result = self.loader.poll()
        if result is not None:
            self.load_button.configure(state='normal')
            key, models, errors, cancelled = result
            try: current, _ = self._key()
            except ValueError: current = None
            if not cancelled and key == current:
                self.models = models
                self.refresh_positions()
                self.status.set(' · '.join(errors) if errors else 'JPL tables loaded · cached locally.' if self.positions
                                else 'Load JPL data for this location and date.')
                self.on_refresh()
        if not self._closed:
            self._job = self.after(100, self._poll)

    def _destroyed(self, event):
        if event.widget is self:
            self._closed = True; self.loader.close()
            if self._job is not None: self.after_cancel(self._job)
