# XCSL: outlines (.sil)

One `.sil` file is one outline (silhouette): the thickness, the color and the depth range of the dark contour drawn around a set of meshes (the toon outline of characters).

## In game

The outline is drawn from a second copy of each outlined mesh's triangles, reversed (the outline hull, see `formats/xmpr`), pushed out along the normals by a width that depends on the depth (clamped to `depth_min` .. `depth_max`). The per-vertex outline flags of the mesh (`Mesh.colors`) shape it: x scales the width at that vertex, y switches it to the second outline color. The `.sil` gives the parameters and names the meshes it applies to. Its two embedded combiners give the color: one for a plain outline, one for a textured outline.

## Structure

* Header `XCSL`: offsets and sizes of the outline block and of the two combiners.
* Outline block (compressed): the hash of the outline's name, a render program hash, the number of meshes, 28 parameter slots, the hashes of the outlined meshes.
* Two combiners in the CMB format (see `formats/cmb`): constant color × vertex color, and texture × vertex color. Their constant is the outline color.

Of the 28 slots, the editing library exposes the ones that differ between files. Some slots are scaled copies of others (computed by the writer), and the remaining ones hold the same values in every shipped file (written as constants).

## In the editing library

`archive.outline(key)` (by file `"000.sil"`, outline name or index) gives an `Outline`; change it, then `archive.save_outline(outline)`.

| Field | Meaning |
|---|---|
| `name` | Name of the outline |
| `meshes` | Names of the meshes it outlines |
| `thickness` | Width of the outline (the writer derives the screen-space slots from it and `scale`) |
| `visibility` | Second width parameter, written next to `thickness`; its exact effect is **uncertain** |
| `scale` | Unit of the widths: the writer derives the screen-space slots from 400 / (10 × scale) and 240 / (10 × scale), the size of the 3DS screen |
| `depth_min`, `depth_max` | Depth range over which the outline is drawn |
| `open_width` | bool: the outline keeps its width with distance (the exact rule is **uncertain**) |
| `color` | RGBA 0..255, the constant of both combiners |

Saved with studio_eleven's `xcsl.write`, as the addon exports: the constant slots take the engine values, the render program hash is written 0, and the combiners are rebuilt from `color` in the archive's version.

## Constraints

* Every name must be known to the archive (RES.bin or the meshes): an outline or mesh shown as `"0x1234ABCD"` cannot be written back (`EditError`); change its bytes with `set_raw` instead.
* A mesh only gets an outline if its triangles include the reversed copy. Adding a mesh name to `meshes` does not create that copy.
* Some shipped `.sil` files use combiner values studio_eleven does not know (for example a combiner source `0xe` in one of the test archives): they cannot be decoded, only kept or replaced as bytes. `validate` reports them as warnings while the file is unchanged.
* The `.sil` holds no shader: the extrusion is done by the engine's outline vertex program (studio_render reproduces it, see `docs_read("rendering")`).

## Examples

Read every outline of the archive, skipping the ones the reader cannot decode:

```python
for file in archive.names("*.sil"):
    try:
        outline = archive.outline(file)
    except edit.EditError as error:
        print(file, "bytes only:", error)
        continue
    print(outline.summary())
```

Make the outlines thicker and dark blue:

```python
for file in archive.names("*.sil"):
    try:
        outline = archive.outline(file)
    except edit.EditError:
        continue
    outline.thickness *= 1.5
    outline.color = (20, 30, 90, 255)
    archive.save_outline(outline)
    print(outline.summary())
```
