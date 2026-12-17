"""Display-only mount schematic, using commanded angles rather than feedback."""
import math
import tkinter as tk
from tkinter import ttk
from ui_theme import get_palette


def pointing_vector(pan, tilt):
    """Unit beam in a local frame: +tilt at pan=0 points towards +X.

    +pan rotates the tilt plane from +X towards +Y. These are mount-relative
    axes, with +Z up; they do not imply any geographic alignment.
    """
    pan, tilt = math.radians(pan), math.radians(tilt)
    return (math.sin(tilt) * math.cos(pan),
            math.sin(tilt) * math.sin(pan), math.cos(tilt))


class MountPreview(ttk.Frame):
    def __init__(self, parent, height=260, theme=None, show_title=True):
        super().__init__(parent, style="Card.TFrame", padding=15)
        self.theme = get_palette() if theme is None else theme
        self.commanded = self.target = None
        self._pose = None
        if show_title:
            ttk.Label(self, text="Mount preview", style="Axis.TLabel").pack(anchor="w")
        self.canvas = tk.Canvas(self, width=280, height=height, bg=self.theme["plot_bg"],
                                highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, pady=(4, 0))
        self.angles = ttk.Label(self, style="Card.TLabel", font=("Arial", 11, "bold"))
        self.angles.pack(anchor="w", pady=(3, 6))
        self.caption = ttk.Label(
            self, text="Mount frame · commanded position, no sensor feedback.",
            style="CardMuted.TLabel", wraplength=280)
        self.caption.pack(anchor="w")
        self.canvas.bind("<Configure>", self._resize)

    def set_theme(self, theme):
        self.theme = theme
        self.canvas.configure(bg=theme["plot_bg"])
        self._draw()

    def set_pose(self, commanded, target):
        pose = (commanded, target)
        if pose == self._pose:
            return
        self._pose = pose
        self.commanded, self.target = commanded, target
        self.angles.configure(
            text=(f"P1 {commanded[0]:+.1f}°   ·   P3 {commanded[1]:+.1f}°"
                  if commanded is not None else "Commanded position unknown"))
        self._draw()

    def _resize(self, event):
        self.caption.configure(wraplength=max(180, event.width))
        self._draw()

    def _draw(self):
        c = self.canvas
        width, height = c.winfo_width(), c.winfo_height()
        if width < 10 or height < 10:
            return
        c.delete("all")
        scene_height = height - 48
        scale = min(width / 2.6, scene_height / 1.9)
        cx, cy = width / 2, scene_height * 0.70 + 18

        def project(x, y, z):
            return (cx + scale * (0.82*x - 0.60*y),
                    cy + scale * (0.30*x + 0.40*y - 0.95*z))

        def path(points):
            return [v for point in points for v in project(*point)]

        def circle(radius, z=0):
            return path((radius*math.cos(a*math.pi/36),
                         radius*math.sin(a*math.pi/36), z) for a in range(73))

        # Fixed base plane and reference axes, independent of servo state.
        c.create_polygon(path(((-.75, -.75, -.04), (.75, -.75, -.04),
                               (.75, .75, -.04), (-.75, .75, -.04))),
                         fill=self.theme["mount_base"], outline=self.theme["mount_base_border"])
        c.create_line(circle(.65), fill=self.theme["mount_grid"], width=1)
        for endpoint, label in (((1, 0, 0), "+X"), ((0, 1, 0), "+Y")):
            c.create_line(path(((0, 0, 0), endpoint)), fill=self.theme["mount_axis"], dash=(3, 4))
            x, y = project(*endpoint)
            c.create_text(x, y+12, text=label, fill=self.theme["muted"], font=("Arial", 9))
        c.create_line(path(((0, 0, .30), (0, 0, 1.15))), fill=self.theme["mount_grid"], dash=(3, 4))
        x, y = project(0, 0, 1.15)
        c.create_text(x+15, y-12, text="UP", anchor="w", fill=self.theme["muted"], font=("Arial", 9))
        c.create_polygon(circle(.28, .02), fill=self.theme["mount_plate"], outline=self.theme["mount_metal"], width=2)

        # Pan pointers remain useful even when the beam points straight up.
        for angles, color, dashed in ((self.target, self.theme["target"], True),
                                       (self.commanded, self.theme["commanded"], False)):
            if angles is None:
                continue
            pan = math.radians(angles[0])
            c.create_line(path(((0, 0, .04),
                                (.62*math.cos(pan), .62*math.sin(pan), .04))),
                          fill=color, width=2, dash=(4, 3) if dashed else (),
                          arrow="last")
        c.create_text(cx, cy+30, text="P1 pan", fill=self.theme["muted"], font=("Arial", 9))
        c.create_line(path(((0, 0, .06), (0, 0, .30))), fill=self.theme["mount_metal"], width=8)

        pivot = project(0, 0, .30)
        for angles, color, dashed in ((self.target, self.theme["target"], True),
                                       (self.commanded, self.theme["commanded"], False)):
            if angles is None:
                continue
            dx, dy, dz = pointing_vector(*angles)
            end = project(.93*dx, .93*dy, .30 + .93*dz)
            c.create_line(*pivot, *end, fill=color, width=2 if dashed else 4,
                          dash=(5, 4) if dashed else (), arrow="last")
            x, y = end
            if dashed:
                c.create_polygon(x, y-5, x+5, y, x, y+5, x-5, y,
                                 fill=self.theme["plot_bg"], outline=color, width=2)
            else:
                c.create_oval(x-4, y-4, x+4, y+4, fill=color, outline=self.theme["plot_bg"])
        if self.commanded is not None:
            pan = math.radians(self.commanded[0])
            dx, dy = .12*math.cos(pan), .12*math.sin(pan)
            c.create_line(path(((-dx, -dy, .30), (dx, dy, .30))),
                          fill=self.theme["mount_joint"], width=9, capstyle="round")
        x, y = pivot
        c.create_oval(x-5, y-5, x+5, y+5, fill=self.theme["mount_joint"], outline=self.theme["plot_bg"], width=2)
        c.create_text(x+16, y+12, text="P3 tilt", anchor="w", fill=self.theme["muted"], font=("Arial", 9))

        y = height - 10
        for x, color, dashed, label in ((8, self.theme["commanded"], False, "Commanded"),
                                        (width/2, self.theme["target"], True, "Target")):
            c.create_line(x, y, x+20, y, fill=color, width=2,
                          dash=(4, 3) if dashed else ())
            c.create_text(x+26, y, text=label, anchor="w", fill=self.theme["muted"], font=("Arial", 9))
