"""The documents served to agents: the format topics (studio_mcp/docs/formats.md and studio_mcp/docs/formats/*.md) are
listed and readable through docs.read, the MCP resource and the console; no served document holds forbidden content
(addresses, names of disassembled functions, tools of reverse engineering, private notes) or a path of a developer's
machine; the example scripts of the format topics run on the local fixture archives (skipped without them)."""
import asyncio
import io
import json
import os
import re

import numpy as np
import pytest

from console import cli
import edit
from core import eleven
import ops
from core.controller import StudioController
from ops import docs
from core.preferences import Preferences
from test_mcp_server import _client, http_server  # noqa: F401 (the fixture is used by test_format_docs_through_mcp)
from test_no_personal_paths import personal_paths

FORMAT_TOPICS = ["formats"] + [f"formats/{name}" for name in docs.SUB_ORDER["formats"]]
MAIN_TOPICS = ["guide", "operations", "editing", "console", "rendering", "formats"]


def _call(ctl, name, **arguments):
    return asyncio.run(ops.invoke(ops.REGISTRY, name, arguments, ctl, ops.direct_submit))


@pytest.fixture
def controller(tmp_path):
    return StudioController("IE4", Preferences(str(tmp_path / "studio_render.ini")))


# Listing and reading

def test_format_topics_listed_in_order(controller):
    listed = _call(controller, "docs.list")["topics"]
    names = [item["topic"] for item in listed]
    assert names[:len(MAIN_TOPICS)] == MAIN_TOPICS, "the main topics come first"
    assert [name for name in names if name.startswith("formats/")] == FORMAT_TOPICS[1:], \
        "every format has its topic, in the order of docs.SUB_ORDER, after the main topics"
    assert names.index("formats/xpck") > max(names.index(name) for name in MAIN_TOPICS)
    summaries = {item["topic"]: item["summary"] for item in listed}
    for topic in FORMAT_TOPICS:
        assert summaries[topic] and not summaries[topic].startswith("#"), topic
        assert len(summaries[topic]) < 300, f"{topic}: the summary is one line"


def test_format_topics_read_through_the_operation_and_the_resource(controller):
    for topic in FORMAT_TOPICS:
        text = _call(controller, "docs.read", topic=topic)
        assert text.startswith("# ") and len(text) > 1500, topic
        resource, document = asyncio.run(ops.read_resource(ops.REGISTRY, f"studio-render://docs/{topic}", controller,
                                                           ops.direct_submit))
        assert resource.mime_type == "text/markdown" and document == text, topic
    with pytest.raises(Exception):
        _call(controller, "docs.read", topic="formats/nothing")
    with pytest.raises(Exception):
        _call(controller, "docs.read", topic="formats/../guide")


def test_format_docs_through_mcp(http_server):  # noqa: F811
    http, _, _ = http_server

    async def session():
        async with _client(http) as client:
            for topic in ("formats", "formats/xmpr", "formats/compression"):
                document = await client.read_resource(f"studio-render://docs/{topic}")
                assert document.contents[0].mime_type == "text/markdown"
                assert document.contents[0].text == docs.read(topic)
            result = await client.call_tool("docs_read", {"topic": "formats/imgc"})
            assert "ETC1A4" in result.content[0].text
            listed = await client.call_tool("docs_list", {})
            assert "formats/xcma" in json.dumps(listed.structured_content)

    asyncio.run(session())


def test_format_docs_through_the_console(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_RENDER_INSTANCES", str(tmp_path / "instances"))

    def run(argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        console = cli.Console(None, stdout=stdout, stderr=stderr, output="json")
        try:
            code = console.execute(argv)
        finally:
            console.close()
        assert code == 0, stderr.getvalue()
        return json.loads(stdout.getvalue())

    assert [t["topic"] for t in run(["docs", "list"])["topics"] if t["topic"].startswith("formats")] == FORMAT_TOPICS
    for topic in FORMAT_TOPICS:
        assert run(["docs", "read", topic])["text"] == docs.read(topic)


def test_guides_link_the_format_topics():
    guide = docs.read("guide")
    editing = docs.read("editing")
    for text in (guide, editing):
        assert 'docs_read("formats")' in text and "formats/xmpr" in text and "formats/imgc" in text
    known = set(docs.topics())
    for topic in FORMAT_TOPICS:
        for linked in re.findall(r"`(formats/[a-z0-9_]+)`", docs.read(topic)):
            assert linked in known, f"{topic} links {linked}, which is not a topic"


# Forbidden content

# A literal of 6 or more hex digits is taken for an address. The legitimate values of the formats are short (GL enums
# such as 0x8578 or 0x0302, small values such as 0xe), magics are written as text (XPCK, IMGC) and hashes as
# edit.name_hash("name") or as the "0x1234ABCD" placeholder the editing library uses for a name it does not know.
HEX_LITERAL = re.compile(r"\b0x([0-9A-Fa-f]{6,})\b")
ALLOWED_HEX = {"1234ABCD"}      # the placeholder of a hash name ("0x1234ABCD"), in the editing library and the docs
# In every served document (the generated ones included)
FORBIDDEN = {
    "function name of a disassembler": re.compile(r"\b(sub|FUN|loc|off|dword|byte|word|unk)_[0-9A-Fa-f]{4,}\b"),
    "sub_ / FUN_ / dword_ prefix": re.compile(r"\b(sub_|FUN_|dword_)"),
    "IDA": re.compile(r"\bIDA\b"),
    "Ghidra": re.compile(r"ghidra", re.IGNORECASE),
    "projectz": re.compile(r"projectz", re.IGNORECASE),
    "private notes": re.compile(r"\.docs[\\/]"),
}
# In the format documents only (the operations reference legitimately speaks of decompiling Squirrel scripts)
FORBIDDEN_IN_FORMATS = {
    "decompiler": re.compile(r"decompil", re.IGNORECASE),
    "disassembly": re.compile(r"disassembl", re.IGNORECASE),
    "pseudo-code": re.compile(r"pseudo[- ]?code", re.IGNORECASE),
    "ELF / code dump": re.compile(r"\bELF\b|code dump|\bcode\.bin\b|exefs", re.IGNORECASE),
    "game function": re.compile(r"\b(function|routine|subroutine) (at|of the game)\b", re.IGNORECASE),
}


def _served():
    return {topic: docs.read(topic) for topic in docs.topics()}


def test_hex_rule_keeps_the_legitimate_values():
    def bad(text):
        return [value for value in HEX_LITERAL.findall(text) if value.upper() not in ALLOWED_HEX]
    assert bad("GL enums 0x8578, 0x0302, 0x84C0, a source 0xe, a mask 0xFF, a hash 0x1234ABCD") == []
    assert bad("at 0x17C864 in the code") == ["17C864"] and bad("0x0012A4F0") == ["0012A4F0"]


def test_served_docs_have_no_forbidden_content():
    problems = []
    for topic, text in _served().items():
        for value in HEX_LITERAL.findall(text):
            if value.upper() not in ALLOWED_HEX:
                problems.append(f"{topic}: hex literal 0x{value}")
        rules = dict(FORBIDDEN, **(FORBIDDEN_IN_FORMATS if topic.startswith("formats") else {}))
        for label, pattern in rules.items():
            for match in pattern.finditer(text):
                problems.append(f"{topic}: {label}: {text[max(0, match.start() - 30):match.end() + 30]!r}")
        problems += [f"{topic}: {problem}" for problem in personal_paths(text)]
    assert not problems, "\n".join(problems)


# The example scripts of the format topics

# The fixture each format topic's examples run on ("package/inner.xc" for an archive inside a package)
EXAMPLE_FIXTURES = {
    "formats/xpck": "package", "formats/res": "effect", "formats/xmpr": "model", "formats/mbn": "model",
    "formats/imgc": "effect", "formats/txp": "effect", "formats/cmn": "effect", "formats/atr": "effect",
    "formats/mtr": "effect", "formats/cmb": "effect", "formats/lut": "effect", "formats/shdc": "effect",
    "formats/xcsl": "model", "formats/animation": "animation", "formats/xcma": "camera",
    "formats/compression": "effect",
}


# The examples that only read (topic, number of the example in the topic): the others must change a file
READ_ONLY_EXAMPLES = {("formats/xpck", 1), ("formats/res", 1), ("formats/res", 2), ("formats/mbn", 1),
                      ("formats/mbn", 2), ("formats/txp", 1), ("formats/cmn", 1), ("formats/mtr", 2),
                      ("formats/cmb", 1), ("formats/lut", 1), ("formats/shdc", 1), ("formats/shdc", 2),
                      ("formats/xcsl", 1)}


def _examples(topic):
    return re.findall(r"```python\n(.*?)```", docs.read(topic), re.DOTALL)


def _synthetic_files(topic, archive):
    """Files the fixtures lack, added so that the examples of their format do something: a combiner, a LUT and an
    outline written by studio_eleven's own writers."""
    if topic == "formats/cmb":
        cmb = eleven.cmb()
        stage = cmb.CombinerStage(source_rgb=(3, 1, 0), source_alpha=(3, 1, 0), combine_rgb=1, combine_alpha=1,
                                  constant_color=(255, 255, 255, 255))
        return {"000.cmb": cmb.write_cmb([stage], archive.file_version)}
    if topic == "formats/lut":
        lut = eleven.module("formats.material.lut")
        values = [index / 256 for index in range(256)]
        return {"000.lut": lut.write_lut(lut.Lut(values, [1 / 256] * 256, 0))}
    if topic == "formats/shdc":
        # Two instructions (end, nop), one float constant, a position output and a uniform: enough for the reader
        shader = {"version": 0x0A02, "code": [0x88000000, 0x84000000], "operand_descriptors": [0x36F],
                  "file_names": ["test.vsh"],
                  "programs": [{"version": 0x0A02, "type": 0, "main": 0, "endmain": 1, "input_mask": 1,
                                "output_mask": 1, "constants": [{"type": 2, "register": 16, "values": [1, 0.5, 0, 0]}],
                                "labels": [{"id": 0, "offset": 0, "name": "main"}],
                                "outputs": [{"type": "POSITION", "register": 0, "mask": "xyzw"}],
                                "uniforms": [{"name": "unf_vtx_cmr_prj", "start": 16, "end": 19}]}]}
        shdc = eleven.module("formats.material.shdc")
        return {"SHD000.shdc": eleven.module("compression.compressor").compress(shdc.write_shdc(shader))}
    if topic == "formats/xcsl":
        mesh = archive.mesh(0).name
        return {"000.sil": eleven.xcsl().write(mesh, [mesh], 1.0, 1.0, 1.0, 0.0, 100.0, False, (0, 0, 0, 255),
                                               archive.file_version)}
    return {}


def _archive(fixtures, key):
    package, _, inner = key.partition("/")
    data = fixtures.read(package)
    name = os.path.basename(fixtures.path(package))
    if inner:
        data, name = edit.ArchiveEdit(data, name).raw(inner), inner
    return data, name


def test_every_format_topic_has_examples():
    assert set(EXAMPLE_FIXTURES) == set(FORMAT_TOPICS[1:])
    for topic in FORMAT_TOPICS[1:]:
        assert 1 <= len(_examples(topic)) <= 3, topic


@pytest.mark.parametrize("topic", sorted(EXAMPLE_FIXTURES))
def test_format_examples_run_on_the_fixtures(topic, fixtures, capsys):
    data, name = _archive(fixtures, EXAMPLE_FIXTURES[topic])
    base = edit.ArchiveEdit(data, name, engine=fixtures.engine)
    extra = _synthetic_files(topic, base)
    if extra:
        for file, content in extra.items():
            base.add(file, content)
        data = base.pack()
    for index, code in enumerate(_examples(topic)):
        archive = edit.ArchiveEdit(data, name, engine=fixtures.engine)
        namespace = {"archive": archive, "np": np, "edit": edit, "__name__": "__archive_edit__"}
        exec(compile(code, f"<{topic} example {index + 1}>", "exec"), namespace)
        printed = capsys.readouterr().out
        assert printed.strip(), f"{topic} example {index + 1} prints nothing"
        report = edit.validate(archive)
        assert not report["errors"], f"{topic} example {index + 1}: {report['errors']}"
        if (topic, index + 1) not in READ_ONLY_EXAMPLES:
            assert archive.changes(), f"{topic} example {index + 1} changes nothing"


def test_documented_limits_hold(fixtures):
    """The two files of the fixtures the docs give as unreadable: an outline with combiner source 0xe (formats/xcsl,
    formats/cmb) and an empty mtn2 (formats/animation). When studio_eleven learns to read them, update the docs."""
    data, name = _archive(fixtures, "package_alt/whs0001_bl1.xc")
    archive = edit.ArchiveEdit(data, name)
    with pytest.raises(edit.EditError, match="0xe"):
        archive.outline("000.sil")
    data, name = _archive(fixtures, "package/b000002_10.xc")
    archive = edit.ArchiveEdit(data, name)
    assert len(archive.raw("000.mtn2")) == 96
    with pytest.raises(edit.EditError):
        archive.animation("000.mtn2")
    assert "0xe" in docs.read("formats/xcsl") and "empty `.mtn2`" in docs.read("formats/animation")
