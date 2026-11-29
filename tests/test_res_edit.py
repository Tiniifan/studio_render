"""RES.bin made writable (edit/res.py) and the structural edits of the editing library: the round trip of every
RES.bin of the fixtures (V1) and of RES files made by studio_eleven's writers (V1 and V2), the Res model (entries,
samplers, texture units), meshes, textures and materials added, renamed and removed with RES.bin and the numbering in
step (validated, packed, read again by studio_eleven's readers and drawn offscreen), the consistency checks of
validate, the refusals, undo, and the operations through MCP."""
import asyncio
import io
import json

import numpy as np
import pytest
from PIL import Image

import edit
from core import eleven
from core import model
import ops
from core.controller import ControllerError, StudioController
from edit.res import Res
from core.preferences import Preferences

ARCHIVES = ("model", "effect", "effect_large", "animation", "package", "package_alt", "package_v2")


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model.shutdown_pool()


def _res_files(fixtures, key):
    """[(name, bytes of RES.bin)] of an archive fixture and of every archive inside it."""
    found = []

    def walk(name, data):
        files = eleven.xpck().open_file(data)
        if "RES.bin" in files:
            found.append((name, files["RES.bin"]))
        for inner, content in files.items():
            if edit.file_format(inner) == "archive":
                walk(f"{name}/{inner}", content)
    walk(key, fixtures.read(key))
    return found


def _decompressed(data):
    return eleven.module("compression.compressor").decompress(data)


def assert_same_res(before, after):
    """Two RES.bin hold the same tables: studio_eleven's readers give the same names, hashes, samplers, texture
    units and render library, and every entry and the string table have the same bytes."""
    reader = eleven.res()
    assert reader.open_res(after) == reader.open_res(before)
    assert reader.open_render_library(after) == reader.open_render_library(before)
    first, second = Res(before), Res(after)
    assert first.version == second.version and first.magic == second.magic
    assert first.kinds() == [kind for kind in second.kinds() if second.entries(kind) or kind in first.kinds()]
    for kind in first.kinds():
        assert [entry.data for entry in first.entries(kind)] == [entry.data for entry in second.entries(kind)], kind
    assert first.library_entries == second.library_entries
    assert first.strings.rstrip(b"\x00") == second.strings.rstrip(b"\x00")


# The round trip

@pytest.mark.parametrize("key", ARCHIVES)
def test_res_round_trip(fixtures, key):
    """Every RES.bin of the fixtures decoded and written again by write_xres / write_res holds the same tables."""
    for name, data in _res_files(fixtures, key):
        res = Res(data)
        assert not res.unsupported, name
        written = res.encode("NONE")
        assert_same_res(data, written)
        # Only the header slots of empty tables (count 0), the order of the blocks and the padding may differ; a V2
        # file also loses its two empty end-of-list tables (type 9999, 8 bytes each), which write_res does not write
        difference = len(_decompressed(data)) - len(_decompressed(written))
        assert -4 < difference - (16 if res.version == 2 else 0) < 4, name
        assert Res(written).encode("NONE") == written, "writing it again gives the same bytes"


def _made_res(version):
    """A RES.bin made by the addon's make_library and write_xres (V1) / write_res (V2): two materials, two textures,
    a mesh, bones and a property, compressed."""
    res = eleven.res()

    class Named:
        def __init__(self, name, material_name):
            self.name, self.material_name = name, material_name
    meshes = [Named("body", "mat_a"), Named("hair", "mat_b")]
    textures = {"tex_a": {"sampler": dict(res.DEFAULT_SAMPLER), "linked_material": [("mat_a", 0, 1)]},
                "tex_b": {"linked_material": [("mat_b", 0, 1), ("mat_a", 1, 1)]}}
    items, strings = res.make_library(meshes=meshes, textures=textures, properties=[("bb_size_x", 1.0)],
                                      texprojs=[("mat_a_texproj0", "mat_a", 0)])
    output = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(output):
        if version == 1:
            return res.write_xres(b"XRES", items, strings)
        return res.write_res(b"CHRC00\x00\x00", items, strings)


@pytest.mark.parametrize("version", (1, 2))
def test_res_model(version):
    """The Res model on a RES.bin of each version (no game data): read, written back, entries, samplers, units."""
    data = _made_res(version)
    res = Res(data)
    assert res.version == version and not res.unsupported and not res.changed
    assert_same_res(data, res.encode())
    assert res.names("MATERIAL_2") == ["mat_a", "mat_b"] and res.names("MESH_NAME") == ["body", "hair"]
    assert [unit["texture"] for unit in res.texture_units("mat_a")] == ["tex_a", "tex_b", None, None]
    assert res.tables["TEXTURE_DATA"][edit.name_hash("tex_b")]["name"] == "tex_b"
    assert res.index("MESH_NAME", 1) == 1 and res.index("MESH_NAME", edit.name_hash("hair")) == 1
    assert res.entry("MESH_NAME", "hair").hash == edit.name_hash("hair")

    res.add_entry("MESH_NAME", "cape")
    res.rename_entry("MESH_NAME", "body", "torso")
    res.add_entry("TEXTURE_DATA", "tex_c", sampler={"wrap_s": "MIRROR", "mag_filter": "NEAREST"})
    res.duplicate_entry("MATERIAL_DATA", "mat_a", "mat_c")
    res.set_texture_unit("mat_c", 0, "tex_c", "TEXTURE_2D")
    res.set_sampler("tex_a", wrap_t="CLIP", mip_filter=1)
    res.replace_texture("tex_b", None)
    res.add_entry("BONE", "root")
    assert res.changed
    again = Res(res.encode("LZ10"))
    tables = eleven.res().open_res(res.encode())
    assert again.names("MESH_NAME") == ["torso", "hair", "cape"]
    assert again.sampler("tex_c")["wrap_s"] == 3 and again.sampler("tex_c")["mag_filter"] == 0
    assert again.sampler("tex_a")["wrap_t"] == 1 and again.sampler("tex_a")["mip_filter"] == 1
    assert [unit["texture"] for unit in again.texture_units("mat_c")] == ["tex_c", None, None, None]
    assert [unit["texture"] for unit in again.texture_units("mat_a")] == ["tex_a", None, None, None]
    assert [unit["texture"] for unit in again.texture_units("mat_b")] == [None] * 4
    assert again.names("BONE") == ["root"]
    data_c = tables[eleven.res().RESType.MATERIAL_DATA][edit.name_hash("mat_c")]
    assert data_c["name"] == "mat_c" and data_c["textures"] == [edit.name_hash("tex_c")]
    assert again.entry("MATERIAL_DATA", "mat_c").data[8:12] == edit.name_hash("mat_c").to_bytes(4, "little")
    assert again.remove_entry("MESH_NAME", "hair") == [1] and again.names("MESH_NAME") == ["torso", "cape"]

    for call, error in ((lambda: res.add_entry("NOPE", "x"), "unknown RES table"),
                        (lambda: res.add_entry("MESH_NAME", ""), "non-empty"),
                        (lambda: res.set_texture_unit("mat_a", 4, "tex_a"), "texture units"),
                        (lambda: res.set_texture_unit("mat_a", 0, "tex_a", "FLAT"), "texture mode"),
                        (lambda: res.set_sampler("tex_a", wrap_s="LOOP"), "wrap_s"),
                        (lambda: res.entry("MESH_NAME", "nothing"), "no MESH_NAME entry")):
        with pytest.raises(edit.EditError, match=error):
            call()


def test_unwritable_res_is_refused():
    """A table studio_eleven's writer does not write keeps RES.bin read only, with a message saying why."""
    raw = bytearray(_decompressed(_made_res(1)))
    raw[9 * 4:9 * 4 + 4] = (100).to_bytes(2, "little") + (1).to_bytes(2, "little")
    res = Res(eleven.module("compression.compressor").compress(bytes(raw)))
    assert res.unsupported and res.tables["MESH_NAME"]
    with pytest.raises(edit.EditError, match="cannot be written again"):
        res.add_entry("MESH_NAME", "x")
    with pytest.raises(edit.EditError, match="cannot be written again"):
        res.encode()


# Structural edits on an archive

def _archive(fixtures, key="model"):
    return edit.open_archive(fixtures.path(key), fixtures.engine, best_pixel_format=False)


def _repacked(archive):
    """The archive packed, read again: (ArchiveEdit, studio_eleven's tables of RES.bin, model.read's model)."""
    report = edit.validate(archive)
    assert report["errors"] == [], report
    data = archive.pack()
    files = eleven.xpck().open_file(data)
    tables = {kind.name: entries for kind, entries in eleven.res().open_res(files["RES.bin"]).items()}
    return edit.ArchiveEdit(data, archive.name, archive.engine), tables, model.read(data, archive.name)


def _red(size=16):
    picture = np.zeros((size, size, 4), np.uint8)
    picture[..., 0] = 255
    picture[..., 3] = 255
    return picture


def test_meshes(fixtures):
    archive = _archive(fixtures, "effect")
    first, second = archive.mesh(0), archive.mesh(1)
    copy = archive.duplicate_mesh(0, "copy_line", material=second.material)
    assert copy.file == "002.prm" and copy.material == second.material and copy.vertex_count == first.vertex_count
    assert archive.res.names("MESH_NAME")[-1] == "copy_line"
    renamed = archive.rename_mesh(second.name, "line_two")
    assert renamed.file == second.file
    again, tables, read = _repacked(archive)
    assert [mesh.name for mesh in read.meshes] == [first.name, "line_two", "copy_line"]
    assert list(tables["MESH_NAME"].values()) == [first.name, "line_two", "copy_line"]
    assert again.mesh("copy_line").parent_node == first.parent_node

    removed = again.remove_mesh(0)
    assert removed == {"file": "000.prm", "name": first.name}
    assert again.names("*.prm") == ["000.prm", "001.prm"], "the .prm after it are numbered again"
    _, tables, read = _repacked(again)
    assert [mesh.name for mesh in read.meshes] == ["line_two", "copy_line"]
    assert first.name not in tables["MESH_NAME"].values()

    # From the bytes of a .prm written by the prm adapter
    built = archive.mesh("line_two")
    built.positions = built.positions * 0.5
    data = edit.mesh.encode_mesh(built)
    added = archive.add_mesh(data, name="half_line")
    assert added.name == "half_line" and np.allclose(added.bounds()[1], built.bounds()[1], atol=1e-3)
    assert edit.validate(archive)["errors"] == []


def test_textures_and_materials(fixtures, tmp_path):
    archive = _archive(fixtures)
    mesh = archive.mesh(0)
    material = archive.duplicate_material(mesh.material, "red_mat")
    assert material.atr_file == "001.atr" and material.mtr_file == "001.mtr"
    assert [unit["name"] for unit in material.textures] == [unit["name"] for unit in archive.material(0).textures]
    assert archive.names("*.txp") == ["000.txp", "001.txp"] and archive.texproj(1).material == "red_mat"
    path = tmp_path / "red.png"
    Image.fromarray(_red()).save(path)
    texture = archive.add_texture("red", str(path), material="red_mat", slot=0, sampler={"wrap_s": "CLIP"})
    assert texture.file == "001.xi" and texture.name == "red" and texture.sampler["wrap_s"] == 1
    assert archive.res.texture_units("red_mat")[0] == {"slot": 0, "texture": "red", "mode": "TEXTURE_2D"}
    archive.assign_material(0, "red_mat")
    archive.set_sampler("red", wrap_t="MIRROR")
    archive.rename_texture("red", "crimson")
    again, tables, read = _repacked(archive)
    assert read.materials["red_mat"].textures[0][0].name == "crimson"
    assert read.materials["red_mat"].textures[0][0].sampler["wrap_t"] == 3
    assert read.meshes[0].material_name == "red_mat"
    assert list(tables["MATERIAL_2"].values()) == [mesh.material, "red_mat"]
    assert again.texture("crimson").rgba[0, 0].tolist() == [255, 0, 0, 255]

    assert again.bind_texture("red_mat", "b000002_10")[1]["texture"] == "b000002_10", "the first empty unit"
    units = again.unbind_texture("red_mat", 0)
    assert [unit["texture"] for unit in units] == ["b000002_10", None, None, None], "the next unit moved down"
    again.rename_material("red_mat", "scarlet")
    assert again.mesh(0).material == "scarlet" and again.texproj(1).material == "scarlet"
    again.assign_material(0, mesh.material)
    removed = again.remove_material("scarlet")
    assert sorted(removed["files"]) == ["001.atr", "001.mtr", "001.txp"]
    removed = again.remove_texture("crimson")
    assert removed["file"] == "001.xi"
    final, tables, _ = _repacked(again)
    assert final.names("*.xi") == ["000.xi"] and list(tables["MATERIAL_2"].values()) == [mesh.material]
    assert eleven.res().open_res(final.raw("RES.bin")) == eleven.res().open_res(_archive(fixtures).raw("RES.bin"))


def test_refusals_and_validation(fixtures):
    archive = _archive(fixtures)
    name = archive.mesh(0).name
    for call, error in ((lambda: archive.duplicate_mesh(0, name), "already has a mesh"),
                        (lambda: archive.duplicate_mesh(0, "x", material="nothing"), "no material"),
                        (lambda: archive.add_texture("b000002_10", _red()), "already has a texture"),
                        (lambda: archive.add_texture("t", b"not a picture"), "cannot be read"),
                        (lambda: archive.add_texture("t", _red(4)), "8 to 1024"),
                        (lambda: archive.remove_material(archive.mesh(0).material), "is the material of"),
                        (lambda: archive.add_mesh("mesh"), "takes a Mesh"),
                        (lambda: archive.bind_texture("nothing", 0), "no material")):
        with pytest.raises(edit.EditError, match=error):
            call()
    assert archive.changes() == [], "a refused change changes nothing"
    camera = _archive(fixtures, "camera")
    with pytest.raises(edit.EditError, match="no RES.bin"):
        camera.add_mesh(archive.mesh(0), "x")

    # A file RES.bin does not number blocks the edit; then the structure cannot change until it is fixed
    archive.add("001.xi", archive.raw("000.xi"))
    report = edit.validate(archive)
    assert any("not used" in text for text in report["errors"]), report
    with pytest.raises(edit.EditError, match="must match"):
        archive.add_texture("t", _red())
    archive.remove("001.xi")
    # A mesh RES.bin does not list, a material it does not have, a duplicate name, a unit without its texture
    copy = archive.mesh(0)
    copy.name, copy.material = "loose", "unknown_material"
    archive._decoded.clear()
    archive.add("001.prm", edit.mesh.encode_mesh(copy))
    archive.res.add_entry("TEXPROJ", archive.res.names("TEXPROJ")[0])
    archive.res.set_texture_unit(archive.mesh(0).material, 1, 0)
    archive.res.remove_entry("TEXTURE_DATA", 0)
    errors = " | ".join(edit.validate(archive)["errors"])
    for text in ("is not in RES.bin MESH_NAME", "unknown_material", "TEXPROJ lists", "not in TEXTURE_DATA",
                 "numbers 0"):
        assert text in errors, errors
    # What the archive already had before the edit is a warning
    whs = edit.ArchiveEdit(edit.open_archive(fixtures.path("package")).raw("whs0096_ef1.xc"), "whs0096_ef1.xc")
    assert edit.validate(whs)["errors"] == [] and any("TEXPROJ lists" in text for text in edit.validate(whs)["warnings"])
    whs.rename_mesh(0, "renamed_mesh")
    report = edit.validate(whs, read_model=False)
    assert report["errors"] == [] and any("(unchanged)" in text for text in report["warnings"])


# Drawn offscreen, undone, through the operations

@pytest.fixture
def controller(tmp_path, fixtures, engine):
    ctl = StudioController(fixtures.engine, Preferences(str(tmp_path / "studio_render.ini")))
    report = ctl.import_files([fixtures.path("model"), fixtures.path("effect")])
    assert len(report["added"]) == 2
    return ctl, report["added"]


CAMERAS = {}


def _draw(ctl, path, frame=0):
    """The asset alone on magenta, always with the camera of its first image (its own framing then)."""
    if path not in CAMERAS:
        _, info = ctl.asset_preview_render(path, frame=frame, width=160, height=96)
        CAMERAS[path] = {key: info["camera"][key] for key in ("yaw", "pitch", "distance", "target")}
    png, _ = ctl.asset_preview_render(path, frame=frame, width=160, height=96, background="#ff00ff",
                                      **CAMERAS[path])
    return np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)


def _covered(pixels):
    """The pixels a mesh covers (not the magenta background)."""
    return int((np.abs(pixels - np.array([255, 0, 255])).sum(axis=2) > 30).sum())


def test_structural_edits_draw(controller):
    """The round trip draws the same, a duplicated mesh is drawn, a renamed one keeps drawing, a removed one
    disappears, a new texture shows on its material; every edit is undone by asset_undo."""
    ctl, (model_path, effect_path) = controller
    CAMERAS.clear()
    before = _draw(ctl, model_path)
    assert _covered(before) > 50

    def rewrite(archive):
        archive.res.rename_entry("MESH_NAME", 0, archive.res.names("MESH_NAME")[0])
        archive.res.changed = True
    result = ctl.archive_transaction(model_path, rewrite)
    assert [change["file"] for change in result["changed"]] == ["RES.bin"]
    assert np.array_equal(_draw(ctl, model_path), before), "the RES.bin written again draws the same"

    mesh = ctl.mesh_summary(model_path, "0")["name"]
    duplicated = ctl.archive_transaction(model_path, lambda archive: _moved_copy(archive))
    assert duplicated["committed"] and _covered(_draw(ctl, model_path)) > _covered(before) * 1.3
    ctl.asset_undo(model_path)
    assert np.array_equal(_draw(ctl, model_path), before)

    renamed = ctl.mesh_rename(model_path, mesh, "renamed_mesh")
    assert renamed["result"]["name"] == "renamed_mesh"
    assert np.array_equal(_draw(ctl, model_path), before), "a renamed mesh keeps drawing"

    textured = ctl.archive_transaction(model_path, lambda archive: _red_material(archive))
    assert textured["committed"]
    red = _draw(ctl, model_path)
    mask = np.abs(before - np.array([255, 0, 255])).sum(axis=2) > 30
    assert red[mask][:, 0].mean() > before[mask][:, 0].mean() + 20, "the new texture shows"
    assert red[mask][:, 1].mean() < before[mask][:, 1].mean()
    assert ctl.asset_undo(model_path)["undo_depth"] == 2
    ctl.asset_undo(model_path)
    assert ctl.asset_undo(model_path)["original"]
    assert np.array_equal(_draw(ctl, model_path), before)

    effect_before = _draw(ctl, effect_path, frame=30)
    ctl.mesh_remove(effect_path, "1")
    effect_after = _draw(ctl, effect_path, frame=30)
    assert _covered(effect_after) < _covered(effect_before), "a removed mesh disappears"
    ctl.asset_undo(effect_path)
    assert np.array_equal(_draw(ctl, effect_path, frame=30), effect_before)


def _moved_copy(archive):
    copy = archive.duplicate_mesh(0, "moved_copy")
    width = copy.bounds()[1][0] - copy.bounds()[0][0]
    copy.positions[:, 0] += width * 1.1
    archive.save_mesh(copy)


def _red_material(archive):
    mesh = archive.mesh(0)
    archive.duplicate_material(mesh.material, "red_mat")
    archive.add_texture("red", _red(32), material="red_mat", slot=0)
    archive.assign_material(0, "red_mat")


def test_structural_operations(controller, tmp_path):
    ctl, (model_path, effect_path) = controller
    call = _call(ctl)
    added = call("mesh.duplicate", asset_path=model_path, mesh="0", name="copy_mesh")
    assert added["committed"] and added["result"]["file"] == "001.prm" and added["undo_depth"] == 1
    material = call("material.duplicate", asset_path=model_path, material="0", name="red_mat")
    assert material["result"]["name"] == "red_mat"
    picture = tmp_path / "red.png"
    Image.fromarray(_red()).save(picture)
    texture = call("texture.add", asset_path=model_path, name="red", png_path=str(picture), material="red_mat",
                   slot=0, wrap_s="MIRROR", mipmap=True)
    assert texture["result"]["sampler"]["wrap_s"] == 3 and texture["result"]["units"][0]["texture"] == "red"
    assert any(change["file"] == "RES.bin" for change in texture["changed"])
    assigned = call("material.assign", asset_path=model_path, mesh="copy_mesh", material="red_mat", render=True)
    assert assigned.info["result"]["material"] == "red_mat"
    renamed = call("mesh.rename", asset_path=model_path, mesh="copy_mesh", name="red_mesh")
    assert renamed["result"]["name"] == "red_mesh"
    removed = call("mesh.remove", asset_path=model_path, mesh="red_mesh")
    assert removed["result"]["name"] == "red_mesh" and removed["undo_depth"] == 6
    summary = ctl.archive_summary(model_path)
    assert [mesh["name"] for mesh in summary["meshes"]] == [ctl.mesh_summary(model_path, "0")["name"]]
    assert "red_mat" in [item["name"] for item in summary["materials"]]
    dry = call("mesh.duplicate", asset_path=model_path, mesh="0", name="dry", commit=False)
    assert not dry["committed"] and dry["validation"]["errors"] == []

    for name, arguments in (("mesh.duplicate", {"mesh": "0", "name": "red_mat_x", "material": "none"}),
                            ("mesh.rename", {"mesh": "9", "name": "x"}),
                            ("mesh.remove", {"mesh": "nothing"}),
                            ("material.duplicate", {"material": "nothing", "name": "x"}),
                            ("material.assign", {"mesh": "0", "material": "nothing"})):
        _refused(ctl, name, "EDIT_FAILED", asset_path=model_path, **arguments)
    _refused(ctl, "texture.add", "INVALID_ARGUMENT", asset_path=model_path, name="x")
    _refused(ctl, "texture.add", "FILE_NOT_FOUND", asset_path=model_path, name="x", png_path=str(tmp_path / "no.png"))
    _refused(ctl, "texture.add", "EDIT_FAILED", asset_path=model_path, name="red", png_path=str(picture))
    for _ in range(6):
        ctl.asset_undo(model_path)
    assert ctl.archive_summary(model_path)["materials"][-1]["name"] != "red_mat"


def _call(ctl):
    def call(operation, **arguments):
        return asyncio.run(ops.invoke(ops.REGISTRY, operation, arguments, ctl, ops.direct_submit))
    return call


def _refused(ctl, operation, code, **arguments):
    with pytest.raises(ControllerError) as caught:
        _call(ctl)(operation, **arguments)
    assert caught.value.code == code, caught.value.message


def test_structural_edits_over_mcp(controller):
    from mcp import Client
    from studio_mcp.dispatch import OwnerThread
    from studio_mcp.server import build_server
    ctl, (model_path, _) = controller
    owner = OwnerThread()
    server = build_server(ctl, owner.submit, ops.REGISTRY)

    async def session():
        async with Client(server) as client:
            result = await client.call_tool("mesh_duplicate", {"asset_path": model_path, "mesh": "0",
                                                               "name": "mcp_copy"})
            assert not result.is_error, result.content
            assert result.structured_content["result"]["name"] == "mcp_copy"
            renamed = await client.call_tool("mesh_rename", {"asset_path": model_path, "mesh": "mcp_copy",
                                                            "name": "mcp_renamed"})
            assert not renamed.is_error and renamed.structured_content["undo_depth"] == 2
            failed = await client.call_tool("mesh_remove", {"asset_path": model_path, "mesh": "nothing"})
            assert failed.is_error and json.loads(failed.content[0].text)["code"] == "EDIT_FAILED"
            script = "archive.duplicate_mesh(0, 'scripted')\nprint(archive.res.names('MESH_NAME'))"
            scripted = await client.call_tool("archive_edit", {"asset_path": model_path, "script": script})
            assert not scripted.is_error and "scripted" in scripted.structured_content["stdout"]
            undone = await client.call_tool("asset_undo", {"path": model_path})
            assert not undone.is_error and undone.structured_content["undo_depth"] == 2
    try:
        asyncio.run(session())
    finally:
        owner.stop()


def test_archive_edit_refuses_an_inconsistent_archive(controller):
    ctl, (model_path, _) = controller
    script = "archive.add('001.xi', archive.raw('000.xi'))"
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(model_path, script)
    assert caught.value.code == "VALIDATION_FAILED" and "not used" in caught.value.message
    with pytest.raises(ControllerError) as caught:
        ctl.archive_edit(model_path, "archive.res.add_entry('MESH_NAME', 'ghost')")
    assert caught.value.code == "VALIDATION_FAILED" and "ghost" in caught.value.message
