"""The documents for the agent: the .md files of studio_mcp/docs and of its sub-folders (studio_mcp/docs/formats/xmpr.md
is the topic "formats/xmpr"); "operations" and "editing", generated when they are read (from the registry and from
the docstrings of the editing library: they never go stale). Only documents shipped with studio_render are served."""
import os
import re

from controller import ControllerError, StudioController
from ops.registry import REGISTRY, operation, resource, type_name

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "studio_mcp", "docs")
GENERATED = {"operations": "Every operation (MCP tool and console command) with its parameters, the resources and the "
                           "prompts, generated from the registry.",
             "editing": "Editing the files of an archive with archive_edit: the guide, examples and the API reference "
                        "of the editing library."}
ORDER = ("guide", "operations", "editing", "console", "rendering", "formats")
# The topics of a sub-folder come after the main ones, in this order (the others alphabetically after them)
SUB_ORDER = {"formats": ("xpck", "res", "xmpr", "mbn", "imgc", "txp", "cmn", "atr", "mtr", "cmb", "lut", "shdc", "xcsl",
                         "animation", "xcma", "compression")}


def _rank(topic):
    folder, _, name = topic.rpartition("/")
    if not folder:
        return (0, ORDER.index(topic) if topic in ORDER else len(ORDER), "", topic)
    order = SUB_ORDER.get(folder, ())
    return (1, folder, order.index(name) if name in order else len(order), name)


def topics():
    """{topic: path (None for a generated one)} of the documents: the .md files of studio_mcp/docs, those of its
    sub-folders ("formats/xmpr"), and GENERATED; the main topics first."""
    found = {name: None for name in GENERATED}
    if os.path.isdir(FOLDER):
        for name in os.listdir(FOLDER):
            path = os.path.join(FOLDER, name)
            if name.endswith(".md") and os.path.isfile(path):
                found[name[:-3]] = path
            elif os.path.isdir(path) and re.fullmatch(r"[a-z][a-z0-9_]*", name):
                found.update({f"{name}/{item[:-3]}": os.path.join(path, item) for item in os.listdir(path)
                              if item.endswith(".md") and os.path.isfile(os.path.join(path, item))})
    return {topic: found[topic] for topic in sorted(found, key=_rank)}


def summary(path):
    """The first line of a document that is not a title."""
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if line and not line.startswith("#"):
                return re.sub(r"[*_`]", "", line)
    return ""


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def operations_markdown(registry=None):
    """The reference of every operation, resource and prompt of a registry, in Markdown."""
    registry = registry or REGISTRY
    lines = ["# Operations", "",
             "Every operation is an MCP tool (`domain_verb`) and a console command (`studio_render_cli domain verb`, "
             "with `-` for `_`), with the same parameters. Generated from the registry of this studio_render. "
             "Flags: *mutates* changes the project or the app, *long* runs as a job (`wait`, `timeout`, see "
             "job_status), *standalone* needs no project (the console runs it without a target).", ""]
    domains = {}
    for op in registry.list():
        domains.setdefault(op.domain, []).append(op)
    lines.append("Domains: " + ", ".join(f"{domain} ({len(ops)})" for domain, ops in domains.items()) + ".")
    for domain, ops in domains.items():
        lines += ["", f"## {domain}"]
        for op in ops:
            flags = [flag for flag, on in (("mutates", op.mutates), ("long", op.long), ("standalone", op.standalone))
                     if on]
            command = f"{op.domain.replace('_', '-')} {op.verb.replace('_', '-')}"
            lines += ["", f"### {op.tool_name}", "",
                      f"Console: `{command}`" + (f" · {', '.join(flags)}" if flags else ""), "", op.description]
            if op.params:
                lines += ["", "| Parameter | Type | Default | Description |", "|---|---|---|---|"]
                for param in op.params:
                    default = "required" if param.required else f"`{param.default!r}`"
                    lines.append(f"| `{param.name}` | `{_cell(type_name(param.annotation))}` | {_cell(default)} | "
                                 f"{_cell(param.help)} |")
    if registry.resources:
        lines += ["", "## Resources", "", "Read-only documents (MCP resources); a `{name}` in a URI is a template.", "",
                  "| URI | Type | Description |", "|---|---|---|"]
        for uri in sorted(registry.resources):
            res = registry.resources[uri]
            lines.append(f"| `{uri}` | {res.mime_type} | {_cell(res.description)} |")
    if registry.prompts:
        lines += ["", "## Prompts", "", "Guided recipes (MCP prompts).", ""]
        for name in sorted(registry.prompts):
            item = registry.prompts[name]
            arguments = ", ".join(f"`{a['name']}`" + ("" if a["required"] else "?") for a in item.arguments)
            lines.append(f"* `{name}`({arguments}): {item.description.splitlines()[0]}")
    return "\n".join(lines) + "\n"


def read(topic):
    """The Markdown of a topic, or DOC_NOT_FOUND."""
    found = topics()
    if topic not in found:
        raise ControllerError("DOC_NOT_FOUND", f"There is no document {topic}.", topic=topic, topics=list(found))
    if topic == "operations":
        return operations_markdown()
    if topic == "editing":
        from edit import reference
        return reference.markdown()
    with open(found[topic], encoding="utf-8") as stream:
        return stream.read()


@operation("docs.list", standalone=True)
def docs_list(ctl: StudioController) -> dict:
    """The documents about studio_render, each with a one line summary; read one with docs_read. Start with "guide"."""
    return {"topics": [{"topic": topic, "summary": GENERATED[topic] if path is None else summary(path)}
                       for topic, path in topics().items()]}


@operation("docs.read", standalone=True)
def docs_read(ctl: StudioController, topic: str = "guide") -> str:
    """A document about studio_render, in Markdown: guide (start here: vocabulary, coordinates, workflows, errors),
    operations (every operation and its parameters), editing (archive_edit and the editing library), console,
    rendering, formats (the files of a Level-5 archive and how they reference each other) and formats/<name> (one
    format: formats/xmpr for meshes, formats/imgc for textures, formats/atr... read it before editing those files).
    Errors: DOC_NOT_FOUND.

    Args:
        topic: name of the document (see docs_list).
    """
    return read(topic)


@resource("studio-render://guide", "guide", mime_type="text/markdown")
def guide_resource(ctl: StudioController) -> str:
    """The guide of studio_render (the same as docs_read("guide")): start here."""
    return read("guide")


@resource("studio-render://docs/{topic}", "docs", mime_type="text/markdown")
def docs_resource(ctl: StudioController, topic: str) -> str:
    """A document about studio_render (see docs_list): studio-render://docs/operations, ://docs/rendering,
    ://docs/formats/xmpr..."""
    return read(topic)
