"""The MCP server of the window (studio_mcp/window.py, Options > MCP server): the client configuration, the toasts of
what agents change, the server started and stopped while the window runs, and where a built studio_render finds its
files (core/app_paths.py)."""
import argparse
import asyncio
import json
import os
import sys
import threading
import time
import types

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from core import app_paths
from conftest import ROOT
from core.controller import StudioController
from core.preferences import Preferences
from studio_mcp import instances
from studio_mcp.dispatch import OwnerThread
from studio_mcp.server import Activity
from studio_mcp.window import ActionDigest, WindowServer, client_config, client_config_text, stdio_command


@pytest.fixture(autouse=True)
def instances_folder(tmp_path, monkeypatch):
    folder = tmp_path / "instances"
    monkeypatch.setenv("STUDIO_RENDER_INSTANCES", str(folder))
    return folder


def _client(url, token):
    headers = {"Authorization": f"Bearer {token}"}
    return Client(streamable_http_client(url, http_client=httpx2.AsyncClient(
        headers=headers, timeout=httpx2.Timeout(30, read=120))))


# Client configuration

def test_client_config_stdio():
    command, args = stdio_command()
    assert command == sys.executable and args == [os.path.join(ROOT, "console", "cli.py"), "mcp"]
    code = client_config("claude-code")["mcpServers"]["studio_render"]
    assert code == {"type": "stdio", "command": command, "args": args}
    for client in ("claude-desktop", "cursor"):
        assert client_config(client) == {"mcpServers": {"studio_render": {"command": command, "args": args}}}
    assert json.loads(client_config_text("cursor")) == client_config("cursor")


def test_client_config_http():
    url, token = "http://127.0.0.1:8765/mcp", "secret"
    code = client_config("claude-code", "http", url, token)["mcpServers"]["studio_render"]
    assert code == {"type": "http", "url": url, "headers": {"Authorization": "Bearer secret"}}
    cursor = client_config("cursor", "http", url, token)["mcpServers"]["studio_render"]
    assert cursor == {"url": url, "headers": {"Authorization": "Bearer secret"}}
    with pytest.raises(ValueError, match="stdio"):
        client_config("claude-desktop", "http", url, token)
    with pytest.raises(ValueError, match="start the server"):
        client_config("cursor", "http")
    with pytest.raises(ValueError):
        client_config("vim")


def test_client_config_frozen(monkeypatch, tmp_path):
    """Built, the stdio command is studio_render_cli.exe next to the exe that asks (the window's too)."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "studio_render.exe"))
    entry = client_config("claude-desktop")["mcpServers"]["studio_render"]
    assert entry == {"command": str(tmp_path / "studio_render_cli.exe"), "args": ["mcp"]}


# Where a built studio_render finds its files

def test_app_paths_from_the_sources():
    assert not app_paths.frozen()
    assert app_paths.bundle_folder() == app_paths.app_folder() == ROOT
    assert app_paths.data_path("studio_mcp", "docs") == os.path.join(ROOT, "studio_mcp", "docs")
    assert app_paths.cli_command() == [sys.executable, os.path.join(ROOT, "console", "cli.py")]
    assert app_paths.window_command() == [sys.executable, os.path.join(ROOT, "gui", "main.py")]


def test_app_paths_frozen(monkeypatch, tmp_path):
    release = tmp_path / "studio_render"
    internal = release / "_internal"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(release / "studio_render_cli.exe"))
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    assert app_paths.frozen()
    assert app_paths.app_folder() == str(release)
    assert app_paths.bundle_folder() == str(internal)
    assert app_paths.data_path("edit", "guide.md") == str(internal / "edit" / "guide.md")
    assert app_paths.cli_command() == [str(release / "studio_render_cli.exe")]
    assert app_paths.window_command() == [str(release / "studio_render.exe")]
    from console import cli
    assert cli.cli_command() == [str(release / "studio_render_cli.exe")], "session start spawns the exe"
    # Without _MEIPASS (an older PyInstaller), the modules are in _internal next to the exe
    monkeypatch.delattr(sys, "_MEIPASS")
    assert app_paths.bundle_folder() == str(internal)


def test_shipped_data_resolves_through_app_paths(tmp_path):
    """Built, the documents of docs.read and the editing guide are read from the bundle folder (_MEIPASS): checked
    in a process of its own, where sys.frozen is set before the modules are imported."""
    import subprocess
    internal = tmp_path / "_internal"
    (internal / "studio_mcp" / "docs").mkdir(parents=True)
    (internal / "studio_mcp" / "docs" / "guide.md").write_text("# shipped guide", encoding="utf-8")
    (internal / "edit").mkdir()
    (internal / "edit" / "guide.md").write_text("# shipped editing", encoding="utf-8")
    script = ("import json, sys; sys.frozen = True; sys._MEIPASS = sys.argv[1]\n"
              "import ops.docs, edit.reference\nfrom core import preferences\n"
              "print(json.dumps([ops.docs.FOLDER, ops.docs.topics()['guide'], edit.reference.GUIDE, "
              "preferences.FOLDER]))")
    process = subprocess.run([sys.executable, "-c", script, str(internal)], capture_output=True, text=True,
                             cwd=ROOT, timeout=120, env=dict(os.environ, PYTHONPATH=ROOT))
    assert process.returncode == 0, process.stderr
    folder, guide, editing, settings = json.loads(process.stdout.strip().splitlines()[-1])
    assert folder == str(internal / "studio_mcp" / "docs")
    assert guide == str(internal / "studio_mcp" / "docs" / "guide.md")
    assert editing == str(internal / "edit" / "guide.md")
    assert settings == os.path.dirname(os.path.abspath(sys.executable)), "the .ini next to the exe"


# Toasts of what agents change

def _context(session_id, name="claude-code", version="2.0"):
    """A request context of the SDK as the handlers see it."""
    info = types.SimpleNamespace(name=name, version=version)
    request = types.SimpleNamespace(headers={"mcp-session-id": session_id} if session_id else {})
    return types.SimpleNamespace(request=request, session=types.SimpleNamespace(
        client_params=types.SimpleNamespace(client_info=info)))


def test_toasts_are_coalesced_and_only_for_mutating_operations():
    activity = Activity()
    digest = ActionDigest()
    toasts = []

    def listener(event):
        if event["kind"] == "called" and event["mutates"] and event["ok"]:
            text = digest.add(event["operation"])
            if text:
                toasts.append(text)

    activity.listeners.append(listener)
    context = _context("s1")
    for _ in range(20):
        activity.called(context, "player_get", True)            # read-only: no toast
    assert toasts == []
    for index in range(50):
        activity.called(context, "player_seek", True)
        if index % 10 == 0:
            activity.called(context, "layer.add", True)
    activity.called(context, "project.save", False)             # refused: no toast
    assert toasts == ["Agent · <b>player.seek</b>"], "the first of the burst at once, the rest counted"
    toasts.append(digest.tick())
    assert toasts[1] == "Agent · <b>54</b> changes: player.seek ×49, layer.add ×5"
    assert digest.tick() is None and not digest.throttled, "the burst is over"
    assert digest.add("layer.move") == "Agent · <b>layer.move</b>", "a new burst shows at once again"
    assert ActionDigest.text({"a": 3, "b": 2, "c": 1, "d": 1}) == "Agent · <b>7</b> changes: a ×3, b ×2, c, +1"


def test_activity_clients():
    now = [100.0]
    activity = Activity(clock=lambda: now[0])
    seen = []
    activity.listeners.append(lambda event: seen.append(event["kind"]))
    activity.seen(_context("s1", "claude-code", "2.0"))
    activity.called(_context("s1"), "player.get", True)
    activity.called(_context(None, "cursor", "1.0"), "player.seek", True)      # sessionless protocol
    assert seen == ["seen", "called", "seen", "called"]
    clients = {client["key"]: client for client in activity.clients(["s1", "s3"])}
    assert clients["s1"]["name"] == "claude-code" and clients["s1"]["calls"] == 1
    assert clients["cursor 1.0"]["session"] is None and clients["cursor 1.0"]["calls"] == 1
    assert clients["s3"]["name"] is None, "a session open, no request yet"
    now[0] += Activity.RECENT - 1
    assert {client["key"] for client in activity.clients(["s1"])} == {"s1", "cursor 1.0"}, "cursor seen recently"
    now[0] += 2
    assert [client["key"] for client in activity.clients(["s1"])] == ["s1"], "an open session stays"
    assert activity.clients([]) == [], "the session closed long ago: forgotten"


# The server started and stopped while the window runs

@pytest.fixture
def window_server(tmp_path):
    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                       call_on_owner=owner)).result()
    server = WindowServer(controller, owner.submit)
    yield server, controller
    server.stop()
    owner.stop()


def test_window_server_start_stop(window_server):
    server, controller = window_server
    events = []
    server.activity.listeners.append(events.append)
    assert not server.running and server.clients() == [] and instances.list_instances() == []
    http = server.start(0)
    token = server.token
    (instance,) = instances.list_instances()
    assert instance["url"] == server.url == http.url and instance["token"] == token

    async def session(url):
        async with _client(url, token) as client:
            assert not (await client.call_tool("player_get", {})).is_error
            assert not (await client.call_tool("player_seek", {"frame": 3})).is_error
            return server.clients()

    clients = asyncio.run(session(server.url))
    assert len(clients) == 1 and clients[0]["name"] and clients[0]["calls"] == 2
    called = [(event["operation"], event["mutates"]) for event in events if event["kind"] == "called"]
    assert called == [("player.get", False), ("player.seek", True)]

    port = server.port
    server.stop()
    assert not server.running and server.url is None and instances.list_instances() == []
    with pytest.raises(Exception):
        asyncio.run(session(f"http://127.0.0.1:{port}/mcp"))
    # Started again on the same port, with the same token: a configured client keeps working
    server.start(port, fallback=False)
    assert server.port == port and server.token == token
    asyncio.run(session(server.url))
    # Another port: the server moves
    server.start(0)
    assert server.running


def test_window_server_port_taken(window_server, tmp_path):
    server, _ = window_server
    server.start(0)
    owner = OwnerThread()
    other = WindowServer(owner.submit(lambda: StudioController(
        "IE4", Preferences(str(tmp_path / "other.ini")), call_on_owner=owner)).result(), owner.submit)
    try:
        with pytest.raises(OSError):
            other.start(server.port, fallback=False)
        assert not other.running
        assert other.start(server.port).port != server.port, "fallback: another free port"
    finally:
        other.stop()
        owner.stop()


# The window: Options > MCP server and Options > Editing

@pytest.fixture
def window(tmp_path, monkeypatch):
    from PySide6 import QtWidgets
    if QtWidgets.QApplication.instance() is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from gui import viewer
    monkeypatch.setattr(viewer, "Preferences", lambda: Preferences(str(tmp_path / "studio_render.ini")))
    monkeypatch.setattr(viewer.MainWindow, "_render_next_thumbnail", lambda self, force=False: None)
    window = viewer.MainWindow(argparse.Namespace(files=[], engine="IE4"))
    yield window, app
    window.stop_mcp()
    window.close()


def _pump(app, until, timeout=30):
    deadline = time.monotonic() + timeout
    while not until():
        assert time.monotonic() < deadline, "timed out"
        app.processEvents()
        time.sleep(0.01)


def test_window_option_starts_and_stops_the_server(window):
    window, app = window
    window.set_mcp_port(18765)
    assert window.preferences.mcp_port == 18765
    window.set_mcp_enabled(True)
    server = window.mcp_server
    assert server.running and window.preferences.mcp_enabled
    assert not window.mcp_indicator.isHidden() and "MCP" in window.mcp_indicator.text()
    assert instances.list_instances()[0]["port"] == server.port

    window.show_mcp_dialog()
    dialog = window._mcp_dialog
    assert dialog.enabled.isChecked() and dialog.state.text() == f"Serving on {server.url}"
    dialog.transport.setCurrentIndex(1)
    assert json.loads(dialog.config.toPlainText())["mcpServers"]["studio_render"]["url"] == server.url

    results = {}

    def agent():
        async def session():
            async with _client(server.url, server.token) as client:
                await client.call_tool("project_info", {})
                for value in (False, True, False):
                    await client.call_tool("preferences_set", {"key": "squirrel", "value": value})
                results["clients"] = server.clients()
        asyncio.run(session())
        results["done"] = True

    thread = threading.Thread(target=agent)
    thread.start()
    _pump(app, lambda: results.get("done"))
    thread.join()
    _pump(app, lambda: "Agent connected" in window.mcp_indicator.text() or not server.clients())
    assert results["clients"] and results["clients"][0]["calls"] == 4
    assert not window.squirrel_action.isChecked(), "the window follows a preference an agent changed"
    assert "preferences.set" in window.toast.text()
    _pump(app, lambda: "changes" in window.toast.text(), timeout=5)
    assert "<b style='color:#4cc2ff'>2</b> changes" in window.toast.text(), "the burst in one toast"

    window.set_mcp_enabled(False)
    assert not server.running and not window.preferences.mcp_enabled
    assert window.mcp_indicator.isHidden() and instances.list_instances() == []
    dialog.refresh()
    assert not dialog.enabled.isChecked() and dialog.state.text() == "Stopped"


def test_window_editing_options_go_through_the_controller(window):
    window, _ = window
    changed = []
    window.controller.preferences_changed.connect(changed.append)
    window.compression_actions["LZ10"].trigger()
    assert window.preferences.compression == "LZ10" and changed == ["compression"]
    window.best_pixel_action.trigger()
    assert window.preferences.best_pixel_format is False and changed[-1] == "best_pixel_format"
    # An agent's change shows in the menu
    window.controller.preferences_set("compression", "RLE")
    assert window.compression_actions["RLE"].isChecked()
    window.controller.preferences_set("best_pixel_format", True)
    assert window.best_pixel_action.isChecked()
    # The options that used to write the .ini directly
    window.shot_clipboard.trigger()
    assert window.preferences.screenshot == "clipboard" and changed[-1] == "screenshot"
    window.squirrel_action.trigger()
    assert window.preferences.squirrel is False and changed[-1] == "squirrel"
    assert Preferences(window.preferences.path).compression == "RLE", "written to the .ini"


def test_window_home_project_goes_through_the_controller(window, tmp_path, monkeypatch):
    window, _ = window
    changed = []
    window.controller.preferences_changed.connect(changed.append)
    home = tmp_path / "home.srp"
    home.write_bytes(b"")
    window.set_home_project(str(home))
    assert window.preferences.home_project == str(home) and window.preferences.home_enabled
    assert changed == ["home_project", "home_enabled"]
    # A missing .srp is refused as preferences.set refuses it (FILE_NOT_FOUND), with a warning
    from gui import viewer
    warnings = []
    monkeypatch.setattr(viewer.QtWidgets.QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    window.set_home_project(str(tmp_path / "missing.srp"))
    assert window.preferences.home_project == str(home) and "does not exist" in warnings[0]
    window.set_home_project("")
    assert window.preferences.home_project == ""
