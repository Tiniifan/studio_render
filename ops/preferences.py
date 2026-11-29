"""The settings of studio_render (studio_render.ini), shared by every window and session of this installation."""
from typing import Literal

from core.controller import StudioController
from ops.registry import operation

PreferenceKey = Literal["engine", "home_project", "home_enabled", "squirrel", "screenshot", "allow_scripts",
                        "compression", "best_pixel_format", "mcp_enabled", "mcp_port"]


@operation("preferences.get", standalone=True)
def preferences_get(ctl: StudioController) -> dict:
    """The settings: engine (the default engine of a new project, null until chosen), home_project (the .srp the
    window opens at start, null for none), home_enabled (whether it does), squirrel (Squirrel scripts can be imported
    and edited), screenshot (where the window's screenshot goes: "file" or "clipboard"), allow_scripts (archive_edit
    may run Python scripts), and the export options of the files an edit writes: compression (BEST, NONE, LZ10,
    HUFFMAN_4, HUFFMAN_8, RLE; BEST keeps the smallest method for each block) and best_pixel_format (a texture is
    written in the lightest pixel format that keeps it instead of its own); mcp_enabled (the window starts its MCP
    server when it starts, as with --mcp) and mcp_port (the port of that server, 8765 by default; another free port is
    taken when it is busy)."""
    return ctl.preferences_get()


@operation("preferences.set", mutates=True, standalone=True)
def preferences_set(ctl: StudioController, key: PreferenceKey, value: str | bool | int | None = None) -> dict:
    """Changes one setting, written to studio_render.ini at once (every later window or session reads it), and
    returns preferences_get.

    engine installs the engine when it is not installed (seconds) and an empty untitled project takes it. A window
    shows the change at once (its Options menu). mcp_enabled and mcp_port take effect at the next start of a window:
    the server an agent talks through is never stopped by this call.
    Errors: INVALID_ARGUMENT, ENGINE_UNKNOWN, ENGINE_MISSING, FILE_NOT_FOUND (home_project).

    Args:
        key: the setting (see preferences_get).
        value: engine: an engine id; home_project: an absolute .srp path, or null / "" for none; home_enabled,
            squirrel, allow_scripts and best_pixel_format: true or false; compression: BEST, NONE, LZ10,
            HUFFMAN_4, HUFFMAN_8 or RLE; screenshot: "file" or "clipboard"; mcp_enabled: true or false;
            mcp_port: a port from 1024 to 65535.
    """
    return ctl.preferences_set(key, value)
