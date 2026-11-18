"""What the script of a technique shows cut by cut (skill_script.py), with _success true and false."""
import zlib

from skill_script import SkillScript, parse_role, resolve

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
