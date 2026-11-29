"""StudioRender introspection (core/render_info.py, the controller's render_* methods): the engine data, the resources of
an archive's render library and what the renderer decides for a mesh. The sources material_inspect returns are
compiled again here in a moderngl context of its own. The render library paths run on a fixture archive with a
combiner, a LUT and a vertex shader binary added by studio_eleven's own writers."""
import zlib

import moderngl
import pytest

import edit
from core import eleven
from core import model as model_module
from core import render_info
from core import renderer
from conftest import require_engine
from core.controller import ControllerError, StudioController
from core.preferences import Preferences


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model_module.shutdown_pool()


@pytest.fixture(scope="module")
def gl():
    ctx = moderngl.create_standalone_context()
    yield ctx
    ctx.release()


def compiles(ctx, vertex, fragment):
    program = ctx.program(vertex_shader="#version 330 core\n" + vertex, fragment_shader="#version 330 core\n" + fragment)
    program.release()
    return True


def _code(code, function, *args, **kwargs):
    with pytest.raises(ControllerError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


@pytest.fixture
def controller(tmp_path, engine):
    return StudioController(engine, Preferences(str(tmp_path / "studio_render.ini")))


@pytest.fixture
def engine(fixtures):
    return require_engine(fixtures.engine)


# The synthetic render library: what no fixture archive holds

def _stage():
    cmb = eleven.cmb()
    return cmb.CombinerStage(source_rgb=(3, 1, 0), source_alpha=(3, 1, 0), combine_rgb=1, combine_alpha=1,
                             constant_color=(255, 255, 255, 255))


def _shader():
    """Two instructions (end, nop), a constant, a position output and a uniform: a vertex program StudioRender writes."""
    return {"version": 0x0A02, "code": [0x88000000, 0x84000000], "operand_descriptors": [0x36F],
            "file_names": ["test.vsh"],
            "programs": [{"version": 0x0A02, "type": 0, "main": 0, "endmain": 1, "input_mask": 1, "output_mask": 1,
                          "constants": [{"type": 2, "register": 16, "values": [1, 0.5, 0, 0]}],
                          "labels": [{"id": 0, "offset": 0, "name": "main"}],
                          "outputs": [{"type": "POSITION", "register": 0, "mask": "xyzw"}],
                          "uniforms": [{"name": "unf_vtx_cmr_prj", "start": 16, "end": 19}]}]}


def _library_files(file_version):
    lut = eleven.module("formats.material.lut")
    shdc = eleven.module("formats.material.shdc")
    return {
        "000.cmb": eleven.cmb().write_cmb([_stage()], file_version),
        "000.lut": lut.write_lut(lut.Lut([index / 256 for index in range(256)], [1 / 256] * 256, 0)),
        "SHD000.shdc": eleven.module("compression.compressor").compress(shdc.write_shdc(_shader())),
    }


@pytest.fixture
def library_archive(fixtures, controller):
    """The fixture model with a combiner, a LUT and a vertex shader binary added, imported in the controller."""
    data = fixtures.read("model")
    archive = edit.ArchiveEdit(data, "library.xc", engine=fixtures.engine)
    for file, content in _library_files(archive.file_version).items():
        archive.add(file, content)
    controller.import_bytes("library.xc", archive.pack())
    return "library.xc"


# Engine data

def test_engine_resources(controller, engine):
    resources = controller.render_engine_resources()
    assert resources["engine"] == engine and resources["combiners"] and resources["render_defaults"]
    assert resources["default_render_default"] in [each["name"] for each in resources["render_defaults"]]
    assert all(name[:3] in ("VTX", "FRG", "GEO") for name in resources["gls"])
    assert resources["vertex_programs"] and resources["luts"] and resources["atr"]
    _code("ENGINE_UNKNOWN", controller.render_engine_resources, "NOPE")

    render_default = resources["render_defaults"][0]
    by_name = controller.render_default_get(name=render_default["name"])
    by_hash = controller.render_default_get(hash=render_default["hash"])
    assert by_name["name"] == by_hash["name"] == render_default["name"]
    assert "program" in by_name or not by_name["combiner_found"]
    _code("RESOURCE_NOT_FOUND", controller.render_default_get, name="#NOPE")
    _code("INVALID_ARGUMENT", controller.render_default_get)
    _code("INVALID_ARGUMENT", controller.render_default_get, hash="zz")


def test_engine_combiners_compile(controller, engine, gl):
    """Every combiner of the engine builds a program whose GLSL compiles inside StudioRender's fragment shader."""
    shaders = eleven.shaders()
    for name in controller.render_engine_resources()["combiners"]:
        combiner = controller.render_combiner_get(name=name)
        assert combiner["stage_count"] == len(combiner["stages"]) and "return prv;" in combiner["glsl"]
        stages = eleven.resources().load_combiner(engine, name)
        program = eleven.combiner().build_program(stages)
        options = shaders.ShaderOptions(texture_units=program.texture_units, gamma_correct=True, display_output=True)
        assert compiles(gl, shaders.vertex_source(options), shaders.fragment_source(program, options)), name
    _code("RESOURCE_NOT_FOUND", controller.render_combiner_get, name="#NOPE")
    _code("INVALID_ARGUMENT", controller.render_combiner_get)


def test_engine_states_luts_gls_and_vertex_programs(controller):
    resources = controller.render_engine_resources()
    for name in resources["atr"]:
        state = controller.render_atr_get(name=name)
        assert set(state["resolved"]) == set(render_info.STATE_FIELDS)
        assert isinstance(state["resolved"]["depth_func"], str), "GL enums by name"
    lut = controller.render_lut_get(name=resources["luts"][0])
    assert len(lut["values"]) == len(lut["deltas"]) == 256 and lut["samples_signed"]
    assert "values" not in controller.render_lut_get(name=resources["luts"][0], values=False)
    source = controller.render_gls_get(resources["gls"][0])
    assert source["source"].strip()
    _code("RESOURCE_NOT_FOUND", controller.render_gls_get, "VTX999")
    program = resources["vertex_programs"][0]
    vertex = controller.render_vertex_program_get(name=program["name"])
    assert vertex["entry"]["skinned"] == program["skinned"]
    assert vertex["gls_vertex_source"] is None or vertex["gls_vertex_source"].strip()
    _code("RESOURCE_NOT_FOUND", controller.render_vertex_program_get, name="#NOPE")


def test_composite_engine(tmp_path):
    require_engine("IE4")
    require_engine("IE5")
    ctl = StudioController("IE4+IE5", Preferences(str(tmp_path / "studio_render.ini")))
    resources = ctl.render_engine_resources()
    assert resources["composite"] and [part["engine"] for part in resources["parts"]] == ["IE4", "IE5"]
    # A resource of the second engine only is found through the composite engine
    ie4 = set(resources["parts"][0]["combiners"])
    only_ie5 = [name for name in resources["parts"][1]["combiners"] if name not in ie4]
    if only_ie5:
        assert ctl.render_combiner_get(name=only_ie5[0])["engine"] == "IE5"


# One mesh

def test_material_inspect_on_fixture_meshes(fixtures, controller, gl):
    """material_inspect on every mesh of the fixture models: its sources compile, the decisions match the renderer's."""
    paths = controller.import_files([fixtures.path("model"), fixtures.path("effect")])["added"]
    for path in paths:
        asset = controller.find(path)
        meshes = [(part, mesh) for part in asset.model.walk() for mesh in part.meshes]
        assert meshes
        for index, (part, mesh) in enumerate(meshes):
            data = controller.render_material_inspect(path, str(index))
            assert data["mesh"] == mesh.name and data["archive"] == part.name
            binding = renderer.MaterialBinding(data["drawing_engine"], part, mesh)
            assert data["drawn"] == (binding.program is not None)
            if not data["drawn"]:
                continue
            assert data["compile"]["ok"], data["compile"]["errors"]
            assert compiles(gl, data["vertex_source"], data["fragment_source"])
            assert data["texture_units"] == list(binding.texture_units)
            assert data["state"]["blend"] == binding.state.blend
            assert data["combiner_glsl"] in data["fragment_source"]
            assert data["render_program"]["hash"] == f"0x{mesh.render_program_hash:08X}"
    name = controller.find(paths[0]).model.meshes[0].name
    assert controller.render_material_inspect(paths[0], name)["index"] == 0


def test_material_inspect_options(fixtures, controller):
    path = controller.import_files([fixtures.path("model")])["added"][0]
    lit = controller.render_material_inspect(path, "0", lighting=True, compile=False)
    unlit = controller.render_material_inspect(path, "0", lighting=False, compile=False, sources=False)
    assert "compile" not in lit and lit["lighting"]["switched_on"] and not unlit["lighting"]["switched_on"]
    assert not unlit["options"]["fragment_lighting"]
    assert unlit["vertex_source"].endswith("sources=true to read them)")
    _code("MESH_NOT_FOUND", controller.render_material_inspect, path, "99")
    _code("MESH_NOT_FOUND", controller.render_material_inspect, path, "no mesh")
    picture = controller.import_bytes("card.png", _png())["added"][0]
    _code("NOT_A_MODEL", controller.render_material_inspect, picture, "0")


def _png():
    import io
    from PIL import Image
    stream = io.BytesIO()
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(stream, "PNG")
    return stream.getvalue()


def test_library_program_of_an_archive(fixtures, engine, gl):
    """A mesh whose render program is in the archive's render library: its combiner and its vertex stage come from
    the archive, and the sources still compile."""
    data = fixtures.read("model")
    model = model_module.read(data, "library.xc")
    part = next(part for part in model.walk() if part.meshes)
    files = _library_files(eleven.engines().get_engine(engine).file_version)
    part.library = {"render_programs": [{"name": "TEST_PROGRAM", "vertex_program": "TEST_VERTEX",
                                         "combiner": "TEST_COMBINER"}],
                    "combiners": [{"name": "TEST_COMBINER"}],
                    "vertex_programs": [{"name": "TEST_VERTEX", "data": bytes(12)}]}
    part.library_files = {"cmb": {0: files["000.cmb"]}, "lut": {0: files["000.lut"]}, "shdc": {0: files["SHD000.shdc"]}}
    mesh = part.meshes[0]
    mesh.render_program_hash = zlib.crc32(b"TEST_PROGRAM")
    info, binding, options = render_info.material_binding(eleven.drawing_engine(engine, part), part, mesh)
    assert info["render_program"]["source"] == "archive" and info["render_program"]["combiner_in_archive"]
    assert info["render_program"]["name"] == "TEST_PROGRAM" and info["vertex_kind"] == "archive"
    assert info["program"]["texture_units"] == [0] and info["drawn"]
    assert compiles(gl, info["vertex_source"], info["fragment_source"])


def test_render_library_files_of_an_archive(controller, library_archive):
    combiner = controller.render_combiner_get(asset_path=library_archive, file="000.cmb")
    assert combiner["stage_count"] == 1 and "return prv;" in combiner["glsl"]
    assert controller.render_combiner_get(asset_path=library_archive, file="0")["source"] == "archive file 000.cmb"
    lut = controller.render_lut_get(asset_path=library_archive, file="000.lut")
    assert lut["values"][128] == pytest.approx(0.5) and lut["source"] == "archive file 000.lut"
    binary = controller.render_vertex_program_get(asset_path=library_archive, shdc="SHD000.shdc")
    assert binary["glsl_error"] is None and "void main()" in binary["glsl"]
    assert binary["programs"][0]["type"] == "vertex" and binary["programs"][0]["outputs"][0]["type"] == "POSITION"
    _code("INVALID_ARGUMENT", controller.render_vertex_program_get, asset_path=library_archive, shdc="0",
          program_index=3)
    _code("RESOURCE_NOT_FOUND", controller.render_vertex_program_get, asset_path=library_archive, name="NOPE")
    _code("FILE_NOT_FOUND", controller.render_combiner_get, asset_path=library_archive, file="009.cmb")
    _code("INVALID_ARGUMENT", controller.render_combiner_get, asset_path=library_archive)
    state = controller.render_atr_get(asset_path=library_archive, file="000.atr")
    assert state["materials"] and set(state["resolved"]) == set(render_info.STATE_FIELDS)
    by_material = controller.render_atr_get(asset_path=library_archive, file=state["materials"][0])
    assert by_material["resolved"] == state["resolved"]


def test_shader_binary_glsl(fixtures):
    """edit's ShaderBinary.glsl() writes StudioRender's vertex stage, the same as from the file's bytes."""
    data = fixtures.read("model")
    archive = edit.ArchiveEdit(data, "library.xc")
    archive.add("SHD000.shdc", _library_files(archive.file_version)["SHD000.shdc"])
    binary = archive.shader("SHD000.shdc")
    glsl = binary.glsl()
    assert "void main()" in glsl
    assert glsl == eleven.vertex_binary().make_vertex_glsl(archive.raw("SHD000.shdc"), 0)
    with pytest.raises(Exception):
        binary.glsl(5)


def test_lighting_get(controller):
    lighting = controller.render_lighting_get()
    assert lighting["lighting"] is True and len(lighting["lights"]) == 1
    assert lighting["scene_ambient"][controller.project.engine_id] == eleven.engines().get_scene_ambient(
        controller.project.engine_id)
    controller.set_display(lighting=False)
    assert controller.render_lighting_get()["lighting"] is False
