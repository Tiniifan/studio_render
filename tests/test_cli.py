"""The console (console/cli.py): the parser generated from the registry, the targets (--project, sessions, --attach), the
JSON output and the exit codes, run, help --json, and the stdio MCP proxy (mcp) through the SDK client."""
import asyncio
import io
import json
import os
import subprocess
import sys
import threading
from typing import Literal

import pytest
from mcp import Client, StdioServerParameters
from PIL import Image

from console import cli
import ops
from conftest import ROOT, require_engine
from core.controller import StudioController
from ops.registry import operation
from core.preferences import Preferences
from studio_mcp import instances
from studio_mcp.dispatch import OwnerThread
from studio_mcp.server import HttpServer, build_server
from test_registry import _counting_registry

CLI = os.path.join(ROOT, "console", "cli.py")


@pytest.fixture(autouse=True)
def instances_folder(tmp_path, monkeypatch):
    """The instance files of the test, not those of the windows and sessions of the user."""
    folder = tmp_path / "instances"
    monkeypatch.setenv("STUDIO_RENDER_INSTANCES", str(folder))
    return folder


def _console(registry=None, **keywords):
    stdout, stderr = io.StringIO(), io.StringIO()
    return cli.Console(registry, stdout=stdout, stderr=stderr, **keywords), stdout, stderr


def _run(argv, registry=None, output="json"):
    """(exit code, stdout, stderr) of a command run in this process."""
    console, stdout, stderr = _console(registry, output=output)
    try:
        code = console.execute(argv)
    finally:
        console.close()
    return code, stdout.getvalue(), stderr.getvalue()


def _json_out(argv, registry=None):
    code, out, err = _run(argv, registry)
    assert code == 0, err
    return json.loads(out)


def _json_error(argv, expected_exit, registry=None):
    code, out, err = _run(argv, registry)
    assert code == expected_exit, (out, err)
    assert out == ""
    data = json.loads(err)
    assert set(data) == {"code", "message", "details"}
    return data


def _cli(*args, timeout=180):
    """A command in a process of its own: (exit code, stdout, stderr)."""
    process = subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, encoding="utf-8",
                             cwd=ROOT, timeout=timeout, env=dict(os.environ))
    return process.returncode, process.stdout, process.stderr


def _touch_registry():
    """The registry with test.touch: a mutating operation that changes the project."""
    registry = ops.REGISTRY.copy()

    def touch(ctl, label: str = "x") -> dict:
        """Marks the project changed.

        Args:
            label: anything.
        """
        ctl.project.dirty = True
        return {"label": label}

    operation("test.touch", mutates=True, registry=registry)(touch)
    return registry


@pytest.fixture
def srp(tmp_path):
    """An empty saved project (IE4)."""
    require_engine("IE4")
    controller = StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))
    controller.project.dirty = True
    path = str(tmp_path / "a.srp")
    controller.save_project(path)
    return path


# The parser

def test_parser_has_every_operation():
    parser = cli.build_parser()
    for op in ops.REGISTRY.list():
        domain, verb = cli.command_words(op)
        argv = [domain, verb]
        for param in op.params:
            kind, spec = cli.argument_spec(param.annotation)
            if param.required and kind == "value":
                argv.append(f"--{param.name.replace('_', '-')}={spec.get('choices', ['1'])[0]}")
        ns = parser.parse_args(argv)
        assert ns._operation == op.name
    commands = {entry["command"]: entry for entry in cli.catalog()["commands"]}
    assert set(commands) == {cli.command_of(op) for op in ops.REGISTRY.list()}
    assert commands["render frame"]["image"] and not commands["player get"]["image"]


def _sample(ctl, name: str, count: int = 2, mode: str | None = None, flag: bool = True, scale: float = 1.0,
            kind: Literal["a", "b"] = "a", items: list[int] | None = None, extra: dict | None = None) -> dict:
    """Does a sample thing.

    Args:
        name: the name.
        count: how many.
        mode: a mode.
        flag: a flag.
        scale: a factor.
        kind: a or b.
        items: numbers.
        extra: anything.
    """
    return {}


def test_parser_types_and_positional():
    registry = ops.Registry()
    operation("sample.do_it", registry=registry)(_sample)
    op = registry.get("sample.do_it")
    assert cli.positional_param(op).name == "name"
    assert cli.positional_param(ops.REGISTRY.get("player.seek")) is None          # first parameter: an int
    assert cli.positional_param(ops.REGISTRY.get("project.save")).name == "path"   # str | None
    parser = cli.build_parser(registry)

    def arguments(*words):
        return cli.operation_arguments(op, parser.parse_args(list(words)))

    assert arguments("sample", "do-it", "x") == {"name": "x"}                     # only what is given
    assert arguments("sample", "do_it", "--name", "x") == {"name": "x"}           # the alias with "_"
    assert arguments("sample", "do-it", "x", "--count", "3", "--no-flag", "--scale", "0.5", "--kind", "b",
                     "--items", "1", "2", "--extra", '{"a": 1}', "--mode", "m") == {
        "name": "x", "count": 3, "flag": False, "scale": 0.5, "kind": "b", "items": [1, 2], "extra": {"a": 1},
        "mode": "m"}
    assert arguments("sample", "do-it", "--args", '{"name": "j", "count": 9}', "--count", "4") == {
        "name": "j", "count": 4}
    for words in (["sample", "do-it"], ["sample", "do-it", "x", "--name", "y"], ["sample", "do-it", "x", "--count",
                                                                                   "z"],
                  ["sample", "do-it", "x", "--kind", "c"]):
        with pytest.raises(cli.CliError) as caught:
            arguments(*words)
        assert caught.value.code == "USAGE"


def test_help_json_and_docs_without_target():
    data = _json_out(["help", "--json"])
    assert data["program"] == "studio_render_cli" and data["exit_codes"]["4"]
    seek = next(entry for entry in data["commands"] if entry["command"] == "player seek")
    assert seek["name"] == "player.seek" and seek["mutates"]
    assert [param["option"] for param in seek["params"]][:2] == ["--frame", "--timecode"]
    opened = next(entry for entry in data["commands"] if entry["command"] == "project open")
    assert opened["params"][0]["positional"] and "--no-discard-changes" in opened["params"][1]["option"]
    assert _json_out(["help", "player", "seek", "--json"])["name"] == "player.seek"
    code, out, _ = _run(["help", "player", "seek"], output="human")
    assert code == 0
    # Standalone operations run without a target
    assert "guide" in [topic["topic"] for topic in _json_out(["docs", "list"])["topics"]]
    assert _json_out(["docs", "read", "guide"])["text"].startswith("# studio_render")
    assert _json_error(["docs", "read", "nothing"], 3)["code"] == "DOC_NOT_FOUND"


def test_headless_builtin(tmp_path):
    """headless is a built-in command with a contract of its own (JSON lines, see test_headless.py): listed in the
    catalog, its help is its parser's, it does not run inside a script, and it needs no target."""
    data = _json_out(["help", "--json"])
    assert "headless" in [entry["command"] for entry in data["builtins"]]
    code, out, _ = _run(["help", "headless"], output="human")
    assert code == 0 and "--capabilities" in out and "frames" in out
    script = tmp_path / "steps.txt"
    script.write_text("headless --capabilities\n", encoding="utf-8")
    assert _json_error(["run", str(script)], 2)["code"] == "USAGE"
    done = subprocess.run([sys.executable, CLI, "--json", "headless", "--capabilities"], capture_output=True,
                          cwd=ROOT, timeout=120)
    assert done.returncode == 0 and json.loads(done.stdout)["operations"] == ["frames", "mp4"]


def test_preferences_in_the_console(tmp_path, monkeypatch):
    """preferences set/get are standalone: the console changes the .ini without a project (here a file of the test)."""
    from core import controller as controller_module
    path = str(tmp_path / "studio_render.ini")
    monkeypatch.setattr(controller_module, "Preferences", lambda: Preferences(path))
    assert _json_out(["preferences", "set", "--key", "mcp_port", "--value", "9100"])["mcp_port"] == 9100
    assert _json_out(["preferences", "set", "--key", "mcp_enabled", "--value", "true"])["mcp_enabled"] is True
    assert _json_out(["preferences", "set", "--key", "compression", "--value", "LZ10"])["compression"] == "LZ10"
    data = _json_out(["preferences", "get"])
    assert (data["mcp_port"], data["mcp_enabled"], data["compression"]) == (9100, True, "LZ10")
    assert Preferences(path).mcp_port == 9100
    error = _json_error(["preferences", "set", "--key", "mcp_port", "--value", "80"], 2)
    assert error["code"] == "INVALID_ARGUMENT" and error["details"]["minimum"] == 1024


def test_no_target_and_usage_errors():
    data = _json_error(["project", "info"], 2)
    assert data["code"] == "NO_TARGET" and data["details"]["instances"] == []
    assert _json_error(["player", "seek", "--frame", "x"], 2)["code"] == "USAGE"
    assert _json_error(["no-such-command"], 2)["code"] == "USAGE"
    assert _json_error(["--session", "a", "--attach", "project", "info"], 2)["code"] == "USAGE"
    assert _json_error(["--dry-run", "project", "info"], 2)["code"] == "USAGE"
    assert _json_error(["--session", "nope", "project", "info"], 3)["code"] == "SESSION_NOT_FOUND"
    assert _json_error(["--attach", "project", "info"], 3)["code"] == "WINDOW_NOT_FOUND"
    code, _, err = _run(["project", "info"], output="human")
    assert code == 2 and err.startswith("error NO_TARGET:")


# --project: one command in this process

def test_project_one_shot(srp, tmp_path):
    registry = _touch_registry()
    info = _json_out(["--project", srp, "project", "info"], registry)
    assert instances.same_file(info["path"], srp) and info["engine"] == "IE4"

    def touched():
        return os.stat(srp).st_mtime != 0

    # A command that changes the project saves it; --dry-run does not; a read only command does not
    os.utime(srp, (0, 0))
    _json_out(["--project", srp, "--dry-run", "test", "touch"], registry)
    assert not touched()
    _json_out(["--project", srp, "player", "get"], registry)
    assert not touched()
    assert _json_out(["test", "touch", "--label", "y", "--project", srp], registry) == {"label": "y"}
    assert touched()
    other = str(tmp_path / "b.srp")
    _json_out(["--project", srp, "--save-as", other, "player", "get"], registry)
    assert os.path.isfile(other)

    out = str(tmp_path / "frame.png")
    data = _json_out(["--project", srp, "render", "frame", "--width", "64", "--height", "40", "--out", out])
    assert data["path"] == out and data["width"] == 64 and Image.open(out).size == (64, 40)
    data = _json_out(["--project", srp, "render", "frame", "--width", "32", "--height", "20"])
    assert os.path.isfile(data["path"])
    os.remove(data["path"])

    assert _json_error(["--project", str(tmp_path / "none.srp"), "project", "info"], 3)["code"] == "FILE_NOT_FOUND"
    assert _json_error(["--project", srp, "job", "status", "job-9"], 3)["code"] == "JOB_NOT_FOUND"
    assert _json_error(["--project", srp, "player", "seek"], 2)["code"] == "INVALID_ARGUMENT"


def test_asset_preview_in_the_console(fixtures, tmp_path):
    """asset preview / preview-info / preview-sheet / preview-video on a project holding an effect and a picture."""
    from core import model
    engine = require_engine(fixtures.engine)
    controller = StudioController(engine, Preferences(str(tmp_path / "studio_render.ini")))
    try:
        controller.import_files([fixtures.path("effect")])
    finally:
        model.shutdown_pool()
    stream = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(stream, "PNG")
    controller.import_bytes("card.png", stream.getvalue())
    path = str(tmp_path / "effect.srp")
    controller.save_project(path)

    info = _json_out(["--project", path, "asset", "preview-info", "ega0001.xc"])
    assert info["last_frame"] == 234 and info["splits"] == []
    out = str(tmp_path / "alone.png")
    data = _json_out(["--project", path, "asset", "preview", "ega0001.xc", "--frame", "0", "--width", "64",
                      "--height", "40", "--yaw", "45", "--target", "0", "0", "0", "--no-outlines", "--out", out])
    assert data["path"] == out and Image.open(out).size == (64, 40) and data["camera"]["yaw"] == 45
    data = _json_out(["--project", path, "asset", "preview-sheet", "ega0001.xc", "--frames", "0", "300",
                      "--width", "32", "--height", "20"])
    assert data["frames"] == [0, 234] and data["warnings"] and os.path.isfile(data["path"])
    video = str(tmp_path / "alone.mp4")
    data = _json_out(["--project", path, "asset", "preview-video", "ega0001.xc", "--dest", video, "--end", "2",
                      "--width", "32", "--height", "20"])
    assert data["status"] == "done" and data["result"]["path"] == video and os.path.isfile(video)
    error = _json_error(["--project", path, "asset", "preview", "card.png"], 3)
    assert error["code"] == "NOTHING_TO_RENDER" and error["details"]["kind"] == "image"


def test_run_script(srp, tmp_path):
    script = tmp_path / "commands.txt"
    script.write_text("# a comment\nplayer get\n\nplayer seek --frame 0\njob status job-9\nplayer get\n",
                      encoding="utf-8")
    code, out, err = _run(["run", str(script), "--project", srp])
    assert code == 3
    assert len(out.splitlines()) == 2 and json.loads(err)["code"] == "JOB_NOT_FOUND"
    code, out, err = _run(["run", str(script), "--project", srp, "--keep-going"])
    assert code == 3 and len(out.splitlines()) == 3
    assert _run(["run", str(tmp_path / "missing.txt")])[0] == 3


# --attach: the window's server (here in this process, with a controller without a window)

@pytest.fixture
def window(tmp_path, srp):
    """A window instance: an HttpServer of a controller with srp open; the registry has test.count."""
    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                       call_on_owner=owner)).result()
    owner.submit(controller.open_project, srp).result()
    release = threading.Event()
    release.set()
    http = HttpServer(build_server(controller, owner.submit, _counting_registry(release)), port=0).start()
    instances.write_instance(instances.WINDOW, "window-test", http, srp)
    yield http, controller
    instances.remove_instance()
    http.stop()
    owner.stop()


def test_attach(window, srp):
    http, controller = window
    info = _json_out(["--attach", "project", "info"])
    assert instances.same_file(info["path"], srp)
    assert _json_out(["player", "seek", "--frame", "0", "--attach"])["frame"] == 0
    assert _json_out(["--window", "window-test", "player", "get"])["fps"] == 30
    assert _json_error(["--attach", "job", "status", "job-9"], 3)["code"] == "JOB_NOT_FOUND"
    data = _json_error(["--project", srp, "project", "info"], 3)
    assert data["code"] == "PROJECT_OPEN_IN_GUI" and data["details"]["window"]["name"] == "window-test"
    assert "token" not in json.dumps(data)
    data = _json_error(["project", "info"], 2)
    assert data["code"] == "NO_TARGET" and data["details"]["instances"][0]["kind"] == "window"
    listed = _json_out(["session", "list"])
    assert [each["name"] for each in listed["instances"]] == ["window-test"] and listed["last_session"] is None


def test_mcp_proxy(window):
    """console/cli.py mcp (no target, one window runs): a transparent proxy of its tools, resources and progress."""
    params = StdioServerParameters(command=sys.executable, args=[CLI, "mcp"], cwd=ROOT, env=dict(os.environ))

    async def session():
        async with Client(params, read_timeout_seconds=120) as client:
            assert "studio_render" in client.instructions
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert tools == {op.tool_name for op in ops.REGISTRY.list()} | {"test_count"}
            seen = []

            async def progress(done, total, message):
                seen.append((done, total, message))

            result = await client.call_tool("test_count", {"steps": 3}, progress_callback=progress)
            assert not result.is_error and result.structured_content["result"] == {"counted": 3}
            assert seen and seen[-1] == (3.0, 3.0, "counted")
            result = await client.call_tool("job_status", {"job_id": "job-99"})
            assert result.is_error and result.structured_content["code"] == "JOB_NOT_FOUND"
            document = await client.read_resource("studio-render://player")
            assert json.loads(document.contents[0].text)["fps"] == 30

    asyncio.run(session())


def test_mcp_headless():
    params = StdioServerParameters(command=sys.executable, args=[CLI, "mcp", "--headless"], cwd=ROOT,
                                   env=dict(os.environ))

    async def session():
        async with Client(params, read_timeout_seconds=120) as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert tools == {op.tool_name for op in ops.REGISTRY.list()}
            assert not (await client.call_tool("player_get", {})).is_error

    asyncio.run(session())


# Sessions: detached processes

def test_session_lifecycle(srp, tmp_path):
    try:
        code, out, err = _cli("session", "start", "--project", srp, "--name", "t1")
        assert code == 0, err
        started = json.loads(out)
        assert started["name"] == "t1" and instances.same_file(started["project"], srp) and "token" not in started
        code, _, err = _cli("session", "start", "--name", "t1")
        assert code == 3 and json.loads(err)["code"] == "SESSION_EXISTS"
        code, out, err = _cli("session", "start", "--name", "t2")
        assert code == 0, err

        assert _json_out(["--session", "t1", "project", "info"])["unsaved_changes"] is False
        assert _json_out(["--session", "last", "project", "info"])["path"] is None          # t2: untitled
        assert _json_out(["--session", "t1", "player", "seek", "--frame", "0"])["frame"] == 0
        assert _json_error(["--project", srp, "project", "info"], 3)["code"] == "PROJECT_OPEN_IN_SESSION"
        listed = _json_out(["session", "list"])
        assert [each["name"] for each in listed["instances"]] == ["t1", "t2"] and listed["last_session"] == "t2"

        # Save as: the instance file follows the project
        other = str(tmp_path / "c.srp")
        _json_out(["--session", "t2", "project", "save", other])
        assert instances.same_file(_json_out(["session", "list"])["instances"][1]["project"], other)

        code, out, err = _cli("session", "stop", "t1")
        assert code == 0, err
        assert json.loads(out)["stopped"][0]["name"] == "t1"
        assert [each["name"] for each in _json_out(["session", "list"])["instances"]] == ["t2"]
    finally:
        _cli("session", "stop", "--all", "--discard-changes", "--kill")
    assert _json_out(["session", "list"])["instances"] == []


def test_session_start_errors(tmp_path):
    code, _, err = _cli("session", "start", "--project", str(tmp_path / "none.srp"))
    assert code == 3 and json.loads(err)["code"] == "FILE_NOT_FOUND"
    bad = tmp_path / "bad.srp"
    bad.write_text("not json", encoding="utf-8")
    code, _, err = _cli("session", "start", "--project", str(bad))
    assert code == 3 and json.loads(err)["code"] == "PROJECT_INVALID"
    assert _json_out(["session", "list"])["instances"] == []


def test_new_operations_in_the_console(srp, tmp_path):
    """A few operations of every kind through the console: standalone, image, list and JSON parameters."""
    assert _json_out(["text", "check", "Ab"])["drawable"] is True              # standalone: no target
    assert "### layer_place" in _json_out(["docs", "read", "operations"])["text"]
    picture = tmp_path / "card.png"
    Image.new("RGBA", (40, 20), (255, 0, 0, 255)).save(picture)
    report = _json_out(["--project", srp, "asset", "import", "--paths", str(picture)])
    assert report["added"] == ["card.png"]
    layer = _json_out(["--project", srp, "layer", "add", "--asset-path", "card.png", "--start", "0"])
    assert layer["start"] == 0
    layer = _json_out(["--project", srp, "layer", "place", "--asset-path", "card.png", "--anchor", "bottom_right",
                       "--margin", "10"])
    assert (layer["x"], layer["y"]) == (350, 210)
    camera = _json_out(["--project", srp, "camera", "set-pose", "--location", "0", "-10", "50", "--aim", "0", "10",
                         "0"])
    assert camera["mode"] == "free"
    out = tmp_path / "sheet.png"
    data = _json_out(["--project", srp, "render", "contact-sheet", "--frames", "0", "10", "--width", "40",
                      "--height", "24", "--out", str(out)])
    assert data["frames"] == [0, 10] and Image.open(out).size == (80, 24)
    assert _json_error(["--project", srp, "layer", "order", "--asset-path", "card.png"], 2)["code"] == \
        "INVALID_ARGUMENT"
    info = _json_out(["--project", srp, "project", "info"])
    assert info["layers"] == ["card.png"], "the --project target saved the changes"


def test_structural_edits_in_the_console(srp, fixtures, tmp_path):
    """A mesh duplicated, a texture added and a mesh renamed with --project (saved), then the errors and exit codes."""
    model_path = _json_out(["--project", srp, "asset", "import", "--paths", fixtures.path("model")])["added"][0]
    added = _json_out(["--project", srp, "mesh", "duplicate", model_path, "--mesh", "0", "--name", "copy_mesh"])
    assert added["committed"] and added["result"]["file"] == "001.prm"
    picture = tmp_path / "red.png"
    Image.new("RGBA", (16, 16), (255, 0, 0, 255)).save(picture)
    texture = _json_out(["--project", srp, "texture", "add", model_path, "--name", "red", "--png-path", str(picture),
                         "--wrap-s", "MIRROR"])
    assert texture["result"]["sampler"]["wrap_s"] == 3
    renamed = _json_out(["--project", srp, "mesh", "rename", model_path, "--mesh", "copy_mesh", "--name", "renamed"])
    assert renamed["result"]["name"] == "renamed"
    meshes = _json_out(["--project", srp, "mesh", "summary", model_path])["meshes"]
    assert [mesh["name"] for mesh in meshes][1:] == ["renamed"], "--project saved the edits"
    assert _json_error(["--project", srp, "mesh", "remove", model_path, "--mesh", "nothing"], 3)["code"] == \
        "EDIT_FAILED"
    assert _json_error(["--project", srp, "texture", "add", model_path, "--name", "x", "--wrap-s", "LOOP"], 2)[
        "code"] == "USAGE"
    assert _json_error(["--project", srp, "texture", "add", model_path, "--name", "x"], 2)["code"] == \
        "INVALID_ARGUMENT"


def test_session_stop_refused_when_unsaved(tmp_path):
    try:
        code, out, err = _cli("session", "start", "--name", "dirty")
        assert code == 0, err
        picture = tmp_path / "card.png"
        Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(picture)
        assert _json_out(["--session", "dirty", "asset", "import", "--paths", str(picture)])["added"] == ["card.png"]
        code, out, err = _cli("session", "stop", "dirty")
        assert code == 5 and json.loads(err)["code"] == "UNSAVED_CHANGES"
        assert [each["name"] for each in _json_out(["session", "list"])["instances"]] == ["dirty"]
        _json_out(["--session", "dirty", "project", "save", str(tmp_path / "dirty.srp")])
        code, out, err = _cli("session", "stop", "dirty")
        assert code == 0, err
    finally:
        _cli("session", "stop", "--all", "--discard-changes", "--kill")
    assert _json_out(["session", "list"])["instances"] == []
