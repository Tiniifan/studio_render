"""Renders without a window."""
from typing import Annotated, Literal

from pydantic import Field

from controller import StudioController
from ops.registry import Image, operation

Size = Annotated[int, Field(ge=1, le=4096)]


@operation("render.frame")
def render_frame(ctl: StudioController, frame: int | None = None, width: Size = 800, height: Size = 480,
                 camera: Literal["current", "game", "free"] = "current", layers: bool = True,
                 outlines: bool | None = None, lighting: bool | None = None) -> Image:
    """A PNG image of a frame, drawn off screen to check the work: the view of the window does not move.

    The 3DS top screen is 400x240 pixels; the default 800x480 is twice that.

    Args:
        frame: frame to draw (30 fps); the frame shown by default.
        width: width in pixels.
        height: height in pixels.
        camera: "current" (as the player draws it), "game" (the cameras of the archives, the free camera when the
            scene has none) or "free" (the orbit camera of the window).
        layers: draw the pictures and texts of the timeline over the scene.
        outlines: draw the outlines (as the player draws them when not given).
        lighting: fragment lighting (as the player draws it when not given).
    """
    data = ctl.render_frame(frame, width, height, camera, layers, outlines, lighting)
    shown = ctl.player.frame if frame is None else frame
    return Image(data, info={"frame": shown, "width": width, "height": height, "camera": camera})
