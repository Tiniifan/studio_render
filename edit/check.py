"""validate(archive): what keeps an archive from being committed, and what may not work in game; summary(archive)."""
import contextlib
import io

import eleven
from edit.archive import ANIMATION_EXTENSIONS, ArchiveEdit, file_format
from edit.common import EditError, hash_name
from edit.mesh import MAX_MESH_BONES, check_mesh


def _known_program(archive, value):
    """(known, skinned or None) of a render program hash: the archive's render library or the engine's defaults."""
    res = eleven.res()
    for program in archive.res.library.get("render_programs", []):
        if res.get_name_hash(program["name"]) == value:
            return True, None
    if not archive.engine:
        return True, None
    for part in eleven.engine_parts(archive.engine):
        try:
            default = eleven.render_defaults().find_render_default_by_hash(part, value)
        except Exception:
            return True, None
        if default is not None:
            return True, default.data.get("skinned")
    return False, None


def _read_model(name, data):
    """(model, [lines the reader printed]) of studio_render's reader on the packed archive."""
    import model as model_module
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        read = model_module.read(data, name)
    lines = [line.strip() for line in output.getvalue().splitlines() if line.strip()]
    return read, lines


def validate(archive, read_model=True):
    """Checks an archive: {"errors": [...], "warnings": [...]}; a commit needs no error.

    Errors: a file changed by the edit that studio_eleven's readers cannot read again, an archive that does not pack or that
    studio_render's reader (model.read) cannot read without a new error, a mesh with more than 65535 vertices or broken
    arrays, a texture whose size is not a multiple of 8. Warnings (the addon's checks, the file is written anyway): a
    mesh over 24 bones (MAX_MESH_BONES: the palette of the games), a skinned mesh with a rigid render program or the
    reverse, a render program neither the archive nor the engine knows, a mesh whose material the archive does not
    list, files that RES.bin does not number (more .xi, .atr or .mtr than its tables), animation keys past the frame
    count, splits outside their animation, a texture whose size is not a power of two.
    """
    errors, warnings = [], []
    if not isinstance(archive, ArchiveEdit):
        raise EditError("validate takes an ArchiveEdit")
    changed = {change["file"] for change in archive.changes()}

    for file in archive.names():
        kind = file_format(file)
        if kind in (None, "archive"):
            continue
        try:
            obj = archive.decode(file)
        except Exception as error:
            text = str(error) if isinstance(error, EditError) else f"{file} could not be read: {error}"
            # A file the readers already failed on before the edit does not block it
            (errors if file in changed else warnings).append(text if file in changed else f"{text} (unchanged)")
            continue
        if obj is None:
            continue
        if kind == "mesh":
            _check_mesh(archive, obj, errors, warnings)
        elif kind == "texture":
            if obj.width % 8 or obj.height % 8:
                errors.append(f"{file}: {obj.width}x{obj.height}, a texture is made of 8x8 tiles")
            elif obj.width & (obj.width - 1) or obj.height & (obj.height - 1):
                warnings.append(f"{file}: {obj.width}x{obj.height} is not a power of two")
        elif kind == "animation":
            summary = obj.summary()
            if summary["last_key"] > obj.frame_count:
                warnings.append(f"{file}: keys up to frame {summary['last_key']}, past its {obj.frame_count} frames")
        elif kind == "split":
            animation = next((each for each in _animations(archive) if each.name == obj.animation), None)
            if obj.start > obj.end:
                warnings.append(f"{file}: split {obj.name} starts after it ends ({obj.start} > {obj.end})")
            elif animation is not None and obj.end > animation.frame_count:
                warnings.append(f"{file}: split {obj.name} ends at {obj.end}, past the {animation.frame_count} frames "
                                f"of {animation.name}")

    res = archive.res
    for extension, kinds in ((".xi", ("TEXTURE_DATA",)), (".atr", ("MATERIAL_2", "MATERIAL_DATA")),
                             (".mtr", ("MATERIAL_1", "MATERIAL_2", "MATERIAL_DATA"))):
        names = next((res.names(kind) for kind in kinds if res.names(kind)), [])
        count = len(archive.names("*" + extension))
        if "RES.bin" in archive.files and count > len(names):
            warnings.append(f"{count} {extension} files but RES.bin numbers {len(names)}: the others are not used "
                            "(a new texture or material is a structural change, not supported yet)")
    if "RES.bin" in archive.files:
        meshes = set(res.names("MESH_NAME"))
        for file in archive.names("*.prm"):
            try:
                mesh = archive.mesh(file)
            except EditError:
                continue
            if meshes and mesh.name not in meshes:
                warnings.append(f"{file}: RES.bin does not list the mesh {mesh.name}")

    if not errors:
        try:
            data = archive.pack()
            eleven.xpck().open_file(data)
        except Exception as error:
            errors.append(f"the archive does not pack: {error}")
            data = None
        if data is not None and read_model:
            try:
                _, lines = _read_model(archive.name, data)
                before = set(_baseline(archive)) if changed else set(lines)
                errors += [f"model.read: {line}" for line in lines if "[studio_render]" in line and line not in before]
                warnings += [f"model.read: {line}" for line in lines if "[studio_render]" not in line
                             or line in before][:20]
            except Exception as error:
                errors.append(f"model.read failed: {error}")
    return {"errors": errors, "warnings": warnings}


def _baseline(archive):
    """The lines model.read prints for the archive as it was opened (they do not come from the edit)."""
    if getattr(archive, "_baseline_lines", None) is None:
        try:
            archive._baseline_lines = _read_model(archive.name, archive.data)[1]
        except Exception:
            archive._baseline_lines = []
    return archive._baseline_lines


def _animations(archive):
    found = []
    for file in archive.names():
        if file.lower().endswith(ANIMATION_EXTENSIONS):
            try:
                found.append(archive.animation(file))
            except EditError:
                pass
    return found


def _check_mesh(archive, mesh, errors, warnings):
    problems = check_mesh(mesh)
    if problems:
        errors.append(f"{mesh.file}: " + "; ".join(problems))
        return
    if mesh.vertex_count > 65535:
        errors.append(f"{mesh.file}: {mesh.vertex_count} vertices, 65535 at most")
    used = len(mesh.used_bones())
    if used > MAX_MESH_BONES:
        warnings.append(f"{mesh.file}: {mesh.name} uses {used} bones, over the {MAX_MESH_BONES} of the bone palette "
                        "(unstable in game, the mesh explodes in the Yo-kai Watch games)")
    known, skinned = _known_program(archive, mesh.render_program)
    if not known:
        warnings.append(f"{mesh.file}: render program {hash_name(mesh.render_program)} is neither in the archive "
                        f"nor in the engine {archive.engine}")
    elif skinned is not None and skinned != (used > 0):
        warnings.append(f"{mesh.file}: render program {hash_name(mesh.render_program)} is "
                        f"{'skinned' if skinned else 'rigid'} but the mesh is {'skinned' if used else 'rigid'}")
    if mesh.material not in archive.material_names():
        warnings.append(f"{mesh.file}: material {mesh.material} is not in the archive")
    if any(ord(c) > 127 for c in mesh.name + mesh.material):
        warnings.append(f"{mesh.file}: non ASCII name, xmpr.write counts its length in characters, not bytes")


def summary(archive):
    """A short view of an archive, for an agent: its files by kind, meshes, materials, textures, bones (count and
    names), animations, splits, cameras, the render library and the other files, with sizes."""
    def safe(make):
        try:
            return make()
        except EditError as error:
            return {"error": str(error)}

    meshes = [safe(lambda file=file: archive.mesh(file).summary()) for file in archive.names("*.prm")]
    for mesh in meshes:
        mesh.pop("texspace", None)
    bones = safe(archive.bones)
    splits = safe(archive.splits)
    cameras = safe(archive.cameras)
    other = [{"file": file, "size": len(archive.raw(file)), "format": file_format(file)}
             for file in archive.names()
             if file_format(file) in (None, "archive", "res", "camera order", "shader binary", "outline",
                                      "texture projection")]
    return {
        "name": archive.name,
        "file_version": archive.file_version,
        "files": len(archive.files),
        "size": sum(len(data) for data in archive.files.values()),
        "meshes": meshes,
        "materials": [safe(lambda name=name: archive.material(name).summary()) for name in archive.material_names()],
        "textures": [safe(lambda file=file: archive.texture(file).summary()) for file in archive.names("*.xi")],
        "bones": {"count": len(bones), "names": [bone["name"] for bone in bones][:64]} if isinstance(bones, list)
        else bones,
        "animations": [safe(lambda file=file: archive.animation(file).summary()) for file in archive.names()
                       if file.lower().endswith(ANIMATION_EXTENSIONS)],
        "splits": [split.summary() for split in splits] if isinstance(splits, list) else splits,
        "cameras": [camera.summary() for camera in cameras] if isinstance(cameras, list) else cameras,
        "properties": [safe(lambda file=file: archive.prop(file).summary()) for file in archive.names("*.cmn")],
        "render_library": {kind: len(entries) for kind, entries in archive.res.library.items() if entries},
        "other_files": other,
    }


def list_files(archive):
    """[{name, size, format, decoded, writable}] of the files of an archive: decoded = the library decodes it,
    writable = a save_* writes it back (the others: bytes only, set_raw)."""
    from edit.archive import WRITABLE
    result = []
    for name in archive.names():
        kind = file_format(name)
        writable = kind in WRITABLE and not name.lower().endswith((".mtn3", ".imm3", ".mtm3"))
        result.append({"name": name, "size": len(archive.raw(name)), "format": kind,
                       "decoded": kind not in (None, "archive"), "writable": writable})
    return result
