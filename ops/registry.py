"""The operations of studio_render, declared once for the MCP server and the console.

An operation is a plain function (controller, **typed parameters) -> result, decorated with @operation:

    @operation("player.seek", mutates=True)
    def player_seek(ctl: StudioController, frame: int) -> dict:
        '''Moves the player to a frame.

        Args:
            frame: frame number at 30 fps, kept in [0, last_frame].
        '''
        return ctl.player.seek(frame)

The type annotations give the input schema (pydantic), the docstring gives the description and, in its Args section,
the help of each parameter. Write it for an AI reader: units, bounds, side effects. The MCP tool is the name with
"_" for "." (player_seek), the console command the name split on "." (player seek).

A result is JSON-able (a dict, a list, a string, a number, None) or an Image (PNG bytes). A refusal raises
ControllerError(code, message, **details); callers turn it into an error {code, message, details}.

standalone=True: the operation does not use the project (documents, list of engines...): the console runs it in its
own process when no target (session, window, .srp) is given.

long=True: the operation starts a controller job and returns its JSON (job.to_json(), with "id"). The caller follows
the job to its end (progress notifications in MCP), unless the call passes wait=False; a timeout parameter, when the
operation has one, bounds the wait (seconds). A long operation whose result is not the job (engine.set installing
the engine first) returns a Pending over the job instead (see job_result), and the job itself with wait=False.

A result that is reached later (player.play until a frame, in the window's real time) is a Pending: the caller waits
for it without holding the owner thread (runner.py), then returns its result.

Resources (@resource) are read-only documents at a URI, built the same way from the controller. A URI with {name}
parts is a template (studio-render://assets/{path}): the function takes them as keyword arguments, and a {name}
matches anything up to the end ("/" included).

Prompts (@prompt) are guided recipes for the agent: a function (**string arguments) -> the text of the message.
"""
import inspect
import re
import textwrap
import types
import typing

import pydantic

from core.controller import ControllerError


class Image:
    """A binary image result: PNG bytes by default; info is JSON sent with it (frame, size...)."""

    def __init__(self, data, mime_type="image/png", info=None):
        self.data = data
        self.mime_type = mime_type
        self.info = info or {}


class Pending:
    """A result not reached yet: done() and result(timed_out) run on the owner thread; the caller polls done() until
    it is true or timeout seconds passed, then returns result(timed_out). job: the controller job it waits for, if
    any (its progress is reported)."""

    def __init__(self, done, result, timeout=None, job=None):
        self.done = done
        self.result = result
        self.timeout = timeout
        self.job = job

    def wait(self, sleep=None):
        """Waits on the calling thread (the owner, when nothing else must run on it meanwhile): the result."""
        import time
        deadline = None if self.timeout is None else time.monotonic() + self.timeout
        while not self.done():
            if deadline is not None and time.monotonic() >= deadline:
                return self.result(True)
            (sleep or time.sleep)(0.02)
        return self.result(False)


def job_result(ctl, result, wait=True, timeout=None):
    """The result of an operation that may have started a job whose result is the operation's (engine.set installing
    the engine first): a plain result as it is; a job (dict with "id") as it is without wait, else a Pending that
    gives the job's result once done (its errors raised: ctl.engine_job_result), or the job still running after
    timeout seconds."""
    if not wait or not (isinstance(result, dict) and "id" in result and "status" in result):
        return result
    job = ctl.jobs.get(result["id"])
    return Pending(lambda: job.finished, lambda timed_out: ctl.engine_job_result(job),
                   None if timeout is None else max(0.0, float(timeout)), job)


def parse_docstring(text):
    """(description, {parameter: help}) of a docstring with an optional Google style "Args:" section."""
    text = inspect.cleandoc(text or "")
    match = re.search(r"^Args:\s*$", text, re.MULTILINE)
    if match is None:
        return text.strip(), {}
    description = text[:match.start()].rstrip()
    rest = text[match.end():].splitlines()
    helps, name = {}, None
    for line in rest:
        if line.strip() and not line.startswith((" ", "\t")):
            # Back to the description after the section (Returns:, notes...)
            description += "\n\n" + textwrap.dedent("\n".join(rest[rest.index(line):])).strip()
            break
        item = re.match(r"\s+(\w+)\s*:\s*(.*)$", line)
        if item and (name is None or len(line) - len(line.lstrip()) <= indent):
            name, indent = item.group(1), len(line) - len(line.lstrip())
            helps[name] = item.group(2).strip()
        elif name is not None and line.strip():
            helps[name] = (helps[name] + " " + line.strip()).strip()
    return description.strip(), helps


def type_name(annotation):
    """A short readable name of a type annotation: int, str | None, Literal['game', 'free']..."""
    if annotation is inspect.Parameter.empty or annotation is typing.Any:
        return "any"
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        return type_name(typing.get_args(annotation)[0])
    if origin is typing.Literal:
        return " | ".join(repr(value) for value in typing.get_args(annotation))
    if origin in (typing.Union, types.UnionType):
        return " | ".join(type_name(arg) for arg in typing.get_args(annotation))
    if annotation is type(None):
        return "None"
    if isinstance(annotation, type):
        return annotation.__name__
    return re.sub(r"\btyping\.", "", str(annotation))


class Param:
    """A parameter of an operation: name, annotation, default (required: no default), help."""

    def __init__(self, name, annotation, default, help):
        self.name = name
        self.annotation = annotation
        self.default = default
        self.help = help

    @property
    def required(self):
        return self.default is inspect.Parameter.empty

    def to_json(self, schema=None):
        data = {"name": self.name, "type": type_name(self.annotation), "required": self.required, "help": self.help}
        if not self.required:
            data["default"] = self.default
        if schema is not None:
            data["schema"] = schema
        return data


class Operation:
    """A declared operation: see the module docstring."""

    def __init__(self, name, function, mutates=False, long=False, standalone=False):
        if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+", name):
            raise ValueError(f"{name}: an operation is named domain.verb (lower case, digits, _)")
        self.name = name
        self.function = function
        self.mutates = mutates
        self.long = long
        self.standalone = standalone
        self.description, helps = parse_docstring(function.__doc__)
        hints = typing.get_type_hints(function, include_extras=True)
        parameters = list(inspect.signature(function).parameters.values())[1:]   # the controller first
        self.params = []
        for parameter in parameters:
            if parameter.kind not in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
                raise ValueError(f"{name}: *args and **kwargs are not supported ({parameter.name})")
            self.params.append(Param(parameter.name, hints.get(parameter.name, parameter.annotation),
                                     parameter.default, helps.get(parameter.name, "")))
        unknown = set(helps) - {param.name for param in self.params}
        if unknown:
            raise ValueError(f"{name}: the docstring documents unknown parameters {sorted(unknown)}")
        fields = {}
        for param in self.params:
            annotation = typing.Any if param.annotation is inspect.Parameter.empty else param.annotation
            default = ... if param.required else param.default
            fields[param.name] = (annotation, pydantic.Field(default, description=param.help or None))
        self.model = pydantic.create_model(self.tool_name, __config__=pydantic.ConfigDict(extra="forbid"), **fields)

    @property
    def tool_name(self):
        """The name of the MCP tool: player.seek -> player_seek."""
        return self.name.replace(".", "_")

    @property
    def domain(self):
        return self.name.split(".")[0]

    @property
    def verb(self):
        return ".".join(self.name.split(".")[1:])

    def input_schema(self):
        """The JSON schema of the arguments (an object)."""
        schema = self.model.model_json_schema()
        schema.pop("title", None)
        for value in schema.get("properties", {}).values():
            value.pop("title", None)
        schema.setdefault("properties", {})
        return schema

    def validate(self, arguments):
        """The keyword arguments of the function from JSON arguments, or INVALID_ARGUMENT."""
        try:
            instance = self.model.model_validate(arguments or {})
        except pydantic.ValidationError as error:
            problems = [{"parameter": ".".join(str(part) for part in item["loc"]), "problem": item["msg"]}
                        for item in error.errors(include_url=False, include_context=False, include_input=False)]
            text = "; ".join(f"{item['parameter']}: {item['problem']}" for item in problems)
            raise ControllerError("INVALID_ARGUMENT", f"Invalid arguments for {self.name}: {text}",
                                  operation=self.name, errors=problems)
        return {param.name: getattr(instance, param.name) for param in self.params}

    def call(self, controller, arguments=None):
        """Validates the arguments and runs the operation on the calling thread (the owner of the controller); a
        Pending result is waited for here."""
        result = self.function(controller, **self.validate(arguments))
        if isinstance(result, Pending) and result.job is not None and result.timeout is None:
            # The job may finish on this thread: wait without holding it
            controller.wait_job(result.job)
        return result.wait() if isinstance(result, Pending) else result

    def to_json(self):
        """What a console or a catalog shows of the operation."""
        properties = self.input_schema()["properties"]
        return {
            "name": self.name,
            "tool": self.tool_name,
            "description": self.description,
            "mutates": self.mutates,
            "long": self.long,
            "standalone": self.standalone,
            "params": [param.to_json(properties.get(param.name)) for param in self.params],
        }


class Resource:
    """A read-only document at a URI: function(controller, **template parts) -> dict / list (JSON) or str (text)."""

    def __init__(self, uri, name, function, mime_type="application/json"):
        self.uri = uri
        self.name = name
        self.function = function
        self.mime_type = mime_type
        self.description, _ = parse_docstring(function.__doc__)
        self.parts = re.findall(r"\{(\w+)\}", uri)
        self.pattern = None
        if self.parts:
            pieces = re.split(r"\{\w+\}", uri)
            regex = re.escape(pieces[0])
            for part, piece in zip(self.parts, pieces[1:]):
                regex += f"(?P<{part}>.+)" + re.escape(piece)
            self.pattern = re.compile(regex + "$")

    @property
    def template(self):
        return self.pattern is not None

    def match(self, uri):
        """The template parts of a URI ({} for the URI of a plain resource), None when it is not one of this resource."""
        if self.pattern is None:
            return {} if uri == self.uri else None
        match = self.pattern.match(uri)
        if match is None:
            return None
        from urllib.parse import unquote
        return {name: unquote(value) for name, value in match.groupdict().items()}

    def to_json(self):
        data = {"uri": self.uri, "name": self.name, "mime_type": self.mime_type, "description": self.description}
        if self.template:
            data["template"] = True
        return data


class Prompt:
    """A guided recipe: function(**arguments) -> the text of a user message. Its arguments are strings, documented in
    the Args section of its docstring (an argument with a default is optional)."""

    def __init__(self, name, function):
        self.name = name
        self.function = function
        self.description, helps = parse_docstring(function.__doc__)
        self.arguments = []
        for parameter in inspect.signature(function).parameters.values():
            self.arguments.append({"name": parameter.name, "description": helps.get(parameter.name, ""),
                                   "required": parameter.default is inspect.Parameter.empty})

    def render(self, arguments=None):
        """The text of the message, or INVALID_ARGUMENT (an unknown or missing argument)."""
        arguments = dict(arguments or {})
        unknown = sorted(set(arguments) - {argument["name"] for argument in self.arguments})
        missing = [argument["name"] for argument in self.arguments
                   if argument["required"] and argument["name"] not in arguments]
        if unknown or missing:
            raise ControllerError("INVALID_ARGUMENT", f"Prompt {self.name}: unknown {unknown}, missing {missing}.",
                                  prompt=self.name, unknown=unknown, missing=missing)
        return self.function(**arguments)

    def to_json(self):
        return {"name": self.name, "description": self.description, "arguments": self.arguments}


class Registry:
    """The operations and resources, by name and by URI."""

    def __init__(self):
        self.operations = {}
        self.resources = {}
        self.prompts = {}

    def add(self, op):
        if op.name in self.operations:
            raise ValueError(f"The operation {op.name} is declared twice")
        if any(other.tool_name == op.tool_name for other in self.operations.values()):
            raise ValueError(f"The tool name {op.tool_name} is taken")
        self.operations[op.name] = op
        return op

    def add_resource(self, resource):
        if resource.uri in self.resources:
            raise ValueError(f"The resource {resource.uri} is declared twice")
        self.resources[resource.uri] = resource
        return resource

    def copy(self):
        """Another registry with the same entries (the tests add operations to it)."""
        other = Registry()
        other.operations = dict(self.operations)
        other.resources = dict(self.resources)
        other.prompts = dict(self.prompts)
        return other

    def add_prompt(self, prompt):
        if prompt.name in self.prompts:
            raise ValueError(f"The prompt {prompt.name} is declared twice")
        self.prompts[prompt.name] = prompt
        return prompt

    def prompt(self, name):
        prompt = self.prompts.get(name)
        if prompt is None:
            raise ControllerError("UNKNOWN_PROMPT", f"There is no prompt {name}.", name=name,
                                  prompts=sorted(self.prompts))
        return prompt

    def get(self, name):
        """The operation of a name (domain.verb) or of a tool name (domain_verb), or UNKNOWN_OPERATION."""
        op = self.operations.get(name)
        if op is None:
            op = next((each for each in self.operations.values() if each.tool_name == name), None)
        if op is None:
            raise ControllerError("UNKNOWN_OPERATION", f"There is no operation {name}.", name=name)
        return op

    def resource(self, uri):
        """The resource of a URI (a plain one, or the template it matches), or UNKNOWN_RESOURCE."""
        return self.match(uri)[0]

    def match(self, uri):
        """(resource, template parts) of a URI, or UNKNOWN_RESOURCE; a plain resource wins over a template."""
        resource = self.resources.get(uri)
        if resource is not None and not resource.template:
            return resource, {}
        for resource in self.resources.values():
            parts = resource.match(uri) if resource.template else None
            if parts is not None:
                return resource, parts
        raise ControllerError("UNKNOWN_RESOURCE", f"There is no resource {uri}.", uri=uri)

    def list(self):
        """The operations sorted by name."""
        return [self.operations[name] for name in sorted(self.operations)]

    def catalog(self):
        """Every operation and resource as JSON (the console's help --json)."""
        return {"operations": [op.to_json() for op in self.list()],
                "resources": [self.resources[uri].to_json() for uri in sorted(self.resources)],
                "prompts": [self.prompts[name].to_json() for name in sorted(self.prompts)]}


REGISTRY = Registry()


def operation(name, mutates=False, long=False, standalone=False, registry=None):
    """Declares a function as an operation (see the module docstring); the function is returned unchanged."""
    def declare(function):
        (registry or REGISTRY).add(Operation(name, function, mutates, long, standalone))
        return function
    return declare


def resource(uri, name, mime_type="application/json", registry=None):
    """Declares a function (controller) -> document as the resource at uri."""
    def declare(function):
        (registry or REGISTRY).add_resource(Resource(uri, name, function, mime_type))
        return function
    return declare


def prompt(name, registry=None):
    """Declares a function (**string arguments) -> message text as the prompt name."""
    def declare(function):
        (registry or REGISTRY).add_prompt(Prompt(name, function))
        return function
    return declare
