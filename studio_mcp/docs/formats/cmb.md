# CMB: texture combiners (NNN.cmb)

One `NNN.cmb` file is one texture combiner of the archive's render library: up to 6 stages that mix the textures, the vertex color, the lighting and constant colors into the final fragment color.

## In game

The 3DS GPU has no pixel shader: a fragment's color is the output of a chain of combiner stages. Each render program names a combiner. The engine's render defaults carry their own combiners (`#FIX_IMG`, `#FIX_TON_12`...). An archive that brings its own render programs stores their combiners as `000.cmb`, `001.cmb`..., numbered in the order of `library["combiners"]` of RES.bin (see `formats/res`). An outline (`formats/xcsl`) embeds two small combiners of the same format.

## Versions

* **V1** (`IE4`): magic `XCMB`, 80-byte stages holding the GL constants (`TEXTURE0` = 0x84C0...).
* **V2** (other engines): magic `CMBC00`, 32-byte stages holding indices into the tables below. The V2 engines read both.

The stages are compressed (see `formats/compression`).

## In the editing library

`archive.combiner(key)` (by file `"000.cmb"`, library name or index) gives a `Combiner`: `stages` (a list of studio_eleven's `cmb.CombinerStage`), `version`, `name`; change it, then `archive.save_combiner(combiner)`. A stage reads best as a dict: `stage.to_dict()`, and `type(stage).from_dict(data)` builds one back.

```
{"rgb":   {"source": [s0, s1, s2], "operand": [o0, o1, o2], "combine": f, "scale": 1, "buffer_input": "PREVIOUS"},
 "alpha": {...same keys...},
 "constant_color": [r, g, b, a], "buffer_color": [r, g, b, a]}
```

| Key | Values |
|---|---|
| `source` | `PREVIOUS` (the stage before), `CONSTANT` (the stage's `constant_color`), `PRIMARY_COLOR` (the vertex color), `TEXTURE0`..`TEXTURE3`, `FRAGMENT_PRIMARY_COLOR`, `FRAGMENT_SECONDARY_COLOR` (fragment lighting: diffuse and specular, see `formats/mtr`), `PREVIOUS_BUFFER` |
| `operand` (rgb) | `SRC_COLOR`, `ONE_MINUS_SRC_COLOR`, `SRC_ALPHA`, `ONE_MINUS_SRC_ALPHA`, `SRC_R`, `ONE_MINUS_SRC_R`, `SRC_G`, `ONE_MINUS_SRC_G`, `SRC_B`, `ONE_MINUS_SRC_B` |
| `operand` (alpha) | The same without `SRC_COLOR` / `ONE_MINUS_SRC_COLOR` |
| `combine` | `REPLACE` (s0), `MODULATE` (s0·s1), `ADD` (s0+s1), `SUBTRACT` (s0−s1), `ADD_SIGNED` (s0+s1−0.5), `DOT3_RGB`, `DOT3_RGBA`, `INTERPOLATE` (s0·s2 + s1·(1−s2)), `ADD_MULT` ((s0+s1)·s2), `MULT_ADD` (s0·s1+s2) |
| `scale` | 1, 2 or 4: the result is multiplied, then clamped to 0..1 |
| `buffer_input` | `PREVIOUS` or `PREVIOUS_BUFFER`: what the combiner buffer keeps for the next stages |
| `constant_color`, `buffer_color` | RGBA 0..255 |

`ADD_MULT` and `MULT_ADD` are named after how the shipped combiners use them. A stage that reads `FRAGMENT_PRIMARY_COLOR` or `FRAGMENT_SECONDARY_COLOR` makes the render program lit (`stage.uses_fragment_lighting`).

## Constraints

* 1 to 6 stages.
* Only the values of the tables above can be written. A combiner with another value cannot be read (one fixture outline uses a source `0xe` that studio_eleven does not know: that file stays bytes only).
* Changing a combiner changes every render program of the archive that uses it, on every mesh that uses those programs. The engine's own combiners are not in the archive and cannot be changed here.
* Texture sources read the material's texture units in order: a `TEXTURE1` source on a material with one texture reads nothing useful.
* How the render library is tied to the meshes (render program names, vertex programs) is in RES.bin; the render library itself is kept as it is when RES.bin is written again.

## Examples

Print the stages of every combiner of the archive:

```python
for file in archive.names("*.cmb"):
    combiner = archive.combiner(file)
    print(file, combiner.name, "V%d" % combiner.version)
    for index, stage in enumerate(combiner.stages):
        data = stage.to_dict()
        print("  stage", index, data["rgb"]["combine"], data["rgb"]["source"], "constant", data["constant_color"])
```

Tint the first stage of each combiner orange through its constant color, when that stage uses it:

```python
for file in archive.names("*.cmb"):
    combiner = archive.combiner(file)
    data = combiner.stages[0].to_dict()
    if "CONSTANT" in data["rgb"]["source"]:
        data["constant_color"] = [255, 128, 0, data["constant_color"][3]]
        combiner.stages[0] = type(combiner.stages[0]).from_dict(data)
        archive.save_combiner(combiner)
print(archive.changes())
```
