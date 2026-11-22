# TXP: texture projections (.txp)

One `.txp` file is one texture projection: a named handle that ties a material and one of its texture coordinate sets to the UV animations that move it.

## In game

A UV animation (`.imm2`, see `formats/animation`) does not name a material or a mesh. Each of its nodes names a texture projection by hash, and the `.txp` of that hash says which material and which texture unit / UV set the move, scale and rotation apply to. Every mesh drawn with that material scrolls, scales or turns its texture. The shipped names follow the material: `Effect_T1_03_texproj0` for the first unit of `Effect_T1_03`.

## Structure

36 bytes (padded to 48 in the archive), not compressed: the hash of the projection's name, the hash of the material's name, the UV index, then four zero ints and two floats equal to 1.0 (written as the addon writes them; their meaning is not known).

## In the editing library

`archive.texproj(key)` (by file `"000.txp"`, projection name or index) gives a `TexProj`; change it, then `archive.save_texproj(texproj)`.

| Field | Meaning |
|---|---|
| `name` | Name of the projection: the hash the UV animation nodes use |
| `material` | Name of the material it applies to (`"0x1234ABCD"` when the archive does not know it) |
| `uv_index` | Which texture unit of the material it moves, 0 for the first (studio_render applies it to the coordinates of that unit) |

A name known only by its hash keeps that hash when written back.

## Constraints

* Pointing a projection at another material moves that material's texture with the UV animation instead: the material must exist in the archive.
* Renaming a projection changes its hash: the UV animation nodes still use the old one, and RES.bin's `TEXPROJ` table lists the old name. Rename both or neither (RES.bin cannot be rewritten yet).
* One projection per (material, texture unit): studio_render keeps the first one it reads.

## Examples

List the projections and the UV animation nodes that drive them:

```python
driven = set()
for animation in archive.animations():
    if animation.file.endswith(".imm2"):
        driven |= {node.Name for _, node in animation.nodes()}
for index in range(len(archive.names("*.txp"))):
    texproj = archive.texproj(index)
    print(texproj.summary(), "animated" if edit.name_hash(texproj.name) in driven else "not animated")
```

Move a projection to the second texture unit of its material:

```python
texproj = archive.texproj(0)
texproj.uv_index = 1
archive.save_texproj(texproj)
print(texproj.summary())
```
