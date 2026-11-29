"""The MCP server of studio_render: the operations of the registry (ops) as tools, its resources as resources.

build_server(controller, submit) makes the server (the low level Server of the mcp SDK); every call runs on the
owner thread of the controller through submit (ops/runner.py). Two transports:
* run_stdio(server): stdin/stdout, the server without a window (gui/main.py --mcp-headless);
* HttpServer: streamable HTTP on 127.0.0.1 in a thread of its own, for the window (gui/main.py --mcp) and the console
  sessions (console/cli.py session start). A client sends the token in "Authorization: Bearer <token>"; a request from a web
  page of another origin is refused. The url and the token are written to the instance file of the process
  (instances.py) for the console and the clients.

Resources with {name} parts are listed as resource templates; the prompts of the registry are MCP prompts.

Results: a dict goes as structured content and as JSON text, a list or a number as {"result": ...}, a string as
text, an Image as image content (with its info as JSON text). A ControllerError, or any error, is a tool error whose
text and structured content are {code, message, details}.
"""
import base64
import hmac
import json
import socket
import threading
import time
import traceback

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError

import ops
from core.version import VERSION

NAME = "studio_render"
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PATH = "/mcp"
SHUTDOWN_PATH = "/shutdown"

INSTRUCTIONS = """studio_render is a viewer of the 3D files of Level-5 3DS games (Inazuma Eleven GO, Yo-kai Watch, \
Professor Layton...): models, animations, cameras and effects drawn as the games draw them, laid out on a timeline \
with pictures and texts to make previews (of special techniques...) exported as videos.

Start by calling docs_read("guide"): it explains the vocabulary (project, asset, package, custom object, layer, \
engine...), the workflow and the conventions (30 fps frames, 400x240 3DS screen). Assets are designated by their \
path (asset_list). Long operations (installing an engine, exporting) run as jobs: job_status, job_wait, job_cancel. \
Errors come as {code, message, details}. Check your work with render_frame or render_contact_sheet, which return \
images. docs_read("operations") is the reference of every operation; docs_read("formats") and its pages \
(formats/xmpr, formats/imgc...) describe the files of a Level-5 archive, read them before archive_edit. The \
resources (studio-render://project, ://assets, ://timeline, ://player, ://camera, ://engines) give the state."""


def tool_of(op):
    """The MCP Tool of an operation."""
    return types.Tool(
        name=op.tool_name,
        description=op.description,
        input_schema=op.input_schema(),
        annotations=types.ToolAnnotations(title=op.name, read_only_hint=not op.mutates),
    )


def _json(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def tool_result(result):
    """The CallToolResult of an operation's result."""
    if isinstance(result, ops.Image):
        content = [types.ImageContent(type="image", data=base64.b64encode(result.data).decode("ascii"),
                                      mime_type=result.mime_type)]
        if result.info:
            content.append(types.TextContent(type="text", text=_json(result.info)))
        return types.CallToolResult(content=content, structured_content=result.info or None)
    if isinstance(result, str):
        return types.CallToolResult(content=[types.TextContent(type="text", text=result)])
    structured = result if isinstance(result, dict) else {"result": result}
    return types.CallToolResult(content=[types.TextContent(type="text", text=_json(result))],
                                structured_content=json.loads(_json(structured)))


def error_result(error):
    """The tool error of an exception: {code, message, details}."""
    if not isinstance(error, ops.registry.ControllerError):
        traceback.print_exception(error)
    data = json.loads(_json(ops.error_json(error)))
    return types.CallToolResult(content=[types.TextContent(type="text", text=_json(data))], structured_content=data,
                                is_error=True)


class Activity:
    """What the clients of a server do, for the window: who they are (their clientInfo) and the operations they call.
    Fed by the handlers of build_server, on the thread of the server; the listeners are called there too (the window
    hands them to its Qt thread).

    A client of the sessionless protocol (2026-07-28, the default of the SDK) has no connection to follow: it is
    known by its name and version, and listed while it made a request in the last RECENT seconds. A client of an
    older protocol has a session (mcp-session-id), listed while it is open (HttpServer.sessions())."""

    RECENT = 120.0

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.listeners = []         # fn(event): {"kind": "called", "operation", "mutates", "ok", "client"} or "seen"
        self._clients = {}          # key -> {"session", "name", "version", "first_seen", "last_seen", "calls"}
        self._lock = threading.Lock()

    @staticmethod
    def client_key(ctx):
        """(key, session id or None) of the client of a request: its session, else its name and version, else its
        user agent."""
        request = getattr(ctx, "request", None)
        headers = getattr(request, "headers", None) or {}
        session = headers.get("mcp-session-id")
        if session:
            return session, session
        info = getattr(getattr(ctx.session, "client_params", None), "client_info", None)
        if info is not None:
            return f"{info.name} {info.version}", None
        return headers.get("user-agent") or "client", None

    def seen(self, ctx):
        """A request of a client: returns its entry (made at its first request)."""
        key, session = self.client_key(ctx)
        info = getattr(getattr(ctx.session, "client_params", None), "client_info", None)
        now = self.clock()
        with self._lock:
            client = self._clients.get(key)
            new = client is None
            if new:
                client = self._clients[key] = {"key": key, "session": session, "name": None, "version": None,
                                               "first_seen": now, "last_seen": now, "calls": 0}
            if info is not None:
                client["name"], client["version"] = info.name, info.version
            client["last_seen"] = now
            entry = dict(client)
        if new:
            self._emit({"kind": "seen", "client": entry})
        return entry

    def called(self, ctx, name, ok, registry=None):
        """An operation called by a client; mutates is False for an unknown operation."""
        client = self.seen(ctx)
        with self._lock:
            if client["key"] in self._clients:
                self._clients[client["key"]]["calls"] += 1
        try:
            op = (registry or ops.REGISTRY).get(name)
            name, mutates = op.name, op.mutates
        except Exception:
            mutates = False
        self._emit({"kind": "called", "operation": name, "mutates": mutates, "ok": ok, "client": client})

    def clients(self, open_sessions=()):
        """The clients connected: those of the open sessions and those seen in the last RECENT seconds (a session
        that sent no request since its initialize is listed without a name). The others are forgotten."""
        now = self.clock()
        open_sessions = set(open_sessions)
        with self._lock:
            for key, value in list(self._clients.items()):
                if value["session"] not in open_sessions and now - value["last_seen"] > self.RECENT:
                    del self._clients[key]
            result = [dict(value) for value in self._clients.values()]
        known = {client["session"] for client in result}
        result += [{"key": session, "session": session, "name": None, "version": None, "first_seen": None,
                    "last_seen": None, "calls": 0} for session in sorted(open_sessions - known)]
        return result

    def _emit(self, event):
        for listener in list(self.listeners):
            try:
                listener(event)
            except Exception:
                traceback.print_exc()


def build_server(controller, submit, registry=None, instructions=INSTRUCTIONS, activity=None):
    """The MCP server of a controller; submit(fn, *args) -> Future runs a call on its owner thread. activity
    (Activity) hears of the clients and of the operations they call."""
    registry = registry or ops.REGISTRY

    async def list_tools(ctx, params):
        if activity is not None:
            activity.seen(ctx)
        return types.ListToolsResult(tools=[tool_of(op) for op in registry.list()])

    async def call_tool(ctx, params):
        async def progress(done, total, message):
            await ctx.session.report_progress(done, total, message)

        try:
            result = await ops.invoke(registry, params.name, params.arguments or {}, controller, submit, progress)
        except Exception as error:
            if activity is not None:
                activity.called(ctx, params.name, False, registry)
            return error_result(error)
        if activity is not None:
            activity.called(ctx, params.name, True, registry)
        return tool_result(result)

    async def list_resources(ctx, params):
        return types.ListResourcesResult(resources=[
            types.Resource(uri=resource.uri, name=resource.name, description=resource.description,
                           mime_type=resource.mime_type)
            for resource in registry.resources.values() if not resource.template])

    async def list_resource_templates(ctx, params):
        return types.ListResourceTemplatesResult(resource_templates=[
            types.ResourceTemplate(uri_template=resource.uri, name=resource.name, description=resource.description,
                                   mime_type=resource.mime_type)
            for resource in registry.resources.values() if resource.template])

    async def list_prompts(ctx, params):
        return types.ListPromptsResult(prompts=[
            types.Prompt(name=item.name, description=item.description,
                         arguments=[types.PromptArgument(**argument) for argument in item.arguments])
            for item in (registry.prompts[name] for name in sorted(registry.prompts))])

    async def get_prompt(ctx, params):
        try:
            item = registry.prompt(params.name)
            text = item.render(params.arguments or {})
        except Exception as error:
            data = ops.error_json(error)
            raise MCPError(types.INVALID_PARAMS, data["message"], data)
        return types.GetPromptResult(description=item.description.splitlines()[0], messages=[
            types.PromptMessage(role="user", content=types.TextContent(type="text", text=text))])

    async def read_resource(ctx, params):
        if activity is not None:
            activity.seen(ctx)
        uri = str(params.uri)
        try:
            resource, document = await ops.read_resource(registry, uri, controller, submit)
        except Exception as error:
            data = ops.error_json(error)
            raise MCPError(types.INVALID_PARAMS if data["code"] == "UNKNOWN_RESOURCE" else types.INTERNAL_ERROR,
                           data["message"], data)
        text = document if isinstance(document, str) else _json(document)
        return types.ReadResourceResult(contents=[types.TextResourceContents(uri=uri, mime_type=resource.mime_type,
                                                                             text=text)])

    return Server(NAME, version=VERSION, title="studio_render", instructions=instructions,
                  on_list_tools=list_tools, on_call_tool=call_tool,
                  on_list_resources=list_resources, on_list_resource_templates=list_resource_templates,
                  on_read_resource=read_resource, on_list_prompts=list_prompts, on_get_prompt=get_prompt)


async def run_stdio(server):
    """Serves one client on stdin/stdout until it closes them."""
    from mcp.server.stdio import stdio_server
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


# Streamable HTTP

class _TokenCheck:
    """ASGI middleware: an HTTP request without "Authorization: Bearer <token>" is refused (401)."""

    def __init__(self, app, token):
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            given = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                body = _json({"code": "UNAUTHORIZED", "message": "Missing or wrong bearer token (see the instance file)."})
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": body.encode()})
                return
        await self.app(scope, receive, send)


class _Shutdown:
    """ASGI middleware: POST /shutdown asks the process to end (a console session). on_shutdown(discard_changes) is
    awaited: an error {code, message, details} refuses (409), None accepts (200)."""

    def __init__(self, app, on_shutdown):
        self.app = app
        self.on_shutdown = on_shutdown

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != SHUTDOWN_PATH or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        try:
            discard = bool(json.loads(body or b"{}").get("discard_changes"))
        except (ValueError, AttributeError):
            discard = False
        error = await self.on_shutdown(discard)
        await send({"type": "http.response.start", "status": 409 if error else 200,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": _json(error or {"stopping": True}).encode()})


class HttpServer:
    """The MCP server on streamable HTTP, in a thread of its own (its asyncio loop runs uvicorn).

    port 0 takes a free port; start() raises OSError when the port is taken. url and port are known after start().
    on_shutdown (async, see _Shutdown) serves POST /shutdown, for the console sessions."""

    def __init__(self, server, port=DEFAULT_PORT, token=None, host=HOST, on_shutdown=None):
        import secrets
        self.server = server
        self.host = host
        self.port = port
        self.token = token or secrets.token_urlsafe(32)
        self.on_shutdown = on_shutdown
        self._uvicorn = None
        self._thread = None
        self._socket = None

    @property
    def url(self):
        return f"http://{self.host}:{self.port}{PATH}"

    @property
    def shutdown_url(self):
        return f"http://{self.host}:{self.port}{SHUTDOWN_PATH}"

    def app(self):
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"{self.host}:*", "localhost:*"],
            allowed_origins=[f"http://{self.host}:*", "http://localhost:*"])
        app = self.server.streamable_http_app(streamable_http_path=PATH, host=self.host,
                                              transport_security=security)
        if self.on_shutdown is not None:
            app = _Shutdown(app, self.on_shutdown)
        return _TokenCheck(app, self.token)

    def start(self, timeout=10):
        import uvicorn
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind((self.host, self.port))
        except OSError:
            sock.close()
            raise
        self._socket = sock
        self.port = sock.getsockname()[1]
        # A client keeps a stream open (GET): stop() does not wait for it to go
        config = uvicorn.Config(self.app(), log_level="warning", lifespan="on", loop="asyncio",
                                ws="none", timeout_graceful_shutdown=1)
        self._uvicorn = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._uvicorn.run, kwargs={"sockets": [sock]},
                                        name="studio_render MCP", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + timeout
        while not self._uvicorn.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                raise OSError(f"The MCP server did not start on {self.host}:{self.port}.")
            time.sleep(0.02)
        return self

    def sessions(self):
        """The ids of the MCP sessions open on this server (clients connected)."""
        # The session manager of the SDK keeps them; no public accessor in mcp 2.3.0
        manager = getattr(self.server, "_session_manager", None)
        return list(getattr(manager, "_server_instances", None) or ())

    @property
    def running(self):
        return self._uvicorn is not None and self._thread is not None and self._thread.is_alive()

    def stop(self, timeout=5):
        if self._uvicorn is not None:
            self._uvicorn.should_exit = True
            self._thread.join(timeout)
            self._uvicorn = None
        if self._socket is not None:
            self._socket.close()
            self._socket = None
