"""Shared setup of the tests: the repository on sys.path, the local fixture files, the engines, the model cache.

Real Level-5 archives are game data: they are never copied into the repository. The tests that need them read their
paths from tests/fixtures.local.toml (gitignored, see fixtures.example.toml) or from the toml file named by the
STUDIO_RENDER_FIXTURES environment variable, and are skipped when a file is not configured or not found.
"""
import os
import sys

import pytest

try:
    import tomllib
except ImportError:     # Python 3.10
    import tomli as tomllib

TESTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

LOCAL_FIXTURES = os.path.join(TESTS, "fixtures.local.toml")
REFERENCES = os.path.join(TESTS, "references")


def pytest_addoption(parser):
    parser.addoption("--update-references", action="store_true",
                     help="write the reference screenshots of tests/references/ instead of comparing with them")


def _fixtures_file():
    return os.environ.get("STUDIO_RENDER_FIXTURES") or LOCAL_FIXTURES


def _read_fixtures():
    path = _fixtures_file()
    if not os.path.isfile(path):
        return path, {}
    with open(path, "rb") as stream:
        return path, tomllib.load(stream)


class Fixtures:
    """The local fixture files: fixtures.path("model") is a path that exists, or the test is skipped."""

    def __init__(self):
        self.source, self.data = _read_fixtures()
        self.files = self.data.get("files", {})
        self.engine = self.data.get("engine", "IE4")

    def path(self, key):
        value = self.files.get(key)
        if not value:
            where = self.source if os.path.isfile(self.source) else f"{self.source}, which does not exist"
            pytest.skip(f"fixture '{key}' is not configured in {where} (see tests/README.md)")
        path = os.path.expandvars(os.path.expanduser(value))
        if not os.path.isfile(path):
            pytest.skip(f"fixture '{key}' not found: {path}")
        return path

    def read(self, key):
        with open(self.path(key), "rb") as stream:
            return stream.read()


@pytest.fixture(scope="session")
def fixtures():
    return Fixtures()


def require_engine(engine_id):
    """Installs a bundled engine that is not installed yet (as the command line does); skips when its zip is missing."""
    from core import eleven
    state = eleven.engine_state(engine_id)
    if state == "missing":
        pytest.skip(f"engine {engine_id} is missing: its zip is not in studio_eleven/rendering/games")
    if state != "ready":
        eleven.install_game(engine_id)
    return engine_id


@pytest.fixture(scope="session")
def engine(fixtures):
    """The engine the fixture archives are drawn with, installed."""
    return require_engine(fixtures.engine)


@pytest.fixture(scope="session", autouse=True)
def model_cache(tmp_path_factory):
    """The archives read by the tests are cached in a temporary folder, not in the cache of the user."""
    from core import model
    folder = str(tmp_path_factory.mktemp("model_cache"))
    original = model.cache_directory
    model.cache_directory = lambda: folder
    yield folder
    model.cache_directory = original
