"""ArchiveEdit: an archive opened as a transaction over a copy of its files."""
import copy
import fnmatch
import os
import struct

import numpy as np

from core import eleven
from edit import formats
from edit.common import EditError, compression, compression_method, hash_name, name_hash
from edit.mesh import Mesh, decode_mesh, encode_mesh
from edit.res import Res, check_name

# What each extension holds (archive.list_files, read_file); None: kept as bytes only
FORMATS = {
    ".prm": "mesh", ".xi": "texture", ".atr": "render state", ".mtr": "lighting", ".cmb": "combiner",
    ".lut": "lut", ".shdc": "shader binary", ".mbn": "bone", ".sil": "outline", ".txp": "texture projection",
    ".cmn": "property", ".mtn2": "animation", ".imm2": "animation", ".mtm2": "animation", ".mtn3": "animation",
    ".imm3": "animation", ".mtm3": "animation", ".mtninf": "split", ".imminf": "split", ".mtminf": "split",
    ".cmr2": "camera", ".cmr": "camera", ".xc": "archive", ".xv": "archive", ".xk": "archive",
}
# Formats save_* (or the Res model for RES.bin) writes back; the others are read only (bones, V3 animations, mtninf2...) or bytes
WRITABLE = {"mesh", "texture", "render state", "lighting", "combiner", "lut", "shader binary", "outline",
            "texture projection", "property", "animation", "split", "camera", "res"}

ANIMATION_EXTENSIONS = (".mtn2", ".imm2", ".mtm2", ".mtn3", ".imm3", ".mtm3")
SPLIT_EXTENSIONS = (".mtninf", ".imminf", ".mtminf")
CAMERA_EXTENSIONS = (".cmr2", ".cmr")


def mesh_name(data):
    """The mesh name of the bytes of a .prm (its XMPR header), without decoding the mesh; None when unreadable."""
    try:
        offset, length = struct.unpack_from("<II", data, 48)
        return data[offset:offset + length].rstrip(b"\x00").decode("shift-jis") or None
    except (struct.error, UnicodeDecodeError):
        return None


def file_format(name):
    """What a file of an archive holds, from its name: "mesh", "texture"... "res" for RES.bin, None when unknown."""
    if name == "RES.bin":
        return "res"
    if name == "CMR.bin":
        return "camera order"
    return FORMATS.get(os.path.splitext(name)[1].lower())


class ArchiveEdit:
    """A Level-5 archive (.xc / .xv / .xk, or an archive inside a .pck) opened for editing, on a copy of its files.

    Nothing changes in the project until the transaction is committed (archive_edit does it after the script, when
    validate finds no error). Bytes: files, raw, set_raw, add, remove, rename. Decoded objects: mesh, texture,
    material, combiner, lut, shader, outline, texproj, prop, animation, split, camera (and bones, read only); change
    the object, then save it (save_mesh, save_texture... or save(obj)): an object that is not saved changes nothing.
    Asking twice for the same file gives the same object until it is saved; after a save, the file is decoded again.
    A file is found by its name ("000.prm"), the name of what it holds (a mesh, texture, material, animation...) or
    its index among the files of its kind.

    name: the asset name; engine: the engine id of the project; file_version: 1 (IE4, XRES) or 2 (the other games),
    the version new files are written in (an edited file keeps its own version).

    The two export options of the addon: compression, the compression of every block written by a save_* and of the
    archive packed again ("BEST": the smallest of the Level-5 methods for each block, "NONE", "LZ10", "HUFFMAN_4",
    "HUFFMAN_8", "RLE"); best_pixel_format, save_texture writes in the lightest pixel format that keeps the picture
    instead of the texture's own. Both can be changed between saves (archive.compression = "LZ10") and per call of
    save_texture. written: {file: {"compression", "pixel_format" (textures)}} of the files saved, also in changes().
    """

    def __init__(self, data, name="archive", engine=None, compression="BEST", best_pixel_format=True):
        files = eleven.xpck().open_file(bytes(data))
        compression_method(compression)
        self.name = name
        self.engine = engine
        self.compression = compression
        self.best_pixel_format = bool(best_pixel_format)
        self.written = {}
        self._original = dict(files)
        self._files = dict(files)
        self._decoded = {}
        self._res = None
        self._names = None
        self.data = bytes(data)

    def __repr__(self):
        return f"<ArchiveEdit {self.name} {len(self._files)} files>"

    # Bytes

    @property
    def files(self):
        """{file name: bytes} of the archive as it is now (a copy: change it with set_raw, add, remove, rename)."""
        self._sync_res()
        return dict(sorted(self._files.items()))

    def names(self, pattern="*"):
        """The file names matching a glob pattern ("*.prm"), sorted."""
        return sorted(name for name in self._files if fnmatch.fnmatch(name.lower(), pattern.lower()))

    def raw(self, name):
        """The bytes of a file."""
        if name == "RES.bin":
            self._sync_res()
        if name not in self._files:
            raise EditError(f"{self.name} has no file {name} (files: {', '.join(sorted(self._files))})")
        return self._files[name]

    def set_raw(self, name, data):
        """Replaces the bytes of a file (it must exist: add() for a new one)."""
        self.raw(name)
        self._put(name, data)

    def add(self, name, data):
        """Adds a file, as bytes: RES.bin is not updated (add_mesh, add_texture, duplicate_material... add a file and
        its RES entries together; validate reports a file RES.bin does not number)."""
        if name in self._files:
            raise EditError(f"{self.name} already has a file {name}")
        if not name or "/" in name or "\\" in name:
            raise EditError(f"invalid file name {name!r}")
        self._put(name, data)

    def remove(self, name):
        """Removes a file."""
        self.raw(name)
        del self._files[name]
        self._forget(name)

    def rename(self, old, new):
        """Renames a file (its numbering decides which RES entry it goes with: 000.atr is the first MATERIAL_2)."""
        data = self.raw(old)
        if new in self._files:
            raise EditError(f"{self.name} already has a file {new}")
        del self._files[old]
        self._forget(old)
        self._put(new, data)

    def _put(self, name, data):
        if not isinstance(data, (bytes, bytearray)):
            raise EditError(f"{name}: the data must be bytes, not {type(data).__name__}")
        self._files[name] = bytes(data)
        self._forget(name)

    def _forget(self, name):
        """Drops what was decoded from a file that changed: the object, the materials it is part of, the names."""
        self._decoded.pop(name, None)
        self.written.pop(name, None)
        for key in [key for key in self._decoded if key.startswith("material:")]:
            if name in (self._decoded[key].atr_file, self._decoded[key].mtr_file):
                del self._decoded[key]
        if name == "RES.bin":
            self._res = None
            self._names = None
            self._decoded.clear()

    def changes(self):
        """[{file, change: "added" | "modified" | "removed", size}] since the archive was opened; a file written by
        a save_* also has the compression it was written with (and the pixel_format of a texture)."""
        self._sync_res()
        result = []
        for name in sorted(set(self._files) | set(self._original)):
            if name not in self._original:
                result.append({"file": name, "change": "added", "size": len(self._files[name])})
            elif name not in self._files:
                result.append({"file": name, "change": "removed", "size": 0})
            elif self._files[name] != self._original[name]:
                result.append({"file": name, "change": "modified", "size": len(self._files[name])})
            if result and result[-1]["file"] == name and name in self.written and name in self._files:
                result[-1].update(self.written[name])
        return result

    def pack(self):
        """The bytes of the archive with its files as they are now (xpck.pack_archive_bytes, as the addon writes it,
        its name table compressed with archive.compression)."""
        self._sync_res()
        if not self.changes():
            return self.data
        with compression(self.compression):
            return eleven.xpck().pack_archive_bytes(dict(self._files))

    # Names

    @property
    def res(self):
        """RES.bin decoded (Res): its tables, editable (see Res). A change of the model is written into RES.bin (with
        archive.compression, in the archive's version) before the files are read, compared or packed."""
        if self._res is None:
            self._res = Res(self._files.get("RES.bin"))
        return self._res

    def save_res(self, res=None):
        """Writes RES.bin from the model (archive.res by default) even when it did not change, with
        archive.compression; RES.bin is decoded again afterwards."""
        res = res or self.res
        if "RES.bin" not in self._files:
            raise EditError(f"{self.name} has no RES.bin")
        method = self.compression
        data = res.encode(method)
        self._put("RES.bin", data)
        self.written["RES.bin"] = {"compression": method}
        return "RES.bin"

    def _sync_res(self):
        """Writes RES.bin again when its model changed; the decoded objects (names, samplers, texture units) are
        dropped."""
        res = self._res
        if res is None or not res.changed or "RES.bin" not in self._files:
            return
        data = res.encode(self.compression)
        self._files["RES.bin"] = data
        res.data = data
        res.changed = False
        self.written["RES.bin"] = {"compression": self.compression}
        self._names = None
        self._decoded.clear()

    @property
    def file_version(self):
        if "RES.bin" in self._files:
            return self.res.version
        if self.engine:
            try:
                part = eleven.engine_parts(self.engine)[0]
                return eleven.engines().get_engine(part).file_version
            except Exception:
                pass
        return 2

    def name_of(self, value):
        """The name of a hash (a bone, mesh, material, texture, animation...) the archive knows, or None."""
        if self._names is None:
            self._names = self.res.all_names()
            for file in self.names("*.prm"):
                name = mesh_name(self._files[file])
                if name:
                    self._names.setdefault(eleven.res().get_name_hash(name), name)
        return self._names.get(int(value))

    def _name(self, value):
        return self.name_of(value) or hash_name(value)

    # Lookup

    def _find(self, key, extensions, label, name_of=None):
        """The file of a decoded object: by file name, by the name of what it holds, or by index."""
        files = sorted(name for name in self._files if name.lower().endswith(extensions))
        if isinstance(key, int) and not isinstance(key, bool):
            if 0 <= key < len(files):
                return files[key]
            raise EditError(f"{self.name} has {len(files)} {label} files, no index {key}")
        if key in files:
            return key
        if name_of is not None:
            for file in files:
                try:
                    if name_of(file) == key:
                        return file
                except Exception:
                    continue
        raise EditError(f"{self.name} has no {label} {key!r} ({label} files: {', '.join(files) or 'none'})")

    def _cached(self, file, decode):
        if file not in self._decoded:
            try:
                self._decoded[file] = decode(self._files[file])
            except EditError:
                raise
            except Exception as error:
                raise EditError(f"{file} could not be read: {error}")
        return self._decoded[file]

    def save(self, obj):
        """Saves a decoded object (Mesh, Texture, Material, Combiner, LutFile, ShaderBinary, Outline, TexProj,
        Property, Animation, Split, Camera, Res) into its file."""
        savers = {Mesh: self.save_mesh, formats.Texture: self.save_texture, formats.Material: self.save_material,
                  formats.Combiner: self.save_combiner, formats.LutFile: self.save_lut,
                  formats.ShaderBinary: self.save_shader, formats.Outline: self.save_outline,
                  formats.TexProj: self.save_texproj, formats.Property: self.save_prop,
                  formats.Animation: self.save_animation, formats.Split: self.save_split,
                  formats.Camera: self.save_camera, Res: self.save_res}
        for kind, saver in savers.items():
            if isinstance(obj, kind):
                return saver(obj)
        raise EditError(f"save() does not know {type(obj).__name__}")

    def _store(self, file, encode, method=None, **info):
        """Writes into file what encode() returns, encoded with the compression method (archive.compression by
        default); written[file] records it with info."""
        if file not in self._files:
            raise EditError(f"{file} is not in {self.name} any more")
        method = method or self.compression
        with compression(method):
            data = encode()
        self._put(file, data)
        self.written[file] = dict(compression=method, **info)
        return file

    # Meshes

    def meshes(self):
        """Every mesh (Mesh objects), in file order."""
        return [self.mesh(file) for file in self.names("*.prm")]

    def mesh(self, key):
        """A mesh (Mesh) by file ("000.prm"), mesh name or index."""
        file = self._find(key, (".prm",), "mesh", lambda name: self.mesh(name).name)
        return self._cached(file, lambda data: decode_mesh(data, file, self.name_of))

    def save_mesh(self, mesh):
        """Writes a Mesh into its file with xmpr.write (see Mesh for what saving does to the vertices)."""
        return self._store(mesh.file, lambda: encode_mesh(mesh))

    # Textures

    def _texture_entries(self):
        """{file: (hash, entry)} of the .xi files in the order of TEXTURE_DATA (entry: {name, sampler})."""
        entries = self.res.entries("TEXTURE_DATA")
        found = {}
        for index, file in enumerate(self.names("*.xi")):
            if index < len(entries):
                found[file] = (entries[index].hash, {"name": entries[index].name,
                                                     "sampler": self.res.sampler(index)})
            else:
                found[file] = (None, None)
        return found

    def textures(self):
        return [self.texture(file) for file in self.names("*.xi")]

    def texture(self, key):
        """A texture (Texture) by file ("000.xi"), texture name (RES TEXTURE_DATA) or index."""
        def name_of(file):
            entry = self._texture_entries().get(file, (None, None))[1]
            return entry["name"] if entry else None
        file = self._find(key, (".xi",), "texture", name_of)
        def decode(data):
            _, entry = self._texture_entries().get(file, (None, None))
            return formats.decode_texture(data, file, entry["name"] if entry else None,
                                          entry.get("sampler") if entry else None)
        return self._cached(file, decode)

    def save_texture(self, texture, pixel_format=None, best_pixel_format=None, compression=None):
        """Writes a Texture with imgc.write: in pixel_format when given ("best" included); else, with
        best_pixel_format (archive.best_pixel_format by default), in the lightest format that keeps the picture with
        the compressions allowed (the export's "best pixel format"); else in its own pixel_format. compression: of
        this file (archive.compression by default). texture.pixel_format is the one written. Its size may change;
        its sampler stays (RES.bin: set_sampler changes it)."""
        best = self.best_pixel_format if best_pixel_format is None else bool(best_pixel_format)
        method = compression or self.compression
        file = self._store(texture.file, lambda: formats.encode_texture(texture, pixel_format, best, method), method)
        self.written[file]["pixel_format"] = texture.pixel_format
        return file

    # Materials

    def material_names(self):
        """The materials of the archive: those of RES.bin (MATERIAL_DATA, MATERIAL_2, MATERIAL_1) and of the meshes."""
        names = []
        for kind in ("MATERIAL_DATA", "MATERIAL_2", "MATERIAL_1"):
            names += [name for name in self.res.names(kind) if name not in names]
        for file in self.names("*.prm"):
            try:
                material = self.mesh(file).material
            except EditError:
                continue
            if material not in names:
                names.append(material)
        return names

    def material(self, key):
        """A material (Material) by name or index (in material_names() order). Its .atr is numbered like the
        MATERIAL_2 table of RES.bin, its .mtr like MATERIAL_1."""
        names = self.material_names()
        if isinstance(key, int) and not isinstance(key, bool):
            if not 0 <= key < len(names):
                raise EditError(f"{self.name} has {len(names)} materials, no index {key}")
            key = names[key]
        if key not in names:
            raise EditError(f"{self.name} has no material {key!r} (materials: {', '.join(names) or 'none'})")
        cache = "material:" + key
        if cache in self._decoded:
            return self._decoded[cache]
        atr_names = self.res.names("MATERIAL_2") or self.res.names("MATERIAL_DATA")
        mtr_names = self.res.names("MATERIAL_1") or atr_names
        atr_files, mtr_files = self.names("*.atr"), self.names("*.mtr")
        atr_file = atr_files[atr_names.index(key)] if key in atr_names and atr_names.index(key) < len(atr_files) else None
        mtr_file = mtr_files[mtr_names.index(key)] if key in mtr_names and mtr_names.index(key) < len(mtr_files) else None
        textures = []
        data = next((entry for entry in self.res.tables.get("MATERIAL_DATA", {}).values() if entry["name"] == key), None)
        if data:
            texture_table = self.res.tables.get("TEXTURE_DATA", {})
            modes = data.get("texture_modes", [])
            for slot, value in enumerate(data["textures"]):
                entry = texture_table.get(value)
                mode = modes[slot] if slot < len(modes) else 1
                textures.append({"slot": slot, "name": entry["name"] if entry else hash_name(value),
                                 "mode": eleven.res().TEXTURE_MODE_VALUE_TO_NAME.get(mode, mode)})
        try:
            atr = eleven.atr().read_atr(self._files[atr_file]) if atr_file else None
            lighting = eleven.mtr().read_mtr(self._files[mtr_file]) if mtr_file else None
        except Exception as error:
            raise EditError(f"material {key} could not be read: {error}")
        material = formats.Material(key, atr_file, atr, mtr_file, lighting, textures)
        self._decoded[cache] = material
        return material

    def save_material(self, material):
        """Writes a Material: its .atr with atr.write_atr (in the version of its state) and its .mtr with
        mtr.write_mtr (in the version of its lighting)."""
        written = []
        if material.atr is not None and material.atr_file:
            written.append(self._store(material.atr_file,
                                       lambda: formats.encode_atr(material.atr, self.file_version)))
        if material.lighting is not None and material.mtr_file:
            written.append(self._store(material.mtr_file,
                                       lambda: formats.encode_mtr(material.lighting, self.file_version)))
        return written

    # Render library

    def _library_name(self, kind, file, digits_at):
        try:
            index = int(file[digits_at:digits_at + 3])
            entries = self.res.library.get(kind, [])
            return entries[index]["name"] if index < len(entries) else None
        except ValueError:
            return None

    def combiner(self, key):
        """A combiner of the archive's render library (Combiner) by file ("000.cmb"), name or index."""
        file = self._find(key, (".cmb",), "combiner", lambda name: self._library_name("combiners", name, 0))
        return self._cached(file, lambda data: formats.decode_combiner(
            data, file, self._library_name("combiners", file, 0)))

    def save_combiner(self, combiner):
        return self._store(combiner.file, lambda: formats.encode_combiner(combiner))

    def lut(self, key):
        """A LUT of the render library (LutFile) by file ("000.lut"), name or index."""
        file = self._find(key, (".lut",), "lut", lambda name: self._library_name("luts", name, 0))
        return self._cached(file, lambda data: formats.decode_lut(data, file, self._library_name("luts", file, 0)))

    def save_lut(self, lut_file):
        return self._store(lut_file.file, lambda: formats.encode_lut(lut_file))

    def shader(self, key):
        """A vertex shader binary of the render library (ShaderBinary) by file ("SHD000.shdc") or index."""
        file = self._find(key, (".shdc",), "shader binary")
        return self._cached(file, lambda data: formats.decode_shader(data, file))

    def save_shader(self, binary):
        return self._store(binary.file, lambda: formats.encode_shader(binary))

    # Skeleton, outlines, texture projections, properties

    def bones(self):
        """The nodes of the skeleton (.mbn) as dicts, read only: studio_eleven writes them from Blender's bones."""
        return [self._cached(file, lambda data, file=file: formats.decode_bone(data, file, self.name_of))
                for file in self.names("*.mbn")]

    def outline(self, key):
        """An outline (Outline) by file ("000.sil"), name or index."""
        file = self._find(key, (".sil",), "outline", lambda name: self.outline(name).name)
        return self._cached(file, lambda data: formats.decode_outline(data, file, self.name_of))

    def save_outline(self, outline):
        return self._store(outline.file, lambda: formats.encode_outline(outline, self.file_version))

    def texproj(self, key):
        """A texture projection (TexProj) by file ("000.txp"), name or index."""
        file = self._find(key, (".txp",), "texture projection", lambda name: self.texproj(name).name)
        return self._cached(file, lambda data: formats.decode_texproj(data, file, self.name_of))

    def save_texproj(self, texproj):
        return self._store(texproj.file, lambda: formats.encode_texproj(texproj))

    def prop(self, key):
        """A property of the archive (Property, a .cmn file) by file, property name or index."""
        file = self._find(key, (".cmn",), "property", lambda name: self.prop(name).name)
        return self._cached(file, lambda data: formats.decode_property(data, file, self.name_of))

    def save_prop(self, prop):
        return self._store(prop.file, lambda: formats.encode_property(prop))

    # Animations

    def animations(self):
        return [self.animation(file) for file in self.names() if file.lower().endswith(ANIMATION_EXTENSIONS)]

    def animation(self, key):
        """An animation (Animation) by file ("000.mtn2"), animation name or index."""
        file = self._find(key, ANIMATION_EXTENSIONS, "animation", lambda name: self.animation(name).name)
        return self._cached(file, lambda data: formats.decode_animation(data, file))

    def save_animation(self, animation):
        """Writes an Animation with AnimationManager.Save (V1 / V2, its own version)."""
        return self._store(animation.file, lambda: formats.encode_animation(animation))

    def splits(self):
        return [self.split(file) for file in self.names() if file.lower().endswith(SPLIT_EXTENSIONS)]

    def split(self, key):
        """A split of an animation (Split) by file ("000.mtninf"), split name or index."""
        file = self._find(key, SPLIT_EXTENSIONS, "split", lambda name: self.split(name).name)
        return self._cached(file, lambda data: formats.decode_split(data, file, self.name_of))

    def save_split(self, split):
        return self._store(split.file, lambda: formats.encode_split(split))

    # Cameras

    def cameras(self):
        """The cameras in the order of CMR.bin (the order the cuts play), then the others."""
        files = [file for file in self.names() if file.lower().endswith(CAMERA_EXTENSIONS)]
        order = self.camera_order()
        return [self.camera(file) for file in order + [file for file in files if file not in order]]

    def camera(self, key):
        """A camera (Camera) by file ("000.cmr2"), name ("0x1234ABCD") or index in file order."""
        file = self._find(key, CAMERA_EXTENSIONS, "camera", lambda name: self.camera(name).name)
        return self._cached(file, lambda data: formats.decode_camera(data, file, self.name_of))

    def save_camera(self, camera):
        """Writes a Camera with xcma.write (its version, V1 or V2)."""
        return self._store(camera.file, lambda: formats.encode_camera(camera))

    def camera_order(self):
        """The camera files in the order of CMR.bin."""
        if "CMR.bin" not in self._files:
            return []
        try:
            hashes = eleven.xcmt().open(data=self._files["CMR.bin"])
        except Exception as error:
            raise EditError(f"CMR.bin could not be read: {error}")
        files = [file for file in self.names() if file.lower().endswith(CAMERA_EXTENSIONS)]
        by_hash = {}
        for file in files:
            by_hash.setdefault(self.camera(file).hash, file)
        return [by_hash[value] for value in hashes if value in by_hash]

    def set_camera_order(self, keys):
        """Writes CMR.bin (xcmt.write) with the cameras given (files, names or indices) in that order."""
        cameras = [self.camera(key) for key in keys]
        if "CMR.bin" not in self._files:
            self.add("CMR.bin", b"")
        self._store("CMR.bin", lambda: formats.encode_camera_order([camera.name for camera in cameras]))
        return "CMR.bin"

    # Structure: meshes, textures and materials added, renamed or removed with RES.bin and the numbering in step

    def _structure(self):
        """The Res of an archive whose structure can change (EditError without RES.bin or when it cannot be
        written)."""
        if "RES.bin" not in self._files:
            raise EditError(f"{self.name} has no RES.bin: meshes, textures and materials cannot be added, renamed or "
                            "removed in it")
        self.res.check_writable()
        return self.res

    def _new_file(self, extension):
        """The name of a new file numbered after the files of that extension ("003.prm")."""
        numbers = [int(file[:-len(extension)]) for file in self.names("*" + extension)
                   if file[:-len(extension)].isdigit()]
        number = max(numbers) + 1 if numbers else 0
        if number > 999:
            raise EditError(f"{self.name} already has files up to 999{extension}")
        return f"{number:03d}{extension}"

    def _add_encoded(self, file, encode, method=None, **info):
        """Adds file with what encode() returns (encoded with the compression); nothing is added when it fails."""
        if file in self._files:
            raise EditError(f"{self.name} already has a file {file}")
        self._files[file] = b""
        try:
            return self._store(file, encode, method, **info)
        except Exception:
            self._files.pop(file, None)
            self.written.pop(file, None)
            raise

    def _renumber(self, extension):
        """Renames the files of an extension 000, 001... in their order, after one was removed (when every one of
        them is numbered that way)."""
        files = self.names("*" + extension)
        if not all(file[:-len(extension)].isdigit() and len(file) == 3 + len(extension) for file in files):
            return
        wanted = [f"{index:03d}{extension}" for index in range(len(files))]
        if files == wanted:
            return
        moved = [(self._files.pop(file), self.written.pop(file, None)) for file in files]
        for file in files:
            self._forget(file)
        for file, (data, written) in zip(wanted, moved):
            self._files[file] = data
            if written is not None:
                self.written[file] = written

    def _check_rank(self, extension, kind):
        """EditError when RES.bin does not number the files of an extension one for one (a structural change would
        give files the wrong entries)."""
        files, names = len(self.names("*" + extension)), len(self.res.entries(kind))
        if files != names:
            raise EditError(f"{self.name} has {files} {extension} files but RES.bin numbers {names} in {kind}: they "
                            "must match before the structure changes (see validate)")

    def _mesh_names(self):
        return [mesh_name(self._files[file]) for file in self.names("*.prm")]

    def _retarget(self, old, new):
        """The animation nodes driving old (a name) drive new instead (V1 / V2 animations; the V3 ones are read only).
        Returns the files saved."""
        old_hash, new_hash = name_hash(old), name_hash(new)
        saved = []
        for file in self.names():
            if not file.lower().endswith(ANIMATION_EXTENSIONS[:3]):
                continue
            animation = self.animation(file)
            nodes = [node for _, node in animation.nodes() if int(node.Name) == old_hash]
            if nodes:
                for node in nodes:
                    node.Name = new_hash
                saved.append(self.save_animation(animation))
        return saved

    def _outlines_of(self, mesh):
        """The outlines (Outline) that list a mesh name."""
        found = []
        for file in self.names("*.sil"):
            try:
                outline = self.outline(file)
            except EditError:
                continue
            if mesh in outline.meshes:
                found.append(outline)
        return found

    def _require_material(self, material):
        if material not in self.material_names():
            raise EditError(f"{self.name} has no material {material!r} (materials: "
                            f"{', '.join(self.material_names()) or 'none'})")

    def add_mesh(self, mesh, name=None, material=None):
        """Adds a mesh in a new .prm numbered after the others, and its name at the end of MESH_NAME. mesh: a Mesh
        (one of this archive or of another one, changed or not: it is copied) or the bytes of a .prm; name and
        material replace its own. The name must be new, the material one of material_names() (duplicate_material
        makes one). The mesh keeps its parent node, bones, render program and draw priority; it is not outlined.
        Returns the new Mesh."""
        res = self._structure()
        if isinstance(mesh, (bytes, bytearray)):
            mesh = decode_mesh(bytes(mesh), "", self.name_of)
        if not isinstance(mesh, Mesh):
            raise EditError(f"add_mesh takes a Mesh or the bytes of a .prm, not {type(mesh).__name__}")
        new = copy.deepcopy(mesh)
        new.name = check_name(name if name is not None else new.name)
        if material is not None:
            new.material = check_name(material)
        if new.name in self._mesh_names() or res.index("MESH_NAME", new.name) is not None:
            raise EditError(f"{self.name} already has a mesh {new.name!r}")
        self._require_material(new.material)
        new.file = self._new_file(".prm")
        self._add_encoded(new.file, lambda: encode_mesh(new))
        res.add_entry("MESH_NAME", new.name)
        self._sync_res()
        return self.mesh(new.file)

    def duplicate_mesh(self, key, name, material=None):
        """Adds a copy of a mesh (by file, name or index) under a new name, with its material or another one (see
        add_mesh). Returns the new Mesh."""
        return self.add_mesh(self.mesh(key), name, material)

    def rename_mesh(self, key, name):
        """Renames a mesh: its .prm, its MESH_NAME entry, the outlines that list it and, when no bone has its old
        name, the animation nodes that drive it. Returns the Mesh."""
        res = self._structure()
        mesh = self.mesh(key)
        old = mesh.name
        name = check_name(name)
        if name == old:
            return mesh
        if name in self._mesh_names() or res.index("MESH_NAME", name) is not None:
            raise EditError(f"{self.name} already has a mesh {name!r}")
        outlines = self._outlines_of(old)
        for outline in outlines:
            outline.meshes = [name if each == old else each for each in outline.meshes]
            formats.encode_outline(outline, self.file_version)
        mesh.name = name
        try:
            self.save_mesh(mesh)
        except Exception:
            mesh.name = old
            raise
        for outline in outlines:
            self.save_outline(outline)
        if res.index("MESH_NAME", old) is not None:
            res.rename_entry("MESH_NAME", old, name)
        else:
            res.add_entry("MESH_NAME", name)
        if res.index("BONE", old) is None:
            self._retarget(old, name)
        self._sync_res()
        return self.mesh(mesh.file)

    def remove_mesh(self, key):
        """Removes a mesh: its .prm (the next ones are numbered again), its MESH_NAME entry, and its name from the
        outlines (an outline left without a mesh is removed with its SHADING entry). Its material stays
        (remove_material removes it when no mesh uses it). Returns {file, name}."""
        res = self._structure()
        mesh = self.mesh(key)
        outlines = self._outlines_of(mesh.name)
        for outline in outlines:
            outline.meshes = [each for each in outline.meshes if each != mesh.name]
            if outline.meshes:
                formats.encode_outline(outline, self.file_version)
        self.remove(mesh.file)
        self._renumber(".prm")
        if res.index("MESH_NAME", mesh.name) is not None:
            res.remove_entry("MESH_NAME", mesh.name)
        removed_outline = False
        for outline in outlines:
            if outline.meshes:
                self.save_outline(outline)
            else:
                self.remove(outline.file)
                removed_outline = True
                if res.index("SHADING", outline.name) is not None:
                    res.remove_entry("SHADING", outline.name)
        if removed_outline:
            self._renumber(".sil")
        self._sync_res()
        return {"file": mesh.file, "name": mesh.name}

    def add_texture(self, name, image, material=None, slot=None, mode="TEXTURE_2D", sampler=None, pixel_format=None,
                    compression=None):
        """Adds a texture: a new .xi numbered after the others (written by imgc.write like save_texture: in
        pixel_format, else in the best pixel format with archive.best_pixel_format, else RGBA8) and a TEXTURE_DATA
        entry with its sampler ({wrap_s, wrap_t, mag_filter, min_filter, mip_filter}, names or values; by default
        repeat, linear, no mipmap). image: PNG bytes, a path to a picture, an (height, width, 4) uint8 array (top
        row first) or a Texture. material: bind it to that material too (bind_texture, with slot and mode).
        Returns the new Texture."""
        res = self._structure()
        name = check_name(name)
        if res.index("TEXTURE_DATA", name) is not None:
            raise EditError(f"{self.name} already has a texture {name!r}")
        self._check_rank(".xi", "TEXTURE_DATA")
        if material is not None:
            self._require_material(material)
        texture = formats.Texture(self._new_file(".xi"), _rgba(image), "RGBA8", name)
        best = pixel_format is None and self.best_pixel_format
        method = compression or self.compression
        file = self._add_encoded(texture.file, lambda: formats.encode_texture(texture, pixel_format, best, method),
                                 method)
        self.written[file]["pixel_format"] = texture.pixel_format
        res.add_entry("TEXTURE_DATA", name, sampler=sampler)
        if material is not None:
            self.bind_texture(material, name, slot, mode)
        self._sync_res()
        return self.texture(file)

    def _texture_entry(self, key):
        """(rank, ResEntry) of a texture by file, name or index."""
        texture = self.texture(key)
        rank = self.names("*.xi").index(texture.file)
        entries = self.res.entries("TEXTURE_DATA")
        if rank >= len(entries):
            raise EditError(f"RES.bin does not number {texture.file} (TEXTURE_DATA has {len(entries)} entries)")
        return rank, entries[rank]

    def bind_texture(self, material, texture, slot=None, mode="TEXTURE_2D"):
        """Puts a texture (file, name or index) in a texture unit of a material (MATERIAL_DATA, made when the
        material has none): slot 0..3, the first empty one by default; mode TEXTURE_2D, CUBE_MAP, SHADOW_2D,
        SHADOW_CUBE or PROJECTION (every mode but TEXTURE_2D only works on unit 0). Returns the units of the
        material."""
        res = self._structure()
        self._require_material(material)
        _, entry = self._texture_entry(texture)
        if res.index("MATERIAL_DATA", material) is None:
            res.add_entry("MATERIAL_DATA", material)
        units = res.texture_units(material)
        if slot is None:
            slot = next((unit["slot"] for unit in units if unit["texture"] is None), None)
            if slot is None:
                raise EditError(f"the 4 texture units of {material} are used: give the slot to replace")
        res.set_texture_unit(material, slot, entry.name, mode)
        self._sync_res()
        return self.res.texture_units(material)

    def unbind_texture(self, material, slot):
        """Empties a texture unit of a material; the next units move down. Returns the units of the material."""
        res = self._structure()
        res.set_texture_unit(material, slot, None)
        res.compact_units(material)
        self._sync_res()
        return self.res.texture_units(material)

    def set_sampler(self, texture, **values):
        """Changes the sampler of a texture (file, name or index) in RES.bin: wrap_s, wrap_t (EXTEND, CLIP, REPEAT,
        MIRROR), mag_filter, min_filter (NEAREST, LINEAR), mip_filter (DISABLED, ENABLED), or their values. Returns
        the sampler."""
        res = self._structure()
        rank, _ = self._texture_entry(texture)
        sampler = res.set_sampler(rank, **values)
        self._sync_res()
        return sampler

    def rename_texture(self, key, name):
        """Renames a texture (file, name or index): its TEXTURE_DATA entry and the texture units that use it.
        Returns the Texture."""
        res = self._structure()
        name = check_name(name)
        rank, entry = self._texture_entry(key)
        if name == entry.name:
            return self.texture(rank)
        if res.index("TEXTURE_DATA", name) is not None:
            raise EditError(f"{self.name} already has a texture {name!r}")
        old = entry.hash
        res.rename_entry("TEXTURE_DATA", rank, name)
        if res.index("TEXTURE_DATA", old) is None:
            res.replace_texture(old, name)
        self._sync_res()
        return self.texture(rank)

    def remove_texture(self, key):
        """Removes a texture (file, name or index): its .xi (the next ones are numbered again), its TEXTURE_DATA
        entry and the texture units that use it (the next units of those materials move down). Returns {file,
        name, materials}."""
        res = self._structure()
        self._check_rank(".xi", "TEXTURE_DATA")
        rank, entry = self._texture_entry(key)
        file = self.names("*.xi")[rank]
        res.remove_entry("TEXTURE_DATA", rank)
        materials = res.replace_texture(entry.hash, None) if res.index("TEXTURE_DATA", entry.hash) is None else []
        self.remove(file)
        self._renumber(".xi")
        self._sync_res()
        return {"file": file, "name": entry.name, "materials": materials}

    def _material_kinds(self):
        """(kind numbering the .atr, kind numbering the .mtr), as material() reads them."""
        res = self.res
        atr = "MATERIAL_2" if res.names("MATERIAL_2") else "MATERIAL_DATA"
        mtr = "MATERIAL_1" if res.names("MATERIAL_1") else atr
        return atr, mtr

    def _check_material_ranks(self):
        atr, mtr = self._material_kinds()
        if self.names("*.atr"):
            self._check_rank(".atr", atr)
        if self.names("*.mtr"):
            self._check_rank(".mtr", mtr)

    def _texprojs_of(self, material):
        return [self.texproj(file) for file in self.names("*.txp") if self.texproj(file).material == material]

    def duplicate_material(self, key, name):
        """Adds a copy of a material (by name or index) under a new name: a copy of its .atr and .mtr numbered
        after the others, an entry in each of MATERIAL_1, MATERIAL_2 and MATERIAL_DATA that has the material (same
        texture units), and a copy of its texture projections (.txp, TEXPROJ). assign_material gives it to a mesh.
        Returns the new Material."""
        res = self._structure()
        source = self.material(key)
        name = check_name(name)
        if name in self.material_names():
            raise EditError(f"{self.name} already has a material {name!r}")
        self._check_material_ranks()
        texprojs = self._texprojs_of(source.name)
        if texprojs:
            self._check_rank(".txp", "TEXPROJ")
        if source.atr_file:
            self._add_encoded(self._new_file(".atr"), lambda: self._files[source.atr_file])
        if source.mtr_file:
            self._add_encoded(self._new_file(".mtr"), lambda: self._files[source.mtr_file])
        for kind in ("MATERIAL_1", "MATERIAL_2", "MATERIAL_DATA"):
            if res.index(kind, source.name) is not None:
                res.duplicate_entry(kind, source.name, name)
        taken = set(res.names("TEXPROJ"))
        for index, texproj in enumerate(texprojs):
            new_name = name + texproj.name[len(source.name):] if texproj.name.startswith(source.name) \
                else f"{name}_texproj{index}"
            while new_name in taken:
                new_name += "_"
            taken.add(new_name)
            duplicate = formats.TexProj(self._new_file(".txp"), new_name, name, texproj.uv_index)
            self._add_encoded(duplicate.file, lambda: formats.encode_texproj(duplicate))
            res.add_entry("TEXPROJ", new_name)
        self._sync_res()
        return self.material(name)

    def assign_material(self, mesh, material):
        """Gives a mesh (file, name or index) a material of the archive (material_names()): its .prm is written
        again. Returns the Mesh."""
        found = self.mesh(mesh)
        self._require_material(material)
        found.material = material
        self.save_mesh(found)
        return self.mesh(found.file)

    def rename_material(self, key, name):
        """Renames a material (by name or index) in MATERIAL_1, MATERIAL_2 and MATERIAL_DATA, in the meshes and
        texture projections that use it and in the animation nodes that drive it. Returns the Material."""
        res = self._structure()
        source = self.material(key)
        old = source.name
        name = check_name(name)
        if name == old:
            return source
        if name in self.material_names():
            raise EditError(f"{self.name} already has a material {name!r}")
        meshes = [mesh for mesh in self.meshes() if mesh.material == old]
        texprojs = self._texprojs_of(old)
        for kind in ("MATERIAL_1", "MATERIAL_2", "MATERIAL_DATA"):
            if res.index(kind, old) is not None:
                res.rename_entry(kind, old, name, every=True)
        for mesh in meshes:
            mesh.material = name
            self.save_mesh(mesh)
        for texproj in texprojs:
            texproj.material = name
            self.save_texproj(texproj)
        if res.index("BONE", old) is None:
            self._retarget(old, name)
        self._sync_res()
        return self.material(name)

    def remove_material(self, key):
        """Removes a material (by name or index) no mesh uses: its .atr and .mtr (the next ones are numbered
        again), its entries in MATERIAL_1, MATERIAL_2 and MATERIAL_DATA and its texture projections. Returns
        {material, files}."""
        res = self._structure()
        source = self.material(key)
        users = [mesh.file for mesh in self.meshes() if mesh.material == source.name]
        if users:
            raise EditError(f"{source.name} is the material of {', '.join(users)}: give them another one first "
                            "(assign_material)")
        self._check_material_ranks()
        atr_kind, mtr_kind = self._material_kinds()
        files = []
        for kind, extension in ((atr_kind, ".atr"), (mtr_kind, ".mtr")):
            ranked = self.names("*" + extension)
            files += [ranked[index] for index, entry_name in enumerate(res.names(kind))
                      if entry_name == source.name and index < len(ranked) and ranked[index] not in files]
        texprojs = self._texprojs_of(source.name)
        for kind in ("MATERIAL_1", "MATERIAL_2", "MATERIAL_DATA"):
            if res.index(kind, source.name) is not None:
                res.remove_entry(kind, source.name, every=True)
        for texproj in texprojs:
            files.append(texproj.file)
            if res.index("TEXPROJ", texproj.name) is not None:
                res.remove_entry("TEXPROJ", texproj.name)
        for file in files:
            self.remove(file)
        for extension in (".atr", ".mtr", ".txp"):
            self._renumber(extension)
        self._sync_res()
        return {"material": source.name, "files": files}

    # Reading any file

    def decode(self, file):
        """The decoded object of any file (by its format), or None for a format kept as bytes."""
        kind = file_format(file)
        self.raw(file)
        if kind == "mesh":
            return self.mesh(file)
        if kind == "texture":
            return self.texture(file)
        if kind in ("render state", "lighting"):
            for name in self.material_names():
                material = self.material(name)
                if file in (material.atr_file, material.mtr_file):
                    return material
            return None
        if kind == "res":
            return self.res
        if kind == "bone":
            return self._cached(file, lambda data: formats.decode_bone(data, file, self.name_of))
        decoders = {"combiner": self.combiner, "lut": self.lut, "shader binary": self.shader, "outline": self.outline,
                    "texture projection": self.texproj, "property": self.prop, "animation": self.animation,
                    "split": self.split, "camera": self.camera}
        if kind in decoders:
            return decoders[kind](file)
        if kind == "camera order":
            return {"cameras": self.camera_order()}
        return None


def _rgba(image):
    """An (height, width, 4) uint8 array of a picture: PNG bytes, a path, an array (RGB or RGBA) or a Texture."""
    if isinstance(image, formats.Texture):
        return np.ascontiguousarray(image.rgba, np.uint8)
    if isinstance(image, np.ndarray):
        if image.ndim != 3 or image.shape[2] not in (3, 4):
            raise EditError(f"a picture array is (height, width, 4), not {image.shape}")
        if image.shape[2] == 3:
            image = np.concatenate([image, np.full(image.shape[:2] + (1,), 255, image.dtype)], axis=2)
        return np.ascontiguousarray(image, np.uint8)
    texture = formats.Texture("", None, "RGBA8")
    try:
        texture.set_png(bytes(image) if isinstance(image, (bytes, bytearray)) else str(image))
    except Exception as error:
        raise EditError(f"the picture cannot be read: {error}")
    return texture.rgba
