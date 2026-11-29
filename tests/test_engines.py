"""The engines (core/eleven.py): ids, states, composite engines."""
import pytest

from core import eleven
from core import model
from conftest import require_engine

STATES = ("ready", "not installed", "missing")


def test_engine_ids():
    ids = eleven.engine_ids()
    assert {"IE4", "IE5", "IE6"} <= set(ids)
    assert len(ids) == len(set(ids))
    # The composite engines are not studio_eleven's, they are listed with the game engines only
    assert "IE4+IE5" not in ids
    games = [engine_id for engine_id, _ in eleven.game_engines()]
    assert games.index("IE4+IE5") == games.index("IE4") + 1, "a composite engine follows its first engine"
    assert not any(engine_id.startswith("DEFAULT") for engine_id in games)


def test_engine_states():
    for engine_id in eleven.engine_ids() + list(eleven.COMPOSITE_ENGINES):
        assert eleven.engine_state(engine_id) in STATES, engine_id
    assert eleven.engine_state("NO_SUCH_ENGINE") == "missing"


def test_composite_parts():
    assert eleven.engine_parts("IE4") == ("IE4",)
    assert eleven.engine_parts("IE4+IE5") == ("IE4", "IE5")
    parts = [eleven.engine_state(part) for part in eleven.engine_parts("IE4+IE5")]
    expected = "missing" if "missing" in parts else "ready" if all(s == "ready" for s in parts) else "not installed"
    assert eleven.engine_state("IE4+IE5") == expected


def test_ensure_game():
    with pytest.raises(eleven.EngineUnavailable):
        eleven.ensure_game("NO_SUCH_ENGINE", install_missing=True)
    # studio_render never draws with studio_eleven's default games
    with pytest.raises(eleven.EngineUnavailable):
        eleven.ensure_game("DEFAULT_V2")


def test_ensure_composite():
    for part in eleven.engine_parts("IE4+IE5"):
        require_engine(part)
    assert eleven.ensure_game("IE4+IE5") == "IE4+IE5"
    assert eleven.engine_state("IE4+IE5") == "ready"


def test_drawing_engine(fixtures):
    for part in eleven.engine_parts("IE4+IE5"):
        require_engine(part)
    archive = model.read(fixtures.read("model"), "model.xc")
    assert eleven.drawing_engine("IE4", archive) == "IE4"
    assert eleven.drawing_engine("IE4+IE5", archive) in ("IE4", "IE5")


def test_pending_updates():
    assert set(eleven.pending_updates()) <= set(eleven.engine_ids())
