# studio_render: guide for agents

studio_render draws the 3D files of Level-5 3DS games as the games draw them, and lays them out on a timeline to make previews exported as videos.

> Stub: the full guide (vocabulary, workflow, recipes) comes with the operations of every domain.

## Vocabulary

* **Project** (`.srp`): the assets, the custom objects, the animations bound, the timeline. `project_info`, `project_open`, `project_save`.
* **Asset**: a file of the project (archive `.xc` / `.xv` / `.xk`, package `.pck`, picture, text, Squirrel script). Every operation designates an asset by its **path**, as `asset_list` gives it (`whs0001.pck/whs0001_aa1.xc`).
* **Engine**: the render data of a game (IE4, IE5, IE6, YW1...). A project is drawn with one engine; an engine is installed from its bundled zip (`engine_install`, a job).

## Conventions

* Frames at **30 fps**, from 0 to `last_frame`; timecodes `MM:SS:FF`.
* The 3DS top screen is **400×240** pixels, origin at the top left.
* Errors are `{code, message, details}`: the code is stable (`UNSAVED_CHANGES`, `ENGINE_NOT_INSTALLED`, `ASSET_NOT_FOUND`...), the details say what to pass to go on.
* Long operations are **jobs**: they report their progress and return `{id, status, progress, result | error}`; `wait=false` returns at once, then `job_status`, `job_wait`, `job_cancel`.

## Checking your work

`render_frame` returns a PNG of a frame drawn off screen (it does not move the user's view). `player_seek` moves the player the user sees.
