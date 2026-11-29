"""Operations on the project: what it is, new, open, save, close."""
from core.controller import StudioController
from ops.registry import job_result, operation, resource


@operation("project.info")
def project_info(ctl: StudioController) -> dict:
    """The project open: name, .srp path (null when never saved), engine and its state, unsaved changes, template
    (with the files it accepts), reference script, top level assets, custom object bindings, timeline layers, frame
    count (30 fps), number of game cameras, and not_drawn [{asset, archive, mesh, reason}]: the meshes the renderer
    skips as the game does (a skinned mesh under a rigid vertex program, #FIX_MDL / #FIX_SPR, or a rigid mesh under
    #FIX_MDS: the game shows nothing of them)."""
    return ctl.project_info()


@operation("project.new", mutates=True)
def project_new(ctl: StudioController, engine: str | None = None, discard_changes: bool = False) -> dict:
    """Replaces the project with an empty untitled one and returns project_info. The player goes back to frame 0 and
    the game camera.

    Errors: UNSAVED_CHANGES (the current project has changes: save it, or pass discard_changes), ENGINE_UNKNOWN.

    Args:
        engine: engine id of the new project (IE4, IE5, IE6, IE4+IE5, PL5, ..., see engine_list); the engine of the
            current project by default. It is not installed here: see engine_set / engine_install.
        discard_changes: drop the unsaved changes of the current project instead of refusing.
    """
    return ctl.new_project(engine, discard_changes=discard_changes)


@operation("project.open", mutates=True, long=True)
def project_open(ctl: StudioController, path: str, discard_changes: bool = False, install_engine: bool = False,
                 wait: bool = True, timeout: float | None = None) -> dict:
    """Opens a studio_render project (.srp) in place of the current one, and returns project_info.

    Reading its archives can take seconds. An official template opens untitled. Installing its engine first
    (install_engine) runs in a job (seconds; the window keeps answering, an install of that engine already running is
    joined): by default the call returns project_info once the project is open; with wait=false, or when the timeout
    runs out first, it returns the job ({id, kind "install", status, progress...}, see job_status, job_wait), whose
    result is project_info. Errors: UNSAVED_CHANGES (the current project has changes: save it, or pass
    discard_changes), ENGINE_NOT_INSTALLED (pass install_engine), ENGINE_MISSING, ENGINE_INSTALL_FAILED,
    PROJECT_INVALID, PROJECT_VERSION, OPEN_FAILED.

    Args:
        path: absolute path of the .srp file.
        discard_changes: drop the unsaved changes of the current project instead of refusing.
        install_engine: install the engine of the project from its bundled zip when it is not installed.
        wait: wait for the engine install and the opening; false returns the install job at once (only when an
            install is needed: otherwise the project opens and project_info is returned).
        timeout: seconds to wait at most for the install; the job keeps running after it and is returned.
    """
    return job_result(ctl, ctl.open_project(path, discard_changes=discard_changes, install_engine=install_engine,
                                            wait=False), wait, timeout)


@operation("project.save", mutates=True)
def project_save(ctl: StudioController, path: str | None = None, overwrite: bool = True) -> dict:
    """Writes the project to its .srp (or to path: save as), and returns project_info.

    Errors: PATH_REQUIRED (never saved and no path given), FILE_EXISTS (overwrite false), SAVE_FAILED.

    Args:
        path: where to write the .srp (".srp" is added when missing); the project's own path by default.
        overwrite: replace an existing file other than the project's own.
    """
    return ctl.save_project(path, overwrite=overwrite)


@operation("project.close", mutates=True)
def project_close(ctl: StudioController, discard_changes: bool = False) -> dict:
    """Closes the project: an empty untitled project with the same engine takes its place (as project_new). Returns
    project_info.

    Errors: UNSAVED_CHANGES (save first, or pass discard_changes).

    Args:
        discard_changes: drop the unsaved changes instead of refusing.
    """
    return ctl.close_project(discard_changes=discard_changes)


@resource("studio-render://project", "project")
def project_resource(ctl: StudioController) -> dict:
    """The project open (the same as project_info)."""
    return ctl.project_info()


@operation("project.export_package")
def project_export_package(ctl: StudioController, dest_dir: str | None = None, overwrite: bool = False) -> dict:
    """Writes the game files changed by the edits made since the project was opened (archive_edit, texture_set...),
    ready to copy over the files of the same name in a game dump: an edited archive as it is, an edited archive of a
    package as the whole package packed again. Plus manifest.json: per file its size, SHA-256 before (the file as
    imported into the project) and after, and per edited archive its hashes and the files changed inside it.
    Returns {folder, temporary, manifest, files}. Errors: NOTHING_MODIFIED, FILE_EXISTS, INVALID_ARGUMENT.

    Args:
        dest_dir: absolute path of the folder (made when missing; its parent must exist); omitted, a new temporary
            folder.
        overwrite: replace files already there.
    """
    return ctl.project_export_package(dest_dir, overwrite)
