# XMPR: meshes (.prm)

One `.prm` file is one mesh: its vertices, its triangles, its skinning, the name of its material and the render program that draws it.

## In game

A model is a set of meshes, each drawn with one material and one render program. A **skinned** mesh is deformed by the bones of its node table (up to 4 weights per vertex). A **rigid** mesh follows one node of the skeleton as a whole (`parent_node`). The engine sorts the meshes into 64 draw buckets (`draw_priority`) and draws them in ascending order.

## Structure

* Header `XMPR`: offsets of the geometry block, the properties, the node table, the mesh name and the material name.
* `XPRM` geometry: an `XPVB` vertex buffer (an attribute table, a fixed attribute buffer, the compressed vertex data) and an `XPVI` index buffer (compressed 16-bit indices, written as triangle strips; triangle lists are read too).
* Properties: hashes of the mesh name, the material name, the render program and the parent node, the texture space, `draw_priority`, `mesh_type` and the base transparency, the number of bones.
* Node table: the hashes of the bones the mesh uses, in the order the vertices first use them.
* Names: the mesh name and the material name, shift-jis, zero-terminated.

Vertex attributes, all float32: position (3), tint (4), normal (3), UV 0 (2), UV 1 (2), UV 2 (2), weights (4), bone indices (4), color (4). A tint that is the same on every vertex is stored once for the whole mesh (a fixed attribute). UV 2 (the seventh slot of the attribute table, `atr_tx2`) is drawn by the viewer but not read by the editing library.

## In the editing library

`archive.mesh(key)` (by file `"000.prm"`, mesh name or index) gives a `Mesh`; change it, then `archive.save_mesh(mesh)`. `archive.meshes()` gives them all. `mesh_summary` and `archive_read_file(format="json")` read one without a script.

| Field | Type | Meaning, units, bounds |
|---|---|---|
| `positions` | (N, 3) float32 | Vertex positions, in the coordinates of the file (the model's space, Y up like the scene) |
| `normals` | (N, 3) float32 | Vertex normals (unit length) |
| `uv0`, `uv1` | (N, 2) float32 | Texture coordinates, v going up (0 at the bottom of the texture); the file stores `1 - v`. A mesh with one UV set has `uv1` equal to `uv0` |
| `tints` | (N, 4) float32 | RGBA 0..1, the vertex color the shader multiplies (the `atr_clr` attribute) |
| `colors` | (N, 4) float32 | Not a color: the outline flags (`atr_pr2`, the "Col" layer in Blender): x scales the outline width at the vertex, y switches it to the second outline color. Only (0,0,0,0), (1,0,0,0) and (1,1,0,0) occur; meshes without them read (0,0,0,1) |
| `weights` | (N, 4) float32 or None | Skinning weights; a slot of weight 0 is ignored. None for a rigid mesh |
| `bone_indices` | (N, 4) int or None | Indices into `bone_names` / `bone_hashes` |
| `bone_names`, `bone_hashes` | lists | The bones of the mesh (its node table); a name the archive does not know shows as `"0x1234ABCD"` |
| `triangles` | (M, 3) int | Vertex indices, counter-clockwise |
| `name`, `material` | str | Names of the mesh and of its material (required) |
| `render_program` | int | Hash of the render program's name (`edit.name_hash("#FIX_MDS")`) |
| `parent_node` / `parent_node_name` | int / str | The node a rigid mesh follows, or the node that hides a skinned mesh; 0 / None for none |
| `draw_priority` | int | Low byte: draw bucket 0..63, drawn in ascending order. Bits 8-9: billboard mode (1: the mesh turns to face the camera) |
| `mesh_type` | int | Layer bitmask (1 = the main layer) |
| `base_transparency` | 0..255 | Base alpha = (255 - value) / 255; 255 keeps the mesh hidden until an animation shows it |
| `texspace` | ((x, y, z), (x, y, z)) | Center and half size of the bounding box; recomputed at save when the box changed, unless `auto_texspace = False` |

Helpers: `vertex_count`, `triangle_count`, `skinned`, `bounds()`, `delete_triangles(indices or mask)`, `used_bones()`, `summary()`, `to_json(max_items)`.

**What saving does** (as the addon's export): vertices are numbered in the order the triangles use them and identical vertices are merged; vertices no triangle uses disappear; a triangle whose three corners are the same vertex disappears; the triangles are written as strips. Positions are not rounded. Only the bones with a weight above 0 stay in the node table. A mesh saved without changes gives the same mesh back, not the same bytes.

## Constraints

* **24 bones at most per mesh** (`edit.MAX_MESH_BONES`): the skinning palette of the games holds 24 bones. More is written, but the mesh deforms wrongly in game (validate warns). Split the mesh or merge weights.
* **Skinned and rigid render programs.** A skinned mesh needs a skinned render program (e.g. `#FIX_MDS`, `#FIX_TON_12`), a rigid one a rigid program (e.g. `#FIX_MDL`, `#FIX_IMG`). Validate warns on a mismatch and on a program that neither the archive's render library nor the engine knows (studio_render then draws the mesh with the engine's default program). The render defaults of an engine are the files of its `render_defaults/` folder, see `docs_read("rendering")`; `mesh_summary` shows the program of a mesh. A mesh drawn with a vertex program of the other kind (a skinned mesh under `#FIX_MDL` / `#FIX_SPR`, a rigid mesh under `#FIX_MDS`) is not visible in the game, and studio_render does not draw it either (`not_drawn` in `project_info`, `asset_get` and `render_material_inspect`).
* At most 65535 vertices after merging (16-bit indices); every array has one row per vertex; at least one triangle.
* **Outlined meshes store every triangle twice**, the second copy reversed: the outline hull drawn by the `.sil` (see `formats/xcsl`). Keep both copies when you delete or add triangles.
* **The third UV set is not kept.** The editing library reads and writes UV 0 and UV 1 only: saving a mesh that has a UV 2 (meshes drawn with `#FIX_IMG_T2M1` or a threshold combiner, whose texture unit 2 reads it) drops it, and texture unit 2 is then read at one point. Leave such meshes unchanged.
* `name` and `material` should stay ASCII: the writer counts their length in characters, not bytes (validate warns).
* The material must exist in the archive (`archive.material_names()`); a new material is a structural change.
* Renaming a mesh changes its hash: animations, outlines and RES.bin still use the old one. Not supported yet.
* Moving the vertices of a skinned mesh moves them in the bind pose: the bones (`.mbn`, read only) keep their inverse bind.

## Examples

Inflate a mesh along its normals and lift it:

```python
mesh = archive.mesh(0)
mesh.positions += mesh.normals * 0.05
mesh.positions[:, 1] += 0.5
archive.save_mesh(mesh)
print(mesh.summary()["bounds"], mesh.vertex_count, "vertices")
```

Bind each vertex of a skinned mesh to its strongest bone only, then draw the mesh in a later bucket:

```python
mesh = archive.mesh(0)
if mesh.skinned:
    rows = np.arange(mesh.vertex_count)
    strongest = mesh.bone_indices[rows, mesh.weights.argmax(axis=1)]
    mesh.bone_indices[:] = strongest[:, None]
    mesh.weights[:] = 0
    mesh.weights[:, 0] = 1
mesh.draw_priority = (mesh.draw_priority & ~0xFF) | 30
archive.save_mesh(mesh)
print(mesh.summary()["bones_used"], "bones used, bucket", mesh.draw_priority & 0xFF)
```
