"""Operations on the player: the frame shown (30 fps) and the playback."""
from typing import Annotated

from pydantic import Field

from core.controller import ControllerError, StudioController
from ops.registry import Pending, operation, resource
from core.player import FPS

PLAY_MARGIN = 10.0      # seconds added to the playing time of player.play's default timeout


@operation("player.get")
def player_get(ctl: StudioController) -> dict:
    """The player: frame shown, last_frame, frame_count, fps (30), timecode MM:SS:FF, playing, speed, loop,
    until_frame (where the playback stops), the split and the camera cut at the frame, and every split of the
    timeline."""
    return ctl.player.player_get()


@operation("player.seek", mutates=True)
def player_seek(ctl: StudioController, frame: int | None = None, timecode: str | None = None,
                split: str | None = None, offset: int = 0) -> dict:
    """Moves the player (the window shows it at once) and returns player_get. Give exactly one of frame, timecode
    or split; the frame is kept in [0, last_frame]. Errors: SPLIT_NOT_FOUND, INVALID_ARGUMENT.

    Args:
        frame: frame number at 30 fps.
        timecode: "MM:SS:FF" or "SS:FF" at 30 fps.
        split: name of a split of the timeline: goes to its first frame, plus offset.
        offset: frames added to the start of the split (with split only).
    """
    given = [name for name, value in (("frame", frame), ("timecode", timecode), ("split", split)) if value is not None]
    if len(given) != 1:
        raise ControllerError("INVALID_ARGUMENT", "Give exactly one of frame, timecode or split.", given=given)
    if frame is not None:
        return ctl.player.seek(frame)
    if timecode is not None:
        return ctl.player.seek_timecode(timecode)
    return ctl.player.seek_split(split, offset)


@operation("player.step", mutates=True)
def player_step(ctl: StudioController, frames: int | None = None, seconds: float | None = None) -> dict:
    """Moves the player forward (positive) or back (negative) from the frame shown, kept in [0, last_frame]: the
    arrow keys of the window are 1 frame, J / L are 10 seconds. Give frames or seconds. Returns player_get.

    Args:
        frames: frames to move.
        seconds: seconds to move (30 frames each, rounded).
    """
    if (frames is None) == (seconds is None):
        raise ControllerError("INVALID_ARGUMENT", "Give either frames or seconds.")
    if frames is not None:
        return ctl.player.step(frames)
    return ctl.player.step_seconds(seconds)


@operation("player.play", mutates=True)
def player_play(ctl: StudioController, until_frame: int | None = None, timeout: float | None = None) -> dict:
    """Plays from the frame shown (from 0 when at the end) and returns player_get with reached (the frame shown is
    until_frame) and timed_out.

    With until_frame, it returns once that frame is reached and the playback stopped there: in the window that takes
    the real playing time; in a session or the console (virtual clock) the frames are played at once. Without
    until_frame, the playback goes on and it returns at once (in a session nothing moves until player_advance).

    Args:
        until_frame: frame where the playback stops (kept in [0, last_frame]); with loop on, it may wrap past the end.
        timeout: seconds to wait at most in the window (the playing time + 10 by default); the playback goes on after
            it and timed_out is true.
    """
    player = ctl.player
    target = None if until_frame is None else int(max(0, min(player.last_frame, until_frame)))
    player.play(until_frame)

    def result(timed_out=False):
        data = player.player_get()
        data["reached"] = target is not None and data["frame"] == target
        data["timed_out"] = timed_out
        return data

    if until_frame is None or not player.playing or not player.realtime:
        return result()
    if timeout is None:
        distance = (target - player.frame) % (player.last_frame + 1)
        timeout = distance / (FPS * player.speed) + PLAY_MARGIN
    return Pending(lambda: not player.playing, result, max(0.0, float(timeout)))


@operation("player.pause", mutates=True)
def player_pause(ctl: StudioController) -> dict:
    """Stops the playback on the frame shown. Returns player_get."""
    return ctl.player.pause()


@operation("player.toggle", mutates=True)
def player_toggle(ctl: StudioController) -> dict:
    """Plays when stopped (without until_frame), stops when playing (the space bar of the window). Returns
    player_get."""
    return ctl.player.toggle()


@operation("player.advance", mutates=True)
def player_advance(ctl: StudioController, seconds: Annotated[float, Field(ge=0)]) -> dict:
    """Plays seconds of the playback started by player_play (nothing when stopped). Only where the player runs on a
    virtual clock: a session, the console, gui/main.py --mcp-headless; the window plays in real time (INVALID_ARGUMENT).
    Returns player_get.

    Args:
        seconds: time to play (at the speed of the player).
    """
    return ctl.player.advance(seconds)


@operation("player.set_speed", mutates=True)
def player_set_speed(ctl: StudioController, speed: Annotated[float, Field(ge=0.25, le=2.0)]) -> dict:
    """Speed of the playback: 1 is 30 fps; the window offers 0.25, 0.5, 1, 1.5 and 2. Returns player_get.

    Args:
        speed: from 0.25 to 2.
    """
    return ctl.player.set_speed(speed)


@operation("player.set_loop", mutates=True)
def player_set_loop(ctl: StudioController, loop: bool) -> dict:
    """Whether the playback starts again at frame 0 after the last frame (otherwise it stops there). Returns
    player_get.

    Args:
        loop: true loops.
    """
    return ctl.player.set_loop(loop)


@operation("player.go_start", mutates=True)
def player_go_start(ctl: StudioController) -> dict:
    """Goes to frame 0 (the Home key of the window). Returns player_get."""
    return ctl.player.go_start()


@operation("player.go_end", mutates=True)
def player_go_end(ctl: StudioController) -> dict:
    """Goes to the last frame (the End key of the window). Returns player_get."""
    return ctl.player.go_end()


@operation("player.set_display", mutates=True)
def player_set_display(ctl: StudioController, outlines: bool | None = None, lighting: bool | None = None) -> dict:
    """How the player (and render_frame by default) draws the models: their outlines, the fragment lighting. Not saved
    with the project. Returns {outlines, lighting}.

    Args:
        outlines: draw the outlines of the models; kept when not given.
        lighting: fragment lighting (lights, LUTs); kept when not given.
    """
    return ctl.set_display(outlines, lighting)


@resource("studio-render://player", "player")
def player_resource(ctl: StudioController) -> dict:
    """The player (as player_get), the camera mode, whether the technique plays as a success, and how it draws
    (outlines, lighting)."""
    data = ctl.player.player_get()
    data["camera_mode"] = ctl.camera.mode
    data["success"] = ctl.success
    data["outlines"] = ctl.outlines
    data["lighting"] = ctl.lighting
    return data
