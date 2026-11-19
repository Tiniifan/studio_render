"""The owner thread of a controller without a window.

The controller is used from one thread (controller.py). Without Qt, OwnerThread is that thread: submit(fn, *args)
queues a call to it and returns a concurrent.futures.Future, and the OwnerThread itself is the controller's
call_on_owner (the owner part of a background job). Calls run one at a time, in order.
"""
import concurrent.futures
import queue
import threading
import traceback


class OwnerThread:
    """A thread that runs the calls submitted to it, one at a time (see the module docstring)."""

    def __init__(self, name="studio_render owner"):
        self._queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            item = self._queue.get()
            if item is None:
                break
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
        """call_on_owner: runs function on the owner thread later; its errors are printed."""
        def report(future):
            if future.exception() is not None:
                traceback.print_exception(future.exception())
        self.submit(function).add_done_callback(report)

    def stop(self, timeout=5):
        """Ends the thread after the calls already queued."""
        self._queue.put(None)
        self.thread.join(timeout)
