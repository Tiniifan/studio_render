# Contributing to studio_render: every feature reaches agents

studio_render is used three ways: by a person in the window, by an AI agent through MCP (the window over HTTP, or a
process without a window over stdio), and from a shell with the console (`console/cli.py`, `studio_render_cli.exe` once
built). All three run **the same code**: a feature that only exists in the window is a bug. This document is the
procedure that keeps them together; `tests/test_mcp_coverage.py` checks it and points here when it fails.

## Architecture in short

| Part | Where | Role |
|---|---|---|
| Controller | `core/controller.py` (`StudioController`), `core/player.py` (`PlayerState`, `CameraState`), `core/render_info.py` | All the logic of the app, **without Qt**: project, assets, engines, layers, texts, custom objects, scripts, archive editing, renders, exports, jobs. Refusals are `ControllerError(code, message, **details)`; changes are announced on signals (`assets_changed`, `layers_changed`, `frame_changed`...). |
| Window | `gui/viewer.py` (`MainWindow`), `gui/asset_windows.py`, `gui/text_dialog.py` | Widgets, dialogs and gestures. It asks the user, calls the controller and redraws when the controller's signals say so. |
| Operations | `ops/<domain>.py`, `ops/registry.py`, `ops/runner.py` | One function per operation (`@operation("domain.verb")`), typed parameters and an AI-oriented docstring. Also `@resource` (read-only state at a URI) and `@prompt` (recipes). The single source of the MCP tools and of the console commands. |
| MCP server | `studio_mcp/server.py`, `studio_mcp/__init__.py`, `studio_mcp/window.py`, `studio_mcp/qt.py`, `studio_mcp/dispatch.py` | Turns the registry into MCP tools, resources and prompts; every call runs on the owner thread of the controller (the Qt thread in the window). `window.py`: the window's server started / stopped live (Options > MCP server), its clients, the toasts of agent changes, the client configuration. |
| Console | `console/cli.py`, `studio_mcp/instances.py`, `core/app_paths.py` | Turns the registry into `domain verb --param` commands; targets (`--project`, `--session`, `--attach`), sessions, `--json`, exit codes. |
| Editing library | `edit/` | Qt-free decode / save of the Level-5 formats on a copy of an archive (`ArchiveEdit`), `validate`, `summary`; used by `archive.edit` and the typed editing operations. |
| Export | `export/` | Asset export per format (native, `.obj`, `.dae`, `.fbx`, `.png`...), called through the controller. |
| Docs for agents | `studio_mcp/docs/*.md`, `studio_mcp/docs/formats/*.md`, `edit/guide.md` | Served by `docs.list` / `docs.read`; `operations` and `editing` are generated from docstrings. |
| Coverage matrix | `studio_mcp/coverage.toml` | Every controller method and every user action of the window → the operation(s) exposing it, or a justified exclusion. |

**Rule: no app logic in `MainWindow` that does not go through `StudioController`.** The window may ask questions
(file dialogs, confirmations), show results and keep purely visual state (panel visibility, selection, zoom of the
timeline). Anything that changes the project, the player, the camera, the preferences or a file goes through a
controller method, so that an operation can call the same method.

`studio_eleven/` is a copy of an upstream library: never edit it in this repository.

## Mandatory checklist for any feature or change

Copy this list into your task plan and tick every item (write "n/a" with a reason when one does not apply).

1. **Controller first.** The logic goes in `StudioController` (or a Qt-free service it calls: `edit/`, `export/`,
   `core/render_info.py`, `core/player.py`). No widget, no dialog, no `QtWidgets` import. What the user chooses in a dialog is
   a **parameter**; a refusal is a `ControllerError` with a stable `code` (UPPER_SNAKE) and `details` that say how to
   go on. A long task runs as a controller job (`self.jobs.run(...)`) and returns `job.to_json()`.
2. **The UI calls it.** The window calls that method and refreshes from the controller's signals (not from the
   method's return value alone), so that a change made by an agent redraws the window too.
3. **An operation.** Declare (or extend) `domain.verb` in `ops/<domain>.py` (a new domain: a new module listed in
   `ops/__init__.py` `MODULES`). Typed parameters (`Literal`, `list[float]`, `str | None`...), and a docstring for an
   AI reader: what it does, units (frames at 30 fps, pixels of the 400x240 screen, degrees...), bounds, side effects
   (saves? redraws? replaces an asset?), the error codes, and an `Args:` section documenting **every** parameter.
   Flags: `mutates=True` when it changes anything, `long=True` (with `wait: bool = True` and `timeout`) when it
   returns a job, `standalone=True` when it does not need a project. The MCP tool (`domain_verb`) and the console
   command (`domain verb`) are generated: check both:
   * `python console/cli.py <domain> <verb> --help`, and a real call with `--json` (look at the exit code);
   * an MCP client: MCP Inspector, or `tests/test_mcp_server.py`-style calls.
4. **Readable state.** If the feature adds state a user can see, expose it in the right resource / getter
   (`studio-render://project`, `://assets`, `://timeline`, `://player`, `://camera`, `://engines`; `project.info`,
   `player.get`, `camera.get`, `timeline.get`, `asset.get`...).
5. **A studio_eleven format touched.** Decode / save in `edit/` (with the addon's preparation when its writer needs
   one), a round-trip test (decode → encode → decode gives the same object) in `tests/test_edit.py`, an entry in the
   `[formats]` table of `studio_mcp/coverage.toml`, and the public format page in `studio_mcp/docs/formats/`
   (listed in `formats.md`, with runnable examples). Changing what studio_eleven reads or writes is done upstream,
   not here.
6. **Docs.** `studio_mcp/docs/guide.md` (vocabulary, workflow, the error table when a code is new), the topic it
   belongs to (`console.md`, `rendering.md`, `edit/guide.md`...), and a prompt in `ops/prompts.py` when the feature
   is a multi-step recipe.
7. **Tests.**
   * the controller method (`tests/test_controller.py`, `test_editing.py`, `test_player.py`...);
   * the operation through `ops.invoke` in `tests/test_operations.py` (`test_every_operation_is_called` fails for an
     operation never called there);
   * the console (`tests/test_cli.py`: `--json` output and exit code).
8. **Coverage matrix.** Update `studio_mcp/coverage.toml`: the new controller methods, and every new menu entry,
   context-menu entry, button, shortcut, gesture or dialog → operation(s), or an exclusion with its reason (the
   categories and the form of the keys are explained at the top of the file; the test prints the exact key of what
   it found without an entry). A new writable format goes in its `[formats]` table.
9. **README** when the change is visible to users (a menu, a shortcut, a console command, a format).

`python -m pytest tests/test_mcp_coverage.py` checks items 3 and 8 (and the format half of 5) automatically.

## Conventions

* **Operation names**: `domain.verb`, lower case, `[a-z][a-z0-9_]*` words. Getters are `*.get` / `*.list` /
  `*.summary`, setters `*.set` / `*.set_<thing>`. MCP tool = `.` → `_` (`layer.align_to_cut` → `layer_align_to_cut`),
  console = words with `-` for `_` (`layer align-to-cut`, the `_` spelling also works).
* **Reserved console names.** Domains must not be `help`, `session`, `shell`, `run`, `mcp`, `headless` (the console's
  built-in commands). Parameters must not be named `project`, `session`, `attach`, `window`, `dry_run`, `save_as`, `json`,
  `human`, `args`, `install_project_engine`, nor `out` on an operation returning an `Image` (the console's own
  options; `cli.build_parser` raises `ValueError` on a collision).
* **Parameters**: the first parameter is also positional in the console when it is a `str` (or `str | None`). Lists
  are space-separated values in the console (`--location 0 -10 50`). Assets are designated by their **path**
  (`asset.list`); a path is resolved by `StudioController.find`.
* **Results**: a dict (preferred: structured content in MCP, one JSON object in the console), a list / number /
  string, an `ops.Image` (PNG bytes; the console gets `--out`), or a `Pending` for a result reached later.
* **Errors**: `ControllerError(CODE, message, **details)` → `{code, message, details}` everywhere (MCP tool error,
  console stderr with exit code 3, or 4 / 5 for engines / unsaved changes). Reuse the codes of the table in `studio_mcp/docs/guide.md`; add a new code there.
  Never let an unexpected exception carry the refusal: it becomes `INTERNAL_ERROR`.
* **Files written by an operation**: a destination parameter that may be omitted (then a new temporary folder or file,
  returned in the result), `FILE_EXISTS` unless `overwrite`, `INVALID_ARGUMENT` for a missing parent folder.
* **Files read at run time** (documents, data): find them with `app_paths.data_path(...)` and list them in
  `DATA_FOLDERS` / `DATA_FILES` of `tools/build_exe.py`, so that the built `studio_render.exe` and
  `studio_render_cli.exe` find them in `_internal`. A command that starts studio_render again uses
  `app_paths.cli_command()` / `app_paths.window_command()` (the exes once built).
* **Docs: forbidden content.** The docs, the docstrings (they generate the `operations` and `editing` topics) and every
  tracked file are public. Never write: code addresses (hex literals of 6+ digits), names of game or disassembled
  functions (`sub_…`, `FUN_…`), names of reverse-engineering tools, disassembly or pseudo-code, private research
  notes or anything copied from them, game dump folder names, paths of a developer's machine (drive letters, user
  folders, temporary folders, names of private repositories). Use relative placeholders such as
  `path/to/whs0096.pck`. `tests/test_docs.py` and `tests/test_no_personal_paths.py` enforce it.

## Running things

```powershell
# Tests (game data comes from tests/fixtures.local.toml, see tests/README.md; tests needing it are skipped without)
python -m pytest
python -m pytest tests/test_mcp_coverage.py

# The MCP server without a window, on stdin/stdout (what an MCP client launches)
python gui/main.py --mcp-headless
python console/cli.py mcp --headless

# The window with its MCP server (HTTP on 127.0.0.1, the token in the instance file); the console attaches to it
python gui/main.py --mcp
python console/cli.py --attach project info

# A console session: a process without a window that keeps a project in memory
python console/cli.py session start --project path/to/a.srp --name demo
python console/cli.py --session demo player seek --frame 30 --json
python console/cli.py --session demo render frame --out frame.png
python console/cli.py session stop demo
python console/cli.py help --json

# MCP Inspector (Node.js) on the server without a window
npx @modelcontextprotocol/inspector python gui/main.py --mcp-headless
```
