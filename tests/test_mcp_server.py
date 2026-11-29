"""The MCP server (studio_mcp/) through the SDK client: the server without a window on stdio (a process), and the
streamable HTTP server of the window started in this process on a free port, with a controller without a window."""
import asyncio
import base64
import io
import json
import os
import sys
import threading

import httpx2
import pytest
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from PIL import Image

import ops
from conftest import ROOT
from core.controller import StudioController
from core.preferences import Preferences
from studio_mcp.dispatch import OwnerThread
from studio_mcp import instances
from studio_mcp.server import HttpServer, build_server
from test_registry import _counting_registry


def _run(coroutine):
    return asyncio.run(coroutine)


def _error(result):
    assert result.is_error
    data = json.loads(result.content[0].text)
    assert data == result.structured_content
    assert set(data) == {"code", "message", "details"}
    return data


def _png(result):
    image = next(content for content in result.content if content.type == "image")
    assert image.mime_type == "image/png"
    return Image.open(io.BytesIO(base64.b64decode(image.data)))


# Without a window, on stdio

def test_headless_stdio():
    params = StdioServerParameters(command=sys.executable, args=[os.path.join(ROOT, "gui", "main.py"), "--mcp-headless"],
                                   cwd=ROOT)

    async def session():
        async with Client(params, read_timeout_seconds=120) as client:
            assert 'docs_read("guide")' in client.instructions
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert set(tools) == {op.tool_name for op in ops.REGISTRY.list()}
            assert tools["player_seek"].input_schema == ops.REGISTRY.get("player.seek").input_schema()
            assert tools["player_get"].annotations.read_only_hint
            assert not tools["player_seek"].annotations.read_only_hint

            result = await client.call_tool("player_get", {})
            assert not result.is_error and result.structured_content["fps"] == 30
            assert json.loads(result.content[0].text) == result.structured_content

            result = await client.call_tool("player_seek", {"frame": 12})
            assert not result.is_error and result.structured_content["frame"] == 0     # empty project: last_frame 0

            assert _error(await client.call_tool("player_seek", {}))["code"] == "INVALID_ARGUMENT"
            assert _error(await client.call_tool("job_status", {"job_id": "job-9"}))["code"] == "JOB_NOT_FOUND"

            result = await client.call_tool("render_frame", {"width": 64, "height": 40})
            assert not result.is_error and _png(result).size == (64, 40)
            assert result.structured_content["width"] == 64

            result = await client.call_tool("docs_list", {})
            assert "guide" in [topic["topic"] for topic in result.structured_content["topics"]]
            result = await client.call_tool("docs_read", {"topic": "guide"})
            assert result.content[0].text.startswith("# studio_render")

            resources = {resource.uri: resource for resource in (await client.list_resources()).resources}
            assert set(resources) >= {"studio-render://project", "studio-render://player"}
            document = await client.read_resource("studio-render://project")
            assert json.loads(document.contents[0].text)["engine"]

    _run(session())


# The window's transport: streamable HTTP, in this process

@pytest.fixture
def http_server(tmp_path):
    """(HttpServer, controller, release) on a free port; the controller has no window, its owner is an OwnerThread.
    The registry has test.count, a job that waits for release between its steps."""
    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                       call_on_owner=owner)).result()
    release = threading.Event()
    release.set()
    server = build_server(controller, owner.submit, _counting_registry(release))
    http = HttpServer(server, port=0).start()
    yield http, controller, release
    release.set()
    http.stop()
    owner.stop()


def _client(http, token=None):
    headers = {"Authorization": f"Bearer {token or http.token}"}
    transport = streamable_http_client(http.url, http_client=httpx2.AsyncClient(headers=headers,
                                                                               timeout=httpx2.Timeout(30, read=120)))
    return Client(transport)


def test_http_token_and_origin(http_server):
    http, _, _ = http_server
    assert http.port and http.url == f"http://127.0.0.1:{http.port}/mcp"
    body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    accept = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with httpx2.Client(timeout=10) as client:
        assert client.post(http.url, json=body, headers=accept).status_code == 401
        assert client.post(http.url, json=body, headers=dict(accept, Authorization="Bearer wrong")).status_code == 401
        good = dict(accept, Authorization=f"Bearer {http.token}")
        assert client.post(http.url, json=body, headers=dict(good, Origin="http://evil.example")).status_code == 403
        assert client.post(http.url, json=body, headers=dict(good, Origin="http://localhost:3000")).status_code != 403

    async def refused():
        async with _client(http, "wrong") as client:
            await client.list_tools()

    with pytest.raises(Exception):
        _run(refused())


def test_http_calls(http_server):
    http, controller, _ = http_server

    async def session():
        async with _client(http) as client:
            assert "studio_render" in client.instructions
            result = await client.call_tool("project_info", {})
            assert not result.is_error and result.structured_content["engine"] == "IE4"

            result = await client.call_tool("render_frame", {"width": 80, "height": 48, "camera": "free"})
            assert not result.is_error and _png(result).size == (80, 48)

            data = _error(await client.call_tool("render_frame", {"width": 0}))
            assert data["code"] == "INVALID_ARGUMENT" and data["details"]["errors"][0]["parameter"] == "width"
            data = _error(await client.call_tool("project_save", {}))
            assert data["code"] == "PATH_REQUIRED"
            assert _error(await client.call_tool("no_such_tool", {}))["code"] == "UNKNOWN_OPERATION"

            document = await client.read_resource("studio-render://player")
            assert json.loads(document.contents[0].text)["frame"] == 0

    _run(session())


def test_http_jobs_and_progress(http_server):
    http, controller, release = http_server

    async def session():
        async with _client(http) as client:
            seen = []

            async def progress(done, total, message):
                seen.append((done, total, message))

            result = await client.call_tool("test_count", {"steps": 3}, progress_callback=progress)
            assert not result.is_error, result.content[0].text
            assert result.structured_content["status"] == "done"
            assert result.structured_content["result"] == {"counted": 3}
            assert seen and seen[-1] == (3.0, 3.0, "counted")

            release.clear()
            job = (await client.call_tool("test_count", {"steps": 2, "wait": False})).structured_content
            assert job["status"] == "running"
            status = await client.call_tool("job_status", {"job_id": job["id"]})
            assert status.structured_content["status"] == "running"
            waited = await client.call_tool("job_wait", {"job_id": job["id"], "timeout": 0.2})
            assert waited.structured_content["status"] == "running"
            # Other calls go on while a job runs
            assert not (await client.call_tool("player_get", {})).is_error
            release.set()
            waited = await client.call_tool("job_wait", {"job_id": job["id"]}, progress_callback=progress)
            assert waited.structured_content["status"] == "done"

            release.clear()
            job = (await client.call_tool("test_count", {"steps": 2, "wait": False})).structured_content
            await client.call_tool("job_cancel", {"job_id": job["id"]})
            release.set()
            data = _error(await client.call_tool("job_wait", {"job_id": job["id"]}))
            assert data["code"] == "CANCELLED" and data["details"]["job"]["status"] == "cancelled"

    _run(session())


def test_instance_files(http_server, tmp_path, monkeypatch):
    http, _, _ = http_server
    folder = tmp_path / "instances"
    monkeypatch.setenv("STUDIO_RENDER_INSTANCES", str(folder))
    assert instances.list_instances() == []
    instances.write_instance(instances.WINDOW, "window-1", http, "path/to/a.srp")
    (data,) = instances.list_instances()
    assert data["port"] == http.port and data["token"] == http.token and data["pid"] == os.getpid()
    assert data["url"] == http.url and data["project"] == "path/to/a.srp" and data["kind"] == "window"
    assert "token" not in instances.public(data)
    # The file of a dead process is ignored and removed
    dead = dict(data, pid=999999999)
    with open(folder / "999999999.json", "w", encoding="utf-8") as stream:
        json.dump(dead, stream)
    assert [each["pid"] for each in instances.list_instances()] == [os.getpid()]
    assert not (folder / "999999999.json").exists()
    assert instances.list_instances("session") == []
    instances.remove_instance()
    assert instances.list_instances() == [] and not os.listdir(folder)


def test_port_taken(http_server):
    http, _, _ = http_server
    with pytest.raises(OSError):
        HttpServer(http.server, port=http.port).start()


def test_http_resources_prompts_and_editing(http_server):
    """The resource templates, the prompts, and a few editing tools through the SDK client."""
    http, controller, _ = http_server
    picture = base64.b64encode(_png_bytes()).decode("ascii")

    async def session():
        async with _client(http) as client:
            templates = {item.uri_template for item in (await client.list_resource_templates()).resource_templates}
            assert templates == {"studio-render://assets/{path}", "studio-render://docs/{topic}"}
            plain = {item.uri for item in (await client.list_resources()).resources}
            assert {"studio-render://assets", "studio-render://timeline", "studio-render://camera",
                    "studio-render://engines", "studio-render://guide"} <= plain and not plain & templates
            document = await client.read_resource("studio-render://docs/rendering")
            assert document.contents[0].mime_type == "text/markdown"
            assert document.contents[0].text.startswith("# How studio_render draws")

            prompts = {item.name: item for item in (await client.list_prompts()).prompts}
            assert set(prompts) == {"make_technique_preview", "retime_layers", "edit_mesh_geometry", "debug_material",
                                    "add_mesh_variant"}
            assert [a.name for a in prompts["edit_mesh_geometry"].arguments if a.required] == ["asset", "change"]
            assert [a.name for a in prompts["make_technique_preview"].arguments if a.required] == ["archives"]
            message = await client.get_prompt("make_technique_preview", {"archives": "path/to/a.xc"})
            assert message.messages[0].role == "user" and "path/to/a.xc" in message.messages[0].content.text
            with pytest.raises(Exception):
                await client.get_prompt("make_technique_preview", {})

            result = await client.call_tool("asset_import", {"name": "card.png", "data_base64": picture})
            assert result.structured_content["added"] == ["card.png"]
            result = await client.call_tool("layer_add", {"asset_path": "card.png", "start": 0, "duration": 20})
            assert result.structured_content["duration"] == 20
            result = await client.call_tool("layer_place", {"asset_path": "card.png", "anchor": "top_left"})
            assert (result.structured_content["x"], result.structured_content["y"]) == (0, 0)
            document = await client.read_resource("studio-render://assets/card.png")
            assert json.loads(document.contents[0].text)["in_timeline"] is True
            result = await client.call_tool("player_play", {"until_frame": 10})
            assert result.structured_content["frame"] == 10 and result.structured_content["reached"]
            result = await client.call_tool("render_contact_sheet", {"frames": [0, 5], "width": 40, "height": 24})
            assert _png(result).size == (80, 24) and result.structured_content["frames"] == [0, 5]
            result = await client.call_tool("asset_thumbnail", {"path": "card.png"})
            assert _png(result).size == (250, 150)

    _run(session())


def _png_bytes():
    stream = io.BytesIO()
    Image.new("RGBA", (40, 20), (255, 0, 0, 255)).save(stream, "PNG")
    return stream.getvalue()
