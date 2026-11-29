# Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Run from the repository root. The tests are headless (no Qt window); the render tests need an OpenGL 3.3 driver
(`moderngl.create_standalone_context()`).

| File | What it checks |
|---|---|
| `test_project.py` | `Project`: assets, rename / remove / replace, custom objects, bindings, layers, texts, save and reload a `.srp` |
| `test_engines.py` | `eleven.engine_ids`, `engine_state`, composite engines (`IE4+IE5`), `ensure_game` |
| `test_archives.py` | `model.read` on each fixture, `assets.classify`, the model cache, XPCK `open_file` → `pack_archive_bytes` → `open_file` |
| `test_render.py` | scenes rendered by `gui/main.py --screenshot`, compared with reference PNGs |
| `test_headless.py` | `console/cli.py headless`: `--capabilities`, PNG frames and the `.mp4` of both branches of a technique (`technique_package`, `technique_script`) in the `project`, which stays unchanged; the built `studio_render_cli.exe` (`STUDIO_RENDER_BUILD`, or `out/<version>/studio_render`) |
| `test_skill_script.py` | `SkillScript.parse` of an inline technique script, `_success` true and false |

## Fixtures (game files)

Level-5 archives are game data: **never copy them into the repository**. The tests read their paths from
`tests/fixtures.local.toml` (gitignored), or from the toml file named by the `STUDIO_RENDER_FIXTURES` environment
variable. Copy `tests/fixtures.example.toml` to `tests/fixtures.local.toml` and set the paths; its comments list the
keys (`model`, `effect`, `effect_large`, `animation`, `camera`, `package`, `package_alt`, `package_v2`, `project`)
and `engine`.

A test whose fixture is not configured, or points to a missing file, is skipped with the reason
(`python -m pytest -rs` lists them). Without any fixture file, only the tests that need no game data run.

**Engines**: a test that needs an engine (the `engine` of the toml, IE4 by default; IE4 and IE5 for the composite
engine and for the HissatsuScene project) installs it from its zip in `studio_eleven/rendering/games/` when it is not
installed yet, as the command line does. It is skipped when the zip is missing.

The archives read by the tests are cached in a temporary folder, not in the cache of the user
(`%LOCALAPPDATA%/studio_render/cache`).

## Reference screenshots

`test_render.py` renders each scene of `SCENES` (fixture keys + `gui/main.py` arguments, 400x240) and compares it with
`tests/references/<scene>.png`: it fails when the mean absolute difference is above `MEAN_TOLERANCE` or too many
pixels differ a lot. The new render of a failed scene is written to `tests/references/failures/`.

The references derive from game data: they are gitignored, each machine makes its own. A scene without reference is
skipped. To make or refresh them, after checking the render is right:

```bash
python -m pytest tests/test_render.py --update-references
```

Different drivers or GPUs may render slightly differently: regenerate the references on a new machine.
