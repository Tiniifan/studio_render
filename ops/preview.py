"""One asset (or custom object) alone, as the asset window (Asset > Open) shows it: its animations and splits, a frame,
a contact sheet and a video of it, drawn off screen. The project, the player and its camera do not change."""
from typing import Annotated, Literal

from pydantic import Field

from core.controller import StudioController
from ops.registry import Image, operation

Size = Annotated[int, Field(ge=1, le=4096)]
Point = Annotated[list[float], Field(min_length=3, max_length=3)]
Framing = Literal["clip", "frame"]

CAMERA_ARGS = """        yaw: degrees around the vertical axis (0: from the front, +z); 0 by default.
        pitch: degrees above the object (-90 to 90); 8 by default.
        distance: from the target in scene units; by default the object fills the view.
        target: point looked at [x, y, z]; the center of the object by default.
        fov: vertical field of view in degrees (0 to 180, exclusive); 40 by default.
        follow: the target is the center of the object at each frame drawn; by default when an animation of
            another archive moves it and no target is given (the Follow box of the window).
        framing: "clip" frames the object on the frame where the most meshes are drawn (the same view for every
            frame, as the window), "frame" on each frame drawn.
        background: color "#rrggbb" behind the object; the background of the player by default.
        outlines: draw the outlines (as the player draws them when not given).
        lighting: fragment lighting (as the player draws it when not given)."""


def _doc(function):
    function.__doc__ = function.__doc__.replace("        {camera}", CAMERA_ARGS)
    return function


@operation("asset.preview_info")
def asset_preview_info(ctl: StudioController, path: str, animation: str | None = None) -> dict:
    """What can be played for an asset alone (asset_preview): {asset, kind, animation (the archive played: the one
    bound to the asset by default, null for only the animations of its own parts), chosen, own_animations (its parts
    have animations), animated (moved by an animation of another archive: follow applies), last_frame and frames
    (30 fps; 0 for a still object), splits [{name, start, end, last_frame}] (a split is played alone from frame 0),
    busiest_frame (where the most meshes are drawn: the frame drawn by default), animations (paths of the animation
    archives of the project that can be played instead)}. Errors: ASSET_NOT_FOUND, NOTHING_TO_RENDER (an image, a
    script, a text, an archive without meshes), NOT_AN_ANIMATION.

    Args:
        path: path of a model or a custom object (see asset_list).
        animation: path of an animation archive to play instead of the bound one (see animations).
    """
    return ctl.asset_preview_info(path, animation)


@operation("asset.preview")
@_doc
def asset_preview(ctl: StudioController, path: str, frame: int | None = None, animation: str | None = None,
                  split: str | None = None, width: Size = 800, height: Size = 480, yaw: float | None = None,
                  pitch: float | None = None, distance: float | None = None, target: Point | None = None,
                  fov: float | None = None, follow: bool | None = None, framing: Framing = "clip",
                  background: str | None = None, outlines: bool | None = None,
                  lighting: bool | None = None) -> Image:
    """A PNG image of one asset (a model or a custom object) alone, playing its own animation, as Asset > Open shows
    it: to check an edited mesh, texture or animation without the rest of the scene. Nothing of the project changes.

    The camera frames the object by default (from the front, 8 degrees above); yaw, pitch, distance, target and fov
    replace a part of it. Info: {asset, animation, split, frame (drawn), last_frame, width, height, follow, camera
    {eye, target, distance, yaw, pitch, fov...}}, plus warnings when the frame asked is outside [0, last_frame] (the
    nearest frame is drawn). Errors: ASSET_NOT_FOUND, NOTHING_TO_RENDER, NOT_AN_ANIMATION, SPLIT_NOT_FOUND
    (details.available), INVALID_ARGUMENT, RENDER_FAILED.

    Args:
        path: path of a model or a custom object (see asset_list).
        frame: frame of the animation (30 fps, from the start of the split when one is given), in [0, last_frame]
            (asset_preview_info); the frame where the most meshes are drawn by default.
        animation: path of an animation archive played instead of the one bound to the asset.
        split: name of a split played alone ("01"...; see asset_preview_info).
        width: width in pixels (the 3DS top screen is 400x240).
        height: height in pixels.
        {camera}
    """
    data, info = ctl.asset_preview_render(path, frame, animation, split, width, height, yaw, pitch, distance, target,
                                          fov, follow, framing, background, outlines, lighting)
    return Image(data, info=info)


@operation("asset.preview_sheet")
@_doc
def asset_preview_sheet(ctl: StudioController, path: str, frames: list[int] | None = None,
                        step: Annotated[int, Field(ge=1)] | None = None, columns: Annotated[int, Field(ge=1)] = 4,
                        animation: str | None = None, split: str | None = None, width: Size = 400,
                        height: Size = 240, yaw: float | None = None, pitch: float | None = None,
                        distance: float | None = None, target: Point | None = None, fov: float | None = None,
                        follow: bool | None = None, framing: Framing = "clip", background: str | None = None,
                        outlines: bool | None = None, lighting: bool | None = None, labels: bool = True) -> Image:
    """Several frames of one asset alone in one PNG image, in a grid read left to right then top to bottom, each
    drawn as asset_preview draws it: to check a whole animation (or split) of the asset at once. Give frames or step
    (8 frames spread over the animation when neither); at most 64 frames and 8192x8192 pixels. Info: {asset,
    animation, split, frames (those drawn), last_frame, columns, rows, width, height, follow}, plus warnings for the
    frames asked outside [0, last_frame] (the nearest frame is drawn). Errors: as asset_preview.

    Args:
        path: path of a model or a custom object (see asset_list).
        frames: the frames to draw (30 fps), kept in [0, last_frame].
        step: every step frames from 0 to the last frame.
        columns: frames per row.
        animation: path of an animation archive played instead of the one bound to the asset.
        split: name of a split played alone (its frames count from 0).
        width: width of one frame in pixels.
        height: height of one frame in pixels.
        {camera}
        labels: write the frame number in the top left corner of each frame.
    """
    data, info = ctl.asset_preview_contact_sheet(path, frames, step, columns, width, height, animation, split, yaw,
                                                 pitch, distance, target, fov, follow, framing, background, outlines,
                                                 lighting, labels)
    return Image(data, info=info)


@operation("asset.preview_video", long=True)
@_doc
def asset_preview_video(ctl: StudioController, path: str, dest: str | None = None,
                        start: int | None = None, end: int | None = None, animation: str | None = None,
                        split: str | None = None, width: Size = 800, height: Size = 480, yaw: float | None = None,
                        pitch: float | None = None, distance: float | None = None, target: Point | None = None,
                        fov: float | None = None, follow: bool | None = None, framing: Framing = "clip",
                        background: str | None = None, outlines: bool | None = None, lighting: bool | None = None,
                        overwrite: bool = True, wait: bool = True, timeout: float | None = None) -> dict:
    """Writes the frames start to end (inclusive; the whole animation or split by default) of one asset alone to an
    H.264 .mp4 at 30 fps, drawn as asset_preview draws them, in a job; the playback of the player is paused. A
    start or end outside [0, last_frame] is kept in it, with warnings in the result. A cancelled (job_cancel) or
    failed export leaves no file.

    Returns the job; its result is {path, frames, start, end, width, height, size, temporary, asset, animation,
    split, last_frame, follow, warnings?}. Errors: as asset_preview, FILE_EXISTS (overwrite false),
    INVALID_ARGUMENT (the folder does not exist, start after end), JOB_FAILED, CANCELLED.

    Args:
        path: path of a model or a custom object (see asset_list).
        dest: absolute path of the .mp4 (".mp4" is added when missing); its folder must exist. Omitted, a new .mp4
            in a temporary folder (its path is in the result).
        start: first frame (30 fps, from the start of the split when one is given); 0 by default.
        end: last frame, included; last_frame by default.
        animation: path of an animation archive played instead of the one bound to the asset.
        split: name of a split played alone (its frames count from 0).
        width: width in pixels (even values suit H.264 best).
        height: height in pixels.
        {camera}
        overwrite: replace an existing file.
        wait: wait for the end of the export (its progress is reported); false returns the running job at once.
        timeout: seconds to wait at most; the export keeps running after it.
    """
    return ctl.asset_preview_video(path, dest, start, end, animation, split, width, height, yaw, pitch, distance,
                                   target, fov, follow, framing, background, outlines, lighting, overwrite,
                                   wait=False)
