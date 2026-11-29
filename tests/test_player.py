"""The player and the camera of the controller (core/player.py), headless, and its renders without a window."""
import io
import os

import numpy as np
import pytest
from PIL import Image

from core import model
from conftest import REFERENCES
from core.controller import CANCELLED, ControllerError, StudioController
from core.player import FREE, GAME, MonotonicClock, PlayerState, VirtualClock, copy_view, parse_timecode, timecode
from core.preferences import Preferences
from core.scene import View


def _png(width=40, height=20, color=(255, 0, 0, 255)):
    stream = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(stream, "PNG")
    return stream.getvalue()


def _code(code, function, *args, **kwargs):
    with pytest.raises(ControllerError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


class Recorder:
    """The signals of the player and the camera, in order."""

    NAMES = ("frame_changed", "player_changed", "camera_changed")

    def __init__(self, controller):
        self.items = []
        for name in self.NAMES:
            getattr(controller, name).connect(lambda *args, name=name: self.items.append((name, args)))

    def frames(self):
        return [args[0] for name, args in self.items if name == "frame_changed"]

    def count(self, name):
        return sum(1 for event, _ in self.items if event == name)

    def clear(self):
        self.items.clear()


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model.shutdown_pool()


@pytest.fixture
def preferences(tmp_path):
    return Preferences(str(tmp_path / "studio_render.ini"))


@pytest.fixture
def controller(preferences):
    return StudioController("IE4", preferences)


@pytest.fixture
def timed(controller):
    """A controller whose scene lasts 91 frames (0 to 90): a picture in the timeline, no game data needed."""
    controller.import_bytes("card.png", _png())
    controller.layer_add("card.png", 0, 91)
    controller.player.seek(0)
    return controller


# Timecodes


def test_timecode():
    assert timecode(0) == "00:00:00"
    assert timecode(30 * 61 + 7) == "01:01:07"
    assert parse_timecode("01:01:07") == 30 * 61 + 7
    assert parse_timecode("02:15") == 75
    assert parse_timecode("x") is None and parse_timecode("1:2:3:4") is None


# Player


def test_empty_player(controller):
    state = controller.player.player_get()
    assert state["frame"] == 0 and state["last_frame"] == 0 and state["playing"] is False
    assert state["speed"] == 1.0 and state["loop"] is True and state["split"] is None and state["cut"] is None
    assert controller.player.realtime is False


def test_seek(timed):
    player, recorder = timed.player, Recorder(timed)
    assert player.last_frame == 90
    assert player.seek(40)["frame"] == 40
    assert player.seek(500)["frame"] == 90
    assert player.seek(-5)["frame"] == 0
    player.seek(0)
    assert recorder.frames() == [40, 90, 0], "frame_changed only when the frame changes"
    assert player.seek_timecode("00:01:05")["frame"] == 35
    _code("INVALID_ARGUMENT", player.seek_timecode, "1 s")
    _code("INVALID_ARGUMENT", player.seek, "x")
    assert player.step(3)["frame"] == 38
    assert player.step(-40)["frame"] == 0
    assert player.step_seconds(2)["frame"] == 60
    assert player.step_seconds(-0.5)["frame"] == 45
    assert player.go_end()["frame"] == 90
    assert player.go_start()["frame"] == 0
    assert player.player_get()["timecode"] == "00:00:00"


def test_play_until_headless(timed):
    player, recorder = timed.player, Recorder(timed)
    state = player.play(until_frame=45)
    assert state["frame"] == 45 and state["playing"] is False and state["until_frame"] is None
    assert recorder.frames() == list(range(1, 46)), "played frame by frame"
    assert recorder.count("player_changed") == 2, "started, then stopped"
    # With loop, a frame before the current one is reached after the end
    recorder.clear()
    player.seek(80)
    assert player.play(until_frame=10)["frame"] == 10
    assert recorder.frames()[:12] == list(range(80, 91)) + [0], "seek 80, then the frames to the end and 0"
    # Without loop, the playback stops at the end
    player.set_loop(False)
    player.seek(80)
    state = player.play(until_frame=10)
    assert state["frame"] == 90 and state["playing"] is False
    # At the end, the playback starts again from 0
    assert player.play(until_frame=5)["frame"] == 5
    _code("INVALID_ARGUMENT", player.play, until_frame="x")


def test_advance_and_speed(timed):
    player = timed.player
    player.play()
    assert player.playing
    assert player.advance(1.0)["frame"] == 30
    player.set_speed(2)
    assert player.advance(0.5)["frame"] == 60
    player.set_speed(0.5)
    assert player.advance(1.0)["frame"] == 75
    # The loop goes back to 0 after the last frame
    player.set_speed(1)
    assert player.advance(1.0)["frame"] == 14
    assert player.toggle()["playing"] is False
    assert player.advance(1.0)["frame"] == 14, "a paused player does not move"
    for speed in (0.1, 3, "x", None):
        _code("INVALID_ARGUMENT", player.set_speed, speed)
    assert player.player_get()["speed"] == 1.0


def test_real_time_clock(timed):
    player = PlayerState(timed, MonotonicClock())
    player.refresh()
    assert player.realtime
    assert player.play()["playing"] is True, "play returns at once"
    player.tick(1.0)
    assert player.frame == 30
    player.until_frame = 40
    player.tick(1.0)
    assert player.frame == 40 and not player.playing
    _code("INVALID_ARGUMENT", player.advance, 1.0)


def test_virtual_clock():
    clock = VirtualClock()
    clock.advance(0.25)
    clock.advance(-3)
    assert clock.restart() == 0.25 and clock.restart() == 0.0


def test_refresh_keeps_the_frame_inside(timed):
    player, recorder = timed.player, Recorder(timed)
    player.seek(80)
    timed.layer_update("card.png", duration=51)
    assert player.last_frame == 50 and player.frame == 50
    assert recorder.frames() == [80, 50]


def test_new_project_resets_the_player(timed):
    player = timed.player
    player.seek(30)
    player.play()
    player.set_speed(2)
    timed.camera.set_mode(FREE)
    timed.new_project(discard_changes=True)
    state = player.player_get()
    assert state["frame"] == 0 and state["playing"] is False and state["last_frame"] == 0
    assert state["speed"] == 2.0, "the speed is a setting of the player, it stays"
    assert timed.camera.mode == GAME


def test_splits_and_cuts(fixtures, engine, controller):
    controller.import_files([fixtures.path("package")])
    player = controller.player
    assert player.splits and player.last_frame > 0
    name, start, end = player.splits[1]
    state = player.seek_split(name, 2)
    assert state["frame"] == start + 2
    assert state["split"] == {"index": 1, "name": name, "start": start, "end": end, "offset": 2}
    error = _code("SPLIT_NOT_FOUND", player.seek_split, "nope")
    assert name in error.details["splits"]
    cut = state["cut"]
    assert cut is not None and cut["label"].startswith(os.path.splitext(cut["archive"])[0])
    assert cut["start"] <= state["frame"] < cut["start"] + cut["frame_count"]
    cameras = controller.camera.list_game_cameras()
    assert cameras["cameras"][cut["index"]]["start"] == cut["start"]
    assert cameras["frame_count"] == controller.project.scene.camera_frame_count + 1


# Camera


def test_camera_modes_and_pose(controller):
    camera, recorder = controller.camera, Recorder(controller)
    state = camera.camera_get()
    assert state["mode"] == GAME and state["drawn"] == FREE and state["game"] is None
    assert state["free"]["pitch"] == 90.0 and state["free"]["distance"] == 100.0, "from above the origin"
    _code("INVALID_ARGUMENT", camera.set_mode, "orbit")
    state = camera.set_pose((0, 0, 10), (0, 0, 0), fov=30, roll=5)
    assert state["mode"] == FREE
    assert state["free"]["eye"] == pytest.approx([0, 0, 10]) and state["free"]["target"] == [0, 0, 0]
    assert state["free"]["fov"] == pytest.approx(30) and state["free"]["roll"] == pytest.approx(5)
    _code("INVALID_ARGUMENT", camera.set_pose, (0, 0), (0, 0, 0))
    _code("INVALID_ARGUMENT", camera.set_pose, (0, 0, 1), (0, 0, 0), fov=200)
    assert recorder.count("camera_changed") == 1
    assert camera.reset(GAME)["mode"] == GAME
    assert camera.reset(FREE)["free"]["pitch"] == 90.0
    _code("INVALID_ARGUMENT", camera.reset, "x")


def test_orbit(controller):
    camera = controller.camera
    camera.set_pose((0, 0, 10), (0, 0, 0))
    state = camera.orbit(yaw=90, pitch=0, distance=20, target=(1, 2, 3))
    assert state["free"]["eye"] == pytest.approx([21, 2, 3])
    state = camera.orbit(d_yaw=-90, d_pitch=200)
    assert state["free"]["yaw"] == pytest.approx(0) and state["free"]["pitch"] == pytest.approx(90), "pitch clamped"
    camera.orbit(pitch=0)
    assert camera.orbit(zoom_steps=1)["free"]["distance"] == pytest.approx(18)
    # pan moves the target along the screen: right is +x when looking down -z
    assert camera.orbit(pan=(2, 1))["free"]["target"] == pytest.approx([3, 3, 3])
    for arguments in ({"distance": 0}, {"yaw": "x"}, {"pan": (1,)}, {"target": (1, 2)}):
        _code("INVALID_ARGUMENT", camera.orbit, **arguments)


def test_mouse_gestures_match_the_view(controller):
    """drag and wheel are View.orbit, View.pan and View.zoom, as the window did."""
    camera = controller.camera
    camera.set_pose((3, 4, 10), (0, 1, 0))
    expected = copy_view(camera.view)
    camera.view.update_orbit()
    expected.update_orbit()
    camera.drag(12, -7)
    expected.orbit(12, -7)
    camera.drag(5, 3, pan=True)
    expected.pan(5, 3)
    camera.wheel(2)
    expected.zoom(2)
    for name in ("yaw", "pitch", "distance", "near", "far"):
        assert getattr(camera.view, name) == getattr(expected, name)
    assert np.array_equal(camera.view.target, expected.target)


def test_keep_view_from_the_game_camera(fixtures, engine, controller):
    controller.import_files([fixtures.path("camera")])
    camera = controller.camera
    controller.player.seek(5)
    location, aim, fov, roll = controller.project.scene.camera_at(5)
    state = camera.camera_get()
    assert state["drawn"] == GAME and state["game"]["location"] == pytest.approx(list(location), abs=1e-3)
    assert state["game"]["far"] == controller.project.scene.game_camera_far == 6000.0
    rendered = controller._render_view(5, 400, 240, GAME)
    assert np.allclose(rendered.projection, View.perspective(fov, 400 / 240, 1.0, 6000.0)), "renders clip at 6000"
    camera.set_mode(FREE, keep_view=True)
    assert np.allclose(camera.view.target, aim) and np.allclose(camera.view.eye(), location)
    camera.set_mode(GAME)
    camera.drag(10, 0)
    assert camera.mode == FREE and np.allclose(camera.view.target, aim), "a gesture starts from the game camera"
    camera.reset(FREE)
    expected = View()
    expected.set_pose(*controller.project.scene.cameras[0].at(0))
    assert camera.view.distance == pytest.approx(expected.distance)


def test_frame_all(fixtures, engine, controller):
    controller.import_files([fixtures.path("model")])
    state = controller.camera.frame_all()
    low, high = controller.project.scene.bounds(0.0)
    assert state["mode"] == FREE
    assert state["free"]["target"] == pytest.approx(list((np.asarray(low) + np.asarray(high)) / 2), abs=1e-3)
    assert state["free"]["roll"] == 0 and state["free"]["fov"] == pytest.approx(40)


def test_first_cameras_place_the_free_camera(fixtures, engine, controller):
    assert controller.camera.camera_get()["free"]["pitch"] == 90.0
    controller.import_files([fixtures.path("camera")])
    expected = View()
    expected.set_pose(*controller.project.scene.cameras[0].at(0))
    assert controller.camera.view.yaw == pytest.approx(expected.yaw)
    assert controller.camera.placed


# Renders without a window


# name: (fixture keys, frame, free camera framed at frame 0 then orbit arguments, or "game")
SCENES = {
    "model_orbit": (["model"], 0, {"yaw": 35, "pitch": 15}),
    "effect_frame_12": (["effect"], 12, {"yaw": 0, "pitch": 8, "zoom_steps": 1}),
    "package_game_camera": (["package"], 40, "game"),
}


@pytest.mark.parametrize("name", SCENES)
def test_render_frame_matches_the_references(fixtures, engine, controller, name):
    """render_frame without antialiasing draws what gui/main.py --screenshot drew for the references of test_render.py."""
    keys, frame, camera = SCENES[name]
    reference = os.path.join(REFERENCES, name + ".png")
    if not os.path.isfile(reference):
        pytest.skip(f"no reference for {name}: run python -m pytest tests/test_render.py --update-references")
    controller.import_files([fixtures.path(key) for key in keys])
    if camera == "game":
        controller.camera.set_mode(GAME)
    else:
        controller.camera.frame_all()
        controller.camera.orbit(**camera)
    controller.player.seek(frame)
    png = controller.render_frame(None, 400, 240, antialias=False)
    with Image.open(io.BytesIO(png)) as image:
        pixels = np.asarray(image.convert("RGB"), dtype=np.int16)
    with Image.open(reference) as image:
        expected = np.asarray(image.convert("RGB"), dtype=np.int16)
    difference = np.abs(pixels - expected)
    assert difference.mean() <= 1.5 and (difference.max(axis=2) > 48).mean() <= 0.005


def test_render_frame(fixtures, engine, controller):
    controller.import_files([fixtures.path("package")])
    controller.player.seek(40)
    view = copy_view(controller.camera.view)
    png = controller.render_frame()
    with Image.open(io.BytesIO(png)) as image:
        assert image.size == (800, 480)
        game = np.asarray(image.convert("RGB"))
    assert game.std() > 0
    free = controller.render_pixels(camera="free", width=200, height=120)
    assert free.shape == (120, 200, 3)
    assert not np.array_equal(controller.render_pixels(camera="game", width=200, height=120), free)
    assert controller.player.frame == 40 and np.array_equal(controller.camera.view.target, view.target), \
        "a render does not move the player or its camera"
    _code("INVALID_ARGUMENT", controller.render_frame, camera="top")
    _code("INVALID_ARGUMENT", controller.render_frame, width=0)


def test_render_layers(controller):
    """The pictures of the timeline are drawn over the scene (layers=False leaves them out)."""
    controller.import_bytes("card.png", _png(400, 240, (0, 255, 0, 255)))
    controller.layer_add("card.png", 0, 10)
    with_layers = controller.render_pixels(0, 100, 60)
    without = controller.render_pixels(0, 100, 60, layers=False)
    assert tuple(with_layers[30, 50]) == (0, 255, 0)
    assert tuple(without[30, 50]) != (0, 255, 0)


def test_export_mp4(controller, tmp_path):
    controller.import_bytes("card.png", _png(400, 240, (0, 0, 255, 255)))
    controller.layer_add("card.png", 0, 6)
    toasts = []
    controller.toast.connect(toasts.append)
    path = str(tmp_path / "clip")
    result = controller.export_mp4(path, width=160, height=96)
    assert result["path"] == path + ".mp4" and result["frames"] == 6
    assert os.path.getsize(result["path"]) == result["size"] > 0
    assert "exported" in toasts[-1]
    _code("FILE_EXISTS", controller.export_mp4, path, overwrite=False)
    _code("INVALID_ARGUMENT", controller.export_mp4, str(tmp_path / "missing" / "clip.mp4"))

    # Cancelled from the progress callback: no file is left
    cancelled = str(tmp_path / "cancelled.mp4")
    _code("CANCELLED", controller.export_mp4, cancelled, width=160, height=96, progress=lambda job: job.cancel())
    assert not os.path.exists(cancelled)
    assert any(job.status == CANCELLED for job in controller.jobs.list())

    # wait=False: a job (headless, the frames are drawn by the call_on_owner of the controller)
    job = controller.export_mp4(str(tmp_path / "job.mp4"), wait=False, width=160, height=96)
    done = controller.job_wait(job["id"], timeout=60)
    assert done["status"] == "done" and done["result"]["frames"] == 6
    assert os.path.getsize(done["result"]["path"]) > 0


def mp4_sample_count(path):
    """The number of video frames of an .mp4 written by video.Mp4Writer: the sample count of its stsz box."""
    import struct
    with open(path, "rb") as stream:
        data = stream.read()
    position = data.find(b"stsz")
    assert position > 0, "no stsz box"
    # stsz: version and flags, sample size, sample count
    return struct.unpack(">I", data[position + 12:position + 16])[0]


def test_export_mp4_range_and_temporary_file(timed, tmp_path):
    full = timed.export_mp4(str(tmp_path / "full.mp4"), width=64, height=40)
    assert full["frames"] == 91 and (full["start"], full["end"]) == (0, 90) and not full["temporary"]
    assert mp4_sample_count(full["path"]) == 91
    part = timed.export_mp4(width=64, height=40, start=10, end=19)
    assert part["temporary"] and part["path"].endswith(".mp4") and os.path.isfile(part["path"])
    assert part["frames"] == 10 and (part["start"], part["end"]) == (10, 19)
    assert mp4_sample_count(part["path"]) == 10
    assert timed.export_mp4(width=64, height=40, start=90)["frames"] == 1
    assert timed.export_mp4(width=64, height=40, end=4)["frames"] == 5
    _code("INVALID_ARGUMENT", timed.export_mp4, width=64, height=40, start=20, end=10)
    _code("INVALID_ARGUMENT", timed.export_mp4, width=64, height=40, end=91)
    _code("INVALID_ARGUMENT", timed.export_mp4, width=64, height=40, start=-1)
    # The job (wait=False) follows the range too
    job = timed.export_mp4(wait=False, width=64, height=40, start=5, end=7)
    done = timed.job_wait(job["id"], timeout=60)
    assert done["status"] == "done" and done["result"]["frames"] == 3 and mp4_sample_count(done["result"]["path"]) == 3


def test_frame_warnings(timed):
    assert timed.frame_warnings([0, 90, None]) == []
    warnings = timed.frame_warnings([-3, 120])
    assert len(warnings) == 2 and "frame 0 is drawn" in warnings[0] and "frame 90 is drawn" in warnings[1]
    assert timed.frame_range() == (0, 90) and timed.frame_range(5, 5) == (5, 5)
