# XPCK: archives (.xc, .xv, .xk, .pck)

The container of every model, effect, animation, camera and package: a flat list of named files, packed with a compressed name table.

## In game

Every asset is loaded from an XPCK archive. The extension tells what the archive is for, not its format:

* `.xc`: a model, an effect or an animation set (meshes, bones, textures, materials, animations);
* `.xv`: camera cuts (`NNN.cmr2` + `CMR.bin`);
* `.xk`: lights and sky settings (`NNN.lgt`, `SKY.bin`, `SUB.bin`), not decoded by studio_render;
* `.pck`: a package of whole archives (a technique: `whs0096.pck` holds `whs0096_ef1.xc`, `whs0096_cam.xv`...).

An archive may also hold another archive (a `.xc` inside a `.xc`): studio_render reads nested archives as children of the model.

## Structure

* Header `XPCK`: the file count (at most 4095), then the offsets of the file table, the name table and the data, in units of 4 bytes.
* File table: for each file, the crc32 of its name (UTF-8), the offset of its name, its offset and size in the data (24 bits each: a file is at most 16 MB).
* Name table: the file names, UTF-8, zero-terminated, compressed with a Level-5 method (see `formats/compression`).
* Data: the files one after the other, each padded with zeros to a multiple of 16 bytes.

The files themselves are not compressed by the archive: each format compresses its own blocks. An older variant with the magic `XFSP` is read too; a packed archive is always written as XPCK.

## In the editing library

`ArchiveEdit` (the `archive` of an `archive_edit` script) opens an archive as a transaction over a copy of its files:

* `archive.files`: `{name: bytes}` as they are now; `archive.names("*.prm")`: the names matching a glob, sorted;
* `archive.raw(name)` / `archive.set_raw(name, data)`: the bytes of any file;
* `archive.add(name, data)`, `archive.remove(name)`, `archive.rename(old, new)`: change the file list (no `/` in names);
* `archive.changes()`: what was added, modified or removed, with the compression each saved file was written with;
* `archive.pack()`: the archive packed again (names sorted, files padded to 16 bytes, name table compressed with `archive.compression`).

Read a file back after a pack and it can be longer than the bytes you put in: the 16-byte padding stays at its end. The readers of the library ignore it (the archives the games ship are padded the same way).

## Constraints

* **File names are the numbering.** `000.xi` is the first texture of RES.bin's `TEXTURE_DATA`, `000.atr` the first material of `MATERIAL_2`... (see `formats` and `formats/res`). Renaming or removing such a file by hand shifts the files after it onto other entries; `remove_mesh`, `remove_texture` and `remove_material` number the next files again with their entries.
* `archive.add` does not register a file in RES.bin: validate refuses an archive whose RES.bin does not number or list its files. Add meshes, textures and materials with `add_mesh` / `duplicate_mesh`, `add_texture`, `duplicate_material` (see `formats/res`): they add the file and its entries together.
* Names: no folder separators; keep them ASCII like the games' own names (the file table indexes each file by the crc32 of its name).
* A nested archive in a package is edited as an asset of its own: give `archive_edit` the path `package.pck/inner.xc`. The package is packed again around it. Editing the package itself (`asset_path` = the `.pck`) gives the nested archives as bytes.

## Examples

List the files of an archive with their format, size and whether a `save_*` writes them back:

```python
for item in edit.list_files(archive):
    print(item["name"], item["format"], item["size"], "writable" if item["writable"] else "bytes only")
```

Change a file of a nested archive from the package, by hand (the same as an `archive_edit` on `package.pck/ega0001.xc`):

```python
inner = edit.ArchiveEdit(archive.raw("ega0001.xc"), "ega0001.xc", engine=archive.engine)
ratio = inner.prop("bb_ratio_x")
ratio.value = ratio.value * 2
inner.save_prop(ratio)
archive.set_raw("ega0001.xc", inner.pack())
print(archive.changes())
```
