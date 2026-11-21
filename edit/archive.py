"""ArchiveEdit: an archive opened as a transaction over a copy of its files."""
import fnmatch
import os
import struct

import eleven
from edit import formats
from edit.common import EditError, compression, compression_method, hash_name
from edit.mesh import Mesh, decode_mesh, encode_mesh

# What each extension holds (archive.list_files, read_file); None: kept as bytes only
FORMATS = {
    ".prm": "mesh", ".xi": "texture", ".atr": "render state", ".mtr": "lighting", ".cmb": "combiner",
    ".lut": "lut", ".shdc": "shader binary", ".mbn": "bone", ".sil": "outline", ".txp": "texture projection",
    ".cmn": "property", ".mtn2": "animation", ".imm2": "animation", ".mtm2": "animation", ".mtn3": "animation",
    ".imm3": "animation", ".mtm3": "animation", ".mtninf": "split", ".imminf": "split", ".mtminf": "split",
    ".cmr2": "camera", ".cmr": "camera", ".xc": "archive", ".xv": "archive", ".xk": "archive",
}
# Formats save_* writes back; the others are read only (bones, V3 animations, mtninf2...) or bytes
WRITABLE = {"mesh", "texture", "render state", "lighting", "combiner", "lut", "shader binary", "outline",
            "texture projection", "property", "animation", "split", "camera"}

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


class Res:
    """RES.bin, read only: the tables of names and hashes of the archive (tables: {kind: {hash: name or entry}}, kind
    = "BONE", "MESH_NAME", "MATERIAL_1", "MATERIAL_2", "MATERIAL_DATA", "TEXTURE_DATA", "ANIMATION_MTN2", "TEXPROJ",
    "PROPERTIES"...) and the render library (library: {"render_programs", "vertex_programs", "combiners", "luts",
    "shader_binaries"}: lists of {name, ...}). Rewriting RES.bin (a structural change: new or renamed meshes,
    materials, textures, bones, animations) is not supported yet."""

    def __init__(self, data):
        res = eleven.res()
        self.data = data
        self.version = 1 if data is not None and _decompress(data)[:4] == b"XRES" else 2
        tables = res.open_res(data=data) if data is not None else {}
        self.tables = {kind.name: entries for kind, entries in tables.items()}
        try:
            self.library = res.open_render_library(data) if data is not None else res.new_render_library()
        except Exception:
            self.library = res.new_render_library()

    def names(self, kind):
        """The names of a table in its order ("MATERIAL_2" -> ["mat_a", ...])."""
        return [entry["name"] if isinstance(entry, dict) else entry for entry in self.tables.get(kind, {}).values()]

    def all_names(self):
        """{hash: name} of every name of every table and of the render library (the names it kept)."""
        found = {}
        for entries in self.tables.values():
            for value, entry in entries.items():
                name = entry["name"] if isinstance(entry, dict) else entry
                if isinstance(name, str) and not name.startswith("0x"):
                    found[value] = name
        for entries in self.library.values():
            for entry in entries:
                if entry.get("name") and not entry["name"].startswith("0x"):
                    found[eleven.res().get_name_hash(entry["name"])] = entry["name"]
        return found

    def summary(self):
        return {"version": self.version, "tables": {kind: len(entries) for kind, entries in self.tables.items()},
                "render_library": {kind: [entry.get("name") for entry in entries]
                                   for kind, entries in self.library.items() if entries}}


def _decompress(data):
    try:
        return eleven.module("compression.compressor").decompress(data) or b""
    except Exception:
        return b""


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
        return dict(sorted(self._files.items()))

    def names(self, pattern="*"):
        """The file names matching a glob pattern ("*.prm"), sorted."""
        return sorted(name for name in self._files if fnmatch.fnmatch(name.lower(), pattern.lower()))

    def raw(self, name):
        """The bytes of a file."""
        if name not in self._files:
            raise EditError(f"{self.name} has no file {name} (files: {', '.join(sorted(self._files))})")
        return self._files[name]

    def set_raw(self, name, data):
        """Replaces the bytes of a file (it must exist: add() for a new one)."""
        self.raw(name)
        self._put(name, data)

    def add(self, name, data):
        """Adds a file. The archive's RES.bin is not updated: a new mesh, texture, material... is a structural change,
        not supported yet (validate warns)."""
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
        if not self.changes():
            return self.data
        with compression(self.compression):
            return eleven.xpck().pack_archive_bytes(dict(self._files))

    # Names

    @property
    def res(self):
        """RES.bin decoded (Res), read only."""
        if self._res is None:
            self._res = Res(self._files.get("RES.bin"))
        return self._res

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
        Property, Animation, Split, Camera) into its file."""
        savers = {Mesh: self.save_mesh, formats.Texture: self.save_texture, formats.Material: self.save_material,
                  formats.Combiner: self.save_combiner, formats.LutFile: self.save_lut,
                  formats.ShaderBinary: self.save_shader, formats.Outline: self.save_outline,
                  formats.TexProj: self.save_texproj, formats.Property: self.save_prop,
                  formats.Animation: self.save_animation, formats.Split: self.save_split,
                  formats.Camera: self.save_camera}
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
        """{file: (hash, entry)} of the .xi files in the order of TEXTURE_DATA."""
        table = self.res.tables.get("TEXTURE_DATA", {})
        keys = list(table)
        return {file: (keys[index], table[keys[index]]) if index < len(keys) else (None, None)
                for index, file in enumerate(self.names("*.xi"))}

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
        its sampler stays (RES.bin)."""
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
