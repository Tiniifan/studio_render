"""The settings of studio_render (studio_render.ini), shared by every window and session of this installation."""
from typing import Literal

from controller import StudioController
from ops.registry import operation

PreferenceKey = Literal["engine", "home_project", "home_enabled", "squirrel", "screenshot"]


@operation("preferences.get", standalone=True)
def preferences_get(ctl: StudioController) -> dict:
    """The settings: engine (the default engine of a new project, null until chosen), home_project (the .srp the
    window opens at start, null for none), home_enabled (whether it does), squirrel (Squirrel scripts can be imported
    and edited), screenshot (where the window's screenshot goes: "file" or "clipboard")."""
    return ctl.preferences_get()


@operation("preferences.set", mutates=True, standalone=True)
def preferences_set(ctl: StudioController, key: PreferenceKey, value: str | bool | None = None) -> dict:
    """Changes one setting, written to studio_render.ini at once (every later window or session reads it), and
    returns preferences_get.

    engine installs the engine when it is not installed (seconds) and an empty untitled project takes it.
    Errors: INVALID_ARGUMENT, ENGINE_UNKNOWN, ENGINE_MISSING, FILE_NOT_FOUND (home_project).

    Args:
        key: the setting (see preferences_get).
        value: engine: an engine id; home_project: an absolute .srp path, or null / "" for none; home_enabled and
            squirrel: true or false; screenshot: "file" or "clipboard".
    """
    return ctl.preferences_set(key, value)
