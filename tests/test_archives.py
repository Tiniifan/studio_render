"""The fixture archives read by model.read, and the XPCK reader and writer of studio_eleven."""
import os

import pytest

from core import assets
from core import eleven
from core import model

ARCHIVES = ("model", "effect", "effect_large", "animation", "camera", "package", "package_alt")


def _counts(archive):
    parts = list(archive.walk())
    return {key: sum(len(getattr(part, key)) for part in parts) for key in ("meshes", "bones", "animations", "cameras")}


@pytest.mark.parametrize("key", ARCHIVES)
def test_model_read(fixtures, key):
    path = fixtures.path(key)
    with open(path, "rb") as stream:
        data = stream.read()
    archive = model.read(data, os.path.basename(path))
    counts = _counts(archive)
    assert any(counts.values()), f"{key}: nothing read ({counts})"
    for part in archive.walk():
        for mesh in part.meshes:
            assert mesh.positions is not None and len(mesh.positions)
            assert mesh.triangles is not None and len(mesh.triangles)


def test_kinds(fixtures):
    expected = {"model": assets.MODEL, "animation": assets.ANIMATION, "camera": assets.CAMERA, "package": assets.PACKAGE}
    for key, kind in expected.items():
        path = fixtures.path(key)
        with open(path, "rb") as stream:
            assert assets.classify(os.path.basename(path), stream.read())[0] == kind, key


def test_model_cache(fixtures, model_cache):
    data = fixtures.read("model")
    first = model.load(data, "cached.xc")
    assert model.is_cached(data, "cached.xc")
    assert any(name.endswith(".pkl") for name in os.listdir(model_cache))
    again = model.load(data, "cached.xc")
    assert _counts(again) == _counts(first)


def _archives(data, name):
    """(name, bytes) of an archive and of the archives it holds, one level deep."""
    files = eleven.xpck().open_file(data)
    return [(name, data)] + [(child, files[child]) for child in assets.nested_archives(files)]


def _same_content(original, packed):
    """The XPCK writer pads every file to a multiple of 16 bytes with zeros (and records the padded size)."""
    original, packed = bytes(original), bytes(packed)
    padding = packed[len(original):]
    return packed[:len(original)] == original and len(padding) < 16 and not padding.strip(b"\0")


@pytest.mark.parametrize("key", ARCHIVES)
def test_xpck_round_trip(fixtures, key):
    xpck = eleven.xpck()
    for name, data in _archives(fixtures.read(key), key):
        files = xpck.open_file(data)
        assert files, name
        packed = xpck.pack_archive_bytes(dict(files))
        assert assets.is_archive(packed)
        again = xpck.open_file(packed)
        assert sorted(again) == sorted(files), f"{name}: the names differ"
        for file_name, content in files.items():
            assert _same_content(content, again[file_name]), f"{name}/{file_name} differs"
            if assets.is_archive(content):
                assert xpck.open_file(bytes(again[file_name])) == xpck.open_file(bytes(content)), f"{name}/{file_name}"
        # Packed a second time, nothing changes any more
        assert xpck.pack_archive_bytes(dict(again)) == packed, name
