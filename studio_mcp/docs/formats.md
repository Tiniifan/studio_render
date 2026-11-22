# The files of a Level-5 archive

What each file of a Level-5 3DS archive (`.xc`, `.xv`, `.xk`, `.pck`) holds and how the files reference each other; one topic per format: `docs_read("formats/xmpr")`...

The games load a model, an effect, an animation or a camera cut from an **archive** (XPCK, see `formats/xpck`): a flat list of named files. Inside, almost nothing is referenced by file name. A mesh names its material, its bones and its render program by **hash** (crc32 of the name), and `RES.bin` lists the names, in tables whose order gives the numbering of the other files. Read this page before a change that touches more than one file. Read the format's own page before you edit a file with `archive_edit`, and check what is in an archive first with `archive_summary` / `archive_list_files`.

## Files of an archive

| File | Format | Holds | Topic |
|---|---|---|---|
| `RES.bin` | RES (V2) / XRES (V1) | The names of everything in the archive, in typed tables, and the archive's render library | `formats/res` |
| `NNN.prm` | XMPR | One mesh: vertices, triangles, skinning, material name, render program | `formats/xmpr` |
| `NNN.mbn` | MBN | One node (bone) of the skeleton: rest transform and inverse bind | `formats/mbn` |
| `NNN.xi` | IMGC | One texture | `formats/imgc` |
| `NNN.atr` | ATR | The render state of a material (cull, depth, alpha test, blending) | `formats/atr` |
| `NNN.mtr` | MTR | The lighting of a material (colors, fragment lighting, LUTs) | `formats/mtr` |
| `NNN.txp` | TXP | A texture projection: links a UV animation to a material and a UV set | `formats/txp` |
| `NNN.cmn` | CMN | One named property of the archive (`mesh_sort`, `bb_size_x`...) | `formats/cmn` |
| `NNN.sil` | XCSL | An outline: thickness, color and the meshes it outlines | `formats/xcsl` |
| `NNN.cmb` | CMB | A texture combiner of the archive's render library | `formats/cmb` |
| `NNN.lut` | LUT | A lighting lookup table of the render library | `formats/lut` |
| `SHDnnn.shdc` | SHDC | A vertex shader binary of the render library | `formats/shdc` |
| `NNN.mtn2` / `.imm2` / `.mtm2` | XMTN / XIMA / XMTM | An animation of bones / UVs / materials (`.mtn3`... V3, read only) | `formats/animation` |
| `NNN.mtninf` / `.imminf` / `.mtminf` | MINF | A split: a named frame range of an animation | `formats/animation` |
| `NNN.cmr2` / `.cmr` | XCMA | One camera cut | `formats/xcma` |
| `CMR.bin` | XCMT | The order the camera cuts play in | `formats/xcma` |
| `name.xc`, `name.xv`, `name.xk` | XPCK | A nested archive (in a `.pck` package, or a model that carries a sub-model) | `formats/xpck` |
| `NNN.lgt`, `SKY.bin`, `SUB.bin` | | Lights and sky settings (`_lgt.xk` archives): not decoded by studio_render, bytes only | |

Almost every block inside these files is compressed with one of the Level-5 methods (see `formats/compression`).

## How the files reference each other

* **Names and hashes.** A hash is the crc32 of the name's shift-jis bytes (`edit.name_hash("name")`). When the archive does not keep a name, the library shows the hash as `"0x1234ABCD"` (`edit.hash_name(value)`); such a name is written back as the same hash. `archive.name_of(hash)` gives the name the archive knows.
* **RES.bin numbers the files.** The `.xi` files sorted by name follow the order of the `TEXTURE_DATA` table: `000.xi` is the first texture of the table. The `.atr` files follow `MATERIAL_2` (or `MATERIAL_DATA` when `MATERIAL_2` is empty), the `.mtr` files follow `MATERIAL_1`. A file beyond the end of its table is not used. Meshes, bones, splits, properties and outlines carry their own hash, so their file number only gives the order they are read in.
* **Mesh → material → textures.** A `.prm` names its material. `MATERIAL_DATA` in RES.bin gives the textures of each material (its texture units, 4 in a V1 file, each with a mode such as `TEXTURE_2D` or `CUBE_MAP`), by texture hash. `TEXTURE_DATA` gives the name and the sampler (wrap, filter) of each texture, the pixels are in the `.xi` of the same rank.
* **Mesh → bones.** A skinned `.prm` lists the hashes of the bones it uses (its node table, at most 24 used, see `formats/xmpr`). A rigid mesh follows one node (`parent_node`). The `.mbn` files hold the nodes, each with the hash of its parent.
* **Mesh → render program.** A `.prm` names, by hash, the render program that draws it: a render default of the engine (`#FIX_MDS`, `#FIX_TON_12`...) or a program of the archive's own render library (RES.bin lists it, its `NNN.cmb` / `NNN.lut` / `SHDnnn.shdc` files hold the combiner, LUT and vertex shader parts). Skinned meshes need a skinned program, rigid meshes a rigid one.
* **Animations → targets.** The nodes of a `.mtn2` are bone hashes, those of a `.mtm2` are material hashes, those of a `.imm2` are texture projection hashes (the `.txp` files tell which material and UV set each one moves). A split (`.mtninf`...) names its animation by hash.
* **Cameras.** `CMR.bin` lists the camera cuts by hash, in the order they play. Each `.cmr2` carries its own hash.
* **Packages.** A `.pck` holds whole archives (`whs0001_ef1.xc`, `whs0001_cam.xv`...), each with its own RES.bin. Address one as `whs0001.pck/whs0001_ef1.xc` in `archive_edit` and the other tools: the package is packed again around it.

## Versions

* **V1** (Inazuma Eleven GO, engine `IE4`): `XRES` RES.bin, `ATRC00` / `XATR` render states, `XCMB` combiners, V1 animations and cameras.
* **V2** (every other engine: Chrono Stone, Galaxy, the Layton and Yo-kai Watch games, Snack World): `RES` RES.bin with typed tables, `ATRC01`, `CMBC00`, V2 animations and cameras.
* **V3** animations (`.mtn3`, `.imm3`, `.mtm3`): read only.

An edited file keeps its own version. A file created from scratch is written in the version of the archive (`archive.file_version`: from RES.bin, else from the project's engine).

## What can be changed

* **Local changes** (supported): the content of an existing file. Move vertices, delete triangles, recolor or resize a texture, change a render state, a lighting color, an outline, a split, an animation key, a camera key, the camera order.
* **Structural changes** (supported for meshes, textures and materials): a new, renamed or removed mesh, texture or material, a texture bound to a material's unit, a sampler. The structural methods of `archive` (`duplicate_mesh`, `rename_mesh`, `remove_mesh`, `add_texture`, `bind_texture`, `set_sampler`, `duplicate_material`, `assign_material`...) and the operations `mesh_duplicate`, `mesh_rename`, `mesh_remove`, `texture_add`, `material_duplicate`, `material_assign` change the file, RES.bin and the numbering together (see `formats/res`). Bones, animations, splits, properties and cameras have none: their tables can be changed by hand (`archive.res.add_entry`...) with their files. Files added, removed or renamed as bytes (`archive.add`, `remove`, `rename`) are not registered: `validate` refuses an archive whose RES.bin does not match its files.
* **Read only**: `.mbn`, V3 animations, the render library of RES.bin. Formats the library does not decode (`.lgt`, `SKY.bin`...) are bytes only (`archive.raw` / `set_raw`).
