"""No path of a developer's machine in the files of the repository: the tracked files and the new ones git does not
ignore (git ls-files), studio_eleven/, the docs and the tests included. Generic examples use relative placeholders
(path/to/whs0096.pck, /path/to/ocean.srp), the app finds its folders through the environment (%LOCALAPPDATA%, ~).

personal_paths(text) is also used by test_docs.py on every document the app serves."""
import getpass
import os
import re
import subprocess

import pytest

from conftest import ROOT

# A drive letter followed by a colon and a path, and the names that only exist on a developer's machine: the
# folders of the source repositories and the dumps of the games, the temporary folder of a Windows user
PATTERNS = {
    "drive letter path": re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+[A-Za-z0-9_.~%$-]"),
    "user folder": re.compile(r"[\\/]Users[\\/]+[A-Za-z0-9_.-]+", re.IGNORECASE),
    "home folder": re.compile(r"/home/[a-z_][a-z0-9_.-]*/", re.IGNORECASE),
    "temporary folder": re.compile(r"AppData[\\/]+Local[\\/]+Temp", re.IGNORECASE),
    "source repository": re.compile(r"studio_collection|\bstudio_x\b|StudioElevenLib", re.IGNORECASE),
    "game dumps": re.compile(r"projectz", re.IGNORECASE),
}

# Allowed occurrences (path, regex of the line): the author named in the licenses; the lines of the tests that define
# the patterns themselves
ALLOWED_LINES = (
    ("LICENSE", r"^Copyright \(c\) \d{4} "),
    ("studio_eleven/LICENSE", r"^Copyright \(c\) \d{4} "),
    ("tests/test_no_personal_paths.py", r"re\.compile\("),
    ("tests/test_docs.py", r"re\.compile\("),
)

# Not scanned: the binaries of tools/ (decision: their embedded build paths are ignored, no rebuild nor binary patch)
# and every other binary file (engine zips, compiled modules, pictures), recognised by a NUL byte
SKIPPED_FOLDERS = ("tools/",)


def _user_names():
    """The name of the account running the tests (and of the USERNAME / USER variables), when it is specific
    enough to search for."""
    names = {os.environ.get("USERNAME", ""), os.environ.get("USER", "")}
    try:
        names.add(getpass.getuser())
    except Exception:
        pass
    common = {"root", "user", "admin", "administrator", "runner", "test", "guest", "default", "public"}
    return {name for name in names if len(name) >= 4 and name.lower() not in common}


USER_NAMES = _user_names()


def personal_paths(text, user_names=USER_NAMES):
    """[description] of what in a text looks like a path of a developer's machine."""
    found = []
    for label, pattern in PATTERNS.items():
        for match in pattern.finditer(text):
            found.append(f"{label}: {text[max(0, match.start() - 20):match.end() + 30]!r}")
    for name in user_names:
        for match in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, re.IGNORECASE):
            found.append(f"user name: {text[max(0, match.start() - 20):match.end() + 20]!r}")
    return found


def repository_files():
    """The files of the repository: tracked, and new ones git does not ignore."""
    try:
        listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                                capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git is not available or this is not a git checkout")
    return sorted({name for name in listed.decode("utf-8").split("\0") if name})


def _text(path):
    with open(path, "rb") as stream:
        data = stream.read()
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def _allowed(name, line):
    return any(name == path and re.search(pattern, line) for path, pattern in ALLOWED_LINES)


def test_rules_catch_personal_paths():
    # The samples are cut in pieces so that this file does not match its own patterns
    drive, users = "C" + ":", "Us" + "ers"
    assert personal_paths(drive + "\\" + users + "\\someone\\source\\repos\\x", set())
    assert personal_paths("/" + users + "/someone/source", set())
    assert personal_paths("E" + ":/dumps/romfs/a.xc", set())
    assert personal_paths("see ../studio_" + "collection/x", set())
    assert personal_paths("%TEMP% is " + "App" + "Data\\Local\\Temp", set())
    assert personal_paths("by Someone at work", {"Someone"})
    assert not personal_paths("path/to/whs0096.pck, /path/to/ocean.srp, %LOCALAPPDATA%/studio_render, "
                              "a ratio 1:2, http://localhost:8000/mcp, studio-render://docs/formats", {"Someone"})


def test_no_personal_paths_in_the_repository():
    problems = []
    scanned = 0
    for name in repository_files():
        if name.startswith(SKIPPED_FOLDERS) and not name.endswith((".py", ".md", ".txt", ".toml", ".json")):
            continue
        path = os.path.join(ROOT, name)
        if not os.path.isfile(path):
            continue        # deleted in the working tree
        text = _text(path)
        if text is None:
            continue
        scanned += 1
        for number, line in enumerate(text.splitlines(), 1):
            if _allowed(name, line):
                continue
            problems += [f"{name}:{number}: {problem}" for problem in personal_paths(line)]
    assert scanned > 100
    assert not problems, "\n".join(problems)
