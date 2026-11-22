# Editing archives

`archive_edit(asset_path, script)` (console: `archive edit ASSET --script-file edit.py`) runs a Python script on the
files of an archive asset of the project: a model (`.xc`), an animation or camera archive (`.xc`, `.xv`), or an archive
inside a package (`whs0001.pck/whs0001_ef1.xc`). In the script:

* `archive`: the archive opened as a transaction (`ArchiveEdit`, on a copy of its files);
* `np`: numpy; `edit`: the editing library (this reference).

Decode a file (`archive.mesh(0)`, `archive.texture("name")`, `archive.material("name")`, `archive.animation(0)`,
`archive.camera(0)`...), change the object, then **save it** (`archive.save_mesh(mesh)`, or `archive.save(obj)`): an
object that is not saved changes nothing. `print` what you want to read back, briefly. Every file can also be read and
replaced as bytes (`archive.raw(name)`, `archive.set_raw(name, data)`).

**Read the format first**: `docs_read("formats")` explains what each file of an archive holds and how the files reference each other (RES.bin, the numbering of the `.xi` / `.atr` / `.mtr` files, `CMR.bin`). Each format has its page, with its fields, units, bounds, constraints and examples: read `docs_read("formats/xmpr")` before editing meshes, `formats/imgc` before textures, `formats/atr` and `formats/mtr` before materials, `formats/animation` before animations and splits, `formats/xcma` before cameras, `formats/compression` for the export options (`docs_list` lists every page).

After the script, `validate` re-reads every changed file with studio_eleven's readers, reads the whole archive with
studio_render's reader and runs the addon's checks. With no error and `commit` true, the archive is packed again and
takes the place of the asset under the same name: the window redraws it, its bindings, custom objects, lock and role
stay, it is saved with the project. `asset_undo(path)` takes the last edit back, `asset_restore_original(path)` all of
them. `commit=false` is a dry run: the script and the validation run, nothing changes. `render=true` returns an image
of a frame after the change.

Each file is written by the writer the addon uses at export (`xmpr.write`, `imgc.write`, `atr.write_atr`...), fed the
way the addon feeds it from a Blender scene: the files are those an export would give, not byte copies. Files that are
not saved stay byte for byte.

**Export options** (the addon's): `compression`, the compression of every block written and of the archive packed
again (`BEST` keeps the smallest Level-5 method for each block, or `NONE`, `LZ10`, `HUFFMAN_4`, `HUFFMAN_8`, `RLE`),
and `best_pixel_format`, a saved texture takes the lightest pixel format that keeps the picture instead of its own
(an explicit `pixel_format` wins). Their defaults are the preferences of the same names (`preferences_get` /
`preferences_set`, `BEST` and true); `archive_edit(..., compression=, best_pixel_format=)` and `texture_set` override
them for one call, a script can change `archive.compression` / `archive.best_pixel_format` between saves or pass
`archive.save_texture(texture, best_pixel_format=False, compression="LZ10")`. Each entry of `changed` says the
compression (and the pixel format of a texture) a file was written with.

## What can be edited

| Files | Read | Written by | Notes |
|---|---|---|---|
| `.prm` meshes | `archive.mesh` → `Mesh` | `xmpr.write` | Vertices renumbered in face order and identical ones merged, zero-area triangles whose corners are the same vertex dropped, strips rebuilt; texspace recomputed when positions change; base transparency kept |
| `.xi` textures | `archive.texture` → `Texture` (RGBA, top row first) | `imgc.write` | Same pixel format, another one, or `"best"`; the size may change (multiple of 8, ≤ 1024); the sampler is in RES.bin (`archive.set_sampler`); ETC1 / ETC1A4 are lossy: writing a texture again moves some pixels a little |
| `.atr` / `.mtr` materials | `archive.material` → `Material` | `atr.write_atr`, `mtr.write_mtr` | Render state dict, lighting `mtr.Material`; texture units in RES.bin (`bind_texture`, `unbind_texture`) |
| `NNN.cmb`, `NNN.lut`, `SHDnnn.shdc` | `combiner`, `lut`, `shader` | `cmb.write_cmb`, `lut.write_lut`, `shdc.write_shdc` | The render library of the archive (not the engine's) |
| `.sil` outlines | `archive.outline` | `xcsl.write` | Other slots take the engine constants, as an export does; some files use combiner sources the reader does not know: bytes only |
| `.txp`, `.cmn` | `texproj`, `prop` | `txp.write`, `cmn.write` | |
| `.mtn2/.imm2/.mtm2` | `archive.animation` → `Animation` | `AnimationManager.Save` | V1 and V2; `.mtn3/.imm3/.mtm3` (V3) read only |
| `.mtninf/.imminf/.mtminf` | `archive.split` | `minf.write_minf1` | |
| `.cmr2` / `.cmr`, `CMR.bin` | `archive.camera`, `camera_order` | `xcma.write` (V1 / V2), `xcmt.write` | |
| `.mbn` bones | `archive.bones()` (dicts) | none | Read only: studio_eleven writes them from Blender's bones |
| `RES.bin` | `archive.res` → `Res` (tables of `ResEntry`) | `res.write_xres` (V1), `res.write_res` (V2) | Names, hashes, samplers, texture units; written again when the model changes (`save_res` forces it), unchanged entries byte for byte; the render library is kept as it is |
| anything | `raw` | `set_raw`, `add`, `remove`, `rename` | Bytes |

## Structural changes

A mesh, texture or material added, renamed or removed changes RES.bin, the numbering of the files (`000.xi` is the
first `TEXTURE_DATA` entry, `000.atr` the first `MATERIAL_2`, `000.mtr` the first `MATERIAL_1`) and the files that
name each other. These methods of `archive` keep all of them in step:

| Change | Method | What it does |
|---|---|---|
| New mesh | `add_mesh(mesh_or_prm_bytes, name, material)`, `duplicate_mesh(key, name, material)` | A new `.prm` numbered after the others, a `MESH_NAME` entry; same parent node, bones and render program |
| Renamed mesh | `rename_mesh(key, name)` | The `.prm`, `MESH_NAME`, the outlines listing it, the animation nodes driving it (when no bone has its old name) |
| Removed mesh | `remove_mesh(key)` | The `.prm` (the next ones numbered again), `MESH_NAME`, the outlines; its material stays |
| New texture | `add_texture(name, image, material, slot, mode, sampler, pixel_format)` | A new `.xi` (imgc.write) and `TEXTURE_DATA` entry; bound to a texture unit of `material` |
| Texture units, sampler | `bind_texture(material, texture, slot, mode)`, `unbind_texture(material, slot)`, `set_sampler(texture, wrap_s=...)` | `MATERIAL_DATA` / `TEXTURE_DATA` |
| Renamed / removed texture | `rename_texture(key, name)`, `remove_texture(key)` | `TEXTURE_DATA`, the units using it, the `.xi` numbering |
| New material | `duplicate_material(key, name)` | Copies of its `.atr` and `.mtr`, entries in `MATERIAL_1` / `MATERIAL_2` / `MATERIAL_DATA` (same texture units), its texture projections (`.txp`, `TEXPROJ`) |
| Material of a mesh | `assign_material(mesh, material)` | The `.prm` written again |
| Renamed / removed material | `rename_material(key, name)`, `remove_material(key)` | Every table, the meshes, `.txp` and animation nodes naming it; a removed material must have no mesh |

A structural method refuses (EditError) an archive without RES.bin, one whose RES.bin cannot be written again (a
table studio_eleven's writer does not write), a name already taken, and a table that does not number its files one
for one. The tables can also be changed directly (`archive.res.add_entry`, `rename_entry`, `remove_entry`,
`set_texture_unit`, `set_sampler`): then add, rename or remove the files yourself. Bones, animations, splits and
properties have no structural method: their files carry hashes other files point at, and their writers need data
the archive does not keep (the skeleton is written from Blender's bones).

validate compares RES.bin with the files: a file it does not number or list, a name without its file, a mesh whose
material it does not have, a texture unit without its texture, a duplicate name or hash, a texture projection or
outline naming what is not there. What the edit brought is an error (the archive is not committed); what the archive
already had is a warning.

## Examples

Move the vertices of a mesh up and scale it:

```python
mesh = archive.mesh(0)                  # or archive.mesh("b000002_10.003") / archive.mesh("000.prm")
mesh.positions[:, 1] += 2.0
mesh.positions *= 1.2
archive.save_mesh(mesh)
print(mesh.summary()["bounds"])
```

Delete the triangles above y = 0 (both copies: every triangle of an outlined mesh is stored twice, the second one
reversed for the outline):

```python
mesh = archive.mesh(0)
centers = mesh.positions[mesh.triangles].mean(axis=1)
mesh.delete_triangles(centers[:, 1] > 0)
archive.save_mesh(mesh)
print(mesh.triangle_count, "triangles left")
```

Recolor a texture (shift it to red, keep its alpha), written in the lightest pixel format that keeps it:

```python
texture = archive.texture(0)
rgb = texture.rgba[..., :3].astype(np.float32)
gray = rgb.mean(axis=2)
texture.rgba[..., 0] = np.clip(gray * 1.5, 0, 255).astype(np.uint8)
texture.rgba[..., 1] = (gray * 0.3).astype(np.uint8)
texture.rgba[..., 2] = (gray * 0.3).astype(np.uint8)
archive.save_texture(texture, "best")
print(texture.summary())
```

Make a material additive (glow) and draw it without writing depth:

```python
material = archive.material(archive.mesh(0).material)
state = material.atr                    # None when the archive has no .atr for it
state["blend"] = True
state["blend_rgb_equation"] = 0x8006    # ADD (edit.atr_constants() names every value)
state["blend_rgb_source"] = 0x0302      # SRC_ALPHA
state["blend_rgb_destination"] = 0x0001 # ONE
state["depth_write"] = False
archive.save_material(material)
print(material.resolved())
```

Start an animation 10 frames later and lengthen it, and its splits:

```python
animation = archive.animation(0)
animation.shift(10)
animation.frame_count += 10
archive.save_animation(animation)
for split in archive.splits():
    split.start, split.end = split.start + 10, split.end + 10
    archive.save_split(split)
print(animation.summary())
```

Duplicate a mesh beside the first one with a red copy of its material (new texture from a PNG, or an array):

```python
mesh = archive.mesh(0)
archive.duplicate_material(mesh.material, "red_mat")
red = np.zeros((32, 32, 4), np.uint8)
red[..., 0] = red[..., 3] = 255
archive.add_texture("red", red, material="red_mat", slot=0, sampler={"wrap_s": "CLIP"})
copy = archive.duplicate_mesh(0, "red_copy", material="red_mat")
copy.positions[:, 0] += 20.0
archive.save_mesh(copy)
print(archive.res.names("MESH_NAME"), archive.res.texture_units("red_mat"))
```

Rename a mesh and remove a texture no material needs any more:

```python
archive.rename_mesh(0, "body")
print(archive.remove_texture("old_texture"))  # {file, name, materials}
```

Typed operations do the common ones without a script: `mesh_duplicate`, `mesh_rename`, `mesh_remove`, `texture_add`,
`material_duplicate`, `material_assign`.

Read only, without a script: `archive_summary`, `archive_list_files`, `archive_read_file` (summary, json, base64, png),
`mesh_summary`, `texture_get`; `texture_set` paints a texture from a PNG.
