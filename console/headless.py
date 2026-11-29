"""Renders of a technique without a window: studio_render_cli headless (python console/cli.py headless ...).

    headless --capabilities
    headless frames <project.srp> --frames-dir <folder> (--count N [--seed S] | --frames 0,12,40)
                    [--failure-branch] [--size 400x240] <file>...
    headless mp4    <project.srp> --mp4 <out.mp4> [--failure <out_failure.mp4>] <file>...

The project (a template such as HissatsuScene) is opened and never saved, the files (the .pck and the .nut of a
technique) are imported in their order with the rules of the template and its automatic binding, and the frames are
drawn with the game cameras, by a StudioController of this process. No window, no session, no engine install: an
engine that is not installed is an error.

stdout carries only JSON lines, one per step, flushed at each line ({"step": "import" | "frames" | "frame" |
"progress" | "exported" | "error", ...}); the logs go to stderr. Exit codes: 0 done, 2 usage, 3 refused or failed,
4 engine not installed, 10 internal error.
"""
import argparse
import contextlib
import io
import json
import os
import random
import sys
import traceback

FORMAT_VERSION = 1
OPERATIONS = ("frames", "mp4")
DEFAULT_SIZE = "400x240"
DEFAULT_COUNT = 10

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_ERROR = 3
EXIT_ENGINE = 4
EXIT_INTERNAL = 10
EXIT_CODES = {"USAGE": EXIT_USAGE, "ENGINE_NOT_INSTALLED": EXIT_ENGINE, "ENGINE_MISSING": EXIT_ENGINE,
              "INTERNAL_ERROR": EXIT_INTERNAL}


class HeadlessError(Exception):
    """A refusal: {code, message} on the error line, its exit code from EXIT_CODES (3 by default)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise HeadlessError("USAGE", f"{self.prog}: {message}")


def spread_frames(last, count, rng):
    """count distinct frames of 0..last, one drawn at random in each of count equal slices (away from the slice
    edges): random, but never close together."""
    total = last + 1
    if total <= count:
        return list(range(total))
    frames = []
    for index in range(count):
        start, end = total * index / count, total * (index + 1) / count
        margin = (end - start) * 0.2
        frames.append(min(last, int(rng.uniform(start + margin, end - margin))))
    return sorted(set(frames))


def parse_frames(text):
    """[int] of '0,12,40'."""
    try:
        return [int(part) for part in text.split(",") if part.strip()]
    except ValueError:
        raise HeadlessError("USAGE", f"--frames takes frame numbers separated by commas, not {text!r}.")


def parse_size(text):
    """(width, height) of '400x240'."""
    try:
        width, height = (int(value) for value in text.lower().split("x"))
    except ValueError:
        raise HeadlessError("USAGE", f"--size is WIDTHxHEIGHT (400x240), not {text!r}.")
    if not (1 <= width <= 4096 and 1 <= height <= 4096):
        raise HeadlessError("USAGE", "The size goes from 1 to 4096 pixels.")
    return width, height


def build_parser(prog="studio_render_cli headless"):
    parser = _Parser(prog=prog, description="Renders of a technique without a window, as JSON lines on stdout.")
    parser.add_argument("--capabilities", action="store_true",
                        help="print what this studio_render can render without a window (one JSON line) and exit")
    commands = parser.add_subparsers(dest="operation", metavar="OPERATION", parser_class=_Parser)

    frames = commands.add_parser("frames", help="PNG images of frames of the technique, drawn with the game cameras")
    frames.add_argument("project", help="the project (.srp) the files are imported into; never saved")
    frames.add_argument("--frames-dir", required=True, help="folder of the images (frame_012.png...), made if missing")
    choice = frames.add_mutually_exclusive_group()
    choice.add_argument("--count", type=int, help=f"that many frames spread over the technique ({DEFAULT_COUNT} "
                                                  "by default)")
    choice.add_argument("--frames", help="these frames, comma separated (0,12,40)")
    frames.add_argument("--seed", type=int, help="seed of the random choice of --count")
    frames.add_argument("--failure-branch", action="store_true", help="the failure branch of the script "
                                                                      "(the success one by default)")
    frames.add_argument("--size", default=DEFAULT_SIZE, help=f"size of the images ({DEFAULT_SIZE} by default)")
    frames.add_argument("files", nargs="+", help="the files to import, in this order (the .pck, the .nut)")

    mp4 = commands.add_parser("mp4", help="the technique as an .mp4 (30 fps), drawn with the game cameras")
    mp4.add_argument("project", help="the project (.srp) the files are imported into; never saved")
    mp4.add_argument("--mp4", required=True, help="the video of the success branch (replaced when it exists)")
    mp4.add_argument("--failure", help="the video of the failure branch, written after the first one")
    mp4.add_argument("files", nargs="+", help="the files to import, in this order (the .pck, the .nut)")
    return parser


def capabilities():
    from core.version import VERSION
    return {"headless": FORMAT_VERSION, "operations": list(OPERATIONS), "version": VERSION}


class Emitter:
    """Writes the JSON lines on a stream, flushed at each line."""

    def __init__(self, stream):
        self.stream = stream

    def __call__(self, step, **data):
        self.stream.write(json.dumps(dict(step=step, **data), ensure_ascii=False) + "\n")
        self.stream.flush()


@contextlib.contextmanager
def json_stdout():
    """The stream of the JSON lines (the real stdout). Meanwhile everything else written to stdout, by print() or by
    native code and worker processes on file descriptor 1, goes to stderr."""
    out = sys.stdout
    err = sys.stderr if sys.stderr is not None else open(os.devnull, "w")
    try:
        fd = out.fileno()
        err_fd = err.fileno()
    except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
        fd = None
    if fd is None:
        sys.stdout = err
        try:
            yield out
        finally:
            sys.stdout = out
        return
    out.flush()
    copy = os.dup(fd)
    os.dup2(err_fd, fd)
    stream = open(copy, "w", encoding="utf-8", errors="replace", closefd=False)
    sys.stdout = err
    try:
        yield stream
    finally:
        sys.stdout = out
        try:
            stream.flush()
        finally:
            os.dup2(copy, fd)
            os.close(copy)


@contextlib.contextmanager
def _refusals():
    """A ControllerError of the controller becomes the HeadlessError of the same code."""
    from core.controller import ControllerError
    try:
        yield
    except ControllerError as error:
        raise HeadlessError(error.code, error.message)


class Studio:
    """A project opened for headless renders by a StudioController of its own: read from a .srp, never saved, drawn
    in an OpenGL context of its own, always with the game cameras."""

    def __init__(self, path):
        from core.controller import StudioController
        from core.preferences import Preferences

        if not os.path.isfile(path):
            raise HeadlessError("FILE_NOT_FOUND", f"{path} does not exist.")
        self.controller = StudioController(None, Preferences())
        with _refusals():
            self.controller.open_project(path, discard_changes=True, install_engine=False)

    def import_files(self, paths):
        """Imports the files as the window does (template rules, a file of a rule replaces the one there, automatic
        binding); returns the result of StudioController.import_files."""
        with _refusals():
            return self.controller.import_files(paths)

    @property
    def last_frame(self):
        return self.controller.player.last_frame

    def set_success(self, success):
        """The technique plays as a success or a failure (the _success of its script)."""
        with _refusals():
            self.controller.set_success(success)

    def render(self, frame, width, height):
        """(height, width, 3) uint8 pixels of a frame, top row first, drawn with the game camera."""
        from core.player import GAME
        with _refusals():
            return self.controller.render_pixels(frame, width, height, camera=GAME)

    def export_mp4(self, path, progress=None):
        """Writes every frame to an H.264 .mp4 at 30 fps (replaced when it exists); progress(done, total) after each
        frame. A failed export leaves no file."""
        from core.player import GAME

        def job_progress(job):
            if progress is not None:
                progress(job.done, job.total)

        with _refusals():
            return self.controller.export_mp4(path, wait=True, overwrite=True, camera=GAME, progress=job_progress)

    def close(self):
        pass


def open_studio(args, emit):
    """The project with the files imported; HeadlessError when a file is not taken."""
    studio = Studio(args.project)
    result = studio.import_files(args.files)
    emit("import", result=result)
    missing = [str(name) for key in ("not_taken", "refused", "failed") for name in result.get(key) or []]
    if missing:
        studio.close()
        raise HeadlessError("IMPORT_REFUSED", "Files not taken by the project: " + ", ".join(missing))
    return studio


def render_frames(args, emit):
    from PIL import Image
    width, height = parse_size(args.size)
    wanted = parse_frames(args.frames) if args.frames is not None else None
    count = DEFAULT_COUNT if args.count is None else args.count
    if wanted is None and count < 1:
        raise HeadlessError("USAGE", "--count is at least 1.")
    studio = open_studio(args, emit)
    try:
        studio.set_success(not args.failure_branch)
        last = studio.last_frame
        if wanted is not None:
            frames = sorted({min(last, max(0, frame)) for frame in wanted})
        else:
            frames = spread_frames(last, count, random.Random(args.seed))
        emit("frames", frames=frames, last=last)
        try:
            os.makedirs(args.frames_dir, exist_ok=True)
        except OSError as error:
            raise HeadlessError("INVALID_ARGUMENT", f"{args.frames_dir} cannot be made: {error}")
        for index, frame in enumerate(frames):
            pixels = studio.render(frame, width, height)
            path = os.path.join(args.frames_dir, f"frame_{frame:03d}.png")
            try:
                Image.fromarray(pixels).save(path)
            except OSError as error:
                raise HeadlessError("WRITE_FAILED", f"{path} could not be written: {error}")
            emit("frame", index=index, frame=frame, path=path)
    finally:
        studio.close()


def export_videos(args, emit):
    outputs = [(True, args.mp4)] + ([(False, args.failure)] if args.failure else [])
    outputs = [(success, path if path.lower().endswith(".mp4") else path + ".mp4") for success, path in outputs]
    studio = open_studio(args, emit)
    try:
        for success, path in outputs:
            branch = "success" if success else "failure"
            studio.set_success(success)

            def progress(done, total, branch=branch):
                emit("progress", branch=branch, done=done, total=total)

            result = studio.export_mp4(path, progress)
            emit("exported", branch=branch, result=result)
    finally:
        studio.close()


def _absolute(args):
    """Relative paths are of the current folder."""
    for name in ("project", "frames_dir", "mp4", "failure"):
        if getattr(args, name, None):
            setattr(args, name, os.path.abspath(getattr(args, name)))
    args.files = [os.path.abspath(path) for path in getattr(args, "files", [])]


def run(argv, stream, prog="studio_render_cli headless"):
    """Runs the command, writes its JSON lines on stream; returns the exit code."""
    emit = Emitter(stream)
    try:
        args = build_parser(prog).parse_args(argv)
        if args.capabilities:
            stream.write(json.dumps(capabilities()) + "\n")
            stream.flush()
            return EXIT_OK
        if args.operation is None:
            raise HeadlessError("USAGE", f"{prog}: give --capabilities, frames or mp4 (--help for the options).")
        _absolute(args)
        if args.operation == "frames":
            render_frames(args, emit)
        else:
            export_videos(args, emit)
        return EXIT_OK
    except HeadlessError as error:
        emit("error", code=error.code, message=error.message)
        return EXIT_CODES.get(error.code, EXIT_ERROR)
    except SystemExit as error:     # --help
        return error.code if isinstance(error.code, int) else EXIT_OK
    except Exception as error:
        traceback.print_exc()
        emit("error", code="INTERNAL_ERROR", message=f"{type(error).__name__}: {error}")
        return EXIT_INTERNAL


def main(argv=None, prog="studio_render_cli headless"):
    argv = sys.argv[1:] if argv is None else list(argv)
    if "-h" in argv or "--help" in argv:
        # The help is text for a person: on stdout, not a JSON line
        try:
            build_parser(prog).parse_args(argv)
        except SystemExit as error:
            return error.code if isinstance(error.code, int) else EXIT_OK
        except HeadlessError as error:
            sys.stderr.write(error.message + "\n")
            return EXIT_USAGE
    with json_stdout() as stream:
        return run(argv, stream, prog)
