"""Meshes (.prm, XMPR): decoded into numpy arrays, encoded by studio_eleven's xmpr.write with the arguments the addon
builds at export (operators/io/fileio_xmpr.py, get_mesh_info_and_weights), without Blender."""
import io
import struct
import zlib

import numpy as np

from core import eleven
from edit.common import EditError, hash_name

# The skinning palette of the games holds 24 bones (MAX_MESH_BONES of the addon)
MAX_MESH_BONES = 24
# Indices are 16 bits
MAX_VERTICES = 65535

_ARRAYS = ("positions", "normals", "uv0", "uv1", "colors", "tints")
_WIDTHS = {"positions": 3, "normals": 3, "uv0": 2, "uv1": 2, "colors": 4, "tints": 4}


class Mesh:
    """One mesh (a .prm file of the archive). Change its attributes, then archive.save_mesh(mesh).

    Vertex arrays, one row per vertex (N rows), float32, in the coordinates of the file:
        positions (N, 3); normals (N, 3); uv0, uv1 (N, 2), v going up (0 at the bottom of the texture), a mesh with one
        UV set has uv1 = uv0; tints (N, 4) RGBA 0..1, the vertex color the shader multiplies (atr_clr); colors (N, 4)
        the silhouette flags of the outline (atr_pr2, "Col" in Blender): only (0,0,0,0), (1,0,0,0), (1,1,0,0) occur,
        not a color.
    Skinning: weights (N, 4) float32 and bone_indices (N, 4) int, indices into bone_names / bone_hashes (the bones of
        the mesh, the node table of the file). A slot of weight 0 is ignored. Rigid meshes have weights and
        bone_indices None and empty bone lists: they follow parent_node.
    triangles (M, 3) int: vertex indices, counter-clockwise. Every triangle of a mesh drawn with an outline is stored
        twice, the second copy reversed (the outline hull): keep both when editing.

    name, material: names of the mesh and of its material. render_program: hash of the render program (crc32 of its
    name, e.g. of a render default of the engine or of the archive's render library). parent_node: hash of the node a
    rigid mesh follows (or that hides a skinned one), 0 for none; parent_node_name is its name.
    draw_priority: low byte = draw bucket 0..63 (drawn in ascending order), bits 8-9 = billboard mode.
    mesh_type: layer bitmask (1 = the main layer). base_transparency: byte 0..255, base alpha = (255 - byte) / 255
    (255 = hidden until an animation shows it). texspace: ((x, y, z) center, (x, y, z) half size) of the bounding box
    of the vertices; recomputed at save when that box changed (set auto_texspace False to keep yours).

    Saving numbers the vertices in the order the triangles use them and merges identical ones (vertices no triangle
    uses are dropped), like the export of the addon; the triangles are written as strips. Positions are not rounded
    (the addon rounds them to 3 decimals).
    """

    def __init__(self):
        self.file = ""
        self.name = ""
        self.material = ""
        self.render_program = 0
        self.parent_node = 0
        self.parent_node_name = None
        self.draw_priority = 0
        self.mesh_type = 1
        self.base_transparency = 0
        self.texspace = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.auto_texspace = True
        self.positions = np.zeros((0, 3), np.float32)
        self.normals = np.zeros((0, 3), np.float32)
        self.uv0 = np.zeros((0, 2), np.float32)
        self.uv1 = np.zeros((0, 2), np.float32)
        self.colors = np.zeros((0, 4), np.float32)
        self.tints = np.zeros((0, 4), np.float32)
        self.weights = None
        self.bone_indices = None
        self.bone_hashes = []
        self.bone_names = []
        self.triangles = np.zeros((0, 3), np.int64)
        self._read_positions = None

    def __repr__(self):
        return f"<Mesh {self.file} {self.name!r} {self.vertex_count} vertices {self.triangle_count} triangles>"

    @property
    def vertex_count(self):
        return len(self.positions)

    @property
    def triangle_count(self):
        return len(self.triangles)

    @property
    def skinned(self):
        """Weighted to bones (a node table), not rigid."""
        return self.weights is not None and bool(self.bone_hashes)

    def bounds(self):
        """(min, max) corners of the positions the triangles use, as numpy arrays."""
        used = self.positions[np.unique(self.triangles)] if len(self.triangles) else self.positions
        if not len(used):
            return np.zeros(3), np.zeros(3)
        return used.min(axis=0), used.max(axis=0)

    def delete_triangles(self, which):
        """Removes triangles: which is a list of indices or a boolean mask over the triangles."""
        which = np.asarray(which)
        keep = np.ones(len(self.triangles), bool)
        keep[which] = False
        self.triangles = self.triangles[keep]

    def used_bones(self):
        """Indices (into bone_names) of the bones a weight > 0 uses."""
        if not self.skinned:
            return []
        used = self.bone_indices[self.weights != 0]
        return sorted(set(int(index) for index in used))

    def to_json(self, max_items=None):
        """The mesh as JSON: every field, arrays as lists (cut to max_items rows when given)."""
        def rows(array):
            if array is None:
                return None
            data = np.asarray(array)
            cut = data[:max_items] if max_items is not None else data
            return cut.tolist()
        data = self.summary()
        for key in _ARRAYS + ("weights", "bone_indices", "triangles"):
            data[key] = rows(getattr(self, key))
        if max_items is not None and (self.vertex_count > max_items or self.triangle_count > max_items):
            data["truncated"] = f"arrays cut to {max_items} rows"
        return data

    def summary(self):
        low, high = self.bounds()
        return {
            "file": self.file,
            "name": self.name,
            "material": self.material,
            "vertices": self.vertex_count,
            "triangles": self.triangle_count,
            "skinned": self.skinned,
            "bones": list(self.bone_names),
            "bones_used": len(self.used_bones()),
            "parent_node": self.parent_node_name,
            "render_program": f"0x{self.render_program:08X}",
            "draw_priority": self.draw_priority,
            "mesh_type": self.mesh_type,
            "base_transparency": self.base_transparency,
            "bounds": [low.round(4).tolist(), high.round(4).tolist()],
            "texspace": [list(self.texspace[0]), list(self.texspace[1])],
        }


def _array(values, width, count, default):
    if values:
        return np.array(values, dtype=np.float32).reshape(-1, width)[:, :width]
    return np.tile(np.array(default, dtype=np.float32), (count, 1))


def decode_mesh(data, file="", names=None):
    """A Mesh from the bytes of a .prm; names(hash) gives the name of a bone or node (RES), or None."""
    names = names or (lambda value: None)
    parsed = eleven.xmpr().open_xmpr(io.BytesIO(data))
    mesh = Mesh()
    mesh.file = file
    mesh.name = parsed["name"]
    mesh.material = parsed["material_name"]
    mesh.render_program = parsed["render_program_hash"]
    mesh.draw_priority = parsed["draw_priority"]
    mesh.mesh_type = parsed["mesh_type"]

    # The reader skips the texspace and the byte after mesh_type (base transparency): read from the XPRM block
    properties = struct.unpack_from("<I", data, 12)[0]
    location = struct.unpack_from("<3f", data, properties + 24)
    size = struct.unpack_from("<3f", data, properties + 36)
    mesh.texspace = (location, size)
    mesh.base_transparency = data[properties + 54] if properties + 54 < len(data) else 0

    vertices = parsed["vertices"]
    mesh.positions = np.array(vertices["positions"], dtype=np.float32).reshape(-1, 3)
    count = len(mesh.positions)
    mesh.normals = _array(vertices["normals"], 3, count, (0.0, 1.0, 0.0))
    mesh.uv0 = _array(vertices["uv_data0"], 2, count, (0.0, 0.0))
    mesh.uv1 = _array(vertices["uv_data1"], 2, count, (0.0, 0.0)) if vertices["uv_data1"] else mesh.uv0.copy()
    mesh.tints = _array(vertices["tint_data"], 4, count, (1.0, 1.0, 1.0, 1.0))
    # What the writer stores for a mesh without the layer (the addon's default color)
    mesh.colors = _array(vertices["color_data"], 4, count, (0.0, 0.0, 0.0, 1.0))

    table = parsed["node_table"]
    if table:
        mesh.bone_hashes = list(table)
        mesh.bone_names = [names(value) or hash_name(value) for value in table]
        mesh.weights = _array(vertices["weights"], 4, count, (0.0, 0.0, 0.0, 0.0))
        position = {value: index for index, value in enumerate(table)}
        mesh.bone_indices = np.array([[position[value] for value in row] for row in vertices["bone_indices"]],
                                     dtype=np.int64).reshape(-1, 4) if vertices["bone_indices"] \
            else np.zeros((count, 4), np.int64)

    triangles = parsed["triangles"]
    mesh.triangles = np.array(triangles, dtype=np.int64).reshape(-1, 3) if len(triangles) else np.zeros((0, 3), np.int64)
    mesh.parent_node = parsed["parent_node"] or 0
    mesh.parent_node_name = (names(mesh.parent_node) or hash_name(mesh.parent_node)) if mesh.parent_node else None
    mesh._read_positions = mesh.positions.copy()
    return mesh


def check_mesh(mesh):
    """The problems that keep a mesh from being written, as a list of texts (empty: it can be written)."""
    problems = []
    count = len(np.asarray(mesh.positions))
    for key in _ARRAYS:
        array = np.asarray(getattr(mesh, key))
        if array.ndim != 2 or array.shape != (count, _WIDTHS[key]):
            problems.append(f"{key} is {array.shape}, expected ({count}, {_WIDTHS[key]})")
        elif not np.all(np.isfinite(array)):
            problems.append(f"{key} has values that are not finite")
    triangles = np.asarray(mesh.triangles)
    if triangles.ndim != 2 or (len(triangles) and triangles.shape[1] != 3):
        problems.append(f"triangles is {triangles.shape}, expected (M, 3)")
    elif len(triangles) and (triangles.min() < 0 or triangles.max() >= count):
        problems.append(f"triangles use vertex indices outside 0..{count - 1}")
    if not len(triangles):
        problems.append("the mesh has no triangle")
    if (mesh.weights is None) != (mesh.bone_indices is None):
        problems.append("weights and bone_indices go together (both None for a rigid mesh)")
    elif mesh.weights is not None:
        weights, indices = np.asarray(mesh.weights), np.asarray(mesh.bone_indices)
        if weights.shape != (count, 4) or indices.shape != (count, 4):
            problems.append(f"weights / bone_indices are {weights.shape} / {indices.shape}, expected ({count}, 4)")
        elif len(mesh.bone_names) != len(mesh.bone_hashes):
            problems.append("bone_names and bone_hashes have different lengths")
        elif len(indices) and (indices.min() < 0 or indices.max() >= max(len(mesh.bone_hashes), 1)):
            problems.append(f"bone_indices outside 0..{len(mesh.bone_hashes) - 1}")
    if not isinstance(mesh.name, str) or not mesh.name or not isinstance(mesh.material, str) or not mesh.material:
        problems.append("name and material are required")
    return problems


def _texspace(mesh, positions):
    """The texspace of the file while the bounding box of the vertices is the one read, else that bounding box
    (Blender's automatic texture space, which the export writes; the file's is close to it, not equal)."""
    if not mesh.auto_texspace:
        return mesh.texspace
    low, high = positions.astype(np.float64).min(axis=0), positions.astype(np.float64).max(axis=0)
    read = mesh._read_positions
    if read is not None and len(read) and np.array_equal(read.min(axis=0), low) and \
            np.array_equal(read.max(axis=0), high):
        return mesh.texspace
    return (tuple(float(v) for v in (low + high) / 2), tuple(float(v) for v in (high - low) / 2))


def _crc(name):
    """The hash xmpr.write gives a name (it does not read "0x1234ABCD" names as hashes)."""
    return zlib.crc32(name.encode("shift-jis"))


def _patch(data, offset, value):
    data[offset:offset + 4] = struct.pack("<I", value)


def encode_mesh(mesh):
    """The bytes of a .prm for a Mesh, written by studio_eleven's xmpr.write (EditError when it cannot be written)."""
    problems = check_mesh(mesh)
    if problems:
        raise EditError(f"{mesh.file or mesh.name}: " + "; ".join(problems))
    positions = np.asarray(mesh.positions, np.float32)
    normals = np.asarray(mesh.normals, np.float32)
    uv0, uv1 = np.asarray(mesh.uv0, np.float32), np.asarray(mesh.uv1, np.float32)
    colors, tints = np.asarray(mesh.colors, np.float32), np.asarray(mesh.tints, np.float32)
    skinned = mesh.weights is not None and bool(mesh.bone_hashes)
    weights = np.asarray(mesh.weights, np.float32) if skinned else None
    bone_indices = np.asarray(mesh.bone_indices, np.int64) if skinned else None

    # Unique vertices numbered in the order the faces use them (get_mesh_info_and_weights)
    keys = {}
    vertices, normal_info, uv_info, color_info, tint_info, weight_info = [], [], [], [], [], {}
    indices = []
    for triangle in np.asarray(mesh.triangles, np.int64):
        face = []
        for old in triangle:
            old = int(old)
            influence = {}
            if skinned:
                for slot in range(4):
                    weight = float(weights[old, slot])
                    if weight != 0:
                        bone = int(bone_indices[old, slot])
                        influence[bone] = influence.get(bone, 0.0) + weight
            key = (positions[old].tobytes(), normals[old].tobytes(), uv0[old].tobytes(), uv1[old].tobytes(),
                   colors[old].tobytes(), tints[old].tobytes(), tuple(influence.items()))
            index = keys.get(key)
            if index is None:
                index = keys[key] = len(vertices)
                vertices.append(tuple(float(v) for v in positions[old]))
                normal_info.append(tuple(float(v) for v in normals[old]))
                uv_info.append((tuple(float(v) for v in uv0[old]), tuple(float(v) for v in uv1[old])))
                color_info.append(tuple(float(v) for v in colors[old]))
                tint_info.append(tuple(float(v) for v in tints[old]))
                weight_info[index] = influence
            face.append(index)
        indices.append(tuple(face))
    if len(vertices) > MAX_VERTICES:
        raise EditError(f"{mesh.file or mesh.name}: {len(vertices)} vertices, the indices are 16 bits "
                        f"({MAX_VERTICES} at most)")

    # The writer hashes names: a bone known only by its hash gets a stand-in name, its hash is put back afterwards
    bone_names = [str(name) for name in mesh.bone_names] if skinned else []
    hashes = [int(value) for value in mesh.bone_hashes] if skinned else []
    stand_ins = {}
    for index, name in enumerate(bone_names):
        if _crc(name) != hashes[index]:
            bone_names[index] = f"studio_render_bone_{index}"
            stand_ins[index] = hashes[index]
    order = []
    for influence in weight_info.values():
        for bone in influence:
            if bone not in order:
                order.append(bone)

    parent_name = None
    parent_patch = None
    if mesh.parent_node:
        parent_name = mesh.parent_node_name or hash_name(mesh.parent_node)
        if _crc(parent_name) != mesh.parent_node:
            parent_name, parent_patch = "studio_render_parent", int(mesh.parent_node)

    texspace = _texspace(mesh, positions)
    # mesh_type is written as an int: the base transparency byte is its bits 16..23
    mesh_type = (int(mesh.mesh_type) & 0xFFFF) | ((int(mesh.base_transparency) & 0xFF) << 16)
    data = bytearray(eleven.xmpr().write(
        mesh.name, [list(texspace[0]), list(texspace[1])], indices, vertices, uv_info, normal_info, color_info,
        weight_info, bone_names, mesh.material, int(mesh.render_program), parent_name, int(mesh.draw_priority),
        mesh_type, tint_info))

    properties = struct.unpack_from("<I", data, 12)[0]
    if parent_patch is not None:
        _patch(data, properties + 12, parent_patch)
    nodes = struct.unpack_from("<I", data, 40)[0]
    for position, bone in enumerate(order):
        if bone in stand_ins:
            _patch(data, nodes + 4 * position, stand_ins[bone])
    return bytes(data)
