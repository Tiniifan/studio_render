"""Operations on the game engines (the render data of each game: combiners, LUTs, shaders...)."""
from core.controller import StudioController
from ops.registry import job_result, operation, resource


@operation("engine.list", standalone=True)
def engine_list(ctl: StudioController) -> dict:
    """The game engines: id, name, state ("ready", "not installed", "missing": no zip, "update available"), installed
    and bundled versions, composite (IE4+IE5 draws with both) and its parts, default (the engine of a new project),
    current (the engine of the project open)."""
    engines = ctl.engine_list()
    return {"engines": engines, "default": ctl.preferences.engine or None, "current": ctl.project.engine_id}


@operation("engine.set", mutates=True, long=True)
def engine_set(ctl: StudioController, engine: str, install_if_missing: bool = False, wait: bool = True,
               timeout: float | None = None) -> dict:
    """The engine the project is drawn with (saved with the project): the scene is drawn again. Returns project_info.

    Installing a missing engine (install_if_missing) runs in a job (seconds; the window keeps answering, an install
    of that engine already running is joined): by default the call returns project_info once the engine is set; with
    wait=false, or when the timeout runs out first, it returns the job ({id, kind "install", status, progress...},
    see job_status, job_wait), whose result is project_info.
    Errors: ENGINE_UNKNOWN, ENGINE_MISSING (no zip), ENGINE_NOT_INSTALLED (pass install_if_missing),
    ENGINE_INSTALL_FAILED.

    Args:
        engine: engine id: IE4, IE5, IE6, IE4+IE5, PL5, PL6, PLvsPW, YW1, YW2, YW3, YWB1, YWB2, SW.
        install_if_missing: install the engine from its bundled zip first when it is not installed.
        wait: wait for the install; false returns the install job at once (only when an install is needed:
            otherwise the engine is set and project_info is returned).
        timeout: seconds to wait at most for the install; the job keeps running after it and is returned.
    """
    return job_result(ctl, ctl.set_engine(engine, install_if_missing=install_if_missing, wait=False), wait, timeout)


@operation("engine.set_default", mutates=True, long=True, standalone=True)
def engine_set_default(ctl: StudioController, engine: str, install_if_missing: bool = True, wait: bool = True,
                       timeout: float | None = None) -> dict:
    """The default engine (kept in studio_render.ini): the engine of a new project; an empty untitled project takes
    it at once. Returns project_info. An engine to install first is installed in a job, as in engine_set (wait=false
    or a timeout: the job, whose result is project_info). Errors: ENGINE_UNKNOWN, ENGINE_MISSING,
    ENGINE_NOT_INSTALLED, ENGINE_INSTALL_FAILED.

    Args:
        engine: engine id (see engine_list).
        install_if_missing: install it first when it is not installed (seconds).
        wait: wait for the install; false returns the install job at once (when an install is needed).
        timeout: seconds to wait at most for the install; the job keeps running after it and is returned.
    """
    return job_result(ctl, ctl.set_default_engine(engine, install_if_missing=install_if_missing, wait=False), wait,
                      timeout)


@operation("engine.install", mutates=True, long=True, standalone=True)
def engine_install(ctl: StudioController, engine: str, wait: bool = True, timeout: float | None = None) -> dict:
    """Installs (or installs again) a game engine from its bundled zip, in a job; a composite engine (IE4+IE5)
    installs its missing parts. The scene is drawn again when it uses that engine. An install of the same engine
    already running is returned instead of starting a second one.

    Returns the job: {id, kind, label, status (running, done, failed, cancelled), progress {done, total}, message,
    result (when done) or error}. Errors: ENGINE_UNKNOWN, ENGINE_MISSING (no zip), JOB_FAILED.

    Args:
        engine: engine id: IE4, IE5, IE6, IE4+IE5, PL5, PL6, PLvsPW, YW1, YW2, YW3, YWB1, YWB2, SW.
        wait: wait for the end of the job (its progress is reported); false returns the running job at once (see
            job_status, job_wait).
        timeout: seconds to wait at most; the job keeps running after it.
    """
    return ctl.install_engine(engine, wait=False)


@operation("engine.updates", standalone=True)
def engine_updates(ctl: StudioController) -> dict:
    """The installed engines whose bundled zip is newer than the installed version (except those ignored by
    engine_ignore_update in this process): [{id, installed_version, bundled_version}]."""
    return {"updates": ctl.engine_updates()}


@operation("engine.update", mutates=True, long=True, standalone=True)
def engine_update(ctl: StudioController, engine: str, wait: bool = True, timeout: float | None = None) -> dict:
    """Installs the new version of an engine whose zip changed, in a job (the installed version is replaced); the
    scene is drawn again when it uses that engine. Returns the job (see engine_install).

    Errors: ENGINE_UNKNOWN, NO_UPDATE (nothing to update), JOB_FAILED.

    Args:
        engine: engine id, or "all": every engine with an update.
        wait: wait for the end of the job; false returns the running job at once.
        timeout: seconds to wait at most; the job keeps running after it.
    """
    return ctl.update_engine(engine, wait=False)


@operation("engine.ignore_update", mutates=True)
def engine_ignore_update(ctl: StudioController, engine: str) -> dict:
    """The update of an engine is no longer proposed (engine_updates, the window's notice) until this studio_render
    process starts again. Returns engine_updates.

    Args:
        engine: engine id.
    """
    ctl.ignore_update(engine)
    return {"updates": ctl.engine_updates()}


@resource("studio-render://engines", "engines")
def engines_resource(ctl: StudioController) -> dict:
    """The game engines (as engine_list) and the pending updates (as engine_updates)."""
    return {"engines": ctl.engine_list(), "default": ctl.preferences.engine or None,
            "current": ctl.project.engine_id, "updates": ctl.engine_updates()}
