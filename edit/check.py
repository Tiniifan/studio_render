"""validate(archive): what keeps an archive from being committed, and what may not work in game; summary(archive)."""
import contextlib
import io

from core import eleven
from edit import formats
from edit.archive import ANIMATION_EXTENSIONS, ArchiveEdit, file_format, mesh_name
from edit.common import EditError, hash_name, name_hash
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
    from core import model as model_module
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

    # RES.bin and the files it numbers: what the edit made inconsistent blocks it, what the archive already had warns
    if "RES.bin" in archive.files:
        before = _baseline_structure(archive) if changed else None
        for key, text in structure(archive):
            if before is not None and key not in before:
                errors.append(text)
            else:
                warnings.append(text if before is None else f"{text} (unchanged)")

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


# The tables that number files by rank: extension, then the kinds that can number it (the first the file has)
RANKED = ((".xi", ("TEXTURE_DATA",)), (".atr", ("MATERIAL_2", "MATERIAL_DATA")),
          (".mtr", ("MATERIAL_1", "MATERIAL_2", "MATERIAL_DATA")))
# The files that carry their own name and the table listing them: kind, extensions, what they are
NAMED = (("MESH_NAME", (".prm",), "mesh"), ("BONE", (".mbn",), "bone"), ("PROPERTIES", (".cmn",), "property"),
         ("TEXPROJ", (".txp",), "texture projection"), ("SHADING", (".sil",), "outline"),
         ("ANIMATION_MTN2", (".mtn2",), "animation"), ("ANIMATION_MTN3", (".mtn3",), "animation"),
         ("ANIMATION_IMM2", (".imm2",), "animation"), ("ANIMATION_MTM2", (".mtm2",), "animation"),
         ("MTNINF", (".mtninf",), "split"), ("IMMINF", (".imminf",), "split"), ("MTMINF", (".mtminf",), "split"))


def _file_name(archive, file, kind):
    """The name (or hash) a file carries, by its kind; None when it cannot be read."""
    try:
        if kind == "MESH_NAME":
            return mesh_name(archive.raw(file))
        if kind == "BONE":
            return formats.decode_bone(archive.raw(file), file, archive.name_of)["hash"]
        if kind == "PROPERTIES":
            return archive.prop(file).name
        if kind == "TEXPROJ":
            return archive.texproj(file).name
        if kind == "SHADING":
            return archive.outline(file).name
        if kind.startswith("ANIMATION"):
            return archive.animation(file).name
        return archive.split(file).name
    except Exception:
        return None


def structure(archive):
    """The inconsistencies of RES.bin with the files of the archive, as [(key, text)] (key: a stable tuple, to
    compare with the archive before the edit): files RES.bin does not number or names it numbers without a file
    (.xi / TEXTURE_DATA, .atr / MATERIAL_2, .mtr / MATERIAL_1, by rank), files that carry a name RES.bin does not list
    and names it lists without their file (meshes, bones, properties, texture projections, outlines, animations,
    splits), a mesh whose material RES.bin does not have, a texture unit whose texture is not in TEXTURE_DATA, a
    texture projection or outline naming a material or mesh that is not there, duplicate names and hashes."""
    if "RES.bin" not in archive.files:
        return []
    res = archive.res
    issues = []
    for extension, kinds in RANKED:
        kind = next((kind for kind in kinds if res.names(kind)), kinds[0])
        names, files = res.names(kind), archive.names("*" + extension)
        if len(files) > len(names):
            issues.append((("unnumbered", extension), f"{len(files)} {extension} files but RES.bin {kind} numbers "
                           f"{len(names)}: {', '.join(files[len(names):])} not used"))
        elif files and len(names) > len(files) and kind != "MATERIAL_DATA":
            issues.append((("no file", extension), f"RES.bin {kind} numbers {len(names)} but there are {len(files)} "
                           f"{extension} files: {', '.join(names[len(files):])} without one"))

    for kind, extensions, label in NAMED:
        files = [file for file in archive.names() if file.lower().endswith(extensions)]
        table = res.table(kind)
        if not files and table is None:
            continue
        listed = {entry.hash: entry.name for entry in res.entries(kind)}
        found = {}
        for file in files:
            name = _file_name(archive, file, kind)
            if name is None:
                continue
            value = name if isinstance(name, int) else name_hash(name)
            found[value] = file
            if value not in listed:
                issues.append((("unlisted", kind, value), f"{file}: the {label} {archive.name_of(value) or name} is not "
                               f"in RES.bin {kind}"))
        for value, name in listed.items():
            if files and value not in found:
                issues.append((("no file", kind, value), f"RES.bin {kind} lists the {label} {name}, no "
                               f"{'/'.join(extensions)} file has it"))

    materials = set(res.names("MATERIAL_2")) | set(res.names("MATERIAL_1")) | set(res.names("MATERIAL_DATA"))
    for file in archive.names("*.prm"):
        try:
            mesh = archive.mesh(file)
        except EditError:
            continue
        if mesh.material not in materials:
            issues.append((("material", mesh.name, mesh.material), f"{file}: the material {mesh.material} of "
                           f"{mesh.name} is not in RES.bin (no render state, lighting or texture)"))
    textures = {entry.hash for entry in res.entries("TEXTURE_DATA")}
    for entry in res.entries("MATERIAL_DATA"):
        for unit in res.texture_units(entry.name):
            if unit["texture"] is not None and name_hash(unit["texture"]) not in textures:
                issues.append((("unit", entry.name, unit["slot"]), f"RES.bin MATERIAL_DATA {entry.name}: texture "
                               f"unit {unit['slot']} uses {unit['texture']}, not in TEXTURE_DATA"))
    for file in archive.names("*.txp"):
        try:
            texproj = archive.texproj(file)
        except EditError:
            continue
        if texproj.material not in materials:
            issues.append((("texproj", texproj.name, texproj.material), f"{file}: the texture projection "
                           f"{texproj.name} is for the material {texproj.material}, not in RES.bin"))
    meshes = {name for name in res.names("MESH_NAME")} | {mesh_name(archive.raw(file))
                                                          for file in archive.names("*.prm")}
    for file in archive.names("*.sil"):
        try:
            outline = archive.outline(file)
        except EditError:
            continue
        for name in outline.meshes:
            if name not in meshes:
                issues.append((("outline", outline.name, name), f"{file}: the outline {outline.name} lists the mesh "
                               f"{name}, not in the archive"))

    for kind in res.kinds():
        seen, hashes = {}, {}
        for entry in res.entries(kind):
            if entry.name in seen:
                seen[entry.name] += 1
            else:
                seen[entry.name] = 1
                other = hashes.setdefault(entry.hash, entry.name)
                if other != entry.name:
                    issues.append((("collision", kind, entry.hash), f"RES.bin {kind}: {other} and {entry.name} have "
                                   f"the same hash {hash_name(entry.hash)}"))
        for name, count in seen.items():
            if count > 1:
                issues.append((("duplicate", kind, name), f"RES.bin {kind} lists {name} {count} times"))
    return issues


def _baseline_structure(archive):
    """The keys of structure() for the archive as it was opened (inconsistencies that do not come from the edit)."""
    if getattr(archive, "_baseline_structure", None) is None:
        try:
            original = ArchiveEdit(archive.data, archive.name, archive.engine)
            archive._baseline_structure = {key for key, _ in structure(original)}
        except Exception:
            archive._baseline_structure = set()
    return archive._baseline_structure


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
