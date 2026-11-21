"""The documents for the agent (studio_mcp/docs/*.md)."""
import os
import re

from controller import ControllerError, StudioController
from ops.registry import operation

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "studio_mcp", "docs")


def topics():
    """{topic: path} of the documents: the .md files of studio_mcp/docs."""
    if not os.path.isdir(FOLDER):
        return {}
    return {name[:-3]: os.path.join(FOLDER, name) for name in sorted(os.listdir(FOLDER)) if name.endswith(".md")}


def summary(path):
    """The first line of a document that is not a title."""
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if line and not line.startswith("#"):
                return re.sub(r"[*_`]", "", line)
    return ""


@operation("docs.list", standalone=True)
def docs_list(ctl: StudioController) -> dict:
    """The documents about studio_render, each with a one line summary; read one with docs_read."""
    return {"topics": [{"topic": topic, "summary": summary(path)} for topic, path in topics().items()]}


@operation("docs.read", standalone=True)
def docs_read(ctl: StudioController, topic: str = "guide") -> str:
    """A document about studio_render, in Markdown. Start with "guide". Errors: DOC_NOT_FOUND.

    Args:
        topic: name of the document (see docs_list).
    """
    path = topics().get(topic)
    if path is None:
        raise ControllerError("DOC_NOT_FOUND", f"There is no document {topic}.", topic=topic, topics=list(topics()))
    with open(path, encoding="utf-8") as stream:
        return stream.read()
