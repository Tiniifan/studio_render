"""The owner thread of a controller without a window.

The controller is used from one thread (core/controller.py). Without Qt, OwnerThread is that thread: submit(fn, *args)
queues a call to it and returns a concurrent.futures.Future, and the OwnerThread itself is the controller's
call_on_owner (the owner part of a background job). Calls run one at a time, in order.

wait_job(job) is the controller's wait_job: a call that waits for a job on the owner thread keeps running the owner
parts of jobs meanwhile (not the other calls submitted), as the window's event loop does.
"""
import concurrent.futures
import queue
import threading
import traceback


class OwnerThread:
    """A thread that runs the calls submitted to it, one at a time (see the module docstring)."""

    _PARTS = object()       # in the queue: owner parts are waiting in _parts

    def __init__(self, name="studio_render owner"):
        self._queue = queue.Queue()
        self._parts = queue.Queue()
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            item = self._queue.get()
            if item is None:
                break
            if item is self._PARTS:
                self._run_parts()
                continue
            future, function, args, kwargs = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(function(*args, **kwargs))
            except BaseException as error:
                future.set_exception(error)

    @property
    def on_owner(self):
        """True on the owner thread."""
        return threading.current_thread() is self.thread

    def submit(self, function, *args, **kwargs):
        """Runs function(*args, **kwargs) on the owner thread: a Future of its result."""
        future = concurrent.futures.Future()
        if self.on_owner:
            # Already on the owner (a call made by a call): at once, a queued call would wait for itself
            try:
                future.set_result(function(*args, **kwargs))
            except BaseException as error:
                future.set_exception(error)
            return future
        self._queue.put((future, function, args, kwargs))
        return future

    def __call__(self, function):
        """call_on_owner: runs function on the owner thread later (also while a call waits in wait_job); its errors
        are printed."""
        self._parts.put(function)
        self._queue.put(self._PARTS)

    def _run_parts(self, timeout=None):
        """Runs the owner parts waiting (the first one waited for up to timeout seconds)."""
        while True:
            try:
                function = self._parts.get(timeout=timeout) if timeout else self._parts.get_nowait()
            except queue.Empty:
                return
            timeout = None
            try:
                function()
            except BaseException:
                traceback.print_exc()

    def wait_job(self, job):
        """Waits for a job; on the owner thread, its owner part (and those of other jobs) runs meanwhile."""
        if not self.on_owner:
            job.wait()
            return
        while not job.finished:
            self._run_parts(timeout=0.05)

    def stop(self, timeout=5):
        """Ends the thread after the calls already queued."""
        self._queue.put(None)
        self.thread.join(timeout)
