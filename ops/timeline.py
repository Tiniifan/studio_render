"""The timeline: its layers, splits and camera cuts."""
from core.controller import StudioController
from ops.registry import operation, resource


@operation("timeline.get")
def timeline_get(ctl: StudioController) -> dict:
    """The timeline: screen [400, 240] (the 3DS top screen the layers are placed on, in pixels, origin at the top
    left), fps (30), last_frame, frame_count, layers in draw order (the first one is drawn first, under the others:
    asset, index, start, end, duration in frames, x, y, width, height in screen pixels, visible, image_size), splits
    ({name, start, end}: the parts the script plays, such as success / failure) and cuts (the game cameras in the order
    they play, {index, archive, asset, start, end, frame_count...})."""
    return ctl.timeline_get()


@resource("studio-render://timeline", "timeline")
def timeline_resource(ctl: StudioController) -> dict:
    """The timeline (as timeline_get): layers, splits, camera cuts, last frame."""
    return ctl.timeline_get()
