"""Operations on the game engines (the render data of each game)."""
from controller import StudioController
from ops.registry import operation


@operation("engine.install", mutates=True, long=True)
def engine_install(ctl: StudioController, engine: str, wait: bool = True, timeout: float | None = None) -> dict:
    """Installs (or installs again) a game engine from its bundled zip, in a job; a composite engine (IE4+IE5)
    installs its missing parts. The scene is drawn again when it uses that engine.

    Returns the job: {id, kind, label, status (running, done, failed, cancelled), progress {done, total}, message,
    result (when done) or error}. Errors: ENGINE_UNKNOWN, ENGINE_MISSING (no zip), JOB_FAILED.

    Args:
        engine: engine id: IE4, IE5, IE6, IE4+IE5, PL5, PL6, PLvsPW, YW1, YW2, YW3, YWB1, YWB2, SW.
        wait: wait for the end of the job (its progress is reported); false returns the running job at once (see
            job_status, job_wait).
        timeout: seconds to wait at most; the job keeps running after it.
    """
    return ctl.install_engine(engine, wait=False)
