# IMGC: textures (.xi) and pixel formats

One `.xi` file is one texture: an image of 8x8 tiles in one of the 3DS pixel formats, with identical tiles stored once, and both blocks compressed.

## In game

A material samples up to a few textures (its texture units, listed in RES.bin's `MATERIAL_DATA`). The n-th `.xi` of the archive (sorted by file name) holds the pixels of the n-th entry of `TEXTURE_DATA`, which also gives the texture's name and sampler (wrap, filter). The GPU reads the pixel format as stored: a lighter format costs less memory and file size, and loses colors or alpha.

## Structure

* Header `IMGC`: the pixel format id, its bits per pixel, the width and the height, the sizes of the two blocks.
* Tile table (compressed): for each 8x8 tile of the image, the number of its data in the tile data. Identical tiles share one number (an empty or repeated area costs almost nothing).
* Tile data (compressed): the distinct tiles, encoded in the pixel format, pixels in z-order inside each tile.

The image is padded with transparent black to whole 8x8 tiles.

## Pixel formats

| Name | Bits / pixel | Channels | Use |
|---|---|---|---|
| `RGBA8` | 32 | RGBA 8 bits each | Exact, the heaviest |
| `RBGR888` | 24 | RGB 8 bits each, no alpha | Exact opaque color |
| `RGBA5551` | 16 | RGB 5 bits, alpha 1 bit | Cut-out alpha (on / off) |
| `RGB565` | 16 | RGB 5-6-5, no alpha | Opaque color, banding in gradients |
| `RGBA4` | 16 | RGBA 4 bits each | Soft alpha, 16 levels per channel |
| `LA8` | 16 | Luminance + alpha, 8 bits each | Gray with alpha, exact |
| `LA4` | 8 | Luminance + alpha, 4 bits each | Gray with alpha, light |
| `L8` | 8 | Luminance (gray) | Gray, opaque |
| `L4` | 4 | Luminance, 4 bits | Gray masks, 16 levels |
| `A8` | 8 | Alpha only | The color reads black: only for a combiner that ignores the texture color |
| `A4` | 4 | Alpha only, 4 bits | Same as A8, 16 levels |
| `ETC1` | 4 | Compressed RGB, no alpha | Lossy (4x4 blocks), the lightest color format |
| `ETC1A4` | 8 | ETC1 + 4-bit alpha | Lossy color with alpha |

`edit.pixel_format_names()` lists the formats the writer accepts. The luminance formats store the gray of the color (BT.601 weights): a color image written in `L8` turns gray.

## In the editing library

`archive.texture(key)` (by file `"000.xi"`, texture name or index) gives a `Texture`; change it, then `archive.save_texture(texture, pixel_format=None, best_pixel_format=None, compression=None)`.

| Field | Meaning |
|---|---|
| `rgba` | (height, width, 4) uint8, top row first (like a PNG) |
| `pixel_format` | The name of its format; after a save, the format written |
| `name`, `sampler` | From RES.bin's `TEXTURE_DATA`: `archive.rename_texture`, `archive.set_sampler` (`wrap_s`, `wrap_t`, `mag_filter`, `min_filter`, `mip_filter`, see `formats/res`) |
| `width`, `height` | From `rgba` |

`to_png()` / `set_png(bytes or path)` convert from and to a picture. Without a script: `texture_get` (PNG) and `texture_set` (paint from a PNG), `archive_read_file(format="png")`.

**Which pixel format is written**: an explicit `pixel_format` (a name, or `"best"`) wins; otherwise, with `best_pixel_format` (the `archive.best_pixel_format` default, which comes from the preference of that name, true by default), the lightest format that keeps the picture; otherwise the texture's own format. So with the default settings, saving a texture may change its pixel format.

**Best pixel format** (the addon's export option): first the formats the picture needs. An opaque picture never takes a format with alpha, a picture with alpha only takes one with alpha. A gray picture or a white mask takes the luminance formats, a color picture the RGB ones. `A8` / `A4` are never picked. Then each candidate's quality is measured (PSNR against the picture): a lossless one is always kept, ETC1 / ETC1A4 must keep 32 dB, the formats with fewer bits per channel 50 dB (almost lossless: they make bands in gradients). The lightest file left wins, its size estimated with the compressions allowed (see `formats/compression`).

## Constraints

* Width and height from 8 to 1024 pixels, multiples of 8 (validate refuses others). A size that is not a power of two is written, with a warning: the shipped textures are powers of two.
* The size may change at save: the UVs of the meshes are in 0..1, so a texture twice as large keeps its mapping.
* **ETC1 / ETC1A4 are lossy**: saving an unchanged ETC1 texture again moves some pixels a little (re-encoding). Save a texture only when you change it.
* A new texture (a new `.xi` and its entry in `TEXTURE_DATA`), a removed one, or another texture bound to a material is a structural change, not supported yet. Painting over an existing texture is the way to change what a mesh shows.
* Several materials can use the same texture: painting it changes all of them.

## Examples

Halve the resolution of a texture and let the export pick the lightest pixel format:

```python
texture = archive.texture(0)
if texture.width >= 16 and texture.height >= 16:
    texture.rgba = texture.rgba[::2, ::2].copy()
archive.save_texture(texture, "best")
print(texture.summary(), archive.changes())
```

Make a texture half transparent and write it in ETC1A4 with LZ10 compression:

```python
texture = archive.texture(0)
texture.rgba[..., 3] = texture.rgba[..., 3] // 2
archive.save_texture(texture, pixel_format="ETC1A4", compression="LZ10")
print(texture.pixel_format, archive.written[texture.file])
```
