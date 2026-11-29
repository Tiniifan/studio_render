"""The jobs of long operations (engine installs, exports...)."""
from core.controller import StudioController
from ops.registry import operation


@operation("job.status")
def job_status(ctl: StudioController, job_id: str) -> dict:
    """A job: {id, kind, label, status (running, done, failed, cancelled), progress {done, total}, message, result
    (when done) or error}. The last 50 finished jobs are kept. Errors: JOB_NOT_FOUND.

    Args:
        job_id: id of the job ("job-3").
    """
    return ctl.job_status(job_id)


@operation("job.wait", long=True)
def job_wait(ctl: StudioController, job_id: str, timeout: float | None = None) -> dict:
    """Waits for the end of a job (its progress is reported) and returns it; still "running" when the timeout ran
    out first. Errors: JOB_NOT_FOUND, JOB_FAILED, CANCELLED.

    Args:
        job_id: id of the job ("job-3").
        timeout: seconds to wait at most.
    """
    return ctl.job_status(job_id)


@operation("job.cancel", mutates=True)
def job_cancel(ctl: StudioController, job_id: str) -> dict:
    """Asks a job to stop and returns it: an export stops at its next frame, other jobs run to their end.
    Errors: JOB_NOT_FOUND.

    Args:
        job_id: id of the job ("job-3").
    """
    return ctl.job_cancel(job_id)
