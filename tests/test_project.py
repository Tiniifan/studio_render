"""The project model (core/project.py): assets, custom objects, bindings, layers, texts, saving and loading a .srp."""
import io
import os

import numpy as np
import pytest
from PIL import Image

from core import assets
from core import images
from conftest import require_engine
from core.project import DEFAULT_LAYER_DURATION, Project, ProjectError


def _png(width=40, height=20, color=(255, 0, 0, 255)):
    stream = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(stream, "PNG")
    return stream.getvalue()


def _save_and_load(project, folder, name="project.srp"):
    path = os.path.join(folder, name)
    project.save(path)
    assert not project.dirty
    return Project.load(path)


# Pictures only: no engine and no game data needed


def test_text_asset():
    project = Project()
    spec = images.text_spec("Hello", color="FF0000")
    assert spec == {"text": "Hello", "font": images.DEFAULT_FONT, "color": "#ff0000"}
    text = project.add_text(spec)
    assert text.kind == assets.TEXT
    assert text.name == "Hello.text"
    assert text.is_picture and text.image.ndim == 3 and text.image.shape[2] == 4
    assert text.text == spec
    assert project.dirty

    project.set_text(text, images.text_spec("Hello again", color="#00ff00"))
    assert text.text["text"] == "Hello again"
    assert images.read_text(text.data)["color"] == "#00ff00"


def test_text_name_and_color():
    assert images.text_name(images.text_spec('  a/b:c*  \nsecond line')) == "abc.text"
    assert images.text_name(images.text_spec("")) == "text.text"
    assert images.normal_color("nonsense") == images.DEFAULT_COLOR
    assert images.rgb("#102030") == (0x10, 0x20, 0x30)


def test_unique_names():
    project = Project()
    first = project.add("picture.png", _png())
    second = project.add("picture.png", _png())
    assert (first.name, second.name) == ("picture.png", "picture_2.png")


def test_layers():
    project = Project()
    small = project.add("small.png", _png(40, 20))
    large = project.add("large.png", _png(800, 240, (0, 0, 255, 255)))
    text = project.add_text(images.text_spec("TEXT"))

    first = project.add_layer(small, start=10)
    assert project.add_layer(small) is first, "a picture is put in the timeline once"
    assert (first.start, first.duration, first.end) == (10, DEFAULT_LAYER_DURATION, 10 + DEFAULT_LAYER_DURATION - 1)
    # Native size, centred on the 400x240 top screen
    assert (first.x, first.y, first.width, first.height) == (180.0, 110.0, 40.0, 20.0)

    second = project.add_layer(large, start=-5, duration=0)
    assert (second.start, second.duration) == (0, 1)
    # Shrunk to fit the screen
    assert (second.width, second.height) == (400.0, 120.0)
    assert second.y == 60.0

    third = project.add_layer(text)
    assert project.layers == [first, second, third]
    project.move_layer(third, -1)
    assert project.layers == [first, third, second]
    project.move_layer(first, -1)
    assert project.layers == [first, third, second]
    project.move_layer(first, 5)
    assert project.layers == [third, second, first]

    assert project.layers_at(0) == [third, second]
    assert project.layers_at(5) == [third], "the second layer lasts one frame"
    first.visible = False
    assert first not in project.layers_at(20)
    assert project.layers_end() == first.end

    first.x, first.y, first.width, first.height = 1, 2, 3, 4
    first.fit()
    assert (first.x, first.y, first.width, first.height) == (180.0, 110.0, 40.0, 20.0)

    with pytest.raises(ProjectError):
        project.add_layer(assets.Asset("x.bin", b"", assets.OTHER))

    project.remove(small)
    assert first not in project.layers
    project.remove_layer(second)
    assert project.layers == [third]


def test_pictures_round_trip(tmp_path):
    project = Project()
    picture = project.add("picture.png", _png(64, 32))
    text = project.add_text(images.text_spec("Round trip", color="#123456"))
    layer = project.add_layer(picture, start=3, duration=12)
    layer.x, layer.y, layer.width, layer.height = 10.12345, 20.5, 32.0, 16.0
    project.add_layer(text, start=7).visible = False

    loaded = _save_and_load(project, tmp_path)
    assert loaded.to_json() == project.to_json()
    assert [a.name for a in loaded.items] == ["picture.png", "Round trip.text"]
    assert loaded.find("Round trip.text").text == text.text
    assert np.array_equal(loaded.find("picture.png").image, picture.image)
    assert loaded.layers[0].x == pytest.approx(10.123)
    assert loaded.layers[1].visible is False
    assert not loaded.dirty


def test_rename_rules():
    project = Project()
    picture = project.add("a.png", _png())
    project.add("b.png", _png())
    project.rename(picture, "c.png")
    assert picture.name == "c.png" and project.find("c") is picture
    for bad in ("b.png", "B.PNG", "a/b.png", "a:b.png", ""):
        with pytest.raises(ProjectError):
            project.rename(picture, bad)
    # A name that is only stripped is accepted as the stripped name
    project.rename(picture, "d.png ")
    assert picture.name == "d.png"


# Archives: the local fixture files and an installed engine


@pytest.fixture
def project(fixtures, engine):
    project = Project(engine)
    project.add("model.xc", fixtures.read("model"))
    project.add("effect.xc", fixtures.read("effect"))
    project.add("anim.xc", fixtures.read("animation"))
    project.add("cam.xv", fixtures.read("camera"))
    return project


def test_add_archives(project):
    kinds = {asset.name: asset.kind for asset in project.items}
    assert kinds == {"model.xc": assets.MODEL, "effect.xc": assets.MODEL, "anim.xc": assets.ANIMATION,
                     "cam.xv": assets.CAMERA}
    assert all(asset.error is None and asset.model is not None for asset in project.items)
    assert project.scene.cameras, "the .xv adds its cameras to the scene"
    assert project.animatable(project.find("model.xc"))
    assert project.animations() == [project.find("anim.xc")]
    assert assets.drives_armature(project.find("anim.xc"))


def test_package(fixtures, engine):
    project = Project(engine)
    package = project.add("tech.pck", fixtures.read("package"))
    assert package.is_package and package.children
    assert all(child.parent is package for child in package.children)
    assert project.find(package.children[0].path) is package.children[0]
    # Packed again from its archives: the same archives come back
    files = assets.archive_files(package.packed())
    assert sorted(assets.nested_archives(files)) == sorted(child.name for child in package.children)


def test_custom_object_and_bindings(project):
    model, effect, animation = project.find("model.xc"), project.find("effect.xc"), project.find("anim.xc")
    assert project.groupable(model) and not project.groupable(animation)
    custom = project.create_custom("Ball", [model, effect])
    assert custom.kind == assets.CUSTOM and custom.members == [model, effect]
    assert project.users_of(model) == [custom]
    assert not project.animatable(model), "a part of a custom object takes no animation of its own"
    assert all(not entry.visible for entry in project.scene.owned(model)), "the object draws its parts"
    assert project.scene.owned(custom)

    with pytest.raises(ProjectError):
        project.create_custom("ball", [model])
    with pytest.raises(ProjectError):
        project.create_custom("Nothing", [animation])

    assert project.set_animation(custom, animation)
    assert project.animation_of(custom) is animation
    assert project.bound_targets(animation) == [custom]
    assert not project.set_animation(custom, animation), "already its animation"
    project.set_animation(custom, None)
    assert project.animation_of(custom) is None and not project.bindings

    project.set_animation(custom, animation)
    project.remove(custom)
    assert not project.bindings and model in project.items
    assert all(entry.visible for entry in project.scene.owned(model)), "a part is drawn on its own again"


def test_remove_member_and_replace(fixtures, project):
    model, effect, animation = project.find("model.xc"), project.find("effect.xc"), project.find("anim.xc")
    custom = project.create_custom("Ball", [model, effect])
    project.set_animation(custom, animation)

    project.remove(effect)
    assert custom.members == [model]
    assert project.animation_of(custom) is animation

    new, lost = project.replace(model, "other.xc", fixtures.read("effect_large"))
    assert lost == []
    assert custom.members == [new] and project.items.index(new) == 0
    assert project.animation_of(custom) is animation

    replaced, lost = project.replace(animation, "cam2.xv", fixtures.read("camera"))
    assert replaced.kind == assets.CAMERA
    assert lost and project.animation_of(custom) is None

    project.remove(new)
    assert custom not in project.items, "a custom object without parts is removed"


def test_save_and_load(tmp_path, fixtures, project):
    model, effect, animation = project.find("model.xc"), project.find("effect.xc"), project.find("anim.xc")
    custom = project.create_custom("Ball", [model, effect], index=1)
    project.set_animation(custom, animation)
    project.rename(project.find("cam.xv"), "camera.xv")
    text = project.add_text(images.text_spec("Title"))
    project.add_layer(text, start=4)
    project.add("tech.pck", fixtures.read("package"))
    project.set_visible(model, False)

    loaded = _save_and_load(project, tmp_path)
    assert loaded.to_json() == project.to_json()
    assert loaded.engine_id == project.engine_id
    assert [a.path for a in loaded.walk()] == [a.path for a in project.walk()]
    assert loaded.animation_of(loaded.find("Ball")) is loaded.find("anim.xc")
    assert loaded.path == str(tmp_path / "project.srp") and loaded.name == "project"

    # Saved again, the file holds the same project
    again = _save_and_load(loaded, tmp_path, "again.srp")
    assert again.to_json() == project.to_json()


def test_template_project(tmp_path, fixtures):
    path = fixtures.path("project")
    data = Project.read_json(path)
    require_engine(data.get("engine") or "IE4")
    project = Project.load(path, check_scripts=False)
    assert project.template is not None
    if data.get("template", {}).get("official"):
        assert project.path is None and not project.template.official, "an official template opens as a new project"
    assert len(project.customs()) == len(data.get("custom_objects", []))
    assert all(asset.error is None for asset in project.walk() if asset.kind != assets.SQUIRREL)

    loaded = _save_and_load(project, tmp_path)
    assert loaded.to_json() == project.to_json()
    locked = [a for a in loaded.items if a.lock == assets.LOCKED]
    for asset in locked:
        assert not loaded.can_remove(asset) and not loaded.can_rename(asset)
        with pytest.raises(ProjectError):
            loaded.remove(asset)
