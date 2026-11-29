# The console: studio_render_cli

Every operation as a shell command (python console/cli.py ..., studio_render_cli.exe once built): targets, sessions, output, exit codes, examples.

The console runs the same operations as the MCP server, one command per operation: the tool `layer_update` is the command `layer update` (`-` for `_` in the words, `layer align-to-cut`; the `_` spelling works too). `studio_render_cli help` lists the commands, `help layer update` explains one, `help --json` gives the whole catalog (commands, parameters, options, resources, exit codes).

## Arguments

* Every parameter is an option `--name` (`-` for `_`): `--discard-changes`, `--frame 12`, `--asset-path title.text`.
* The first parameter is also positional when it is a string: `project open /path/to/a.srp`, `docs read guide`, `job status job-3`.
* Booleans: `--flag` / `--no-flag`. Lists (members, points, frames): several values, `--members head.xc body.xc`, `--location 0 -10 50`. Other types: a JSON value.
* `--args '{"frames": [0, 30, 60]}'` passes arguments as one JSON object (the options win over it).
* A parameter not given keeps the operation's default.
* An operation returning an image (`render frame`, `render contact-sheet`, `asset preview`, `asset preview-sheet`, `asset thumbnail`) writes it to `--out FILE.png` (a temporary file by default) and prints its path.
* A long operation (`engine install`, `render export-mp4`, `asset preview-video`) shows its progress on stderr in a terminal; `--no-wait` returns the job at once (`job wait job-3` later). `engine set --install-if-missing`, `engine set-default` and `project open --install-engine` are long too: they print their normal result once the engine is installed, or the install job with `--no-wait` or when `--timeout` runs out (the job keeps running). An attached window keeps drawing and answering while the engine unzips.

## Targets

A command acts on one target; it is never guessed.

| Target | What it is |
|---|---|
| `--project FILE.srp` | The project is opened in the console's own process, the command runs, the project is saved when the command changed it. `--dry-run`: never saved; `--save-as OTHER.srp`: saved there. Refused with `PROJECT_OPEN_IN_GUI` / `PROJECT_OPEN_IN_SESSION` when a window / a session has that file open. `--install-project-engine` installs its engine when needed. Each command re-opens the project: slow for many commands, use a session. |
| `--session NAME` | A **session**: a detached process without a window that keeps its project in memory between commands. `--session last` is the last one started. **The recommended mode for an agent.** |
| `--attach` | The window started with `gui/main.py --mcp` (or Options > MCP server); `--window NAME\|PID` when several run. The user sees every change. |
| none | `NO_TARGET` (it lists what runs), except the *standalone* operations (`docs`, `engine list`, `engine install`, `preferences`, `text fonts`...), which run in the console's process. |

## Sessions

```
studio_render_cli session start --project /path/to/ocean.srp --name ocean      # or without --project: an empty project
studio_render_cli --session ocean asset import --paths /path/to/cp0008a.xc
studio_render_cli --session ocean render frame --frame 30 --out f30.png
studio_render_cli --session ocean project save
studio_render_cli session list                                               # sessions and windows
studio_render_cli session stop ocean                                         # refused (exit 5) with unsaved changes
studio_render_cli session stop ocean --discard-changes
studio_render_cli session stop --all --kill
```

`session start` waits until the session serves and prints it (`name`, `url`, `pid`, `project`, `log`). A session plays on a virtual clock: `player play --until-frame 60` plays the frames at once, `player advance --seconds 2` moves a playback started without `--until-frame`.

## Output and exit codes

* `--json` (the default when stdout is not a terminal): one JSON object per command on stdout: the result (a list or a number as `{"result": ...}`, a text as `{"text": ...}`, an image as its info plus `path`). An error is `{code, message, details}` on **stderr**.
* `--human` (the default in a terminal): readable text.

| Exit code | Meaning |
|---|---|
| 0 | ok |
| 2 | usage: unknown command or option, `INVALID_ARGUMENT`, `NO_TARGET`, `AMBIGUOUS_TARGET` |
| 3 | refused or failed: the `code` is in the JSON on stderr |
| 4 | engine not installed or missing (`ENGINE_NOT_INSTALLED`, `ENGINE_MISSING`) |
| 5 | unsaved changes (`UNSAVED_CHANGES`) |
| 10 | internal error (a bug: `details.traceback`) |

## shell, run, mcp, headless

* `studio_render_cli --session ocean shell`: an interactive console on a target, one command per line (`help`, `exit`).
* `studio_render_cli --session ocean run steps.txt`: a file of commands, one per line, `#` for comments; stops at the first error (`--keep-going`: goes on, the exit code is the first error's).
* `studio_render_cli mcp`: an MCP server on stdin/stdout for MCP clients (`claude mcp add studio_render -- studio_render_cli mcp`): a proxy to `--session NAME` / `--attach`; without a target, to the one window serving MCP, else a server without a window in this process (`--headless` forces it, `--gui` starts a window).
* `studio_render_cli headless`: renders of a technique without a window, a target or an engine install, with a contract of its own for the programs that call it: `headless --capabilities` prints `{"headless": 1, "operations": ["frames", "mp4"], "version": ...}`; `headless frames PROJECT.srp --frames-dir DIR (--count N [--seed S] | --frames 0,12,40) [--failure-branch] [--size 400x240] FILE...` writes `DIR/frame_012.png`...; `headless mp4 PROJECT.srp --mp4 OUT.mp4 [--failure OUT_FAILURE.mp4] FILE...` writes the success branch, then the failure branch. The files (the `.pck` and the `.nut` of a technique) are imported in their order into the project, which is never saved; the frames are drawn with the game cameras. stdout carries only JSON lines, one per step (`import`, `frames`, `frame`, `progress`, `exported`, `error`); the exit codes are those above. `headless --help` gives the options.

## Examples

`/path/to/...` stands for an absolute path of your machine: give absolute paths to a session or a window, which do not run in your working folder.

```
studio_render_cli docs read guide
studio_render_cli engine list
studio_render_cli session start --name t
studio_render_cli --session t project new --engine IE4 --discard-changes
studio_render_cli --session t asset import --paths /path/to/b000002.xc /path/to/whs0096_aa1.xc /path/to/whs0096_cam.xv
studio_render_cli --session t custom create player --members b000002.xc
studio_render_cli --session t animation bind --animation-path whs0096_aa1.xc --target-path player
studio_render_cli --session t text add "Ocean Birth" --add-to-timeline
studio_render_cli --session t layer place --asset-path "Ocean Birth.text" --anchor bottom --margin 12
studio_render_cli --session t render contact-sheet --step 20 --out sheet.png
studio_render_cli --session t asset preview-info b000002.xc
studio_render_cli --session t asset preview b000002.xc --frame 30 --yaw 45 --out ball.png
studio_render_cli --session t asset preview-sheet player --animation whs0096_aa1.xc --split 02 --step 10 --out run.png
studio_render_cli --session t project save /path/to/ocean.srp
studio_render_cli --session t render export-mp4 /path/to/ocean.mp4
studio_render_cli session stop t
```
