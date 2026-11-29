"""The layers of the timeline: pictures and texts drawn over the scene, on the 3DS top screen (400x240 pixels, origin
at the top left), from a start frame for a duration in frames (30 fps)."""
from typing import Literal

from core.controller import StudioController
from ops.registry import operation

Anchor = Literal["center", "top_left", "top", "top_right", "left", "right", "bottom_left", "bottom", "bottom_right"]


@operation("layer.add", mutates=True)
def layer_add(ctl: StudioController, asset_path: str, start: int | None = None, duration: int | None = None) -> dict:
    """Puts a picture or a text in the timeline, at its native size (shrunk to fit), centred on the screen. A picture
    already there moves to start (and takes duration). Returns the layer: {asset, kind, index, start, end, duration,
    x, y, width, height, visible, image_size}. Errors: NOT_A_PICTURE, ASSET_NOT_FOUND, AMBIGUOUS_ASSET.

    Args:
        asset_path: path of an image or text asset.
        start: first frame (30 fps); the frame shown by default.
        duration: frames it lasts, at least 1 (90 by default for a new layer).
    """
    return ctl.layer_add(asset_path, start, duration)


@operation("layer.update", mutates=True)
def layer_update(ctl: StudioController, asset_path: str, start: int | None = None, duration: int | None = None,
                 x: float | None = None, y: float | None = None, width: float | None = None,
                 height: float | None = None, visible: bool | None = None) -> dict:
    """Moves, resizes, retimes or hides a layer; what is not given stays. Positions are in pixels of the 3DS top screen
    (400x240, origin at the top left; a layer may go past the edges). Returns the layer. Errors: NOT_IN_TIMELINE,
    NOT_A_PICTURE, INVALID_ARGUMENT.

    Args:
        asset_path: path of the image or text asset of the layer.
        start: first frame, from 0.
        duration: frames it lasts, at least 1.
        x: left edge in screen pixels.
        y: top edge in screen pixels.
        width: width in screen pixels (more than 0).
        height: height in screen pixels (more than 0).
        visible: false hides it without removing it.
    """
    return ctl.layer_update(asset_path, start, duration, x, y, width, height, visible)


@operation("layer.place", mutates=True)
def layer_place(ctl: StudioController, asset_path: str, anchor: Anchor = "center", scale: float | None = None,
                keep_ratio: bool = True, margin: float = 0) -> dict:
    """Places a layer on the screen by an anchor: "top_left" puts its top left corner margin pixels from the top left
    corner of the screen, "center" centres it, and so on. Returns the layer. Errors: NOT_IN_TIMELINE.

    Args:
        asset_path: path of the image or text asset of the layer.
        anchor: where on the screen.
        scale: its size: 1 is one pixel of the picture per screen pixel, 2 twice as big; its size stays when not given.
        keep_ratio: without scale, the width follows the height to keep the proportions of the picture.
        margin: pixels between the layer and the edges of the screen.
    """
    return ctl.layer_place(asset_path, anchor, scale, keep_ratio, margin)


@operation("layer.fit", mutates=True)
def layer_fit(ctl: StudioController, asset_path: str) -> dict:
    """Puts a layer back at its native size (shrunk to fit the 400x240 screen), centred. Returns the layer.

    Args:
        asset_path: path of the image or text asset of the layer.
    """
    return ctl.layer_fit(asset_path)


@operation("layer.order", mutates=True)
def layer_order(ctl: StudioController, asset_path: str, step: int | None = None, to_index: int | None = None) -> dict:
    """Changes the draw order of a layer: give step or to_index. Index 0 is drawn first, under the others. Returns
    the layer. Errors: NOT_IN_TIMELINE, INVALID_ARGUMENT.

    Args:
        asset_path: path of the image or text asset of the layer.
        step: +1 brings it one forward (drawn later, over), -1 sends it one back.
        to_index: its new index, from 0 to the number of layers - 1.
    """
    return ctl.layer_order(asset_path, step, to_index)


@operation("layer.remove", mutates=True)
def layer_remove(ctl: StudioController, asset_path: str) -> dict:
    """Takes a layer out of the timeline; the asset stays in the project. Returns {removed}. Errors: NOT_IN_TIMELINE.

    Args:
        asset_path: path of the image or text asset of the layer.
    """
    return ctl.layer_remove(asset_path)


@operation("layer.align_to_cut", mutates=True)
def layer_align_to_cut(ctl: StudioController, asset_path: str, cut_index: int | None = None,
                       split_name: str | None = None) -> dict:
    """The layer starts and ends with a camera cut or a split (see timeline_get: cuts, splits); give one of them.
    Returns the layer. Errors: NOT_IN_TIMELINE, CUT_NOT_FOUND, SPLIT_NOT_FOUND.

    Args:
        asset_path: path of the image or text asset of the layer.
        cut_index: index of the cut in timeline_get's cuts (0 is the first camera played).
        split_name: name of a split in timeline_get's splits.
    """
    return ctl.layer_align_to_cut(asset_path, cut_index, split_name)
