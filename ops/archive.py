"""Editing the files of an archive asset: a Python script on the archive (archive.edit), reading its files, undo, and a
few typed shortcuts (texture.get / texture.set, mesh.summary), and structural edits that keep RES.bin in step
(mesh.duplicate / rename / remove, texture.add, material.duplicate / assign). See docs_read("editing") for the
editing library."""
import os
from typing import Annotated, Literal

from pydantic import Field

from core.controller import ControllerError, StudioController
from ops.asset import decode
from ops.registry import Image, operation

Size = Annotated[int, Field(ge=1, le=4096)]
ReadFormat = Literal["summary", "json", "base64", "png"]
Compression = Literal["BEST", "NONE", "LZ10", "HUFFMAN_4", "HUFFMAN_8", "RLE"]


def _result(result):
    """An edit result as an operation returns it: an Image (render) with the rest as info, or the dict."""
    png = result.pop("png", None)
    if png is not None:
        return Image(png, info=result)
    return result


@operation("archive.edit", mutates=True)
def archive_edit(ctl: StudioController, asset_path: str, script: str | None = None, script_file: str | None = None,
                 commit: bool = True, render: bool = False, frame: int | None = None, width: Size = 400,
                 height: Size = 240, compression: Compression | None = None,
                 best_pixel_format: bool | None = None) -> dict:
    """Runs a Python script on the files of an archive asset (a model, animation, camera archive, or an archive in a
    .pck), then validates the archive and, with commit, puts it in place of the asset: the window draws it at once, it
    is saved with the project, asset_undo takes it back. Read docs_read("editing") first: the API of `archive` and
    examples.

    The script runs in studio_render with `archive` (edit.ArchiveEdit: archive.mesh(0), archive.texture("name"),
    archive.material(...), archive.animation(...), archive.camera(...), save_* to write back, raw / set_raw for any
    file; structural changes that keep RES.bin in step: add_mesh / duplicate_mesh / rename_mesh / remove_mesh,
    add_texture / bind_texture / set_sampler / rename_texture / remove_texture, duplicate_material / assign_material /
    rename_material / remove_material), `np` (numpy) and `edit` (the library). Its prints are returned (stdout);
    keep them short. Nothing changes
    when the script raises or validation finds an error. Python is not sandboxed: the transaction protects the
    project, not the machine (preference allow_scripts turns scripts off).

    The files are written with the addon's export options: compression (of every block and of the archive) and
    best_pixel_format (save_texture picks the lightest pixel format that keeps the picture), the preferences
    (preferences_get) unless given here.

    Returns {asset, changed [{file, change, size, compression, pixel_format}], validation {errors, warnings},
    committed, undo_depth, stdout, compression, best_pixel_format};
    with render, an image of the frame after the change (info = that dict). Errors: SCRIPTS_DISABLED, SCRIPT_ERROR
    (details: error, traceback, stdout), VALIDATION_FAILED (details: validation, changed, stdout), LOCKED_ASSET,
    NOT_AN_ARCHIVE, ASSET_NOT_FOUND.

    Args:
        asset_path: path of the archive asset (see asset_list), e.g. "b000002.xc" or "whs0001.pck/whs0001_ef1.xc".
        script: the Python code.
        script_file: path of a .py file holding the code, instead of script (the console: --script-file edit.py).
        commit: false runs the script and validates without changing the asset (a dry run).
        render: also return an image of a frame after the change (render_frame with the current camera).
        frame: the frame of the render (the frame shown by default).
        width: width of the render in pixels.
        height: height of the render in pixels.
        compression: BEST (the smallest Level-5 method for each block), NONE, LZ10, HUFFMAN_4, HUFFMAN_8 or RLE; the
            compression preference by default.
        best_pixel_format: textures saved by the script take the lightest pixel format that keeps them (an explicit
            pixel_format of save_texture wins); the best_pixel_format preference by default.
    """
    if (script is None) == (script_file is None):
        raise ControllerError("INVALID_ARGUMENT", "Give either script or script_file.")
    if script_file is not None:
        try:
            with open(script_file, encoding="utf-8") as stream:
                script = stream.read()
        except OSError as error:
            raise ControllerError("FILE_NOT_FOUND", f"{script_file}: {error}", path=script_file)
    return _result(ctl.archive_edit(asset_path, script, commit, render, frame, width, height, compression,
                                    best_pixel_format))


@operation("archive.list_files")
def archive_list_files(ctl: StudioController, asset_path: str) -> dict:
    """The files of an archive asset: name, size, format (mesh, texture, render state, lighting, combiner, lut, shader
    binary, bone, outline, texture projection, property, animation, split, camera, res, camera order, archive, or
    null when unknown), decoded (the editing library reads it) and writable (a save_* writes it back; the others can
    only be replaced as bytes). Errors: NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
    """
    return ctl.archive_list_files(asset_path)


@operation("archive.read_file")
def archive_read_file(ctl: StudioController, asset_path: str, file: str, format: ReadFormat = "summary",
                      max_items: Annotated[int, Field(ge=1)] = 200) -> dict:
    """One file of an archive asset, decoded by the editing library: format "summary" (a few fields), "json" (all of
    it; mesh arrays cut to max_items rows), "base64" (the bytes) or "png" (a texture, as an image). Errors:
    FILE_NOT_FOUND (details.files lists them), EDIT_FAILED (unreadable), NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        file: name of the file in the archive ("000.prm", "RES.bin"...; see archive_list_files).
        format: summary, json, base64 or png.
        max_items: rows kept of each mesh array with json.
    """
    result = ctl.archive_read_file(asset_path, file, format, max_items)
    png = result.pop("png", None)
    if png is not None:
        return Image(png, info=result)
    return result


@operation("archive.summary")
def archive_summary(ctl: StudioController, asset_path: str) -> dict:
    """What an archive asset holds, in short: meshes (vertices, triangles, bones, material, render program, bounds),
    materials (render state, textures), textures (size, pixel format), bones, animations, splits, cameras,
    properties, render library and the other files. Errors: NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
    """
    return ctl.archive_summary(asset_path)


@operation("asset.undo", mutates=True)
def asset_undo(ctl: StudioController, path: str) -> dict:
    """Takes back the last committed edit of an archive asset (archive_edit, texture_set): the archive as it was before
    it. Returns {asset, undo_depth (edits left), original (back to the archive before any edit), lost}. Errors:
    NOTHING_TO_UNDO, LOCKED_ASSET.

    Args:
        path: path of the asset.
    """
    return ctl.asset_undo(path)


@operation("asset.restore_original", mutates=True)
def asset_restore_original(ctl: StudioController, path: str) -> dict:
    """Puts back an edited archive asset as it was before its first edit since the project was opened (asset_undo
    takes this back too). Errors: NOTHING_TO_UNDO (never edited), LOCKED_ASSET.

    Args:
        path: path of the asset.
    """
    return ctl.asset_restore_original(path)


@operation("texture.get")
def texture_get(ctl: StudioController, asset_path: str, texture: str = "0") -> Image:
    """A texture of an archive asset as a PNG image (top row first); info: file, name, width, height, pixel_format,
    sampler. Errors: EDIT_FAILED (no such texture), NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        texture: the texture: its file ("000.xi"), its name, or its index ("0").
    """
    data, info = ctl.texture_get(asset_path, texture)
    return Image(data, info=info)


@operation("texture.set", mutates=True)
def texture_set(ctl: StudioController, asset_path: str, texture: str = "0", png_path: str | None = None,
                data_base64: str | None = None, pixel_format: str | None = None,
                best_pixel_format: bool | None = None, compression: Compression | None = None, commit: bool = True,
                render: bool = False) -> dict:
    """Paints a texture of an archive asset with a picture (any size from 8 to 1024 pixels a side, a multiple of 8),
    written by studio_eleven's imgc.write in pixel_format when given, else in the lightest format that keeps the
    picture (best_pixel_format) or in the texture's own; changed[0] tells the pixel format and compression used.
    Validated and undoable like archive_edit; returns its result (with render, an
    image). Errors: INVALID_ARGUMENT, EDIT_FAILED, VALIDATION_FAILED, LOCKED_ASSET.

    Args:
        asset_path: path of the archive asset.
        texture: the texture: its file ("000.xi"), its name, or its index ("0").
        png_path: absolute path of the picture (PNG, JPEG...).
        data_base64: the picture in base64, instead of png_path.
        pixel_format: RGBA8, RBGR888, RGBA5551, RGB565, RGBA4, LA8, LA4, L8, L4, A8, A4, ETC1, ETC1A4 or best; the
            chosen by best_pixel_format when not given.
        best_pixel_format: without pixel_format, the lightest format that keeps the picture (true) or the texture's
            own (false); the best_pixel_format preference by default.
        compression: of the texture and the archive (BEST, NONE, LZ10, HUFFMAN_4, HUFFMAN_8, RLE); the compression
            preference by default.
        commit: false only checks.
        render: also return an image of the frame after the change.
    """
    if (png_path is None) == (data_base64 is None):
        raise ControllerError("INVALID_ARGUMENT", "Give either png_path or data_base64.")
    if png_path is not None:
        if not os.path.isfile(png_path):
            raise ControllerError("FILE_NOT_FOUND", f"{png_path} does not exist.", path=png_path)
        with open(png_path, "rb") as stream:
            png = stream.read()
    else:
        png = decode(data_base64)
    return _result(ctl.texture_set(asset_path, texture, png, pixel_format, commit, render, best_pixel_format,
                                   compression))


@operation("mesh.summary")
def mesh_summary(ctl: StudioController, asset_path: str, mesh: str | None = None) -> dict:
    """The meshes of an archive asset in short (vertices, triangles, skinned, bones, material, render program, draw
    priority, bounds), or one mesh in detail (with the bones it uses and its material). Errors: EDIT_FAILED,
    NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        mesh: one mesh: its file ("000.prm"), its name, or its index ("0"); every mesh when not given.
    """
    return ctl.mesh_summary(asset_path, mesh)


# Structural edits: a mesh, texture or material added, renamed or removed with RES.bin and the numbering in step

TextureMode = Literal["TEXTURE_2D", "CUBE_MAP", "SHADOW_2D", "SHADOW_CUBE", "PROJECTION"]
Wrap = Literal["EXTEND", "CLIP", "REPEAT", "MIRROR"]
Filter = Literal["NEAREST", "LINEAR"]
Slot = Annotated[int, Field(ge=0, le=3)]


@operation("mesh.duplicate", mutates=True)
def mesh_duplicate(ctl: StudioController, asset_path: str, mesh: str, name: str, material: str | None = None,
                   commit: bool = True, render: bool = False) -> dict:
    """Adds a copy of a mesh of an archive asset under a new name: a new .prm numbered after the others and a
    MESH_NAME entry in RES.bin. The copy is drawn where the mesh is (same parent node, bones, render program), with
    its material or another one of the archive (material_duplicate makes one); move it afterwards with archive_edit
    (archive.mesh(name).positions...). Validated and undoable like archive_edit (asset_undo); returns its result
    (result: the summary of the new mesh; with render, an image). Errors: EDIT_FAILED (no such mesh or material, a
    name taken), VALIDATION_FAILED, LOCKED_ASSET, NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        mesh: the mesh to copy: its file ("000.prm"), its name, or its index ("0").
        name: the name of the new mesh (new in the archive; ASCII like the games' names).
        material: the material of the copy (a name of archive_summary's materials); the mesh's own by default.
        commit: false only checks.
        render: also return an image of the frame after the change.
    """
    return _result(ctl.mesh_duplicate(asset_path, mesh, name, material, commit, render))


@operation("mesh.rename", mutates=True)
def mesh_rename(ctl: StudioController, asset_path: str, mesh: str, name: str, commit: bool = True,
                render: bool = False) -> dict:
    """Renames a mesh of an archive asset: the name in its .prm, its MESH_NAME entry of RES.bin, the outlines that
    list it and, when no bone has its old name, the animation nodes that drive it. Validated and undoable like
    archive_edit; returns its result (result: the summary of the mesh). Errors: EDIT_FAILED, VALIDATION_FAILED,
    LOCKED_ASSET, NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        mesh: the mesh: its file ("000.prm"), its name, or its index ("0").
        name: its new name (new in the archive).
        commit: false only checks.
        render: also return an image of the frame after the change.
    """
    return _result(ctl.mesh_rename(asset_path, mesh, name, commit, render))


@operation("mesh.remove", mutates=True)
def mesh_remove(ctl: StudioController, asset_path: str, mesh: str, commit: bool = True,
                render: bool = False) -> dict:
    """Removes a mesh of an archive asset: its .prm (the .prm after it are numbered again), its MESH_NAME entry, and
    its name from the outlines. Its material stays. Validated and undoable like archive_edit; returns its result
    (result: {file, name}). Errors: EDIT_FAILED, VALIDATION_FAILED, LOCKED_ASSET, NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        mesh: the mesh: its file ("000.prm"), its name, or its index ("0").
        commit: false only checks.
        render: also return an image of the frame after the change.
    """
    return _result(ctl.mesh_remove(asset_path, mesh, commit, render))


@operation("texture.add", mutates=True)
def texture_add(ctl: StudioController, asset_path: str, name: str, png_path: str | None = None,
                data_base64: str | None = None, material: str | None = None, slot: Slot | None = None,
                mode: TextureMode = "TEXTURE_2D", wrap_s: Wrap = "REPEAT", wrap_t: Wrap = "REPEAT",
                mag_filter: Filter = "LINEAR", min_filter: Filter = "LINEAR", mipmap: bool = False,
                pixel_format: str | None = None, best_pixel_format: bool | None = None,
                compression: Compression | None = None, commit: bool = True, render: bool = False) -> dict:
    """Adds a texture to an archive asset from a picture (8 to 1024 pixels a side, multiples of 8): a new .xi
    numbered after the others (imgc.write, like texture_set) and a TEXTURE_DATA entry of RES.bin with its sampler;
    with material, it goes in a texture unit of that material (MATERIAL_DATA) and the meshes of the material show it.
    Validated and undoable like archive_edit; returns its result (result: the summary of the texture and the units of
    the material; with render, an image). Errors: INVALID_ARGUMENT, FILE_NOT_FOUND, EDIT_FAILED (a name taken, no
    such material, its 4 units used), VALIDATION_FAILED, LOCKED_ASSET.

    Args:
        asset_path: path of the archive asset.
        name: the name of the texture (new in the archive).
        png_path: absolute path of the picture (PNG, JPEG...).
        data_base64: the picture in base64, instead of png_path.
        material: a material of the archive to put the texture on; none by default.
        slot: the texture unit of the material (0..3); the first empty one by default (unit 0 is the main texture of
            most render programs: give 0 to replace it).
        mode: the mode of the unit (every mode but TEXTURE_2D only works on unit 0).
        wrap_s: horizontal wrap of the sampler.
        wrap_t: vertical wrap of the sampler.
        mag_filter: filter when magnified.
        min_filter: filter when minified.
        mipmap: mipmaps on.
        pixel_format: RGBA8, RBGR888, RGBA5551, RGB565, RGBA4, LA8, LA4, L8, L4, A8, A4, ETC1, ETC1A4 or best; else
            the best one (best_pixel_format) or RGBA8.
        best_pixel_format: without pixel_format, the lightest format that keeps the picture; the preference by
            default.
        compression: of the texture and the archive (BEST, NONE, LZ10, HUFFMAN_4, HUFFMAN_8, RLE); the preference
            by default.
        commit: false only checks.
        render: also return an image of the frame after the change.
    """
    if (png_path is None) == (data_base64 is None):
        raise ControllerError("INVALID_ARGUMENT", "Give either png_path or data_base64.")
    if png_path is not None:
        if not os.path.isfile(png_path):
            raise ControllerError("FILE_NOT_FOUND", f"{png_path} does not exist.", path=png_path)
        with open(png_path, "rb") as stream:
            png = stream.read()
    else:
        png = decode(data_base64)
    sampler = {"wrap_s": wrap_s, "wrap_t": wrap_t, "mag_filter": mag_filter, "min_filter": min_filter,
               "mip_filter": "ENABLED" if mipmap else "DISABLED"}
    return _result(ctl.texture_add(asset_path, name, png, material, slot, mode, sampler, pixel_format, commit,
                                   render, best_pixel_format, compression))


@operation("material.duplicate", mutates=True)
def material_duplicate(ctl: StudioController, asset_path: str, material: str, name: str, commit: bool = True,
                       render: bool = False) -> dict:
    """Adds a copy of a material of an archive asset under a new name: a copy of its .atr (render state) and .mtr
    (lighting) numbered after the others, its entries in RES.bin (MATERIAL_1, MATERIAL_2, MATERIAL_DATA with the same
    texture units) and its texture projections. Give it to a mesh with material_assign or mesh_duplicate, give it
    another texture with texture_add. Validated and undoable like archive_edit; returns its result (result: the
    summary of the new material). Errors: EDIT_FAILED, VALIDATION_FAILED, LOCKED_ASSET, NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        material: the material to copy: its name, or its index ("0") among archive_summary's materials.
        name: the name of the new material (new in the archive).
        commit: false only checks.
        render: also return an image of the frame after the change.
    """
    return _result(ctl.material_duplicate(asset_path, material, name, commit, render))


@operation("material.assign", mutates=True)
def material_assign(ctl: StudioController, asset_path: str, mesh: str, material: str, commit: bool = True,
                    render: bool = False) -> dict:
    """Gives a mesh of an archive asset another material of the archive (its .prm is written again). Validated and
    undoable like archive_edit; returns its result (result: the summary of the mesh). Errors: EDIT_FAILED,
    VALIDATION_FAILED, LOCKED_ASSET, NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        mesh: the mesh: its file ("000.prm"), its name, or its index ("0").
        material: the material: a name of archive_summary's materials.
        commit: false only checks.
        render: also return an image of the frame after the change.
    """
    return _result(ctl.material_assign(asset_path, mesh, material, commit, render))


# Exports of files (they write outside the project: an existing file is kept unless overwrite)

@operation("archive.export_file")
def archive_export_file(ctl: StudioController, asset_path: str, file: str, dest: str | None = None,
                        overwrite: bool = False) -> dict:
    """Writes one file of an archive asset as it is stored in the archive (.prm, .xi, .mtr, .mtn2...), with the
    edits made to the archive. Returns {asset, file, path, size, temporary}. Errors: FILE_NOT_FOUND (details.files),
    FILE_EXISTS, INVALID_ARGUMENT (the folder does not exist), NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        file: name of the file in the archive (see archive_list_files).
        dest: absolute path of the file to write, or of an existing folder (the file keeps its name); omitted, a new
            temporary folder (the path is in the result).
        overwrite: replace an existing file.
    """
    return ctl.archive_export_file(asset_path, file, dest, overwrite)


@operation("archive.extract")
def archive_extract(ctl: StudioController, asset_path: str, dest_dir: str | None = None,
                    overwrite: bool = False) -> dict:
    """Writes every file of an archive asset, as stored, into a folder. Returns {asset, folder, temporary, count,
    files [{file, size}]}. Errors: FILE_EXISTS (one of the files is there, details.files), INVALID_ARGUMENT,
    NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        dest_dir: absolute path of the folder (made when missing; its parent must exist); omitted, a new temporary
            folder.
        overwrite: replace files already there.
    """
    return ctl.archive_extract(asset_path, dest_dir, overwrite)


@operation("texture.export")
def texture_export(ctl: StudioController, asset_path: str, texture: str | None = None, dest: str | None = None,
                   overwrite: bool = False) -> dict:
    """Writes a texture of an archive asset as a PNG (decoded to RGBA, top row first), named <archive>_<texture>.png
    by default. Returns the texture summary with path, size and temporary. Errors: EDIT_FAILED (no such texture),
    FILE_EXISTS, INVALID_ARGUMENT (dest is not a .png), NOT_AN_ARCHIVE.

    Args:
        asset_path: path of the archive asset.
        texture: the texture by file ("000.xi"), name or index; the first one when omitted.
        dest: absolute path of the .png, or of an existing folder; omitted, a new temporary folder.
        overwrite: replace an existing file.
    """
    return ctl.texture_export(asset_path, texture, dest, overwrite)
