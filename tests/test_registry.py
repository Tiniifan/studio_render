"""The operation registry (ops/): declarations, schemas, introspection, validation, error mapping, jobs."""
import asyncio
import threading
from typing import Literal

import pytest

import ops
from core.controller import ControllerError, StudioController
from ops.registry import Operation, Registry, operation, parse_docstring, resource, type_name
from core.preferences import Preferences
from studio_mcp.dispatch import OwnerThread


def _sample(ctl, name: str, count: int = 2, mode: Literal["a", "b"] = "a", scale: float | None = None) -> dict:
    """Does a sample thing.

    More words about it.

    Args:
        name: the name of the thing,
            on two lines.
        count: how many (1 or more).
        mode: "a" or "b".
        scale: a factor.

    Returns the thing.
    """
    return {"name": name, "count": count, "mode": mode, "scale": scale}


@pytest.fixture
def controller(tmp_path):
    return StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))


def _run(coroutine):
    return asyncio.run(coroutine)


def _code(code, coroutine):
    with pytest.raises(ControllerError) as caught:
        _run(coroutine)
    assert caught.value.code == code, caught.value.message
    return caught.value


# Declarations

def test_docstring_parsing():
    description, helps = parse_docstring(_sample.__doc__)
    assert description == "Does a sample thing.\n\nMore words about it.\n\nReturns the thing."
    assert helps == {"name": "the name of the thing, on two lines.", "count": "how many (1 or more).",
                     "mode": '"a" or "b".', "scale": "a factor."}
    assert parse_docstring("One line.") == ("One line.", {})
    assert parse_docstring(None) == ("", {})


def test_schema_from_annotations():
    op = Operation("sample.do", _sample)
    assert op.tool_name == "sample_do" and op.domain == "sample" and op.verb == "do"
    schema = op.input_schema()
    assert schema["type"] == "object" and schema["required"] == ["name"]
    assert schema["additionalProperties"] is False
    properties = schema["properties"]
    assert properties["name"] == {"type": "string", "description": "the name of the thing, on two lines."}
    assert properties["count"]["type"] == "integer" and properties["count"]["default"] == 2
    assert properties["mode"]["enum"] == ["a", "b"]
    assert {"type": "null"} in properties["scale"]["anyOf"]
    assert "title" not in schema and all("title" not in value for value in properties.values())


def test_introspection():
    op = Operation("sample.do", _sample, mutates=True, long=False)
    data = op.to_json()
    assert data["name"] == "sample.do" and data["tool"] == "sample_do" and data["mutates"] and not data["long"]
    params = {param["name"]: param for param in data["params"]}
    assert list(params) == ["name", "count", "mode", "scale"]
    assert params["name"]["required"] and "default" not in params["name"] and params["name"]["type"] == "str"
    assert params["count"] == {"name": "count", "type": "int", "required": False, "help": "how many (1 or more).",
                               "default": 2, "schema": {"default": 2, "description": "how many (1 or more).",
                                                        "type": "integer"}}
    assert params["mode"]["type"] == "'a' | 'b'"
    assert params["scale"]["type"] == "float | None"
    assert type_name(int | None) == "int | None"


def test_declaration_errors():
    with pytest.raises(ValueError):
        Operation("NoDomain", _sample)

    def documented_unknown(ctl, a: int):
        """Text.

        Args:
            b: not a parameter.
        """
    with pytest.raises(ValueError):
        Operation("sample.unknown", documented_unknown)

    def star(ctl, *items):
        pass
    with pytest.raises(ValueError):
        Operation("sample.star", star)

    registry = Registry()
    operation("sample.do", registry=registry)(_sample)
    with pytest.raises(ValueError):
        operation("sample.do", registry=registry)(_sample)
    operation("sample.do_x", registry=registry)(_sample)
    with pytest.raises(ValueError):
        operation("sample_do.x", registry=registry)(_sample)    # the same tool name, sample_do_x
    assert registry.get("sample_do") is registry.get("sample.do")


def test_validation():
    op = Operation("sample.do", _sample)
    assert op.validate({"name": "x"}) == {"name": "x", "count": 2, "mode": "a", "scale": None}
    assert op.validate({"name": "x", "count": "3", "scale": 2}) == {"name": "x", "count": 3, "mode": "a", "scale": 2.0}
    for arguments, parameter in (({}, "name"), ({"name": "x", "mode": "c"}, "mode"),
                                 ({"name": "x", "count": "many"}, "count"), ({"name": "x", "other": 1}, "other")):
        with pytest.raises(ControllerError) as caught:
            op.validate(arguments)
        assert caught.value.code == "INVALID_ARGUMENT"
        assert caught.value.details["operation"] == "sample.do"
        assert [error["parameter"] for error in caught.value.details["errors"]] == [parameter]


def test_registry_catalog():
    names = [op.name for op in ops.REGISTRY.list()]
    for name in ("project.info", "project.open", "project.save", "asset.list", "player.get", "player.seek",
                 "render.frame", "engine.install", "job.status", "job.wait", "job.cancel", "docs.list", "docs.read"):
        assert name in names
    assert names == sorted(names)
    catalog = ops.REGISTRY.catalog()
    assert {resource["uri"] for resource in catalog["resources"]} >= {"studio-render://project", "studio-render://player"}
    for op in ops.REGISTRY.list():
        assert op.description, f"{op.name} has no description"
        for param in op.params:
            assert param.help, f"{op.name}: {param.name} has no help"
        op.input_schema()
    assert ops.REGISTRY.get("engine.install").long and ops.REGISTRY.get("engine.install").mutates
    assert not ops.REGISTRY.get("player.get").mutates
    with pytest.raises(ControllerError) as caught:
        ops.REGISTRY.get("nothing.here")
    assert caught.value.code == "UNKNOWN_OPERATION"


# Running

def test_error_json():
    error = ControllerError("ENGINE_NOT_INSTALLED", "IE5 is not installed.", engine="IE5")
    assert ops.error_json(error) == {"code": "ENGINE_NOT_INSTALLED", "message": "IE5 is not installed.",
                                     "details": {"engine": "IE5"}}
    data = ops.error_json(ZeroDivisionError("division by zero"))
    assert data["code"] == "INTERNAL_ERROR" and data["message"] == "ZeroDivisionError: division by zero"
    assert data["details"]["traceback"]


def test_invoke(controller):
    registry = ops.REGISTRY
    data = _run(ops.invoke(registry, "player_get", {}, controller, ops.direct_submit))
    assert data["frame"] == 0 and data["fps"] == 30
    assert _run(ops.invoke(registry, "docs.read", {"topic": "guide"}, controller, ops.direct_submit)).startswith("#")
    _code("DOC_NOT_FOUND", ops.invoke(registry, "docs.read", {"topic": "nothing"}, controller, ops.direct_submit))
    _code("INVALID_ARGUMENT", ops.invoke(registry, "player.seek", {}, controller, ops.direct_submit))
    _code("INVALID_ARGUMENT", ops.invoke(registry, "player.seek", {"frame": 1, "timecode": "00:01"}, controller,
                                         ops.direct_submit))
    _code("SPLIT_NOT_FOUND", ops.invoke(registry, "player.seek", {"split": "x"}, controller, ops.direct_submit))
    _code("UNKNOWN_OPERATION", ops.invoke(registry, "player.fly", {}, controller, ops.direct_submit))
    _code("JOB_NOT_FOUND", ops.invoke(registry, "job.status", {"job_id": "job-99"}, controller, ops.direct_submit))
    info = ops.REGISTRY.get("project.info").call(controller)
    assert info["engine"] == "IE4" and info["path"] is None
    resource, document = _run(ops.read_resource(registry, "studio-render://player", controller, ops.direct_submit))
    assert resource.name == "player" and document["camera_mode"] in ("game", "free")
    _code("UNKNOWN_RESOURCE", ops.read_resource(registry, "studio-render://nothing", controller, ops.direct_submit))


def _counting_registry(release):
    """The registry with test.count: a job of steps that waits for release between two steps."""
    registry = ops.REGISTRY.copy()

    def count(ctl, steps: int = 3, wait: bool = True, timeout: float | None = None) -> dict:
        """Counts in a job.

        Args:
            steps: steps of the job.
            wait: wait for the end.
            timeout: seconds.
        """
        def work(job):
            for step in range(steps):
                job.set_progress(step, steps, f"step {step}")
                release.wait(5)
                job.check_cancel()
            job.set_progress(steps, steps, "counted")
            return steps

        return ctl.jobs.run("count", "Counting", work, finish=lambda result: {"counted": result}).to_json()

    operation("test.count", long=True, registry=registry)(count)
    return registry


def test_long_operation_jobs(tmp_path):
    owner = OwnerThread()
    try:
        controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                           call_on_owner=owner)).result()
        release = threading.Event()
        release.set()
        registry = _counting_registry(release)
        seen = []

        async def progress(done, total, message):
            seen.append((done, total, message))

        job = _run(ops.invoke(registry, "test.count", {"steps": 3}, controller, owner.submit, progress))
        assert job["status"] == "done" and job["result"] == {"counted": 3}
        assert seen[-1] == (3.0, 3.0, "counted") and all(total == 3.0 for _, total, _ in seen)

        # wait=False: the running job, then job.wait with a timeout, then to its end
        release.clear()
        job = _run(ops.invoke(registry, "test.count", {"steps": 2, "wait": False}, controller, owner.submit))
        assert job["status"] == "running"
        status = _run(ops.invoke(registry, "job.wait", {"job_id": job["id"], "timeout": 0.2}, controller, owner.submit))
        assert status["status"] == "running"
        release.set()
        status = _run(ops.invoke(registry, "job.wait", {"job_id": job["id"]}, controller, owner.submit))
        assert status["status"] == "done" and status["result"] == {"counted": 2}

        # Cancelled: job.wait raises CANCELLED with the job in the details
        release.clear()
        job = _run(ops.invoke(registry, "test.count", {"steps": 2, "wait": False}, controller, owner.submit))
        cancelled = _run(ops.invoke(registry, "job.cancel", {"job_id": job["id"]}, controller, owner.submit))
        assert cancelled["status"] == "running"
        release.set()
        error = _code("CANCELLED", ops.invoke(registry, "job.wait", {"job_id": job["id"]}, controller, owner.submit))
        assert error.details["job"]["status"] == "cancelled"
    finally:
        owner.stop()


def test_owner_thread():
    owner = OwnerThread()
    try:
        assert owner.submit(threading.current_thread).result() is owner.thread
        # A call made from the owner runs at once instead of waiting for itself
        assert owner.submit(lambda: owner.submit(lambda: 7).result()).result() == 7
        with pytest.raises(ZeroDivisionError):
            owner.submit(lambda: 1 / 0).result()
        ran = threading.Event()
        owner(ran.set)
        assert ran.wait(5)
    finally:
        owner.stop()
