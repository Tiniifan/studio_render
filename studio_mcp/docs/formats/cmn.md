# CMN: properties of an archive (.cmn)

One `.cmn` file is one named value of the archive (`mesh_sort`, `bb_size_x`, `chr_flag`...): settings the game reads for the whole model.

## In game

Every model, effect and animation archive of the shipped games carries the same handful of properties (9 to 12 files), listed by name in RES.bin's `PROPERTIES` table. Names seen in the shipped archives:

| Name | Type | Seen values | Meaning |
|---|---|---|---|
| `mesh_sort` | int | 1, 2 | How the meshes of the model are sorted for drawing (exact rule not known) |
| `scale_base_one` | int | | Not known |
| `bb_size_x`, `bb_size_y`, `bb_size_z` | float | the size of the model | Size of a bounding box of the model (present on archives with meshes) |
| `bb_pos_x`, `bb_pos_y`, `bb_pos_z` | float | 0.0 | Offset of that box |
| `bb_ratio_x`, `bb_ratio_y`, `bb_ratio_z` | float | 1.2 | Scale applied to that box |
| `bb_ref_bone` | float | 0.0 | Not known (a node the box follows?) |
| `chr_flag` | float | 0.0 | Not known |

The meanings in this table are deduced from the names and the values; the use the game makes of them is **uncertain**. studio_render reads them but does not use them to draw.

## Structure

12 bytes (padded to 16 in the archive), not compressed: the value (a 32-bit int for `mesh_sort` and `scale_base_one`, a float for the others), the crc32 of the name, then 4 zero bytes.

## In the editing library

`archive.prop(key)` (by file `"000.cmn"`, property name or index) gives a `Property` with `name` and `value`; change `value`, then `archive.save_prop(prop)`. Write an int for `mesh_sort` and `scale_base_one`, a number for the others. `archive_summary` lists every property.

## Constraints

* Renaming a property changes its hash (RES.bin's `PROPERTIES` still lists the old one): change values, not names.
* A new property is a structural change, not supported yet.

## Examples

Print every property of the archive:

```python
for index in range(len(archive.names("*.cmn"))):
    prop = archive.prop(index)
    print(prop.file, prop.name, prop.value)
```

Enlarge the bounding box ratio of a model:

```python
for axis in "xyz":
    try:
        prop = archive.prop("bb_ratio_" + axis)
    except edit.EditError:
        continue
    prop.value = 1.5
    archive.save_prop(prop)
print([change["file"] for change in archive.changes()])
```
