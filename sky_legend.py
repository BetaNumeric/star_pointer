"""One wrapping symbol legend for the sky map, using its actual drawing colors."""
import tkinter as tk
from tkinter import font


class SkyLegend(tk.Canvas):
    entries = (
        ("reachable", "Reachable", "area"), ("limit", "Servo limit", "area"),
        ("star", "Star", "star"), ("satellite", "Satellite", "square"),
        ("probe", "Probe", "diamond"),
        ("aircraft", "Aircraft", "triangle"), ("aircraft_below", "Below horizon", "dot"),
        ("commanded", "Pointer", "dot"),
        ("target", "Target", "diamond"), ("forecast", "Next", "diamond"),
        ("slew", "Slew", "arrow"), ("path_zenith", "Nearest zenith", "path"),
        ("path_nearest", "Nearest distance", "path"), ("path_both", "Both", "path"),
        ("unreachable", "Servo / speed gap", "gap"),
    )

    def __init__(self, parent, theme):
        super().__init__(parent, width=1, height=50, highlightthickness=0, bg=theme["surface"])
        self.theme = theme
        self.font = font.Font(self, family="Arial", size=9)
        self.bind("<Configure>", lambda event: self.draw(event.width))

    def set_theme(self, theme):
        self.theme = theme
        self.configure(bg=theme["surface"])
        self.draw(self.winfo_width())

    def set_exclusion_visible(self, visible):
        self.entries = type(self).entries + (("aircraft_exclusion", "Laser zone", "circle"),) if visible else type(self).entries
        self.draw(self.winfo_width())

    def draw(self, width):
        if width < 80:
            return
        self.delete("all")
        x, y, line = 4, 13, max(24, self.font.metrics("linespace") + 8)
        for key, text, shape in self.entries:
            size = 27 + self.font.measure(text) + 10
            if x + size > width and x > 4:
                x, y = 4, y + line
            color, tag = self.theme[key], "legend-" + key
            cx = x + 10
            if shape == "area":
                self.create_rectangle(x, y-6, x+20, y+6, fill=color, outline=self.theme["ring"], tags=tag)
            elif shape in ("star", "dot"):
                r = 2 if shape == "star" else 4
                self.create_oval(cx-r, y-r, cx+r, y+r, fill=color, outline="", tags=tag)
            elif shape == "square":
                self.create_rectangle(cx-3, y-3, cx+3, y+3, fill=color, outline="", tags=tag)
            elif shape == "triangle":
                self.create_polygon(cx, y-5, cx+4, y+4, cx-4, y+4, fill=color, outline="", tags=tag)
            elif shape == "diamond":
                self.create_polygon(cx, y-5, cx+5, y, cx, y+5, cx-5, y, fill="", outline=color, width=2, tags=tag)
            elif shape == "circle":
                self.create_oval(cx-6, y-6, cx+6, y+6, outline=color, width=2, tags=tag)
            else:
                self.create_line(x, y+3, x+7, y-3, x+20, y+1, fill=color, width=2,
                                 dash=(2, 3) if shape == "gap" else (5, 3),
                                 arrow="last" if shape == "arrow" else "none", tags=tag)
            self.create_text(x+27, y, text=text, anchor="w", fill=self.theme["muted"], font=self.font, tags=tag)
            x += size
        self.configure(height=y + 13)
