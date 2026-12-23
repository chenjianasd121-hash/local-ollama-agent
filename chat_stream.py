"""Coordinate cancellation with the commit point of a streamed chat turn."""

from threading import Event, Lock


class StreamCancelled(Exception):
    pass


class StreamTurn:
    def __init__(self):
        self._lock = Lock()
        self._cancelled = Event()
        self._sealed = False

    def cancel(self):
        with self._lock:
            if self._sealed:
                return False
            self._cancelled.set()
            return True

    def check(self):
        if self._cancelled.is_set():
            raise StreamCancelled

    def seal(self):
        with self._lock:
            self.check()
            self._sealed = True
