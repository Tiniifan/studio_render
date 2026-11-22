# ATR: render states of materials (.atr)

One `.atr` file is the render state of one material: face culling, depth test and write, alpha test, blending, color mask and stencil, as GL values.

## In game

Before drawing a mesh, the engine applies the render state of its material. A field the file leaves **not set** is not applied: the GPU keeps the value of the mesh drawn before. That is why the order of the meshes (draw buckets, `formats/xmpr`) can change how a material looks. The n-th `.atr` (sorted by file name) belongs to the n-th material of RES.bin's `MATERIAL_2` table (`MATERIAL_DATA` when that table is empty).

## Versions

* **V1** (`IE4`): `ATRC00` (or the older `XATR` container): 17 ints holding the GL values themselves. Fields: `cull`, `depth_write`, `depth_test`, `depth_func`, `depth_bias`, `alpha_func`, `alpha_ref`, the six blend fields, `color_mask_r/g/b/a`. There is no `blend`, `alpha_test`, `depth_bias_enable` or stencil field in V1.
* **V2** (other engines): `ATRC01`: 15 ints of packed bytes. Each enum is stored as its index in a table, and every field is there, stencil included.

Not compressed. The writer keeps the version of the state (`state["version"]`).

## In the editing library

`archive.material(name or index).atr` is the state dict (None when the archive has no `.atr` for that material); change it, then `archive.save_material(material)`. `material.resolved()` gives what the engine draws with (defaults filled in), `material.summary()` the same with enum names.

| Field | Values | Meaning |
|---|---|---|
| `version` | 1 or 2 | File version (keep it) |
| `cull` | bool | Back faces culled (False: both faces drawn) |
| `depth_test`, `depth_func` | bool, compare function | Depth test; `ALWAYS` disables it in practice |
| `depth_write` | bool | Writes the depth buffer (False for most transparent effects) |
| `depth_bias_enable`, `depth_bias` | bool (V2), float ≥ 0 | Depth offset |
| `alpha_test`, `alpha_func`, `alpha_ref` | bool (V2), compare function, float | Fragments whose alpha fails `alpha_func` against `alpha_ref` (alpha 0..1) are discarded |
| `blend` | bool (V2) | Blending on |
| `blend_rgb_equation`, `blend_alpha_equation` | equation | `ADD`, `SUBTRACT`, `REVERSE_SUBTRACT`, `MIN`, `MAX` |
| `blend_rgb_source`, `blend_rgb_destination`, `blend_alpha_source`, `blend_alpha_destination` | factor | `ZERO`, `ONE`, `SRC_ALPHA`, `ONE_MINUS_SRC_ALPHA`, `DST_COLOR`, `SRC_COLOR`, `CONSTANT_ALPHA`... |
| `color_mask_r/g/b/a` | bool | Channels written; the engine applies the four together or none |
| `stencil_test`, `stencil_func`, `stencil_ref`, `stencil_compare_mask`, `stencil_write_mask`, `stencil_fail_op`, `stencil_zfail_op`, `stencil_zpass_op` | V2 only | Stencil; the meaning of the three operation values is not known, they are written back as read |

**Values are GL enums as ints**: compare functions `NEVER` 0x0200, `LESS` 0x0201, `EQUAL` 0x0202, `LEQUAL` 0x0203, `GREATER` 0x0204, `NOTEQUAL` 0x0205, `GEQUAL` 0x0206, `ALWAYS` 0x0207; equations `ADD` 0x8006, `SUBTRACT` 0x800A, `REVERSE_SUBTRACT` 0x800B, `MIN` 0x8007, `MAX` 0x8008; factors `ZERO` 0, `ONE` 1, `SRC_COLOR` 0x0300, `ONE_MINUS_SRC_COLOR` 0x0301, `SRC_ALPHA` 0x0302, `ONE_MINUS_SRC_ALPHA` 0x0303, `DST_ALPHA` 0x0304, `ONE_MINUS_DST_ALPHA` 0x0305, `DST_COLOR` 0x0306, `ONE_MINUS_DST_COLOR` 0x0307, `SRC_ALPHA_SATURATE` 0x0308, `CONSTANT_COLOR` 0x8001, `ONE_MINUS_CONSTANT_COLOR` 0x8002, `CONSTANT_ALPHA` 0x8003, `ONE_MINUS_CONSTANT_ALPHA` 0x8004. `edit.atr_constants()` gives `{value: name}`.

**None means not set**: the field is not written and the game keeps the previous mesh's value. studio_render previews it with the engine defaults: cull on, depth test `LESS` and write on, alpha test off (on when `alpha_func` is set and is not `ALWAYS`), blending on with `SRC_ALPHA` / `ONE_MINUS_SRC_ALPHA` and `ADD`, alpha blending `ONE` / `ZERO`, all channels written.

## Constraints

* A V1 file cannot hold `blend`, `alpha_test`, `depth_bias_enable` or the stencil fields: in V1, the alpha test is on when `alpha_func` is set and not `ALWAYS`, and blending follows the blend factors (`ONE` / `ZERO` draws opaque).
* A V2 enum must be one of the values above; a value outside the table cannot be written.
* Setting a field explicitly (instead of None) makes the material independent of the draw order. That is usually what you want when a material looks different from one frame to the next.
* The texture units of a material are in RES.bin, not in the `.atr` (`archive.bind_texture`, see `formats/res`). The combiner (how textures and colors mix) belongs to the render program (`formats/cmb`), not to the `.atr`.
* Several meshes share a material: the change applies to all of them.

## Examples

Make a material a cut-out: discard fragments whose alpha is under 0.5, and write depth:

```python
material = archive.material(archive.mesh(0).material)
if material.atr is not None:
    material.atr["alpha_func"] = 0x0204         # GREATER
    material.atr["alpha_ref"] = 0.5
    if material.atr["version"] == 2:
        material.atr["alpha_test"] = True
    material.atr["depth_write"] = True
    archive.save_material(material)
print(material.summary()["render_state"])
```

Draw every material of the archive on both faces and print the resulting states:

```python
for name in archive.material_names():
    material = archive.material(name)
    if material.atr is None:
        continue
    material.atr["cull"] = False
    archive.save_material(material)
    names = edit.atr_constants()
    state = material.resolved()
    print(name, "cull", state["cull"], "blend", names[state["blend_rgb_source"]], names[state["blend_rgb_destination"]])
```
