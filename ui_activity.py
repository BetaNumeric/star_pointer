"""Shared Tk callback helpers for scrolling and foreground work."""
from functools import wraps


def wheel_direction(event):
    """One scroll unit: negative for up, positive for down on Windows/Linux."""
    button = getattr(event, "num", None)
    if button in (4, 5):
        return 1 if button == 5 else -1
    return -1 if event.delta > 0 else 1


def foreground_work(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        busy = getattr(self, "foreground_busy", None)
        if busy is None:
            return method(self, *args, **kwargs)
        service = getattr(self, 'service_connection', None)
        if service is not None:
            service()
        nested = busy.is_set()
        busy.set()
        try:
            return method(self, *args, **kwargs)
        finally:
            if service is not None:
                service()
            if not nested:
                busy.clear()
    return run
