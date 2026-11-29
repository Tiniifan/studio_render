"""Builds studio_render with PyInstaller: python tools/build_exe.py [--out FOLDER] (or build_exe.bat).

Writes out/<version>/studio_render/ and out/<version>/studio_render.zip (that folder, zipped). The folder holds two
executables that share their modules (_internal): studio_render.exe, the window, and studio_render_cli.exe, the
console (console/cli.py: commands, sessions, and the MCP server on stdio for AI agents, "studio_render_cli.exe mcp"). The
version is the one of core/version.py; a build of the same version is replaced.

The build is a folder, not a single exe: a single exe unpacks itself in a temporary folder at every start, the engines
installed from the window and studio_render.ini would be lost. What the application reads from disk is copied next to
its modules (_internal): studio_eleven/ (with the zips of the engines, not their unpacked folders nor the default
games), icons/, fonts/, tools/, and the documents the operations serve to agents (studio_mcp/docs/, edit/guide.md).
core/app_paths.py finds them there.

One spec, two Analysis (gui/main.py, console/cli.py), two EXE and one COLLECT: the files both need are written once.
"""
import argparse
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.version import VERSION  # noqa: E402

NAME = "studio_render"
CLI_NAME = "studio_render_cli"
OUT = os.path.join(ROOT, "out")
# Loaded from files at run time (core/eleven.py imports studio_eleven by path): PyInstaller cannot see what they import
STUDIO_ELEVEN_IMPORTS = ("bisect", "collections", "enum", "functools", "hashlib", "heapq", "json", "operator",
                         "platform", "random", "shutil", "struct", "tempfile", "warnings", "weakref", "zipfile", "zlib")
# The MCP server (mcp SDK) and the console's client: some of their modules are imported by name (uvicorn's loops and
# protocols, anyio's backends...). The hooks of pyinstaller-hooks-contrib cover pydantic, jsonschema, opentelemetry.
# Its stdio transport imports pywintypes, win32api and win32job on Windows (pywin32): they are not excluded.
MCP_PACKAGES = ("mcp", "mcp_types", "uvicorn", "starlette", "sse_starlette", "anyio", "httpx2", "httpcore2", "h11",
                "truststore", "multipart", "python_multipart")
# Optional imports of that stack, never used by studio_render (about 20 MB): the exporters and the SDK of
# opentelemetry (with grpc and protobuf), the auth helpers, uvicorn's reloader and its httptools parser (h11 is used)
MCP_EXCLUDED = ("grpc", "google.protobuf", "opentelemetry.sdk", "opentelemetry.exporter", "opentelemetry.proto",
                "bcrypt", "watchfiles", "httptools", "uvloop", "websockets", "wsproto")
# Packages of studio_render imported by name (ops/__init__.py imports the modules of its MODULES list)
APP_PACKAGES = ("ops",)
# Files read at run time from the sources, copied next to the modules (relative to the root of the repository)
DATA_FOLDERS = ("icons", "fonts", "tools", os.path.join("studio_mcp", "docs"))
DATA_FILES = (os.path.join("edit", "guide.md"),)
# Not shipped: what the installer unpacks and the caches
SKIPPED = ("__pycache__", "installed.json")
# Never imported by studio_render, but PyInstaller follows the optional imports of numpy, PIL, imageio... of the Python
# that builds: without them the zip is about 3 times bigger. imageio is only the .mp4 fallback off Windows (core/video.py), on
# Windows the export uses Media Foundation: the 100 MB ffmpeg of imageio-ffmpeg is not shipped.
EXCLUDED_MODULES = ("imageio", "imageio_ffmpeg", "cv2", "av", "matplotlib", "tkinter", "_tkinter", "lxml", "yaml",
                    "scipy", "pandas", "IPython", "jedi", "contourpy", "kiwisolver", "dateutil", "certifi",
                    "charset_normalizer", "requests", "urllib3", "win32com", "pythoncom", "setuptools",
                    "pkg_resources", "PIL.ImageTk", "PIL._imagingtk", "PIL.AvifImagePlugin", "PIL._avif",
                    "PySide6.QtNetwork", "unittest", "pydoc", "doctest", "xmlrpc", "lib2to3")
# Qt files the application does not use: the software OpenGL (moderngl needs the driver of the GPU anyway), the
# translations of Qt (the interface is in English), the network and touch plugins, the platforms other than windows
QT_REMOVED = ("opengl32sw.dll", "translations", "Qt6Network.dll", "plugins/tls", "plugins/networkinformation",
              "plugins/generic", "plugins/platforms/qdirect2d.dll", "plugins/platforms/qminimal.dll")


def studio_eleven_copy(target):
    """studio_eleven/ without the unpacked engines (rendering/games/<id>/ next to <id>.zip), the default games
    (studio_render never draws with them, eleven.ensure_game) and the caches."""
    source = os.path.join(ROOT, "studio_eleven")
    games = os.path.join(source, "rendering", "games")
    zips = {name[:-4].lower() for name in os.listdir(games) if name.lower().endswith(".zip")}

    def ignore(folder, names):
        skipped = {name for name in names if name in SKIPPED}
        if os.path.normcase(folder) == os.path.normcase(games):
            skipped |= {name for name in names if os.path.isdir(os.path.join(folder, name))
                        and (name.lower() in zips or name.lower().startswith("default_v"))}
        return skipped

    shutil.copytree(source, target, ignore=ignore)


SPEC = """# Generated by tools/build_exe.py
from PyInstaller.utils.hooks import collect_submodules

root = {root!r}
hidden = {hidden!r}
for package in {packages!r}:
    try:
        hidden += collect_submodules(package)
    except Exception:
        pass
excludes = {excludes!r}


def analysis(script):
    return Analysis([script], pathex=[root], hiddenimports=hidden, excludes=excludes, noarchive=False)


window = analysis(root + "/gui/main.py")
console = analysis(root + "/console/cli.py")


def executable(a, name, console_mode):
    return EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name=name, console=console_mode,
               upx=False, debug=False, strip=False)


coll = COLLECT(executable(window, {name!r}, False), window.binaries, window.datas,
               executable(console, {cli_name!r}, True), console.binaries, console.datas,
               strip=False, upx=False, name={name!r})
"""


def write_spec(work):
    """The spec of the two executables (written in the work folder)."""
    hidden = list(STUDIO_ELEVEN_IMPORTS) + ["glcontext"]
    packages = ("glcontext",) + APP_PACKAGES + MCP_PACKAGES
    spec = SPEC.format(root=ROOT.replace(os.sep, "/"), hidden=hidden, packages=packages,
                       excludes=list(EXCLUDED_MODULES + MCP_EXCLUDED), name=NAME, cli_name=CLI_NAME)
    path = os.path.join(work, NAME + ".spec")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(spec)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Builds studio_render.exe and studio_render_cli.exe.")
    parser.add_argument("--out", default=OUT, help="the folder of the releases (out/ by default)")
    args = parser.parse_args(argv)
    release = os.path.join(os.path.abspath(args.out), VERSION)
    work = os.path.join(os.path.abspath(args.out), ".build")
    for folder in (release, work):
        if os.path.isdir(folder):
            shutil.rmtree(folder)
    os.makedirs(release)
    os.makedirs(work)

    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", release,
               "--workpath", work, write_spec(work)]
    print(" ".join(command))
    subprocess.run(command, check=True, cwd=ROOT)

    application = os.path.join(release, NAME)
    internal = os.path.join(application, "_internal")
    qt = os.path.join(internal, "PySide6")
    for name in QT_REMOVED:
        path = os.path.join(qt, *name.split("/"))
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.isfile(path):
            os.remove(path)
    studio_eleven_copy(os.path.join(internal, "studio_eleven"))
    for folder in DATA_FOLDERS:
        shutil.copytree(os.path.join(ROOT, folder), os.path.join(internal, folder),
                        ignore=shutil.ignore_patterns("__pycache__", "*.py"))
    for file_name in DATA_FILES:
        os.makedirs(os.path.dirname(os.path.join(internal, file_name)), exist_ok=True)
        shutil.copy2(os.path.join(ROOT, file_name), os.path.join(internal, file_name))
    for file_name in ("README.md",):
        shutil.copy2(os.path.join(ROOT, file_name), application)
    shutil.copy2(os.path.join(ROOT, "studio_eleven", "LICENSE"), os.path.join(application, "LICENSE_studio_eleven"))

    archive = os.path.join(release, NAME + ".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as stream:
        for folder, _, files in os.walk(application):
            for file_name in files:
                path = os.path.join(folder, file_name)
                stream.write(path, os.path.relpath(path, release))
    shutil.rmtree(work, ignore_errors=True)
    print(f"{application}\n{archive}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
