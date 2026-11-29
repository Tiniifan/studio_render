"""studio_render_cli: the console of studio_render (python console/cli.py ..., studio_render_cli.exe once built).

Every operation of the registry (ops/) is a command: the operation layer.update is "layer update", its parameters are
options. help --json gives the whole catalog. The built-in commands: help, session, shell, run, mcp, headless.
headless renders a technique without a window or a target and has its own contract (JSON lines, see console/headless.py).

Arguments of a command (the same rule for every operation):
* every parameter is an option --name (with "-" for "_"): --discard-changes, --frame 12;
* the first parameter is also positional when its type is str (or str | None): "project open /path/to/a.srp",
  "docs read guide", "job status job-3". It is given one way or the other, not both;
* bool: --flag / --no-flag; int, float, str: one value; Literal: one of its values; list: one or more values;
  any other type: a JSON value. --args '{"name": value}' gives arguments as JSON (merged under the options);
* a parameter not given is not sent: the operation's default applies;
* an operation returning an image writes it to --out FILE.png (a temporary file by default); the JSON gives its path;
* a long operation shows its progress on stderr (in a terminal); --no-wait (its wait parameter) returns the job.

Targets: what a command acts on.
* --project FILE.srp: in this process. The project is opened, the command runs, and the project is saved when the
  command changed it (--dry-run: never saved; --save-as FILE.srp: saved there). Refused with PROJECT_OPEN_IN_GUI
  (PROJECT_OPEN_IN_SESSION) when a window (a session) has that file open: use --attach (--session).
* --session NAME: a session, a detached process without a window that keeps its project in memory ("session start",
  "session list", "session stop"); --session last is the last session started. The recommended mode for an agent.
* --attach: the window started with gui/main.py --mcp (--window NAME|PID when several run).
* no target: refused with NO_TARGET, which lists the running instances, except for the operations that need no
  project (standalone: docs list, docs read...) which run in this process. A target is never guessed: a command must
  not change a project it was not meant for. (console/cli.py mcp is the exception, see mcp --help.)

Output: --json (the default when stdout is not a terminal) prints one JSON object per command on stdout, the content
of the MCP result: the structured content of a dict (a list or a number as {"result": ...}), {"text": ...} for a text,
the image info with "path" for an image. An error is {code, message, details} on stderr. --human prints readable text.
Exit codes: 0 ok, 2 usage (and INVALID_ARGUMENT, NO_TARGET...), 3 refused or failed (the code in the JSON),
4 engine not installed, 5 unsaved changes, 10 internal error.

The instances (windows and sessions) are found in their instance files (studio_mcp/instances.py).
"""
import argparse
import asyncio
import contextlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import types
import typing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import app_paths  # noqa: E402

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_ERROR = 3
EXIT_ENGINE = 4
EXIT_UNSAVED = 5
EXIT_INTERNAL = 10

USAGE_CODES = {"USAGE", "INVALID_ARGUMENT", "UNKNOWN_OPERATION", "NO_TARGET", "AMBIGUOUS_TARGET"}
EXIT_CODES = {"ENGINE_NOT_INSTALLED": EXIT_ENGINE, "ENGINE_MISSING": EXIT_ENGINE, "UNSAVED_CHANGES": EXIT_UNSAVED,
              "INTERNAL_ERROR": EXIT_INTERNAL}

BUILTINS = {
    "help": "the commands and their options; help --json: the whole catalog",
    "session": "start, list and stop the sessions (processes without a window that keep a project in memory)",
    "shell": "an interactive console on a target",
    "run": "runs a file of commands, one per line",
    "mcp": "MCP server on stdin/stdout for MCP clients (a proxy to a window or a session, or without a window)",
    "headless": "renders of a technique without a window (PNG frames, .mp4), as JSON lines on stdout",
}
LAST = "last"
SESSION_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"
START_TIMEOUT = 120


class CliError(Exception):
    """A refusal of the console itself (usage, target...): {code, message, details} as an operation error."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def to_json(self):
        return {"code": self.code, "message": self.message, "details": self.details}


class _Exit(Exception):
    """argparse wants to end (after --help): the status."""

    def __init__(self, status):
        super().__init__(status)
        self.status = status


def headless_argv(argv):
    """The arguments of headless when argv runs it (only --json / --human before it), else None. headless is routed
    before the parser: its options are its own (argparse's REMAINDER would take its first option for the console's)."""
    for index, word in enumerate(argv):
        if word == "headless":
            return list(argv[index + 1:])
        if word not in ("--json", "--human"):
            return None
    return None


def exit_code(code):
    """The exit code of an error code."""
    if code in USAGE_CODES:
        return EXIT_USAGE
    return EXIT_CODES.get(code, EXIT_ERROR)


def error_json(error):
    if isinstance(error, CliError):
        return error.to_json()
    import ops
    return ops.error_json(error)


# The parser, from the registry

class Parser(argparse.ArgumentParser):
    """An ArgumentParser that raises (CliError USAGE, _Exit) instead of ending the process: the shell goes on."""

    def error(self, message):
        raise CliError("USAGE", f"{self.prog}: {message}", usage=self.format_usage().strip().removeprefix("usage: "))

    def exit(self, status=0, message=None):
        if message:
            sys.stderr.write(message)
        raise _Exit(status)


def _strip(annotation):
    """(annotation without Annotated and None, optional): int | None -> (int, True)."""
    optional = False
    while True:
        origin = typing.get_origin(annotation)
        if origin is typing.Annotated:
            annotation = typing.get_args(annotation)[0]
            continue
        if origin in (typing.Union, types.UnionType):
            args = [arg for arg in typing.get_args(annotation) if arg is not type(None)]
            optional = optional or len(args) < len(typing.get_args(annotation))
            if len(args) == 1:
                annotation = args[0]
                continue
            annotation = typing.Union[tuple(args)]
        return annotation, optional


def json_value(text):
    """A JSON value, or the text itself when it is not JSON."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def _scalar(annotation):
    """argparse keywords (type, choices, metavar) of a single value."""
    if typing.get_origin(annotation) is typing.Literal:
        values = typing.get_args(annotation)
        kind = type(values[0]) if values and all(type(value) is type(values[0]) for value in values) else None
        if kind in (str, int, float):
            return {"type": kind, "choices": list(values)}
        return {"type": json_value, "metavar": "JSON"}
    if annotation in (str, int, float):
        return {"type": annotation, "metavar": {str: "TEXT", int: "INT", float: "NUMBER"}[annotation]}
    return {"type": json_value, "metavar": "JSON"}


def argument_spec(annotation):
    """("bool" | "list" | "value", argparse keywords) of a parameter type."""
    import inspect
    if annotation is inspect.Parameter.empty:
        return "value", {"type": json_value, "metavar": "JSON"}
    annotation, _ = _strip(annotation)
    if annotation is bool:
        return "bool", {}
    if typing.get_origin(annotation) in (list, tuple, set, frozenset):
        args = [arg for arg in typing.get_args(annotation) if arg is not Ellipsis]
        item = _strip(args[0])[0] if args else str
        return "list", dict(_scalar(item), nargs="+")
    return "value", _scalar(annotation)


def positional_param(op):
    """The parameter given as a positional argument: the first one when its type is str (or str | None)."""
    if op.params and _strip(op.params[0].annotation)[0] is str:
        return op.params[0]
    return None


def returns_image(op):
    import ops
    try:
        hints = typing.get_type_hints(op.function)
    except Exception:
        return False
    return hints.get("return") is ops.Image


def option_name(name):
    return "--" + name.replace("_", "-")


def command_words(op):
    """(domain, verb) of the command of an operation, with "-" for "_": layer.align_to_cut -> layer align-to-cut."""
    return op.domain.replace("_", "-"), op.verb.replace(".", "-").replace("_", "-")


def command_of(op):
    return " ".join(command_words(op))


def _param_help(param):
    import ops.registry
    text = param.help or ""
    detail = ops.registry.type_name(param.annotation)
    if param.required:
        detail += ", required"
    elif param.default is not None:
        detail += f", default {json.dumps(param.default, default=str)}"
    return f"{text} [{detail}]".strip()


def _target_options(parser):
    group = parser.add_argument_group("target (see help)")
    group.add_argument("--project", metavar="FILE.srp", default=argparse.SUPPRESS,
                       help="open this project in the console's process, run, save it when changed")
    group.add_argument("--session", metavar="NAME", default=argparse.SUPPRESS,
                       help='the session NAME ("last": the last session started)')
    group.add_argument("--attach", action="store_true", default=argparse.SUPPRESS,
                       help="the window started with gui/main.py --mcp")
    group.add_argument("--window", metavar="NAME|PID", default=argparse.SUPPRESS,
                       help="with --attach, the window when several run")
    group.add_argument("--install-project-engine", dest="install_project_engine", action="store_true",
                       default=argparse.SUPPRESS,
                       help="with --project, install the engine of the project when it is not installed")
    group.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS,
                       help="with --project, never save the project")
    group.add_argument("--save-as", metavar="FILE.srp", default=argparse.SUPPRESS,
                       help="with --project, save the project to this file after the command")


def _output_options(parser):
    group = parser.add_argument_group("output")
    group.add_argument("--json", dest="output", action="store_const", const="json", default=argparse.SUPPRESS,
                       help="one JSON object on stdout, errors as JSON on stderr (the default out of a terminal)")
    group.add_argument("--human", dest="output", action="store_const", const="human", default=argparse.SUPPRESS,
                       help="readable text (the default in a terminal)")


def _add_operation(domain_parsers, op):
    domain, verb = command_words(op)
    aliases = [alias for alias in {op.verb, op.verb.replace(".", "_")} if alias != verb]
    first_line = op.description.split("\n")[0]
    parser = domain_parsers.add_parser(verb, aliases=aliases, help=first_line, description=op.description,
                                       formatter_class=argparse.RawDescriptionHelpFormatter,
                                       prog=f"studio_render_cli {domain} {verb}")
    parser.set_defaults(_command="operation", _operation=op.name)
    positional = positional_param(op)
    group = parser.add_argument_group("arguments")
    try:
        for param in op.params:
            kind, spec = argument_spec(param.annotation)
            option = option_name(param.name)
            if param is positional:
                group.add_argument("_positional", nargs="?", metavar=param.name.upper(), default=argparse.SUPPRESS,
                                   help=f"{_param_help(param)} (or {option})",
                                   **{key: value for key, value in spec.items() if key != "metavar"})
            if kind == "bool":
                group.add_argument(option, dest=param.name, action=argparse.BooleanOptionalAction,
                                   default=argparse.SUPPRESS, help=_param_help(param))
            else:
                group.add_argument(option, dest=param.name, default=argparse.SUPPRESS, help=_param_help(param),
                                   **spec)
        group.add_argument("--args", dest="_args", metavar="JSON", default=argparse.SUPPRESS,
                           help="arguments as a JSON object, under the options")
        if returns_image(op):
            group.add_argument("--out", dest="_out", metavar="FILE.png", default=argparse.SUPPRESS,
                               help="where to write the image (a temporary file by default)")
        _target_options(parser)
        _output_options(parser)
    except argparse.ArgumentError as error:
        raise ValueError(f"{op.name}: a parameter collides with an option of the console: {error}")
    return parser


def build_parser(registry=None):
    """The parser of every command: the operations of the registry and the built-in commands."""
    import ops
    registry = registry or ops.REGISTRY
    parser = Parser(prog="studio_render_cli", formatter_class=argparse.RawDescriptionHelpFormatter,
                    description="The console of studio_render: every operation is a command (domain verb).",
                    epilog="Targets: --project FILE.srp | --session NAME | --attach. Details: help, help --json, "
                           "docs read guide.")
    _target_options(parser)
    _output_options(parser)
    commands = parser.add_subparsers(dest="_domain", metavar="COMMAND", parser_class=Parser)

    # Built-in commands
    help_parser = commands.add_parser("help", help=BUILTINS["help"], prog="studio_render_cli help")
    help_parser.set_defaults(_command="help")
    help_parser.add_argument("words", nargs="*", metavar="COMMAND", help="a command: help layer update")
    _output_options(help_parser)

    session = commands.add_parser("session", help=BUILTINS["session"], prog="studio_render_cli session")
    session_commands = session.add_subparsers(dest="_session", metavar="ACTION", parser_class=Parser)
    session_commands.required = True
    start = session_commands.add_parser("start", help="starts a session (a detached process) and waits until "
                                                      "it serves", prog="studio_render_cli session start")
    start.set_defaults(_command="session start")
    start.add_argument("--project", metavar="FILE.srp", default=argparse.SUPPRESS, help="project to open")
    start.add_argument("--name", help="name of the session (the project's name, or 'session', by default)")
    start.add_argument("--engine", help="engine of the empty project (without --project)")
    start.add_argument("--install-engine", action="store_true", default=argparse.SUPPRESS,
                       help="install the engine of the project when it is not installed")
    start.add_argument("--timeout", type=float, default=START_TIMEOUT, help="seconds to wait for the session")
    _output_options(start)
    listing = session_commands.add_parser("list", help="the running sessions and windows",
                                          prog="studio_render_cli session list")
    listing.set_defaults(_command="session list")
    _output_options(listing)
    stop = session_commands.add_parser("stop", help="stops a session (refused when it has unsaved changes)",
                                       prog="studio_render_cli session stop")
    stop.set_defaults(_command="session stop")
    stop.add_argument("name", nargs="?", default=LAST, help="the session (the last one started by default)")
    stop.add_argument("--all", action="store_true", help="every session")
    stop.add_argument("--discard-changes", action="store_true", help="stop even when the project has changes")
    stop.add_argument("--kill", action="store_true", help="end the process when it does not stop")
    _output_options(stop)
    serve = session_commands.add_parser("serve", prog="studio_render_cli session serve")     # internal: the process
    serve.set_defaults(_command="session serve")
    serve.add_argument("--name", required=True)
    serve.add_argument("--project")
    serve.add_argument("--engine")
    serve.add_argument("--install-engine", action="store_true")

    shell = commands.add_parser("shell", help=BUILTINS["shell"], prog="studio_render_cli shell",
                                description="An interactive console: one command per line, on the target given "
                                            "here (a line may give its own). help, help COMMAND, exit.")
    shell.set_defaults(_command="shell")
    _target_options(shell)
    _output_options(shell)

    run = commands.add_parser("run", help=BUILTINS["run"], prog="studio_render_cli run",
                              description="Runs a file of commands, one per line (# starts a comment line), on the "
                                          "target given here (a line may give its own). Stops at the first error.")
    run.set_defaults(_command="run")
    run.add_argument("file", help="the file of commands")
    run.add_argument("--keep-going", action="store_true", help="go on after an error (the exit code is the first "
                                                               "error's)")
    _target_options(run)
    _output_options(run)

    mcp = commands.add_parser("mcp", help=BUILTINS["mcp"], prog="studio_render_cli mcp",
                              formatter_class=argparse.RawDescriptionHelpFormatter,
                              description="MCP server on stdin/stdout, for the MCP clients (claude mcp add "
                                          "studio_render -- studio_render_cli mcp).\n\n"
                                          "--session NAME / --attach: a transparent proxy to that session or window.\n"
                                          "No target: a proxy to the window when exactly one window started with "
                                          "--mcp runs (the\nuser opted in), else the server without a window in "
                                          "this process (--headless forces it), or a\nnew window (--gui). Several "
                                          "windows: AMBIGUOUS_TARGET.")
    mcp.set_defaults(_command="mcp")
    mcp.add_argument("--session", metavar="NAME", default=argparse.SUPPRESS, help="proxy to this session")
    mcp.add_argument("--attach", action="store_true", default=argparse.SUPPRESS, help="proxy to the window")
    mcp.add_argument("--window", metavar="NAME|PID", default=argparse.SUPPRESS, help="the window when several run")
    mode = mcp.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true", help="always serve in this process, without a window")
    mode.add_argument("--gui", action="store_true", help="no window runs: start one (gui/main.py --mcp) and proxy to it")
    mcp.add_argument("--engine", help="engine of the empty project (without a window)")

    headless = commands.add_parser("headless", help=BUILTINS["headless"], prog="studio_render_cli headless",
                                   add_help=False)
    headless.set_defaults(_command="headless")
    headless.add_argument("args", nargs=argparse.REMAINDER, help="headless --help: its operations and options")

    # The operations, by domain
    domains = {}
    for op in registry.list():
        domain, _ = command_words(op)
        if domain in BUILTINS:
            raise ValueError(f"{op.name}: the domain {domain} is a built-in command of the console")
        if domain not in domains:
            names = sorted({each.verb for each in registry.list() if command_words(each)[0] == domain})
            domain_parser = commands.add_parser(domain, help=f"operations: {', '.join(names)}",
                                                aliases=[op.domain] if op.domain != domain else [],
                                                prog=f"studio_render_cli {domain}")
            domains[domain] = domain_parser.add_subparsers(dest="_verb", metavar="VERB", parser_class=Parser)
            domains[domain].required = True
        _add_operation(domains[domain], op)
    return parser


def operation_arguments(op, ns):
    """The JSON arguments of an operation from the parsed command line."""
    arguments = {}
    if hasattr(ns, "_args"):
        arguments = json_value(ns._args)
        if not isinstance(arguments, dict):
            raise CliError("USAGE", "--args takes a JSON object.", args=ns._args)
    positional = positional_param(op)
    for param in op.params:
        if hasattr(ns, param.name):
            arguments[param.name] = getattr(ns, param.name)
    if positional is not None and hasattr(ns, "_positional"):
        if hasattr(ns, positional.name):
            raise CliError("USAGE", f"{positional.name} is given twice (as an argument and as "
                                    f"{option_name(positional.name)}).")
        arguments[positional.name] = ns._positional
    missing = [param.name for param in op.params if param.required and param.name not in arguments]
    if missing:
        raise CliError("USAGE", f"{command_of(op)}: missing {', '.join(option_name(name) for name in missing)}.",
                       missing=missing)
    return arguments


def catalog(registry=None):
    """help --json: the commands with their operation, parameters and options, the resources, the conventions."""
    import ops
    from core.version import VERSION
    registry = registry or ops.REGISTRY
    commands = []
    for op in registry.list():
        data = op.to_json()
        positional = positional_param(op)
        for param in data["params"]:
            param["option"] = option_name(param["name"])
            if argument_spec(op.params[[p.name for p in op.params].index(param["name"])].annotation)[0] == "bool":
                param["option"] += f" / --no-{param['option'][2:]}"
            param["positional"] = positional is not None and param["name"] == positional.name
        data = dict({"command": command_of(op)}, **data)
        data["image"] = returns_image(op)
        commands.append(data)
    return {
        "program": "studio_render_cli",
        "version": VERSION,
        "commands": commands,
        "builtins": [{"command": name, "description": text} for name, text in BUILTINS.items()],
        "resources": registry.catalog()["resources"],
        "targets": {"--project FILE.srp": "in the console's process: open, run, save when changed (--dry-run, "
                                          "--save-as)",
                    "--session NAME": "a session (session start); --session last: the last session started",
                    "--attach": "the window started with gui/main.py --mcp (--window NAME|PID when several run)",
                    "none": "NO_TARGET, except the standalone commands, which run in the console's process"},
        "exit_codes": {"0": "ok", "2": "usage", "3": "refused or failed (code in the JSON)",
                       "4": "engine not installed", "5": "unsaved changes", "10": "internal error"},
    }


# Targets

class LocalTarget:
    """A controller in this process (its owner is an OwnerThread), with the project of path open (an empty project
    without path). The project is saved after a command that changed it (see call)."""

    def __init__(self, registry, path=None, install_engine=False, engine=None):
        from core.controller import StudioController
        from studio_mcp.dispatch import OwnerThread
        self.registry = registry
        self.path = os.path.abspath(path) if path else None
        self.owner = OwnerThread()
        try:
            self.controller = self.owner.submit(lambda: StudioController(engine, call_on_owner=self.owner)).result()
            if self.path:
                if not os.path.isfile(self.path):
                    raise CliError("FILE_NOT_FOUND", f"{self.path} does not exist.", path=self.path)
                self.owner.submit(self.controller.open_project, self.path, install_engine=install_engine).result()
        except BaseException:
            self.close()
            raise

    @property
    def label(self):
        return self.path or "the console's process"

    def call(self, name, arguments, progress=None, dry_run=False, save_as=None):
        """The CallToolResult of an operation; with a project, then saved (save_as, or its file when the operation
        changed it, unless dry_run)."""
        import ops
        from studio_mcp.server import tool_result
        try:
            op = self.registry.get(name)
            result = asyncio.run(ops.invoke(self.registry, name, arguments, self.controller, self.owner.submit,
                                            progress))
            if self.path:
                if save_as:
                    self.owner.submit(self.controller.save_project, os.path.abspath(save_as)).result()
                elif op.mutates and not dry_run and self.owner.submit(self.controller.has_unsaved_changes).result():
                    self.owner.submit(self.controller.save_project).result()
        except Exception as error:
            return error_result(error)
        return tool_result(result)

    def close(self):
        self.owner.stop()
        if "model" in sys.modules:
            sys.modules["model"].shutdown_pool()


def error_result(error):
    """The tool error of an exception, as the MCP server sends it (without printing anything)."""
    import mcp_types
    data = json.loads(json.dumps(error_json(error), ensure_ascii=False, default=str))
    return mcp_types.CallToolResult(content=[mcp_types.TextContent(type="text", text=json.dumps(data))],
                                    structured_content=data, is_error=True)


@contextlib.asynccontextmanager
async def remote_client(instance, name="studio_render_cli"):
    """An MCP client connected to an instance (its url and token); name is the client the window lists."""
    import httpx2
    import mcp_types
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    from core.version import VERSION
    headers = {"Authorization": f"Bearer {instance['token']}"}
    info = mcp_types.Implementation(name=name, version=VERSION)
    async with httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30, read=None)) as http:
        async with Client(streamable_http_client(instance["url"], http_client=http), client_info=info) as client:
            yield client


def _describe(instance):
    project = instance.get("project") or "untitled project"
    return f"{instance['kind']} {instance['name']} (pid {instance['pid']}, {project})"


class RemoteTarget:
    """A window or a session, through MCP over HTTP (one connection per command)."""

    def __init__(self, instance):
        self.instance = instance

    @property
    def label(self):
        return _describe(self.instance)

    def call(self, name, arguments, progress=None, dry_run=False, save_as=None):
        import ops
        try:
            tool = ops.REGISTRY.get(name).tool_name
        except Exception:
            tool = name.replace(".", "_")
        return asyncio.run(self._call(tool, arguments, progress))

    async def _call(self, tool, arguments, progress):
        try:
            async with remote_client(self.instance) as client:
                return await client.call_tool(tool, arguments, progress_callback=progress)
        except Exception as error:
            return error_result(unreachable(self.instance, error))

    def close(self):
        pass


def unreachable(instance, error):
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return CliError("INSTANCE_UNREACHABLE", f"{_describe(instance)} does not answer at {instance['url']}: "
                                            f"{type(error).__name__}: {error}", instance=_public(instance))


def _public(instance):
    from studio_mcp.instances import public
    return public(instance)


def find_session(name):
    """The running session of a name ("last": the last one started), or SESSION_NOT_FOUND."""
    from studio_mcp.instances import SESSION, list_instances
    sessions = list_instances(SESSION)
    if name == LAST:
        if not sessions:
            raise CliError("SESSION_NOT_FOUND", "No session runs: start one with session start.")
        return sessions[-1]
    for session in sessions:
        if session["name"] == name:
            return session
    raise CliError("SESSION_NOT_FOUND", f"No session {name} runs.", session=name,
                   sessions=[session["name"] for session in sessions])


def find_window(name=None):
    """The running window (of a name or a pid when given), or WINDOW_NOT_FOUND / AMBIGUOUS_TARGET."""
    from studio_mcp.instances import WINDOW, list_instances
    windows = list_instances(WINDOW)
    if name is not None:
        windows = [window for window in windows if name in (window["name"], str(window["pid"]))]
    if not windows:
        raise CliError("WINDOW_NOT_FOUND", "No window serves MCP" + (f" as {name}" if name else "") +
                       ": start studio_render with --mcp (or Options > MCP server).")
    if len(windows) > 1:
        raise CliError("AMBIGUOUS_TARGET", "Several windows serve MCP: choose one with --window NAME|PID.",
                       windows=[_public(window) for window in windows])
    return windows[0]


def check_project_free(path):
    """PROJECT_OPEN_IN_GUI / PROJECT_OPEN_IN_SESSION when a window or a session has the .srp open."""
    from studio_mcp.instances import WINDOW, list_instances, same_file
    for instance in list_instances():
        if same_file(instance.get("project"), path):
            if instance["kind"] == WINDOW:
                raise CliError("PROJECT_OPEN_IN_GUI", f"{path} is open in the window {instance['name']}: send the "
                               "command to it with --attach instead, or close it there.", path=path,
                               window=_public(instance))
            raise CliError("PROJECT_OPEN_IN_SESSION", f"{path} is open in the session {instance['name']}: use "
                           f"--session {instance['name']} instead, or stop it.", path=path, session=_public(instance))


def no_target(op_name):
    from studio_mcp.instances import list_instances
    running = list_instances()
    if running:
        listing = "; ".join(f"{_describe(each)}: " + (f"--session {each['name']}" if each["kind"] == "session"
                                                       else "--attach") for each in running)
        text = f" Running: {listing}."
    else:
        text = " Nothing runs: start a session (session start --project FILE.srp) or use --project FILE.srp."
    return CliError("NO_TARGET", f"{op_name} needs a target: --project FILE.srp, --session NAME (--session last) "
                                 f"or --attach.{text}", instances=[_public(each) for each in running])


# Output

def result_data(result, out=None):
    """(JSON object, exit code) of a CallToolResult; an image is written to out (a temporary file by default)."""
    import base64
    if result.is_error:
        data = result.structured_content
        if not isinstance(data, dict) or "code" not in data:
            text = "".join(content.text for content in result.content if content.type == "text")
            data = {"code": "INTERNAL_ERROR", "message": text, "details": {}}
        return data, exit_code(data["code"])
    images = [content for content in result.content if content.type == "image"]
    if images:
        image = images[0]
        if out:
            path = os.path.abspath(out)
            os.makedirs(os.path.dirname(path), exist_ok=True)
        else:
            extension = {"image/png": ".png", "image/jpeg": ".jpg"}.get(image.mime_type, ".bin")
            handle, path = tempfile.mkstemp(prefix="studio_render_", suffix=extension)
            os.close(handle)
        with open(path, "wb") as stream:
            stream.write(base64.b64decode(image.data))
        return dict(result.structured_content or {}, path=path, mime_type=image.mime_type), EXIT_OK
    if result.structured_content is not None:
        return result.structured_content, EXIT_OK
    return {"text": "".join(content.text for content in result.content if content.type == "text")}, EXIT_OK


def _human_value(value):
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def human_lines(data, indent=0):
    """Readable lines of a JSON value."""
    pad = " " * indent
    lines = []
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, (dict, list)) and value and len(_human_value(value)) > 80 - indent:
                lines.append(f"{pad}{key}:")
                lines += human_lines(value, indent + 2)
            else:
                lines.append(f"{pad}{key}: {_human_value(value)}")
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item:
                inner = human_lines(item, indent + 2)
                lines.append(f"{pad}- {inner[0].lstrip()}")
                lines += inner[1:]
            else:
                lines.append(f"{pad}- {_human_value(item)}")
    else:
        lines.append(f"{pad}{_human_value(data)}")
    return lines


class ProgressBar:
    """The progress of a long operation on stderr, in a terminal."""

    def __init__(self, stream, label):
        self.stream = stream
        self.label = label
        self.shown = False

    async def __call__(self, done, total=None, message=None):
        if total:
            filled = int(24 * min(1.0, done / total))
            bar = f"[{'#' * filled}{'.' * (24 - filled)}] {done:g}/{total:g}"
        else:
            bar = f"[{done:g}]"
        text = f"{self.label} {bar} {message or ''}"[:110]
        self.stream.write(f"\r{text:<110}")
        self.stream.flush()
        self.shown = True

    def finish(self):
        if self.shown:
            self.stream.write("\r" + " " * 110 + "\r")
            self.stream.flush()


# The console

def _split(line):
    """The words of a command line: quotes group words, backslashes stay (Windows paths)."""
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split = True
    lexer.escape = ""
    lexer.commenters = ""
    return list(lexer)


def _wanted_output(argv):
    for word in reversed(argv):
        if word in ("--json", "--human"):
            return word[2:]
    return None


TARGET_KEYS = ("project", "session", "attach", "window", "install_project_engine", "dry_run", "save_as")


class Console:
    """Runs commands (lists of words): one for the command line, many for shell and run.

    base: the target options of shell / run, for the lines that give none. The targets are kept until close()
    (a --project opened once in a shell)."""

    def __init__(self, registry=None, output=None, stdout=None, stderr=None, base=None):
        import ops
        self.registry = registry or ops.REGISTRY
        self.parser = build_parser(self.registry)
        self.output = output
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr
        self.base = base or {}
        self.targets = {}
        self.nested = False         # in a shell or a script: no shell, run, mcp, session serve

    def mode(self, ns=None, argv=()):
        wanted = getattr(ns, "output", None) or _wanted_output(argv) or self.output
        if wanted:
            return wanted
        return "human" if self.stdout.isatty() else "json"

    def emit(self, data, mode, text=None):
        if mode == "json":
            self.stdout.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")
        elif text is not None:
            self.stdout.write(text if text.endswith("\n") else text + "\n")
        else:
            self.stdout.write("\n".join(human_lines(data)) + "\n")
        self.stdout.flush()

    def fail(self, error, mode):
        """Prints an error ({code, message, details} or an exception) on stderr; returns its exit code."""
        data = error if isinstance(error, dict) else error_json(error)
        if mode == "json":
            self.stderr.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")
        else:
            lines = [f"error {data['code']}: {data['message']}"]
            details = {key: value for key, value in (data.get("details") or {}).items() if key != "traceback"}
            lines += ["  " + line for line in human_lines(details)] if details else []
            if data["code"] == "INTERNAL_ERROR" and data.get("details", {}).get("traceback"):
                lines.append("".join(data["details"]["traceback"]).rstrip())
            self.stderr.write("\n".join(lines) + "\n")
        self.stderr.flush()
        return exit_code(data["code"])

    def execute(self, argv):
        """Runs one command; returns its exit code."""
        argv = list(argv)
        ns = None
        try:
            rest = headless_argv(argv)
            if rest is not None:
                return self.headless(rest)
            ns = self.parser.parse_args(argv)
            command = getattr(ns, "_command", None)
            if command is None:
                if self.nested:
                    raise CliError("USAGE", "Give a command (help lists them).")
                self.stdout.write(self.parser.format_help())
                return EXIT_OK
            return self.dispatch(command, ns)
        except _Exit as end:
            return end.status
        except KeyboardInterrupt:
            return self.fail(CliError("CANCELLED", "Interrupted."), self.mode(ns, argv))
        except Exception as error:
            return self.fail(error, self.mode(ns, argv))

    def dispatch(self, command, ns):
        if command == "operation":
            return self.run_operation(ns)
        if command == "help":
            return self.help(ns)
        if command in ("shell", "run", "mcp", "session serve") and self.nested:
            raise CliError("USAGE", f"{command} cannot run inside a shell or a script.")
        if command == "session start":
            return self.emit_result(session_start(ns), ns)
        if command == "session list":
            from studio_mcp.instances import SESSION, list_instances
            running = list_instances()
            sessions = [each for each in running if each["kind"] == SESSION]
            return self.emit_result({"instances": [_public(each) for each in running],
                                     "last_session": sessions[-1]["name"] if sessions else None}, ns)
        if command == "session stop":
            return self.emit_result(session_stop(ns), ns)
        if command == "session serve":
            return session_serve(ns)
        if command == "shell":
            return shell(self, ns)
        if command == "run":
            return run_file(self, ns)
        if command == "mcp":
            return mcp_command(ns)
        if command == "headless":
            return self.headless(ns.args)
        raise CliError("USAGE", f"Unknown command {command}.")

    def headless(self, argv):
        """headless: its own JSON lines on the real stdout (see console/headless.py)."""
        if self.nested:
            raise CliError("USAGE", "headless cannot run inside a shell or a script.")
        from console import headless
        return headless.main(argv)

    def emit_result(self, data, ns):
        self.emit(data, self.mode(ns))
        return EXIT_OK

    def help(self, ns):
        mode = self.mode(ns)
        words = ns.words
        if not words:
            if mode == "json":
                return self.emit_result(catalog(self.registry), ns)
            lines = [self.parser.format_usage().rstrip(), "", "Built-in commands:"]
            lines += [f"  {name:<22} {text}" for name, text in BUILTINS.items()]
            domain = None
            for op in self.registry.list():
                if op.domain != domain:
                    domain = op.domain
                    lines += ["", f"{command_words(op)[0]}:"]
                first = op.description.split("\n")[0]
                lines.append(f"  {command_of(op):<22} {first[:96]}")
            lines += ["", "Targets: --project FILE.srp | --session NAME (--session last) | --attach. Exit codes: 0 ok, "
                      "2 usage, 3 refused, 4 engine, 5 unsaved, 10 internal.",
                      "help COMMAND: its options. help --json: the whole catalog. docs read guide: the guide."]
            self.emit(None, "human", "\n".join(lines))
            return EXIT_OK
        if words == ["headless"]:
            from console import headless
            self.emit(None, "human", headless.build_parser().format_help())
            return EXIT_OK
        if len(words) == 1 and words[0] in BUILTINS:
            try:
                self.parser.parse_args([words[0], "--help"])
            except _Exit:
                pass
            return EXIT_OK
        name = ".".join(words)
        op = next((each for each in self.registry.list()
                   if command_of(each) == " ".join(words) or each.name in (name, " ".join(words))
                   or each.tool_name == name), None)
        if op is None:
            domain_ops = [command_of(each) for each in self.registry.list() if command_words(each)[0] == words[0]]
            if len(words) == 1 and domain_ops:
                if mode == "json":
                    return self.emit_result({"commands": [entry for entry in catalog(self.registry)["commands"]
                                                          if entry["command"] in domain_ops]}, ns)
                self.emit(None, "human", "\n".join(domain_ops))
                return EXIT_OK
            raise CliError("USAGE", f"There is no command {' '.join(words)} (help lists them).")
        if mode == "json":
            entry = next(entry for entry in catalog(self.registry)["commands"] if entry["name"] == op.name)
            return self.emit_result(entry, ns)
        try:
            self.parser.parse_args(list(command_words(op)) + ["--help"])
        except _Exit:
            pass
        return EXIT_OK

    def target_options(self, ns):
        given = {key: getattr(ns, key) for key in TARGET_KEYS if hasattr(ns, key)}
        if not any(key in given for key in ("project", "session", "attach", "window")):
            given = dict(self.base, **{key: value for key, value in given.items()})
        return given

    def target(self, options, op=None):
        """The target of a command (kept for the next commands)."""
        chosen = [key for key in ("project", "session", "attach") if options.get(key)]
        if options.get("window") and "attach" not in chosen:
            chosen.append("attach")
        if len(chosen) > 1:
            raise CliError("USAGE", "Give one target: --project, --session or --attach.")
        if not chosen:
            if options.get("dry_run") or options.get("save_as"):
                raise CliError("USAGE", "--dry-run and --save-as go with --project.")
            if op is not None and op.standalone:
                return self._kept(("local",), lambda: LocalTarget(self.registry))
            raise no_target(command_of(op) if op else "This command")
        if chosen[0] != "project" and (options.get("dry_run") or options.get("save_as")):
            raise CliError("USAGE", "--dry-run and --save-as go with --project.")
        if options.get("dry_run") and options.get("save_as"):
            raise CliError("USAGE", "--dry-run and --save-as cannot go together.")
        if chosen[0] == "project":
            path = os.path.abspath(options["project"])
            check_project_free(path)
            return self._kept(("project", os.path.normcase(path)),
                              lambda: LocalTarget(self.registry, path, bool(options.get("install_project_engine"))))
        if chosen[0] == "session":
            return RemoteTarget(find_session(options["session"]))
        return RemoteTarget(find_window(options.get("window")))

    def _kept(self, key, make):
        if key not in self.targets:
            with contextlib.redirect_stdout(self.stderr):
                self.targets[key] = make()
        return self.targets[key]

    def run_operation(self, ns):
        op = self.registry.get(ns._operation)
        mode = self.mode(ns)
        arguments = operation_arguments(op, ns)
        options = self.target_options(ns)
        target = self.target(options, op)
        progress = ProgressBar(self.stderr, command_of(op)) if op.long and self.stderr.isatty() else None
        try:
            with contextlib.redirect_stdout(self.stderr):
                result = target.call(op.name, arguments, progress, bool(options.get("dry_run")),
                                     options.get("save_as"))
        finally:
            if progress is not None:
                progress.finish()
        data, code = result_data(result, getattr(ns, "_out", None))
        if code != EXIT_OK:
            return self.fail(data, mode)
        if mode == "human" and set(data) == {"text"}:
            self.emit(data, mode, data["text"])
        elif mode == "human" and "path" in data and "mime_type" in data:
            self.emit(data, mode, f"{data['path']}  " + " ".join(f"{key}={value}" for key, value in data.items()
                                                                 if key not in ("path", "mime_type")))
        else:
            self.emit(data, mode)
        return EXIT_OK

    def close(self):
        for target in self.targets.values():
            target.close()
        self.targets.clear()


# Sessions

def cli_command():
    """The command that runs this console: studio_render_cli.exe once built, python console/cli.py otherwise."""
    return app_paths.cli_command()


def window_command():
    return app_paths.window_command()


def spawn_detached(command, log_path, console=False):
    """Starts a process that outlives this one, its output in log_path; returns the Popen."""
    stream = open(log_path, "w", encoding="utf-8") if log_path else subprocess.DEVNULL
    keywords = {"stdin": subprocess.DEVNULL, "stdout": stream, "stderr": subprocess.STDOUT, "cwd": app_paths.app_folder(),
                "close_fds": True}
    try:
        if sys.platform != "win32":
            return subprocess.Popen(command, start_new_session=True, **keywords)
        # A hidden console of its own (its worker processes share it), out of the job of this console when allowed
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | (0 if console else subprocess.CREATE_NO_WINDOW)
        try:
            return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **keywords)
        except OSError:
            return subprocess.Popen(command, creationflags=flags, **keywords)
    finally:
        if log_path:
            stream.close()


def _wait_instance(process, kind, timeout, log_path=None):
    """The instance file of a process started by spawn_detached, once it serves; its error when it ended first."""
    from studio_mcp.instances import list_instances
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [each for each in list_instances(kind) if each["pid"] == process.pid]
        if found:
            return found[0]
        if process.poll() is not None:
            error = _last_error(log_path)
            if error:
                raise CliError(error.get("code", "START_FAILED"), error.get("message", ""),
                               **(error.get("details") or {}))
            raise CliError("START_FAILED", f"The {kind} ended at its start (exit code {process.returncode}); see "
                                           f"{log_path}.", log=log_path)
        time.sleep(0.1)
    raise CliError("START_TIMEOUT", f"The {kind} did not serve within {timeout:g} seconds (pid {process.pid}, still "
                                    f"running); see {log_path}.", pid=process.pid, log=log_path)


def _last_error(log_path):
    """The last {"error": {...}} line of a session log."""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as stream:
            lines = stream.read().splitlines()
    except (OSError, TypeError):
        return None
    for line in reversed(lines):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            return data["error"]
    return None


def session_start(ns):
    from studio_mcp.instances import SESSION, instances_folder, list_instances
    project = getattr(ns, "project", None)
    if project:
        project = os.path.abspath(project)
        if not os.path.isfile(project):
            raise CliError("FILE_NOT_FOUND", f"{project} does not exist.", path=project)
        check_project_free(project)
    names = {each["name"] for each in list_instances(SESSION)}
    if ns.name:
        if not re.fullmatch(SESSION_NAME, ns.name) or ns.name == LAST:
            raise CliError("USAGE", f"{ns.name} is not a session name: letters, digits, _ . - (not {LAST}).")
        if ns.name in names:
            raise CliError("SESSION_EXISTS", f"A session {ns.name} already runs.", session=ns.name)
        name = ns.name
    else:
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(os.path.basename(project))[0]) if project else ""
        stem = stem.lstrip("_.-")[:56] or "session"
        if stem == LAST:
            stem = "session"
        name, index = stem, 2
        while name in names:
            name, index = f"{stem}-{index}", index + 1
    folder = instances_folder()
    os.makedirs(folder, exist_ok=True)
    log_path = os.path.join(folder, f"session-{name}.log")
    command = cli_command() + ["session", "serve", "--name", name]
    if project:
        command += ["--project", project]
    if ns.engine:
        command += ["--engine", ns.engine]
    if getattr(ns, "install_engine", False):
        command += ["--install-engine"]
    process = spawn_detached(command, log_path)
    instance = _wait_instance(process, SESSION, ns.timeout, log_path)
    return dict(_public(instance), log=log_path)


def session_serve(ns):
    """The process of a session (session start runs it): serves until session stop."""
    import studio_mcp

    def ready(instance):
        print(json.dumps({"ready": _public(instance)}), flush=True)

    try:
        return studio_mcp.serve_session(ns.name, ns.project, ns.engine, ns.install_engine, ready=ready)
    except Exception as error:
        data = error_json(error)
        print(json.dumps({"error": data}, default=str), flush=True)
        return exit_code(data["code"])


def _stop_one(instance, discard_changes, kill):
    import httpx2
    from studio_mcp.instances import pid_alive, remove_instance
    port = instance.get("port")
    url = f"http://{instance.get('host', '127.0.0.1')}:{port}/shutdown"
    try:
        response = httpx2.post(url, json={"discard_changes": discard_changes}, timeout=30,
                               headers={"Authorization": f"Bearer {instance['token']}"})
        answer = response.json()
        if response.status_code == 409:
            raise CliError(answer.get("code", "REFUSED"), answer.get("message", ""), **(answer.get("details") or {}))
        if response.status_code != 200:
            raise CliError("STOP_FAILED", f"{_describe(instance)} answered {response.status_code}.", answer=answer)
    except CliError:
        raise
    except Exception as error:
        if not kill:
            raise unreachable(instance, error)
    deadline = time.monotonic() + 15
    while pid_alive(instance["pid"]) and time.monotonic() < deadline:
        time.sleep(0.1)
    if pid_alive(instance["pid"]):
        if not kill:
            raise CliError("STOP_FAILED", f"{_describe(instance)} did not end: stop it with --kill.",
                           instance=_public(instance))
        import signal
        os.kill(instance["pid"], signal.SIGTERM)
        remove_instance(instance["pid"])
    return _public(instance)


def session_stop(ns):
    from studio_mcp.instances import SESSION, list_instances
    sessions = list_instances(SESSION) if ns.all else [find_session(ns.name)]
    stopped, errors = [], []
    for instance in sessions:
        try:
            stopped.append(_stop_one(instance, ns.discard_changes, ns.kill))
        except CliError as error:
            if not ns.all:
                raise
            errors.append(dict(error.to_json(), session=instance["name"]))
    if errors:
        raise CliError(errors[0]["code"], f"{len(errors)} session(s) did not stop: {errors[0]['message']}",
                       stopped=stopped, errors=errors)
    return {"stopped": stopped}


# shell and run

def _base_options(ns):
    return {key: getattr(ns, key) for key in TARGET_KEYS if hasattr(ns, key)}


def _sub_console(console, ns):
    sub = Console(console.registry, getattr(ns, "output", None) or console.output, console.stdout, console.stderr,
                  _base_options(ns))
    sub.nested = True
    return sub


def _setup_readline(console):
    """History and completion when readline (pyreadline3 on Windows) is installed; None otherwise."""
    try:
        import readline
    except ImportError:
        return None
    from studio_mcp.instances import instances_folder
    history = os.path.join(os.path.dirname(instances_folder()), "cli_history")
    try:
        readline.read_history_file(history)
    except (OSError, AttributeError):
        pass
    words = {}
    for op in console.registry.list():
        domain, verb = command_words(op)
        words.setdefault(domain, {})[verb] = [option_name(param.name) for param in op.params]
    for name in BUILTINS:
        words.setdefault(name, {})

    def complete(text, state):
        line = readline.get_line_buffer().split()
        if not line or (len(line) == 1 and not readline.get_line_buffer().endswith(" ")):
            choices = sorted(words) + ["exit"]
        elif len(line) == 1 or (len(line) == 2 and not readline.get_line_buffer().endswith(" ")):
            choices = sorted(words.get(line[0], {}))
        else:
            choices = words.get(line[0], {}).get(line[1], []) + ["--json", "--human"]
        matches = [choice for choice in choices if choice.startswith(text)]
        return matches[state] if state < len(matches) else None

    readline.set_completer(complete)
    readline.parse_and_bind("tab: complete")
    return lambda: _save_history(readline, history)


def _save_history(readline, path):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        readline.write_history_file(path)
    except (OSError, AttributeError):
        pass


def shell(console, ns):
    sub = _sub_console(console, ns)
    save_history = _setup_readline(sub)
    options = _base_options(ns)
    where = (f"--session {options['session']}" if options.get("session") else
             "the window" if options.get("attach") or options.get("window") else
             options.get("project") or "no target (standalone commands only)")
    if sys.stdin.isatty():
        console.stderr.write(f"studio_render shell on {where}. help, help COMMAND, exit.\n")
    last = EXIT_OK
    try:
        while True:
            try:
                line = input("studio_render> " if sys.stdin.isatty() else "")
            except EOFError:
                break
            except KeyboardInterrupt:
                console.stderr.write("\n")
                continue
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line in ("exit", "quit"):
                break
            try:
                words = _split(line)
            except ValueError as error:
                last = sub.fail(CliError("USAGE", f"{error}: {line}"), sub.mode())
                continue
            last = sub.execute(words)
    finally:
        sub.close()
        if save_history is not None:
            save_history()
    return last


def run_file(console, ns):
    try:
        with open(ns.file, encoding="utf-8-sig") as stream:
            lines = stream.read().splitlines()
    except OSError as error:
        raise CliError("FILE_NOT_FOUND", f"{ns.file} cannot be read: {error}", path=ns.file)
    sub = _sub_console(console, ns)
    first_error = EXIT_OK
    try:
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                words = _split(line)
            except ValueError as error:
                code = sub.fail(CliError("USAGE", f"line {number}: {error}", line=number), sub.mode())
            else:
                code = sub.execute(words)
            if code != EXIT_OK:
                first_error = first_error or code
                if not ns.keep_going:
                    break
    finally:
        sub.close()
    return first_error


# mcp

def build_proxy(upstream):
    """A low level MCP server that forwards tools, resources, prompts and progress to the client upstream."""
    import mcp_types
    from mcp.server.lowlevel import Server

    from studio_mcp.server import NAME

    async def list_tools(ctx, params):
        return await upstream.list_tools(cursor=params.cursor if params else None)

    async def call_tool(ctx, params):
        async def progress(done, total, message):
            await ctx.session.report_progress(done, total, message)

        try:
            return await upstream.call_tool(params.name, params.arguments or {}, progress_callback=progress)
        except Exception as error:
            return error_result(CliError("INSTANCE_UNREACHABLE", f"The studio_render instance does not answer: "
                                                                 f"{type(error).__name__}: {error}"))

    async def list_resources(ctx, params):
        return await upstream.list_resources(cursor=params.cursor if params else None)

    async def list_resource_templates(ctx, params):
        return await upstream.list_resource_templates(cursor=params.cursor if params else None)

    async def read_resource(ctx, params):
        return await upstream.read_resource(str(params.uri))

    async def list_prompts(ctx, params):
        return await upstream.list_prompts(cursor=params.cursor if params else None)

    async def get_prompt(ctx, params):
        return await upstream.get_prompt(params.name, params.arguments)

    info = upstream.server_info
    return Server(NAME, version=getattr(info, "version", "") or "", title="studio_render",
                  instructions=upstream.instructions, on_list_tools=list_tools, on_call_tool=call_tool,
                  on_list_resources=list_resources, on_list_resource_templates=list_resource_templates,
                  on_read_resource=read_resource, on_list_prompts=list_prompts, on_get_prompt=get_prompt)


async def proxy(instance):
    """Serves stdin/stdout as a transparent proxy of an instance, until the client closes them."""
    from studio_mcp.server import run_stdio
    async with remote_client(instance, "studio_render_cli mcp") as upstream:
        await run_stdio(build_proxy(upstream))


def start_window(timeout=START_TIMEOUT):
    """Starts a window serving MCP (gui/main.py --mcp) and returns its instance once it serves."""
    from studio_mcp.instances import WINDOW, instances_folder
    os.makedirs(instances_folder(), exist_ok=True)
    log_path = os.path.join(instances_folder(), "window-start.log")
    process = spawn_detached(window_command() + ["--mcp"], log_path)
    return _wait_instance(process, WINDOW, timeout, log_path)


def mcp_command(ns):
    """console/cli.py mcp: stdout is the protocol, so errors go to stderr as text."""
    from studio_mcp.instances import WINDOW, list_instances
    instance = None
    try:
        if getattr(ns, "session", None):
            instance = find_session(ns.session)
        elif getattr(ns, "attach", False) or getattr(ns, "window", None):
            instance = find_window(getattr(ns, "window", None))
        elif not ns.headless:
            windows = list_instances(WINDOW)
            if len(windows) > 1:
                raise CliError("AMBIGUOUS_TARGET", "Several windows serve MCP: choose one with --window NAME|PID, "
                                                   "or --headless.", windows=[_public(each) for each in windows])
            if windows:
                instance = windows[0]
            elif ns.gui:
                instance = start_window()
    except CliError as error:
        sys.stderr.write(f"studio_render_cli mcp: {error.code}: {error.message}\n")
        return exit_code(error.code)
    if instance is None:
        import studio_mcp
        return studio_mcp.run_headless(ns.engine)
    sys.stderr.write(f"studio_render_cli mcp: proxy to {_describe(instance)}\n")
    try:
        asyncio.run(proxy(instance))
    except Exception as error:
        error = unreachable(instance, error)
        sys.stderr.write(f"studio_render_cli mcp: {error.code}: {error.message}\n")
        return EXIT_ERROR
    return EXIT_OK


def main(argv=None, registry=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    rest = headless_argv(argv)
    if rest is not None:
        # Its own contract (JSON lines, no target), without loading the registry
        from console import headless
        return headless.main(rest)
    console = Console(registry)
    try:
        return console.execute(argv)
    finally:
        console.close()


if __name__ == "__main__":
    # The archives are read in worker processes (model.preload), the built exe starts them as copies of itself
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main())
