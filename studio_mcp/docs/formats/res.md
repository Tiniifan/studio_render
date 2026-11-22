# RES / XRES: the names of an archive (RES.bin)

RES.bin lists the names of everything in an archive (meshes, bones, materials, textures, animations, splits, properties, texture projections) in typed tables, and holds the archive's render library. The editing library reads it into an editable model and writes it back with studio_eleven's writers.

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

## Entries

Every entry starts with the hash of its name (crc32 of its Shift-JIS bytes) and the offset of the name in the string table, both 32-bit. Most tables have 8-byte entries (just that). The others:

* `TEXTURE_DATA`: 20 bytes in V2, 32 in V1: hash, name offset, the sampler (a filter byte: bit 0 magnification, bit 1 minification, bit 2 mipmaps; a wrap byte: 2 bits per axis), then zeros.
* `MATERIAL_DATA`: 224 bytes: hash, name offset, the material's hash twice more (the last one is 0 in some files), then 4 texture units of 52 bytes: the texture hash, its mode, and a block of constants the readers do not decode (written back as they are; a new unit gets the block the addon writes).

The string table holds the names (zero-terminated), sometimes more names than the tables use, and not always in their order.

## In the editing library

`archive.res` (a `Res`) is an **editable model** of RES.bin:

* reading: `tables` (`{kind: {hash: name or entry}}`, as studio_eleven's reader gives them), `names(kind)` (in order, duplicates included), `entries(kind)` (`ResEntry`: `name`, `hash`, `data` = the bytes of the entry), `index(kind, key)` / `entry(kind, key)` (a key is a name, a hash, or an index below the table's length), `texture_units(material)`, `sampler(texture)`, `library`, `all_names()`, `summary()`, `version`;
* changing: `add_entry(kind, name, index=None, data=None, sampler=None)`, `duplicate_entry(kind, key, name)`, `rename_entry(kind, key, name, every=False)`, `remove_entry(kind, key, every=False)`, `set_texture_unit(material, slot, texture, mode)`, `replace_texture(old, new)`, `compact_units(material)`, `set_sampler(texture, wrap_s=..., ...)`;
* `changed` says the model differs from the file; `encode(compression)` writes it.

These change the tables only. The files they number are changed with them by the structural methods of `ArchiveEdit` (see `docs_read("editing")`): `add_mesh`, `duplicate_mesh`, `rename_mesh`, `remove_mesh`, `add_texture`, `bind_texture`, `unbind_texture`, `set_sampler`, `rename_texture`, `remove_texture`, `duplicate_material`, `assign_material`, `rename_material`, `remove_material`. The typed operations `mesh_duplicate`, `mesh_rename`, `mesh_remove`, `texture_add`, `material_duplicate` and `material_assign` call them.

**How it is written.** When the model changed, RES.bin is written again before the archive is read, compared or packed, by the addon's own writers: `write_xres` (V1, magic `XRES`) or `write_res` (V2, with the archive's 8-byte magic), compressed with `archive.compression`. The tables keep their order, an unchanged entry keeps its bytes (the blocks the readers do not decode included), the string table is kept and a new name is added at its end. A new entry is made as the addon's `make_library` makes it.

**Round trip.** Written again without a change, every RES.bin of the test archives (V1 and V2) reads back the same: same tables, names, hashes, samplers, texture units, render library and entry bytes. What may differ, read by no reader: the header slots of empty V1 tables (the games' files use more than one convention), the order of the data blocks, the zero padding at the end, and the two empty end-of-list tables (type 9999) of V2 files, which `write_res` does not write (as an export of the addon).

**Not writable.** A RES.bin with a table studio_eleven's writer does not write (an unknown V2 type, a used V1 slot no reader decodes) keeps working read only: `res.unsupported` says why, and every change is refused. Its bytes can still be replaced with `archive.set_raw("RES.bin", data)`; then every decoded object is dropped and decoded again.

## Constraints

* The numbering is by **rank**, not by name: `001.xi` is the second texture of `TEXTURE_DATA` whatever the names of the files. Removing `000.xi` by hand makes every texture take the pixels of the next file: `remove_texture` removes the entry too and numbers the files again.
* More `.xi` / `.atr` / `.mtr` files than the table has entries: the extra files are ignored. Validation reports it, as an error when the edit caused it. The structural methods refuse to work on a table that does not number its files one for one.
* A mesh whose material is not in the tables gets none of its textures, render state or lighting (an error of validation when the edit caused it).
* Names are unique in a table, except that some archives list a material, or a texture projection, once per mesh using it; their duplicates are warnings.
* Texture units: every mode but `TEXTURE_2D` only works on unit 0, and studio_render reads the used units in order (an empty unit before a used one shifts the next textures): `unbind_texture` moves the next units down.
* Bones, animations, splits and properties have no structural method (their writers need data the archive does not keep); their tables can be changed with `add_entry` / `rename_entry` / `remove_entry` together with the files.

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

Duplicate a material, give it a new texture with a clamped sampler, and look at the tables again:

```python
material = archive.material(0)
archive.duplicate_material(material.name, "copy_mat")
picture = np.zeros((16, 16, 4), np.uint8)
picture[..., 1] = picture[..., 3] = 255
archive.add_texture("green", picture, material="copy_mat", slot=0, sampler={"wrap_s": "CLIP", "wrap_t": "CLIP"})
print(archive.res.names("MATERIAL_2"), archive.res.texture_units("copy_mat"), archive.res.sampler("green"))
print(edit.validate(archive)["errors"])
```
