"""The player of the window without the window: the frame and the playback (PlayerState), the camera (CameraState).

Both belong to a StudioController and read its project. They change through methods with explicit parameters, refuse
with ControllerError, and tell what changed through the signals of the controller: frame_changed(frame) and
player_changed() for the player, camera_changed() for the camera.

The playback reads a clock: restart() gives the seconds since the previous restart. The window drives tick() from a
QTimer on a MonotonicClock; headless, a VirtualClock moves only with advance(seconds), and play(until_frame) plays
there at once, frame by frame.
"""
import math
import os
import re
import time

import numpy as np

from core.controller import ControllerError, number
from core.scene import View

FPS = 30
SPEEDS = (0.25, 0.5, 1.0, 1.5, 2.0)
GAME = "game"
FREE = "free"
CAMERA_MODES = (GAME, FREE)


def two(value):
    return f"{int(value):02d}"


def timecode(frame):
    """MM:SS:FF at 30 fps, as the transport shows it."""
    seconds, sub = divmod(int(frame), FPS)
    minutes, seconds = divmod(seconds, 60)
    return f"{two(minutes)}:{two(seconds)}:{two(sub)}"


def parse_timecode(text):
    """Frame of "MM:SS:FF" or "SS:FF" (the frames are the last number), None when it is not one."""
    match = re.fullmatch(r"\s*(?:(\d+):)?(\d+):(\d+)\s*", str(text))
    if match is None:
        return None
    minutes, seconds, frames = int(match.group(1) or 0), int(match.group(2)), int(match.group(3))
    return (minutes * 60 + seconds) * FPS + frames


# Clocks


class MonotonicClock:
    """Real time (the window)."""

    def __init__(self):
        self._last = time.perf_counter()

    def restart(self):
        now = time.perf_counter()
        elapsed, self._last = now - self._last, now
        return elapsed


class VirtualClock:
    """Time that moves only when told (headless): advance(seconds), then restart() returns what was advanced."""

    def __init__(self):
        self.now = 0.0
        self._last = 0.0

    def advance(self, seconds):
        self.now += max(0.0, float(seconds))

    def restart(self):
        elapsed, self._last = self.now - self._last, self.now
        return elapsed


# Player


class PlayerState:
    """The frame shown, the playback (playing, speed, loop) and what the scene gives them: the last frame, the
    splits, the cut of the game camera. refresh() reads the scene again after a change (the controller calls it)."""

    def __init__(self, controller, clock=None):
        self.controller = controller
        self.clock = clock if clock is not None else VirtualClock()
        self.frame = 0
        self.position = 0.0         # frame of the playback, between two frames
        self.playing = False
        self.speed = 1.0
        self.loop = True
        self.until_frame = None     # the playback stops there (play(until_frame))
        self.last_frame = 0
        self.splits = []            # [(name, first frame, last frame)]

    @property
    def project(self):
        return self.controller.project

    @property
    def realtime(self):
        """The clock is real time: play() starts the playback and returns, tick() moves it."""
        return not isinstance(self.clock, VirtualClock)

    def _set_frame(self, frame):
        frame = int(max(0, min(self.last_frame, frame)))
        changed = frame != self.frame
        self.frame = frame
        if changed:
            self.controller.frame_changed.emit(frame)
        return changed

    def refresh(self):
        """The last frame and the splits of the scene as it is now; the frame stays inside."""
        project = self.project
        self.splits = project.splits()
        self.last_frame = max(project.scene.frame_count, project.layers_end(), 0)
        if self.frame > self.last_frame:
            self._set_frame(self.last_frame)
            self.position = float(self.frame)

    def reset(self):
        """Another project: stopped, frame 0."""
        self.playing = False
        self.until_frame = None
        self.refresh()
        self.frame = 0
        self.position = 0.0
        self.controller.frame_changed.emit(0)
        self.controller.player_changed.emit()

    # Queries

    def split_index(self, frame):
        for index, (_, a, b) in enumerate(self.splits):
            if a <= frame <= b:
                return index
        return None

    def cut_at(self, frame):
        """The game camera at a frame: its archive, its rank (a cut of the script, or its rank in its archive), and the
        label of the player ("whs0001_cam · cut 2/5"); None without camera."""
        scene = self.project.scene
        index, local = scene.camera_index_at(frame)
        if index is None:
            return None
        played = scene.played_cameras()
        track = played[index]
        archive = os.path.splitext(track.archive)[0]
        if played is not scene.cameras:
            # The script of a template orders the cameras: its cuts are counted
            rank, count, label = index, len(played), f"{archive} · cut {index + 1}/{len(played)}"
        else:
            same = [c for c in played if c.owner is track.owner]
            rank, count = same.index(track), len(same)
            label = f"{archive} · {rank + 1}/{count}"
        return {
            "index": index,
            "rank": rank,
            "count": count,
            "archive": track.archive,
            "asset": track.owner.path if track.owner is not None else None,
            "start": scene.camera_starts()[index],
            "local_frame": int(local),
            "frame_count": track.frame_count + 1,
            "scripted": played is not scene.cameras,
            "label": label,
        }

    def player_get(self):
        frame = self.frame
        index = self.split_index(frame)
        split = None
        if index is not None:
            name, a, b = self.splits[index]
            split = {"index": index, "name": name, "start": a, "end": b, "offset": frame - a}
        return {
            "frame": frame,
            "last_frame": self.last_frame,
            "frame_count": self.last_frame + 1,
            "fps": FPS,
            "timecode": timecode(frame),
            "playing": self.playing,
            "speed": self.speed,
            "loop": self.loop,
            "until_frame": self.until_frame,
            "split": split,
            "splits": [{"name": name, "start": a, "end": b} for name, a, b in self.splits],
            "cut": self.cut_at(frame),
        }

    # Moving

    def seek(self, frame):
        """Goes to a frame, kept in [0, last_frame]."""
        try:
            frame = int(frame)
        except (TypeError, ValueError):
            raise ControllerError("INVALID_ARGUMENT", f"{frame!r} is not a frame number.")
        self._set_frame(frame)
        self.position = float(self.frame)
        self.clock.restart()
        return self.player_get()

    def seek_timecode(self, text):
        """Goes to "MM:SS:FF" (or "SS:FF") at 30 fps."""
        frame = parse_timecode(text)
        if frame is None:
            raise ControllerError("INVALID_ARGUMENT", f"{text!r} is not a timecode (MM:SS:FF).")
        return self.seek(frame)

    def seek_split(self, name, offset=0):
        """Goes to the first frame of a split (by name), plus offset frames."""
        for split_name, a, b in self.splits:
            if split_name == name:
                return self.seek(a + int(offset))
        raise ControllerError("SPLIT_NOT_FOUND", f"There is no split {name}.", name=name,
                              splits=[split_name for split_name, _, _ in self.splits])

    def step(self, frames):
        return self.seek(self.frame + int(frames))

    def step_seconds(self, seconds):
        return self.seek(self.frame + int(round(float(seconds) * FPS)))

    def go_start(self):
        return self.seek(0)

    def go_end(self):
        return self.seek(self.last_frame)

    # Playback

    def play(self, until_frame=None):
        """Plays from the frame shown (from 0 at the end). until_frame: the playback stops there.

        With a real time clock, the playback runs on tick() and play returns at once; with a virtual clock (headless),
        it plays now, frame by frame, until until_frame (or the end without loop)."""
        if until_frame is not None:
            try:
                until_frame = int(max(0, min(self.last_frame, int(until_frame))))
            except (TypeError, ValueError):
                raise ControllerError("INVALID_ARGUMENT", f"{until_frame!r} is not a frame number.")
        if self.frame >= self.last_frame:
            self._set_frame(0)
        if until_frame is not None and until_frame == self.frame:
            return self.player_get()
        self.position = float(self.frame)
        self.until_frame = until_frame
        self.playing = True
        self.clock.restart()
        self.controller.player_changed.emit()
        if not self.realtime and until_frame is not None:
            self._play_now()
        return self.player_get()

    def _play_now(self):
        """Headless playback: the virtual clock moves one frame at a time until the playback stops."""
        step = 1.0 / (FPS * self.speed)
        # At most two rounds of the scene: a loop that cannot reach until_frame still ends
        for _ in range(2 * (self.last_frame + 2)):
            if not self.playing:
                return
            self.clock.advance(step)
            self.tick()
        self.pause()

    def advance(self, seconds):
        """Headless: moves the virtual clock by seconds and plays them (nothing when stopped)."""
        if self.realtime:
            raise ControllerError("INVALID_ARGUMENT", "The player runs in real time here: it cannot be advanced.")
        if self.playing:
            self.clock.advance(seconds)
            self.tick()
        return self.player_get()

    def pause(self):
        if self.playing:
            self.playing = False
            self.until_frame = None
            self.controller.player_changed.emit()
        return self.player_get()

    def toggle(self):
        return self.pause() if self.playing else self.play()

    def tick(self, elapsed=None):
        """Plays the time elapsed since the previous tick (read from the clock when None)."""
        if not self.playing:
            return
        if elapsed is None:
            elapsed = self.clock.restart()
        before = self.position
        self.position += elapsed * FPS * self.speed
        wrapped = False
        if self.position > self.last_frame:
            if self.loop and self.last_frame > 0:
                self.position %= self.last_frame + 1
                wrapped = True
            else:
                self.position = float(self.last_frame)
                self._set_frame(self.last_frame)
                self.pause()
                return
        until = self.until_frame
        if until is not None and (before < until <= self.position if not wrapped else (until > before or until <= self.position)):
            self.position = float(until)
            self._set_frame(until)
            self.pause()
            return
        self._set_frame(int(self.position))

    def set_speed(self, speed):
        """Speed of the playback, from 0.25 to 2 (1 is 30 fps)."""
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            speed = None
        if speed is None or not SPEEDS[0] <= speed <= SPEEDS[-1]:
            raise ControllerError("INVALID_ARGUMENT", f"The speed goes from {SPEEDS[0]:g} to {SPEEDS[-1]:g}.")
        self.speed = speed
        self.position = float(self.frame)
        self.clock.restart()
        self.controller.player_changed.emit()
        return self.player_get()

    def set_loop(self, loop):
        self.loop = bool(loop)
        self.controller.player_changed.emit()
        return self.player_get()


# Camera


def _vector(value, name):
    try:
        vector = np.asarray(value, dtype=np.float64).reshape(3)
    except (TypeError, ValueError):
        raise ControllerError("INVALID_ARGUMENT", f"{name} is not a point (x, y, z).")
    if not np.all(np.isfinite(vector)):
        raise ControllerError("INVALID_ARGUMENT", f"{name} is not a point (x, y, z).")
    return vector


def copy_view(view):
    """A View with the same pose, its arrays copied."""
    copy = View()
    copy.__dict__.update({k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in view.__dict__.items()})
    return copy


class CameraState:
    """The camera of the player: the game camera of the scene (mode "game"), or the free camera (mode "free"), an
    orbit kept in view. Angles are in degrees in the methods and their results, distances in scene units."""

    def __init__(self, controller):
        self.controller = controller
        self.mode = GAME
        self.view = View()
        self.placed = False         # the free camera was placed on the cameras of the archives

    @property
    def project(self):
        return self.controller.project

    @property
    def frame(self):
        return self.controller.player.frame

    def _changed(self):
        self.controller.camera_changed.emit()

    def game_pose(self, frame=None):
        """(location, aim, vertical fov, roll) of the game camera at a frame, None without one."""
        return self.project.scene.camera_at(self.frame if frame is None else frame)

    def _pose_json(self, view):
        return {
            "eye": [round(float(v), 4) for v in view.eye()],
            "target": [round(float(v), 4) for v in view.target],
            "distance": round(float(view.distance), 4),
            "yaw": round(math.degrees(view.yaw), 4),
            "pitch": round(math.degrees(view.pitch), 4),
            "fov": round(math.degrees(view.fov), 4),
            "roll": round(math.degrees(view.roll), 4),
            "near": round(float(view.near), 4),
            "far": round(float(view.far), 4),
        }

    def camera_get(self):
        """The mode, the free camera, and the game camera at the frame shown (what is drawn in mode "game")."""
        pose = self.game_pose()
        game = None
        if pose is not None:
            location, aim, fov, roll = pose
            game = {"location": [round(float(v), 4) for v in location], "aim": [round(float(v), 4) for v in aim],
                    "fov": round(math.degrees(fov), 4), "roll": round(math.degrees(roll), 4),
                    "near": 1.0, "far": self.project.scene.game_camera_far,
                    "cut": self.controller.player.cut_at(self.frame)}
        return {
            "mode": self.mode,
            "drawn": GAME if self.mode == GAME and pose is not None else FREE,
            "free": self._pose_json(self.view),
            "game": game,
            "game_cameras": len(self.project.scene.played_cameras()),
        }

    def set_mode(self, mode, keep_view=False):
        """"game" (the cameras of the scene) or "free". keep_view: the free camera starts where the game camera is."""
        if mode not in CAMERA_MODES:
            raise ControllerError("INVALID_ARGUMENT", f"The camera mode is {' or '.join(CAMERA_MODES)}, not {mode!r}.")
        if mode == FREE and self.mode == GAME and keep_view:
            pose = self.game_pose()
            if pose is not None:
                self.view.set_pose(*pose)
        self.mode = mode
        self._changed()
        return self.camera_get()

    def _go_free(self):
        """A change of the free camera from the game camera starts where the game camera is."""
        if self.mode == GAME:
            self.set_mode(FREE, keep_view=True)

    def set_pose(self, location, aim, fov=None, roll=None):
        """The free camera at location, looking at aim (fov, roll in degrees: kept when None)."""
        location, aim = _vector(location, "location"), _vector(aim, "aim")
        fov = self.view.fov if fov is None else math.radians(number(fov, "fov"))
        roll = self.view.roll if roll is None else math.radians(number(roll, "roll"))
        if not 0.0 < fov < math.pi:
            raise ControllerError("INVALID_ARGUMENT", "The fov goes from 0 to 180 degrees.")
        self.view.set_pose(location, aim, fov, roll)
        self.mode = FREE
        self._changed()
        return self.camera_get()

    def orbit(self, yaw=None, pitch=None, distance=None, target=None, d_yaw=0.0, d_pitch=0.0, zoom_steps=0.0, pan=None):
        """Moves the free camera. Absolute: yaw, pitch (degrees), distance, target (x, y, z). Relative, after them:
        d_yaw, d_pitch (degrees), zoom_steps (positive is closer, 10% each), pan (right, up) in scene units along the
        screen. From the game camera, it starts where the game camera is."""
        values = {name: number(value, name) for name, value in
                  (("yaw", yaw), ("pitch", pitch), ("distance", distance)) if value is not None}
        d_yaw, d_pitch, zoom_steps = number(d_yaw, "d_yaw"), number(d_pitch, "d_pitch"), number(zoom_steps, "zoom_steps")
        target = _vector(target, "target") if target is not None else None
        if pan is not None:
            try:
                pan_right, pan_up = (number(v, "pan") for v in pan)
            except (TypeError, ValueError):
                raise ControllerError("INVALID_ARGUMENT", "pan is (right, up).")
        if values.get("distance", 1.0) <= 0:
            raise ControllerError("INVALID_ARGUMENT", "The distance must be positive.")
        self._go_free()
        view = self.view
        if "yaw" in values:
            view.yaw = math.radians(values["yaw"])
        if "pitch" in values:
            view.pitch = math.radians(values["pitch"])
        if "distance" in values:
            view.distance = values["distance"]
            view.near = max(view.distance / 1000.0, 0.01)
            view.far = max(view.distance * 100.0, 100.0)
        if target is not None:
            view.target = target
        view.yaw += math.radians(d_yaw)
        view.pitch = min(max(view.pitch + math.radians(d_pitch), -math.pi / 2), math.pi / 2)
        if zoom_steps:
            view.zoom(zoom_steps)
        if pan is not None:
            view.update_orbit()
            view.target = view.target + view.view[0, :3] * pan_right + view.view[1, :3] * pan_up
        self._changed()
        return self.camera_get()

    # The mouse of the window: pixels, as View.orbit, View.pan and View.zoom take them

    def drag(self, dx, dy, pan=False):
        """A drag in the view (left button: orbit, right button: pan), in pixels."""
        self._go_free()
        if pan:
            self.view.pan(dx, dy)
        else:
            self.view.orbit(dx, dy)
        self._changed()

    def wheel(self, steps):
        self._go_free()
        self.view.zoom(steps)
        self._changed()

    def frame_all(self):
        """The free camera framed on what is drawn at the frame shown, straight, with the default fov."""
        scene = self.project.scene
        if scene.visible_entries():
            low, high = scene.bounds(float(self.frame))
            self.view.frame_bounds(low, high)
            self.view.roll = 0.0
            self.view.fov = View().fov
        self.mode = FREE
        self._changed()
        return self.camera_get()

    def reset_free_view(self):
        """The free camera on the first frame of the first camera imported, otherwise from above the origin."""
        scene = self.project.scene
        if scene.cameras:
            self.view.set_pose(*scene.cameras[0].at(0))
        else:
            self.view.look_down(100.0)

    def reset(self, mode):
        """"game": back to the cameras of the scene, whatever was done with the free camera; "free": the free camera
        placed again (first camera imported, or from above)."""
        if mode == GAME:
            return self.set_mode(GAME)
        if mode == FREE:
            self.reset_free_view()
            return self.set_mode(FREE)
        raise ControllerError("INVALID_ARGUMENT", f"The camera mode is {' or '.join(CAMERA_MODES)}, not {mode!r}.")

    def project_reset(self):
        """Another project: game camera, the free camera placed on its cameras."""
        self.placed = bool(self.project.scene.cameras)
        self.reset_free_view()
        self.mode = GAME
        self._changed()

    def imported(self):
        """The first cameras imported place the free camera on them."""
        if self.project.scene.cameras and not self.placed:
            self.placed = True
            self.reset_free_view()
            self._changed()

    def list_game_cameras(self):
        """The cameras of the scene in the order they play (the cuts of a template script, or as imported)."""
        scene = self.project.scene
        played = scene.played_cameras()
        starts = scene.camera_starts()
        cameras = []
        for index, (start, track) in enumerate(zip(starts, played)):
            same = [c for c in scene.cameras if c.owner is track.owner]
            cameras.append({
                "index": index,
                "archive": track.archive,
                "asset": track.owner.path if track.owner is not None else None,
                "rank": same.index(track) if track in same else None,
                "hash": getattr(track, "hash", None),
                "start": start,
                "end": start + track.frame_count,
                "frame_count": track.frame_count + 1,
                "enabled": getattr(track, "enabled", True),
            })
        return {"scripted": played is not scene.cameras, "cameras": cameras,
                "frame_count": scene.camera_frame_count + 1 if played else 0}
