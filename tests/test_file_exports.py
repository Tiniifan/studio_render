"""Exports of files (controller.archive_export_file, archive_extract, texture_export, camera_export,
animation_export, asset_export_many, project_export_package): what is written equals what the archive holds, a
temporary folder by default, no overwrite without overwrite=True. On the local fixture archives."""
import hashlib
import io
import json
import os

import numpy as np
import pytest
from PIL import Image

import edit
from core import eleven
from core import model as model_module
from conftest import require_engine
from core.controller import ControllerError, StudioController
from core.preferences import Preferences


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model_module.shutdown_pool()


def _code(code, function, *args, **kwargs):
    with pytest.raises(ControllerError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


def _sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def scene(fixtures, tmp_path):
    require_engine(fixtures.engine)
    controller = StudioController(fixtures.engine, Preferences(str(tmp_path / "studio_render.ini")))
    paths = [fixtures.path(key) for key in ("model", "animation", "camera", "package")]
    added = controller.import_files(paths)["added"]
    assert len(added) == 4
    return controller, added


def test_archive_export_file_and_extract(scene, tmp_path):
    controller, (model, animation, camera, package) = scene
    files = edit.ArchiveEdit(controller.find(model).data, model).files

    one = controller.archive_export_file(model, "000.prm")
    assert one["temporary"] and os.path.basename(one["path"]) == "000.prm"
    with open(one["path"], "rb") as stream:
        assert stream.read() == files["000.prm"]
    dest = str(tmp_path / "mesh.prm")
    assert controller.archive_export_file(model, "000.prm", dest)["path"] == dest
    _code("FILE_EXISTS", controller.archive_export_file, model, "000.prm", dest)
    assert controller.archive_export_file(model, "000.prm", dest, overwrite=True)["size"] == len(files["000.prm"])
    assert controller.archive_export_file(model, "000.prm", str(tmp_path))["path"] == str(tmp_path / "000.prm")
    _code("FILE_NOT_FOUND", controller.archive_export_file, model, "none.bin")
    _code("INVALID_ARGUMENT", controller.archive_export_file, model, "000.prm", str(tmp_path / "missing" / "x.prm"))

    extracted = controller.archive_extract(model)
    assert extracted["temporary"] and extracted["count"] == len(files)
    on_disk = {}
    for name in os.listdir(extracted["folder"]):
        with open(os.path.join(extracted["folder"], name), "rb") as stream:
            on_disk[name] = stream.read()
    assert on_disk == files, "the round trip gives the archive's files"
    packed = eleven.xpck().pack_archive_bytes(on_disk)
    assert eleven.xpck().open_file(packed) == files

    folder = str(tmp_path / "extracted")
    assert controller.archive_extract(model, folder)["folder"] == folder
    _code("FILE_EXISTS", controller.archive_extract, model, folder)
    assert controller.archive_extract(model, folder, overwrite=True)["count"] == len(files)
    # An archive inside a package
    child = controller.find(package).children[0]
    assert controller.archive_extract(child.path)["count"] == len(edit.ArchiveEdit(child.data, child.name).files)
    _code("NOT_AN_ARCHIVE", controller.archive_extract, controller.import_bytes("card.png", _png())["added"][0])


def _png():
    stream = io.BytesIO()
    Image.new("RGBA", (8, 8), (0, 255, 0, 255)).save(stream, "PNG")
    return stream.getvalue()


def test_texture_export(scene, tmp_path):
    controller, (model, *_) = scene
    archive = edit.ArchiveEdit(controller.find(model).data, model)
    texture = archive.texture(0)
    result = controller.texture_export(model)
    assert result["temporary"] and result["path"].endswith(".png") and result["file"] == texture.file
    pixels = np.asarray(Image.open(result["path"]).convert("RGBA"))
    assert pixels.shape == (texture.height, texture.width, 4)
    assert np.array_equal(pixels, np.asarray(Image.open(io.BytesIO(texture.to_png())).convert("RGBA")))
    assert np.array_equal(pixels[::-1], texture.rgba) or np.array_equal(pixels, texture.rgba), \
        "the PNG holds the decoded pixels"
    dest = str(tmp_path / "texture.png")
    controller.texture_export(model, texture.file, dest)
    _code("FILE_EXISTS", controller.texture_export, model, texture.file, dest)
    _code("INVALID_ARGUMENT", controller.texture_export, model, None, str(tmp_path / "texture.jpg"))
    _code("EDIT_FAILED", controller.texture_export, model, "no texture")


def test_camera_and_animation_export(scene, tmp_path):
    controller, (model, animation, camera, package) = scene
    cameras = controller.camera_export(camera)
    with open(cameras["path"], encoding="utf-8") as stream:
        document = json.load(stream)
    archive = edit.ArchiveEdit(controller.find(camera).data, camera)
    assert document["asset"] == camera and len(document["cameras"]) == cameras["cameras"] == len(archive.cameras())
    first = document["cameras"][0]
    assert set(first["values"]) <= {"location", "aim", "focal_length", "roll"} and first["frame_count"] >= 0
    assert document["camera_order"] == archive.camera_order()

    animations = controller.animation_export(animation, str(tmp_path))
    assert animations["path"] == str(tmp_path / (os.path.splitext(animation)[0] + "_animation.json"))
    with open(animations["path"], encoding="utf-8") as stream:
        document = json.load(stream)
    decoded = edit.ArchiveEdit(controller.find(animation).data, animation).animations()
    assert len(document["animations"]) == len(decoded)
    assert document["animations"][0]["frame_count"] == decoded[0].frame_count
    keys = sum(len(node["keys"]) for track in document["animations"][0]["tracks"] for node in track["nodes"])
    assert keys == sum(len(node.Frames) for _, node in decoded[0].nodes())
    _code("FILE_EXISTS", controller.animation_export, animation, str(tmp_path))
    _code("NOT_EXPORTABLE", controller.camera_export, model)
    _code("NOT_EXPORTABLE", controller.animation_export, camera)


def _edit_texture(controller, path):
    def work(archive):
        texture = archive.texture(0)
        texture.rgba = texture.rgba[:, ::-1].copy()
        archive.save_texture(texture)
    return controller.archive_transaction(path, work)


def test_project_export_package(scene, tmp_path):
    controller, (model, animation, camera, package) = scene
    _code("NOTHING_MODIFIED", controller.project_export_package)
    before_model = bytes(controller.find(model).data)
    before_package = bytes(controller.find(package).data)
    assert _edit_texture(controller, model)["committed"]
    child = next(child for child in controller.find(package).children
                 if any(name.endswith(".xi") for name in edit.ArchiveEdit(child.data, child.name).files))
    child_before = bytes(child.data)
    assert _edit_texture(controller, child.path)["committed"]

    folder = str(tmp_path / "package")
    result = controller.project_export_package(folder)
    assert result["folder"] == folder and not result["temporary"]
    with open(result["manifest"], encoding="utf-8") as stream:
        manifest = json.load(stream)
    entries = {entry["file"]: entry for entry in manifest["files"]}
    assert set(entries) == {model, package}
    model_entry, package_entry = entries[model], entries[package]
    with open(os.path.join(folder, model), "rb") as stream:
        written = stream.read()
    assert written == controller.find(model).data
    assert model_entry["sha256_before"] == _sha(before_model) and model_entry["sha256_after"] == _sha(written)
    assert any(name.endswith(".xi") for name in model_entry["archives"][0]["changed_files"])
    with open(os.path.join(folder, package), "rb") as stream:
        written = stream.read()
    assert package_entry["sha256_before"] == _sha(before_package) and package_entry["sha256_after"] == _sha(written)
    inner = package_entry["archives"]
    assert [each["file"] for each in inner] == [child.name] and inner[0]["sha256_before"] == _sha(child_before)
    files = eleven.xpck().open_file(written)
    assert files[child.name] == controller.find(child.path).data, "the package holds the edited archive"
    _code("FILE_EXISTS", controller.project_export_package, folder)
    assert controller.project_export_package(folder, overwrite=True)["files"]
    assert controller.project_export_package()["temporary"]

    # Undone back to the original: nothing left to export
    controller.asset_restore_original(model)
    controller.asset_restore_original(child.path)
    _code("NOTHING_MODIFIED", controller.project_export_package)


def test_asset_export_many(scene, tmp_path):
    controller, (model, animation, camera, package) = scene
    native = controller.asset_export_many(all=True)
    assert native["temporary"] and native["format"] == "native"
    assert sorted(os.listdir(native["folder"])) == sorted([model, animation, camera, package])
    with open(os.path.join(native["folder"], model), "rb") as stream:
        assert stream.read() == controller.find(model).data

    folder = str(tmp_path / "many")
    chosen = controller.asset_export_many(paths=[model, camera], dest_dir=folder)
    assert chosen["count"] == 2 and sorted(os.listdir(folder)) == sorted([model, camera])
    _code("FILE_EXISTS", controller.asset_export_many, paths=[model], dest_dir=folder)
    assert controller.asset_export_many(paths=[model], dest_dir=folder, overwrite=True)["count"] == 1

    converted = controller.asset_export_many(paths=[model, animation], format="obj")
    assert converted["count"] == 1 and converted["exported"][0]["format"] == "obj"
    assert converted["skipped"][0]["asset"] == animation and converted["skipped"][0]["code"] == "NOT_EXPORTABLE"
    models = controller.asset_export_many(kind="model", format="dae")
    assert models["count"] >= 1 and all(item["format"] == "dae" for item in models["exported"])

    assert controller.asset_export_many(all=True, only_modified=True)["count"] == 0
    _edit_texture(controller, model)
    modified = controller.asset_export_many(all=True, only_modified=True)
    assert [item["asset"] for item in modified["exported"]] == [model]
    _code("INVALID_ARGUMENT", controller.asset_export_many)
    _code("INVALID_ARGUMENT", controller.asset_export_many, paths=[model], all=True)
