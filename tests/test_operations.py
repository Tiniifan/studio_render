"""Every operation of the registry called through ops.invoke, headless (the controller owns no window): the project,
preferences, engines, assets, texts, layers, custom objects, animations, scripts, camera, player, renders, jobs and
docs; the resources and the prompts; player.play waiting in real time. The scene operations use the local fixture
archives and are skipped without them (then the coverage test is skipped too)."""
import asyncio
import base64
import io
import os
import threading
import time

import pytest
from PIL import Image

from core import eleven
from core import model
import ops
from core import squirrel
from conftest import require_engine
from core.controller import ControllerError, StudioController
from core.player import MonotonicClock
from core.preferences import Preferences
from studio_mcp.dispatch import OwnerThread

CALLED = set()
SCENE = []          # set when the operations on archives ran (not skipped)


def call(ctl, name, /, submit=ops.direct_submit, **arguments):
    """The result of an operation run as the MCP server and the console run it."""
    CALLED.add(name)
    return asyncio.run(ops.invoke(ops.REGISTRY, name, arguments, ctl, submit))


def refused(ctl, name, code, /, **arguments):
    CALLED.add(name)
    with pytest.raises(ControllerError) as caught:
        asyncio.run(ops.invoke(ops.REGISTRY, name, arguments, ctl, ops.direct_submit))
    assert caught.value.code == code, caught.value.message
    return caught.value


def _png(width=40, height=20, color=(255, 0, 0, 255)):
    stream = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(stream, "PNG")
    return stream.getvalue()


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def _image(result):
    assert isinstance(result, ops.Image) and result.mime_type == "image/png"
    return Image.open(io.BytesIO(result.data))


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model.shutdown_pool()


@pytest.fixture
def controller(tmp_path):
    return StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))


# Project, preferences, docs

def test_project_operations(controller, tmp_path):
    info = call(controller, "project.info")
    assert info["path"] is None and not info["unsaved_changes"]
    call(controller, "asset.import", name="red.png", data_base64=_b64(_png()))
    refused(controller, "project.new", "UNSAVED_CHANGES")
    refused(controller, "project.close", "UNSAVED_CHANGES")
    path = str(tmp_path / "p")
    saved = call(controller, "project.save", path=path)
    assert saved["path"] == path + ".srp" and not saved["unsaved_changes"]
    (tmp_path / "taken.srp").write_text("x", encoding="utf-8")
    refused(controller, "project.save", "FILE_EXISTS", path=str(tmp_path / "taken.srp"), overwrite=False)
    assert call(controller, "project.close")["path"] is None
    assert call(controller, "project.open", path=path + ".srp")["assets"] == ["red.png"]
    assert call(controller, "project.new", engine="IE4", discard_changes=True)["assets"] == []
    refused(controller, "project.new", "ENGINE_UNKNOWN", engine="NOPE")


def test_preferences(controller, tmp_path):
    prefs = call(controller, "preferences.get")
    assert set(prefs) == {"engine", "home_project", "home_enabled", "squirrel", "screenshot", "allow_scripts",
                          "compression", "best_pixel_format", "mcp_enabled", "mcp_port"}
    assert prefs["mcp_enabled"] is False and prefs["mcp_port"] == 8765
    assert call(controller, "preferences.set", key="mcp_enabled", value=True)["mcp_enabled"] is True
    assert call(controller, "preferences.set", key="mcp_port", value=9000)["mcp_port"] == 9000
    assert call(controller, "preferences.set", key="mcp_port", value="9001")["mcp_port"] == 9001
    refused(controller, "preferences.set", "INVALID_ARGUMENT", key="mcp_port", value=80)
    refused(controller, "preferences.set", "INVALID_ARGUMENT", key="mcp_port", value=True)
    refused(controller, "preferences.set", "INVALID_ARGUMENT", key="mcp_enabled", value=1)
    assert prefs["allow_scripts"] is True and prefs["compression"] == "BEST" and prefs["best_pixel_format"] is True
    assert call(controller, "preferences.set", key="compression", value="LZ10")["compression"] == "LZ10"
    refused(controller, "preferences.set", "INVALID_ARGUMENT", key="compression", value="ZIP")
    assert call(controller, "preferences.set", key="best_pixel_format", value=False)["best_pixel_format"] is False
    assert call(controller, "preferences.set", key="allow_scripts", value=False)["allow_scripts"] is False
    assert call(controller, "preferences.set", key="home_enabled", value=False)["home_enabled"] is False
    assert call(controller, "preferences.set", key="screenshot", value="clipboard")["screenshot"] == "clipboard"
    refused(controller, "preferences.set", "INVALID_ARGUMENT", key="squirrel", value="yes")
    refused(controller, "preferences.set", "FILE_NOT_FOUND", key="home_project", value=str(tmp_path / "none.srp"))
    assert call(controller, "preferences.set", key="home_project", value="")["home_project"] is None
    refused(controller, "preferences.set", "INVALID_ARGUMENT", key="nothing", value=1)
    assert Preferences(controller.preferences.path).screenshot == "clipboard", "written to the .ini"


def test_docs(controller):
    topics = {item["topic"]: item["summary"] for item in call(controller, "docs.list")["topics"]}
    assert list(topics)[:5] == ["guide", "operations", "editing", "console", "rendering"]
    assert all(topics.values())
    editing = call(controller, "docs.read", topic="editing")
    assert "### ArchiveEdit" in editing and "save_mesh(mesh)" in editing
    reference = call(controller, "docs.read", topic="operations")
    for op in ops.REGISTRY.list():
        assert f"### {op.tool_name}" in reference
    assert "studio-render://assets/{path}" in reference and "make_technique_preview" in reference
    assert call(controller, "docs.read").startswith("# studio_render")
    for topic in topics:
        assert call(controller, "docs.read", topic=topic)
    refused(controller, "docs.read", "DOC_NOT_FOUND", topic="nothing")


# Engines (installs are simulated: the engines of the user stay as they are)

def test_engines(controller, monkeypatch):
    listed = call(controller, "engine.list")
    assert listed["current"] == "IE4" and any(engine["id"] == "IE4+IE5" for engine in listed["engines"])
    installed = set()
    monkeypatch.setattr(eleven, "engine_state", lambda engine_id: "ready" if engine_id in installed else "not installed")
    monkeypatch.setattr(eleven, "install_game", lambda engine_id: installed.add(engine_id) or "2.0")
    monkeypatch.setattr(eleven, "ensure_game", lambda engine_id, install_missing=False: engine_id)

    job = call(controller, "engine.install", engine="IE5")
    assert job["status"] == "done" and job["result"]["versions"] == {"IE5": "2.0"}
    job = call(controller, "engine.install", engine="IE6", wait=False)
    assert job["status"] in ("running", "done")
    assert call(controller, "job.wait", job_id=job["id"], timeout=10)["status"] == "done"
    assert call(controller, "job.status", job_id=job["id"])["status"] == "done"
    assert call(controller, "job.cancel", job_id=job["id"])["status"] == "done", "a finished job stays done"
    refused(controller, "job.status", "JOB_NOT_FOUND", job_id="job-999")

    refused(controller, "engine.set", "ENGINE_NOT_INSTALLED", engine="YW1")
    assert call(controller, "engine.set", engine="IE5")["engine"] == "IE5"
    assert call(controller, "engine.set_default", engine="IE6")["engine"] == "IE6", "an empty project takes it"
    assert controller.preferences.engine == "IE6"
    refused(controller, "engine.set", "ENGINE_UNKNOWN", engine="NOPE")

    manager = eleven.game_manager()
    available, ignored = {"IE5"}, set()
    monkeypatch.setattr(eleven, "pending_updates", lambda: sorted(available))
    monkeypatch.setattr(manager, "update_available", lambda engine_id: engine_id in available)
    monkeypatch.setattr(manager, "pending_update", lambda engine_id: engine_id in available and engine_id not in ignored)
    monkeypatch.setattr(manager, "ignore_update", ignored.add)
    assert [update["id"] for update in call(controller, "engine.updates")["updates"]] == ["IE5"]
    refused(controller, "engine.update", "NO_UPDATE", engine="IE4")
    assert call(controller, "engine.update", engine="all")["result"]["installed"] == ["IE5"]
    assert call(controller, "engine.ignore_update", engine="IE5")["updates"] == []
    refused(controller, "engine.ignore_update", "ENGINE_UNKNOWN", engine="NOPE")


# Assets, texts, layers, scripts without archives

def test_assets_and_layers(controller, tmp_path):
    report = call(controller, "asset.import", name="red.png", data_base64=_b64(_png()))
    assert report["added"] == ["red.png"]
    refused(controller, "asset.import", "INVALID_ARGUMENT")
    refused(controller, "asset.import", "INVALID_ARGUMENT", name="a.png", data_base64="not base64!")
    other = tmp_path / "blue.png"
    other.write_bytes(_png(color=(0, 0, 255, 255)))
    assert call(controller, "asset.import", paths=[str(other)])["added"] == ["blue.png"]
    listed = call(controller, "asset.list", kind="image")
    assert listed["count"] == 2 and [a["path"] for a in listed["assets"]] == ["red.png", "blue.png"]
    assert call(controller, "asset.get", path="red.png")["image_size"] == [40, 20]
    refused(controller, "asset.get", "ASSET_NOT_FOUND", path="nothing.xc")

    assert call(controller, "asset.rename", path="blue.png", new_name="sky.png")["path"] == "sky.png"
    assert call(controller, "asset.set_visible", path="sky.png", visible=False)["visible"] is False
    assert _image(call(controller, "asset.thumbnail", path="red.png")).size == (250, 150)
    exported = call(controller, "asset.export_native", path="red.png", dest=str(tmp_path))
    assert os.path.getsize(exported["path"]) == exported["size"]
    refused(controller, "asset.export_native", "FILE_EXISTS", path="red.png", dest=str(tmp_path))
    assert call(controller, "asset.formats", path="red.png")["formats"] == ["png"]
    converted = call(controller, "asset.export", path="red.png", dest=str(tmp_path / "red_copy.png"))
    assert converted["files"] == [str(tmp_path / "red_copy.png")] and converted["format"] == "png"
    assert Image.open(converted["path"]).size == (40, 20)
    refused(controller, "asset.export", "FORMAT_NOT_SUPPORTED", path="red.png", format="obj")
    refused(controller, "asset.export", "INVALID_ARGUMENT", path="red.png", format="tga")
    replaced = call(controller, "asset.replace", path="sky.png", data_base64=_b64(_png(80, 40)))
    assert replaced["asset"]["path"] == "sky.png"
    refused(controller, "asset.replace", "INVALID_ARGUMENT", path="sky.png")

    # Timeline and layers (400x240 screen)
    layer = call(controller, "layer.add", asset_path="red.png", start=10, duration=30)
    assert (layer["start"], layer["end"], layer["width"], layer["height"]) == (10, 39, 40, 20)
    call(controller, "layer.add", asset_path="sky.png", start=0)
    layer = call(controller, "layer.update", asset_path="red.png", x=0, y=0, width=80)
    assert (layer["x"], layer["y"], layer["width"]) == (0, 0, 80)
    layer = call(controller, "layer.place", asset_path="red.png", anchor="bottom_right", scale=2, margin=10)
    assert (layer["x"], layer["y"], layer["width"], layer["height"]) == (310, 190, 80, 40)
    layer = call(controller, "layer.fit", asset_path="red.png")
    assert (layer["x"], layer["y"]) == (180, 110)
    assert call(controller, "layer.order", asset_path="red.png", to_index=1)["index"] == 1
    assert call(controller, "layer.order", asset_path="red.png", step=-1)["index"] == 0
    refused(controller, "layer.order", "INVALID_ARGUMENT", asset_path="red.png")
    refused(controller, "layer.align_to_cut", "CUT_NOT_FOUND", asset_path="red.png", cut_index=0)
    timeline = call(controller, "timeline.get")
    assert timeline["screen"] == [400, 240] and timeline["fps"] == 30
    assert [item["asset"] for item in timeline["layers"]] == ["red.png", "sky.png"]
    assert call(controller, "layer.remove", asset_path="sky.png") == {"removed": "sky.png"}
    refused(controller, "layer.update", "NOT_IN_TIMELINE", asset_path="sky.png", x=1)

    # Texts
    fonts = call(controller, "text.fonts")
    font = fonts["default_font"]
    check = call(controller, "text.check", text="Ab\u2603", font=font)
    assert "\u2603" in check["missing_characters"] and check["drawable"]
    added = call(controller, "text.add", text="Ab", color="#00ff00", add_to_timeline=True, start=5, duration=12)
    text_path = added["asset"]["path"]
    assert added["layer"]["start"] == 5 and added["layer"]["duration"] == 12
    assert call(controller, "text.update", path=text_path, text="Abc")["text"]["text"] == "Abc"
    refused(controller, "text.update", "NOT_A_TEXT", path="red.png", text="x")
    refused(controller, "text.add", "FONT_UNKNOWN", text="x", font="nope")

    assert call(controller, "asset.remove", path="sky.png") == {"removed": "sky.png"}
    refused(controller, "asset.thumbnail", "ASSET_NOT_FOUND", path="sky.png")


SOURCE = "function SkillFunc()\n{\n    local a = 1;\n}\n"


def test_scripts_and_success(controller, tmp_path):
    controller.preferences.squirrel = True
    path = tmp_path / "skill.nut"
    path.write_bytes(SOURCE.encode())
    assert call(controller, "asset.import", paths=[str(path)])["added"] == ["skill.nut"]
    script = call(controller, "script.get", path="skill.nut")
    assert script["source"] == SOURCE and not script["compiled"]
    assert call(controller, "asset.set_reference_script", path="skill.nut")["reference_script"] == "skill.nut"
    result = call(controller, "script.set_success", success=False)
    assert result["success"] is False and "frame" in result["player"]
    call(controller, "script.set_success", success=True)
    refused(controller, "script.get", "ASSET_NOT_FOUND", path="nothing.nut")
    if not squirrel.available():
        call(controller, "script.set_source", path="skill.nut", source=SOURCE)
        refused(controller, "script.compile", "UNSUPPORTED_PLATFORM" if os.name != "nt" else "TOOLS_MISSING",
                path="skill.nut")
        refused(controller, "script.decompile", "UNSUPPORTED_PLATFORM" if os.name != "nt" else "TOOLS_MISSING",
                path="skill.nut")
        return
    new = SOURCE.replace("1", "2")
    assert call(controller, "script.set_source", path="skill.nut", source=new)["written"] == str(path)
    error = refused(controller, "script.set_source", "SCRIPT_ERROR", path="skill.nut", source="function (")
    assert error.details["error"]
    assert call(controller, "script.compile", path="skill.nut")["name"] == "skill.nutb"
    refused(controller, "script.compile", "ASSET_EXISTS", path="skill.nut")
    assert call(controller, "script.decompile", path="skill.nutb", overwrite=True)["name"] == "skill.nut"


# The scene: archives, custom objects, animations, camera, player, renders

@pytest.fixture
def scene(fixtures, engine, controller):
    """A model, an animation and a camera archive imported, the model in a custom object animated."""
    paths = [fixtures.path("model"), fixtures.path("animation"), fixtures.path("camera")]
    report = call(controller, "asset.import", paths=paths)
    assert not report["failed"] and len(report["added"]) == 3
    return controller, report["added"]


def test_custom_objects_and_animations(scene):
    controller, (model_path, animation_path, camera_path) = scene
    custom = call(controller, "custom.create", name="player", members=[model_path])
    assert custom["kind"] == "custom" and custom["members"] == [model_path]
    refused(controller, "custom.create", "NOT_GROUPABLE", name="cam", members=[camera_path])
    assert call(controller, "custom.update", path="player", members=[model_path])["members"] == [model_path]
    assert call(controller, "custom.rename", path="player", new_name="hero")["path"] == "hero"
    refused(controller, "custom.rename", "NOT_A_CUSTOM", path=model_path, new_name="x")

    try:
        bound = call(controller, "animation.bind", animation_path=animation_path, target_path="hero")
        assert bound["animation"] == animation_path
        unbound = call(controller, "animation.unbind", animation_path=animation_path)
        assert unbound["unbound"] == ["hero"]
        assert call(controller, "animation.set", target_path="hero", animation_path=animation_path)["animation"] \
            == animation_path
    except ControllerError as error:
        # The fixture animation may drive none of the fixture model's bones
        assert error.code == "BIND_FAILED"
        CALLED.update({"animation.unbind"})
    assert call(controller, "animation.set", target_path="hero")["animation"] is None
    refused(controller, "animation.bind", "NOT_AN_ANIMATION", animation_path=camera_path, target_path="hero")
    refused(controller, "animation.unbind", "NOT_BOUND", animation_path=animation_path, target_path="hero")

    assert call(controller, "asset.set_map", path=model_path)["map"] == model_path
    refused(controller, "asset.set_map", "NOT_A_MODEL", path=camera_path)
    assert call(controller, "asset.set_map")["map"] is None
    assert call(controller, "role.set", path="hero", role="map")["role"] == "map"
    refused(controller, "role.set", "INVALID_ARGUMENT", path="hero", role="a b")
    refused(controller, "template.set_swapped", "NO_TEMPLATE", swapped=True)
    assert _image(call(controller, "asset.thumbnail", path="hero")).size == (250, 150)
    refused(controller, "asset.thumbnail", "NO_THUMBNAIL", path=camera_path)
    assert call(controller, "custom.delete", path="hero") == {"removed": "hero"}
    assert controller.project.find(model_path) is not None, "the members stay"


def test_camera_player_and_renders(scene, tmp_path):
    controller, (model_path, animation_path, camera_path) = scene
    SCENE.append(True)
    cameras = call(controller, "camera.list_game")
    assert cameras["cameras"], "the camera archive has cameras"
    camera = call(controller, "camera.get")
    assert camera["mode"] == "game" and camera["drawn"] == "game" and camera["game"] is not None
    assert (camera["game"]["near"], camera["game"]["far"]) == (1.0, 6000.0), "the far plane of the GO cameras"
    assert call(controller, "camera.set_mode", mode="free", keep_view=True)["mode"] == "free"
    posed = call(controller, "camera.set_pose", location=[0, 10, 50], aim=[0, 10, 0], fov=40)
    assert posed["free"]["fov"] == pytest.approx(40) and posed["free"]["target"] == [0, 10, 0]
    orbited = call(controller, "camera.orbit", yaw=30, pitch=10, distance=80, d_yaw=15, zoom_steps=1, pan=[1, 0])
    assert orbited["free"]["yaw"] == pytest.approx(45)
    refused(controller, "camera.set_pose", "INVALID_ARGUMENT", location=[0, 0], aim=[0, 0, 0])
    assert call(controller, "camera.frame_all")["mode"] == "free"
    assert call(controller, "camera.reset", mode="free")["mode"] == "free"
    assert call(controller, "camera.reset", mode="game")["mode"] == "game"

    player = call(controller, "player.get")
    last = player["last_frame"]
    assert last > 20 and player["fps"] == 30
    assert call(controller, "player.seek", frame=10)["frame"] == 10
    assert call(controller, "player.seek", timecode="00:00:15")["frame"] == 15
    assert call(controller, "player.step", frames=-5)["frame"] == 10
    assert call(controller, "player.step", seconds=0.5)["frame"] == 25
    refused(controller, "player.step", "INVALID_ARGUMENT")
    assert call(controller, "player.go_start")["frame"] == 0
    assert call(controller, "player.go_end")["frame"] == last
    call(controller, "player.go_start")
    played = call(controller, "player.play", until_frame=20)
    assert played["frame"] == 20 and played["reached"] and not played["playing"] and not played["timed_out"]
    assert call(controller, "player.set_speed", speed=2)["speed"] == 2
    refused(controller, "player.set_speed", "INVALID_ARGUMENT", speed=3)
    assert call(controller, "player.set_loop", loop=False)["loop"] is False
    assert call(controller, "player.play")["playing"]
    assert call(controller, "player.advance", seconds=0.25)["frame"] == 35, "0.25 s at speed 2"
    assert call(controller, "player.pause")["playing"] is False
    assert call(controller, "player.toggle")["playing"] is True
    assert call(controller, "player.toggle")["playing"] is False
    assert call(controller, "player.set_display", outlines=False) == {"outlines": False, "lighting": True}
    call(controller, "player.set_display", outlines=True)

    image = call(controller, "render.frame", frame=20, width=200, height=120, camera="game")
    assert _image(image).size == (200, 120) and image.info["frame"] == 20
    sheet = call(controller, "render.contact_sheet", frames=[0, 10, 20], columns=2, width=100, height=60)
    assert _image(sheet).size == (200, 120) and sheet.info["frames"] == [0, 10, 20] and sheet.info["rows"] == 2
    assert call(controller, "render.contact_sheet", step=last, width=40, height=24).info["frames"] == [0, last]
    refused(controller, "render.contact_sheet", "INVALID_ARGUMENT", frames=[0], step=5)

    controller.import_bytes("card.png", _png())
    call(controller, "layer.add", asset_path="card.png", start=0)
    layer = call(controller, "layer.align_to_cut", asset_path="card.png", cut_index=0)
    assert layer["start"] == cameras["cameras"][0]["start"]

    video = str(tmp_path / "out.mp4")
    job = call(controller, "render.export_mp4", path=video, width=64, height=40)
    assert job["status"] == "done" and job["result"]["frames"] == controller.player.last_frame + 1
    assert os.path.getsize(video) == job["result"]["size"]
    refused(controller, "render.export_mp4", "FILE_EXISTS", path=video, overwrite=False)
    ranged = call(controller, "render.export_mp4", start=10, end=14, width=64, height=40)
    assert ranged["result"]["frames"] == 5 and ranged["result"]["temporary"] and os.path.isfile(ranged["result"]["path"])
    refused(controller, "render.export_mp4", "INVALID_ARGUMENT", start=14, end=10)
    refused(controller, "render.export_mp4", "INVALID_ARGUMENT", end=last + 1)
    far = call(controller, "render.frame", frame=last + 50, width=40, height=24)
    assert far.info["frame"] == last and far.info["warnings"]
    assert "warnings" not in image.info
    assert call(controller, "render.contact_sheet", frames=[0, last + 1], width=40, height=24).info["warnings"]


def test_asset_preview_operations(scene):
    """One asset alone: the model (a ball) played with the animation archive in place of its own, a split of it."""
    controller, (model_path, animation_path, camera_path) = scene
    info = call(controller, "asset.preview_info", path=model_path)
    assert info["asset"] == model_path and animation_path in info["animations"]
    split = call(controller, "asset.preview_info", path=model_path, animation=animation_path)["splits"][1]
    image = call(controller, "asset.preview", path=model_path, animation=animation_path, split=split["name"], frame=5,
                 width=80, height=48, yaw=30)
    assert _image(image).size == (80, 48) and image.info["split"] == split["name"]
    assert image.info["camera"]["yaw"] == pytest.approx(30) and image.info["last_frame"] == split["last_frame"]
    far = call(controller, "asset.preview", path=model_path, frame=10_000, width=40, height=24)
    assert far.info["warnings"]
    sheet = call(controller, "asset.preview_sheet", path=model_path, frames=[0, 1, 2], columns=3, width=40, height=24)
    assert _image(sheet).size == (120, 24) and sheet.info["frames"] == [0, 0, 0]
    job = call(controller, "asset.preview_video", path=model_path, end=3, width=32, height=24)
    assert job["status"] == "done" and job["result"]["temporary"] and os.path.isfile(job["result"]["path"])
    os.remove(job["result"]["path"])
    refused(controller, "asset.preview", "NOTHING_TO_RENDER", path=camera_path)
    refused(controller, "asset.preview", "SPLIT_NOT_FOUND", path=model_path, split="zz")
    refused(controller, "asset.preview_sheet", "NOT_AN_ANIMATION", path=model_path, animation=camera_path)
    refused(controller, "asset.preview_video", "INVALID_ARGUMENT", path=model_path, background="blue")
    refused(controller, "asset.preview_info", "ASSET_NOT_FOUND", path="none.xc")


def test_archive_editing(scene, tmp_path):
    controller, (model_path, animation_path, camera_path) = scene
    listing = call(controller, "archive.list_files", asset_path=model_path)
    assert any(item["format"] == "mesh" and item["writable"] for item in listing["files"])
    assert call(controller, "archive.summary", asset_path=model_path)["meshes"]
    assert call(controller, "archive.read_file", asset_path=model_path, file="000.prm")["decoded"]["vertices"]
    assert _image(call(controller, "archive.read_file", asset_path=model_path, file="000.xi", format="png")).size
    refused(controller, "archive.read_file", "FILE_NOT_FOUND", asset_path=model_path, file="none.bin")
    meshes = call(controller, "mesh.summary", asset_path=model_path)["meshes"]
    assert call(controller, "mesh.summary", asset_path=model_path, mesh="0")["name"] == meshes[0]["name"]

    script = "mesh = archive.mesh(0)\nmesh.positions[:, 1] += 1.0\narchive.save_mesh(mesh)\nprint('moved')"
    result = call(controller, "archive.edit", asset_path=model_path, script=script)
    assert result["committed"] and result["stdout"].strip() == "moved"
    script_file = tmp_path / "edit.py"
    script_file.write_text(script, encoding="utf-8")
    rendered = call(controller, "archive.edit", asset_path=model_path, script_file=str(script_file), render=True,
                    width=64, height=40)
    assert _image(rendered).size == (64, 40) and rendered.info["undo_depth"] == 2
    refused(controller, "archive.edit", "INVALID_ARGUMENT", asset_path=model_path)
    refused(controller, "archive.edit", "SCRIPT_ERROR", asset_path=model_path, script="1/0")
    picture = controller.import_bytes("red.png", _png())["added"][0]
    refused(controller, "archive.edit", "NOT_AN_ARCHIVE", asset_path=picture, script="pass")
    assert call(controller, "asset.undo", path=model_path)["undo_depth"] == 1
    assert call(controller, "asset.restore_original", path=model_path)["original"]

    texture = _image(call(controller, "texture.get", asset_path=model_path))
    stream = io.BytesIO()
    texture.convert("RGBA").transpose(Image.FLIP_LEFT_RIGHT).save(stream, "PNG")
    painted = call(controller, "texture.set", asset_path=model_path, data_base64=_b64(stream.getvalue()),
                   best_pixel_format=False, compression="LZ10")
    assert painted["changed"][0]["compression"] == "LZ10" and painted["changed"][0]["pixel_format"]
    assert painted["committed"] and painted["changed"][0]["file"].endswith(".xi")
    refused(controller, "texture.set", "INVALID_ARGUMENT", asset_path=model_path)
    refused(controller, "asset.undo", "NOTHING_TO_UNDO", path=animation_path)


def test_structural_edits(scene):
    controller, (model_path, animation_path, camera_path) = scene
    mesh = call(controller, "mesh.summary", asset_path=model_path, mesh="0")
    added = call(controller, "mesh.duplicate", asset_path=model_path, mesh="0", name="copy_mesh")
    assert added["committed"] and added["result"]["name"] == "copy_mesh" and added["result"]["file"] == "001.prm"
    material = call(controller, "material.duplicate", asset_path=model_path, material=mesh["material"],
                    name="copy_mat")
    assert material["result"]["name"] == "copy_mat" and material["result"]["atr_file"] == "001.atr"
    texture = call(controller, "texture.add", asset_path=model_path, name="red", data_base64=_b64(_png(16, 16)),
                   material="copy_mat", slot=0, wrap_s="CLIP")
    assert texture["result"]["file"] == "001.xi" and texture["result"]["units"][0]["texture"] == "red"
    assigned = call(controller, "material.assign", asset_path=model_path, mesh="copy_mesh", material="copy_mat")
    assert assigned["result"]["material"] == "copy_mat"
    renamed = call(controller, "mesh.rename", asset_path=model_path, mesh="copy_mesh", name="red_mesh")
    assert renamed["result"]["name"] == "red_mesh"
    removed = call(controller, "mesh.remove", asset_path=model_path, mesh="red_mesh")
    assert removed["result"] == {"file": "001.prm", "name": "red_mesh"} and removed["undo_depth"] == 6
    refused(controller, "mesh.duplicate", "EDIT_FAILED", asset_path=model_path, mesh="0", name=mesh["name"])
    refused(controller, "mesh.rename", "EDIT_FAILED", asset_path=model_path, mesh="7", name="x")
    refused(controller, "mesh.remove", "NOT_AN_ARCHIVE", asset_path=controller.import_bytes(
        "card.png", _png())["added"][0], mesh="0")
    refused(controller, "material.duplicate", "EDIT_FAILED", asset_path=model_path, material="copy_mat",
            name=mesh["material"])
    refused(controller, "material.assign", "EDIT_FAILED", asset_path=model_path, mesh="0", material="none")
    refused(controller, "texture.add", "INVALID_ARGUMENT", asset_path=model_path, name="x")
    assert call(controller, "asset.restore_original", path=model_path)["original"]


def test_render_introspection(scene):
    controller, (model_path, animation_path, camera_path) = scene
    resources = call(controller, "render.engine_resources")
    assert resources["engine"] == controller.project.engine_id and resources["combiners"]
    refused(controller, "render.engine_resources", "ENGINE_UNKNOWN", engine_id="NOPE")
    inspected = call(controller, "render.material_inspect", asset_path=model_path, mesh="0")
    assert inspected["compile"]["ok"] and inspected["fragment_source"] and inspected["vertex_source"]
    assert inspected["drawn"] and inspected["not_drawn"] is None
    assert call(controller, "project.info")["not_drawn"] == []
    assert call(controller, "asset.get", path=model_path)["model"]["not_drawn"] == []
    refused(controller, "render.material_inspect", "MESH_NOT_FOUND", asset_path=model_path, mesh="99")
    program_hash = inspected["render_program"]["hash"]
    render_default = call(controller, "render.default_get", hash=program_hash)
    assert render_default["hash"] == program_hash
    refused(controller, "render.default_get", "INVALID_ARGUMENT")
    combiner = call(controller, "render.combiner_get", name=render_default["combiner"])
    assert combiner["glsl"] and combiner["stages"]
    assert call(controller, "render.atr_get", name=resources["atr"][0])["resolved"]
    assert call(controller, "render.atr_get", asset_path=model_path, file="000.atr")["materials"]
    assert len(call(controller, "render.lut_get", name=resources["luts"][0])["values"]) == 256
    refused(controller, "render.lut_get", "FILE_NOT_FOUND", asset_path=model_path, file="000.lut")
    assert call(controller, "render.gls_get", name=resources["gls"][0])["source"]
    vertex = call(controller, "render.vertex_program_get", name=resources["vertex_programs"][0]["name"])
    assert vertex["entry"] is not None
    assert call(controller, "render.lighting_get")["lights"]


def test_file_exports(scene, tmp_path):
    controller, (model_path, animation_path, camera_path) = scene
    one = call(controller, "archive.export_file", asset_path=model_path, file="000.prm")
    assert one["temporary"] and os.path.getsize(one["path"]) == one["size"]
    extracted = call(controller, "archive.extract", asset_path=model_path, dest_dir=str(tmp_path / "files"))
    assert extracted["count"] == len(os.listdir(extracted["folder"]))
    refused(controller, "archive.extract", "FILE_EXISTS", asset_path=model_path, dest_dir=str(tmp_path / "files"))
    texture = call(controller, "texture.export", asset_path=model_path)
    assert Image.open(texture["path"]).size == (texture["width"], texture["height"])
    assert call(controller, "camera.export", asset_path=camera_path)["cameras"] >= 1
    assert call(controller, "animation.export", asset_path=animation_path)["animations"] >= 1
    many = call(controller, "asset.export_many", paths=[model_path, camera_path])
    assert many["count"] == 2 and many["temporary"]
    refused(controller, "project.export_package", "NOTHING_MODIFIED")
    call(controller, "archive.edit", asset_path=model_path,
         script="mesh = archive.mesh(0)\nmesh.positions[:, 1] += 1.0\narchive.save_mesh(mesh)")
    package = call(controller, "project.export_package", dest_dir=str(tmp_path / "package"))
    assert [entry["file"] for entry in package["files"]] == [model_path]
    assert os.path.isfile(package["manifest"])


# Resources and prompts

def test_resources(controller):
    controller.import_bytes("red.png", _png())
    for uri in ("studio-render://project", "studio-render://assets", "studio-render://timeline",
                "studio-render://player", "studio-render://camera", "studio-render://engines",
                "studio-render://guide", "studio-render://docs/console", "studio-render://assets/red.png"):
        resource, document = asyncio.run(ops.read_resource(ops.REGISTRY, uri, controller, ops.direct_submit))
        assert document, uri
        assert resource.mime_type == ("text/markdown" if "docs" in uri or "guide" in uri else "application/json")
    _, document = asyncio.run(ops.read_resource(ops.REGISTRY, "studio-render://assets/red.png", controller,
                                                ops.direct_submit))
    assert document["path"] == "red.png" and document["image_size"] == [40, 20]
    templates = {resource.uri for resource in ops.REGISTRY.resources.values() if resource.template}
    assert templates == {"studio-render://assets/{path}", "studio-render://docs/{topic}"}
    with pytest.raises(ControllerError) as caught:
        asyncio.run(ops.read_resource(ops.REGISTRY, "studio-render://assets/none.xc", controller, ops.direct_submit))
    assert caught.value.code == "ASSET_NOT_FOUND"


def test_prompts():
    assert set(ops.REGISTRY.prompts) == {"make_technique_preview", "retime_layers", "edit_mesh_geometry",
                                         "debug_material", "add_mesh_variant"}
    variant = ops.REGISTRY.prompt("add_mesh_variant").render({"asset": "a.xc", "look": "red"})
    assert "material_duplicate" in variant and "texture_add" in variant and "mesh_duplicate" in variant
    edit = ops.REGISTRY.prompt("edit_mesh_geometry").render({"asset": "a.xc", "change": "up"})
    assert "archive_edit" in edit and "asset_preview" in edit
    assert "mesh_summary" in ops.REGISTRY.prompt("debug_material").render({"asset": "a.xc"})
    text = ops.REGISTRY.prompt("make_technique_preview").render(
        {"archives": "path/to/a.xc; path/to/b.xv", "engine": "IE5", "text": "Ocean Birth", "output": "path/to/o.mp4"})
    assert "'path/to/a.xc', 'path/to/b.xv'" in text and "IE5" in text and "Ocean Birth" in text and "render_export_mp4" in text
    assert "layer_align_to_cut" in ops.REGISTRY.prompt("retime_layers").render({})
    with pytest.raises(ControllerError) as caught:
        ops.REGISTRY.prompt("make_technique_preview").render({})
    assert caught.value.code == "INVALID_ARGUMENT" and caught.value.details["missing"] == ["archives"]
    with pytest.raises(ControllerError) as caught:
        ops.REGISTRY.prompt("nothing")
    assert caught.value.code == "UNKNOWN_PROMPT"


# player.play in real time (the window): the runner waits for the frame without holding the owner thread

def test_play_until_frame_in_real_time(tmp_path):
    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                       call_on_owner=owner, clock=MonotonicClock())).result()
    stop = threading.Event()

    def ticker():
        # The window's QTimer: a tick on the owner thread every few milliseconds
        while not stop.is_set():
            owner.submit(controller.player.tick).result()
            time.sleep(0.005)

    thread = threading.Thread(target=ticker, daemon=True)
    try:
        owner.submit(controller.import_bytes, "red.png", _png()).result()
        owner.submit(controller.layer_add, "red.png", 0, 60).result()
        thread.start()
        started = time.monotonic()
        result = call(controller, "player.play", submit=owner.submit, until_frame=15)
        elapsed = time.monotonic() - started
        assert result["frame"] == 15 and result["reached"] and not result["playing"] and not result["timed_out"]
        assert elapsed >= 0.4, "15 frames at 30 fps take half a second"

        owner.submit(controller.player.seek, 0).result()
        result = call(controller, "player.play", submit=owner.submit, until_frame=50, timeout=0.1)
        assert result["timed_out"] and result["playing"] and not result["reached"]
        owner.submit(controller.player.pause).result()
        refused(controller, "player.advance", "INVALID_ARGUMENT", seconds=1)
    finally:
        stop.set()
        if thread.is_alive():
            thread.join(5)
        owner.stop()


# Every operation was called above

def test_every_operation_is_called():
    if not SCENE:
        pytest.skip("the scene operations were skipped (no fixture archives)")
    missing = sorted(set(ops.REGISTRY.operations) - CALLED)
    assert not missing, f"operations never called by tests/test_operations.py: {missing}"


def test_meshes_not_drawn_are_reported(fixtures, controller):
    # A skinned mesh under #FIX_IMG (vertex program #FIX_SPR): the game shows nothing of it, the renderer skips it
    require_engine("IE4")
    call(controller, "asset.import", paths=[fixtures.path("mismatch_chaos")])
    reason = "program #FIX_IMG (#FIX_SPR, rigid), skinned mesh: not drawn in the game"
    (found,) = call(controller, "project.info")["not_drawn"]
    assert (found["archive"], found["mesh"], found["reason"]) == ("whs0001_ef3.xc", "effect.wing_10", reason)
    assert call(controller, "asset.get", path=found["asset"])["model"]["not_drawn"] == [found]
    inspected = call(controller, "render.material_inspect", asset_path=found["asset"], mesh="effect.wing_10",
                     compile=False, sources=False)
    assert inspected["drawn"] is False and inspected["not_drawn"] == reason
