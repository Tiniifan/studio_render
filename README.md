# studio_render

Standalone (OpenGL) viewer for Level-5 3DS files: models, characters, effects and techniques
(`.xc`, `.xv`, `.xk`, `.pck`). It renders models like StudioRender, the rendering engine of
[Studio Eleven](https://github.com/Tiniifan/studio_eleven), **without Blender**.

## What is studio_render?

studio_render reuses Studio Eleven's rendering code (StudioRender) but runs it standalone, so you can
preview Level-5 3DS files without opening Blender.

**Supported files:**

* `.xc`, `.xv`, `.xk`, `.pck` — models and archives
* `.nut`, `.nutb` — Squirrel scripts

To use a different copy of studio_eleven (e.g. the addon installed in Blender), set the
`STUDIO_ELEVEN` environment variable to its path.

## Installation

Python 3.10 or newer, OpenGL 3.3 graphics card.

```powershell
pip install -r requirements.txt
.\studio_render.bat
```

`studio_render.bat` starts the window (the same as `python gui\main.py`); files dropped on it are opened. The
release (`studio_render.zip`) needs no Python: `studio_render.exe` is the window, `studio_render_cli.exe` the console.

The sources are sorted in folders: `core/` (projects, archives, scenes, rendering, the controller, without Qt),
`gui/` (the window), `console/` (the console and its headless renders), `ops/` (the operations shared by the console
and MCP), `studio_mcp/` (the MCP server), `edit/` (archive editing), `export/` (`.dae`, `.fbx`, `.obj`, `.png`).

On first launch, a window asks you to choose a default engine (the rendering data for a specific game).
It is installed automatically and stored in `studio_render.ini`. Subsequent launches create projects in
that engine; *Options > Default engine* changes it.

## Usage

The interface: assets on the left, player in the center, timeline at the bottom (*View > Timeline*).

### Assets

Import files with *+ Import* or drag-and-drop them onto the window. A model shows its render; other types
(skeleton, animation, cameras, light, images, script) show their icon.

* Right-click: *Rename* (`F2`), *Replace…* (another file takes its place), *Remove* (`Del`).
* Right-click a model > *Map*: labels it as the stadium, drawn before the other models (only one map per
  project: labelling another asset moves the label). Without it, the meshes of a stadium queued after the
  characters can cover their outlines.
* Double-click: open the asset alone (a model or a custom object, with its own animations), the script editor or the
  image. The window of a model can also play another animation archive of the project, or one split of its animation;
  agents render the same view with `asset preview` / `asset_preview`.

### Images and texts

* *+ Import* also takes images: `.xi` (Level-5), `.png`, `.jpg` / `.jpeg`. Their card shows the image.
* *+ Add text*: a text drawn with a font of the game (for now the *Waza Font* of the technique names, dumped
  from Skill_Creator into `waza_font.py` and `fonts/waza_font.png`, with the accented letters and symbols of
  its atlas that Skill_Creator's table left out), in the color of a color wheel. A text is
  its own kind of asset (`.text`): double-click it (or right-click > *Edit text…*) to change its text, font
  or color. Characters missing from the font are not drawn (the window lists them).
* Right-click an image or a text > *Add to the timeline* / *Remove from the timeline*, or drag its card onto
  the timeline (it starts at the frame under the mouse).
* In the timeline: drag a clip to move it, drag one of its ends to change its duration; the eye hides it;
  right-click: *Bring forward*, *Send backward*, *Native size, centred*, *Remove from the timeline* (`Del`).
* In the player: click an image to select it, drag it to move it, drag a corner to resize it (`Shift`: free
  proportions). The images are in the screenshots and the `.mp4` export.

### Custom objects

Select multiple models (`Ctrl`+click, `Shift`+click, `Ctrl+A`), then *Group as custom object…*
(bar at the bottom of the panel, right-click or `Ctrl+G`) and name it. Head + body + cleats become a
single object without copying files. The same file can be used by several objects.

### Animations

Drag an animation onto an object (or the object onto the animation) to bind them. Right-click the
object > *Animation*, or the animation > *Animate*.

The eyes and mouth of an IE5 / IE6 head (Chrono Stone, Galaxy) take their colours from a second texture
projection that GO animations do not move: when no animation moves it, the preview moves it with the first
one, so a GO technique can blink and speak with these heads.

### Player

* *Game camera* (cameras from the `.xv` archive) or *Free*. A camera file has no far plane: the game cameras of
  Inazuma Eleven GO (IE4) draw up to 6000 units as the game does, those of the other engines up to 10000.
* Mouse wheel: zoom. Left click: rotate. Right click: pan.
* Playback: `Space`, `←` `→`, `J` / `L` (−10 s / +10 s), `Home` / `End`. Speed 0.25× to 2×.
* The camera button captures the view (*Options > Screenshot*).
* *Success* / *Failure* (player bar): the value of `_success` passed to the technique script.

### Engines

The *Engine* menu switches the rendering engine (IE4, IE5, etc.) for the whole project.
*Options > Default engine* sets the engine for new projects. An engine that is not installed yet is installed
from its zip when chosen, behind a progress dialog; the window keeps drawing meanwhile, also when an agent asks for
the install.

**IE4+IE5 · Inazuma Eleven Go Extended** is a dual engine: each archive is rendered in IE4 if IE4
knows all its render programs, otherwise IE5. This is used for Miximax heads (RGB mask + palette), so
they keep their colors. In a custom object, the body skin takes the skin color of the head.

### Custom shaders

The render programs an archive holds itself are drawn as in the game: their combiner (`NNN.cmb`, or a combiner of
the game) and their vertex program (`SHDnnn.shdc`, a PICA200 binary translated to GLSL by studio_eleven's
`rendering/studio_render/vertex_binary.py`).

The combiners work as on the 3DS: the textures are filtered and combined on their stored 8 bit values (no colour
space conversion), and the third UV set of the meshes (`atr_tx2`, used by `#FIX_MDL`, `#FIX_IMG_T2M1` and the
programs of the archives) reaches the vertex stage.

As in the game, a mesh whose render program uses a vertex program of the other kind is not drawn: a skinned mesh
under `#FIX_MDL` / `#FIX_SPR`, or a rigid mesh (no weights, or a single bind) under `#FIX_MDS`. Each one is printed
in the console with its program.

### Archive cache

Archives are read once, in worker processes, then kept in `%LOCALAPPDATA%\studio_render\cache` (1 GB at most, the
least recently used files go first). The cache is dropped when the reading code changes; deleting the folder is safe.

### Projects

*File > New*, *Open…*, *Save*, *Save as…*. A `.srp` file is a zip containing assets, thumbnails and
`project.json`. Dropping a `.srp` onto the window opens it.

*Options > Home project* chooses a `.srp` opened at startup when no file is passed on the command line.

### Templates

A template is an official `.srp` distributed separately. Assets can be:

* **locked** (red padlock): not deletable, replaceable, or renameable;
* **replace-only** (orange padlock): replaceable by a file of the same type, but not removable.

The **TEMPLATE** bar at the bottom of the assets panel only appears in a template project.

### Export

*File > Export > .mp4…* exports all frames at 30 fps in 800×480, with the current camera mode.

Right-click an asset > *Export…* saves it in a common format (`export/`, one module per format):

* a model (an archive with meshes, or a custom object, its parts on one skeleton): `.dae` (Collada), `.fbx`
  (binary, readable by Blender) or `.obj`; the textures are written as `.png` next to it. `.dae` and `.fbx` hold the
  skeleton with its rest pose and the skin weights, `.obj` only the geometry as drawn at rest;
* a skeleton (nodes without mesh): `.dae` or `.fbx`;
* an image (`.xi`, image archive, `.png`, `.jpg`) or a text: `.png`.

The archives of a package have the entry, the package itself does not. Files are written Y up, 1 unit = 1 m
(Blender turns them Z up on import, like studio_eleven).

## Command line

You can pass files (or a `.srp`) on the command line. `--object NAME=A,B,C` creates a custom object,
`--animate TARGET=ANIMATION` gives it its animation:

```bash
studio_render.bat mv01b01.xc bal00.xc cp0008a.xc uaa0219.xc ssa0219.xc whs0001.pck --object cp0008=cp0008a.xc,uaa0219.xc,ssa0219.xc --animate cp0008=whs0001_aa1.xc --animate bal00.xc=whs0001_bl1.xc
```

Headless screenshot (for tests):

```bash
studio_render.bat cp0008a.xc uaa0219.xc ssa0114.xc --screenshot cp0008.png --size 500x700 --yaw 20
```

## The console and AI agents

Everything the window does is an operation (`ops/`), reachable two other ways:

* **the console** (`studio_render_cli.exe`, or `python console\cli.py` from the sources): each operation is a shell
  command, for scripts and batch work;
* **MCP**: AI agents (Claude Code, Claude Desktop, Cursor and other MCP clients) call the same operations as tools:
  open projects, import archives, lay out the timeline, edit archives, render frames to check their work and export.

Quick start with Claude Code:

```powershell
claude mcp add studio_render -- C:\path\to\studio_render\studio_render_cli.exe mcp
```

then ask it, for example, "open whs0001.pck in the HissatsuScene template and show me frame 40". With the window open
and *Options > MCP server > Serve this window to AI agents* checked, the agent works in that window and you see each
change; otherwise it works without a window.

### MCP

* **The window**: start it with `--mcp` (`--mcp-port PORT`, 8765 by default), or check *Options > MCP server >
  Serve this window to AI agents* (it then starts with the window). The server listens on 127.0.0.1 only, over
  streamable HTTP, with a bearer token. The user sees every change; "Agent connected" shows in the menu bar and a
  short notice for each change an agent makes.
* **Without a window**: `studio_render_cli.exe mcp` serves on stdin/stdout. When a window serves MCP it talks to
  that window, otherwise it runs without one. This is the command to give a client:

  ```powershell
  claude mcp add studio_render -- path\to\studio_render_cli.exe mcp
  ```

  From the sources, the command is `python C:\path\to\studio_render\console\cli.py mcp`.

*Options > MCP server* also has a **Copy client configuration** button: the JSON for Claude Code, Claude Desktop
or Cursor, with either the stdio command (its path is the one of your installation) or the URL and token of this
window (valid while the window runs). The dialog lists the clients connected.

### The console

`studio_render_cli.exe` (`python console\cli.py` from the sources) runs every operation as a command:

```powershell
studio_render_cli help
studio_render_cli --project path\to\a.srp project info
studio_render_cli session start --project path\to\a.srp --name demo
studio_render_cli --session demo render frame --frame 30 --out frame.png
studio_render_cli --session demo asset preview b000002.xc --frame 30 --out ball.png
studio_render_cli session stop demo
studio_render_cli --attach player seek --frame 30
```

`--project` opens the project for one command and saves it when the command changed it; a **session** keeps a
project open without a window between commands; `--attach` works on the window serving MCP. `--json` gives
machine-readable output.

Archives can also change in structure: a mesh, texture or material added, renamed or removed, with the archive's
`RES.bin` and the numbering of its files kept in step (undone with `asset undo` like any edit):

```powershell
studio_render_cli --attach mesh duplicate b000002.xc --mesh 0 --name ball_copy
studio_render_cli --attach material duplicate b000002.xc --material 0 --name red_mat
studio_render_cli --attach texture add b000002.xc --name red --png-path red.png --material red_mat --slot 0
studio_render_cli --attach material assign b000002.xc --mesh ball_copy --material red_mat
studio_render_cli --attach mesh rename b000002.xc --mesh ball_copy --name ball_red
```

### Renders of a technique without a window

`studio_render_cli.exe headless` (`python console\cli.py headless` from the sources) opens a project, typically the
HissatsuScene template, imports the `.pck` and the `.nut` (or `.nutb`) of a technique with the rules of the template
and its automatic binding, and draws it with the game cameras. The project is never saved, no window opens, and no
engine is installed: a missing engine is an error.

```bash
studio_render_cli.exe headless --capabilities
studio_render_cli.exe headless frames HissatsuScene.srp --frames-dir frames --count 10 --seed 1 whs0001.pck whs0001.nut
studio_render_cli.exe headless frames HissatsuScene.srp --frames-dir frames --frames 0,12,40 --failure-branch --size 400x240 whs0001.pck whs0001.nut
studio_render_cli.exe headless mp4 HissatsuScene.srp --mp4 success.mp4 --failure failure.mp4 whs0001.pck whs0001.nut
```

* `frames` writes `frame_012.png`... in `--frames-dir` (made when missing): `--count N` frames spread over the
  technique (one at random in each of N equal slices, `--seed` fixes the choice) or exactly the `--frames` given.
  The success branch by default, `--failure-branch` for the other one. 400x240 by default (the 3DS top screen).
* `mp4` writes the success branch to `--mp4` and, with `--failure`, the failure branch to that second file (800x480,
  30 fps; existing files are replaced).
* stdout carries only JSON lines, one per step, flushed at each line: `{"step": "import", "result": {...}}`,
  `{"step": "frames", "frames": [3, 17, 30], "last": 84}`, `{"step": "frame", "index": 0, "frame": 3, "path": ...}`,
  `{"step": "progress", "branch": "success", "done": 12, "total": 85}`,
  `{"step": "exported", "branch": "success", "result": {...}}`, `{"step": "error", "code": ..., "message": ...}`.
  `--capabilities` prints `{"headless": 1, "operations": ["frames", "mp4"], "version": ...}`. The logs go to stderr.
* Exit codes: 0 done, 2 usage, 3 refused or failed (a file not taken by the template: `IMPORT_REFUSED`), 4 engine
  not installed, 10 internal error.

### Options

* *Options > MCP server*: serve the window to agents (live, and at the next starts), the port, the clients
  connected, the client configuration, and **Allow scripts**: `archive_edit` runs the Python scripts agents send to
  edit archives. Scripts are plain Python run with your rights: allow them only for agents you trust.
* *Options > Editing*: how the files an edit writes are exported, as in the Blender addon: the **Compression**
  (BEST keeps the smallest method for each block, or NONE, LZ10, HUFFMAN_4, HUFFMAN_8, RLE) and **Best pixel
  format** (a texture takes the lightest pixel format that keeps it). Agents read and change the same settings
  (`preferences get` / `preferences set`), and may override them for one edit.

### More

* [studio_mcp/docs/guide.md](studio_mcp/docs/guide.md): the guide for agents (vocabulary, workflow, errors).
* [studio_mcp/docs/console.md](studio_mcp/docs/console.md): the console (targets, sessions, output, exit codes).
* [studio_mcp/CONTRIBUTING.md](studio_mcp/CONTRIBUTING.md): how a new feature reaches agents and the console.

## Squirrel scripts

Windows tools to convert between `.nut` (source) and `.nutb` (compiled):

* `tools/NutDecompiler/` — `.nutb` to `.nut`
* `tools/SquirrelCompiler/` — `.nut` to `.nutb`

Double-click a script to edit it. *OK* compiles it and writes the original file. If compilation fails,
you can return to the code or abandon changes. *Options > Languages > Squirrel* unchecked refuses and
hides scripts.

## Building the executable

```bat
build_exe.bat
```

Requires PyInstaller (`pip install pyinstaller`). Builds `out\<version>\studio_render\` and
`out\<version>\studio_render.zip` (`build_exe.bat --out FOLDER` builds elsewhere). The folder holds
`studio_render.exe` (the window) and `studio_render_cli.exe` (the console and the MCP server on stdio), which share
their files. The build is a folder, not a single exe, so installed engines and settings are preserved between
launches.
