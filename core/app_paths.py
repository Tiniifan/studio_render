"""Where studio_render finds its files, from the sources or once built with PyInstaller (tools/build_exe.py).

Built, the release folder holds studio_render.exe (the window) and studio_render_cli.exe (the console) side by side;
their modules and the data they read (studio_mcp/docs, edit/guide.md, studio_eleven, icons...) are in _internal,
which PyInstaller gives as sys._MEIPASS. From the sources, all of it is the root of the repository (the parent of core/).
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOW_EXE = "studio_render.exe"
CLI_EXE = "studio_render_cli.exe"


def frozen():
    """True in a built studio_render (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def bundle_folder():
    """The folder of the modules and of the data shipped with them: _internal once built, the sources otherwise."""
    if frozen():
        return getattr(sys, "_MEIPASS", None) or os.path.join(app_folder(), "_internal")
    return ROOT


def app_folder():
    """The folder the user sees: the one of the exes once built (studio_render.ini, the logs), the sources
    otherwise."""
    return os.path.dirname(os.path.abspath(sys.executable)) if frozen() else ROOT


def data_path(*parts):
    """A file or folder shipped with studio_render: data_path("studio_mcp", "docs")."""
    return os.path.join(bundle_folder(), *parts)


def cli_command():
    """The command that runs the console: studio_render_cli.exe once built (next to the window's exe, whichever of
    the two asks), python console/cli.py otherwise."""
    if frozen():
        return [os.path.join(app_folder(), CLI_EXE)]
    return [sys.executable, os.path.join(ROOT, "console", "cli.py")]


def window_command():
    """The command that starts the window: studio_render.exe once built, python gui/main.py otherwise."""
    if frozen():
        return [os.path.join(app_folder(), WINDOW_EXE)]
    return [sys.executable, os.path.join(ROOT, "gui", "main.py")]
