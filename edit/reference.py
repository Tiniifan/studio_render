"""The "editing" document of docs_read: the guide (guide.md, written by hand) and the API reference of the editing
library, generated from its docstrings when it is read (it never goes stale)."""
import inspect

from core import app_paths
import edit
from edit import formats

GUIDE = app_paths.data_path("edit", "guide.md")

# The classes of the reference, in the order an agent meets them
CLASSES = (edit.ArchiveEdit, edit.Mesh, formats.Texture, formats.Material, formats.Combiner, formats.LutFile,
           formats.ShaderBinary, formats.Outline, formats.TexProj, formats.Property, formats.Animation, formats.Split,
           formats.Camera, edit.Res, edit.ResEntry)
FUNCTIONS = (edit.validate, edit.summary, edit.list_files, edit.file_format, edit.atr_constants,
             edit.pixel_format_names, edit.hash_name, edit.name_hash, edit.open_archive)


def _doc(item):
    return inspect.cleandoc(item.__doc__ or "").strip()


def _signature(name, function):
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        return f"{name}(...)"
    parameters = [parameter for parameter in signature.parameters.values() if parameter.name != "self"]
    return f"{name}({', '.join(str(parameter) for parameter in parameters)})"


def class_markdown(cls):
    lines = [f"### {cls.__name__}", "", _doc(cls), ""]
    for name, member in cls.__dict__.items():
        if name.startswith("_"):
            continue
        if isinstance(member, property):
            doc = _doc(member.fget)
            lines.append(f"* `{name}` (property)" + (f": {doc}" if doc else ""))
        elif inspect.isfunction(member):
            doc = _doc(member)
            lines.append(f"* `{_signature(name, member)}`" + (f": {doc}" if doc else ""))
    return lines


def markdown():
    """The editing document: the guide, then the reference."""
    with open(GUIDE, encoding="utf-8") as stream:
        lines = [stream.read().rstrip(), "", "## API reference", "",
                 "Generated from the docstrings of the editing library (package `edit/` of studio_render).", ""]
    lines += [f"Constants: `MAX_MESH_BONES` = {edit.MAX_MESH_BONES}, `MAX_VERTICES` = {edit.MAX_VERTICES}.",
              "Formats written back by a save_*: " + ", ".join(sorted(edit.WRITABLE)) + ".", ""]
    for cls in CLASSES:
        lines += class_markdown(cls) + [""]
    lines += ["### Functions", ""]
    for function in FUNCTIONS:
        lines.append(f"* `edit.{_signature(function.__name__, function)}`: {_doc(function)}")
    return "\n".join(lines).rstrip() + "\n"
