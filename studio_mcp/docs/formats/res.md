# RES / XRES: the names of an archive (RES.bin)

RES.bin lists the names of everything in an archive (meshes, bones, materials, textures, animations, splits, properties, texture projections) in typed tables, and holds the archive's render library; read only in the editing library.

## In game

The other files reference each other by hash (crc32 of the name). RES.bin gives those names, in tables whose order numbers the files: the n-th `.xi` is the n-th entry of `TEXTURE_DATA`, the n-th `.atr` the n-th entry of `MATERIAL_2`, the n-th `.mtr` the n-th entry of `MATERIAL_1`. It also gives each material its textures (`MATERIAL_DATA`) and each texture its sampler (`TEXTURE_DATA`).

## Versions

* **V1** (`IE4`): magic `XRES`, a fixed header with one slot per table.
* **V2** (the other engines): magic `RES`, a list of typed tables (`MATERIAL_1` = type 220, `TEXTURE_DATA` = 240...).

The whole file is compressed (see `formats/compression`). `archive.res.version` says which one it is; `archive.file_version` comes from it.

## Tables

`archive.res.tables` is `{kind: {hash: entry}}`, in file order; `archive.res.names(kind)` gives the names of a table in order.

| Kind | Entry | Numbers / describes |
|---|---|---|
| `MESH_NAME` | name | The meshes (each `.prm` carries its own name) |
| `BONE` | name | The nodes of the skeleton (each `.mbn` carries its own hash) |
| `MATERIAL_1` | name | Numbers the `.mtr` files (lighting) |
| `MATERIAL_2` | name | Numbers the `.atr` files (render states) |
| `MATERIAL_DATA` | `{name, textures, texture_modes}` | The texture units of each material: texture hashes and their mode |
| `TEXTURE_DATA` | `{name, sampler}` | Numbers the `.xi` files; the sampler of each texture |
| `TEXPROJ` | name | The texture projections (`.txp`) |
| `PROPERTIES` | name | The properties (`.cmn`) |
| `ANIMATION_MTN2`, `ANIMATION_IMM2`, `ANIMATION_MTM2` | name | The animations of bones, UVs, materials (V2 files also have `ANIMATION_MTN3`) |
| `MTNINF`, `IMMINF`, `MTMINF` | name | The splits |
| `SHADING` | name | Listed; studio_render does not use it |

Names come from the string table of the file. A name the string table does not hold shows as `"0x1234ABCD"` (its hash). The string table also gives the hash of each part of a name split on `.` and `_`, so `archive.name_of(hash)` finds more names than the tables list.

**Texture units** (`MATERIAL_DATA`): a V1 entry has 4 units; a unit whose hash is 0 is empty and left out of `textures`. Modes: `DISABLED` 0, `TEXTURE_2D` 1, `CUBE_MAP` 2, `SHADOW_2D` 3, `SHADOW_CUBE` 4, `PROJECTION` 5. Every mode but `TEXTURE_2D` only works on the first unit. `archive.material(name).textures` shows them as `[{slot, name, mode}]`.

**Sampler** (`TEXTURE_DATA`): `wrap_s`, `wrap_t` (0 `EXTEND`, 1 `CLIP`, 2 `REPEAT`, 3 `MIRROR`, named as in Blender), `mag_filter`, `min_filter` (0 nearest, 1 linear), `mip_filter` (0 none, 1 mipmaps). Default: repeat on both axes, linear, no mipmap. `archive.texture(i).sampler` shows it.

## Render library

`archive.res.library` is `{kind: [entry]}` with the kinds `render_programs`, `vertex_programs`, `combiners`, `luts`, `shader_binaries`. A model may carry its own render programs instead of using the engine's render defaults: a render program names a vertex program and a combiner; their data is in the files `NNN.cmb` (combiners), `NNN.lut` (LUTs) and `SHDnnn.shdc` (vertex shader binaries), numbered in the order of the library (`000.cmb` is `library["combiners"][0]`). See `formats/cmb`, `formats/lut`, `formats/shdc`. A mesh selects a render program by the hash of its name.

## In the editing library

`archive.res` (a `Res`) is **read only**: `tables`, `library`, `names(kind)`, `all_names()`, `summary()`, `version`. studio_eleven writes RES.bin only from a whole Blender scene, so rewriting it (a structural change: a new or renamed mesh, material, texture, bone, animation) is not supported yet. Its bytes can be replaced with `archive.set_raw("RES.bin", data)` if you build them yourself; then every decoded object is dropped and decoded again.

## Constraints

* The numbering is by **rank**, not by name: `001.xi` is the second texture of `TEXTURE_DATA` whatever the names of the files. Removing `000.xi` makes every texture take the pixels of the next file.
* More `.xi` / `.atr` / `.mtr` files than the table has entries: the extra files are ignored (validate warns).
* A mesh whose material is not in the tables gets none of its textures, render state or lighting in studio_render (validate warns).
* The sampler and the texture units are read only today: changing them means rewriting RES.bin.

## Examples

Print the tables of an archive and the material each `.atr` / `.mtr` file belongs to:

```python
print(archive.res.summary())
for kind in ("MESH_NAME", "MATERIAL_2", "TEXTURE_DATA"):
    print(kind, archive.res.names(kind))
for name in archive.material_names():
    material = archive.material(name)
    print(name, material.atr_file, material.mtr_file, [unit["name"] for unit in material.textures])
```

Find the name of a hash seen in another file (a bone of a mesh, the target of an animation node):

```python
mesh = archive.mesh(0)
print(mesh.name, "material", mesh.material, "follows", archive.name_of(mesh.parent_node) if mesh.parent_node else None)
print(edit.hash_name(edit.name_hash(mesh.name)), "is the hash of", mesh.name)
```
