"""The editing library (edit/) and archive_edit: every writable file of the fixture archives decoded, written by
studio_eleven's writers and decoded again gives the same object (not the same bytes); meshes keep their geometry,
weights and bones whatever the numbering; validation; archive_edit headless (commit, undo, restore, script and
validation errors, locks, the allow_scripts preference, a project saved and opened again, an archive inside a
package); the console (archive edit --script-file) and the MCP server."""
import asyncio
import io
import json
import os

import numpy as np
import pytest

import edit
from core import model
import ops
from core.controller import ControllerError, StudioController
from core.preferences import Preferences

ARCHIVES = ("model", "effect", "animation", "camera", "package_alt")


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model.shutdown_pool()


def _archives(fixtures, key):
    """The ArchiveEdit of a fixture, or of each archive of a package fixture; textures keep their pixel format."""
    archive = edit.open_archive(fixtures.path(key), fixtures.engine, best_pixel_format=False)
    if not fixtures.path(key).lower().endswith(".pck"):
        return [archive]
    return [edit.ArchiveEdit(archive.raw(name), name, fixtures.engine, best_pixel_format=False)
            for name in archive.names() if edit.file_format(name) == "archive"]


def corners(mesh):
    """The triangles of a mesh as sorted tuples of corner attributes (position, normal, uvs, colors, tint and
    {bone hash: weight}), each triangle rotated to start at its smallest corner: the same whatever the numbering of
    the vertices or the order of the strips. Zero-area triangles whose corners are the same vertex are left out (the
    writer merges such corners, as the export of the addon does)."""
    result = []
    for triangle in mesh.triangles:
        corner = []
        for index in triangle:
            influence = {}
            if mesh.skinned:
                for slot in range(4):
                    weight = float(mesh.weights[index, slot])
                    if weight != 0:
                        bone = mesh.bone_hashes[int(mesh.bone_indices[index, slot])]
                        influence[bone] = influence.get(bone, 0.0) + weight
            corner.append(tuple(np.concatenate([mesh.positions[index], mesh.normals[index], mesh.uv0[index],
                                                mesh.uv1[index], mesh.colors[index], mesh.tints[index]]).tolist())
                          + (tuple(sorted(influence.items())),))
        if len(set(corner)) < 3:
            continue
        first = corner.index(min(corner))
        result.append(tuple(corner[first:] + corner[:first]))
    return sorted(result)


def same(kind, before, after):
    if kind == "mesh":
        return corners(before) == corners(after)
    if kind == "texture":
        if before.pixel_format != after.pixel_format or before.rgba.shape != after.rgba.shape:
            return False
        if before.pixel_format in ("ETC1", "ETC1A4"):
            # Lossy: encoding the decoded pixels again moves some of them a little
            difference = np.abs(before.rgba.astype(int) - after.rgba.astype(int))
            return difference.mean() < 2 and difference.max() < 64
        return np.array_equal(before.rgba, after.rgba)
    if kind == "animation":
        return before.to_json() == after.to_json()
    return json.dumps(before.to_json(), default=str) == json.dumps(after.to_json(), default=str)


# The library on the fixture archives

@pytest.mark.parametrize("key", ARCHIVES)
def test_round_trip(fixtures, key):
    """decode -> encode -> decode gives the same object for every file a save_* writes."""
    written = 0
    for archive in _archives(fixtures, key):
        for file in archive.names():
            kind = edit.file_format(file)
            if kind not in edit.WRITABLE:
                continue
            try:
                before = archive.decode(file)
            except edit.EditError:
                continue        # a file the readers of studio_eleven cannot read (kept as bytes)
            if before is None or getattr(before, "read_only", False):
                continue
            snapshot = json.dumps(before.to_json(), default=str) if kind != "mesh" else corners(before)
            archive.save(before)
            after = archive.decode(file)
            assert after is not before
            if kind == "mesh":
                assert corners(after) == snapshot, f"{archive.name}/{file}"
            elif kind == "texture":
                assert same(kind, before, after), f"{archive.name}/{file}"
            else:
                assert json.dumps(after.to_json(), default=str) == snapshot, f"{archive.name}/{file}"
            written += 1
        report = edit.validate(archive)
        assert not report["errors"], (archive.name, report)
    assert written


def test_mesh(fixtures):
    archive = edit.open_archive(fixtures.path("model"), fixtures.engine)
    mesh = archive.mesh(0)
    assert archive.mesh(mesh.name) is mesh and archive.mesh(mesh.file) is mesh
    assert mesh.skinned and mesh.bone_names and len(mesh.bone_names) == len(mesh.bone_hashes)
    texspace = mesh.texspace
    low, high = mesh.bounds()
    assert np.allclose(texspace[0], (low + high) / 2, atol=1e-3) and np.allclose(texspace[1], (high - low) / 2, atol=1e-3)

    # Same geometry, weights and bones whatever the numbering; the texspace stays while the positions do
    order = np.random.default_rng(1).permutation(mesh.vertex_count)
    inverse = np.argsort(order)
    for key in ("positions", "normals", "uv0", "uv1", "colors", "tints", "weights", "bone_indices"):
        setattr(mesh, key, getattr(mesh, key)[order])
    mesh.triangles = inverse[mesh.triangles]
    snapshot = corners(mesh)
    archive.save_mesh(mesh)
    again = archive.mesh(0)
    assert corners(again) == snapshot and sorted(again.bone_hashes) == sorted(mesh.bone_hashes)
    assert np.allclose(again.texspace, texspace, atol=1e-5)

    # Moved: the texspace follows the bounding box; a bone known only by its hash keeps its hash
    again.positions[:, 1] += 3.0
    again.bone_names[0] = edit.hash_name(again.bone_hashes[0])
    archive.save_mesh(again)
    moved = archive.mesh(0)
    assert moved.texspace[0][1] == pytest.approx(texspace[0][1] + 3.0, abs=1e-4)
    assert moved.bone_hashes == again.bone_hashes or sorted(moved.bone_hashes) == sorted(again.bone_hashes)

    # Deleting triangles, base transparency and draw priority are written
    moved.delete_triangles(np.arange(10))
    moved.base_transparency, moved.draw_priority = 128, 0x105
    archive.save_mesh(moved)
    last = archive.mesh(0)
    assert last.triangle_count <= moved.triangle_count and last.base_transparency == 128
    assert last.draw_priority == 0x105
    with pytest.raises(edit.EditError):
        last.triangles = last.triangles.copy()
        last.triangles[0, 0] = last.vertex_count
        archive.save_mesh(last)


def test_texture_material_and_others(fixtures, tmp_path):
    archive = edit.open_archive(fixtures.path("model"), fixtures.engine)
    texture = archive.texture(0)
    assert texture.name and texture.sampler and texture.rgba.dtype == np.uint8
    png = texture.to_png()
    texture.rgba[..., 0] = 255
    archive.save_texture(texture, "RGBA8")
    assert archive.texture(0).rgba[..., 0].min() == 255 and archive.texture(0).pixel_format == "RGBA8"
    texture = archive.texture(0)
    texture.set_png(png)
    archive.save_texture(texture, "best")
    assert archive.texture(0).pixel_format in edit.pixel_format_names()
    with pytest.raises(edit.EditError):
        archive.save_texture(texture, "NOPE")

    material = archive.material(0)
    assert material.atr is not None and material.lighting is not None and material.textures
    material.atr["blend_rgb_destination"] = 0x0001
    material.atr["depth_write"] = False
    material.lighting.diffuse = (1.0, 0.0, 0.0)
    archive.save_material(material)
    archive._decoded.clear()
    again = archive.material(material.name)
    assert again.resolved()["blend_rgb_destination"] == 1 and again.resolved()["depth_write"] is False
    assert again.lighting.diffuse == pytest.approx((1.0, 0.0, 0.0))
    assert edit.atr_constants()[0x0302] == "SRC_ALPHA"

    bones = archive.bones()
    assert bones and all(bone["name"] for bone in bones)
    prop = archive.prop(0)
    prop.value = 2.5
    archive.save_prop(prop)
    archive._decoded.clear()
    assert archive.prop(0).value == pytest.approx(2.5)
    changed = {change["file"] for change in archive.changes()}
    assert {"000.xi", texture.file, material.atr_file, material.mtr_file, "000.cmn"} >= changed - {texture.file}
    assert not edit.validate(archive)["errors"]
    summary = edit.summary(archive)
    assert summary["meshes"][0]["vertices"] and summary["textures"] and len(json.dumps(summary)) < 20000


def test_animation_split_and_camera(fixtures):
    archive = edit.open_archive(fixtures.path("animation"), fixtures.engine)
    animation = archive.animation(0)
    count, last = animation.frame_count, animation.summary()["last_key"]
    animation.shift(5)
    animation.frame_count += 5
    archive.save_animation(animation)
    split = archive.split(0)
    split.end += 5
    archive.save_split(split)
    archive._decoded.clear()
    assert archive.animation(0).frame_count == count + 5 and archive.animation(0).summary()["last_key"] == last + 5
    assert archive.split(0).end == split.end
    assert not edit.validate(archive)["errors"]

    cameras = edit.open_archive(fixtures.path("camera"), fixtures.engine)
    order = cameras.camera_order()
    assert order and [camera.file for camera in cameras.cameras()][:len(order)] == order
    camera = cameras.camera(order[0])
    first = min(camera.values["location"])
    camera.values["location"][first] = [value + 10 for value in camera.values["location"][first]]
    cameras.save_camera(camera)
    cameras.set_camera_order(list(reversed(order)))
    cameras._decoded.clear()
    assert cameras.camera(order[0]).values["location"][first] == pytest.approx(camera.values["location"][first])
    assert cameras.camera_order() == list(reversed(order))
    assert not edit.validate(cameras)["errors"]


@pytest.mark.parametrize("name", edit.COMPRESSIONS)
def test_compression(fixtures, name):
    """Every compression of the addon writes files that decode the same; the blocks use it; the global comes back."""
    from core import eleven
    compressor = eleven.module("compression.compressor")
    previous = compressor.default_compression
    archive = edit.open_archive(fixtures.path("model"), fixtures.engine, compression=name, best_pixel_format=False)
    mesh, texture, material = archive.mesh(0), archive.texture(0), archive.material(0)
    snapshot, pixels = corners(mesh), texture.rgba.copy()
    lighting = json.dumps(material.lighting.to_dict(), default=str)
    archive.save_mesh(mesh)
    archive.save_texture(texture)
    archive.save_material(material)
    assert compressor.default_compression == previous
    assert corners(archive.mesh(0)) == snapshot and np.array_equal(archive.texture(0).rgba, pixels)
    assert json.dumps(archive.material(0).lighting.to_dict(), default=str) == lighting
    changes = {change["file"]: change for change in archive.changes()}
    assert changes["000.prm"]["compression"] == name and changes["000.xi"]["pixel_format"] == texture.pixel_format
    data = archive.pack()
    assert compressor.default_compression == previous
    # The first block of the archive (its name table) is compressed with the method chosen (an LZ10 fallback when a
    # Huffman tree is too deep, as compressor.compress does)
    method = data[(int.from_bytes(data[8:10], "little") * 4)] & 7
    expected = {"NONE": (0,), "LZ10": (1,), "HUFFMAN_4": (2, 1), "HUFFMAN_8": (3, 1), "RLE": (4,)}
    assert name == "BEST" or method in expected[name]
    assert not edit.validate(edit.ArchiveEdit(data, archive.name, fixtures.engine))["errors"]


def test_best_pixel_format_and_restored_global(fixtures):
    from core import eleven
    compressor = eleven.module("compression.compressor")
    best = eleven.module("formats.texture.best_pixel_format")
    previous = compressor.default_compression
    archive = edit.open_archive(fixtures.path("model"), fixtures.engine)
    texture = archive.texture(0)
    own = texture.pixel_format
    expected = best.find_best_pixel_format(np.ascontiguousarray(texture.rgba), texture.width, texture.height,
                                           list(compressor.LEVEL5_COMPRESSIONS))
    archive.save_texture(texture)
    assert archive.texture(0).pixel_format == expected
    assert archive.written["000.xi"] == {"compression": "BEST", "pixel_format": expected}
    archive.save_texture(archive.texture(0), best_pixel_format=False)
    assert archive.texture(0).pixel_format == expected, "off: the texture keeps the format it has"
    texture = archive.texture(0)
    archive.save_texture(texture, "RGBA8", best_pixel_format=True)
    assert archive.texture(0).pixel_format == "RGBA8", "an explicit pixel format wins"
    assert own
    only_lz10 = best.find_best_pixel_format(np.ascontiguousarray(texture.rgba), texture.width, texture.height,
                                            [compressor.LZ10])
    archive.save_texture(archive.texture(0), compression="LZ10")
    assert archive.texture(0).pixel_format == only_lz10 and archive.written["000.xi"]["compression"] == "LZ10"

    with pytest.raises(RuntimeError):
        with edit.compression("RLE"):
            assert compressor.default_compression == compressor.RLE
            raise RuntimeError("inside")
    assert compressor.default_compression == previous
    broken = archive.mesh(0)
    broken.triangles = broken.triangles + broken.vertex_count
    with pytest.raises(edit.EditError):
        archive.save_mesh(broken)
    assert compressor.default_compression == previous
    with pytest.raises(edit.EditError):
        edit.ArchiveEdit(archive.data, "x", compression="ZIP")


def test_validation(fixtures):
    archive = edit.open_archive(fixtures.path("model"), fixtures.engine)
    assert edit.validate(archive) == {"errors": [], "warnings": []}
    archive.add("001.xi", archive.raw("000.xi"))
    assert any("not used" in text for text in edit.validate(archive)["errors"])
    archive.remove("001.xi")
    archive.set_raw("000.prm", b"XMPR" + bytes(60))
    assert any(text.startswith("000.prm") for text in edit.validate(archive)["errors"])
    with pytest.raises(edit.EditError):
        archive.raw("nothing.bin")
    listing = {item["name"]: item for item in edit.list_files(archive)}
    assert listing["000.prm"]["writable"] and not listing["000.mbn"]["writable"] and listing["RES.bin"]["decoded"]


# archive_edit in the controller, headless

@pytest.fixture
def controller(tmp_path, fixtures, engine):
    ctl = StudioController(fixtures.engine, Preferences(str(tmp_path / "studio_render.ini")))
    report = ctl.import_files([fixtures.path("model")])
    assert report["added"]
    return ctl, report["added"][0]


MOVE = "mesh = archive.mesh(0)\nmesh.positions[:, 1] += 2.0\narchive.save_mesh(mesh)\nprint(mesh.vertex_count)"


def _top(ctl, path):
    return float(max(mesh.positions[:, 1].max() for mesh in ctl.project.find(path).model.meshes))


def test_archive_edit_commit_undo_restore(controller):
    ctl, path = controller
    top = _top(ctl, path)
    changes = []
    ctl.assets_changed.connect(lambda change: changes.append(change.reason))
    result = ctl.archive_edit(path, MOVE)
    assert result["committed"] and result["undo_depth"] == 1 and result["stdout"].strip().isdigit()
    assert [change["file"] for change in result["changed"]] == ["000.prm"] and changes == ["replace"]
    assert _top(ctl, path) == pytest.approx(top + 2.0, abs=1e-3)
    assert ctl.has_unsaved_changes()

    dry = ctl.archive_edit(path, MOVE, commit=False)
    assert not dry["committed"] and dry["changed"] and _top(ctl, path) == pytest.approx(top + 2.0, abs=1e-3)
    nothing = ctl.archive_edit(path, "archive.mesh(0).positions += 1")
    assert not nothing["committed"] and "save" in nothing["note"]

    ctl.archive_edit(path, MOVE, render=True)
    assert _top(ctl, path) == pytest.approx(top + 4.0, abs=1e-3)
    undone = ctl.asset_undo(path)
    assert undone["undo_depth"] == 1 and not undone["original"]
    assert _top(ctl, path) == pytest.approx(top + 2.0, abs=1e-3)
    restored = ctl.asset_restore_original(path)
    assert restored["original"] and _top(ctl, path) == pytest.approx(top, abs=1e-3)
    ctl.asset_undo(path)
    assert _top(ctl, path) == pytest.approx(top + 2.0, abs=1e-3)
    assert ctl.asset_undo(path)["original"] and _top(ctl, path) == pytest.approx(top, abs=1e-3)
    with pytest.raises(ControllerError) as caught:
        ctl.asset_undo(path)
    assert caught.value.code == "NOTHING_TO_UNDO"


def test_archive_edit_refusals(controller):
    ctl, path = controller
    data = ctl.project.find(path).data
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(path, "print('before')\nraise ValueError('boom')")
    assert caught.value.code == "SCRIPT_ERROR" and "boom" in caught.value.details["traceback"]
    assert caught.value.details["stdout"].strip() == "before" and "<script>" in caught.value.details["traceback"]
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(path, "def broken(:")
    assert caught.value.code == "SCRIPT_ERROR"
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(path, "archive.set_raw('000.prm', b'XMPR' + bytes(60))")
    assert caught.value.code == "VALIDATION_FAILED" and caught.value.details["validation"]["errors"]
    assert ctl.project.find(path).data == data, "nothing changed"
    with pytest.raises(ControllerError) as caught:
        ctl.asset_undo(path)
    assert caught.value.code == "NOTHING_TO_UNDO"

    ctl.project.find(path).lock = "locked"
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(path, MOVE)
    assert caught.value.code == "LOCKED_ASSET"
    assert not ctl.archive_edit(path, MOVE, commit=False)["committed"], "a dry run reads a locked asset"
    ctl.project.find(path).lock = None

    ctl.preferences_set("allow_scripts", False)
    assert ctl.preferences_get()["allow_scripts"] is False
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(path, MOVE)
    assert caught.value.code == "SCRIPTS_DISABLED"
    painted = ctl.texture_set(path, "0", ctl.texture_get(path, "0")[0], pixel_format="RGBA8")
    assert painted["changed"] and painted["result"]["pixel_format"] == "RGBA8", "texture_set is not a script"
    ctl.asset_undo(path)
    ctl.preferences_set("allow_scripts", True)
    with pytest.raises(ControllerError) as caught:
        ctl.archive_read_file(path, "nothing.bin")
    assert caught.value.code == "FILE_NOT_FOUND"


def test_archive_edit_saved_and_opened(controller, tmp_path):
    ctl, path = controller
    top = _top(ctl, path)
    ctl.archive_edit(path, MOVE)
    srp = str(tmp_path / "edited.srp")
    ctl.save_project(srp)
    ctl.open_project(srp)
    assert _top(ctl, path) == pytest.approx(top + 2.0, abs=1e-3)
    with pytest.raises(ControllerError) as caught:
        ctl.asset_undo(path)
    assert caught.value.code == "NOTHING_TO_UNDO", "the undo of an edit does not outlive the project"


def test_export_options(controller):
    ctl, path = controller
    prefs = ctl.preferences_get()
    assert prefs["compression"] == "BEST" and prefs["best_pixel_format"] is True
    result = ctl.archive_edit(path, MOVE, compression="NONE")
    assert result["compression"] == "NONE" and result["changed"][0]["compression"] == "NONE"
    ctl.preferences_set("compression", "LZ10")
    assert ctl.archive_edit(path, MOVE)["changed"][0]["compression"] == "LZ10"
    with pytest.raises(ControllerError) as caught:
        ctl.preferences_set("compression", "ZIP")
    assert caught.value.code == "INVALID_ARGUMENT"
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(path, MOVE, compression="ZIP")
    assert caught.value.code == "INVALID_ARGUMENT"

    png, info = ctl.texture_get(path, "0")
    kept = ctl.texture_set(path, "0", png, best_pixel_format=False)
    assert kept["changed"][0]["pixel_format"] == info["pixel_format"]
    ctl.preferences_set("best_pixel_format", False)
    script = "texture = archive.texture(0)\narchive.save_texture(texture)"
    off = ctl.archive_edit(path, script, commit=False)
    assert off["best_pixel_format"] is False
    assert all(entry["pixel_format"] == info["pixel_format"] for entry in off["changed"])
    best = ctl.archive_edit(path, script, commit=False, best_pixel_format=True)
    assert best["best_pixel_format"] is True
    assert all(entry["compression"] == "LZ10" for entry in best["changed"])


def test_replace_drops_the_edits(controller, fixtures):
    ctl, path = controller
    ctl.archive_edit(path, MOVE)
    ctl.replace_asset(path, source_path=fixtures.path("model"))
    with pytest.raises(ControllerError) as caught:
        ctl.asset_undo(path)
    assert caught.value.code == "NOTHING_TO_UNDO", "another file took the place of the edited archive"


def test_archive_in_a_package(fixtures, engine, tmp_path):
    ctl = StudioController(fixtures.engine, Preferences(str(tmp_path / "studio_render.ini")))
    package = ctl.import_files([fixtures.path("package_alt")])["added"][0]
    child = next(asset["path"] for asset in ctl.asset_list() if asset["parent"] == package and asset["kind"] == "model")
    result = ctl.archive_edit(child, MOVE)
    assert result["committed"] and result["asset"] == child
    # The package is packed again from its archives when it is saved
    packed = edit.ArchiveEdit(ctl.project.find(package).packed(), package)
    inner = edit.ArchiveEdit(packed.raw(child.split("/", 1)[1]), child)
    edited = edit.ArchiveEdit(ctl.project.find(child).data, child)
    assert inner.files == edited.files and inner.changes() == []
    assert ctl.asset_undo(child)["original"]


def test_read_operations(controller):
    ctl, path = controller
    listing = ctl.archive_list_files(path)
    assert listing["count"] == len(listing["files"]) and any(item["format"] == "mesh" for item in listing["files"])
    assert ctl.archive_read_file(path, "000.prm")["decoded"]["vertices"]
    json_mesh = ctl.archive_read_file(path, "000.prm", "json", max_items=5)["decoded"]
    assert len(json_mesh["positions"]) == 5 and "truncated" in json_mesh
    assert ctl.archive_read_file(path, "RES.bin", "json")["decoded"]["tables"]
    assert ctl.archive_read_file(path, "000.mbn")["decoded"]["name"]
    assert ctl.archive_read_file(path, "000.xi", "base64")["data_base64"]
    assert ctl.archive_read_file(path, "000.xi", "png")["png"][:4] == b"\x89PNG"
    with pytest.raises(ControllerError):
        ctl.archive_read_file(path, "000.prm", "png")
    assert ctl.archive_summary(path)["meshes"]
    assert ctl.mesh_summary(path)["meshes"] and ctl.mesh_summary(path, "0")["used_bones"]


# The console and the MCP server

def test_console_archive_edit(controller, tmp_path):
    from console import cli
    ctl, path = controller
    top = _top(ctl, path)
    srp = str(tmp_path / "console.srp")
    ctl.save_project(srp)
    script = tmp_path / "move.py"
    script.write_text(MOVE, encoding="utf-8")
    stdout, stderr = io.StringIO(), io.StringIO()
    console = cli.Console(stdout=stdout, stderr=stderr, output="json")
    try:
        code = console.execute(["--project", srp, "archive", "edit", path, "--script-file", str(script)])
    finally:
        console.close()
    assert code == 0, stderr.getvalue()
    result = json.loads(stdout.getvalue())
    assert result["committed"] and result["changed"][0]["file"] == "000.prm"
    ctl.open_project(srp, discard_changes=True)
    assert _top(ctl, path) == pytest.approx(top + 2.0, abs=1e-3), "--project saved the edit"


def test_mcp_archive_edit(controller):
    import base64
    from mcp import Client
    from studio_mcp.dispatch import OwnerThread
    from studio_mcp.server import build_server
    ctl, path = controller
    owner = OwnerThread()
    server = build_server(ctl, owner.submit, ops.REGISTRY)

    async def session():
        async with Client(server) as client:
            result = await client.call_tool("archive_edit", {"asset_path": path, "script": MOVE, "render": True,
                                                             "width": 80, "height": 48})
            assert not result.is_error, result.content
            image = next(content for content in result.content if content.type == "image")
            assert base64.b64decode(image.data)[:4] == b"\x89PNG"
            assert result.structured_content["committed"]
            undone = await client.call_tool("asset_undo", {"path": path})
            assert not undone.is_error and undone.structured_content["original"]
            failed = await client.call_tool("archive_edit", {"asset_path": path, "script": "1/0"})
            assert failed.is_error and json.loads(failed.content[0].text)["code"] == "SCRIPT_ERROR"
    try:
        asyncio.run(session())
    finally:
        owner.stop()
