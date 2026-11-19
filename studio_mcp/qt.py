"""QtDispatcher: calls from any thread run on the Qt thread, the owner of the window's controller."""
import concurrent.futures
import traceback
from collections import deque

from PySide6 import QtCore


class QtDispatcher(QtCore.QObject):
    """Runs functions on the thread of the QObject (the Qt thread) through a queued signal.

    submit(fn, *args) -> concurrent.futures.Future: the MCP server awaits it. The calls submitted run one at a time:
    one that runs a nested event loop (the progress dialog of the reading of archives) does not let the next one in
    before it returns. Calling the dispatcher, dispatcher(fn), is the controller's call_on_owner (the owner part of
    a background job), which runs at once in the event loop, nested or not."""

    _invoke = QtCore.Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._invoke.connect(self._run, QtCore.Qt.QueuedConnection)
        self._calls = deque()
        self._busy = False

    @staticmethod
    def _run(function):
        function()

    def __call__(self, function):
        self._invoke.emit(function)

    def submit(self, function, *args, **kwargs):
        future = concurrent.futures.Future()
        self._calls.append((future, function, args, kwargs))
        self._invoke.emit(self._next)
        return future

    def _next(self):
        if self._busy or not self._calls:
            return
        future, function, args, kwargs = self._calls.popleft()
        if not future.set_running_or_notify_cancel():
            return self._next()
        self._busy = True
        try:
            future.set_result(function(*args, **kwargs))
        except BaseException as error:
            if not isinstance(error, Exception):
                traceback.print_exc()
            future.set_exception(error)
        finally:
            self._busy = False
        if self._calls:
            self._invoke.emit(self._next)
