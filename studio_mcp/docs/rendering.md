# How studio_render draws: StudioRender

How a mesh of a Level-5 archive becomes pixels: render defaults, combiners, lighting and LUTs, ATR render state, shaders, PICA200 vertex programs, and the engines.

The 3DS draws with the PICA200 GPU: a fixed fragment pipeline (texture combiners, fragment lighting with lookup tables) and programmable vertex shaders. studio_render reproduces it with **StudioRender**, the renderer of studio_eleven (`studio_eleven/rendering/studio_render/`, shared with its Blender addon), on OpenGL through moderngl (`core/renderer.py`). The GLSL comes from StudioRender unchanged; `core/renderer.py` only does buffers, textures, uniforms and the GL state. Reading this is not needed to use studio_render: it explains what you see and why an archive may draw differently with another engine.

## The pipeline of one mesh

`renderer.MaterialBinding` decides, for each mesh of an archive, everything it is drawn with:

1. **Render program**: the mesh names a render program by hash. When the archive has its own library of render programs (combiner + vertex program inside the archive), that one is used. Otherwise the engine's **render defaults** (`rendering/render_defaults.py`, the `render_defaults/` folder of the installed engine) give the program of that hash, or the engine's default one. A render default ties a **combiner**, an ATR, LUTs, a vertex program, whether the fragment is lit, whether it is skinned.
   A mesh whose vertex program is of the other kind is not drawn, as in the game: a skinned mesh (weights, no single bind) under `#FIX_MDL` or `#FIX_SPR`, a rigid mesh under `#FIX_MDS`. Only these measured vertex programs are judged (not the `skinned` flag of the render defaults: `#FIX_SIL_VTX` says skinned and the game draws rigid meshes with it). `project_info`, `asset_get` (`not_drawn`) and `render_material_inspect` (`drawn`, `not_drawn`) list them.
2. **Combiner** (`combiner.py`, the `.cmb` format): the stages of the PICA200 texture combiner (up to 6: sources = textures, vertex color, fragment lighting, constant, previous stage; operands; combine functions; scale; buffer), turned into a GLSL fragment program by `combiner.build_program` (ported from the shipped `gls/FRG000.frag` emulation).
3. **Lighting** (`lighting.py`, `.lut`): the fragment lighting of the 3DS: up to 8 lights, the material colors, and the lookup tables D0, D1, FR, RB, RG, RR sampled by NH, VH, NV, LN, SP or CP (256 entries with deltas). Materials without lighting data take the engine's default lighting material (`game_material.py`); the scene ambient comes from the engine (`engines.get_scene_ambient`). `player_set_display(lighting=false)` turns it off.
4. **Render state** (`state.py`, `.atr`): blend factors and equations, depth test and write, alpha test, face culling, color mask. studio_render applies the blend of the ATR exactly (separate RGB and alpha), which Blender could not.
5. **Shaders** (`shaders.py`): the vertex and fragment GLSL sources (from the shipped `gls/VTX*.vert` / `FRG*.frag`), with the combiner program inserted; outlines are drawn by a second pass (`player_set_display(outlines=...)`).
6. **Vertex programs** (`vertex_binary.py`, `.shdc`): a PICA200 vertex shader of the archive (a DVLE) translated to GLSL instruction by instruction (registers v0-v15, c0-c95, outputs to the fragment stage). Meshes are deformed by their armature on the CPU (`core/animation.py`), so bones are the identity there.

Textures are uploaded as they are stored, without colour space conversion: the sampler filters (bilinear, wrap, mipmaps) and the combiner works on the stored 8 bit values, and the frame is blended on them, like the PICA200. Mipmaps follow StudioRender's atlas layout. The vertex stage gets the three UV sets of the mesh (`atr_tx0`..`atr_tx2`); the third one (`uv2`, read by `#FIX_MDL`, `#FIX_IMG_T2M1` and the programs of the archives, often for a noise or a mask on texture unit 2) is read by studio_render itself, see `formats/xmpr`.

## Draw order

The meshes of every visible model go into one queue (`Scene.draw_list`), sorted as the game sorts it: by **bucket** (the low byte of the mesh's draw priority, 0 to 63; a mesh of bucket 64 or more is never drawn), then by **rank in the bucket** inside its model (file order), then by **order of the model** in the project. An archive loaded after another therefore does not cover it when its buckets are lower: the meshes of `whs0001_ef3.xc` in bucket 38 are drawn before those of `whs0001_ef2.xc` in bucket 42. The outlines of a model are drawn right before its first mesh in the queue; they write no depth, so a mesh drawn after them covers them where it is behind. That is why the **map** (`asset_set_map`, one per project: the stadium) is drawn before the queue: its meshes would otherwise be queued after the characters and cover their outlines.

## Debugging a material

Read-only operations show what StudioRender draws with. Start from the mesh that looks wrong:

1. `mesh_summary(asset_path)` lists the meshes (name, material, render program hash).
2. `render_material_inspect(asset_path, mesh)` returns every decision of `MaterialBinding` for that mesh:
   * `drawing_engine`: the engine it is drawn with (for `IE4+IE5`, the one that knows all the archive's render programs);
   * `render_program`: its hash and `source`: `"archive"` when the archive's render library has it, `"engine"` otherwise, with the `render_default` used and `render_default_matched` (false: the engine has no render default of that hash and the mesh is drawn with the engine's default one, a common cause of a wrong look with another engine);
   * `program` and `combiner_glsl`: the combiner stages turned into GLSL (texture units read, sources, palette channels, lighting);
   * `textures`: per texture unit the texture, its mode, size, sampler, whether the combiner samples it and whether mipmaps are used;
   * `palette`: the mask colors of a Miximax head (null for other meshes);
   * `state`: the resolved render state (blend, depth, alpha test, cull, color mask), `material_detail.atr`: the fields the material's `.atr` sets (null: the engine default applies);
   * `lighting`: on or off, the light, the scene ambient, the lighting material (the archive's `.mtr` or the engine's default material) and its tables;
   * `vertex_kind` (`"archive"`: the vertex stage translated from the archive's shader binary, `"studio_render"`: StudioRender's), `vertex_source`, `fragment_source` and `compile` (`ok`, the vertex stage used, the compiler errors).
3. Follow what it names: `render_default_get(hash=...)`, `render_combiner_get(name=...)` (or `asset_path` + `file` for a `.cmb` of the archive), `render_atr_get` (an engine preset, or the `.atr` of a material: `asset_path` + `file` = the `.atr` or the material name), `render_lut_get`, `render_vertex_program_get` (an engine program, or `asset_path` + `shdc` for a vertex shader binary of the archive, with its translated GLSL and `glsl_error` when an instruction cannot be translated), `render_gls_get` (the shipped GLSL of the engine), `render_engine_resources` (the names of everything an engine has), `render_lighting_get`.
4. Compare with another engine: `render_material_inspect` follows the project's engine; `engine_set` then inspect again, or call `render_default_get(engine_id=..., hash=...)` directly.
5. To change the look, edit the files of the archive (its `.atr`, `.mtr`, `.cmb`, `.lut`, `.shdc`) with `archive_edit` (`docs_read("formats/atr")`...), then inspect and `render_frame` again. The engine data stay read only.

Typical findings: a texture unit the combiner reads but the material does not bind (drawn white), blending disabled or an alpha test on a transparent material, a render program hash the engine does not know, a vertex stage of the archive that does not compile (the mesh is then drawn with StudioRender's vertex stage).

## Engines

An **engine** is the render data of one game, installed from a zip bundled in `studio_eleven/rendering/games/` into a folder of that name: `engine.json`, `render_defaults/`, `combiners/`, `atr/`, `luts/`, `gls/`, `vertex_programs.json`. The same archive can look different with another engine because its render program hashes resolve to other render defaults. `engine_list` gives their state and versions; `engine_updates` / `engine_update` follow a newer bundled zip. The data of installed engines are read only for studio_render (shared by every project, replaced at each update).

The **composite engine** `IE4+IE5` (Inazuma Eleven GO Extended) draws each archive with the first of its two engines that knows every render program of that archive (`eleven.drawing_engine`), so IE4 and IE5 archives can share one scene.

## Renders without a window

`render_frame`, `render_contact_sheet`, `asset_thumbnail`, `render_export_mp4` (a frame range with `start` / `end`) and the previews of one asset alone (`asset_preview`, `asset_preview_sheet`, `asset_preview_video`: a scene of their own holding that asset, as the window's *Asset > Open*) draw in an OpenGL context of their own (`core/offscreen.py`), with the same pipeline as the window, from a copy of the camera: they never move the user's view. `antialias` (MSAA) is on for them; `gui/main.py --screenshot` draws without it.
