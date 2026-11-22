# MTR: lighting of materials (.mtr)

One `.mtr` file is the lighting of one material for the 3DS fragment lighting: five colors, the lighting switches and up to seven lookup tables (LUTs).

## In game

When the render program of a mesh lights its fragments (a combiner that reads the fragment primary or secondary color, see `formats/cmb`), the GPU computes the light with the colors and LUTs of the material's `.mtr`. A render program that does not use fragment lighting ignores the `.mtr`. The n-th `.mtr` (sorted by file name) belongs to the n-th material of RES.bin's `MATERIAL_1` table (else `MATERIAL_2` / `MATERIAL_DATA`).

## Structure

* Header `MTRC` (or the older `XMTR` container, still found on a few Inazuma Eleven GO models), then the offsets of up to seven LUT blocks.
* Body (compressed): 57 ints in V1, 58 in V2: the absolute input, input and scale of each table, the three LUT switches, the configuration, the five colors (3 floats each) and the lighting flags.
* LUT blocks: one per table that has values, in the LUT format (see `formats/lut`). Tables with the same values share one block.

## In the editing library

`archive.material(name or index).lighting` is studio_eleven's `mtr.Material` (None without a `.mtr`); change it, then `archive.save_material(material)`. `lighting.to_dict()` gives it as a dict and `type(lighting).from_dict(data)` takes one back.

| Field | Values | Meaning |
|---|---|---|
| `ambient`, `diffuse`, `emission`, `specular0`, `specular1` | (r, g, b) floats, usually 0..1 | The material colors of the lighting equation; new materials use ambient 0.2, diffuse 0.8 |
| `lut_enabled_d0`, `lut_enabled_d1`, `lut_enabled_refl` | bool | Use the distribution LUTs D0, D1 and the reflection LUTs RR/RG/RB |
| `config` | int | The lighting configuration (which terms the hardware evaluates) |
| `tables` | `{name: MaterialTable}` for `D0`, `D1`, `SP`, `FR`, `RR`, `RG`, `RB` | Each table: `abs_input` (bool), `input_select` (0..5: `NH`, `VH`, `NV`, `LN`, `SP`, `CP`, the dot product that indexes the LUT), `scale` (index: 0 = 1x, 1 = 2x, 2 = 4x, 3 = 8x, 6 = 0.25x, 7 = 0.5x), `lut` (a `lut.Lut` or None) |
| `shadow_selector`, `invert_shadow`, `shadow_primary`, `shadow_secondary`, `shadow_alpha` | int / bool | Shadow attenuation switches |
| `bump_selector`, `bump_mode`, `bump_renorm` | int / bool | Bump / normal mapping switches |
| `clamp_highlights` | bool | Clamps the specular |
| `fresnel_selector` | 0..3 | Fresnel term: 0 none, 1 primary color, 2 secondary color, 3 both |
| `file_version` | 1 or 2 | Kept at save |

The table and flag names are those of the 3DS GPU's fragment lighting; how each game's shaders use them is described in `docs_read("rendering")`.

## Constraints

* The colors only show when the render program uses fragment lighting. In the Yo-kai Watch and Snack World engines, the materials take their color from the ambient (ambient 1, diffuse 0 is common): studio_render lights them with a scene ambient of 1, the other engines with 0.2.
* An enabled LUT whose table has no values (`lut` None) has nothing to look up: give the table a `Lut` first (copy one from another material or from a `NNN.lut`).
* A LUT holds 256 values in 0..1 (the GPU keeps 12 bits of each) and 256 deltas (see `formats/lut`).
* The `.mtr` / material pairing comes from RES.bin (rank in `MATERIAL_1`; `archive.duplicate_material` adds a pair, see `formats/res`).

## Examples

Brighten the lighting of a material and give it a white emission:

```python
material = archive.material(0)
lighting = material.lighting
if lighting is not None:
    lighting.ambient = tuple(min(1.0, value * 1.5) for value in lighting.ambient)
    lighting.emission = (0.3, 0.3, 0.3)
    archive.save_material(material)
    print(lighting.to_dict()["colors"])
```

Print which LUTs each material uses and what indexes them:

```python
for name in archive.material_names():
    lighting = archive.material(name).lighting
    if lighting is None:
        continue
    data = lighting.to_dict()
    used = {table: info["input_select"] for table, info in data["tables"].items() if "lut" in info}
    print(name, data["lighting"]["lut_enabled_d0"], used)
```
