"""Operations on the project: what it is, open, save."""
from controller import StudioController
from ops.registry import operation, resource


@operation("project.info")
def project_info(ctl: StudioController) -> dict:
    """The project open: name, .srp path (null when never saved), engine and its state, unsaved changes, template,
    top level assets, custom object bindings, timeline layers, frame count (30 fps) and number of game cameras."""
    return ctl.project_info()


@operation("project.open", mutates=True)
def project_open(ctl: StudioController, path: str, discard_changes: bool = False, install_engine: bool = False) -> dict:
    """Opens a studio_render project (.srp) in place of the current one, and returns project_info.

    Reading its archives can take seconds. An official template opens untitled. Errors: UNSAVED_CHANGES (the current
    project has changes: save it, or pass discard_changes), ENGINE_NOT_INSTALLED (pass install_engine),
    ENGINE_MISSING, PROJECT_INVALID, PROJECT_VERSION, OPEN_FAILED.

    Args:
        path: absolute path of the .srp file.
        discard_changes: drop the unsaved changes of the current project instead of refusing.
        install_engine: install the engine of the project from its bundled zip when it is not installed.
    """
    return ctl.open_project(path, discard_changes=discard_changes, install_engine=install_engine)


@operation("project.save", mutates=True)
def project_save(ctl: StudioController, path: str | None = None, overwrite: bool = True) -> dict:
    """Writes the project to its .srp (or to path: save as), and returns project_info.

    Errors: PATH_REQUIRED (never saved and no path given), FILE_EXISTS (overwrite false), SAVE_FAILED.

    Args:
        path: where to write the .srp (".srp" is added when missing); the project's own path by default.
        overwrite: replace an existing file other than the project's own.
    """
    return ctl.save_project(path, overwrite=overwrite)


@resource("studio-render://project", "project")
def project_resource(ctl: StudioController) -> dict:
    """The project open (the same as project_info)."""
    return ctl.project_info()
