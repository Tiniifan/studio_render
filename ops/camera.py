"""The camera of the player: the game cameras of the scene (mode "game") or the free orbit camera (mode "free").
Angles are in degrees, distances and points in scene units."""
from typing import Annotated, Literal

from pydantic import Field

from core.controller import StudioController
from ops.registry import operation, resource

Mode = Literal["game", "free"]
Point = Annotated[list[float], Field(min_length=3, max_length=3)]
Pair = Annotated[list[float], Field(min_length=2, max_length=2)]


@operation("camera.get")
def camera_get(ctl: StudioController) -> dict:
    """The camera: mode ("game" or "free"), drawn (what the player draws: "free" in mode game when the scene has no
    camera), free (the free camera: eye, target, distance, yaw, pitch, fov, roll, near, far), game (the game camera at
    the frame shown: location, aim, fov, roll, near and far (the clip planes: a camera file has none, far is 6000 for
    Inazuma Eleven GO as in the game, 10000 for the other engines), cut {archive, rank, count, label...}; null without
    one), game_cameras (how many play)."""
    return ctl.camera.camera_get()


@operation("camera.set_mode", mutates=True)
def camera_set_mode(ctl: StudioController, mode: Mode, keep_view: bool = False) -> dict:
    """Switches between the game cameras and the free camera. Returns camera_get.

    Args:
        mode: "game" (the cameras of the scene, cut by cut) or "free" (the orbit camera).
        keep_view: going free, the free camera starts where the game camera is.
    """
    return ctl.camera.set_mode(mode, keep_view)


@operation("camera.set_pose", mutates=True)
def camera_set_pose(ctl: StudioController, location: Point, aim: Point, fov: float | None = None,
                    roll: float | None = None) -> dict:
    """Puts the free camera at location looking at aim, and switches to it. Returns camera_get.

    Args:
        location: eye [x, y, z] in scene units.
        aim: point looked at [x, y, z].
        fov: vertical field of view in degrees (0 to 180, exclusive); kept when not given.
        roll: roll in degrees; kept when not given.
    """
    return ctl.camera.set_pose(location, aim, fov, roll)


@operation("camera.orbit", mutates=True)
def camera_orbit(ctl: StudioController, yaw: float | None = None, pitch: float | None = None,
                 distance: float | None = None, target: Point | None = None, d_yaw: float = 0.0,
                 d_pitch: float = 0.0, zoom_steps: float = 0.0, pan: Pair | None = None) -> dict:
    """Moves the free camera around its target (switching to it; from the game camera it starts where the game camera
    is). The absolute values apply first, then the relative ones. Returns camera_get.

    Args:
        yaw: absolute yaw in degrees.
        pitch: absolute pitch in degrees (-90 to 90).
        distance: absolute distance to the target, more than 0.
        target: absolute target point [x, y, z].
        d_yaw: degrees added to the yaw.
        d_pitch: degrees added to the pitch (kept in -90..90).
        zoom_steps: positive comes closer, 10% of the distance per step; negative goes away.
        pan: [right, up] move of the target in scene units, along the screen.
    """
    return ctl.camera.orbit(yaw, pitch, distance, target, d_yaw, d_pitch, zoom_steps, pan)


@operation("camera.frame_all", mutates=True)
def camera_frame_all(ctl: StudioController) -> dict:
    """The free camera framed on everything drawn at the frame shown, straight, with the default fov; switches to it.
    Returns camera_get."""
    return ctl.camera.frame_all()


@operation("camera.reset", mutates=True)
def camera_reset(ctl: StudioController, mode: Mode) -> dict:
    """"game": back to the game cameras, whatever was done with the free camera; "free": the free camera placed again
    (on the first camera imported, or above the origin). Returns camera_get.

    Args:
        mode: which camera to reset (and switch to).
    """
    return ctl.camera.reset(mode)


@operation("camera.list_game")
def camera_list_game(ctl: StudioController) -> dict:
    """The game cameras in the order they play: scripted (a template script orders them as cuts) and cameras
    [{index, archive, asset, rank (in its archive), hash, start, end (frames), frame_count, enabled}], frame_count."""
    return ctl.camera.list_game_cameras()


@resource("studio-render://camera", "camera")
def camera_resource(ctl: StudioController) -> dict:
    """The camera (as camera_get) and the game cameras (as camera_list_game)."""
    data = ctl.camera.camera_get()
    data["cameras"] = ctl.camera.list_game_cameras()
    return data


@operation("camera.export")
def camera_export(ctl: StudioController, asset_path: str, dest: str | None = None, overwrite: bool = False) -> dict:
    """Writes the cameras of an archive (a camera archive .xv, or any archive with cameras) decoded as JSON: the
    order the cuts play (CMR.bin) and per camera its keys {track: {frame: value}} with tracks location [x, y, z],
    aim [x, y, z], focal_length and roll, its speed, version and frame count. Returns {asset, path, size, temporary,
    cameras}. Errors: NOT_EXPORTABLE (no camera), FILE_EXISTS, INVALID_ARGUMENT, NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        dest: absolute path of the .json, or of an existing folder (<archive>_camera.json); omitted, a new temporary
            folder.
        overwrite: replace an existing file.
    """
    return ctl.camera_export(asset_path, dest, overwrite)
