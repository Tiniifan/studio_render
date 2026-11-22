# Compression: the Level-5 block methods

Almost every block inside the files of an archive is compressed by one of five Level-5 methods, chosen block by block. Which one is an export option of the editing library.

## In game

Each compressed block starts with a 4-byte header: the method in the low 3 bits, the decompressed size in the other 29 bits. The games decompress the blocks as they load them. The methods:

| Name | Id | What it is | Good at |
|---|---|---|---|
| `NONE` | 0 | Stored as is (only the header) | Small or random data |
| `LZ10` | 1 | LZ77 with a 4 KB window (the Nintendo LZ10 layout) | Repeated sequences: most geometry, animations |
| `HUFFMAN_4` | 2 | Huffman coding of 4-bit symbols | Data with few distinct nibbles |
| `HUFFMAN_8` | 3 | Huffman coding of bytes | Skewed byte distributions |
| `RLE` | 4 | Run-length encoding | Long runs of the same byte: empty tiles, padding |

A method id 5 (zlib) exists in the reader, but the V1 and V2 games refuse it: it is never written.

The shipped files use every method, block by block. Which blocks are compressed depends on the format: the vertex and index buffers of a `.prm`, the tile table and tile data of a `.xi`, an animation's data, a camera track, RES.bin, the name table of an archive... A few blocks are always stored without compression (a `.atr` body, the attribute table of a `.prm`). Their writers do that whatever the option says.

## In the editing library

The compression applies when a file is **written** (`save_*`) and when the archive is packed again (its name table); files that are not saved keep their bytes and their methods.

* `BEST` (the default): each block is written with the method that gives the smallest result. The size of each method is computed (exactly for NONE, HUFFMAN and RLE, estimated for LZ10) without running the slow compressors.
* `NONE`, `LZ10`, `HUFFMAN_4`, `HUFFMAN_8`, `RLE`: every block that accepts compression uses that method. A Huffman tree too deep for the format falls back to LZ10 for that block.

Where to set it, the most specific wins:

* the preference `compression` (`preferences_get` / `preferences_set`, default `BEST`): the default of every edit;
* `archive_edit(..., compression="LZ10")`, `texture_set(..., compression=...)`: for one call;
* `archive.compression = "RLE"` in a script, between saves;
* `archive.save_texture(texture, compression="HUFFMAN_8")`: for one texture.

`edit.COMPRESSIONS` lists the names. `archive.changes()` / `archive.written` tell, for each file saved, the compression (and for a texture the pixel format) it was written with; `archive_edit` returns them in `changed`.

**Best pixel format and compression**: when a texture's pixel format is picked automatically (`best_pixel_format`, see `formats/imgc`), the file sizes are estimated with the compressions allowed: all of them with `BEST`, only the chosen one otherwise. So the choice of compression can change the pixel format picked.

## Constraints

* The choice only changes the file size and the load time, never the content. `BEST` gives the smallest files and is what the addon's export does by default.
* Use one method only to reproduce a specific file layout or to compare sizes.
* The decompressed size is stored on 29 bits: a block is at most 512 MB, far above anything the games use.

## Examples

Write a texture and a mesh with LZ10, then compare with BEST:

```python
archive.compression = "LZ10"
archive.save_texture(archive.texture(0), best_pixel_format=False)
archive.save_mesh(archive.mesh(0))
lz10 = {change["file"]: change["size"] for change in archive.changes()}
archive.compression = "BEST"
archive.save_texture(archive.texture(0), best_pixel_format=False)
archive.save_mesh(archive.mesh(0))
for change in archive.changes():
    print(change["file"], "LZ10", lz10[change["file"]], "BEST", change["size"], change["compression"])
```

Store every saved block without compression (the fastest to load, the largest):

```python
mesh = archive.mesh(0)
archive.save_mesh(mesh)
print(archive.changes())
archive.compression = "NONE"
archive.save_mesh(mesh)
print(archive.changes())
```
