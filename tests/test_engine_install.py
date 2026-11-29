"""Engine installs never hold the owner thread (the Qt thread in the window): the unzip runs in a worker thread, an
install already running is joined, and engine.set / engine.set_default / project.open wait for it without holding
the owner, or return the job (wait=false, timeout). Installs are simulated: the engines of the user stay as they
are."""
import asyncio
import json
import os
import threading
import time
import zipfile

import pytest

from core import eleven
import ops
from core.controller import ControllerError, StudioController
from core.preferences import Preferences
from studio_mcp import instances
from studio_mcp.dispatch import OwnerThread


class FakeInstalls:
    """eleven's install functions, simulated: install_game blocks until gate is set and counts its calls."""

    def __init__(self, monkeypatch):
        self.installed = set()
        self.calls = []
        self.threads = []
        self.gate = threading.Event()
        self.gate.set()
        self.started = threading.Event()
        self.error = None
        self.delay = 0.0
        monkeypatch.setattr(eleven, "engine_state",
                            lambda engine_id: "ready" if engine_id in self.installed or engine_id == "IE4"
                            else "not installed")
        monkeypatch.setattr(eleven, "install_game", self.install_game)
        monkeypatch.setattr(eleven, "ensure_game", lambda engine_id, install_missing=False: engine_id)

    def install_game(self, engine_id):
        self.calls.append(engine_id)
        self.threads.append(threading.current_thread())
        self.started.set()
        time.sleep(self.delay)
        assert self.gate.wait(10), "the test never let the install end"
        if self.error is not None:
            raise self.error
        self.installed.add(engine_id)
        return "2.0"


@pytest.fixture
def fake(monkeypatch):
    return FakeInstalls(monkeypatch)


@pytest.fixture
def owned(tmp_path):
    """(controller, owner): a controller whose owner is an OwnerThread, as in a process without a window."""
    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                       call_on_owner=owner)).result()
    yield controller, owner
    owner.stop()


def _invoke(controller, owner, name, **arguments):
    return asyncio.run(ops.invoke(ops.REGISTRY, name, arguments, controller, owner.submit))


def _write_srp(path, engine):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps({"format": "studio_render project", "version": "1.0.0",
                                                     "engine": engine, "assets": []}))


# The controller

def test_the_owner_answers_during_an_agent_install(owned, fake):
    """engine.set through the runner: the owner thread runs other calls while the engine unzips."""
    controller, owner = owned
    fake.gate.clear()
    result = {}
    thread = threading.Thread(target=lambda: result.update(_invoke(controller, owner, "engine.set", engine="IE5",
                                                                   install_if_missing=True)))
    thread.start()
    assert fake.started.wait(5)
    started = time.monotonic()
    assert owner.submit(lambda: controller.project.engine_id).result(timeout=2) == "IE4"
    assert owner.submit(controller.project_info).result(timeout=2)["engine"] == "IE4"
    assert time.monotonic() - started < 1, "the owner answered at once"
    assert thread.is_alive(), "the call waits for the install"
    fake.gate.set()
    thread.join(10)
    assert result["engine"] == "IE5" and "id" not in result, "the normal result, project_info"
    assert fake.threads[0] is not owner.thread, "the unzip ran in a worker thread"


def test_waiting_on_the_owner_keeps_owner_parts_running(owned, fake):
    """set_engine(wait=True) called on the owner (a menu of the window, a session opening its project) waits through
    wait_job: the owner parts of jobs (in the window: redraws, timers) still run on the owner thread meanwhile."""
    controller, owner = owned
    fake.gate.clear()
    ran = threading.Event()
    future = owner.submit(controller.set_engine, "IE5", install_if_missing=True)
    assert fake.started.wait(5)
    owner(ran.set)      # a call_on_owner while the owner waits
    assert ran.wait(2), "an owner part ran during the wait"
    assert not future.done()
    fake.gate.set()
    assert future.result(10)["engine"] == "IE5"
    assert fake.threads[0] is not owner.thread


def test_wait_false_and_timeout(owned, fake):
    controller, owner = owned
    fake.gate.clear()
    job = _invoke(controller, owner, "engine.set", engine="IE5", install_if_missing=True, wait=False)
    assert job["kind"] == "install" and job["status"] == "running"
    again = _invoke(controller, owner, "engine.set", engine="IE5", install_if_missing=True, timeout=0.2)
    assert again["status"] == "running" and "id" in again, "a timeout returns the job, still running"
    assert owner.submit(lambda: controller.project.engine_id).result() == "IE4"
    fake.gate.set()
    done = _invoke(controller, owner, "job.wait", job_id=job["id"], timeout=10)
    assert done["status"] == "done" and done["result"]["engine"] == "IE5", "the job's result is project_info"
    assert _invoke(controller, owner, "job.wait", job_id=again["id"], timeout=10)["status"] == "done"
    assert fake.calls == ["IE5"], "the second call joined the running install"
    # Nothing to install: the result at once, even with wait=false
    assert _invoke(controller, owner, "engine.set", engine="IE4", wait=False)["engine"] == "IE4"


def test_same_engine_is_not_installed_twice(owned, fake):
    controller, owner = owned
    fake.gate.clear()
    first = owner.submit(controller.install_engine, "IE5", wait=False).result()
    second = owner.submit(controller.install_engine, "IE5", wait=False).result()
    assert first["id"] == second["id"], "the running job is returned"
    default = _invoke(controller, owner, "engine.set_default", engine="IE5", wait=False)
    results = []
    thread = threading.Thread(target=lambda: results.append(
        _invoke(controller, owner, "engine.set", engine="IE5", install_if_missing=True)))
    thread.start()
    time.sleep(0.2)
    # Another engine overlapping a part (IE4+IE5 needs IE5): it waits for the running unzip of IE5 first
    composite = owner.submit(controller.install_engine, "IE4+IE5", wait=False).result()
    assert composite["id"] != first["id"]
    time.sleep(0.2)
    assert fake.calls == ["IE5"]
    fake.gate.set()
    thread.join(10)
    assert results[0]["engine"] == "IE5"
    assert _invoke(controller, owner, "job.wait", job_id=default["id"], timeout=10)["result"]["engine"] == "IE5"
    assert _invoke(controller, owner, "job.wait", job_id=composite["id"], timeout=10)["status"] == "done"
    assert fake.calls == ["IE5", "IE4+IE5"], "one unzip of IE5, the composite after it"
    assert controller.preferences.engine == "IE5"


def test_install_errors_are_unchanged(owned, fake):
    controller, owner = owned
    fake.error = OSError("disk full")
    with pytest.raises(ControllerError) as caught:
        _invoke(controller, owner, "engine.set", engine="IE5", install_if_missing=True)
    assert caught.value.code == "ENGINE_INSTALL_FAILED" and "disk full" in caught.value.message
    with pytest.raises(ControllerError) as caught:
        owner.submit(controller.set_default_engine, "IE6").result(10)
    assert caught.value.code == "ENGINE_INSTALL_FAILED"
    job = _invoke(controller, owner, "engine.set", engine="IE5", install_if_missing=True, wait=False)
    with pytest.raises(ControllerError) as caught:
        _invoke(controller, owner, "job.wait", job_id=job["id"], timeout=10)
    assert caught.value.code == "JOB_FAILED" and "disk full" in caught.value.message
    with pytest.raises(ControllerError) as caught:
        _invoke(controller, owner, "engine.set", engine="IE5")
    assert caught.value.code == "ENGINE_NOT_INSTALLED"
    assert owner.submit(lambda: controller.project.engine_id).result() == "IE4"


def test_open_project_with_install(owned, fake, tmp_path):
    controller, owner = owned
    path = tmp_path / "ie5.srp"
    _write_srp(path, "IE5")
    fake.gate.clear()
    job = _invoke(controller, owner, "project.open", path=str(path), install_engine=True, wait=False)
    assert job["status"] == "running"
    assert owner.submit(lambda: controller.project.path).result() is None
    fake.gate.set()
    done = _invoke(controller, owner, "job.wait", job_id=job["id"], timeout=10)
    assert done["result"]["engine"] == "IE5" and done["result"]["path"] == str(path)
    fake.installed.clear()
    info = _invoke(controller, owner, "project.open", path=str(path), install_engine=True, discard_changes=True)
    assert info["path"] == str(path) and fake.calls == ["IE5", "IE5"]


def test_without_owner_loop(tmp_path, fake):
    """A controller used directly (no owner loop): wait=True runs on the calling thread, wait=False in a job."""
    controller = StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))
    assert controller.set_engine("IE5", install_if_missing=True)["engine"] == "IE5"
    assert fake.threads[0] is threading.current_thread()
    job = controller.set_default_engine("IE6", wait=False)
    assert controller.job_wait(job["id"], timeout=10)["result"]["engine"] == "IE6", "an empty project takes it"
    assert controller.preferences.engine == "IE6"


# The window: a Qt thread that keeps running its timers during an install

def test_qt_thread_keeps_running(tmp_path, fake):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6 import QtCore

    from studio_mcp.qt import QtDispatcher
    # A QApplication as the window has (other tests build the window in the same process)
    if QtWidgets.QApplication.instance() is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def wait_job(job):
        # The window's _wait_job without its dialog
        loop = QtCore.QEventLoop()
        timer = QtCore.QTimer(interval=20)
        timer.timeout.connect(lambda: job.finished and loop.quit())
        timer.start()
        loop.exec()
        timer.stop()

    dispatcher = QtDispatcher()
    controller = StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")), call_on_owner=dispatcher,
                                  wait_job=wait_job)
    ticks = []
    timer = QtCore.QTimer(interval=10)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start()
    fake.delay = 0.5

    # A menu of the window: install_engine waits in an event loop
    started = time.monotonic()
    assert controller.install_engine("IE5")["installed"] == ["IE5"]
    during = [tick for tick in ticks if tick > started]
    assert len(during) >= 10, f"the Qt timer ticked {len(during)} times during the install"
    assert fake.threads[0] is not threading.current_thread()

    # An agent: the operation returns at once on the Qt thread, the runner waits off it
    ticks.clear()
    submitted = []
    thread = threading.Thread(target=lambda: submitted.append(asyncio.run(ops.invoke(
        ops.REGISTRY, "engine.set", {"engine": "IE6", "install_if_missing": True}, controller, dispatcher.submit))))
    thread.start()
    deadline = time.monotonic() + 10
    while thread.is_alive() and time.monotonic() < deadline:
        app.processEvents(QtCore.QEventLoop.AllEvents, 20)
    timer.stop()
    assert submitted and submitted[0]["engine"] == "IE6"
    assert len(ticks) >= 10 and fake.calls == ["IE5", "IE6"]


# The console and the MCP server: --attach to a window that installs

@pytest.fixture
def window(tmp_path, monkeypatch, owned):
    from studio_mcp.server import HttpServer, build_server
    monkeypatch.setenv("STUDIO_RENDER_INSTANCES", str(tmp_path / "instances"))
    controller, owner = owned
    http = HttpServer(build_server(controller, owner.submit), port=0).start()
    instances.write_instance(instances.WINDOW, "install-test", http, None)
    yield http, controller, owner
    instances.remove_instance()
    http.stop()


def _console(argv):
    import io

    from console import cli
    stdout, stderr = io.StringIO(), io.StringIO()
    console = cli.Console(stdout=stdout, stderr=stderr, output="json")
    try:
        code = console.execute(argv)
    finally:
        console.close()
    return code, stdout.getvalue(), stderr.getvalue()


def test_console_attach(window, fake):
    http, controller, owner = window
    code, out, err = _console(["--attach", "engine", "set", "IE5", "--install-if-missing"])
    assert code == 0, err
    assert json.loads(out)["engine"] == "IE5" and fake.threads[0] is not owner.thread
    fake.gate.clear()
    code, out, err = _console(["--attach", "engine", "set", "IE6", "--install-if-missing", "--no-wait"])
    assert code == 0, err
    job = json.loads(out)
    assert job["status"] == "running" and job["kind"] == "install"
    code, out, err = _console(["--attach", "engine", "set-default", "IE6", "--timeout", "0.2"])
    assert code == 0 and json.loads(out)["status"] == "running"
    fake.gate.set()
    code, out, err = _console(["--attach", "job", "wait", job["id"]])
    assert code == 0 and json.loads(out)["result"]["engine"] == "IE6"
    assert fake.calls == ["IE5", "IE6"]
    code, out, err = _console(["--attach", "engine", "set", "IE6x", "--install-if-missing"])
    assert code == 3 and json.loads(err)["code"] == "ENGINE_UNKNOWN"
    code, out, err = _console(["--attach", "project", "open", "nothing.srp", "--install-engine", "--no-wait"])
    assert code == 3 and json.loads(err)["code"] == "PROJECT_INVALID"


def test_mcp_progress_and_errors(window, fake):
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    import httpx2
    http, controller, owner = window

    async def session():
        headers = {"Authorization": f"Bearer {http.token}"}
        transport = streamable_http_client(http.url, http_client=httpx2.AsyncClient(
            headers=headers, timeout=httpx2.Timeout(30, read=120)))
        async with Client(transport) as client:
            seen = []

            async def progress(done, total, message):
                seen.append((done, total, message))

            fake.gate.clear()
            threading.Timer(0.5, fake.gate.set).start()
            result = await client.call_tool("engine_set", {"engine": "IE5", "install_if_missing": True},
                                            progress_callback=progress)
            assert not result.is_error, result.content[0].text
            assert result.structured_content["engine"] == "IE5"
            assert seen and seen[0][2] == "IE5", "the progress of the install job"
            fake.error = OSError("disk full")
            failed = await client.call_tool("engine_set", {"engine": "IE6", "install_if_missing": True})
            assert failed.is_error and failed.structured_content["code"] == "ENGINE_INSTALL_FAILED"

    asyncio.run(session())
