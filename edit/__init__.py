"""The editing library: read and change the files of a Level-5 archive, without Qt and without Blender.

A facade over studio_eleven's readers and writers (loaded by core/eleven.py). Each file is written by the writer the
addon uses at export, fed the way the addon feeds it from a Blender scene (operators/io/fileio_*.py), so the files
are those an export would give. ArchiveEdit opens an archive as a transaction over a copy of its files; validate
checks it before a commit; summary describes it in a few lines.

    archive = ArchiveEdit(data, "b000002.xc", engine="IE4")
    mesh = archive.mesh(0)
    mesh.positions[:, 1] += 2.0
    archive.save_mesh(mesh)
    report = validate(archive)          # {"errors": [], "warnings": [...]}
    data = archive.pack()

Structural changes keep RES.bin (now an editable model, edit.Res, written back by studio_eleven's writers) and the
numbering of the files in step: archive.duplicate_mesh, rename_mesh, remove_mesh, add_texture, duplicate_material...

In studio_render, archive_edit(asset_path, script) runs a script with `archive` (the ArchiveEdit of the asset), `np`
and `edit` (this package), then validates, packs and puts the archive in place of the asset (undoable).
"""
from edit.archive import FORMATS, WRITABLE, ArchiveEdit, file_format
from edit.check import list_files, summary, validate
from edit.common import COMPRESSIONS, EditError, compression, hash_name, name_hash
from edit.formats import (Animation, Camera, Combiner, LutFile, Material, Outline, Property, ShaderBinary, Split,
                          TexProj, Texture, atr_constants, pixel_format_names)
from edit.mesh import MAX_MESH_BONES, MAX_VERTICES, Mesh
from edit.res import Res, ResEntry

__all__ = ["ArchiveEdit", "Res", "ResEntry", "EditError", "validate", "summary", "list_files", "file_format", "hash_name",
           "name_hash", "Mesh", "Texture", "Material", "Combiner", "LutFile", "ShaderBinary", "Outline", "TexProj",
           "Property", "Animation", "Split", "Camera", "atr_constants", "pixel_format_names", "MAX_MESH_BONES",
           "MAX_VERTICES", "FORMATS", "WRITABLE", "COMPRESSIONS", "compression", "open_archive"]


def open_archive(path, engine=None, compression="BEST", best_pixel_format=True):
    """An ArchiveEdit of an archive file on disk (outside a project: tests, scripts)."""
    import os
    with open(path, "rb") as stream:
        return ArchiveEdit(stream.read(), os.path.basename(path), engine, compression, best_pixel_format)
