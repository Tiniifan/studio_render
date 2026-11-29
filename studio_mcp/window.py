"""The MCP server of the window, without Qt: started and stopped while the window runs (Options > MCP server, --mcp),
the clients connected, the toasts of what the agents change, and the configuration a client needs to connect.

The window (gui/viewer.py) owns one WindowServer and shows what it says; the tests drive it with an OwnerThread.
"""
import json
import os
import secrets
import sys

from core import app_paths
from studio_mcp.server import DEFAULT_PORT, NAME, Activity, HttpServer, build_server

CLIENTS = {"claude-code": "Claude Code", "claude-desktop": "Claude Desktop", "cursor": "Cursor"}
STDIO = "stdio"
HTTP = "http"


class WindowServer:
    """The streamable HTTP server of a window's controller, every call run through submit (the QtDispatcher).

    start(port) serves (port 0: a free one; fallback: another free port when port is taken, raises OSError
    otherwise), stop() stops; both may be called again while the window runs. The token stays the same for the life
    of the window, so a client configured with it keeps working after a restart of the server. The instance file
    (instances.py) exists while the server runs."""

    def __init__(self, controller, submit):
        self.controller = controller
        self.submit = submit
        self.activity = Activity()
        self.token = secrets.token_urlsafe(32)
        self.http = None
        self._started = None
        controller.project_changed.connect(self._write_instance)
        controller.saved.connect(self._write_instance)

    @property
    def running(self):
        return self.http is not None

    @property
    def url(self):
        return self.http.url if self.http is not None else None

    @property
    def port(self):
        return self.http.port if self.http is not None else None

    def start(self, port=DEFAULT_PORT, fallback=True):
        """Serves on port (restarts when already serving on another one); returns the HttpServer."""
        if self.http is not None:
            if port in (0, self.http.port):
                return self.http
            self.stop()
        server = build_server(self.controller, self.submit, activity=self.activity)
        failure = None
        for candidate in [port] + ([0] if fallback and port else []):
            try:
                self.http = HttpServer(server, candidate, token=self.token).start()
                break
            except OSError as error:
                failure = error
        if self.http is None:
            raise failure
        self._started = None
        self._write_instance()
        print(f"[studio_render] MCP server on {self.http.url}", file=sys.stderr)
        return self.http

    def stop(self):
        if self.http is None:
            return
        from studio_mcp.instances import remove_instance
        http, self.http = self.http, None
        remove_instance()
        http.stop()

    def clients(self):
        """The clients connected: [{"session", "name", "version", "calls", ...}] (empty when not serving)."""
        if self.http is None:
            return []
        return self.activity.clients(self.http.sessions())

    def config(self, client, transport=STDIO):
        return client_config(client, transport, self.url, self.token)

    def _write_instance(self, *_):
        if self.http is None:
            return
        from studio_mcp.instances import WINDOW, write_instance
        written = write_instance(WINDOW, f"window-{os.getpid()}", self.http, self.controller.project.path,
                                 self._started)
        self._started = written["started"]


def stdio_command():
    """(command, args) of the server on stdio: studio_render_cli.exe mcp once built, python console/cli.py mcp otherwise. It
    talks to the window when one serves MCP, and runs without a window otherwise."""
    command = app_paths.cli_command()
    return command[0], command[1:] + ["mcp"]


def client_config(client, transport=STDIO, url=None, token=None):
    """The JSON a client reads to connect, as a dict ({"mcpServers": {"studio_render": {...}}}).

    client: claude-code (.mcp.json of a project, or claude mcp add-json), claude-desktop (claude_desktop_config.json,
    stdio only), cursor (mcp.json). transport: stdio (the console's server: studio_render_cli mcp) or http (this
    window: url and token, valid while the window runs)."""
    if client not in CLIENTS:
        raise ValueError(f"client is one of {', '.join(CLIENTS)}")
    if transport == STDIO:
        command, args = stdio_command()
        entry = {"command": command, "args": args}
        if client == "claude-code":
            entry = {"type": "stdio", **entry}
    elif transport == HTTP:
        if client == "claude-desktop":
            raise ValueError("Claude Desktop starts its servers on stdio: use the stdio configuration")
        if not url or not token:
            raise ValueError("the window does not serve MCP: start the server first")
        entry = {"url": url, "headers": {"Authorization": f"Bearer {token}"}}
        if client == "claude-code":
            entry = {"type": "http", **entry}
    else:
        raise ValueError("transport is stdio or http")
    return {"mcpServers": {NAME: entry}}


def client_config_text(client, transport=STDIO, url=None, token=None):
    return json.dumps(client_config(client, transport, url, token), indent=2)


class ActionDigest:
    """Turns the mutating operations agents call into few toasts: the first of a burst is shown at once, the next
    ones are counted until the window's timer calls tick() (one toast per tick at most).

    add(name) -> the text to show now, or None (counted); tick() -> the text of what was counted, or None (the burst
    is over: the next add shows at once again)."""

    def __init__(self):
        self.counts = {}
        self.throttled = False

    def add(self, name):
        if not self.throttled:
            self.throttled = True
            return self.text({name: 1})
        self.counts[name] = self.counts.get(name, 0) + 1
        return None

    def tick(self):
        if not self.counts:
            self.throttled = False
            return None
        text, self.counts = self.text(self.counts), {}
        return text

    @staticmethod
    def text(counts):
        total = sum(counts.values())
        if total == 1:
            return f"Agent · <b>{next(iter(counts))}</b>"
        ranked = sorted(counts.items(), key=lambda item: -item[1])
        listed = ", ".join(f"{name} ×{count}" if count > 1 else name for name, count in ranked[:3])
        more = f", +{len(ranked) - 3}" if len(ranked) > 3 else ""
        return f"Agent · <b>{total}</b> changes: {listed}{more}"
