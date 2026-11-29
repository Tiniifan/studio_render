"""Renders without a window: a frame, a contact sheet of frames, a video."""
from typing import Annotated, Literal

from pydantic import Field

from core.controller import StudioController
from ops.registry import Image, operation

Size = Annotated[int, Field(ge=1, le=4096)]
Camera = Literal["current", "game", "free"]


@operation("render.frame")
def render_frame(ctl: StudioController, frame: int | None = None, width: Size = 800, height: Size = 480,
                 camera: Camera = "current", layers: bool = True,
                 outlines: bool | None = None, lighting: bool | None = None) -> Image:
    """A PNG image of a frame, drawn off screen to check the work: the view of the window does not move.

    The 3DS top screen is 400x240 pixels; the default 800x480 is twice that (the layers scale with it). Info:
    {frame (the frame drawn), width, height, camera}, plus warnings when the frame asked is outside [0, last_frame]
    (the nearest frame is drawn).

    Args:
        frame: frame to draw (30 fps), in [0, last_frame]; the frame shown by default.
        width: width in pixels.
        height: height in pixels.
        camera: "current" (as the player draws it), "game" (the cameras of the archives, the free camera when the
            scene has none) or "free" (the orbit camera of the window).
        layers: draw the pictures and texts of the timeline over the scene.
        outlines: draw the outlines (as the player draws them when not given).
        lighting: fragment lighting (as the player draws it when not given).
    """
    warnings = ctl.frame_warnings([frame])
    data = ctl.render_frame(frame, width, height, camera, layers, outlines, lighting)
    shown = ctl.player.frame if frame is None else max(0, min(ctl.player.last_frame, frame))
    info = {"frame": shown, "width": width, "height": height, "camera": camera}
    if warnings:
        info["warnings"] = warnings
    return Image(data, info=info)


@operation("render.contact_sheet")
def render_contact_sheet(ctl: StudioController, frames: list[int] | None = None,
                         step: Annotated[int, Field(ge=1)] | None = None, columns: Annotated[int, Field(ge=1)] = 4,
                         width: Size = 400, height: Size = 240, camera: Camera = "current", layers: bool = True,
                         labels: bool = True) -> Image:
    """Several frames in one PNG image, in a grid read left to right then top to bottom, each drawn as render_frame
    draws it: to check a whole animation at once. Give frames or step (8 frames spread over the scene when neither);
    at most 64 frames and 8192x8192 pixels. Info: {frames (those drawn), columns, rows, width, height}, plus warnings
    for the frames asked outside [0, last_frame] (the nearest frame is drawn).

    Args:
        frames: the frames to draw (30 fps), kept in [0, last_frame].
        step: every step frames from 0 to the last frame.
        columns: frames per row.
        width: width of one frame in pixels.
        height: height of one frame in pixels.
        camera: "current", "game" or "free" (see render_frame).
        layers: draw the pictures and texts of the timeline.
        labels: write the frame number in the top left corner of each frame.
    """
    warnings = ctl.frame_warnings(frames or [])
    data, drawn = ctl.render_contact_sheet(frames, step, columns, width, height, camera, layers, labels)
    shown_columns = min(columns, len(drawn))
    info = {"frames": drawn, "columns": shown_columns, "rows": -(-len(drawn) // shown_columns), "width": width,
            "height": height, "camera": camera}
    if warnings:
        info["warnings"] = warnings
    return Image(data, info=info)


@operation("render.export_mp4", mutates=False, long=True)
def render_export_mp4(ctl: StudioController, path: str | None = None, start: Annotated[int, Field(ge=0)] | None = None,
                      end: Annotated[int, Field(ge=0)] | None = None, overwrite: bool = True, width: Size = 800,
                      height: Size = 480, camera: Camera = "current", layers: bool = True, wait: bool = True,
                      timeout: float | None = None) -> dict:
    """Writes the frames start to end (inclusive; the whole scene, 0 to last_frame, by default) to an H.264 .mp4 at
    30 fps, drawn as render_frame draws them, in a job; the playback is paused. A cancelled (job_cancel) or failed
    export leaves no file.

    Returns the job; its result is {path, frames (end - start + 1), start, end, width, height, size, temporary}.
    Errors: FILE_EXISTS (overwrite false), INVALID_ARGUMENT (the folder does not exist, start or end outside
    [0, last_frame], start after end), JOB_FAILED, CANCELLED.

    Args:
        path: absolute path of the .mp4 (".mp4" is added when missing); its folder must exist. Omitted, a new .mp4
            in a temporary folder (its path is in the result).
        start: first frame (30 fps), in [0, last_frame]; 0 by default.
        end: last frame, included, in [start, last_frame]; last_frame by default.
        overwrite: replace an existing file.
        width: width in pixels (even values suit H.264 best).
        height: height in pixels.
        camera: "current", "game" or "free" (see render_frame).
        layers: draw the pictures and texts of the timeline.
        wait: wait for the end of the export (its progress is reported); false returns the running job at once.
        timeout: seconds to wait at most; the export keeps running after it.
    """
    return ctl.export_mp4(path, wait=False, overwrite=overwrite, width=width, height=height, camera=camera,
                          layers=layers, start=start, end=end)
