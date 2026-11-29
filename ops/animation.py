"""Animations bound to the objects they drive (custom objects, archives with an armature)."""
from core.controller import StudioController
from ops.registry import operation


@operation("animation.bind", mutates=True)
def animation_bind(ctl: StudioController, animation_path: str, target_path: str) -> dict:
    """The animation drives the target, in place of its animation; returns the target's summary. A target has one
    animation; an animation may drive several targets. Errors: NOT_ANIMATABLE (only custom objects and archives with
    an armature of the top level take one), NOT_AN_ANIMATION, BIND_FAILED (it has nothing to drive in the target: no
    bone of the same name).

    Args:
        animation_path: path of an animation asset (e.g. "whs0001.pck/whs0001_aa1.xc" or "cp0008a_aa.xc").
        target_path: path of the custom object or archive to animate.
    """
    return ctl.animation_bind(animation_path, target_path)


@operation("animation.unbind", mutates=True)
def animation_unbind(ctl: StudioController, animation_path: str, target_path: str | None = None) -> dict:
    """The animation no longer drives the target (every target when none is given). Returns {animation, unbound}.
    Errors: NOT_BOUND.

    Args:
        animation_path: path of the animation asset.
        target_path: path of the target; all of them when not given.
    """
    return ctl.animation_unbind(animation_path, target_path)


@operation("animation.set", mutates=True)
def animation_set(ctl: StudioController, target_path: str, animation_path: str | None = None) -> dict:
    """Sets (or removes, without animation_path) the one animation of a target; returns the target's summary.
    Errors: NOT_ANIMATABLE, NOT_AN_ANIMATION, BIND_FAILED.

    Args:
        target_path: path of the custom object or archive with an armature.
        animation_path: path of the animation asset; null removes its animation.
    """
    return ctl.set_animation(target_path, animation_path)


@operation("animation.export")
def animation_export(ctl: StudioController, asset_path: str, dest: str | None = None, overwrite: bool = False) -> dict:
    """Writes the animations of an archive decoded as JSON: per animation (.mtn2 bones, .imm2 UVs, .mtm2 materials)
    its name, format, version, frame count and tracks, each with its nodes (hash and name of the bone, UV or
    material driven, interpolation, keys [[frame, value]]), plus the splits of the archive. Returns {asset, path,
    size, temporary, animations, splits}. Errors: NOT_EXPORTABLE (no animation), FILE_EXISTS, INVALID_ARGUMENT,
    NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        dest: absolute path of the .json, or of an existing folder (<archive>_animation.json); omitted, a new
            temporary folder.
        overwrite: replace an existing file.
    """
    return ctl.animation_export(asset_path, dest, overwrite)
