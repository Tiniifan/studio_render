"""The Squirrel scripts of the project and the success / failure of the technique they play."""
from core.controller import StudioController
from ops.registry import operation


@operation("script.set_success", mutates=True)
def script_set_success(ctl: StudioController, success: bool) -> dict:
    """The preview plays the technique as a success or a failure (the _success of its script: the splits, the cuts
    and the objects shown follow). Not saved with the project. Returns {success, player: player_get}.

    Args:
        success: true for a success, false for a failure.
    """
    return ctl.set_success(success)


@operation("script.get")
def script_get(ctl: StudioController, path: str) -> dict:
    """The source of a Squirrel script of the project (a .nutb is decompiled when imported; source is null when it
    could not be), compiled, its compiler error (null when it compiles), source_path (the file it is written back to)
    and whether it is the reference script. Errors: NOT_A_SCRIPT.

    Args:
        path: path of a .nut or .nutb asset of the top level.
    """
    return ctl.script_get(path)


@operation("script.set_source", mutates=True)
def script_set_source(ctl: StudioController, path: str, source: str) -> dict:
    """New source for a script: compiled first (nothing changes when it does not compile), then kept and written to
    the file it was imported from, if any (source for a .nut, compiled for a .nutb); the scene follows it. Without the
    compiler (not Windows), kept in the project only, with a warning. Returns {path, written, warning}.

    Errors: SCRIPT_ERROR (details.error: the compiler message), SCRIPT_READ_ONLY (could not be decompiled),
    WRITE_FAILED, NOT_A_SCRIPT.

    Args:
        path: path of the script asset.
        source: the whole Squirrel source, UTF-8.
    """
    return ctl.script_set_source(path, source)


@operation("script.compile", mutates=True)
def script_compile(ctl: StudioController, path: str, overwrite: bool = False) -> dict:
    """Adds a .nutb asset (compiled when written) made from a script; in a template, it takes the place of its script.
    Windows only (the tools of tools/). Returns the summary of the new asset.

    Errors: SCRIPT_ERROR, ASSET_EXISTS (pass overwrite), NOT_TAKEN, UNSUPPORTED_PLATFORM, TOOLS_MISSING.

    Args:
        path: path of the script asset (.nut).
        overwrite: replace an asset of the same name.
    """
    return ctl.script_compile(path, overwrite)


@operation("script.decompile", mutates=True)
def script_decompile(ctl: StudioController, path: str, overwrite: bool = False) -> dict:
    """Adds a .nut asset (its source text) made from a script. Windows only. Returns the summary of the new asset.
    Errors: ASSET_EXISTS (pass overwrite), NOT_TAKEN, UNSUPPORTED_PLATFORM, TOOLS_MISSING.

    Args:
        path: path of the script asset (.nutb).
        overwrite: replace an asset of the same name.
    """
    return ctl.script_decompile(path, overwrite)
