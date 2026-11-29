"""Running an operation for a caller that is not on the controller's thread (the MCP server, the console).

invoke() validates the arguments, runs the operation on the owner thread of the controller through submit (a
QtDispatcher in the window, an OwnerThread headless: submit(fn, *args) -> concurrent.futures.Future), and follows the
job of a long operation to its end on the caller's side, reporting its progress. Errors come out as ControllerError:
error_json() gives the {code, message, details} the callers send.
"""
import asyncio
import time
import traceback

import pydantic

from core.controller import CANCELLED, FAILED, ControllerError
from ops.registry import Pending

POLL = 0.1      # seconds between two looks at a running job
PENDING_POLL = 1 / 60   # seconds between two looks at a Pending result (about a frame of the window)


def error_json(error):
    """{code, message, details} of an exception: a ControllerError as it is, anything else INTERNAL_ERROR."""
    if isinstance(error, ControllerError):
        return {"code": error.code, "message": error.message, "details": error.details}
    if isinstance(error, pydantic.ValidationError):
        return {"code": "INVALID_ARGUMENT", "message": str(error), "details": {}}
    return {"code": "INTERNAL_ERROR", "message": f"{type(error).__name__}: {error}",
            "details": {"traceback": traceback.format_exception(error)[-6:]}}


def direct_submit(function, *args, **kwargs):
    """A submit that runs at once on the calling thread (tests, a console that owns its controller)."""
    import concurrent.futures
    future = concurrent.futures.Future()
    try:
        future.set_result(function(*args, **kwargs))
    except BaseException as error:
        future.set_exception(error)
    return future


async def on_owner(submit, function, *args, **kwargs):
    """Awaits function(*args, **kwargs) run on the owner thread."""
    return await asyncio.wrap_future(submit(function, *args, **kwargs))


async def follow_job(controller, job_id, timeout=None, progress=None):
    """Waits for a job of the controller without blocking its owner thread; progress(done, total, message) is awaited
    when the progress changes. Returns job.to_json(): still "running" when the timeout ran out first. A failed job
    raises JOB_FAILED, a cancelled one CANCELLED (details: the job)."""
    job = controller.jobs.get(job_id)
    deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
    reported = None
    while True:
        state = (job.done, job.total, job.message)
        if progress is not None and state != reported and (job.total or job.done):
            reported = state
            await progress(float(job.done), float(job.total) if job.total else None, job.message or None)
        if job.finished or (deadline is not None and time.monotonic() >= deadline):
            break
        await asyncio.sleep(POLL)
    data = job.to_json()
    if job.status == FAILED:
        raise ControllerError("JOB_FAILED", f"{job.label} failed: {job.error}", job=data)
    if job.status == CANCELLED:
        raise ControllerError("CANCELLED", f"{job.label} was cancelled.", job=data)
    return data


async def invoke(registry, name, arguments, controller, submit, progress=None):
    """Runs the operation name (domain.verb or the tool name) with JSON arguments: its result (JSON-able or Image).

    A long operation returns a job: it is followed to its end unless arguments has wait=False. A Pending result is
    waited for here, its done() polled on the owner thread."""
    op = registry.get(name)
    kwargs = op.validate(arguments)
    result = await on_owner(submit, op.function, controller, **kwargs)
    if isinstance(result, Pending):
        # Already waited for: a Pending's result is final (a job still running after its timeout included)
        return await wait_pending(result, submit, progress)
    if op.long and isinstance(result, dict) and "id" in result and kwargs.get("wait", True):
        result = await follow_job(controller, result["id"], kwargs.get("timeout"), progress)
    return result


async def wait_pending(pending, submit, progress=None):
    """The result of a Pending, its done() polled on the owner thread without holding it; the progress of its job,
    when it has one, is reported."""
    deadline = None if pending.timeout is None else time.monotonic() + pending.timeout
    job, reported = pending.job, None
    while not await on_owner(submit, pending.done):
        if progress is not None and job is not None:
            state = (job.done, job.total, job.message)
            if state != reported and (job.total or job.done):
                reported = state
                await progress(float(job.done), float(job.total) if job.total else None, job.message or None)
        if deadline is not None and time.monotonic() >= deadline:
            return await on_owner(submit, pending.result, True)
        await asyncio.sleep(PENDING_POLL)
    return await on_owner(submit, pending.result, False)


async def read_resource(registry, uri, controller, submit):
    """(resource, document) of a URI, the document built on the owner thread."""
    resource, parts = registry.match(uri)
    return resource, await on_owner(submit, resource.function, controller, **parts)
