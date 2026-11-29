"""One asset alone (core/preview.py, StudioController.asset_preview*, the asset.preview operations over MCP, the AssetPlayer
dialog): what the scene holds, the frames and splits played, the camera, the refusals. The renders use the local
fixture archives and are skipped without them; the refusals need no game data."""
import argparse
import asyncio
import io
import math
import os

import numpy as np
import pytest
from PIL import Image

from core import model
from core import preview as preview_module
from core.controller import ControllerError, StudioController
from core.preferences import Preferences

EFFECT = "ega0001.xc"                       # a model with an animation of its own (234 frames)
SPLIT_EFFECT = "whs0096.pck/whs0096_ef1.xc"  # a model of a package whose animation has the splits 01 to 05


def _png(width=40, height=20, color=(255, 0, 0, 255)):
    stream = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(stream, "PNG")
    return stream.getvalue()


def _pixels(png):
    with Image.open(io.BytesIO(png)) as image:
        return np.asarray(image.convert("RGB"), dtype=np.int16)


def _code(code, function, *args, **kwargs):
    with pytest.raises(ControllerError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model.shutdown_pool()


@pytest.fixture
def controller(tmp_path):
    return StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))


@pytest.fixture
def effects(fixtures, engine, controller):
    """The effect model and the package of a technique imported."""
    report = controller.import_files([fixtures.path("effect"), fixtures.path("package")])
    assert not report["failed"]
    return controller


# Refusals (no game data)

def test_nothing_to_render(controller):
    controller.import_bytes("card.png", _png())
    controller.text_add("Hello")
    for path in ("card.png", controller.project.items[-1].path):
        error = _code("NOTHING_TO_RENDER", controller.asset_preview_render, path)
        assert error.details["path"] == path
        _code("NOTHING_TO_RENDER", controller.asset_preview_info, path)
    _code("ASSET_NOT_FOUND", controller.asset_preview_render, "none.xc")
    assert not preview_module.renderable(controller.project.items[0])
    assert controller.asset_get("card.png")["previewable"] is False


# The scene of one asset

def test_preview_scene(effects):
    controller = effects
    info = controller.asset_preview_info(EFFECT)
    assert info["own_animations"] and not info["animated"] and info["animation"] is None
    assert info["last_frame"] == 234 and info["frames"] == 235 and info["splits"] == []
    assert "whs0096.pck/whs0096_aa1.xc" in info["animations"]
    assert controller.asset_get(EFFECT)["previewable"] is True
    preview = controller.asset_preview(EFFECT)
    assert preview.scene is not controller.project.scene and preview.drawn
    assert all(entry.owner is None for entry in preview.scene.entries)

    splits = controller.asset_preview_info(SPLIT_EFFECT)["splits"]
    assert [s["name"] for s in splits] == ["01", "02", "03", "04", "05"]
    assert splits[1] == {"name": "02", "start": 63, "end": 106, "last_frame": 43}
    assert controller.asset_preview(SPLIT_EFFECT, split="02").last_frame == 43
    error = _code("SPLIT_NOT_FOUND", controller.asset_preview, SPLIT_EFFECT, split="99")
    assert error.details["available"] == ["01", "02", "03", "04", "05"]
    played = controller.asset_preview_info(EFFECT, animation="whs0096.pck/whs0096_aa1.xc")
    assert played["animation"] == "whs0096.pck/whs0096_aa1.xc" and played["chosen"]
    error = _code("NOT_AN_ANIMATION", controller.asset_preview, EFFECT, animation="whs0096.pck/whs0096_cam.xv")
    assert "whs0096.pck/whs0096_aa1.xc" in error.details["animations"]
    _code("NOTHING_TO_RENDER", controller.asset_preview, "whs0096.pck/whs0096_cam.xv")


def test_preview_render(effects):
    controller = effects
    controller.player.seek(5)
    controller.project.dirty = False
    view = controller.camera.view
    target, frame, revision = view.target.copy(), controller.player.frame, controller.project.scene.revision

    png, info = controller.asset_preview_render(SPLIT_EFFECT, frame=61, width=200, height=120)
    first = _pixels(png)
    assert first.shape == (120, 200, 3) and first.std() > 0
    assert info["frame"] == 61 and info["last_frame"] == 234 and "warnings" not in info
    later = _pixels(controller.asset_preview_render(SPLIT_EFFECT, frame=120, width=200, height=120)[0])
    assert later.std() > 0 and np.abs(first - later).mean() > 1, "two frames of an animated asset differ"
    assert controller.player.frame == frame and np.array_equal(view.target, target), "the player does not move"
    assert controller.project.scene.revision == revision and not controller.project.dirty

    # The default frame is the busiest one; out of range frames are drawn clamped, with a warning
    assert controller.asset_preview_render(EFFECT, width=40, height=24)[1]["frame"] == \
        controller.asset_preview_info(EFFECT)["busiest_frame"]
    _, far = controller.asset_preview_render(EFFECT, frame=900, width=40, height=24)
    assert far["frame"] == 234 and "outside the animation" in far["warnings"][0]

    # A split plays from its start: its frame 0 is frame 63 of the whole animation. Drawn without multisampling: the
    # resolve of a multisampled image may change a few edge pixels by 1 level from one draw of the same scene to the
    # next, so only single-sampled images are equal pixel for pixel
    camera = {"yaw": 20, "pitch": 10, "distance": 60, "target": [0, 0, 0], "antialias": False}
    split = controller.asset_preview_render(SPLIT_EFFECT, frame=0, split="02", width=120, height=72, **camera)
    whole = controller.asset_preview_render(SPLIT_EFFECT, frame=63, width=120, height=72, **camera)
    assert split[1]["split"] == "02" and split[1]["last_frame"] == 43
    assert np.array_equal(_pixels(split[0]), _pixels(whole[0]))

    # Options
    plain = _pixels(controller.asset_preview_render(EFFECT, frame=10, width=40, height=24, background="#ff0000")[0])
    assert tuple(plain[0, 0]) == (255, 0, 0)
    _code("INVALID_ARGUMENT", controller.asset_preview_render, EFFECT, background="red")
    _code("INVALID_ARGUMENT", controller.asset_preview_render, EFFECT, width=0)
    _code("INVALID_ARGUMENT", controller.asset_preview_render, EFFECT, pitch=95)
    _code("INVALID_ARGUMENT", controller.asset_preview_render, EFFECT, distance=0)
    _code("INVALID_ARGUMENT", controller.asset_preview_render, EFFECT, framing="top")


def _in_view(view, low, high):
    """The corners of the box (low, high) project inside the view."""
    corners = np.array([[x, y, z, 1.0] for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])])
    clip = corners @ (np.asarray(view.projection) @ np.asarray(view.view)).T
    ndc = clip[:, :3] / clip[:, 3:4]
    return bool(np.all(clip[:, 3] > 0) and np.all(np.abs(ndc[:, :2]) <= 1.0001))


def test_preview_camera(effects):
    controller = effects
    preview = controller.asset_preview(EFFECT)
    busiest = preview.busiest_frame()
    view_at = controller._preview_camera(preview)
    assert _in_view(view_at(busiest, 400, 240), *preview.bounds(busiest)), "auto-framing keeps the object in view"
    framed = controller._preview_camera(preview, framing="frame")
    for frame in (0, 60, 120, 234):
        assert _in_view(framed(frame, 400, 240), *preview.bounds(frame))

    _, info = controller.asset_preview_render(EFFECT, frame=10, width=40, height=24, yaw=30, pitch=-20, distance=55,
                                              target=[1, 2, 3], fov=50)
    camera = info["camera"]
    assert (camera["yaw"], camera["pitch"], camera["distance"], camera["fov"]) == pytest.approx((30, -20, 55, 50))
    assert camera["target"] == [1, 2, 3] and not info["follow"]
    eye = np.array([1, 2, 3]) + 55 * np.array([math.cos(math.radians(-20)) * math.sin(math.radians(30)),
                                               math.sin(math.radians(-20)),
                                               math.cos(math.radians(-20)) * math.cos(math.radians(30))])
    assert camera["eye"] == pytest.approx(list(eye), abs=1e-3)
    _, auto = controller.asset_preview_render(EFFECT, frame=10, width=40, height=24)
    assert (auto["camera"]["yaw"], auto["camera"]["pitch"]) == pytest.approx((0, 8))
    _, followed = controller.asset_preview_render(EFFECT, frame=10, width=40, height=24, follow=True)
    assert followed["follow"] and followed["camera"]["target"] == pytest.approx(
        [round(float(v), 4) for v in preview.center(10)], abs=1e-3)


def test_preview_sheet_and_video(effects, tmp_path):
    controller = effects
    png, info = controller.asset_preview_contact_sheet(EFFECT, frames=[0, 60, 900], columns=2, width=80, height=48)
    assert _pixels(png).shape == (96, 160, 3) and info["frames"] == [0, 60, 234] and info["rows"] == 2
    assert info["warnings"] and info["columns"] == 2
    _, spread = controller.asset_preview_contact_sheet(SPLIT_EFFECT, split="05", width=40, height=24)
    assert spread["frames"][-1] == 24 and len(spread["frames"]) == 8
    _code("INVALID_ARGUMENT", controller.asset_preview_contact_sheet, EFFECT, frames=[0], step=3)

    path = str(tmp_path / "effect.mp4")
    result = controller.asset_preview_video(EFFECT, path, start=200, end=500, width=64, height=40)
    assert result["path"] == path and (result["start"], result["end"], result["frames"]) == (200, 234, 35)
    assert os.path.getsize(path) == result["size"] and result["warnings"] and result["asset"] == EFFECT
    _code("FILE_EXISTS", controller.asset_preview_video, EFFECT, path, overwrite=False)
    _code("INVALID_ARGUMENT", controller.asset_preview_video, EFFECT, start=30, end=10)
    temporary = controller.asset_preview_video(SPLIT_EFFECT, split="05", width=64, height=40)
    assert temporary["temporary"] and temporary["frames"] == 25 and os.path.isfile(temporary["path"])
    os.remove(temporary["path"])


# Over MCP (the window's transport, an owner thread: the video is drawn on it from the job's worker thread)

def test_preview_over_mcp(fixtures, engine, tmp_path):
    import base64
    import json
    import threading
    from studio_mcp.dispatch import OwnerThread
    from studio_mcp.server import HttpServer, build_server
    from test_mcp_server import _client
    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                       call_on_owner=owner)).result()
    owner.submit(controller.import_files, [fixtures.path("effect")]).result()
    http = HttpServer(build_server(controller, owner.submit), port=0).start()

    async def session():
        async with _client(http) as client:
            result = await client.call_tool("asset_preview_info", {"path": EFFECT})
            assert not result.is_error and result.structured_content["last_frame"] == 234
            result = await client.call_tool("asset_preview", {"path": EFFECT, "frame": 12, "width": 64, "height": 40})
            image = next(content for content in result.content if content.type == "image")
            assert Image.open(io.BytesIO(base64.b64decode(image.data))).size == (64, 40)
            assert result.structured_content["frame"] == 12
            result = await client.call_tool("asset_preview_video", {"path": EFFECT, "start": 0, "end": 4,
                                                                    "width": 32, "height": 24})
            assert not result.is_error, result.content
            job = result.structured_content
            assert job["status"] == "done" and job["result"]["frames"] == 5
            os.remove(job["result"]["path"])
            result = await client.call_tool("asset_preview", {"path": "nothing.png"})
            assert result.is_error and json.loads(result.content[0].text)["code"] == "ASSET_NOT_FOUND"

    try:
        asyncio.run(session())
    finally:
        http.stop()
        owner.stop()


# The dialog of Asset > Open, offscreen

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
    window.controller.project.dirty = False
    window.close()


def test_asset_player_dialog(fixtures, engine, window):
    from gui import asset_windows
    window, app = window
    controller = window.controller
    controller.import_files([fixtures.path("effect"), fixtures.path("package")])
    asset = controller.find(SPLIT_EFFECT)
    dialog = asset_windows.AssetPlayer(window, asset)
    try:
        assert dialog.last_frame == 234 and dialog.slider.maximum() == 234
        assert dialog.frame == controller.asset_preview_info(SPLIT_EFFECT)["busiest_frame"]
        assert not dialog.splits.isHidden() and dialog.splits.count() == 6

        # What the dialog draws is what asset.preview renders by default
        view = dialog.view.view
        view.width, view.height = 200, 120
        view.update_orbit()
        shown = dialog.offscreen.render(dialog.scene, view, dialog.frame, 200, 120)
        rendered = _pixels(controller.asset_preview_render(SPLIT_EFFECT, width=200, height=120)[0])
        assert shown.std() > 0 and np.abs(shown.astype(np.int16) - rendered).mean() < 1.0

        dialog.splits.setCurrentIndex(dialog.splits.findData("02"))
        assert dialog.preview.split["name"] == "02" and dialog.last_frame == 43 and dialog.slider.maximum() == 43
        view.width, view.height = 200, 120
        view.update_orbit()
        shown = dialog.offscreen.render(dialog.scene, view, dialog.frame, 200, 120)
        rendered = _pixels(controller.asset_preview_render(SPLIT_EFFECT, split="02", width=200, height=120)[0])
        assert np.abs(shown.astype(np.int16) - rendered).mean() < 1.0, "a split opens on the view asset.preview draws"
        dialog.seek(40)
        assert dialog.label.text().startswith("frame 40 / 43")
        dialog.animations.setCurrentIndex(dialog.animations.findData("whs0096.pck/whs0096_aa1.xc"))
        assert dialog.preview.animation.path == "whs0096.pck/whs0096_aa1.xc" and dialog.preview.split is None
        dialog.animations.setCurrentIndex(0)
        assert dialog.preview.animation is None
        dialog.toggle_play()
        dialog._tick()
        assert dialog.playing
        dialog.toggle_play()
        assert dialog.view.grab().width() > 0
    finally:
        dialog.done(0)
    assert asset_windows.can_open(asset) and not asset_windows.can_open(controller.find("whs0096.pck/whs0096_cam.xv"))


def test_preview_follows_an_edit(fixtures, engine, controller):
    """An archive edited (archive_edit) is previewed as edited at once: the recipe "edit a mesh, check it alone"."""
    path = controller.import_files([fixtures.path("model")])["added"][0]
    controller.preferences_set("allow_scripts", True)
    camera = {"frame": 0, "width": 120, "height": 72, "antialias": False}   # equal pixels: see test_preview_render
    before, info = controller.asset_preview_render(path, **camera)
    fixed = {key: info["camera"][key] for key in ("yaw", "pitch", "distance", "target")}
    assert np.array_equal(_pixels(controller.asset_preview_render(path, **camera, **fixed)[0]), _pixels(before))
    controller.archive_edit(path, "mesh = archive.mesh(0)\nmesh.positions[:] *= 0.5\narchive.save_mesh(mesh)\n")
    after = _pixels(controller.asset_preview_render(path, **camera, **fixed)[0])
    assert np.abs(after - _pixels(before)).mean() > 1
