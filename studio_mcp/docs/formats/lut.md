# LUT: lighting lookup tables (NNN.lut)

One `NNN.lut` file is one lookup table of the archive's render library: 256 values and 256 deltas that shape a term of the 3DS fragment lighting (specular, toon steps, Fresnel, reflection).

## In game

The fragment lighting looks a value up in a LUT, indexed by a dot product (normal·half vector, normal·view...). The LUT gives the shape of a highlight, the steps of a toon shading or a rim light. LUTs live in two places:

* inside a material's `.mtr` (up to seven, see `formats/mtr`);
* in the render library: `000.lut`, `001.lut`..., numbered in the order of `library["luts"]` of RES.bin. The engine's render defaults also carry LUTs of their own (not in the archive).

## Structure

Magic `LUTC00`, a flag, the offset of the data, then the data, compressed: 256 floats (the values) and 256 floats (the deltas).

## In the editing library

`archive.lut(key)` (by file `"000.lut"`, library name or index) gives a `LutFile` whose `lut` is studio_eleven's `lut.Lut`: `values` (256 floats), `deltas` (256 floats), `flag`; change it, then `archive.save_lut(lut_file)`. `lut.to_dict()` / `type(lut).from_dict(data)` convert it.

* **values**: the table, from the start of the input range to its end. The GPU keeps 12 bits of each, in 0..1: a value ≤ 0 reads 0, a value ≥ 1 reads just under 1.
* **deltas**: for each entry, the difference to the next value. The GPU interpolates between entries with it (11 bits and a sign). The engines' LUTs keep `deltas[i] = values[i + 1] - values[i]` (the last delta continues the slope); keep that rule unless you want steps.
* **flag**: kept as read; its meaning is **uncertain**.

The same `Lut` object is used by the tables of a `.mtr`: a LUT can be copied from a library file into a material and back.

## Constraints

* Exactly 256 values and 256 deltas.
* A LUT of the library changes every render program that uses it. The engine's own LUTs are not in the archive.
* The input of the lookup (which dot product, absolute or not, its scale) is set by the material's `.mtr` or the render program, not by the `.lut`.

## Examples

Print the shape of each LUT of the library (a few samples):

```python
for file in archive.names("*.lut"):
    lut_file = archive.lut(file)
    values = lut_file.lut.values
    print(file, lut_file.name, "flag", lut_file.lut.flag, [round(values[i], 3) for i in range(0, 256, 32)])
```

Turn each LUT into a two-step toon ramp, with matching deltas:

```python
for file in archive.names("*.lut"):
    lut_file = archive.lut(file)
    values = [0.2 if i < 128 else 1.0 - 1.0 / 4096 for i in range(256)]
    lut_file.lut.values = values
    lut_file.lut.deltas = [values[i + 1] - values[i] for i in range(255)] + [0.0]
    archive.save_lut(lut_file)
print(archive.changes())
```
