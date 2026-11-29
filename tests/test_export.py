"""Asset export to common formats (export/, controller.export_asset, the asset.export operation): the files written
for each format read back (.obj and .dae parsed, .fbx walked as a binary node tree), the refusals, the .png of pictures,
the temporary folder, and the export through the MCP server and the console. Uses the local fixture archives."""
import asyncio
import os
import shutil
import struct
import tempfile
import xml.etree.ElementTree as ElementTree
import zlib

import httpx2
import numpy as np
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from PIL import Image

from core import assets
import export as export_module
from core import model
from conftest import require_engine
from core.controller import ControllerError, StudioController
from core.preferences import Preferences
from studio_mcp.dispatch import OwnerThread
from studio_mcp.server import HttpServer, build_server
from test_cli import _json_out

MODEL = "b000002.xc"
SKELETON = "whs0096.pck/ball_b000002.xc"
ANIMATION = "whs0096.pck/whs0096_aa1.xc"
EFFECT = "whs0096.pck/whs0096_ef1.xc"     # 87 meshes, 137 nodes, 15 textures
MODELS = pytest.mark.parametrize("path", [MODEL, EFFECT])


def _code(code, function, *args, **kwargs):
    with pytest.raises(ControllerError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code, caught.value.message
    return caught.value


@pytest.fixture(scope="module", autouse=True)
def reading_processes():
    yield
    model.shutdown_pool()


@pytest.fixture(scope="module")
def controller(fixtures, tmp_path_factory):
    """A project with a model, an effect, a custom object of both, a package (skeleton-only archives, animations), an
    .xi taken from the model archive and a text."""
    controller = StudioController("IE4", Preferences(str(tmp_path_factory.mktemp("prefs") / "studio_render.ini")))
    controller.import_files([fixtures.path("model"), fixtures.path("effect"), fixtures.path("package")])
    controller.custom_create("pair", [MODEL, "ega0001.xc"])
    controller.import_bytes("texture.xi", assets.archive_files(fixtures.read("model"))["000.xi"])
    controller.text_add("Ab")
    return controller


def _scene(controller, path):
    """The scene the export writes, with the counts of the asset (meshes, bones) as asset_get gives them."""
    asset = controller.find(path)
    return export_module.Scene(export_module.asset_models(asset), asset.stem), controller.asset_get(path).get("model")


def _text_path(controller):
    return next(a["path"] for a in controller.asset_list(kind="text"))


# What each asset offers

def test_formats(controller):
    assert controller.asset_formats(MODEL) == {"asset": MODEL, "kind": "model", "formats": ["dae", "fbx", "obj"]}
    assert controller.asset_formats("pair")["formats"] == ["dae", "fbx", "obj"]
    assert controller.asset_formats(SKELETON)["formats"] == ["dae", "fbx"]
    assert controller.asset_formats("texture.xi")["formats"] == ["png"]
    assert controller.asset_formats(_text_path(controller))["formats"] == ["png"]
    assert controller.asset_formats("whs0096.pck")["formats"] == []
    assert controller.asset_formats(ANIMATION)["formats"] == []
    _code("ASSET_NOT_FOUND", controller.asset_formats, "nothing.xc")


# .obj

def _read_obj(path):
    objects, positions, uvs, faces, materials = [], [], 0, 0, []
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            head, _, rest = line.strip().partition(" ")
            if head == "o":
                objects.append(rest)
            elif head == "v":
                positions.append([float(v) for v in rest.split()])
            elif head == "vt":
                uvs += 1
            elif head == "f":
                corners = rest.split()
                assert len(corners) == 3
                assert all(1 <= int(corner.split("/")[0]) <= len(positions) for corner in corners)
                faces += 1
            elif head == "usemtl":
                materials.append(rest)
    return objects, np.array(positions), uvs, faces, materials


@MODELS
def test_obj(controller, tmp_path, path):
    scene, info = _scene(controller, path)
    result = controller.export_asset(path, str(tmp_path / "model.obj"))
    textures = [str(tmp_path / texture.file) for texture in scene.textures]
    assert scene.textures and result["format"] == "obj" and result["temporary"] is False
    assert result["files"] == [str(tmp_path / "model.obj"), str(tmp_path / "model.mtl")] + textures
    assert sorted(os.listdir(tmp_path)) == sorted(os.path.basename(file) for file in result["files"])

    objects, positions, uvs, faces, used = _read_obj(result["path"])
    assert len(objects) == len(scene.parts) == len(info["meshes"])
    assert len(positions) == sum(len(part.rest_positions) for part in scene.parts)
    assert np.allclose(positions, np.concatenate([part.rest_positions for part in scene.parts]), atol=1e-5)
    assert uvs == sum(len(part.uv) for part in scene.parts if part.uv is not None)
    assert faces == sum(len(part.rest_triangles) for part in scene.parts)
    with open(tmp_path / "model.mtl", encoding="utf-8") as stream:
        mtl = stream.read().splitlines()
    assert {line.split()[1] for line in mtl if line.startswith("newmtl ")} == set(used)
    assert {line.split()[1] for line in mtl if line.startswith("map_Kd ")} <= {texture.file for texture in scene.textures}


# .dae

@MODELS
def test_dae(controller, tmp_path, path):
    scene, info = _scene(controller, path)
    result = controller.export_asset(path, str(tmp_path), format="dae")
    assert result["path"] == str(tmp_path / (controller.find(path).stem + ".dae"))
    assert result["files"][1:] == [str(tmp_path / texture.file) for texture in scene.textures]

    root = ElementTree.parse(result["path"]).getroot()
    ns = {"c": root.tag[1:].split("}")[0]}
    assert root.find("c:asset/c:up_axis", ns).text == "Y_UP"
    assert root.find("c:asset/c:unit", ns).get("meter") == "1"
    geometries = root.findall("c:library_geometries/c:geometry", ns)
    assert len(geometries) == len(scene.parts) == len(info["meshes"])
    vertices = triangles = 0
    for geometry, part in zip(geometries, scene.parts):
        array = geometry.find("c:mesh/c:source/c:float_array", ns)
        values = array.text.split()
        assert int(array.get("count")) == len(values) == 3 * len(part.rest_positions)
        vertices += len(values) // 3
        for group in geometry.findall("c:mesh/c:triangles", ns):
            count = int(group.get("count"))
            stride = max(int(item.get("offset")) for item in group.findall("c:input", ns)) + 1
            assert len(group.find("c:p", ns).text.split()) == 3 * count * stride
            triangles += count
    assert vertices == sum(len(part.rest_positions) for part in scene.parts)
    assert triangles == sum(len(part.rest_triangles) for part in scene.parts)
    joints = [node for node in root.iter(f"{{{ns['c']}}}node") if node.get("type") == "JOINT"]
    assert len(joints) == len(scene.joints) == info["bones"] > 0
    controllers = root.findall("c:library_controllers/c:controller", ns)
    assert len(controllers) == sum(1 for part in scene.parts if part.joints is not None)
    images = [image.find("c:init_from", ns).text for image in root.findall("c:library_images/c:image", ns)]
    assert sorted(images) == sorted(texture.file for texture in scene.textures)
    assert all((tmp_path / image).is_file() for image in images)


# .fbx

FBX_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"
ARRAY_TYPES = {"f": "<f4", "d": "<f8", "l": "<i8", "i": "<i4", "b": "?"}
SCALAR_TYPES = {"Y": "<h", "C": "?", "I": "<i", "F": "<f", "D": "<d", "L": "<q"}


class FbxNode:
    def __init__(self, name, props, children):
        self.name, self.props, self.children = name, props, children

    def all(self, name):
        return [child for child in self.children if child.name == name]

    def first(self, name):
        return next(child for child in self.children if child.name == name)


def _fbx_props(data, offset, count):
    props = []
    for _ in range(count):
        code = chr(data[offset])
        offset += 1
        if code in SCALAR_TYPES:
            value, = struct.unpack_from(SCALAR_TYPES[code], data, offset)
            offset += struct.calcsize(SCALAR_TYPES[code])
        elif code in ARRAY_TYPES:
            length, encoding, size = struct.unpack_from("<III", data, offset)
            raw = data[offset + 12:offset + 12 + size]
            value = np.frombuffer(zlib.decompress(raw) if encoding == 1 else raw, dtype=ARRAY_TYPES[code])
            assert len(value) == length
            offset += 12 + size
        elif code in "SR":
            size, = struct.unpack_from("<I", data, offset)
            value = data[offset + 4:offset + 4 + size]
            value = value.decode("utf-8") if code == "S" else value
            offset += 4 + size
        else:
            raise AssertionError(f"unknown FBX property type {code!r} at {offset - 1}")
        props.append(value)
    return props, offset


def _fbx_nodes(data, offset, end):
    """The records from offset up to the null record (or end); every record ends where its header says."""
    nodes = []
    while offset < end:
        record_end, count, size, name_size = struct.unpack_from("<IIIB", data, offset)
        if record_end == 0:
            break
        name = data[offset + 13:offset + 13 + name_size].decode("ascii")
        start = offset + 13 + name_size
        props, after = _fbx_props(data, start, count)
        assert after == start + size, name
        children = _fbx_nodes(data, after, record_end) if after < record_end else []
        nodes.append(FbxNode(name, props, children))
        offset = record_end
    return nodes


def _read_fbx(path):
    with open(path, "rb") as stream:
        data = stream.read()
    assert data[:23] == FBX_MAGIC
    assert struct.unpack_from("<I", data, 23)[0] == 7400
    return FbxNode("", [], _fbx_nodes(data, 27, len(data)))


def _settings(root):
    return {p.props[0]: p.props[4:] for p in root.first("GlobalSettings").first("Properties70").all("P")}


def _objects(root, name, kind=None):
    return [node for node in root.first("Objects").all(name) if kind is None or node.props[2] == kind]


@MODELS
def test_fbx(controller, tmp_path, path):
    scene, info = _scene(controller, path)
    result = controller.export_asset(path, str(tmp_path / "model"), format="fbx")
    assert result["path"] == str(tmp_path / "model.fbx")
    assert result["files"][1:] == [str(tmp_path / texture.file) for texture in scene.textures]

    root = _read_fbx(result["path"])
    assert {"FBXHeaderExtension", "GlobalSettings", "Objects", "Connections"} <= {node.name for node in root.children}
    settings = _settings(root)
    assert settings["UpAxis"] == [1] and settings["UnitScaleFactor"] == [100.0]
    geometries = _objects(root, "Geometry", "Mesh")
    assert len(geometries) == len(scene.parts) == len(info["meshes"]) == len(_objects(root, "Model", "Mesh"))
    assert sum(len(g.first("Vertices").props[0]) // 3 for g in geometries) == \
        sum(len(part.positions) for part in scene.parts)
    polygons = sum(int(np.count_nonzero(g.first("PolygonVertexIndex").props[0] < 0)) for g in geometries)
    assert polygons == sum(len(part.triangles) for part in scene.parts)
    assert len(_objects(root, "Model", "LimbNode")) == len(scene.joints) == info["bones"] > 0
    skinned = [part for part in scene.parts if part.joints is not None]
    assert len(_objects(root, "Deformer", "Skin")) == len(skinned)
    assert len(_objects(root, "Deformer", "Cluster")) == sum(len(scene.used_joints(part)) for part in skinned)
    assert len(_objects(root, "Texture")) == len(scene.textures)
    assert len(_objects(root, "Pose", "BindPose")) == 1


def test_custom_object(controller, tmp_path):
    """The members of a custom object in one file, on one skeleton."""
    parts = [len(_scene(controller, member)[0].parts) for member in (MODEL, "ega0001.xc")]
    result = controller.export_asset("pair", str(tmp_path / "pair.fbx"))
    root = _read_fbx(result["path"])
    assert len(_objects(root, "Geometry", "Mesh")) == sum(parts)
    assert len(_objects(root, "Model", "LimbNode")) == len(_scene(controller, "pair")[0].joints)
    # The textures are there already: the .obj replaces them
    objects, _, _, _, _ = _read_obj(controller.export_asset("pair", str(tmp_path / "pair.obj"), overwrite=True)["path"])
    assert len(objects) == sum(parts)


# Skeleton without mesh

def test_skeleton(controller, tmp_path):
    scene, info = _scene(controller, SKELETON)
    assert not scene.parts and scene.joints
    dae = controller.export_asset(SKELETON, str(tmp_path / "ball.dae"))
    assert dae["files"] == [str(tmp_path / "ball.dae")]
    root = ElementTree.parse(dae["path"]).getroot()
    assert sum(1 for node in root.iter() if node.get("type") == "JOINT") == len(scene.joints) == info["bones"]
    fbx = _read_fbx(controller.export_asset(SKELETON, str(tmp_path / "ball.fbx"))["path"])
    assert len(_objects(fbx, "Model", "LimbNode")) == len(scene.joints) and not _objects(fbx, "Geometry")

    error = _code("FORMAT_NOT_SUPPORTED", controller.export_asset, SKELETON, str(tmp_path / "ball.obj"))
    assert error.details["supported"] == ["dae", "fbx"]
    _code("FORMAT_NOT_SUPPORTED", controller.export_asset, SKELETON, str(tmp_path), format="obj")
    assert not (tmp_path / "ball.obj").exists() and not (tmp_path / "ball_b000002.obj").exists()


# Pictures

def _pixels(path):
    return np.asarray(Image.open(path).convert("RGBA"))


def test_pictures(controller, tmp_path):
    result = controller.export_asset("texture.xi", str(tmp_path))
    assert result["files"] == [str(tmp_path / "texture.png")] and result["format"] == "png"
    assert np.array_equal(_pixels(result["path"]), controller.find("texture.xi").image)
    text = _text_path(controller)
    result = controller.export_asset(text, str(tmp_path / "title.png"))
    assert np.array_equal(_pixels(result["path"]), controller.find(text).image)
    _code("FORMAT_NOT_SUPPORTED", controller.export_asset, "texture.xi", str(tmp_path / "texture.jpg"))
    _code("FORMAT_NOT_SUPPORTED", controller.export_asset, text, None, format="dae")


# Destinations and refusals

def test_temporary_folder(controller):
    folders = []
    try:
        result = controller.export_asset(MODEL)
        folders.append(result["folder"])
        assert result["temporary"] is True and result["format"] == "dae"
        assert os.path.dirname(result["folder"]) == os.path.abspath(tempfile.gettempdir())
        assert result["path"] == os.path.join(result["folder"], "b000002.dae")
        assert all(os.path.isfile(file) for file in result["files"])
        assert sorted(os.listdir(result["folder"])) == sorted(os.path.basename(file) for file in result["files"])
        other = controller.export_asset(MODEL, format="obj")
        folders.append(other["folder"])
        assert other["folder"] != result["folder"] and other["path"].endswith("b000002.obj")
    finally:
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)


def test_refusals(controller, tmp_path):
    first = controller.export_asset(MODEL, str(tmp_path / "m.obj"))
    error = _code("FILE_EXISTS", controller.export_asset, MODEL, str(tmp_path / "m.obj"))
    assert error.details["files"] == first["files"]
    # A texture already there is refused too, and nothing is written
    scene, _ = _scene(controller, MODEL)
    texture = tmp_path / "other" / scene.textures[0].file
    texture.parent.mkdir()
    texture.write_bytes(b"keep")
    error = _code("FILE_EXISTS", controller.export_asset, MODEL, str(tmp_path / "other" / "m.dae"))
    assert error.details["files"] == [str(texture)] and os.listdir(texture.parent) == [texture.name]
    again = controller.export_asset(MODEL, str(tmp_path / "other" / "m.dae"), overwrite=True)
    assert texture.read_bytes() != b"keep" and len(again["files"]) == 1 + len(scene.textures)

    _code("NOT_EXPORTABLE", controller.export_asset, ANIMATION, str(tmp_path))
    _code("NOT_EXPORTABLE", controller.export_asset, "whs0096.pck", str(tmp_path))
    _code("ASSET_NOT_FOUND", controller.export_asset, "nothing.xc", str(tmp_path))
    _code("INVALID_ARGUMENT", controller.export_asset, MODEL, str(tmp_path / "m.fbx"), format="dae")
    _code("FORMAT_NOT_SUPPORTED", controller.export_asset, MODEL, str(tmp_path / "m.png"))
    _code("EXPORT_FAILED", controller.export_asset, MODEL, str(tmp_path / "no_folder" / "m.dae"))


# Through the MCP server and the console

def test_export_through_mcp(fixtures, tmp_path):
    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")),
                                                       call_on_owner=owner)).result()
    http = HttpServer(build_server(controller, owner.submit), port=0).start()

    async def session():
        transport = streamable_http_client(http.url, http_client=httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {http.token}"}, timeout=httpx2.Timeout(30, read=120)))
        async with Client(transport) as client:
            imported = await client.call_tool("asset_import", {"paths": [fixtures.path("model")]})
            assert imported.structured_content["added"] == [MODEL]
            formats = await client.call_tool("asset_formats", {"path": MODEL})
            assert formats.structured_content["formats"] == ["dae", "fbx", "obj"]
            result = await client.call_tool("asset_export", {"path": MODEL, "dest": str(tmp_path), "format": "fbx"})
            assert not result.is_error
            refused = await client.call_tool("asset_export", {"path": MODEL, "dest": str(tmp_path), "format": "fbx"})
            assert refused.is_error and refused.structured_content["code"] == "FILE_EXISTS"
            refused = await client.call_tool("asset_export", {"path": MODEL, "format": "tga"})
            assert refused.is_error and refused.structured_content["code"] == "INVALID_ARGUMENT"
            return result.structured_content

    try:
        data = asyncio.run(session())
    finally:
        http.stop()
        owner.stop()
    assert data["path"] == str(tmp_path / "b000002.fbx") and all(os.path.isfile(file) for file in data["files"])
    assert len(_objects(_read_fbx(data["path"]), "Geometry", "Mesh")) > 0


def test_export_through_console(fixtures, tmp_path):
    require_engine("IE4")
    controller = StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))
    controller.import_files([fixtures.path("model")])
    srp = str(tmp_path / "a.srp")
    controller.save_project(srp)
    out = tmp_path / "out"
    out.mkdir()

    formats = _json_out(["--project", srp, "asset", "formats", MODEL])
    assert formats["formats"] == ["dae", "fbx", "obj"]
    data = _json_out(["--project", srp, "asset", "export", MODEL, "--dest", str(out / "m.obj")])
    assert data["files"][:2] == [str(out / "m.obj"), str(out / "m.mtl")]
    assert sorted(os.listdir(out)) == sorted(os.path.basename(file) for file in data["files"])
    native = _json_out(["--project", srp, "asset", "export-native", MODEL, "--dest", str(out)])
    with open(native["path"], "rb") as stream:
        assert stream.read() == fixtures.read("model")
