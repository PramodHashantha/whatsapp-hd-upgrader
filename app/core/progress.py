"""Thread-safe progress reporting with cooperative cancel."""
import threading
import time


class Cancelled(Exception):
    pass


class Progress:
    def __init__(self):
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._stages_done = []
        self._stage = None
        self._reset(0, 0)

    def _reset(self, total, total_bytes):
        self._total, self._done = total, 0
        self._bytes_total, self._bytes_done = total_bytes, 0
        self._message = ""
        self._started = time.monotonic()

    def stage(self, name, total, total_bytes=0):
        with self._lock:
            if self._stage is not None:
                self._stages_done.append(self._stage)
            self._stage = name
            self._reset(total, total_bytes)

    def set_total(self, total, total_bytes=0):
        with self._lock:
            self._total, self._bytes_total = total, total_bytes

    def advance(self, n=1, nbytes=0, message=""):
        with self._lock:
            self._done += n
            self._bytes_done += nbytes
            if message:
                self._message = message

    def cancel(self):
        self._cancel.set()

    @property
    def cancelled(self):
        return self._cancel.is_set()

    def check(self):
        if self._cancel.is_set():
            raise Cancelled()

    def snapshot(self):
        with self._lock:
            eta = None
            elapsed = time.monotonic() - self._started
            # prefer bytes for the estimate when the stage is byte-heavy (copying)
            if self._bytes_total and self._bytes_done:
                eta = elapsed / self._bytes_done * max(0, self._bytes_total - self._bytes_done)
            elif self._done >= 3 and self._total:
                eta = elapsed / self._done * max(0, self._total - self._done)
            return {
                "stage": self._stage, "done": self._done, "total": self._total,
                "bytes_done": self._bytes_done, "bytes_total": self._bytes_total,
                "message": self._message, "eta_seconds": eta,
                "stages_done": list(self._stages_done),
            }
