"""Small keyboard-accessible hints for compact Tk controls."""
import tkinter as tk
from tkinter import ttk


def fit_startup_window(root):
    """Center the first Windows window within its monitor's usable area."""
    import ctypes as c
    from ctypes import wintypes as w

    class MonitorInfo(c.Structure):
        _fields_ = [('size', w.DWORD), ('monitor', w.RECT), ('work', w.RECT), ('flags', w.DWORD)]

    user32 = c.windll.user32
    user32.GetAncestor.argtypes = (w.HWND, w.UINT)
    user32.GetAncestor.restype = w.HWND
    user32.MonitorFromWindow.argtypes = (w.HWND, w.DWORD)
    user32.MonitorFromWindow.restype = w.HMONITOR
    user32.GetMonitorInfoW.argtypes = (w.HMONITOR, c.POINTER(MonitorInfo))
    user32.GetWindowRect.argtypes = user32.GetClientRect.argtypes = (w.HWND, c.POINTER(w.RECT))
    user32.SetWindowPos.argtypes = (w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)

    hwnd = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT: Tk's decorated window
    monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    info = MonitorInfo(size=c.sizeof(MonitorInfo))
    frame, client = w.RECT(), w.RECT()
    if not (hwnd and monitor and user32.GetMonitorInfoW(monitor, c.byref(info)) and
            user32.GetWindowRect(hwnd, c.byref(frame)) and user32.GetClientRect(hwnd, c.byref(client))):
        return

    work = info.work
    work_width, work_height = work.right-work.left, work.bottom-work.top
    frame_width, frame_height = frame.right-frame.left, frame.bottom-frame.top
    width, height = min(frame_width, work_width), min(frame_height, work_height)
    min_width, min_height = root.minsize()
    root.minsize(min(min_width, max(1, work_width-(frame_width-client.right))),
                 min(min_height, max(1, work_height-(frame_height-client.bottom))))
    x, y = work.left+(work_width-width)//2, work.top+(work_height-height)//2
    user32.SetWindowPos(hwnd, None, x, y, width, height, 0x0014)  # NOACTIVATE | NOZORDER


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self.job = self.window = None
        for event in ("<Enter>", "<FocusIn>"):
            widget.bind(event, self.schedule, add=True)
        for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Destroy>"):
            widget.bind(event, self.hide, add=True)

    def schedule(self, event=None):
        self.hide()
        self.job = self.widget.after(500, self.show)

    def show(self):
        self.job = None
        if not self.widget.winfo_viewable():
            return
        self.window = window = tk.Toplevel(self.widget)
        window.wm_overrideredirect(True)
        ttk.Label(window, text=self.text, style="CardMuted.TLabel", padding=(8, 5),
                  relief="solid", borderwidth=1).pack()
        window.update_idletasks()
        x = min(self.widget.winfo_rootx(), window.winfo_screenwidth() - window.winfo_reqwidth() - 8)
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 5
        if y + window.winfo_reqheight() > window.winfo_screenheight():
            y = self.widget.winfo_rooty() - window.winfo_reqheight() - 5
        window.wm_geometry(f"+{max(0, x)}+{max(0, y)}")

    def hide(self, event=None):
        if self.job is not None:
            self.widget.after_cancel(self.job)
            self.job = None
        if self.window is not None:
            self.window.destroy()
            self.window = None
