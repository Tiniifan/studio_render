"""The guard of studio_mcp/CONTRIBUTING.md: every feature of the app reaches agents.

* studio_mcp/coverage.toml maps every public method of StudioController, PlayerState and CameraState, and every user
  action of the window (menu entries, context-menu entries, buttons, shortcuts, gestures, dialogs) to the operations
  that expose it, or to a justified exclusion; every operation it names exists;
* the window is built offscreen and walked (menus, context menus of representative assets and layers, controls:
  buttons, combo boxes, text fields, sliders; shortcuts), so a new action without an entry fails here;
* every operation has a description, a help per parameter and a JSON schema, and is both an MCP tool and a console
  command with the same parameters;
* every format the editing library writes has round-trip tests and a public format page.

The context menus of archives (models, animations, cameras, packages) need the local fixture archives: without them
only the synthetic assets (image, script, texts) are walked."""
import argparse
import ast
import asyncio
import fnmatch
import inspect
import io
import json
import os

import pytest

try:
    import tomllib
except ImportError:     # Python 3.10
    import tomli as tomllib

from console import cli
import edit
import ops
from conftest import ROOT
from core.controller import ControllerError, StudioController
from ops import docs
from core.player import CameraState, PlayerState
from core.preferences import Preferences

MATRIX = os.path.join(ROOT, "studio_mcp", "coverage.toml")
HINT = ("\nEvery feature needs its MCP / console support: follow the checklist of studio_mcp/CONTRIBUTING.md "
        "(an operation in ops/<domain>.py, then an entry in studio_mcp/coverage.toml: the operation(s), or "
        "{ exclude = \"<category>\", why = \"...\" }).")
CATEGORIES = {"internal", "window-only", "gpu", "startup", "informational"}
METHOD_SECTIONS = {"controller": StudioController, "player": PlayerState, "camera": CameraState}
WINDOW_SECTIONS = ("menus", "context_menus", "buttons", "shortcuts", "gestures", "dialogs")
# The event handlers through which a user acts on a widget
HANDLERS = ("mousePressEvent", "mouseMoveEvent", "mouseReleaseEvent", "mouseDoubleClickEvent", "wheelEvent",
            "keyPressEvent", "dragEnterEvent", "dragMoveEvent", "dropEvent", "contextMenuEvent")
# Destinations of the console's own options in the parser of an operation (not parameters of the operation)
CONSOLE_DESTS = {"help", "_positional", "_args", "_out", "project", "session", "attach", "window",
                 "install_project_engine", "dry_run", "save_as", "output"}


def load_matrix():
    with open(MATRIX, "rb") as stream:
        return tomllib.load(stream)


def entry_operations(value):
    """The operations of a matrix value, [] for an exclusion; ValueError for a malformed value."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        return value
    if isinstance(value, dict):
        if set(value) <= {"exclude", "why"} and "exclude" in value:
            if value["exclude"] not in CATEGORIES:
                raise ValueError(f"unknown exclusion category {value['exclude']!r} (one of {sorted(CATEGORIES)})")
            if not str(value.get("why", "")).strip():
                raise ValueError("an exclusion needs its why")
            return []
        if set(value) <= {"ops", "note"} and "ops" in value:
            return entry_operations(value["ops"])
    raise ValueError(f"malformed value {value!r}")


def lookup(section, key):
    """The value of a key in a window section: the key itself, else a fnmatch pattern (with *) that matches it."""
    if key in section:
        return section[key]
    for pattern, value in section.items():
        if "*" in pattern and fnmatch.fnmatchcase(key, pattern):
            return value
    raise KeyError(key)


def _missing_message(what, items):
    return f"{what} missing from studio_mcp/coverage.toml:\n  " + "\n  ".join(items) + HINT


# The matrix itself

def test_matrix_entries_are_well_formed():
    matrix = load_matrix()
    problems = []
    for name in list(METHOD_SECTIONS) + list(WINDOW_SECTIONS):
        assert name in matrix, f"section [{name}] missing from studio_mcp/coverage.toml" + HINT
        for key, value in matrix[name].items():
            try:
                operations = entry_operations(value)
            except ValueError as error:
                problems.append(f"[{name}] {key}: {error}")
                continue
            for operation in operations:
                if operation not in ops.REGISTRY.operations:
                    problems.append(f"[{name}] {key}: there is no operation {operation}")
    assert not problems, "\n".join(problems) + HINT


def _public_methods(cls):
    return sorted(name for name, value in inspect.getmembers(cls)
                  if not name.startswith("_") and callable(value)
                  and not isinstance(inspect.getattr_static(cls, name), property))


@pytest.mark.parametrize("section", list(METHOD_SECTIONS))
def test_every_public_method_is_in_the_matrix(section):
    entries = load_matrix()[section]
    methods = _public_methods(METHOD_SECTIONS[section])
    missing = [f"[{section}] {name}" for name in methods if name not in entries]
    assert not missing, _missing_message("Public methods", missing)
    stale = sorted(set(entries) - set(methods))
    assert not stale, f"[{section}] lists methods that do not exist any more: {stale}" + HINT


# The operations: documented, the same as MCP tools and console commands

def test_operations_are_documented():
    problems = []
    for op in ops.REGISTRY.list():
        if not op.description.strip():
            problems.append(f"{op.name}: no description (the docstring of its function)")
        for param in op.params:
            if not param.help.strip():
                problems.append(f"{op.name}: parameter {param.name} has no help (the Args: section of its docstring)")
        schema = op.input_schema()
        json.dumps(schema)
        if schema.get("type") != "object" or set(schema["properties"]) != {param.name for param in op.params}:
            problems.append(f"{op.name}: its JSON schema does not describe its parameters")
        if set(schema.get("required", [])) != {param.name for param in op.params if param.required}:
            problems.append(f"{op.name}: its JSON schema does not list its required parameters")
    assert not problems, "\n".join(problems) + HINT


def _subparsers(parser):
    return next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))


def test_every_operation_is_a_tool_and_a_command(tmp_path):
    from mcp import Client
    from studio_mcp.server import build_server
    controller = StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))

    async def tools():
        async with Client(build_server(controller, ops.direct_submit)) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    listed = asyncio.run(tools())
    problems = []
    unknown = sorted(set(listed) - {op.tool_name for op in ops.REGISTRY.list()})
    if unknown:
        problems.append(f"MCP tools without an operation: {unknown}")

    domains = _subparsers(cli.build_parser()).choices
    for op in ops.REGISTRY.list():
        names = {param.name for param in op.params}
        tool = listed.get(op.tool_name)
        if tool is None:
            problems.append(f"{op.name}: no MCP tool {op.tool_name}")
        else:
            if tool.input_schema != op.input_schema() or set(tool.input_schema["properties"]) != names:
                problems.append(f"{op.name}: the MCP tool's parameters differ from the operation's")
            if tool.description != op.description:
                problems.append(f"{op.name}: the MCP tool's description differs from the operation's")

        domain, verb = cli.command_words(op)
        command = _subparsers(domains[domain]).choices.get(verb) if domain in domains else None
        if command is None:
            problems.append(f"{op.name}: no console command {domain} {verb}")
            continue
        actions = {action.dest: action for action in command._actions if action.dest not in CONSOLE_DESTS}
        if set(actions) != names:
            problems.append(f"{op.name}: the console command's options {sorted(actions)} differ from its "
                            f"parameters {sorted(names)}")
            continue
        for param in op.params:
            if cli.option_name(param.name) not in actions[param.name].option_strings:
                problems.append(f"{op.name}: no option {cli.option_name(param.name)} for {param.name}")
    assert not problems, "\n".join(problems) + HINT


# The formats of the editing library

def _test_functions(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as stream:
        tree = ast.parse(stream.read())
    return {node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test")}


def test_writable_formats_have_round_trip_tests_and_a_page():
    formats = load_matrix()["formats"]
    missing = sorted(set(edit.WRITABLE) - set(formats))
    assert not missing, _missing_message("Writable formats (edit.WRITABLE) in [formats]", missing)
    stale = sorted(set(formats) - set(edit.WRITABLE))
    assert not stale, f"[formats] lists formats edit.WRITABLE does not have: {stale}" + HINT
    problems = []
    topics = set(docs.topics())
    for kind, entry in formats.items():
        tests = entry.get("tests") or []
        if not tests:
            problems.append(f"{kind}: no round-trip test")
        for test in tests:
            path, _, function = test.partition("::")
            if not os.path.isfile(os.path.join(ROOT, path)) or function not in _test_functions(path):
                problems.append(f"{kind}: the test {test} does not exist")
        if entry.get("doc") not in topics:
            problems.append(f"{kind}: no public format page {entry.get('doc')!r} in studio_mcp/docs/formats/")
    assert not problems, "\n".join(problems) + HINT


# The window, offscreen

def _label(action):
    return action.text().replace("&", "").split("\t")[0].strip().replace("…", "...")


def _menu_entries(menu, path):
    """(path, action) of the entries of a menu and of its submenus (built by aboutToShow when they are dynamic)."""
    entries = []
    for action in menu.actions():
        if action.isSeparator():
            continue
        label = path + [_label(action)]
        if action.menu() is not None:
            action.menu().aboutToShow.emit()
            entries += _menu_entries(action.menu(), label)
        else:
            entries.append(" > ".join(label))
    return entries


def _control_key(widget):
    texts = (widget.toolTip(), getattr(widget, "placeholderText", lambda: "")(), getattr(widget, "text", lambda: "")(),
             widget.objectName())
    for text in texts:
        if text:
            return text.replace("&", "").replace("…", "...")
    return type(widget).__name__


def _widget_classes():
    from gui import asset_windows
    from gui import text_dialog
    from gui import viewer
    from PySide6 import QtWidgets
    for module in (viewer, asset_windows, text_dialog):
        for cls in vars(module).values():
            if inspect.isclass(cls) and cls.__module__ == module.__name__ and issubclass(cls, QtWidgets.QWidget):
                yield cls


def _import_archives(controller, fixtures):
    """The fixture archives that are configured and exist, imported (none when their engine is not available)."""
    from core import eleven
    paths = {}
    for key in ("model", "animation", "camera", "package"):
        value = fixtures.files.get(key)
        path = os.path.expandvars(os.path.expanduser(value)) if value else None
        if path and os.path.isfile(path):
            paths[key] = path
    state = eleven.engine_state(fixtures.engine)
    if not paths or state == "missing":
        return {}
    if state != "ready":
        eleven.install_game(fixtures.engine)
    controller.set_engine(fixtures.engine)
    report = controller.import_files(list(paths.values()))
    return {key: name for key, name in zip(paths, report["added"])} if len(report["added"]) == len(paths) else {}


@pytest.fixture(scope="module")
def window_actions(tmp_path_factory, fixtures):
    """{section: {key: where it was found}} of the window built offscreen with representative assets."""
    from PySide6 import QtCore, QtGui, QtWidgets
    if QtWidgets.QApplication.instance() is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from core import assets as assets_module
    from core import model
    from gui import viewer
    folder = tmp_path_factory.mktemp("window")
    found = {section: {} for section in WINDOW_SECTIONS}
    menus = []

    class RecordingMenu(QtWidgets.QMenu):
        """A context menu that is recorded instead of shown."""

        def exec(self, *args, **kwargs):
            menus.append(self)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(viewer, "Preferences", lambda: Preferences(str(folder / "studio_render.ini")))
        # No thumbnail rendering: it needs the OpenGL context of a shown window
        patch.setattr(viewer.MainWindow, "_render_next_thumbnail", lambda self, force=False: None)
        window = viewer.MainWindow(argparse.Namespace(files=[], engine="IE4"))
        controller = window.controller

        # The menu bar: no home project, a missing one, one that exists
        (folder / "home.srp").write_bytes(b"")
        for home in ("", str(folder / "missing.srp"), str(folder / "home.srp")):
            controller.preferences.home_project = home
            for action in window.menuBar().actions():
                if action.menu() is not None:
                    for entry in _menu_entries(action.menu(), [_label(action)]):
                        found["menus"][entry] = "menu bar"
        controller.preferences.home_project = ""

        # Representative assets: an image, scripts, texts (one in the timeline), the fixture archives
        from PIL import Image
        png = io.BytesIO()
        Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(png, "PNG")
        controller.preferences_set("squirrel", True)
        controller.import_bytes("picture.png", png.getvalue())
        controller.import_bytes("skill.nut", b"function main() {}\n")
        controller.import_bytes("compiled.nutb", b"\xfa\xfaRIQS" + bytes(32))
        controller.text_add("Title", add_to_timeline=True)
        controller.text_add("Other")
        archives = _import_archives(controller, fixtures)
        if "model" in archives:
            controller.custom_create("hero", [archives["model"]])
            if "animation" in archives:
                try:
                    controller.set_animation("hero", archives["animation"])
                except ControllerError:
                    pass        # the fixture animation may drive none of the model's bones

        panel = window.assets_panel
        patch.setattr(QtWidgets, "QMenu", RecordingMenu)

        def context_menus(prefix, build):
            menus.clear()
            build()
            for menu in menus:
                for entry in _menu_entries(menu, [prefix]):
                    found["context_menus"][entry] = prefix

        project = controller.project
        for asset in list(project.walk()):
            context_menus("Asset", lambda: panel.context_menu(asset, QtCore.QPoint()))
        # A selection of several assets; assets locked by a template (the note that says why), in a selection too
        unlocked = [asset for asset in project.items if asset.kind != assets_module.IMAGE][:2]
        locked = [asset for asset in project.items if asset.is_package or asset.kind == assets_module.IMAGE]
        panel.selection = unlocked
        context_menus("Selection", lambda: panel.context_menu(unlocked[0], QtCore.QPoint()))
        for asset in locked:
            asset.lock = assets_module.LOCKED
        for asset in list(project.walk()):
            if asset.lock or (asset.parent is not None and asset.parent.lock):
                context_menus("Asset", lambda: panel.context_menu(asset, QtCore.QPoint()))
        panel.selection = [unlocked[0], locked[0]]
        context_menus("Selection", lambda: panel.context_menu(unlocked[0], QtCore.QPoint()))
        panel.selection = []
        for asset in locked:
            asset.lock = None

        # The timeline: the head of each track (a picture: the Layer menu, an asset: the Track menu)
        window.timeline.rebuild()
        canvas = window.timeline.canvas
        for index, track in enumerate(list(canvas.tracks)):
            y = canvas.RULER + canvas.TRACK * index + canvas.TRACK // 2
            event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, QtCore.QPoint(10, y), QtCore.QPoint(10, y))
            context_menus("Layer" if "layer" in track else "Track", lambda: canvas.contextMenuEvent(event))

        # Controls, shortcuts, gestures, dialogs
        controls = (window.findChildren(QtWidgets.QAbstractButton) + window.findChildren(QtWidgets.QComboBox)
                    + window.findChildren(QtWidgets.QLineEdit)
                    + [slider for slider in window.findChildren(QtWidgets.QAbstractSlider)
                       if not isinstance(slider, QtWidgets.QScrollBar)])
        for widget in controls:
            if not widget.objectName().startswith("qt_"):
                found["buttons"][_control_key(widget)] = type(widget.parent()).__name__
        for shortcut in window.findChildren(QtGui.QShortcut):
            found["shortcuts"][shortcut.key().toString()] = type(shortcut.parent()).__name__
        for cls in _widget_classes():
            for handler in HANDLERS:
                if handler in vars(cls):
                    found["gestures"][f"{cls.__name__}.{handler}"] = cls.__module__
            if issubclass(cls, QtWidgets.QDialog):
                found["dialogs"][cls.__name__] = cls.__module__

        controller.project.dirty = False
        window.timer.stop()
        window.deleteLater()
        app.processEvents()
    if archives:
        model.shutdown_pool()
    found["archives"] = archives
    return found


def test_window_actions_are_in_the_matrix(window_actions):
    matrix = load_matrix()
    missing = []
    for section in WINDOW_SECTIONS:
        for key, where in sorted(window_actions[section].items()):
            try:
                lookup(matrix[section], key)
            except KeyError:
                missing.append(f"[{section}] {key!r}   (found in {where})")
    assert not missing, _missing_message("User actions of the window", missing)
    # The menus walked are the ones expected (the walk itself works)
    assert "File > New" in window_actions["menus"] and "Asset > Rename" in window_actions["context_menus"]
    assert "Layer > Bring forward" in window_actions["context_menus"]


@pytest.mark.parametrize("section", ("shortcuts", "gestures", "dialogs"))
def test_no_stale_window_entries(window_actions, section):
    """Shortcuts, gestures and dialogs are all found whatever the project: an entry nothing matches is stale."""
    stale = sorted(set(load_matrix()[section]) - set(window_actions[section]))
    assert not stale, f"[{section}] lists what the window does not have any more: {stale}" + HINT


def test_matrix_stats():
    """Not a check: the numbers of mapped and excluded entries per section (pytest -s shows them)."""
    matrix = load_matrix()
    for section in list(METHOD_SECTIONS) + list(WINDOW_SECTIONS):
        excluded = {}
        mapped = 0
        for value in matrix[section].values():
            if entry_operations(value):
                mapped += 1
            else:
                excluded[value["exclude"]] = excluded.get(value["exclude"], 0) + 1
        print(f"[{section}] mapped {mapped}, excluded {sum(excluded.values())} {excluded}")

