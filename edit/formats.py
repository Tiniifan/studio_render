"""The files of an archive other than the meshes, decoded into small objects and encoded by the writers of studio_eleven
the addon uses at export: textures, materials, the render library, outlines, texture projections, properties,
animations and their splits, cameras. The skeleton is read only (its writer needs Blender's bones)."""
import io
import struct

import numpy as np

from core import eleven
from edit.common import EditError, export_compressions, hash_name, name_hash, patch_u32

# Texture

class Texture:
    """A texture (.xi). rgba: (height, width, 4) uint8, top row first (as a PNG). pixel_format: the name of its pixel
    format ("RGBA8", "RGB565", "ETC1A4", "L8"...), the one the file has; save_texture writes with it unless told
    another one or "best". name and sampler come from RES.bin (the sampler: wrap_s, wrap_t, mag_filter, min_filter,
    mip_filter); archive.set_sampler and archive.rename_texture change them there, not this object."""

    def __init__(self, file, rgba, pixel_format, name=None, sampler=None):
        self.file = file
        self.rgba = rgba
        self.pixel_format = pixel_format
        self.name = name
        self.sampler = dict(sampler) if sampler else None

    def __repr__(self):
        return f"<Texture {self.file} {self.name!r} {self.width}x{self.height} {self.pixel_format}>"

    @property
    def width(self):
        return int(self.rgba.shape[1])

    @property
    def height(self):
        return int(self.rgba.shape[0])

    def to_png(self):
        """PNG bytes of the pixels."""
        from PIL import Image
        stream = io.BytesIO()
        Image.fromarray(np.ascontiguousarray(self.rgba, np.uint8), "RGBA").save(stream, "PNG")
        return stream.getvalue()

    def set_png(self, data):
        """Takes the pixels of a PNG (or any picture PIL reads), as bytes or a path."""
        from PIL import Image
        source = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
        with Image.open(source) as image:
            self.rgba = np.array(image.convert("RGBA"), dtype=np.uint8)

    def summary(self):
        return {"file": self.file, "name": self.name, "width": self.width, "height": self.height,
                "pixel_format": self.pixel_format, "sampler": self.sampler}

    to_json = summary


def pixel_format_names():
    """The pixel formats save_texture can write."""
    return ["RGBA8", "RBGR888", "RGBA5551", "RGB565", "RGBA4", "LA8", "LA4", "L8", "L4", "A8", "A4", "ETC1", "ETC1A4"]


def decode_texture(data, file="", name=None, sampler=None):
    imgc = eleven.imgc()
    decoded = imgc.open(data)
    if decoded is None:
        raise EditError(f"{file}: pixel format not supported by studio_eleven")
    pixels, width, height = decoded[0], decoded[1], decoded[2]
    array = np.asarray(pixels, dtype=np.float32).reshape(height, width, 4)
    # imgc.open gives the rows from the bottom
    rgba = np.clip(array * 255.0 + 0.5, 0, 255).astype(np.uint8)[::-1].copy()
    return Texture(file, rgba, imgc.read_format(data), name, sampler)


def encode_texture(texture, pixel_format=None, best_pixel_format=False, compression="BEST"):
    """Bytes of a .xi: imgc.write with pixel_format when given ("best" included), else with best_pixel_format the
    format find_best_pixel_format picks (the export's "best pixel format", counting on the compressions compression
    allows), else the texture's own. Call it inside common.compression(compression) for the blocks to use it."""
    rgba = np.ascontiguousarray(texture.rgba, np.uint8)
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise EditError(f"{texture.file}: rgba is {rgba.shape}, expected (height, width, 4)")
    height, width = rgba.shape[:2]
    if width < 8 or height < 8 or width > 1024 or height > 1024:
        raise EditError(f"{texture.file}: {width}x{height}, a texture is 8 to 1024 pixels on each side")
    name = pixel_format or ("best" if best_pixel_format else texture.pixel_format)
    if name == "best":
        best = eleven.module("formats.texture.best_pixel_format")
        name = best.find_best_pixel_format(rgba, width, height, export_compressions(compression))
    pixel_formats = eleven.module("formats.texture.pixel_formats")
    make = getattr(pixel_formats, str(name), None)
    if make is None or name not in pixel_format_names():
        raise EditError(f"{texture.file}: unknown pixel format {name} (one of {', '.join(pixel_format_names())}, "
                        f"or best)")
    texture.pixel_format = name
    return eleven.imgc().write(rgba, width, height, make())


# Materials

class Material:
    """A material: its render state (.atr), its lighting (.mtr) and its textures.

    atr: the state dict of studio_eleven's atr.py (None when the archive has no .atr for it): "version" (1 or 2) and
    the fields cull, depth_test, depth_write, depth_func, depth_bias_enable, depth_bias, alpha_test, alpha_func,
    alpha_ref, blend, blend_rgb_equation, blend_rgb_source, blend_rgb_destination, blend_alpha_equation,
    blend_alpha_source, blend_alpha_destination, color_mask_r/g/b/a, stencil_*. A field set to None is not written:
    the game keeps the value of the mesh drawn before. GL enums as ints: edit.atr_constants() has their names
    (ONE = 1, SRC_ALPHA = 0x302, LESS = 0x201...). resolved() is what the engine uses (defaults filled in).
    lighting: the mtr.Material of studio_eleven (None without a .mtr): colors ambient, diffuse, specular0,
    specular1, emission (tuples 0..1), the fragment lighting flags and up to seven LUTs (lighting.tables); its
    to_dict() / Material.from_dict() give and take it as a dict.
    textures: the texture units [{slot, name, mode}] from RES.bin (archive.bind_texture / unbind_texture change them
    there, not this object).
    """

    def __init__(self, name, atr_file=None, atr=None, mtr_file=None, lighting=None, textures=()):
        self.name = name
        self.atr_file = atr_file
        self.atr = atr
        self.mtr_file = mtr_file
        self.lighting = lighting
        self.textures = list(textures)

    def __repr__(self):
        return f"<Material {self.name!r} atr={self.atr_file} mtr={self.mtr_file}>"

    def resolved(self):
        """The render state the engine draws with (atr.resolve_state), or None."""
        return eleven.atr().resolve_state(self.atr) if self.atr is not None else None

    def summary(self):
        resolved = self.resolved()
        state = None
        if resolved is not None:
            names = atr_constants()
            def named(value):
                return names.get(value, value) if isinstance(value, int) and not isinstance(value, bool) else value
            state = {key: named(value) for key, value in resolved.items() if key in (
                "cull", "depth_test", "depth_write", "depth_func", "alpha_test", "alpha_func", "alpha_ref", "blend",
                "blend_rgb_source", "blend_rgb_destination", "blend_rgb_equation", "color_mask")}
        return {"name": self.name, "atr_file": self.atr_file, "mtr_file": self.mtr_file, "textures": self.textures,
                "render_state": state, "lit": self.lighting is not None}

    def to_json(self):
        data = self.summary()
        data["atr"] = dict(self.atr) if self.atr is not None else None
        data["lighting"] = self.lighting.to_dict() if self.lighting is not None else None
        return data


def atr_constants():
    """{value: name} of the GL enums of the render states: compare functions, blend equations and factors."""
    atr = eleven.atr()
    names = {}
    for table in (atr.BLEND_FACTORS, atr.BLEND_EQUATIONS, atr.COMPARE_FUNCTIONS):
        names.update({value: name for name, value in table.items()})
    return names


def encode_atr(state, file_version):
    version = state.get("version") or file_version
    return eleven.atr().write_atr(state, version)


def encode_mtr(lighting, file_version):
    return eleven.mtr().write_mtr(lighting, getattr(lighting, "file_version", None) or file_version)


# Render library: combiners, LUTs, vertex shader binaries

class Combiner:
    """A texture combiner of the archive's render library (NNN.cmb): stages, a list of cmb.CombinerStage (to_dict()
    / CombinerStage.from_dict() as dicts: rgb / alpha {source[3], operand[3], combine, scale, buffer_input},
    constant_color, buffer_color); version 1 or 2; name from RES.bin."""

    def __init__(self, file, version, stages, name=None):
        self.file = file
        self.version = version
        self.stages = list(stages)
        self.name = name

    def __repr__(self):
        return f"<Combiner {self.file} {self.name!r} {len(self.stages)} stages>"

    def summary(self):
        return {"file": self.file, "name": self.name, "version": self.version, "stages": len(self.stages)}

    def to_json(self):
        return dict(self.summary(), stages=[stage.to_dict() for stage in self.stages])


class LutFile:
    """A lighting LUT of the render library (NNN.lut): lut, a lut.Lut (values[256], deltas[256], flag)."""

    def __init__(self, file, lut, name=None):
        self.file = file
        self.lut = lut
        self.name = name

    def summary(self):
        return {"file": self.file, "name": self.name, "flag": self.lut.flag,
                "first": self.lut.values[0], "last": self.lut.values[-1]}

    def to_json(self):
        return dict(self.summary(), lut=self.lut.to_dict())


class ShaderBinary:
    """A vertex shader binary of the render library (SHDnnn.shdc): shader, the dict of shdc.open_shdc (version, code
    words, operand_descriptors, file_names, programs). glsl(i) gives StudioRender's GLSL of a program, readable as a
    disassembly. save_shader writes shdc.write_shdc, compressed like the addon's custom shaders."""

    def __init__(self, file, shader):
        self.file = file
        self.shader = shader

    def glsl(self, program_index=0):
        """StudioRender's GLSL vertex stage of a program (vertex_binary.make_vertex_glsl), from the shader as it is
        now (shdc.write_shdc); raises on an instruction StudioRender cannot write."""
        return eleven.vertex_binary().make_vertex_glsl(_shdc().write_shdc(self.shader), program_index)

    def summary(self):
        return {"file": self.file, "version": self.shader.get("version"), "code_words": len(self.shader["code"]),
                "programs": len(self.shader["programs"])}

    def to_json(self):
        data = self.summary()
        data["programs"] = [{key: program.get(key) for key in ("type", "main", "endmain", "outputs")}
                            for program in self.shader["programs"]]
        return data


def _shdc():
    return eleven.module("formats.material.shdc")


def decode_combiner(data, file="", name=None):
    version, stages = eleven.cmb().read_cmb(data)
    return Combiner(file, version, stages, name)


def encode_combiner(combiner):
    return eleven.cmb().write_cmb(combiner.stages, combiner.version)


def decode_lut(data, file="", name=None):
    return LutFile(file, eleven.module("formats.material.lut").read_lut(data), name)


def encode_lut(lut_file):
    return eleven.module("formats.material.lut").write_lut(lut_file.lut)


def decode_shader(data, file=""):
    return ShaderBinary(file, eleven.vertex_binary().get_shader(data))


def encode_shader(binary):
    return eleven.module("compression.compressor").compress(_shdc().write_shdc(binary.shader))


# Outlines, texture projections, properties

class Outline:
    """An outline (.sil): name, meshes (names of the meshes outlined), thickness, visibility, scale, depth_min,
    depth_max, open_width (bool), color (RGBA 0..255). Saved with xcsl.write like the addon: the other slots of the
    file take the engine constants and the render program hash is written 0, as an export does."""

    def __init__(self, file, name, meshes, thickness, visibility, scale, depth_min, depth_max, open_width, color,
                 render_program_hash=0):
        self.file = file
        self.name = name
        self.meshes = list(meshes)
        self.thickness = thickness
        self.visibility = visibility
        self.scale = scale
        self.depth_min = depth_min
        self.depth_max = depth_max
        self.open_width = open_width
        self.color = tuple(color)
        self.render_program_hash = render_program_hash

    def summary(self):
        return {key: getattr(self, key) for key in ("file", "name", "meshes", "thickness", "visibility", "scale",
                                                    "depth_min", "depth_max", "open_width", "color")}

    to_json = summary


def decode_outline(data, file="", names=None):
    names = names or (lambda value: None)
    read = eleven.xcsl().read(data)
    return Outline(file, names(read["name_hash"]) or hash_name(read["name_hash"]),
                   [names(value) or hash_name(value) for value in read["mesh_hashes"]], read["thickness"],
                   read["visibility"], read["scale"], read["depth_min"], read["depth_max"], read["open_width"],
                   read["color"], read["render_program_hash"])


def encode_outline(outline, file_version):
    unknown = [name for name in [outline.name] + outline.meshes if name.startswith("0x")]
    if unknown:
        raise EditError(f"{outline.file}: the archive does not know the names of {', '.join(unknown)}: the outline "
                        "cannot be written again (edit its bytes with set_raw)")
    return eleven.xcsl().write(outline.name, outline.meshes, outline.thickness, outline.visibility, outline.scale,
                               outline.depth_min, outline.depth_max, outline.open_width, outline.color, file_version)


class TexProj:
    """A texture projection (.txp): name, material (the material it projects on) and uv_index (the UV set)."""

    def __init__(self, file, name, material, uv_index):
        self.file = file
        self.name = name
        self.material = material
        self.uv_index = uv_index

    def summary(self):
        return {"file": self.file, "name": self.name, "material": self.material, "uv_index": self.uv_index}

    to_json = summary


def decode_texproj(data, file="", names=None):
    names = names or (lambda value: None)
    texproj_hash, material_hash, uv_index = eleven.txp().read_txp(io.BytesIO(data))[:3]
    return TexProj(file, names(texproj_hash) or hash_name(texproj_hash),
                   names(material_hash) or hash_name(material_hash), uv_index)


def encode_texproj(texproj):
    data = eleven.txp().write(texproj.name, texproj.material, texproj.uv_index)
    # txp.write hashes the names: a name known only by its hash keeps it
    return patch_u32(patch_u32(data, 0, name_hash(texproj.name)), 4, name_hash(texproj.material))


class Property:
    """A property of the archive (.cmn): name and value (an int for mesh_sort and scale_base_one, else a float)."""

    def __init__(self, file, name, value):
        self.file = file
        self.name = name
        self.value = value

    def summary(self):
        return {"file": self.file, "name": self.name, "value": self.value}

    to_json = summary


_INT_PROPERTIES = ("mesh_sort", "scale_base_one")


def decode_property(data, file="", names=None):
    names = names or (lambda value: None)
    value_hash = struct.unpack_from("<I", data, 4)[0]
    name = names(value_hash) or hash_name(value_hash)
    value = struct.unpack_from("<i" if name in _INT_PROPERTIES else "<f", data, 0)[0]
    return Property(file, name, value)


def encode_property(prop):
    data = eleven.module("formats.model.cmn").write(prop.name, prop.value)
    return patch_u32(data, 4, name_hash(prop.name))


# Skeleton (read only)

def decode_bone(data, file="", names=None):
    """A node of the skeleton (.mbn) as a dict: file, name, hash, parent (name), flag (bits 0-1: billboard), location,
    rotation (quaternion w, x, y, z), scale, head, tail."""
    names = names or (lambda value: None)
    bone = eleven.mbn().open(data)
    if bone is None:
        raise EditError(f"{file}: empty node")
    parent = bone["parent_crc32"]
    return {
        "file": file, "name": names(bone["crc32"]) or hash_name(bone["crc32"]), "hash": bone["crc32"],
        "parent": (names(parent) or hash_name(parent)) if parent else None, "flag": bone["flag"],
        "location": [float(v) for v in bone["location"]],
        "rotation": [float(v) for v in tuple(bone["quaternion_rotation"])],
        "scale": [float(v) for v in bone["scale"]],
        "head": [float(v) for v in bone["head"]], "tail": [float(v) for v in bone["tail"]],
    }


# Animations

V3_EXTENSIONS = (".mtn3", ".imm3", ".mtm3")
TRACK_FIELDS = {"BoneLocation": ("X", "Y", "Z"), "BoneRotation": ("X", "Y", "Z", "W"), "BoneScale": ("X", "Y", "Z")}


class Animation:
    """An animation (.mtn2 bones, .imm2 UVs, .mtm2 materials): manager is studio_eleven's AnimationManager.

    manager.Tracks: list of Track (Name, Nodes); a Node has Name (the hash of the bone, UV or material it drives, see
    archive.name(hash)), Interpolation (0 constant, 1 linear) and Frames, a list of Frame (Key = frame number,
    Value = BoneLocation(X, Y, Z), BoneRotation(X, Y, Z, W quaternion), BoneScale(X, Y, Z), UVMove, UVScale, UVRotate,
    Transparency, MaterialAttribute or BoneBool). manager.FrameCount, manager.AnimationName, manager.Version ("V1" /
    "V2"). V3 files (.mtn3...) are read only: studio_eleven has no writer for them.
    """

    def __init__(self, file, manager):
        self.file = file
        self.manager = manager

    def __repr__(self):
        return f"<Animation {self.file} {self.name!r} {self.frame_count} frames>"

    @property
    def name(self):
        return self.manager.AnimationName

    @property
    def frame_count(self):
        return self.manager.FrameCount

    @frame_count.setter
    def frame_count(self, value):
        self.manager.FrameCount = int(value)

    @property
    def read_only(self):
        return self.file.lower().endswith(V3_EXTENSIONS)

    def nodes(self):
        """(track name, node) of every node of every track."""
        return [(track.Name, node) for track in self.manager.Tracks for node in track.Nodes]

    def shift(self, offset, clamp=True):
        """Moves every key by offset frames (keys before 0 are dropped when clamp)."""
        for _, node in self.nodes():
            moved = []
            for frame in node.Frames:
                frame.Key = int(frame.Key) + int(offset)
                if frame.Key >= 0 or not clamp:
                    moved.append(frame)
            node.Frames = moved

    def summary(self):
        tracks = {}
        last = 0
        for track_name, node in self.nodes():
            tracks.setdefault(str(track_name), 0)
            tracks[str(track_name)] += 1
            if node.Frames:
                last = max(last, max(int(frame.Key) for frame in node.Frames))
        return {"file": self.file, "name": self.name, "format": self.manager.Format, "version": self.manager.Version,
                "frame_count": self.frame_count, "last_key": last, "tracks": tracks, "read_only": self.read_only}

    def to_json(self, names=None):
        names = names or (lambda value: None)
        data = self.summary()
        data["tracks"] = [{
            "name": str(track.Name),
            "nodes": [{"hash": hash_name(node.Name), "name": names(node.Name), "interpolation": node.Interpolation,
                       "keys": [[int(frame.Key), _value_json(frame.Value)] for frame in node.Frames]}
                      for node in track.Nodes],
        } for track in self.manager.Tracks]
        return data


def _value_json(value):
    if isinstance(value, (int, float)):
        return value
    fields = TRACK_FIELDS.get(type(value).__name__)
    if fields:
        return [getattr(value, field) for field in fields]
    return {key: item for key, item in vars(value).items() if not key.startswith("_")}


def decode_animation(data, file=""):
    import warnings
    manager_module = eleven.animation_manager()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        manager = manager_module.AnimationManager(reader=io.BytesIO(data))
    return Animation(file, manager)


def encode_animation(animation):
    if animation.read_only:
        raise EditError(f"{animation.file}: V3 animations are read only (studio_eleven has no writer for them)")
    return animation.manager.Save()


class Split:
    """A split of an animation (.mtninf / .imminf / .mtminf): name, animation (its name), start, end (frames), speed."""

    def __init__(self, file, name, animation, start, end, speed):
        self.file = file
        self.name = name
        self.animation = animation
        self.start = start
        self.end = end
        self.speed = speed

    def summary(self):
        return {key: getattr(self, key) for key in ("file", "name", "animation", "start", "end", "speed")}

    to_json = summary


def decode_split(data, file="", names=None):
    names = names or (lambda value: None)
    _, name, animation_hash, start, end, speed = eleven.minf().open_minf1(data)
    return Split(file, name, names(animation_hash) or hash_name(animation_hash), start, end, speed)


def encode_split(split):
    data = eleven.minf().write_minf1(split.animation, split.name, float(split.speed), int(split.start), int(split.end))
    # write_minf1 hashes the animation name at 0x44: a name known only by its hash keeps it
    return patch_u32(data, 0x44, name_hash(split.animation))


# Cameras

CAMERA_TRACKS = ("location", "aim", "focal_length", "roll")


class Camera:
    """A camera cut (.cmr2 / .cmr): values {track: {frame: value}} with tracks location [x, y, z], aim [x, y, z]
    (the point it looks at), focal_length (float) and roll (float); speed; version "V1" or "V2"; name (its hash as
    "0x1234ABCD" when the archive does not know it). frame_count is the last key (computed by the writer)."""

    def __init__(self, file, name, values, speed, version, frame_count):
        self.file = file
        self.name = name
        self.values = values
        self.speed = speed
        self.version = version
        self.frame_count = frame_count

    def __repr__(self):
        return f"<Camera {self.file} {self.name} {self.frame_count} frames>"

    @property
    def hash(self):
        return name_hash(self.name)

    def summary(self):
        return {"file": self.file, "name": self.name, "version": self.version, "speed": self.speed,
                "frame_count": self.frame_count, "keys": {track: len(keys) for track, keys in self.values.items()}}

    def to_json(self):
        return dict(self.summary(), values={track: {str(frame): value for frame, value in keys.items()}
                                            for track, keys in self.values.items()})


def decode_camera(data, file="", names=None):
    names = names or (lambda value: None)
    read = eleven.xcma().read(data)
    values = {track: dict(sorted((int(frame), value) for frame, value in keys.items()))
              for track, keys in read["values"].items()}
    return Camera(file, names(read["hash"]) or hash_name(read["hash"]), values, read["speed"], read["version"],
                  read["frame_count"])


def encode_camera(camera):
    unknown = [track for track in camera.values if track not in CAMERA_TRACKS]
    if unknown:
        raise EditError(f"{camera.file}: tracks {unknown} cannot be written (location, aim, focal_length, roll)")
    values = {}
    for track in CAMERA_TRACKS:
        keys = camera.values.get(track)
        if keys:
            values[track] = {int(frame): (float(value) if isinstance(value, (int, float)) else [float(v) for v in value])
                             for frame, value in sorted(keys.items(), key=lambda item: int(item[0]))}
    if camera.version == "V2" and len(values) != len(CAMERA_TRACKS):
        raise EditError(f"{camera.file}: a V2 camera has the 4 tracks {', '.join(CAMERA_TRACKS)}")
    return eleven.xcma().write(camera.name, float(camera.speed), values, camera.version)


def encode_camera_order(names):
    """CMR.bin for the cameras named (in that order), written by xcmt.write."""
    return eleven.xcmt().write([(name, None, None, None) for name in names])
