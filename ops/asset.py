"""Operations on the assets of the project: the files imported (archives, pictures, scripts), custom objects, texts."""
import base64
import binascii
from typing import Literal

from core.controller import ControllerError, StudioController
from ops.registry import Image, operation, resource

AssetKind = Literal["model", "skeleton", "animation", "camera", "light", "image", "other", "squirrel", "package",
                    "custom", "text"]


def decode(data_base64, name="data_base64"):
    """The bytes of a base64 text, or INVALID_ARGUMENT."""
    try:
        return base64.b64decode(data_base64, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ControllerError("INVALID_ARGUMENT", f"{name} is not base64: {error}", parameter=name)


@operation("asset.list")
def asset_list(ctl: StudioController, kind: AssetKind | None = None, recursive: bool = True) -> dict:
    """The assets of the project in project order, with their summary: path (the stable id the other operations
    take, e.g. "whs0001.pck/whs0001_aa1.xc"), uid, kind, parent, visible, lock (set by a template), role, error,
    children, animation bound, whether it is in the timeline, and what can be done to it (remove, replace, rename).

    Args:
        kind: only the assets of this kind.
        recursive: include the archives inside the packages (.pck) and the members of custom objects.
    """
    assets = ctl.asset_list(kind, recursive)
    return {"count": len(assets), "assets": assets}


@operation("asset.get")
def asset_get(ctl: StudioController, path: str) -> dict:
    """One asset in detail: its summary (see asset_list) plus its size in bytes, the custom objects using it, the
    files of its archive, and for a model its meshes (with their material), bone count, materials, textures, embedded
    animations and cameras, and not_drawn [{asset, archive, mesh, reason}] (meshes skipped as the game does, see
    project_info); the text and font of a text, the size of a picture; previewable (asset_preview draws it alone).
    Errors: ASSET_NOT_FOUND.

    Args:
        path: path of the asset (see asset_list), or its name.
    """
    return ctl.asset_get(path)


@operation("asset.import", mutates=True)
def asset_import(ctl: StudioController, paths: list[str] | None = None, name: str | None = None,
                 data_base64: str | None = None) -> dict:
    """Imports files into the project: Level-5 archives (.xc, .xv, .xk, .xa, .pck packages...), pictures (.png, .jpg)
    and Squirrel scripts (.nut, .nutb). Give paths, or one file as name + data_base64. Reading big archives takes
    seconds. A package links its animations to its models by itself.

    In a template project, only the files of its rules are taken, and a file of a rule takes the place of the one
    already there. Returns what happened to each file: added (asset paths), replaced [{old, new}], not_taken (refused
    by the template, with accepted: what it takes), refused (scripts turned off in preferences), failed (unreadable,
    not supported). It never raises for a single bad file.

    Args:
        paths: absolute paths of the files to import.
        name: file name of the data (its extension decides how it is read), with data_base64.
        data_base64: the content of one file in base64, with name.
    """
    if (paths is None) == (data_base64 is None):
        raise ControllerError("INVALID_ARGUMENT", "Give either paths, or name and data_base64.")
    if paths is not None:
        if not paths:
            raise ControllerError("INVALID_ARGUMENT", "paths is empty.")
        return ctl.import_files(paths)
    if not name:
        raise ControllerError("INVALID_ARGUMENT", "name is required with data_base64 (its extension tells the kind).")
    return ctl.import_bytes(name, decode(data_base64))


@operation("asset.remove", mutates=True)
def asset_remove(ctl: StudioController, path: str) -> dict:
    """Removes an asset from the project (a package with its archives; its layer and bindings go with it).
    Errors: ASSET_NOT_FOUND, LOCKED_ASSET (a template needs it).

    Args:
        path: path of the asset (see asset_list).
    """
    return ctl.remove_asset(path)


@operation("asset.replace", mutates=True)
def asset_replace(ctl: StudioController, path: str, source_path: str | None = None, data_base64: str | None = None,
                  name: str | None = None) -> dict:
    """Another file takes the place of an asset (same kind: an archive for an archive...). The links that still make
    sense (custom objects, animation, layer, role) are kept, the others are listed in lost. Give source_path, or
    data_base64 (+ name). Returns {asset: summary, lost, warning}.

    Errors: ASSET_NOT_FOUND, LOCKED_ASSET, REPLACE_REFUSED (another kind, or the template refuses it), UNSUPPORTED_FILE,
    READ_FAILED, SCRIPTS_DISABLED, REPLACE_FAILED.

    Args:
        path: path of the asset to replace.
        source_path: absolute path of the new file.
        data_base64: the content of the new file in base64.
        name: file name of data_base64 (the name of the asset by default).
    """
    if (source_path is None) == (data_base64 is None):
        raise ControllerError("INVALID_ARGUMENT", "Give either source_path or data_base64.")
    if source_path is not None:
        return ctl.replace_asset(path, source_path=source_path)
    return ctl.replace_asset(path, data=decode(data_base64), name=name)


@operation("asset.rename", mutates=True)
def asset_rename(ctl: StudioController, path: str, new_name: str) -> dict:
    """Renames a top level asset (its extension stays what it is); returns its summary. The other assets and the
    bindings follow. Errors: ASSET_NOT_FOUND, LOCKED_ASSET (a template needs its name), INVALID_NAME (empty, taken,
    bad characters).

    Args:
        path: path of the asset.
        new_name: the new file name, with its extension ("cp0008a.xc").
    """
    return ctl.rename_asset(path, new_name)


@operation("asset.set_visible", mutates=True)
def asset_set_visible(ctl: StudioController, path: str, visible: bool) -> dict:
    """Shows or hides an asset in the scene (saved with the project); returns its summary.

    Args:
        path: path of the asset.
        visible: true draws it.
    """
    return ctl.set_visible(path, visible)


@operation("asset.set_reference_script", mutates=True)
def asset_set_reference_script(ctl: StudioController, path: str) -> dict:
    """The Squirrel script the scene follows (camera cuts, objects hidden or shown, success / failure splits), among
    the scripts of the project; returns project_info. Errors: NOT_A_SCRIPT.

    Args:
        path: path of a Squirrel script asset (.nut or .nutb) of the top level.
    """
    return ctl.set_reference_script(path)


@operation("asset.set_map", mutates=True)
def asset_set_map(ctl: StudioController, path: str | None = None) -> dict:
    """Labels an asset as the map (the stadium of the scene), as Asset > Map of the window: its meshes are drawn before
    the queue of the other models, so that the outlines of the characters, which write no depth, are not covered by
    the stadium. A project has one map: labelling another asset moves the label. Saved with the project; the scene is
    drawn again. Returns project_info (its "map"). Errors: ASSET_NOT_FOUND, NOT_A_MODEL (no meshes: a script, an
    image, an animation, a custom object).

    Args:
        path: path of an archive or package with meshes; null removes the label.
    """
    return ctl.set_map(path)


@operation("asset.formats")
def asset_formats(ctl: StudioController, path: str) -> dict:
    """The common formats asset_export converts an asset to, the first one being its default: ["dae", "fbx", "obj"]
    for a model (an archive with meshes) or a custom object, ["dae", "fbx"] for a skeleton (nodes without mesh: .obj
    holds no bones), ["png"] for a picture (.xi, .png, .jpg), a text or an image archive, [] for a package (export its
    archives), an animation, a camera or a script. Returns {asset, kind, formats}. Errors: ASSET_NOT_FOUND.

    Args:
        path: path of the asset.
    """
    return ctl.asset_formats(path)


@operation("asset.export", mutates=False)
def asset_export(ctl: StudioController, path: str, dest: str | None = None,
                 format: Literal["dae", "fbx", "obj", "png"] | None = None, overwrite: bool = False) -> dict:
    """Converts an asset to a common format other programs read (Blender, Maya, image viewers), like the Export…
    entry of the asset menu. See asset_formats for the formats of each asset:
    - .dae (Collada) and .fbx (binary FBX 7.4): the meshes, the skeleton with its rest pose and the skin weights,
      materials referencing their texture; a skeleton alone gives the bones only;
    - .obj (+ .mtl): the static geometry as drawn at rest, one object per mesh, no skeleton;
    - .png: a picture or a text as drawn; an image archive gives one .png per image (<name>_<image>.png).
    The textures of a model are written as .png next to the file. A custom object exports its members merged on one
    skeleton. Conventions: Y up, right-handed, 1 unit = 1 m (Blender turns it Z up on import); UVs with v up.
    Limits: no animation, camera or light is exported, only the first texture and first UV layer of a material,
    no material colors or blending; in .dae, nodes with a rest scale (some effects) pose wrong in Blender, .fbx does not.

    Returns {asset, format, path (the main file), folder, files (every file written, main file first, then .mtl and
    textures), temporary (true when the folder was made for this export)}. Errors: ASSET_NOT_FOUND, NOT_EXPORTABLE
    (nothing to convert: package, animation, camera, script), FORMAT_NOT_SUPPORTED (e.g. obj for a skeleton, dae for a
    picture; details.supported), FILE_EXISTS (one of the files, details.files), EXPORT_FAILED, INVALID_ARGUMENT (dest's
    extension is not format). asset_export_native writes the Level-5 file itself instead.

    Args:
        path: path of the asset (see asset_list).
        dest: absolute path of the file to write, or of an existing folder (the file is named after the asset);
            omitted, a new temporary folder (its path is in the result).
        format: dae, fbx, obj or png; by default dest's extension, else the first format of asset_formats.
        overwrite: replace files already there (the main file and the textures).
    """
    return ctl.export_asset(path, dest, format=format, overwrite=overwrite)


@operation("asset.export_native", mutates=False)
def asset_export_native(ctl: StudioController, path: str, dest: str, overwrite: bool = False) -> dict:
    """Writes the Level-5 file of an asset as the project would save it (a package packed again, an archive with its
    edits, a script compiled when it is a .nutb) to dest; returns {path, size}. asset_export converts to .dae / .fbx /
    .obj / .png instead. Errors: NOT_EXPORTABLE (a custom object), FILE_EXISTS, EXPORT_FAILED.

    Args:
        path: path of the asset.
        dest: absolute path of the file to write, or of an existing folder (the asset's name is used).
        overwrite: replace an existing file.
    """
    return ctl.export_asset_native(path, dest, overwrite=overwrite)


@operation("asset.export_many", mutates=False)
def asset_export_many(ctl: StudioController, paths: list[str] | None = None, kind: str | None = None,
                      all: bool = False, dest_dir: str | None = None, only_modified: bool = False,
                      format: Literal["dae", "fbx", "obj", "png"] | None = None, overwrite: bool = False) -> dict:
    """Exports several assets into one folder, keeping their names: natively (the Level-5 files, as
    asset_export_native) or converted (format, as asset_export). Choose the assets with one of paths, kind (every
    asset of that kind, the archives of the packages included) or all (natively: the top level assets; converted:
    every asset that converts). only_modified keeps the archives edited since the project was opened (archive_edit,
    texture_set...) and the packages holding one. An asset that cannot be exported is skipped with its reason.
    Returns {folder, temporary, format, count, exported (each export's result), skipped [{asset, code, reason}]}.
    Errors: INVALID_ARGUMENT (not exactly one of paths, kind, all), FILE_EXISTS (stops the export), ASSET_NOT_FOUND.

    Args:
        paths: the assets (see asset_list).
        kind: model, skeleton, animation, camera, image, squirrel, package, custom, text...
        all: every asset.
        dest_dir: absolute path of the folder (made when missing; its parent must exist); omitted, a new temporary
            folder.
        only_modified: only the assets edited since the project was opened.
        format: dae, fbx, obj or png to convert; omitted, the native files.
        overwrite: replace files already there.
    """
    return ctl.asset_export_many(paths, kind, all, dest_dir, only_modified, format, overwrite)


@operation("asset.thumbnail")
def asset_thumbnail(ctl: StudioController, path: str, refresh: bool = False) -> Image:
    """The card of an asset as a 250x150 PNG: the render of a model or a custom object (at its busiest frame), the
    picture of an image or a text. Errors: NO_THUMBNAIL (animations, cameras, scripts...), RENDER_FAILED.

    Args:
        path: path of the asset.
        refresh: draw it again (after a change of the engine...) instead of the one kept.
    """
    asset = ctl.find(path)
    data = ctl.asset_thumbnail(path, refresh)
    return Image(data, info={"asset": asset.path, "kind": asset.kind})


@resource("studio-render://assets", "assets")
def assets_resource(ctl: StudioController) -> dict:
    """Every asset of the project with its summary (as asset_list, recursive)."""
    assets = ctl.asset_list()
    return {"count": len(assets), "assets": assets}


@resource("studio-render://assets/{path}", "asset")
def asset_resource(ctl: StudioController, path: str) -> dict:
    """One asset in detail (as asset_get): studio-render://assets/whs0001.pck/whs0001_aa1.xc."""
    return ctl.asset_get(path)
