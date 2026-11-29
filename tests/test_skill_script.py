"""What the script of a technique shows cut by cut (core/skill_script.py), with _success true and false. The game's scripts
have up to 3 attackers and 3 defenders, the previews made for studio_render (BleuRusse's HissatsuScene4) up to 4 of each."""
import zlib

from core.project import Project, Template
from core.skill_script import SkillScript, parse_role, resolve

SOURCE = """
function SkillFunc( _success )
{
    SetupNum( 3, 2, 1, 1, 1 );
    SetupEnable( 1, "atk", 1, 0 );
    SetupEnable( 2, "map", 0 );
    if( _success )
    {
        SetupMotion( 3, "03" );
        SetupEnable( 3, "eff", 1 );
    }
    else
    {
        SetupMotion( 3, "03a" );
        SetupEnable( 3, "eff", 0 );
    }
    if( other ) SetupEnable( 3, "def", 0 );
    SetupFrameEnable( 3, 10, "bal", 0 );
}
"""


def test_parse_success():
    script = SkillScript.parse(SOURCE, True)
    assert script.cut_num == 3
    assert script.counts == {"atk": 2, "def": 1, "bal": 1, "eff": 1}
    assert script.motions[:3] == ["01", "02", "03"]
    assert script.camera_hashes() == [zlib.crc32(m.encode()) for m in ("01", "02", "03")]
    # Cut 0: the second attacker is hidden
    assert script.visible("atk1", 0, 0) and not script.visible("atk2", 0, 0)
    assert script.visible("atk2", 1, 0)
    # Only 2 attackers are loaded
    assert not script.visible("atk3", 1, 0)
    # Cut 1: no map, no goal
    assert not script.visible("map", 1, 0) and not script.visible("gol", 1, 0)
    assert script.visible("map", 0, 0)
    assert script.visible("eff1", 2, 0)
    # An if on anything else than _success keeps its branch
    assert not script.visible("def1", 2, 0)
    # The ball disappears from frame 9 of cut 2
    assert script.visible("bal1", 2, 8) and not script.visible("bal1", 2, 9)
    # Not a role: always drawn
    assert script.visible("something", 0, 0)
    assert script.calls == 7


def test_parse_failure():
    script = SkillScript.parse(SOURCE.encode("utf-8"), False)
    assert script.motions[:3] == ["01", "02", "03a"]
    assert not script.visible("eff1", 2, 0)


def test_resolve():
    text = resolve("if (!_success) { A(); } else B(); C();", True)
    assert "A()" not in text and "B()" in text and "C()" in text


def test_empty_and_broken():
    assert SkillScript.parse("").calls == 0
    assert SkillScript.parse(None).cut_num == 0
    # A call with missing arguments is skipped, the others are kept
    script = SkillScript.parse('SetupEnable(); SetupNum(2, 1, 1, 1, 1);')
    assert script.calls == 1 and script.cut_num == 2


def test_parse_role():
    assert parse_role("atk1") == ("atk", 0)
    assert parse_role("BAL4") == ("bal", 3)
    assert parse_role("map") == ("map", 0)
    assert parse_role("atk5") is None and parse_role(None) is None


GAME = """
function SkillFunc( _success )
{
    SetupNum(3, 3, 1, 1, 0);
    SetupEnable(1, "atk", 1, 0, 0);
    SetupEnable(2, "atk", 1, 1, 1);
    SetupEnable(3, "def", 1);
}
"""

FOUR = """
function SkillFunc( _success )
{
    SetupNum(6, 4, 4, 1, 0);
    SetupEnable(1, "atk", 1, 0, 0, 0);
    SetupEnable(2, "atk", 0, 0, 0, 0);
    SetupEnable(3, "atk", 0, 0, 0, 0);
    SetupEnable(4, "atk", 0, 1, 1, 1);
    SetupEnable(5, "atk", 1, 1, 1, 1);
    SetupEnable(6, "atk", 0, 0, 0, 0);
    SetupEnable(1, "def", 0, 0, 0, 0);
    SetupEnable(2, "def", 1, 1, 1, 1);
    SetupEnable(3, "def", 1, 1, 1);
    SetupEnable(4, "def", 0, 0, 0, 0);
    SetupEnable(5, "def", 0, 0, 0, 0);
    SetupEnable(6, "def", 0, 0, 0, 0);
}
"""


def test_game_script_with_three_attackers_is_unchanged():
    script = SkillScript.parse(GAME)
    assert script.counts["atk"] == 3 and script.counts["def"] == 1
    assert [script.visible(f"atk{i}", 0, 10) for i in (1, 2, 3)] == [True, False, False]
    assert [script.visible(f"atk{i}", 1, 10) for i in (1, 2, 3)] == [True, True, True]
    # Beyond SetupNum: never drawn
    assert not script.visible("atk4", 1, 10)
    assert not script.visible("def2", 2, 10)
    assert script.visible("def1", 2, 10)


def test_four_attackers_and_defenders():
    script = SkillScript.parse(FOUR)
    assert script.counts["atk"] == 4 and script.counts["def"] == 4
    assert [script.visible("atk4", cut, 10) for cut in range(6)] == [False, False, False, True, True, False]
    assert [script.visible("atk1", cut, 10) for cut in range(6)] == [True, False, False, False, True, False]
    assert script.visible("def4", 1, 10)
    # A missing 4th flag hides the 4th object
    assert not script.visible("def4", 2, 10)
    assert script.visible("def3", 2, 10)


class _Custom:
    def __init__(self, name):
        self.name = name


def test_template_slot_bound_to_a_fourth_attacker_is_hidden_cut_by_cut():
    project = Project("IE4")
    project.template = Template({
        "name": "HissatsuScene4",
        "script_visibility": True,
        "auto_bind": {"hide_unbound": True, "slots": [
            {"target": "Fei Rune", "archive": "*_aa4.xc", "swapped": "*_ad4.xc", "role": "atk4", "swapped_role": "def4"},
            {"target": "Tom Gato", "archive": "*_ad4.xc", "swapped": "*_aa4.xc", "role": "def4", "swapped_role": "atk4"},
        ]},
    })
    fei, tom = _Custom("Fei Rune"), _Custom("Tom Gato")
    targets = {"Fei Rune": fei, "Tom Gato": tom}
    project.slot_target = lambda slot: targets[slot["target"]]
    project.animation_of = lambda target: object()
    project.skill_script = lambda: SkillScript.parse(FOUR)
    project.scene.owned = lambda owner: [owner]
    for cut, (fei_shown, tom_shown) in enumerate([(False, False), (False, True), (False, False),
                                                  (True, False), (True, False), (False, False)]):
        project.cut_at = lambda frame, cut=cut: (cut, 10)
        hidden = project.hidden_at(0)
        assert (fei not in hidden, tom not in hidden) == (fei_shown, tom_shown), cut
    project.template.swapped = True
    project.cut_at = lambda frame: (3, 10)
    hidden = project.hidden_at(0)
    assert tom not in hidden and fei in hidden
