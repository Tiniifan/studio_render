# studio_render: guide for agents

Start here: what studio_render is, its vocabulary, its coordinate systems, the typical workflows, how to check your work, and the error codes.

studio_render draws the 3D files of Level-5 3DS games (Inazuma Eleven GO, Yo-kai Watch, Professor Layton...) as the games draw them: models, skeletons, animations, cameras, effects. It lays them out on a timeline with pictures and texts to make previews (of special techniques, "hissatsu") exported as videos. Every action of its window is an operation you can call: an MCP tool (`player_seek`) or a console command (`studio_render_cli player seek`). The reference of every operation is `docs_read("operations")`; the console is described in `docs_read("console")`, the renderer in `docs_read("rendering")`.

## Vocabulary

* **Project** (`.srp`): what is open: the assets, the custom objects, the animations bound, the timeline, the engine. One project at a time per window or session. `project_info`, `project_new`, `project_open`, `project_save`, `project_close`. A project never saved has `path: null` ("untitled"); `unsaved_changes` tells whether closing it would lose work.
* **Asset**: a file of the project, or something made in it. Kinds: `model`, `skeleton` (archives with meshes and bones: `.xc`), `animation` (`.xc` with `.mtn2` / `.imn2` / `.mtm2`), `camera` (`.xv` with camera tracks), `light`, `other`, `package` (`.pck`: a technique's archives packed together), `image` (`.png`...), `text` (made with `text_add`), `squirrel` (scripts `.nut` / `.nutb`), `custom` (a custom object). Every operation designates an asset by its **path**, as `asset_list` gives it: `cp0008a.xc` at the top level, `whs0001.pck/whs0001_aa1.xc` inside a package, a custom object by its name. Most operations also accept a name that only one asset has (`AMBIGUOUS_ASSET` lists the candidates otherwise).
* **Package** (`.pck`): an archive of archives. Its archives are assets too (children of the package); importing a package binds its animations to its models by itself.
* **Custom object**: several top level models drawn together as one object (a character's head, body and studs) and animated by one animation. `custom_create(name, members)`, then `animation_bind(animation, custom)`.
* **Binding**: an animation drives a target (a custom object, or an archive with an armature). A target has at most one animation; `animation_bind`, `animation_unbind`, `animation_set`. `BIND_FAILED` means the animation has no bone the target has.
* **Layer**: a picture or a text in the **timeline**: it is drawn over the scene from its `start` frame for `duration` frames, at `x, y, width, height` on the 3DS screen. Layers are drawn in order: index 0 first, under the others. `layer_*`.
* **Split**: a named part of the scene played by its archives or its script (`start`/`end` frames), such as the success and failure endings of a technique. `player_seek(split=...)`, `layer_align_to_cut(split_name=...)`.
* **Cut** (camera cut): one game camera of the scene in the order it plays; a template script orders its cuts. `camera_list_game`, `timeline_get().cuts`.
* **Engine**: the render data of one game (combiners, LUTs, render states, shaders): `IE4`, `IE5`, `IE6`, `PL5`, `PL6`, `PLvsPW`, `YW1`, `YW2`, `YW3`, `YWB1`, `YWB2`, `SW`, and the composite `IE4+IE5` (each archive drawn with the first of the two engines that knows its render programs). An engine is installed from a zip bundled with studio_render (`engine_install`, a job). A project is drawn with one engine (`engine_set`); a new project takes the default engine (`engine_set_default`, `preferences_get`).
* **Template** and **locks**: an official project (`official_projects/HissatsuScene.srp`) opens untitled and holds slots: it only accepts the files of its import rules (`project_info().accepted_imports`; others are `not_taken`), a new file of a rule takes the place of the old one, and some assets are locked: `"locked"` (cannot be removed, replaced or renamed) or `"replace-only"` (can be replaced, not removed). Refused with `LOCKED_ASSET`. Its script plays the objects by **role** (`role_set`: `map`, `gol`, `bal1`...; `atk1` to `atk4` and `def1` to `def4`, the game itself loading at most 3 of each), and `template_set_swapped` switches its slots to the other archives of the package.
* **Success / failure**: a technique plays one of two endings, chosen by the `_success` of its script. `script_set_success(false)` shows the failure; the splits, cuts and objects shown follow. Not saved with the project.
* **Reference script**: the Squirrel script the scene follows (cuts, objects shown or hidden): `asset_set_reference_script`.
* **Map**: the stadium of the scene, one per project (`project_info().map`, `asset_get().map`), labelled with `asset_set_map` (*Asset > Map* in the window; HissatsuScene labels `mv01b01.xc`). Every other mesh is drawn in one queue sorted as the game does (draw priority bucket, rank in the bucket inside its model, order of the model in the project), so an effect archive loaded later no longer covers another whatever their buckets; the map is drawn before that queue, otherwise its meshes queued after the characters cover their outlines.
* **Job**: a long operation (installing an engine, exporting a video, waiting). It reports its progress; `wait=false` returns `{id, status: "running"}` at once, then `job_status`, `job_wait`, `job_cancel`. `engine_set` (`install_if_missing`), `engine_set_default` and `project_open` (`install_engine`) install in a job too: by default they return their usual result (`project_info`) once done; with `wait=false`, or when `timeout` runs out, the install job, whose `result` is that `project_info`. A second call that needs an engine being installed joins the running install. The window keeps answering during an install.

## Coordinates and units

* **Time**: frames at **30 fps**, from 0 to `last_frame` (`player_get`, `timeline_get`). Timecodes are `MM:SS:FF` (`00:01:15` is frame 45). Seeks are kept in `[0, last_frame]`.
* **Screen** (layers): the **3DS top screen, 400×240 pixels, origin at the top left**, x to the right, y down. A layer at `x=0, y=0, width=400, height=240` covers the screen. `layer_place(anchor, scale, margin)` places by an anchor; `scale=1` is one picture pixel per screen pixel. `render_frame` at 800×480 (the default) is the screen at twice its size: layers scale with the image.
* **Scene** (camera): scene units of the archives, y up. Angles in **degrees** (yaw, pitch, fov, roll). The free camera orbits a `target` at a `distance`; `camera_set_pose(location, aim)` places it directly.
* **Colors**: `#RRGGBB`.

## Typical workflows

**Preview of a technique** (the `make_technique_preview` prompt):

1. `project_new(engine="IE4")` (`UNSAVED_CHANGES`: save first or pass `discard_changes` if the user agrees). Check `engine_list`: the engine must be `ready`.
2. `asset_import(paths=[...])`: the models, the animation, the camera archive, or a `.pck`. Read `added`, `not_taken`, `failed`.
3. `asset_list`: the paths. For a character in several models: `custom_create("player", [head, body])`, then `animation_bind(animation_path, "player")`.
4. `camera_set_mode("game")`: the cameras of the archives. `player_seek`, `player_play(until_frame=...)` to look at a moment (the user sees it in the window).
5. `text_add("Ocean Birth", add_to_timeline=true)`, then `layer_place(asset_path, "bottom", margin=12)` and `layer_align_to_cut(asset_path, cut_index=1)`.
6. Check with `render_contact_sheet` / `render_frame`. Fix, check again.
7. `project_save(path)`, `render_export_mp4(path)`. `render_export_mp4(start=40, end=99)` writes only frames 40 to 99 (both included); without `path` the video goes to a new temporary file whose path is in the job result.

**Open a template**: `project_open("…/HissatsuScene.srp")` opens untitled; `asset_import` a technique's `.pck` and its script: they fill its slots. `script_set_success`, `template_set_swapped`, `role_set`.

**Retime layers on the cuts** (the `retime_layers` prompt): `timeline_get` → `layer_align_to_cut` per layer → `layer_order` → check.

**Export an asset to another program** (Blender, Maya, an image viewer): `asset_formats(path)` lists what it converts to (`dae`/`fbx`/`obj` for a model or a custom object, `dae`/`fbx` for a skeleton, `png` for a picture, a text or an image archive); `asset_export(path, dest, format)` writes it, the textures as `.png` next to the file, and returns every file written (`dest` omitted: a new temporary folder). Files are Y up, 1 unit = 1 m; no animation or camera is exported. `asset_export_native(path, dest)` writes the Level-5 file itself (with its edits). `asset_export_many(paths | kind | all, dest_dir, only_modified, format)` exports several assets into one folder (natively, or converted with `format`); assets that cannot be exported are listed in `skipped`.

**Export files and data**: `archive_export_file(asset_path, file)` writes one file of an archive as stored (`.prm`, `.xi`, `.mtn2`...), `archive_extract(asset_path)` all of them; `texture_export(asset_path, texture)` writes a texture as `.png`; `camera_export(asset_path)` and `animation_export(asset_path)` write the cameras and animations of an archive decoded as JSON (keys per track), readable with any JSON tool. **For the game**: after edits, `project_export_package(dest_dir)` writes every changed game file (an edited archive of a `.pck`: the whole `.pck`) ready to copy over the same files of a game dump, with `manifest.json` (SHA-256 before and after, the files changed inside each archive). Every export writes outside the project: without `dest` / `dest_dir` it goes to a new temporary folder (in the result), and an existing file is never replaced unless `overwrite=true` (`FILE_EXISTS`).

**Edit the files of an archive** (meshes, textures, materials, animations, cameras...; the `edit_mesh_geometry` and `debug_material` prompts): read `docs_read("editing")`, and `docs_read("formats")` for what each file of an archive holds and how the files reference each other, then the page of the format you change before writing the script (`formats/xmpr` meshes, `formats/imgc` textures, `formats/atr` / `formats/mtr` materials, `formats/animation`, `formats/xcma` cameras, `formats/compression`...; `docs_list` lists them). Look with `archive_summary` / `mesh_summary` / `texture_get`, then `archive_edit(asset_path, script)` runs a Python script on the archive (`commit=false` for a dry run, `render=true` for an image after). The change is validated, drawn at once, saved with the project; `asset_undo` takes it back. Check the asset alone with `asset_preview` before and after, with the same `frame` and camera values (the `camera` of the first image's info). **Structure** (a mesh, texture or material added, renamed or removed: RES.bin, the numbering of the files and the cross references kept in step): `mesh_duplicate`, `mesh_rename`, `mesh_remove`, `texture_add` (a PNG, bound to a material's texture unit with its sampler), `material_duplicate`, `material_assign`, or in a script `archive.duplicate_mesh`, `archive.add_texture`, `archive.duplicate_material`... (`docs_read("formats/res")`). Validation refuses an archive whose RES.bin no longer matches its files.

## Checking your work

* `render_frame(frame, width, height, camera)` returns a **PNG of a frame drawn off screen**: it never moves the user's view. Look at it after each change that should show. `camera="game"` draws the game camera even when the window is on the free camera.
* `render_contact_sheet(step=15)` draws many frames in one image: the fastest way to check a whole animation or the timing of layers.
* A frame outside `[0, last_frame]` (`player_get`) is drawn as the nearest frame: `render_frame` and `render_contact_sheet` then add `warnings` to their info (for example frame 60 of a scene of one frame draws frame 0). Read it: the image is not the moment you asked for.
* A material that draws wrong: `render_material_inspect(asset_path, mesh)` shows what the renderer decided for that mesh; see `docs_read("rendering")`.
* `asset_preview(path)`: **one asset alone** (a model or a custom object), as *Asset > Open* shows it in the window: its parts with meshes, playing its own animation, framed by a camera of its own; the project, the player and the user's view do not change. `asset_preview_info(path)` lists what it can play: the animation bound to it (`animation`), its `last_frame`, the `splits` of its animation (`split="02"` plays one alone, from frame 0) and the animation archives of the project that can be played instead (`animation=path`, without binding it). The camera frames the object from the front by default (`framing="clip"`: the same view for every frame, framed where the most meshes are drawn; `"frame"`: framed on each frame); `yaw`, `pitch`, `distance`, `target`, `fov` replace a part of it, and the info gives the camera used, to draw the same view again after a change. `follow` keeps the target on an object an animation moves. `asset_preview_sheet` and `asset_preview_video` draw a frame range of it (`start` / `end` outside the animation are clamped with `warnings`). Images, scripts, texts, cameras and animations without meshes are refused with `NOTHING_TO_RENDER`.
* `asset_thumbnail(path)`: the card of one asset alone.
* Read the state back: `project_info`, `asset_get`, `timeline_get`, `player_get`, `camera_get`, or the resources `studio-render://project`, `://assets`, `://assets/{path}`, `://timeline`, `://player`, `://camera`, `://engines`.
* Operations that change something return the state after the change (the layer, the asset summary, `player_get`...): no need to read it again.

## GUI or console

* **In the window** (`gui/main.py --mcp`, *Options > MCP server* in the window, or the console's `--attach`): the user sees every change at once and can work at the same time; the player plays in real time (`player_play(until_frame)` waits for the frame), dialogs may make an operation wait. Prefer it when the user wants to watch. The window shows that an agent is connected and a short notice for each change an agent makes (a burst of changes in one notice). `preferences_set` keys `mcp_enabled` / `mcp_port` choose whether the window serves agents when it starts and on which port; they never stop the server an agent talks through. `studio_render_cli mcp` (stdio) reaches that window when it serves, and runs without a window otherwise: the configuration to give an MCP client.
* **In a session or the console** (`studio_render_cli session start`, `--session NAME`, `--project FILE.srp`, `gui/main.py --mcp-headless`): no window, the same operations; the player runs on a virtual clock (`player_play(until_frame)` plays the frames at once, `player_advance(seconds)` moves a playback), renders use an OpenGL context of their own. See `docs_read("console")`.

## Errors

Every refusal is `{code, message, details}`: the `code` is stable, the `message` is for people, the `details` say what to pass to go on (the engine to install, the candidates of an ambiguous name, the compiler error...). The common codes:

| Code | Meaning, what to do |
|---|---|
| `INVALID_ARGUMENT` | A parameter is wrong (`details.errors`: parameter, problem). |
| `UNKNOWN_OPERATION`, `UNKNOWN_RESOURCE`, `UNKNOWN_PROMPT`, `DOC_NOT_FOUND` | No such name. |
| `UNSAVED_CHANGES` | The project has changes: `project_save`, or `discard_changes=true` if the user agrees. |
| `PATH_REQUIRED`, `FILE_EXISTS`, `FILE_NOT_FOUND`, `SAVE_FAILED` | Saving / writing a file. |
| `PROJECT_INVALID`, `PROJECT_VERSION`, `OPEN_FAILED` | The `.srp` cannot be opened. |
| `ENGINE_UNKNOWN`, `ENGINE_NOT_INSTALLED`, `ENGINE_MISSING`, `ENGINE_INSTALL_FAILED`, `NO_UPDATE` | Engines: install with `engine_install` or `install_engine` / `install_if_missing`; `ENGINE_MISSING`: its zip is not there. |
| `ASSET_NOT_FOUND`, `AMBIGUOUS_ASSET` | Give an asset path from `asset_list` (`details.candidates`). |
| `LOCKED_ASSET`, `NOT_TAKEN`, `REPLACE_REFUSED` | The template refuses it. |
| `IMPORT_REFUSED` | `studio_render_cli headless`: a file was not taken by the project (its `import` line lists it in `not_taken`, `refused` or `failed`). |
| `INVALID_NAME`, `ASSET_EXISTS`, `NOT_EXPORTABLE`, `NO_THUMBNAIL`, `UNSUPPORTED_FILE`, `READ_FAILED`, `SCRIPTS_DISABLED` | Assets. |
| `NOTHING_TO_RENDER` | `asset_preview*`: the asset has nothing to draw on its own (an image, a script, a text, a camera, an animation or skeleton without meshes): preview a model or a custom object (`details.kind`). |
| `NOT_AN_ARCHIVE`, `EDIT_FAILED`, `VALIDATION_FAILED`, `NOTHING_TO_UNDO` | Archive editing (`archive_edit`, `texture_set`, the structural edits): `EDIT_FAILED` is a change the library refuses (no such mesh, texture or material, a name already taken, RES.bin that does not number the files one for one: the message says which); `VALIDATION_FAILED` an archive that would be inconsistent or unreadable (`details.validation.errors`), nothing changed. |
| `FORMAT_NOT_SUPPORTED` | `asset_export`: the asset has no such format (`details.supported`, or `asset_formats`). |
| `NOTHING_MODIFIED` | `project_export_package`: no archive was edited since the project was opened. |
| `RESOURCE_NOT_FOUND`, `MESH_NOT_FOUND`, `NOT_A_MODEL` | Render introspection: no such engine resource (`details.available`) or mesh (`details.meshes`). `NOT_A_MODEL` from `asset_set_map` too: label an archive with meshes. |
| `NOT_A_PICTURE`, `NOT_IN_TIMELINE`, `CUT_NOT_FOUND`, `SPLIT_NOT_FOUND` | Layers: `layer_add` first; cuts and splits from `timeline_get` (the splits of one asset from `asset_preview_info`, `details.available`). |
| `FONT_UNKNOWN`, `TEXT_NOT_DRAWABLE`, `NOT_A_TEXT` | Texts: `text_fonts`, `text_check`. |
| `NOT_GROUPABLE`, `NOT_A_CUSTOM`, `NOT_ANIMATABLE`, `NOT_AN_ANIMATION`, `BIND_FAILED`, `NOT_BOUND`, `NO_TEMPLATE` | Custom objects and bindings (`NOT_AN_ANIMATION` from `asset_preview*`: `details.animations` lists what can be played). |
| `NOT_A_SCRIPT`, `SCRIPT_ERROR`, `SCRIPT_READ_ONLY`, `WRITE_FAILED`, `UNSUPPORTED_PLATFORM`, `TOOLS_MISSING` | Squirrel scripts (`SCRIPT_ERROR`: `details.error` is the compiler message). |
| `RENDER_FAILED`, `EXPORT_FAILED` | Drawing failed (see the message). |
| `JOB_NOT_FOUND`, `JOB_FAILED`, `CANCELLED` | Jobs (`details.job`). |
| `INTERNAL_ERROR` | A bug: `details.traceback`. Report it. |
