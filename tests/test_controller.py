"""The controller (core/controller.py), headless: projects, assets, engines, jobs, signals and error codes."""
import io
import json
import os
import threading
import zipfile

import pytest
from PIL import Image

from core import assets
from core import eleven
from core import model
from core.controller import AssetsChange, ControllerError, Jobs, Signal, StudioController, bold, plain
from core.preferences import Preferences


def _png(width=40, height=20, color=(255, 0, 0, 255)):
    stream = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(stream, "PNG")
    return stream.getvalue()


class Events:
    """Everything the controller emits, in order: (signal name, args)."""

    NAMES = ("project_changed", "assets_changed", "engine_changed", "saving", "saved", "toast")

    def __init__(self, controller):
        self.items = []
        for name in self.NAMES:
            getattr(controller, name).connect(lambda *args, name=name: self.items.append((name, args)))

    def names(self):
        return [name for name, _ in self.items]

    def last(self, name):
        return next(args for event, args in reversed(self.items) if event == name)

    def clear(self):
        self.items.clear()


def _code(code, function, *args, **kwargs):
    with pytest.raises(ControllerError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    """The archives are read in worker processes (model.preload): they stop with the tests of this file."""
    yield
    model.shutdown_pool()


@pytest.fixture
def preferences(tmp_path):
    return Preferences(str(tmp_path / "studio_render.ini"))


@pytest.fixture
def controller(preferences):
    return StudioController("IE4", preferences)


@pytest.fixture
def events(controller):
    return Events(controller)


# Signals, errors, toasts


def test_signal():
    signal, calls = Signal(), []
    first = calls.append
    signal.connect(first)
    signal.connect(first)
    signal.connect(lambda value: calls.append(value * 2))
    signal.emit(3)
    assert calls == [3, 6]
    signal.disconnect(first)
    signal.emit(1)
    assert calls == [3, 6, 2]


def test_error_json():
    error = ControllerError("ENGINE_NOT_INSTALLED", "IE5 is not installed.", engine="IE5")
    assert str(error) == "IE5 is not installed."
    assert error.to_json() == {"code": "ENGINE_NOT_INSTALLED", "message": "IE5 is not installed.", "engine": "IE5"}


def test_toast_markup():
    text = f"{bold('a<b>.xc')} replaced<br>{bold('c.xc')}"
    assert text == "<b>a&lt;b&gt;.xc</b> replaced<br><b>c.xc</b>"
    assert plain(text) == "a<b>.xc replaced\nc.xc"


# Jobs


def test_job_background_with_owner_part():
    owner_calls = []
    jobs = Jobs(lambda fn: (owner_calls.append(threading.current_thread()), fn()))
    ready = threading.Event()

    def work(job):
        ready.wait(5)
        job.set_progress(1, 2, "half")
        return 21

    job = jobs.run("test", "Testing", work, finish=lambda value: value * 2)
    assert job.status == "running" and not job.finished
    assert job.to_json()["status"] == "running"
    ready.set()
    assert job.wait(5)
    assert (job.status, job.result, job.done, job.total, job.message) == ("done", 42, 1, 2, "half")
    assert owner_calls and owner_calls[0] is not threading.main_thread(), "headless: the owner part runs on the worker"
    assert jobs.get(job.id) is job
    assert job.to_json()["result"] == 42


def test_job_failure_and_inline():
    jobs = Jobs(lambda fn: fn())

    def fail(job):
        raise ValueError("broken")

    job = jobs.run("test", "Failing", fail)
    assert job.wait(5)
    assert job.status == "failed" and job.error == "broken" and isinstance(job.exception, ValueError)
    assert job.to_json()["error"] == "broken"

    thread = []
    inline = jobs.run("test", "Inline", lambda job: thread.append(threading.current_thread()) or 1,
                      finish=lambda value: value + 1, background=False)
    assert inline.finished and inline.result == 2 and thread == [threading.current_thread()]

    failing_finish = jobs.run("test", "Owner fails", lambda job: 1, finish=lambda value: 1 / 0, background=False)
    assert failing_finish.status == "failed"

    _code("JOB_NOT_FOUND", jobs.get, "job-999")
    assert {job.id, inline.id, failing_finish.id} <= {j.id for j in jobs.list()}


def test_job_wait_timeout_and_queued_owner():
    queued = []
    jobs = Jobs(queued.append)       # the owner part waits until the owner runs it, as with a queued Qt call
    job = jobs.run("test", "Queued", lambda job: 5, finish=lambda value: value + 1)
    assert not job.wait(0.5) and job.status == "running"
    for _ in range(50):
        if queued:
            break
        threading.Event().wait(0.05)
    queued.pop()()
    assert job.wait(1) and job.result == 6


def test_jobs_keep_the_last_ones():
    jobs = Jobs(lambda fn: fn())
    for _ in range(Jobs.KEEP + 10):
        jobs.run("test", "Inline", lambda job: None, background=False)
    assert len(jobs.list()) <= Jobs.KEEP + 1


def test_controller_jobs(controller):
    job = controller.jobs.run("test", "Inline", lambda job: "ok", background=False)
    assert controller.job_status(job.id)["result"] == "ok"
    assert controller.job_wait(job.id, timeout=1)["status"] == "done"
    _code("JOB_NOT_FOUND", controller.job_status, "nope")


# Projects and assets without game data (pictures)


def test_new_project(controller, events):
    info = controller.project_info()
    assert info["name"] == "Untitled" and info["path"] is None and info["engine"] == "IE4"
    assert not info["unsaved_changes"] and info["assets"] == []

    controller.import_bytes("red.png", _png())
    assert controller.has_unsaved_changes()
    _code("UNSAVED_CHANGES", controller.new_project)
    _code("ENGINE_UNKNOWN", controller.new_project, engine="NO_SUCH", discard_changes=True)
    events.clear()
    info = controller.new_project(discard_changes=True)
    assert info["assets"] == [] and info["engine"] == "IE4"
    assert events.names() == ["project_changed"] and events.last("project_changed")[0] is controller.project
    controller.new_project(engine="IE5")
    assert controller.project.engine_id == "IE5"


def test_import_bytes_and_queries(controller, events):
    result = controller.import_bytes("red.png", _png())
    assert result["added"] == ["red.png"]
    assert result["failed"] == result["refused"] == result["not_taken"] == []
    change = events.last("assets_changed")[0]
    assert isinstance(change, AssetsChange) and change.reason == "import" and change.release
    assert [a.name for a in change.added] == ["red.png"]

    summary, = controller.asset_list()
    assert summary["path"] == "red.png" and summary["kind"] == assets.IMAGE and summary["picture"]
    assert summary["can_remove"] and summary["can_rename"]
    assert controller.asset_list(kind=assets.MODEL) == []
    details = controller.asset_get("red.png")
    assert details["image_size"] == [40, 20] and details["size"] == len(_png())
    json.dumps(details)
    json.dumps(controller.project_info())
    _code("ASSET_NOT_FOUND", controller.asset_get, "missing.png")


def test_import_files_report(controller, tmp_path):
    good = tmp_path / "blue.png"
    good.write_bytes(_png(color=(0, 0, 255, 255)))
    text = tmp_path / "notes.txt"
    text.write_bytes(b"not an archive")
    script = tmp_path / "scene.nut"
    script.write_bytes(b"function main() {}\n")
    result = controller.import_files([str(good), str(text), str(tmp_path / "gone.png"), str(script)])
    assert result["added"] == ["blue.png", "scene.nut"]
    assert len(result["failed"]) == 2
    assert result["failed"][0].startswith("notes.txt") and result["failed"][1].startswith("gone.png")
    script_asset = controller.project.find("scene.nut")
    assert script_asset.source_path == str(script)
    assert controller.project_info()["reference_script"] == "scene.nut"

    controller.preferences.squirrel = False
    result = controller.import_files([str(script)])
    assert result["refused"] == ["scene.nut"] and result["added"] == []


def test_rename_visible_reference(controller, events):
    controller.import_bytes("red.png", _png())
    controller.import_bytes("one.nut", b"function main() {}\n")
    controller.import_bytes("two.nut", b"function main() {}\n")

    summary = controller.rename_asset("red.png", "green.png")
    assert summary["path"] == "green.png" and events.last("assets_changed")[0].reason == "rename"
    _code("INVALID_NAME", controller.rename_asset, "green.png", "bad/name.png")
    _code("INVALID_NAME", controller.rename_asset, "green.png", "one.nut")
    controller.project.find("green.png").lock = assets.LOCKED
    _code("LOCKED_ASSET", controller.rename_asset, "green.png", "other.png")
    controller.project.find("green.png").lock = None

    assert controller.set_visible("green.png", False)["visible"] is False
    assert events.last("assets_changed")[0].reason == "visible"
    assert controller.set_visible("green.png", True)["visible"] is True

    assert controller.project_info()["reference_script"] == "one.nut"
    assert controller.set_reference_script("two.nut")["reference_script"] == "two.nut"
    assert events.last("assets_changed")[0].reason == "reference"
    _code("NOT_A_SCRIPT", controller.set_reference_script, "green.png")


def test_remove_asset(controller, events):
    controller.import_bytes("red.png", _png())
    controller.project.find("red.png").lock = assets.REPLACE_ONLY
    _code("LOCKED_ASSET", controller.remove_asset, "red.png")
    controller.project.find("red.png").lock = None
    events.clear()
    assert controller.remove_asset("red.png") == {"removed": "red.png"}
    assert events.names() == ["assets_changed", "toast"]
    change = events.last("assets_changed")[0]
    assert change.reason == "remove" and change.release and [a.name for a in change.removed] == ["red.png"]
    assert "removed from the assets" in plain(events.last("toast")[0])
    assert controller.asset_list() == []
    _code("ASSET_NOT_FOUND", controller.remove_asset, "red.png")


def test_replace_asset(controller, events, tmp_path):
    controller.import_bytes("red.png", _png())
    replacement = tmp_path / "wide.png"
    replacement.write_bytes(_png(80, 20, (0, 255, 0, 255)))

    _code("INVALID_ARGUMENT", controller.replace_asset, "red.png")
    _code("INVALID_ARGUMENT", controller.replace_asset, "red.png", source_path=str(replacement), data=b"x")
    _code("READ_FAILED", controller.replace_asset, "red.png", source_path=str(tmp_path / "gone.png"))
    _code("UNSUPPORTED_FILE", controller.replace_asset, "red.png", data=b"nothing", name="thing.bin")
    controller.preferences.squirrel = False
    _code("SCRIPTS_DISABLED", controller.replace_asset, "red.png", data=b"", name="a.nut")
    controller.preferences.squirrel = True

    result = controller.replace_asset("red.png", source_path=str(replacement))
    assert result["asset"]["path"] == "wide.png" and result["lost"] == [] and result["warning"] is None
    new = controller.project.find("wide.png")
    assert new.image.shape[:2] == (20, 80) and new.source_path == os.path.abspath(str(replacement))
    change = events.last("assets_changed")[0]
    assert change.reason == "replace" and change.select is new and [a.name for a in change.removed] == ["red.png"]

    result = controller.replace_asset("wide.png", data=_png(10, 10))
    assert result["asset"]["path"] == "wide.png" and controller.project.find("wide.png").source_path is None

    controller.project.find("wide.png").lock = assets.LOCKED
    _code("LOCKED_ASSET", controller.replace_asset, "wide.png", data=_png())


def test_export_asset(controller, tmp_path):
    data = _png()
    controller.import_bytes("red.png", data)
    result = controller.export_asset_native("red.png", str(tmp_path))
    assert result["path"] == str(tmp_path / "red.png") and result["size"] == len(data)
    assert (tmp_path / "red.png").read_bytes() == data
    _code("FILE_EXISTS", controller.export_asset_native, "red.png", str(tmp_path / "red.png"))
    assert controller.export_asset_native("red.png", str(tmp_path / "red.png"), overwrite=True)["size"] == len(data)
    _code("EXPORT_FAILED", controller.export_asset_native, "red.png", str(tmp_path / "no_folder" / "red.png"))
    _code("ASSET_NOT_FOUND", controller.export_asset_native, "nope.png", str(tmp_path))


def test_save_project(controller, events, tmp_path):
    _code("PATH_REQUIRED", controller.save_project)
    controller.import_bytes("red.png", _png())
    events.clear()
    info = controller.save_project(str(tmp_path / "pictures"))
    path = str(tmp_path / "pictures.srp")
    assert info["path"] == path and not info["dirty"] and os.path.isfile(path)
    assert events.names() == ["saving", "saved", "toast"] and events.last("saved") == (path,)
    controller.rename_asset("red.png", "blue.png")
    assert controller.save_project()["path"] == path, "saved again at its own path"
    other = tmp_path / "other.srp"
    other.write_bytes(b"")
    _code("FILE_EXISTS", controller.save_project, str(other), overwrite=False)
    controller.save_project(path, overwrite=False)
    _code("SAVE_FAILED", controller.save_project, str(tmp_path / "no_folder" / "x.srp"))


def _write_srp(path, data):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(data))


def test_open_errors(controller, tmp_path):
    bad = tmp_path / "bad.srp"
    bad.write_bytes(b"not a zip")
    _code("PROJECT_INVALID", controller.open_project, str(bad))
    missing = tmp_path / "missing_engine.srp"
    _write_srp(missing, {"format": "studio_render project", "version": "1.0.0", "engine": "NO_SUCH", "assets": []})
    error = _code("ENGINE_MISSING", controller.open_project, str(missing))
    assert error.details["engine"] == "NO_SUCH"

    controller.import_bytes("red.png", _png())
    _code("UNSAVED_CHANGES", controller.open_project, str(bad))


def test_open_not_installed(controller, tmp_path, monkeypatch):
    path = tmp_path / "ie5.srp"
    _write_srp(path, {"format": "studio_render project", "version": "1.0.0", "engine": "IE5", "assets": []})
    installed = []
    monkeypatch.setattr(eleven, "engine_state", lambda engine_id: "ready" if installed else "not installed")
    monkeypatch.setattr(eleven, "install_game", lambda engine_id: installed.append(engine_id) or "1.0")
    error = _code("ENGINE_NOT_INSTALLED", controller.open_project, str(path))
    assert error.details["engine"] == "IE5" and not installed
    info = controller.open_project(str(path), install_engine=True)
    assert installed == ["IE5"] and info["engine"] == "IE5" and info["path"] == str(path)


def test_open_version(controller, engine, tmp_path):
    path = tmp_path / "future.srp"
    _write_srp(path, {"format": "studio_render project", "version": "999.0.0", "engine": engine, "assets": []})
    _code("PROJECT_VERSION", controller.open_project, str(path))


def test_save_and_open(controller, events, engine, tmp_path):
    controller.import_bytes("red.png", _png())
    controller.import_bytes("one.nut", b"function main() {}\n")
    path = str(tmp_path / "round.srp")
    controller.save_project(path)
    controller.new_project()
    events.clear()
    info = controller.open_project(path)
    assert info["path"] == path and info["assets"] == ["red.png", "one.nut"]
    assert info["reference_script"] == "one.nut" and not info["unsaved_changes"]
    assert events.names() == ["project_changed"]


# Engines


def test_engine_queries(controller):
    engines = controller.engine_list()
    ids = [engine["id"] for engine in engines]
    assert ids == [engine_id for engine_id, _ in eleven.game_engines()]
    composite = next(engine for engine in engines if engine["id"] == "IE4+IE5")
    assert composite["composite"] and composite["parts"] == ["IE4", "IE5"]
    for engine in engines:
        assert engine["state"] in ("ready", "not installed", "missing", "update available")
    assert next(engine for engine in engines if engine["current"])["id"] == "IE4"
    json.dumps(engines)
    assert {update["id"] for update in controller.engine_updates()} <= set(eleven.engine_ids())
    assert controller.preferred_engine() in ids


def test_engine_errors(controller, monkeypatch):
    _code("ENGINE_UNKNOWN", controller.set_engine, "NO_SUCH")
    _code("ENGINE_UNKNOWN", controller.install_engine, "NO_SUCH")
    _code("ENGINE_UNKNOWN", controller.update_engine, "NO_SUCH")
    monkeypatch.setattr(eleven, "engine_state", lambda engine_id: "missing")
    _code("ENGINE_MISSING", controller.set_engine, "IE5")
    _code("ENGINE_MISSING", controller.install_engine, "IE5")
    monkeypatch.setattr(eleven, "engine_state", lambda engine_id: "not installed")
    error = _code("ENGINE_NOT_INSTALLED", controller.set_engine, "IE5")
    assert error.details == {"engine": "IE5"}
    assert controller.project.engine_id == "IE4"


def test_install_and_set_engine(controller, events, monkeypatch):
    installed = set()
    monkeypatch.setattr(eleven, "engine_state", lambda engine_id: "ready" if engine_id in installed else "not installed")
    monkeypatch.setattr(eleven, "install_game", lambda engine_id: installed.add(engine_id) or "2.0")
    monkeypatch.setattr(eleven, "ensure_game", lambda engine_id, install_missing=False: engine_id)

    info = controller.set_engine("IE5", install_if_missing=True)
    assert installed == {"IE5"} and info["engine"] == "IE5"
    assert events.last("engine_changed") == ("IE5",)
    assert controller.set_engine("IE5") == controller.project_info()

    events.clear()
    result = controller.install_engine("IE5")
    assert result["versions"] == {"IE5": "2.0"} and result["installed"] == ["IE5"]
    assert events.names() == ["engine_changed"], "installing the engine of the project reloads it"
    events.clear()
    controller.install_engine("IE6")
    assert events.names() == [], "another engine: the scene stays"

    job = controller.install_engine("IE6", wait=False)
    assert job["kind"] == "install"
    assert controller.job_wait(job["id"], timeout=5)["status"] == "done"

    def broken(engine_id):
        raise OSError("disk full")

    monkeypatch.setattr(eleven, "install_game", broken)
    error = _code("ENGINE_INSTALL_FAILED", controller.install_engine, "IE6")
    assert "disk full" in error.message


def test_updates(controller, monkeypatch):
    manager = eleven.game_manager()
    available = {"IE5"}
    ignored = set()
    monkeypatch.setattr(eleven, "pending_updates", lambda: sorted(available))
    monkeypatch.setattr(manager, "update_available", lambda engine_id: engine_id in available)
    monkeypatch.setattr(manager, "pending_update", lambda engine_id: engine_id in available and engine_id not in ignored)
    monkeypatch.setattr(manager, "ignore_update", ignored.add)
    updated = []
    monkeypatch.setattr(eleven, "install_game", lambda engine_id: updated.append(engine_id) or "3.0")

    assert [update["id"] for update in controller.engine_updates()] == ["IE5"]
    _code("NO_UPDATE", controller.update_engine, "IE4")
    assert controller.update_engine("IE5")["versions"] == {"IE5": "3.0"}
    assert controller.update_engine("all")["installed"] == ["IE5"]
    assert updated == ["IE5", "IE5"]
    controller.ignore_update("IE5")
    assert controller.engine_updates() == []
    _code("NO_UPDATE", controller.update_engine, "all")


def test_default_engine(controller, events, monkeypatch):
    monkeypatch.setattr(eleven, "engine_state", lambda engine_id: "ready")
    monkeypatch.setattr(eleven, "ensure_game", lambda engine_id, install_missing=False: engine_id)
    controller.set_default_engine("IE5")
    assert controller.preferences.engine == "IE5" and controller.preferred_engine() == "IE5"
    assert controller.project.engine_id == "IE5" and not controller.project.dirty, "an empty project takes it"
    assert "default engine" in plain(events.last("toast")[0])
    controller.import_bytes("red.png", _png())
    controller.set_default_engine("IE6")
    assert controller.project.engine_id == "IE5", "a project with assets keeps its engine"
    assert StudioController(preferences=controller.preferences).project.engine_id == "IE6"


# Archives: the local fixture files and an installed engine


def test_preferences_round_trip(controller, tmp_path):
    """preferences_set writes the .ini at once, announces the key (the window redraws its Options menu), and a new
    Preferences on the same file reads the same values; a refused value changes nothing."""
    changed = []
    controller.preferences_changed.connect(changed.append)
    home = tmp_path / "home.srp"
    home.write_bytes(b"")
    values = {"home_project": str(home), "home_enabled": False, "squirrel": False, "screenshot": "clipboard",
              "allow_scripts": False, "compression": "HUFFMAN_8", "best_pixel_format": False, "mcp_enabled": True,
              "mcp_port": 9123}
    for key, value in values.items():
        controller.preferences_set(key, value)
    assert changed == list(values)
    reread = StudioController("IE4", Preferences(controller.preferences.path)).preferences_get()
    assert {key: reread[key] for key in values} == values
    with pytest.raises(ControllerError) as error:
        controller.preferences_set("mcp_port", 70000)
    assert error.value.code == "INVALID_ARGUMENT" and error.value.details["maximum"] == 65535
    with pytest.raises(ControllerError) as error:
        controller.preferences_set("home_project", str(tmp_path / "gone.srp"))
    assert error.value.code == "FILE_NOT_FOUND"
    assert changed == list(values) and controller.preferences.mcp_port == 9123
    # A home project removed later stays set (the window shows it as missing and does not open it)
    home.unlink()
    assert controller.preferences_get()["home_project"] == str(home)
    # A port edited by hand out of bounds reads as the default
    controller.preferences.config.set("mcp", "port", "12")
    assert controller.preferences.mcp_port == 8765


def test_import_archives(fixtures, engine, preferences, tmp_path):
    waited = []
    controller = StudioController(engine, preferences, wait_job=lambda job: (waited.append(job), job.wait()))
    events = Events(controller)
    path = tmp_path / "model.xc"
    path.write_bytes(fixtures.read("model"))
    result = controller.import_files([str(path)])
    assert result["added"] == ["model.xc"] and result["failed"] == []
    assert all(job.kind == "read" and job.status == "done" for job in waited)
    change = events.last("assets_changed")[0]
    assert [a.name for a in change.thumbnails] == ["model.xc"]

    details = controller.asset_get("model.xc")
    assert details["kind"] == assets.MODEL and details["model"]["meshes"] and details["files"]
    json.dumps(details)

    second = controller.import_bytes("model.xc", fixtures.read("model"))
    assert second["added"] == ["model_2.xc"]
    controller.project.create_custom("pair", [controller.project.find("model.xc"), controller.project.find("model_2.xc")])
    _code("NOT_EXPORTABLE", controller.export_asset_native, "pair", str(tmp_path))
    assert controller.asset_get("pair")["members"] == ["model.xc", "model_2.xc"]

    events.clear()
    result = controller.replace_asset("model_2.xc", data=fixtures.read("effect"), name="effect.xc")
    change = events.last("assets_changed")[0]
    assert result["asset"]["path"] == "effect.xc"
    assert controller.project.find("pair") in change.thumbnails, "the custom objects using it are rendered again"


def test_package(fixtures, engine, controller):
    controller.new_project(engine=engine)
    controller.import_bytes("tech.pck", fixtures.read("package"))
    package = controller.asset_get("tech.pck")
    assert package["kind"] == assets.PACKAGE and package["children"]
    child = package["children"][0]
    assert child.startswith("tech.pck/") and controller.asset_get(child)["parent"] == "tech.pck"
    assert len(controller.asset_list()) == 1 + len(package["children"])
    assert len(controller.asset_list(recursive=False)) == 1


def test_template_project(fixtures, engine, controller):
    from core.project import Project
    path = fixtures.path("project")
    official = (Project.read_json(path).get("template") or {}).get("official")
    info = controller.open_project(path)
    assert info["path"] == (None if official else path), "an official template opens untitled"
    assert info["engine"] == controller.project.engine_id
    for asset in controller.project.walk():
        if not controller.project.can_remove(asset):
            _code("LOCKED_ASSET", controller.remove_asset, asset.path)
            break


def test_map_label(fixtures, engine, controller, events, tmp_path):
    model_path = controller.import_files([fixtures.path("model")])["added"][0]
    controller.import_bytes("green.png", _png())
    assert controller.project_info()["map"] is None
    assert controller.set_map(model_path)["map"] == model_path
    assert events.last("assets_changed")[0].reason == "map"
    assert controller.asset_get(model_path)["map"] is True
    assert controller.asset_get("green.png")["map"] is False
    _code("NOT_A_MODEL", controller.set_map, "green.png")
    assert controller.project_info()["map"] == model_path
    path = str(tmp_path / "map.srp")
    controller.save_project(path)
    assert controller.open_project(path)["map"] == model_path
    assert controller.set_map(None)["map"] is None


def test_meshes_not_drawn(fixtures, engine, controller):
    # The rigid fist of Tir galactique under #FIX_MDS_IMG0 (vertex program #FIX_MDS): skipped and reported; the fixed
    # archive reports nothing
    controller.import_files([fixtures.path("mismatch_galactic")])
    found = controller.project_info()["not_drawn"]
    assert [item["mesh"] for item in found] == [
        "effect._300_handCulling_Noskin", "effect._310_hand_Noskin", "effect._320_handOutline_Noskin"]
    assert all(item["reason"] == "program #FIX_MDS_IMG0 (#FIX_MDS, skinned), rigid mesh: not drawn in the game"
               for item in found)
    assert controller.asset_get(found[0]["asset"])["model"]["not_drawn"] == found
    controller.new_project(discard_changes=True)
    controller.import_files([fixtures.path("mismatch_galactic_fixed")])
    assert controller.project_info()["not_drawn"] == []
