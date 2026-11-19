"""Operations on the player: the frame shown and the playback."""
from controller import ControllerError, StudioController
from ops.registry import operation, resource


@operation("player.get")
def player_get(ctl: StudioController) -> dict:
    """The player: frame shown, last_frame, fps (30), timecode MM:SS:FF, playing, speed, loop, the split and the
    camera cut at the frame, and every split of the timeline."""
    return ctl.player.player_get()


@operation("player.seek", mutates=True)
def player_seek(ctl: StudioController, frame: int | None = None, timecode: str | None = None,
                split: str | None = None, offset: int = 0) -> dict:
    """Moves the player (the window shows it at once) and returns player_get. Give exactly one of frame, timecode
    or split; the frame is kept in [0, last_frame].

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


@resource("studio-render://player", "player")
def player_resource(ctl: StudioController) -> dict:
    """The player (as player_get), the camera mode and whether the technique plays as a success."""
    data = ctl.player.player_get()
    data["camera_mode"] = ctl.camera.mode
    data["success"] = ctl.success
    return data
