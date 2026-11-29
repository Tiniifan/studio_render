"""The controller, headless: layers of the timeline, texts, custom objects, animations, roles, success, scripts and
the strict lookup of the assets."""
import io
import sys

import pytest
from PIL import Image

from core import assets
from core import images
from core import model
from core import squirrel
from core.controller import ControllerError, LayersChange, StudioController
from core.preferences import Preferences


def _png(width=40, height=20, color=(255, 0, 0, 255)):
    stream = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(stream, "PNG")
    return stream.getvalue()


def _code(code, function, *args, **kwargs):
    with pytest.raises(ControllerError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model.shutdown_pool()


@pytest.fixture
def preferences(tmp_path):
    return Preferences(str(tmp_path / "studio_render.ini"))


@pytest.fixture
def controller(preferences):
    return StudioController("IE4", preferences)


@pytest.fixture
def changes(controller):
    """The layers_changed and assets_changed of the controller, and its toasts."""
    items = []
    controller.layers_changed.connect(lambda change: items.append(("layers", change)))
    controller.assets_changed.connect(lambda change: items.append(("assets", change)))
    controller.toast.connect(lambda text: items.append(("toast", text)))
    return items


def _last(changes, kind):
    return next(item for name, item in reversed(changes) if name == kind)


# Strict lookup


def test_strict_lookup(controller):
    controller.import_bytes("a.png", _png())
    controller.import_bytes("a.jpg", _png())
    assert controller.find("a").name == "a.png", "not strict: the first one"
    error = _code("AMBIGUOUS_ASSET", controller.find, "a", strict=True)
    assert sorted(error.details["candidates"]) == ["a.jpg", "a.png"]
    assert controller.find("A.JPG", strict=True).name == "a.jpg"
    _code("ASSET_NOT_FOUND", controller.find, "b", strict=True)
    _code("AMBIGUOUS_ASSET", controller.layer_add, "a")


# Layers


def test_layer_add(controller, changes):
    controller.import_bytes("card.png", _png(40, 20))
    controller.player.seek(0)
    layer = controller.layer_add("card.png")
    assert layer["start"] == 0 and layer["duration"] == 90 and layer["end"] == 89
    assert (layer["x"], layer["y"], layer["width"], layer["height"]) == (180, 110, 40, 20), "native size, centred"
    change = _last(changes, "layers")
    assert isinstance(change, LayersChange) and change.reason == "add" and change.path == "card.png" and change.assets
    assert "added to the timeline" in _last(changes, "toast")
    assert controller.player.last_frame == 89, "the player follows the layers"
    assert controller.project.dirty
    # Already there: it moves (and takes the duration given)
    controller.player.seek(20)
    changes.clear()
    layer = controller.layer_add("card.png", duration=10)
    assert layer["start"] == 20 and layer["duration"] == 10 and not any(name == "toast" for name, _ in changes)
    _code("INVALID_ARGUMENT", controller.layer_add, "card.png", duration=0)
    _code("ASSET_NOT_FOUND", controller.layer_add, "nope.png")


def test_layer_update(controller, changes):
    controller.import_bytes("card.png", _png(40, 20))
    _code("NOT_IN_TIMELINE", controller.layer_update, "card.png", x=0)
    controller.layer_add("card.png", 0)
    layer = controller.layer_update("card.png", start=5, duration=20, x=1.5, y=2, width=80, height=10, visible=False)
    assert (layer["start"], layer["end"], layer["x"], layer["y"], layer["width"], layer["height"], layer["visible"]) \
        == (5, 24, 1.5, 2, 80, 10, False)
    change = _last(changes, "layers")
    assert change.reason == "update" and not change.rebuild and not change.assets
    assert controller.player.last_frame == 24
    assert controller.project.layers_at(10) == [], "hidden"
    for arguments in ({"start": -1}, {"duration": 0}, {"width": 0}, {"height": -2}, {"x": "left"}):
        _code("INVALID_ARGUMENT", controller.layer_update, "card.png", **arguments)
    assert controller.layer_update("card.png")["start"] == 5, "nothing given: nothing changes"


def test_layer_place_and_fit(controller):
    controller.import_bytes("card.png", _png(40, 20))
    controller.layer_add("card.png", 0)
    layer = controller.layer_place("card.png", "top_left", margin=4)
    assert (layer["x"], layer["y"]) == (4, 4)
    layer = controller.layer_place("card.png", "bottom_right", scale=2)
    assert (layer["x"], layer["y"], layer["width"], layer["height"]) == (320, 200, 80, 40)
    controller.layer_update("card.png", width=100, height=10)
    layer = controller.layer_place("card.png", "center")
    assert (layer["width"], layer["height"], layer["x"], layer["y"]) == (20, 10, 190, 115), "proportions back, height kept"
    controller.layer_update("card.png", width=100, height=10)
    assert controller.layer_place("card.png", "top", keep_ratio=False)["width"] == 100
    _code("INVALID_ARGUMENT", controller.layer_place, "card.png", "middle")
    _code("INVALID_ARGUMENT", controller.layer_place, "card.png", "top", scale=0)
    layer = controller.layer_fit("card.png")
    assert (layer["x"], layer["y"], layer["width"], layer["height"]) == (180, 110, 40, 20)
    controller.import_bytes("wide.png", _png(800, 100))
    assert controller.layer_add("wide.png", 0)["width"] == images.SCREEN[0], "shrunk to fit the screen"


def test_layer_order_remove_and_timeline(controller, changes):
    for name in ("a.png", "b.png", "c.png"):
        controller.import_bytes(name, _png())
        controller.layer_add(name, 0)
    assert controller.layer_order("a.png", step=1)["index"] == 1
    assert _last(changes, "layers").rebuild
    assert controller.layer_order("a.png", to_index=2)["index"] == 2
    assert controller.layer_order("c.png", step=-5)["index"] == 0
    _code("INVALID_ARGUMENT", controller.layer_order, "a.png")
    _code("INVALID_ARGUMENT", controller.layer_order, "a.png", step=1, to_index=0)
    _code("INVALID_ARGUMENT", controller.layer_order, "a.png", to_index=3)
    timeline = controller.timeline_get()
    assert [layer["asset"] for layer in timeline["layers"]] == ["c.png", "b.png", "a.png"]
    assert timeline["screen"] == [400, 240] and timeline["last_frame"] == 89 and timeline["cuts"] == []
    assert controller.layer_remove("b.png") == {"removed": "b.png"}
    change = _last(changes, "layers")
    assert change.reason == "remove" and change.assets
    assert "removed from the timeline" in _last(changes, "toast")
    _code("NOT_IN_TIMELINE", controller.layer_remove, "b.png")
    assert [layer.asset.name for layer in controller.project.layers] == ["c.png", "a.png"]


def test_layer_align_to_cut(fixtures, engine, controller):
    controller.import_files([fixtures.path("package")])
    controller.import_bytes("card.png", _png())
    controller.layer_add("card.png", 0)
    cuts = controller.camera.list_game_cameras()["cameras"]
    layer = controller.layer_align_to_cut("card.png", cut_index=1)
    assert (layer["start"], layer["end"]) == (cuts[1]["start"], cuts[1]["end"])
    name, start, end = controller.player.splits[0]
    layer = controller.layer_align_to_cut("card.png", split_name=name)
    assert (layer["start"], layer["end"]) == (start, end)
    _code("CUT_NOT_FOUND", controller.layer_align_to_cut, "card.png", cut_index=len(cuts))
    _code("SPLIT_NOT_FOUND", controller.layer_align_to_cut, "card.png", split_name="nope")
    _code("INVALID_ARGUMENT", controller.layer_align_to_cut, "card.png")
    assert len(controller.timeline_get()["cuts"]) == len(cuts)


def test_not_a_picture(fixtures, engine, controller):
    controller.import_files([fixtures.path("model")])
    _code("NOT_A_PICTURE", controller.layer_add, "b000002.xc")


# Texts


def test_text_fonts_and_check(controller):
    fonts = controller.text_fonts()
    assert fonts["default_font"] == images.DEFAULT_FONT and fonts["default_color"] == images.DEFAULT_COLOR
    characters = next(font["characters"] for font in fonts["fonts"] if font["name"] == images.DEFAULT_FONT)
    assert "A" in characters
    check = controller.text_check("AB~一")
    assert check["missing_characters"] == sorted({"~", "一"} - set(characters))
    assert check["drawable"] and check["size"][0] > 0
    _code("FONT_UNKNOWN", controller.text_check, "A", font="Comic")


def test_text_add_and_update(controller, changes):
    result = controller.text_add("OCEAN", color="#00FF00", add_to_timeline=True, start=3, duration=12)
    asset = result["asset"]
    assert asset["kind"] == assets.TEXT and asset["name"] == "OCEAN.text" and asset["in_timeline"]
    assert result["layer"]["start"] == 3 and result["layer"]["duration"] == 12
    assert result["missing_characters"] == []
    added = next(change for name, change in changes if name == "assets")
    assert added.reason == "text" and added.select.name == "OCEAN.text"
    text = controller.project.find("OCEAN.text")
    assert text.text == {"text": "OCEAN", "font": images.DEFAULT_FONT, "color": "#00ff00"}
    height = controller.project.layer_of(text).height
    controller.layer_update("OCEAN.text", x=10, y=20, height=height * 2)
    layer_before = controller.project.layer_of(text)
    scale = layer_before.height / text.image.shape[0]

    changes.clear()
    result = controller.text_update("OCEAN.text", text="OCEAN BIRTH")
    assert result["text"]["color"] == "#00ff00", "what is not given stays"
    layer = controller.project.layer_of(text)
    assert (layer.x, layer.y, layer.start) == (10, 20, 3), "the layer keeps its place and timing"
    assert layer.width == pytest.approx(text.image.shape[1] * scale), "and its scale"
    change = _last(changes, "layers")
    assert change.reason == "text" and change.assets
    changes.clear()
    controller.text_update("OCEAN.text", text="OCEAN BIRTH")
    assert not changes, "the same text: nothing changes"

    _code("INVALID_ARGUMENT", controller.text_add, "A", color="green")
    _code("FONT_UNKNOWN", controller.text_add, "A", font="Comic")
    error = _code("TEXT_NOT_DRAWABLE", controller.text_add, "一二")
    assert error.details["missing_characters"]
    controller.import_bytes("card.png", _png())
    _code("NOT_A_TEXT", controller.text_update, "card.png", text="A")


# Success


def test_set_success(controller):
    seen = []
    controller.success_changed.connect(seen.append)
    revision = controller.project.scene.revision
    result = controller.set_success(False)
    assert result["success"] is False and controller.project.success is False and seen == [False]
    assert controller.project.scene.revision == revision + 1
    controller.new_project(discard_changes=True)
    assert controller.project.success is False, "the choice of the player stays with another project"
    controller.set_success(True)


# Custom objects, animations, roles


@pytest.fixture
def parts(fixtures, engine, controller):
    """A model, an effect model and an animation at the top level of the assets."""
    report = controller.import_files([fixtures.path("model"), fixtures.path("effect"), fixtures.path("animation")])
    assert not report["failed"]
    return [controller.project.items[0].path, controller.project.items[1].path, controller.project.items[2].path]


def test_custom_create_and_update(controller, changes, parts):
    model_path, effect_path, animation_path = parts
    custom = controller.custom_create("hero", [model_path, effect_path])
    assert custom["kind"] == assets.CUSTOM and custom["members"] == [model_path, effect_path]
    change = _last(changes, "assets")
    assert change.reason == "custom" and change.release and change.select.name == "hero"
    assert change.thumbnails[0].name == "hero"
    assert "drop an animation" in _last(changes, "toast")
    _code("INVALID_NAME", controller.custom_create, "hero", [model_path])
    _code("INVALID_NAME", controller.custom_create, "a/b", [model_path])
    _code("NOT_GROUPABLE", controller.custom_create, "other", [animation_path])
    _code("NOT_GROUPABLE", controller.custom_create, "other", ["hero"])
    _code("INVALID_ARGUMENT", controller.custom_create, "other", [])

    controller.set_animation("hero", animation_path)
    custom = controller.custom_update("hero", [model_path])
    assert custom["members"] == [model_path] and custom["animation"] == animation_path, "the animation stays"
    assert controller.project.items.index(controller.project.find("hero")) == 3, "and the place"
    _code("NOT_A_CUSTOM", controller.custom_update, model_path, [model_path])
    controller.project.find("hero").lock = assets.LOCKED
    _code("LOCKED_ASSET", controller.custom_update, "hero", [effect_path])
    controller.project.find("hero").lock = None
    # Custom objects are removed and renamed with the asset methods
    controller.rename_asset("hero", "hero2")
    controller.remove_asset("hero2")
    assert not controller.project.customs()


def test_animations(controller, changes, parts):
    model_path, effect_path, animation_path = parts
    controller.custom_create("hero", [model_path])
    summary = controller.animation_bind(animation_path, "hero")
    assert summary["animation"] == animation_path
    assert "animates" in _last(changes, "toast") and _last(changes, "assets").reason == "animation"
    assert controller.project_info()["bindings"] == [{"animation": animation_path, "target": "hero"}]
    controller.import_bytes("card.png", _png())
    _code("NOT_ANIMATABLE", controller.set_animation, "card.png", animation_path)
    _code("NOT_AN_ANIMATION", controller.set_animation, "hero", effect_path)
    _code("NOT_BOUND", controller.animation_unbind, animation_path, effect_path)
    assert controller.animation_unbind(animation_path) == {"animation": animation_path, "unbound": ["hero"]}
    assert controller.project.bindings == []
    controller.set_animation("hero", animation_path)
    assert controller.set_animation("hero", None)["animation"] is None
    assert "has no animation" in _last(changes, "toast")


def test_role_and_swap(controller, changes, parts):
    model_path = parts[0]
    summary = controller.role_set(model_path, "map")
    assert summary["role"] == "map" and _last(changes, "assets").reason == "role"
    assert controller.role_set(model_path, "")["role"] is None
    _code("INVALID_ARGUMENT", controller.role_set, model_path, "a b")
    _code("NO_TEMPLATE", controller.set_swapped, True)


def test_swap_in_a_template(fixtures, engine, controller):
    controller.open_project(fixtures.path("project"))
    template = controller.project.template
    if template is None or not template.slots:
        pytest.skip("the project fixture is not a template with slots")
    result = controller.set_swapped(not template.swapped)
    assert result["swapped"] == template.swapped
    assert all(set(link) == {"target", "animation"} for link in result["linked"])


def test_apply_command_line(controller, parts):
    model_path, effect_path, animation_path = parts
    seen = []
    controller.assets_changed.connect(seen.append)
    controller.apply_command_line([f"pair={model_path},{effect_path}"], [f"pair={animation_path}"])
    assert [custom.name for custom in controller.project.customs()] == ["pair"]
    assert seen[-1].reason == "custom" and [a.name for a in seen[-1].thumbnails] == ["pair"]
    assert controller.project.animation_of(controller.project.find("pair")).path == animation_path
    _code("INVALID_ARGUMENT", controller.apply_command_line, ["broken"])


# Scripts

SOURCE = b"function SkillFunc()\n{\n    local a = 1;\n}\n"


@pytest.fixture
def scripted(controller, tmp_path):
    controller.preferences.squirrel = True
    path = tmp_path / "skill.nut"
    path.write_bytes(SOURCE)
    report = controller.import_files([str(path)])
    assert report["added"] == ["skill.nut"]
    return controller, path


def test_script_get_and_set(scripted):
    controller, path = scripted
    script = controller.script_get("skill.nut")
    assert script["source"] == SOURCE.decode() and script["reference"] and not script["compiled"]
    assert script["source_path"] == str(path)
    controller.import_bytes("card.png", _png())
    _code("NOT_A_SCRIPT", controller.script_get, "card.png")
    if not squirrel.available():
        result = controller.script_set_source("skill.nut", "function SkillFunc() {}\n")
        assert result["warning"] and result["written"] is None
        return
    new = "function SkillFunc()\n{\n    local b = 2;\n}\n"
    result = controller.script_set_source("skill.nut", new)
    assert result == {"path": "skill.nut", "written": str(path), "warning": None}
    assert path.read_bytes() == new.encode() and controller.script_get("skill.nut")["source"] == new
    error = _code("SCRIPT_ERROR", controller.script_set_source, "skill.nut", "function (")
    assert error.details["error"]
    assert path.read_bytes() == new.encode(), "nothing changes when it does not compile"


def test_script_compile(scripted):
    controller, _ = scripted
    if not squirrel.available():
        _code("UNSUPPORTED_PLATFORM" if sys.platform != "win32" else "TOOLS_MISSING", controller.script_compile,
              "skill.nut")
        return
    compiled = controller.script_compile("skill.nut")
    assert compiled["name"] == "skill.nutb" and compiled["kind"] == assets.SQUIRREL
    assert squirrel.is_compiled(controller.project.find("skill.nutb").packed())
    _code("ASSET_EXISTS", controller.script_compile, "skill.nut")
    assert controller.script_compile("skill.nut", overwrite=True)["name"] == "skill.nutb"
    assert [a.name for a in controller.project.items] == ["skill.nut", "skill.nutb"]
    assert controller.script_decompile("skill.nutb", overwrite=True)["name"] == "skill.nut"
    controller.script_set_source("skill.nut", "function SkillFunc() {}\n")
    controller.project.find("skill.nut").data = b"function ("
    _code("SCRIPT_ERROR", controller.script_compile, "skill.nut")
