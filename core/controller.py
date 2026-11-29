"""What the window does to a project, without the window: open, save, import, replace, rename, remove, engines, the
player and its camera, the layers of the timeline, texts, custom objects, scripts, the files of the archives (edited
through the editing library, edit/, with an undo per asset), and renders without a window.

StudioController holds the Project and changes it through methods with explicit parameters: where the window asks
the user (save the changes? install the engine?), a parameter says it (discard_changes, install_engine...), and a
refusal raises ControllerError with a stable code. The window, the MCP server and the console all call it.

No Qt here. The window follows the controller through its signals (project_changed, assets_changed, engine_changed,
saving, saved, toast, frame_changed, player_changed, camera_changed, layers_changed, success_changed) and does the GPU
part of its own view itself: releasing the scene, thumbnails, redrawing. The renders the controller makes
(render_frame, export_mp4) use an OpenGL context of their own, without a window (core/offscreen.py).

Threads: the controller is used from one thread, its owner (the Qt thread in the window). Long work (reading archives,
installing an engine) runs as a Job in a worker thread; what must run on the owner thread afterwards (cache
invalidation, reloading the scene) is handed to call_on_owner. In the window that is a queued Qt call, in a process
without a window a call queued to its OwnerThread (studio_mcp/dispatch.py); without an owner loop it is a direct call.
A method that waits for such a job on the owner thread does it through wait_job, which keeps the owner parts running.
"""
import html
import io
import itertools
import math
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback

from core import assets as assets_module
from core import eleven
import export as export_module
from core import images
from core import model as model_module
from core import project as project_module
from core import squirrel
from core.preferences import Preferences
from core.project import Project, ProjectError, ProjectVersionError


class ControllerError(Exception):
    """A refused or failed action: code is stable (UNSAVED_CHANGES, ENGINE_NOT_INSTALLED...), message is for people,
    details holds what a caller needs to act on it (the engine to install...)."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def to_json(self):
        return dict({"code": self.code, "message": self.message}, **self.details)


def number(value, name):
    """A finite float, or INVALID_ARGUMENT naming the parameter."""
    try:
        result = float(value)
    except (TypeError, ValueError):
        result = math.nan
    if not math.isfinite(result):
        raise ControllerError("INVALID_ARGUMENT", f"{name} is not a number.")
    return result


class Signal:
    """A list of callbacks: connect(fn), emit(*args) calls them in order, on the thread that emits."""

    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        if callback not in self._callbacks:
            self._callbacks.append(callback)

    def disconnect(self, callback):
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    def emit(self, *args):
        for callback in list(self._callbacks):
            callback(*args)


# Jobs

RUNNING = "running"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"


class JobCancelled(Exception):
    pass


class Job:
    """A long operation: work(job) runs in a worker thread (or inline), finish(result) on the owner thread.

    The work reports its progress with job.set_progress(done, total, message). status is RUNNING, then DONE (result)
    or FAILED (error, the message; exception, the exception)."""

    def __init__(self, job_id, kind, label):
        self.id = job_id
        self.kind = kind            # "read", "install", "update"...
        self.label = label
        self.status = RUNNING
        self.done = 0
        self.total = 0
        self.message = ""
        self.result = None
        self.error = None
        self.exception = None
        self.started = time.time()
        self.ended = None
        self.cancel_requested = False   # the work stops at its next check (job.check_cancel())
        self._event = threading.Event()

    @property
    def finished(self):
        return self._event.is_set()

    def set_progress(self, done, total=None, message=None):
        self.done = done
        if total is not None:
            self.total = total
        if message is not None:
            self.message = message

    def cancel(self):
        """Asks the work to stop; a work that does not check keeps running."""
        if not self.finished:
            self.cancel_requested = True

    def check_cancel(self):
        """In the work: raises JobCancelled when the job was cancelled."""
        if self.cancel_requested:
            raise JobCancelled("cancelled")

    def wait(self, timeout=None):
        """Blocks until the job has finished (its owner part included); False when the timeout ran out first.

        Do not wait on the owner thread for a background job whose finish goes through a queued call: the call
        could never run. The window waits in an event loop instead (see StudioController.wait_job)."""
        return self._event.wait(timeout)

    def _end(self, status, result=None, exception=None):
        self.status = status
        self.result = result
        if exception is not None:
            self.exception = exception
            self.error = str(exception) or type(exception).__name__
        self.ended = time.time()
        self._event.set()

    def to_json(self):
        data = {"id": self.id, "kind": self.kind, "label": self.label, "status": self.status,
                "progress": {"done": self.done, "total": self.total}, "message": self.message}
        if self.status == DONE:
            data["result"] = self.result
        if self.status in (FAILED, CANCELLED):
            data["error"] = self.error
        return data


class Jobs:
    """The jobs of a controller, by id; the last KEEP finished ones are kept for job_status."""

    KEEP = 50

    def __init__(self, call_on_owner):
        self.call_on_owner = call_on_owner
        self._jobs = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def run(self, kind, label, work, finish=None, background=True):
        """Starts work(job); finish(result), when given, runs on the owner thread and its return value becomes the
        result. background=False runs both at once on the calling thread (which must be the owner)."""
        with self._lock:
            job = Job(f"job-{next(self._ids)}", kind, label)
            self._jobs[job.id] = job
            finished = [j for j in self._jobs.values() if j.finished]
            for old in finished[:max(0, len(finished) - self.KEEP)]:
                del self._jobs[old.id]
        if background:
            threading.Thread(target=self._execute, args=(job, work, finish, self.call_on_owner),
                             name=f"{kind} {job.id}", daemon=True).start()
        else:
            self._execute(job, work, finish, lambda fn: fn())
        return job

    @staticmethod
    def _execute(job, work, finish, call_on_owner):
        try:
            result = work(job)
        except JobCancelled as error:
            job._end(CANCELLED, exception=error)
            return
        except Exception as error:
            traceback.print_exc()
            job._end(FAILED, exception=error)
            return
        if finish is None:
            job._end(DONE, result)
            return

        def owner_part():
            try:
                job._end(DONE, finish(result))
            except Exception as error:
                traceback.print_exc()
                job._end(FAILED, exception=error)

        call_on_owner(owner_part)

    def get(self, job_id):
        job = self._jobs.get(job_id)
        if job is None:
            raise ControllerError("JOB_NOT_FOUND", f"There is no job {job_id}.", job_id=job_id)
        return job

    def list(self):
        return list(self._jobs.values())


# Results

class AssetsChange:
    """What assets_changed tells: why (reason), the assets added or put in place of others, those gone, the ones whose
    thumbnail is to be rendered again, whether the scene lost entries (release: its GPU resources go), and the asset
    to select (None: the selection stays)."""

    def __init__(self, reason, added=(), removed=(), thumbnails=(), release=False, select=None):
        self.reason = reason        # "import", "replace", "remove", "rename", "visible", "reference", "map"
        self.added = list(added)
        self.removed = list(removed)
        self.thumbnails = list(thumbnails)
        self.release = release
        self.select = select


class LayersChange:
    """What layers_changed tells: why (reason: "add", "update", "remove", "order", "fit", "text"), the asset of the
    layer (path), whether the tracks of the timeline are built again (rebuild: a layer added, removed or ordered) or
    only drawn again, and whether the asset cards changed (assets: in the timeline or not, a text drawn again)."""

    def __init__(self, reason, path=None, rebuild=True, assets=False):
        self.reason = reason
        self.path = path
        self.rebuild = rebuild
        self.assets = assets


# Where a layer goes on the screen with layer_place: (horizontal, vertical) share of the room left
ANCHORS = {
    "top_left": (0.0, 0.0), "top": (0.5, 0.0), "top_right": (1.0, 0.0),
    "left": (0.0, 0.5), "center": (0.5, 0.5), "right": (1.0, 0.5),
    "bottom_left": (0.0, 1.0), "bottom": (0.5, 1.0), "bottom_right": (1.0, 1.0),
}
EXPORT_SIZE = (800, 480)
CONTACT_SHEET_MAX = 64
COLOR = re.compile(r"#?[0-9a-fA-F]{6}")


def bold(name):
    """A name highlighted in a toast; the toasts are HTML with <b> and <br> only (see plain)."""
    return f"<b>{html.escape(str(name))}</b>"


def plain(text):
    """The text of a toast without its markup, for a console."""
    return html.unescape(re.sub(r"<[^>]+>", "", text.replace("<br>", "\n")))


# What archive_edit returns of the prints of a script
STDOUT_LIMIT = 20000


def _cut(text, limit=STDOUT_LIMIT):
    return text if len(text) <= limit else text[:limit] + f"\n... ({len(text) - limit} more characters)"


def _key(value):
    """A file, name or index of the editing library: "3" is the index 3."""
    return int(value) if isinstance(value, str) and value.isdigit() else value


def jsonable(value):
    """A decoded value as JSON: numpy arrays and tuples as lists, bytes as hex, int keys as 0x1234ABCD, objects with
    to_dict() as their dict."""
    import numpy
    if isinstance(value, dict):
        return {(f"0x{key:08X}" if isinstance(key, int) else str(getattr(key, "name", key))): jsonable(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, numpy.ndarray):
        return value.tolist()
    if isinstance(value, numpy.generic):
        return value.item()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if hasattr(value, "to_dict"):
        return jsonable(value.to_dict())
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _model_assets(asset):
    """The asset and its archives that have a model: their thumbnails are rendered."""
    return [each for each in [asset] + asset.children if each.kind == assets_module.MODEL and each.model is not None]


class StudioController:
    """The project and what can be done to it, the same for the window, the MCP server and the console.

    preferences: the settings of studio_render.ini (Preferences(), or one on another file for the tests).
    call_on_owner(fn): runs fn on the owner thread (default: at once, on the calling thread).
    wait_job(job): waits on the owner thread for a background job, such as the reading of archives or an engine
    install, while the owner parts of jobs keep running there (the window keeps drawing behind a progress dialog).
    Default: call_on_owner.wait_job when it has one (an OwnerThread), else job.wait() (enough without an owner loop,
    where the owner parts run on the worker thread).
    clock: the clock of the playback (core/player.py): MonotonicClock in the window, a VirtualClock by default (headless).

    player (PlayerState) and camera (CameraState) hold the frame, the playback and the camera of the player."""

    def __init__(self, engine=None, preferences=None, call_on_owner=None, wait_job=None, clock=None):
        from core.player import CameraState, PlayerState
        self.preferences = preferences if preferences is not None else Preferences()
        self.call_on_owner = call_on_owner or (lambda fn: fn())
        self._owner_loop = call_on_owner is not None     # call_on_owner reaches a thread that runs a loop
        self.wait_job = wait_job or getattr(call_on_owner, "wait_job", None) or (lambda job: job.wait())
        self.jobs = Jobs(self.call_on_owner)
        self._engine_jobs = []              # [(job, engine parts)] of the engine installs and updates started

        self.project_changed = Signal()     # (project): another project, new or opened
        self.assets_changed = Signal()      # (AssetsChange)
        self.engine_changed = Signal()      # (engine id): the scene is drawn with another engine, or a new version
        self.saving = Signal()              # (path): before the project is written (the window renders its thumbnails)
        self.saved = Signal()               # (path)
        self.toast = Signal()               # (text): a short notice, HTML with <b> and <br> only
        self.frame_changed = Signal()       # (frame): the frame shown
        self.player_changed = Signal()      # (): playing or not, speed, loop
        self.camera_changed = Signal()      # (): the camera mode or the free camera, outlines, lighting
        self.layers_changed = Signal()      # (LayersChange)
        self.success_changed = Signal()     # (success): the technique plays as a success or a failure
        self.preferences_changed = Signal() # (key): a setting of studio_render.ini changed (preferences_set)
        self.installing = Signal()          # (job): an engine install or update started in a worker thread

        self.success = True                 # _success of the technique script in the preview (not saved)
        self.outlines = True                # how the player draws: outlines, fragment lighting
        self.lighting = True
        self._offscreen = None
        self._edits = {}                    # {asset: {"original": bytes, "undo": [bytes]}} of the archives edited
        self.project = Project(engine or self.preferred_engine())
        self.project.success = self.success
        self.player = PlayerState(self, clock)
        self.camera = CameraState(self)
        self.player.refresh()
        self.camera.reset_free_view()
        # Connected first: the player and the camera follow a change before the window hears of it
        self.assets_changed.connect(self._follow_assets)
        self.layers_changed.connect(lambda change: self.player.refresh())
        self.engine_changed.connect(lambda engine_id: self._release_offscreen())

    # Queries

    def find(self, path, strict=False):
        """The asset at path (package/archive, or a top level name), or ASSET_NOT_FOUND.

        Not strict, a name or a stem gives the first asset of that name; strict, the path of the asset (asset.path) or
        a name or stem that only one asset has (AMBIGUOUS_ASSET otherwise)."""
        if not strict:
            asset = self.project.find(path) if path else None
            if asset is None:
                raise ControllerError("ASSET_NOT_FOUND", f"There is no asset {path} in the project.", path=path)
            return asset
        lowered = str(path or "").lower()
        assets = list(self.project.walk())
        exact = [asset for asset in assets if asset.path.lower() == lowered]
        if len(exact) == 1:
            return exact[0]
        named = [asset for asset in assets if asset.name.lower() == lowered] or                 [asset for asset in assets if asset.stem.lower() == lowered]
        if len(named) == 1:
            return named[0]
        if named:
            raise ControllerError("AMBIGUOUS_ASSET", f"Several assets are named {path}: give the path of one.",
                                  path=path, candidates=[asset.path for asset in named])
        raise ControllerError("ASSET_NOT_FOUND", f"There is no asset {path} in the project.", path=path)

    def _get(self, path):
        return self.find(path, strict=True)

    def has_unsaved_changes(self):
        """Changes that would be lost: an untitled project without assets has none."""
        project = self.project
        return project.dirty and not (project.path is None and not project.items)

    def project_info(self):
        project = self.project
        scene = project.scene
        return {
            "name": project.name,
            "path": project.path,
            "engine": project.engine_id,
            "engine_state": eleven.engine_state(project.engine_id),
            "dirty": project.dirty,
            "unsaved_changes": self.has_unsaved_changes(),
            "template": project.template.name if project.template is not None else None,
            "accepted_imports": project.template.accepted() if project.template is not None
                                                                and project.template.imports is not None else None,
            "reference_script": project.reference.path if project.reference is not None else None,
            "map": project.map.path if project.map is not None else None,
            "assets": [asset.path for asset in project.items],
            "asset_count": sum(1 for _ in project.walk()),
            "bindings": [{"animation": source.path, "target": target.path} for source, target in project.bindings],
            "layers": [layer.asset.path for layer in project.layers],
            "frame_count": max(scene.frame_count, project.layers_end(), 0),
            "cameras": len(scene.cameras),
            "not_drawn": self._not_drawn(scene.entries),
        }

    @staticmethod
    def _not_drawn(entries):
        """[{asset, archive, mesh, reason}] of the meshes of scene entries the renderer skips as the game does (a
        vertex program of the other kind than the mesh, scene.Entry.hidden_meshes)."""
        return [{"asset": entry.owner.path if entry.owner is not None else None, "archive": entry.model.name,
                 "mesh": entry.model.meshes[index].name, "reason": reason}
                for entry in entries for index, reason in sorted(entry.hidden_meshes.items())]

    def asset_summary(self, asset):
        project = self.project
        animation = project.animation_of(asset)
        data = {
            "path": asset.path,
            "uid": asset.uid,
            "name": asset.name,
            "kind": asset.kind,
            "parent": asset.parent.path if asset.parent is not None else None,
            "visible": asset.visible,
            "lock": asset.lock,
            "role": asset.role,
            "map": project.map is asset,
            "error": asset.error,
            "picture": asset.is_picture,
            "source_path": asset.source_path,
            "children": [child.path for child in asset.children],
            "animation": animation.path if animation is not None else None,
            "in_timeline": project.layer_of(asset) is not None,
            "can_remove": project.can_remove(asset),
            "can_replace": project.can_replace(asset),
            "can_rename": project.can_rename(asset),
        }
        if asset.kind == assets_module.CUSTOM:
            data["members"] = [member.path for member in asset.members]
        return data

    def asset_list(self, kind=None, recursive=True):
        """Summaries of the assets in project order; recursive includes the archives of the packages."""
        assets = self.project.walk() if recursive else self.project.items
        return [self.asset_summary(asset) for asset in assets if kind is None or asset.kind == kind]

    def asset_get(self, path):
        """The summary of an asset with its size, the files of its archive and what its model holds; previewable:
        asset_preview draws it alone."""
        from core import preview as preview_module
        asset = self.find(path)
        data = self.asset_summary(asset)
        content = asset.data if isinstance(asset.data, (bytes, bytearray)) else None
        data["size"] = len(content) if content is not None else None
        data["users"] = [custom.path for custom in self.project.users_of(asset)]
        data["previewable"] = preview_module.renderable(asset)
        if asset.kind == assets_module.SQUIRREL:
            data["reference"] = self.project.reference is asset
        if asset.text is not None:
            data["text"] = dict(asset.text)
        if asset.image is not None:
            data["image_size"] = [int(asset.image.shape[1]), int(asset.image.shape[0])]
        if content is not None and assets_module.is_archive(content):
            try:
                files = assets_module.archive_files(content)
                data["files"] = [{"name": name, "size": len(files[name])} for name in sorted(files)]
            except Exception as error:
                data["files_error"] = str(error)
        if asset.model is not None:
            parts = list(asset.model.walk())
            entries = [entry for entry in self.project.scene.entries if any(entry.model is part for part in parts)]
            data["model"] = {
                "meshes": [{"name": mesh.name, "material": mesh.material_name} for part in parts for mesh in part.meshes],
                "bones": sum(len(part.bones) for part in parts),
                "materials": sorted({name for part in parts for name in part.materials}),
                "textures": sorted({str(name) for part in parts for name in part.textures}),
                "animations": sorted({str(name) for part in parts for name in part.animations}),
                "cameras": sum(len(part.cameras) for part in parts),
                "not_drawn": self._not_drawn(entries),
            }
        return data

    # Projects

    def _check_discard(self, discard_changes):
        if not discard_changes and self.has_unsaved_changes():
            raise ControllerError("UNSAVED_CHANGES", f"{self.project.name} has unsaved changes: save it first, "
                                                     "or discard them (discard_changes).", project=self.project.name)

    def _set_project(self, project):
        self.project = project
        self._edits = {}
        project.success = self.success
        self._release_offscreen()
        self.player.reset()
        self.camera.project_reset()
        self.project_changed.emit(project)

    def _follow_assets(self, change):
        """Before the window hears of a change of the assets: the frames, the first cameras imported, the GPU
        resources of the renders without a window."""
        self.player.refresh()
        if change.reason == "import":
            self.camera.imported()
        if change.release:
            self._release_offscreen()

    def new_project(self, engine=None, discard_changes=False):
        """An empty untitled project, with the engine of the current one by default."""
        self._check_discard(discard_changes)
        if engine is not None:
            self._known_engine(engine)
        self._set_project(Project(engine or self.project.engine_id))
        return self.project_info()

    def close_project(self, discard_changes=False):
        """Closes the project: an empty untitled project takes its place, with the same engine."""
        return self.new_project(discard_changes=discard_changes)

    def open_project(self, path, discard_changes=False, install_engine=False, wait=True):
        """Opens a .srp. Its engine is checked first: a project is not read with an engine that is not installed
        (ENGINE_NOT_INSTALLED, or installed first with install_engine, in a job: wait=False returns that job, whose
        result is project_info, see install_engine). An official template opens untitled."""
        self._check_discard(discard_changes)
        name = os.path.basename(path)
        try:
            engine_id = Project.read_json(path).get("engine") or "IE4"
        except ProjectError as error:
            raise ControllerError("PROJECT_INVALID", str(error), path=path)
        state = eleven.engine_state(engine_id)
        if state == "missing":
            raise ControllerError("ENGINE_MISSING", f"{name} is not opened: its engine {engine_id} is not installed "
                                                    "and its zip is missing.", engine=engine_id, path=path)
        if state != "ready":
            if not install_engine:
                raise ControllerError("ENGINE_NOT_INSTALLED", f"{name} is not opened: its engine {engine_id} is not "
                                                             "installed.", engine=engine_id, path=path)
            self._known_engine(engine_id)
            return self._with_engine(engine_id, lambda: self._open_project(path, discard_changes), wait)
        return self._open_project(path, discard_changes)

    def _open_project(self, path, discard_changes):
        self._check_discard(discard_changes)    # again after an install: the project may have changed meanwhile
        name = os.path.basename(path)
        self.read_archives(project_module.project_archives(path))
        try:
            project = Project.load(path)
        except ProjectVersionError as error:
            raise ControllerError("PROJECT_VERSION", str(error), path=path)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("OPEN_FAILED", f"{name} could not be opened: {error}", path=path)
        self._set_project(project)
        return self.project_info()

    def save_project(self, path=None, overwrite=True):
        """Writes the project to path (its own path by default: PATH_REQUIRED when it was never saved)."""
        project = self.project
        path = path or project.path
        if not path:
            raise ControllerError("PATH_REQUIRED", f"{project.name} was never saved: give the path of the .srp.")
        if not path.lower().endswith(project_module.EXTENSION):
            path += project_module.EXTENSION
        if not overwrite and os.path.exists(path) and os.path.normcase(os.path.abspath(path)) != \
                os.path.normcase(os.path.abspath(project.path or "")):
            raise ControllerError("FILE_EXISTS", f"{path} already exists.", path=path)
        self.saving.emit(path)
        try:
            project.save(path)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("SAVE_FAILED", f"{os.path.basename(path)} could not be saved: {error}", path=path)
        self.saved.emit(path)
        self.toast.emit(f"{bold(os.path.basename(path))} saved")
        return self.project_info()

    # Preferences (studio_render.ini)

    def preferences_get(self):
        """The settings an agent may read and change (see preferences_set)."""
        prefs = self.preferences
        return {
            "engine": prefs.engine or None,
            "home_project": prefs.home_project or None,
            "home_enabled": prefs.home_enabled,
            "squirrel": prefs.squirrel,
            "screenshot": prefs.screenshot,
            "allow_scripts": prefs.allow_scripts,
            "compression": prefs.compression,
            "best_pixel_format": prefs.best_pixel_format,
            "mcp_enabled": prefs.mcp_enabled,
            "mcp_port": prefs.mcp_port,
        }

    def preferences_set(self, key, value):
        """Changes one setting, kept in the .ini, and announces it (preferences_changed): engine (the default engine,
        installed when needed: see set_default_engine), home_project (an existing .srp path, or empty), home_enabled,
        squirrel, allow_scripts, best_pixel_format, mcp_enabled (bools), screenshot ("file" or "clipboard"),
        compression (BEST, NONE, LZ10, HUFFMAN_4, HUFFMAN_8, RLE), mcp_port (1024 to 65535).

        A home project that disappears later stays set: the window shows it as missing and does not open it."""
        from core.preferences import COMPRESSIONS, PORTS
        prefs = self.preferences
        if key == "engine":
            self.set_default_engine(str(value or ""))
        elif key == "home_project":
            path = str(value or "").strip()
            if path and not os.path.isfile(path):
                raise ControllerError("FILE_NOT_FOUND", f"{path} does not exist.", path=path)
            prefs.home_project = os.path.abspath(path) if path else ""
        elif key in ("home_enabled", "squirrel", "allow_scripts", "best_pixel_format", "mcp_enabled"):
            if not isinstance(value, bool):
                raise ControllerError("INVALID_ARGUMENT", f"{key} is true or false.", key=key)
            setattr(prefs, key, value)
        elif key == "screenshot":
            if value not in ("file", "clipboard"):
                raise ControllerError("INVALID_ARGUMENT", 'screenshot is "file" or "clipboard".', key=key)
            prefs.screenshot = value
        elif key == "compression":
            if value not in COMPRESSIONS:
                raise ControllerError("INVALID_ARGUMENT", f"compression is one of {', '.join(COMPRESSIONS)}.", key=key)
            prefs.compression = value
        elif key == "mcp_port":
            try:
                port = int(value) if not isinstance(value, bool) and str(value).strip().isdigit() else None
            except (TypeError, ValueError):
                port = None
            if port is None or not PORTS[0] <= port <= PORTS[1]:
                raise ControllerError("INVALID_ARGUMENT", f"mcp_port is a port from {PORTS[0]} to {PORTS[1]}.",
                                      key=key, minimum=PORTS[0], maximum=PORTS[1])
            prefs.mcp_port = port
        else:
            raise ControllerError("INVALID_ARGUMENT", f"There is no setting {key}.", key=key,
                                  keys=list(self.preferences_get()))
        self.preferences_changed.emit(key)
        return self.preferences_get()

    # Engines

    @staticmethod
    def _known_engine(engine_id):
        if engine_id not in [e for e, _ in eleven.game_engines()]:
            raise ControllerError("ENGINE_UNKNOWN", f"There is no engine {engine_id}.", engine=engine_id)

    def _engine_state(self, engine_id):
        """'ready', 'not installed', 'missing' or 'update available'."""
        state = eleven.engine_state(engine_id)
        if state == "ready" and any(eleven.game_manager().update_available(part) for part in eleven.engine_parts(engine_id)):
            return "update available"
        return state

    def preferred_engine(self):
        """The engine of the .ini; without one, IE4 (or the first installed engine when IE4 is not)."""
        engine_id = self.preferences.engine
        if engine_id and eleven.engine_state(engine_id) != "missing":
            return engine_id
        if eleven.engine_state("IE4") == "ready":
            return "IE4"
        return next((e for e, _ in eleven.game_engines() if eleven.engine_state(e) == "ready"), "IE4")

    @staticmethod
    def no_engine_installed():
        return not any(eleven.engine_state(engine_id) == "ready" for engine_id, _ in eleven.game_engines()
                       if engine_id not in eleven.COMPOSITE_ENGINES)

    def engine_list(self):
        """The game engines in the order of the Engine list (a composite engine follows its first engine)."""
        manager = eleven.game_manager()
        result = []
        for engine_id, name in eleven.game_engines():
            composite = engine_id in eleven.COMPOSITE_ENGINES
            result.append({
                "id": engine_id,
                "name": name,
                "state": self._engine_state(engine_id),
                "installed_version": None if composite else manager.installed_version(engine_id),
                "bundled_version": None if composite else manager.bundled_version(engine_id),
                "composite": composite,
                "parts": list(eleven.engine_parts(engine_id)),
                "default": engine_id == self.preferences.engine,
                "current": engine_id == self.project.engine_id,
            })
        return result

    def engine_updates(self):
        """The installed engines whose zip changed since they were installed, except those ignored this session."""
        manager = eleven.game_manager()
        return [{"id": engine_id, "installed_version": manager.installed_version(engine_id),
                 "bundled_version": manager.bundled_version(engine_id)}
                for engine_id in eleven.pending_updates() if manager.pending_update(engine_id)]

    def ignore_update(self, engine_id):
        """The update of an engine is not proposed again until studio_render starts again."""
        self._known_engine(engine_id)
        eleven.game_manager().ignore_update(engine_id)

    def _engine_installed(self, engine_ids):
        """Owner part of an install or an update: the caches are made again, and the scene when its engine is one of
        those installed."""
        eleven.render_defaults().invalidate()
        eleven.resources().clear_cache()
        project_parts = set(eleven.engine_parts(self.project.engine_id))
        if project_parts & {part for engine_id in engine_ids for part in eleven.engine_parts(engine_id)} \
                and eleven.engine_state(self.project.engine_id) == "ready":
            self.reload_engine()
        return {"installed": list(engine_ids)}

    def _engine_job(self, kind, engine_ids, background):
        """The job installing engine_ids (kind "install" or "update"): the running one that already installs them all,
        or a new one. A new job first waits for the running jobs that install some of the same parts: the same
        engine is never unzipped twice at once."""
        parts = {part for engine_id in engine_ids for part in eleven.engine_parts(engine_id)}
        running = [(job, job_parts) for job, job_parts in self._engine_jobs if not job.finished]
        self._engine_jobs = running
        for job, job_parts in running:
            if parts <= job_parts:
                return job
        before = [job for job, job_parts in running if parts & job_parts]
        label = ("Installing " if kind == "install" else "Updating ") + ", ".join(engine_ids)

        def work(job):
            for other in before:
                job.set_progress(0, len(engine_ids), f"waiting for {other.label}")
                other.wait()
            versions = {}
            for index, engine_id in enumerate(engine_ids):
                job.set_progress(index, len(engine_ids), engine_id)
                versions[engine_id] = eleven.install_game(engine_id)
            job.set_progress(len(engine_ids), len(engine_ids))
            return versions

        def finish(versions):
            result = self._engine_installed(engine_ids)
            result["versions"] = versions
            return result

        job = self.jobs.run(kind, label, work, finish, background=background)
        job.engines = list(engine_ids)
        if not job.finished:
            self._engine_jobs.append((job, parts))
            self.installing.emit(job)
        return job

    def _wait_engine_job(self, job):
        """Waits for an engine job on the owner thread without holding it (wait_job), then its result; a failed job
        raises ENGINE_INSTALL_FAILED (or the ControllerError of its owner part)."""
        if not job.finished:
            self.wait_job(job)
        return self.engine_job_result(job)

    def engine_job_result(self, job):
        """What an operation waiting for an engine job returns: the job (to_json) while it runs, its result once
        done; a failed job raises its ControllerError, or ENGINE_INSTALL_FAILED."""
        if not job.finished:
            return job.to_json()
        if job.status == FAILED:
            if isinstance(job.exception, ControllerError):
                raise job.exception
            names = ", ".join(getattr(job, "engines", [])) or job.label
            raise ControllerError("ENGINE_INSTALL_FAILED", f"{names} could not be installed: {job.error}",
                                  engine=names, job=job.id)
        if job.status == CANCELLED:
            raise ControllerError("CANCELLED", f"{job.label} was cancelled.", job=job.id)
        return job.result

    def _run_engine_job(self, kind, engine_ids, wait):
        """Starts (or joins) an engine job: with wait, its result; without, the job (to_json). With an owner loop the
        unzip always runs in a worker thread and the owner thread keeps running while it waits (wait_job)."""
        job = self._engine_job(kind, engine_ids, background=self._owner_loop or not wait)
        return self._wait_engine_job(job) if wait else job.to_json()

    def _with_engine(self, engine_id, then, wait):
        """then() once engine_id is installed: the install runs (or the running one is joined) and then() follows on
        the owner thread. wait=True returns then()'s result; wait=False returns a job whose result it is."""
        install = self._engine_job("install", [engine_id], background=self._owner_loop or not wait)
        if wait:
            self._wait_engine_job(install)
            return then()

        def work(job):
            while not install.wait(0.05):
                job.set_progress(install.done, install.total, install.message)
            job.set_progress(install.done, install.total, install.message)

        def finish(_):
            self.engine_job_result(install)
            return then()

        return self.jobs.run("install", install.label, work, finish, background=True).to_json()

    def install_engine(self, engine_id, wait=True):
        """Installs (or installs again) an engine from its zip; a composite engine installs its missing parts. An
        install of the same engine already running is joined rather than started again.

        wait=True returns the result once done (the owner thread keeps running meanwhile when it has a loop);
        wait=False returns the job (see job_status)."""
        self._known_engine(engine_id)
        if eleven.engine_state(engine_id) == "missing":
            raise ControllerError("ENGINE_MISSING", f"The zip of {engine_id} is missing from studio_eleven/rendering/games.",
                                  engine=engine_id)
        return self._run_engine_job("install", [engine_id], wait)

    def update_engine(self, engine_id, wait=True):
        """Installs the new version of an engine whose zip changed ("all": every engine with an update)."""
        pending = [update["id"] for update in self.engine_updates()]
        if engine_id == "all":
            engine_ids = pending
        else:
            self._known_engine(engine_id)
            engine_ids = [part for part in eleven.engine_parts(engine_id) if eleven.game_manager().update_available(part)]
        if not engine_ids:
            raise ControllerError("NO_UPDATE", f"No update is available for {engine_id}.", engine=engine_id)
        return self._run_engine_job("update", engine_ids, wait)

    def reload_engine(self):
        """Material bindings, programs and textures are made again (engine_changed: the window renders the thumbnails
        again)."""
        self.project.scene.set_engine_all(self.project.engine_id)
        self.engine_changed.emit(self.project.engine_id)

    def set_engine(self, engine_id, install_if_missing=False, wait=True):
        """The engine the project is drawn with. An engine to install first (install_if_missing) is installed in a
        job: wait=False returns that job (its result is project_info), wait=True waits for it (see install_engine)."""
        if engine_id == self.project.engine_id:
            return self.project_info()
        if self._needs_install(engine_id, install_if_missing):
            return self._with_engine(engine_id, lambda: self._set_engine(engine_id), wait)
        return self._set_engine(engine_id)

    def _set_engine(self, engine_id):
        if engine_id != self.project.engine_id:
            self.project.set_engine(engine_id)
            self.reload_engine()
        return self.project_info()

    def _needs_install(self, engine_id, install_if_missing):
        """Whether engine_id must be installed before it is used: ENGINE_MISSING without zip, ENGINE_NOT_INSTALLED
        when it is not installed and install_if_missing is false."""
        self._known_engine(engine_id)
        state = eleven.engine_state(engine_id)
        if state == "missing":
            raise ControllerError("ENGINE_MISSING", f"Neither the zip nor the folder of {engine_id} is there.",
                                  engine=engine_id)
        if state == "ready":
            return False
        if not install_if_missing:
            raise ControllerError("ENGINE_NOT_INSTALLED", f"{engine_id} is downloaded but not installed.",
                                  engine=engine_id)
        return True

    def set_default_engine(self, engine_id, install_if_missing=True, wait=True):
        """The preferred engine, kept in the .ini; an empty untitled project takes it at once. An install runs as in
        set_engine (wait=False: the job)."""
        if self._needs_install(engine_id, install_if_missing):
            return self._with_engine(engine_id, lambda: self._set_default_engine(engine_id), wait)
        return self._set_default_engine(engine_id)

    def _set_default_engine(self, engine_id):
        self.preferences.engine = engine_id
        project = self.project
        if project.path is None and not project.items and project.engine_id != engine_id:
            project.set_engine(engine_id)
            project.dirty = False
            self.reload_engine()
        self.toast.emit(f"{bold(engine_id)} is the default engine")
        return self.project_info()

    # Assets

    def read_archives(self, archives):
        """Reads the (name, bytes) archives that are not cached yet in the worker processes (model.preload), in a
        job; adding them to the project afterwards is immediate. Errors are left to the reading in the project."""
        pending = [(name, data) for name, data in archives if not model_module.is_cached(data, name)]
        if not pending:
            return None

        def work(job):
            job.set_progress(0, len(pending))
            model_module.preload(pending, lambda done, total: job.set_progress(done, total))

        job = self.jobs.run("read", "Reading the archives", work)
        self.wait_job(job)
        return job

    def import_files(self, paths):
        """Imports files: archives, images, Squirrel scripts. In a template, only the files of its rules, and the file
        of a rule takes the place of the one already there.

        Returns what happened to each file: added, replaced, not_taken (refused by the template), refused (scripts
        turned off), failed (unreadable, not supported)."""
        files = []
        for path in paths:
            try:
                with open(path, "rb") as stream:
                    files.append((os.path.basename(path), os.path.abspath(path), stream.read(), None))
            except OSError as error:
                files.append((os.path.basename(path), os.path.abspath(path), None, error))
        return self._import(files)

    def import_bytes(self, name, data):
        """Imports one file given as bytes, as import_files does."""
        return self._import([(name, None, bytes(data), None)])

    def _import(self, files):
        project = self.project
        archives = []
        for name, _, data, _ in files:
            if data is None or assets_module.is_script(name) or not project.import_rule(name)[0]:
                continue
            try:
                archives += project_module.archives_to_read(name, data)
            except Exception:
                pass
        self.read_archives(archives)

        added, replaced, refused, failed, not_taken = [], [], [], [], []
        removed, thumbnails = [], []
        for name, path, data, read_error in files:
            lower = name.lower()
            allowed, rule = project.import_rule(name)
            if not allowed:
                not_taken.append(name)
                continue
            if assets_module.is_script(name) and not self.preferences.squirrel:
                refused.append(name)
                continue
            if read_error is not None:
                failed.append(f"{name}: {read_error}")
                continue
            if not lower.endswith(assets_module.IMPORT_EXTENSIONS) and not assets_module.is_archive(data):
                failed.append(f"{name}: not a Level-5 archive, an image or a Squirrel script")
                continue
            refusal = project.rule_refusal(rule, name, data)
            if refusal:
                not_taken.append(f"{name}: {refusal}")
                continue
            source_path = path if assets_module.is_script(name) else None
            try:
                holder = project.holder(rule) if rule is not None else None
                if holder is not None:
                    # A template holds one file per rule: the new one takes the place of the old one
                    removed += [holder] + holder.children
                    asset, _ = project.replace(holder, name, data, source_path=source_path)
                    replaced.append((holder.name, asset.name))
                    if asset.kind == assets_module.SQUIRREL:
                        project.check_script(asset)
                    else:
                        thumbnails += _model_assets(asset)
                elif assets_module.is_script(name):
                    asset = project.add(name, data, source_path=source_path)
                    project.check_script(asset)
                    added.append(asset)
                else:
                    asset = project.add(name, data)
                    if asset.error:
                        failed.append(asset.error)
                    thumbnails += _model_assets(asset)
                    if asset.is_package:
                        project.auto_bind()
                    added.append(asset)
            except Exception as error:
                traceback.print_exc()
                failed.append(f"{name}: {error}")

        self.assets_changed.emit(AssetsChange("import", added, removed, thumbnails, release=True))
        if replaced:
            self.toast.emit("<br>".join(f"{bold(old)} replaced by {bold(new)}" for old, new in replaced))
        template = project.template
        return {
            "added": [asset.path for asset in added],
            "replaced": [{"old": old, "new": new} for old, new in replaced],
            "not_taken": not_taken,
            "refused": refused,
            "failed": failed,
            "accepted": template.accepted() if template is not None and not_taken else None,
            "template": template.name if template is not None else None,
        }

    def remove_asset(self, path):
        """Removes an asset (and the archives of a package); a locked one is refused (LOCKED_ASSET)."""
        asset = self.find(path)
        project = self.project
        if not project.can_remove(asset):
            raise ControllerError("LOCKED_ASSET", f"{asset.name} cannot be removed: {project.lock_text(asset)}",
                                  path=asset.path)
        gone = [asset] + asset.children
        path = asset.path
        project.remove(asset)
        self.assets_changed.emit(AssetsChange("remove", removed=gone, release=True))
        self.toast.emit(f"{bold(asset.name)} removed from the assets")
        return {"removed": path}

    def replace_asset(self, path, source_path=None, data=None, name=None):
        """Another file takes the place of the asset: read from source_path, or data (bytes) named name (the name of
        the asset by default). The links that still make sense are kept, the others are listed in lost."""
        asset = self.find(path)
        project = self.project
        if (source_path is None) == (data is None):
            raise ControllerError("INVALID_ARGUMENT", "Give either source_path or data.")
        if not project.can_replace(asset):
            raise ControllerError("LOCKED_ASSET", f"{asset.name} cannot be replaced: {project.lock_text(asset)}",
                                  path=asset.path)
        name = os.path.basename(source_path) if source_path is not None else (name or asset.name)
        if assets_module.is_script(name) and not self.preferences.squirrel:
            raise ControllerError("SCRIPTS_DISABLED", "Squirrel scripts are turned off (Options > Languages > Squirrel).")
        if source_path is not None:
            try:
                with open(source_path, "rb") as stream:
                    data = stream.read()
            except OSError as error:
                raise ControllerError("READ_FAILED", f"{name}: {error}", path=source_path)
        data = bytes(data)
        if not (assets_module.is_script(name) or assets_module.is_image_file(name) or assets_module.is_archive(data)):
            raise ControllerError("UNSUPPORTED_FILE", f"{name} is not a Level-5 archive, an image or a Squirrel script.")
        error = project.check_replace(asset, name, data)
        if error:
            raise ControllerError("REPLACE_REFUSED", error, path=asset.path)
        new, lost = self._replace(asset, name, data, os.path.abspath(source_path) if source_path is not None else None,
                                  lambda new: f"{bold(asset.name)} replaced by {bold(new.name)}")
        return {
            "asset": self.asset_summary(new),
            "lost": lost,
            "warning": new.error if new.error and new.kind == assets_module.IMAGE else None,
        }

    def _replace(self, asset, name, data, source_path, toast, keep_edits=False):
        """Puts data in place of the asset (project.replace), then tells the window and toasts toast(new):
        (new asset, lost links). The undo record of an edited archive follows it with keep_edits (an undo), else it
        goes (another file took its place)."""
        project = self.project
        users = project.users_of(asset)
        gone = [asset] + asset.children
        self.read_archives(project_module.archives_to_read(name, data))
        try:
            new, lost = project.replace(asset, name, data, source_path=source_path)
            if new.kind == assets_module.SQUIRREL:
                project.check_script(new)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("REPLACE_FAILED", f"{asset.name} could not be replaced: {error}", path=asset.path)
        record = self._edits.pop(asset, None)
        if record is not None and keep_edits:
            self._edits[new] = record
        thumbnails = _model_assets(new) + [custom for custom in users if custom in project.items]
        self.assets_changed.emit(AssetsChange("replace", [new], gone, thumbnails, release=True, select=new))
        self.toast.emit(toast(new))
        return new, lost

    def rename_asset(self, path, name):
        asset = self.find(path)
        project = self.project
        if not project.can_rename(asset):
            raise ControllerError("LOCKED_ASSET", f"{asset.name} cannot be renamed: the template needs its name.",
                                  path=asset.path)
        try:
            project.rename(asset, name)
        except ProjectError as error:
            raise ControllerError("INVALID_NAME", str(error), path=asset.path, name=name)
        self.assets_changed.emit(AssetsChange("rename"))
        return self.asset_summary(asset)

    def set_visible(self, path, visible):
        asset = self.find(path)
        self.project.set_visible(asset, bool(visible))
        self.assets_changed.emit(AssetsChange("visible"))
        return self.asset_summary(asset)

    def set_reference_script(self, path):
        """The script the scene follows (cameras, hidden objects...) among the Squirrel scripts of the project."""
        asset = self.find(path)
        if asset.kind != assets_module.SQUIRREL or asset.parent is not None:
            raise ControllerError("NOT_A_SCRIPT", f"{asset.name} is not a Squirrel script of the project.", path=asset.path)
        self.project.set_reference(asset)
        self.assets_changed.emit(AssetsChange("reference"))
        return self.project_info()

    def set_map(self, path):
        """Labels an asset with meshes as the map (the stadium), drawn before the other models; None removes the
        label. A project has one map: labelling another asset moves it."""
        asset = self.find(path) if path else None
        if asset is not None and not self.project.can_be_map(asset):
            raise ControllerError("NOT_A_MODEL", f"{asset.name} cannot be the map: label an archive or a package with "
                                  f"meshes of its own (not a {asset.kind}).",
                                  path=asset.path, kind=asset.kind)
        self.project.set_map(asset)
        self.assets_changed.emit(AssetsChange("map"))
        return self.project_info()

    def export_asset_native(self, path, dest, overwrite=False):
        """Writes the file of an asset as it is saved (a package packed again, a .nutb compiled) to dest, a file or
        an existing folder (export_asset converts it to a common format instead)."""
        asset = self.find(path)
        if asset.kind == assets_module.CUSTOM:
            raise ControllerError("NOT_EXPORTABLE", f"{asset.name} is a custom object, it has no file.", path=asset.path)
        if os.path.isdir(dest):
            dest = os.path.join(dest, asset.name)
        if os.path.exists(dest) and not overwrite:
            raise ControllerError("FILE_EXISTS", f"{dest} already exists.", path=dest)
        try:
            data = asset.packed()
            if isinstance(data, str):
                data = data.encode("utf-8")
            with open(dest, "wb") as stream:
                stream.write(data)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("EXPORT_FAILED", f"{asset.name} could not be written to {dest}: {error}", path=dest)
        return {"path": os.path.abspath(dest), "size": len(data)}

    def asset_formats(self, path):
        """The common formats an asset converts to (export_asset), without the dot, the first one being the default:
        dae/fbx/obj for a model or a custom object, dae/fbx for a skeleton, png for a picture, a text or an image
        archive, none for the others (packages, animations, cameras, scripts)."""
        asset = self._get(path)
        return {"asset": asset.path, "kind": asset.kind,
                "formats": [extension[1:] for extension in export_module.asset_formats(asset)]}

    def export_asset(self, path, dest=None, format=None, overwrite=False):
        """Converts an asset to a common format (export/): a model or a skeleton to .dae / .fbx / .obj with its
        textures as .png next to it, a picture, a text or an image archive to .png (one file per image).

        format: dae, fbx, obj or png; by default the extension of dest, or the first format of the asset. dest: the
        file to write, an existing folder (the file is named after the asset), or None for a new temporary folder.
        FILE_EXISTS when one of the files to write is already there (unless overwrite). Returns {asset, format, path
        (the main file), folder, files (every file written, the main one first), temporary (the folder was made)}."""
        asset = self._get(path)
        offered = export_module.asset_formats(asset)
        if not offered:
            raise ControllerError("NOT_EXPORTABLE", f"{asset.name} has nothing to convert (a {asset.kind}): only "
                                  f"models, skeletons, custom objects, pictures and texts do.", path=asset.path,
                                  kind=asset.kind)
        supported = [extension[1:] for extension in offered]
        extension = os.path.splitext(dest)[1].lower() if dest and not os.path.isdir(dest) else ""
        if format is not None:
            format = str(format).lower().lstrip(".")
            if extension and extension != "." + format:
                raise ControllerError("INVALID_ARGUMENT", f"dest ends with {extension} but format is {format}.",
                                      dest=dest, format=format)
        else:
            format = extension[1:] if extension else supported[0]
        if format not in supported:
            raise ControllerError("FORMAT_NOT_SUPPORTED", f"{asset.name} cannot be exported as .{format}: use "
                                  f"{', '.join(supported)}.", path=asset.path, format=format, supported=supported)
        temporary = dest is None
        if temporary:
            dest = tempfile.mkdtemp(prefix="studio_render_export_")
        if os.path.isdir(dest):
            dest = os.path.join(dest, export_module.file_name(asset.stem, "export") + "." + format)
        elif not extension:
            dest += "." + format
        dest = os.path.abspath(dest)
        folder = os.path.dirname(dest)
        if not os.path.isdir(folder):
            raise ControllerError("EXPORT_FAILED", f"The folder {folder} does not exist.", path=dest)
        try:
            planned, write = self._export_plan(asset, offered, dest)
            existing = [file for file in planned if os.path.exists(file)]
            if existing and not overwrite:
                raise ControllerError("FILE_EXISTS", f"{existing[0]} already exists.", path=existing[0],
                                      files=existing)
            written = [os.path.abspath(file) for file in write()]
        except ControllerError:
            raise
        except export_module.ExportError as error:
            raise ControllerError("EXPORT_FAILED", f"{asset.name} could not be exported: {error}.", path=dest)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("EXPORT_FAILED", f"{asset.name} could not be exported: {error}", path=dest)
        others = sum(1 for file in written[1:] if file.lower().endswith(".png"))
        noun = "image" if format == "png" else "texture"
        extra = f" (+ {others} {noun}{'s' if others > 1 else ''})" if others else ""
        self.toast.emit(f"{bold(asset.name)} exported to {bold(os.path.basename(dest))}{extra}")
        return {"asset": asset.path, "format": format, "path": written[0], "folder": folder, "files": written,
                "temporary": temporary}

    @staticmethod
    def _export_plan(asset, offered, dest):
        """(the files an export writes, a function writing them that returns their paths)."""
        if asset.is_picture:
            return [dest], lambda: export_module.export_picture(asset.image, dest)
        if offered == export_module.PICTURE_FORMATS:
            # Image archive: its file names are only known once written, in a folder of its own first
            stage = tempfile.mkdtemp(prefix="studio_render_export_")
            try:
                names = [os.path.basename(file) for file in export_module.export_pictures(
                    export_module.archive_pictures(asset.data), os.path.join(stage, os.path.basename(dest)))]
            except Exception:
                shutil.rmtree(stage, ignore_errors=True)
                raise
            planned = [os.path.join(os.path.dirname(dest), name) for name in names]

            def move():
                try:
                    for name, target in zip(names, planned):
                        shutil.move(os.path.join(stage, name), target)
                finally:
                    shutil.rmtree(stage, ignore_errors=True)
                return planned
            return planned, move
        # Model or skeleton: the scene names the textures written next to dest (the .fbx holds their absolute path)
        scene = export_module.Scene(export_module.asset_models(asset), asset.stem)
        folder, extension = os.path.dirname(dest), os.path.splitext(dest)[1]
        planned = [dest] + ([os.path.splitext(dest)[0] + ".mtl"] if extension == ".obj" else []) + \
            [os.path.join(folder, texture.file) for texture in scene.textures]
        writer = {".dae": export_module.dae, ".fbx": export_module.fbx, ".obj": export_module.obj}[extension]

        def write():
            try:
                written = writer.write(scene, dest)
            except OSError as error:
                raise export_module.ExportError(f"{os.path.basename(dest)} could not be written: {error}")
            return written + scene.write_textures(folder)
        return planned, write

    def asset_thumbnail(self, path, refresh=False):
        """PNG bytes of the card of an asset (250x150): the render of a model or a custom object, the picture of an
        image or a text. Rendered (and kept) when the asset has none yet or refresh is true; NO_THUMBNAIL when nothing
        is drawn (an animation, a camera, a script...)."""
        asset = self.find(path)
        if refresh or not asset.thumbnail:
            if asset.image is not None:
                asset.thumbnail = images.thumbnail(asset.image)
            elif asset.kind == assets_module.CUSTOM or asset.model is not None:
                from core import offscreen as offscreen_module
                if asset.kind == assets_module.CUSTOM:
                    models = [member.model for member in asset.members if member.model is not None]
                else:
                    models = asset.model
                try:
                    asset.thumbnail = offscreen_module.thumbnail(self.offscreen(), models, self.project.engine_id) \
                        if models else None
                except Exception as error:
                    traceback.print_exc()
                    raise ControllerError("RENDER_FAILED", f"The thumbnail of {asset.name} could not be drawn: {error}",
                                          path=asset.path)
        if not asset.thumbnail:
            raise ControllerError("NO_THUMBNAIL", f"{asset.name} has no thumbnail: nothing of it is drawn.",
                                  path=asset.path, kind=asset.kind)
        return asset.thumbnail

    def apply_command_line(self, objects=(), animations=()):
        """The --object NAME=A,B,C and --animate TARGET=ANIMATION of the command line, on the assets imported."""
        before = set(self.project.customs())
        try:
            project_module.apply_command_line(self.project, objects, animations)
        except ProjectError as error:
            raise ControllerError("INVALID_ARGUMENT", str(error))
        finally:
            if objects or animations:
                customs = [custom for custom in self.project.customs() if custom not in before]
                self.assets_changed.emit(AssetsChange("custom", customs, thumbnails=customs, release=True))
        return self.project_info()

    # Success or failure of the technique

    def set_success(self, success):
        """The preview plays the technique as a success or a failure (the _success of its script); not saved."""
        self.success = bool(success)
        self.project.success = self.success
        self.project.scene.revision += 1
        self.player.refresh()
        self.success_changed.emit(self.success)
        return {"success": self.success, "player": self.player.player_get()}

    def set_display(self, outlines=None, lighting=None):
        """How the player draws: the outlines of the models, the fragment lighting (None keeps it)."""
        if outlines is not None:
            self.outlines = bool(outlines)
        if lighting is not None:
            self.lighting = bool(lighting)
        self.camera_changed.emit()
        return {"outlines": self.outlines, "lighting": self.lighting}

    # Layers: the pictures of the timeline, drawn over the player on the 3DS top screen (images.SCREEN, in pixels)

    def _picture(self, path):
        asset = self._get(path)
        if not asset.is_picture:
            raise ControllerError("NOT_A_PICTURE", f"{asset.name} is not an image or a text.", path=asset.path)
        return asset

    def _layer(self, path):
        asset = self._picture(path)
        layer = self.project.layer_of(asset)
        if layer is None:
            raise ControllerError("NOT_IN_TIMELINE", f"{asset.name} is not in the timeline.", path=asset.path)
        return layer

    def layer_json(self, layer):
        asset = layer.asset
        return {
            "asset": asset.path,
            "kind": asset.kind,
            "index": self.project.layers.index(layer),
            "start": layer.start,
            "end": layer.end,
            "duration": layer.duration,
            "x": round(layer.x, 3),
            "y": round(layer.y, 3),
            "width": round(layer.width, 3),
            "height": round(layer.height, 3),
            "visible": layer.visible,
            "image_size": [int(asset.image.shape[1]), int(asset.image.shape[0])] if asset.image is not None else None,
        }

    def _layer_changed(self, reason, layer, rebuild=True, assets=False):
        self.project.touch()
        self.layers_changed.emit(LayersChange(reason, layer.asset.path, rebuild, assets))
        return self.layer_json(layer)

    def timeline_get(self):
        """The layers (the first one is drawn first, under the others), the splits, the cuts of the game camera."""
        player = self.player
        return {
            "screen": list(images.SCREEN),
            "fps": 30,
            "last_frame": player.last_frame,
            "frame_count": player.last_frame + 1,
            "layers": [self.layer_json(layer) for layer in self.project.layers],
            "splits": [{"name": name, "start": a, "end": b} for name, a, b in player.splits],
            "cuts": self.camera.list_game_cameras()["cameras"],
        }

    def layer_add(self, asset_path, start=None, duration=None):
        """Puts a picture in the timeline from start (the frame shown by default) for duration frames (90 by
        default), at its native size, centred; a picture already there moves to start (and takes duration)."""
        asset = self._picture(asset_path)
        start = self.player.frame if start is None else int(number(start, "start"))
        if duration is not None:
            duration = int(number(duration, "duration"))
            if duration < 1:
                raise ControllerError("INVALID_ARGUMENT", "The duration is at least 1 frame.")
        project = self.project
        layer = project.layer_of(asset)
        if layer is None:
            layer = project.add_layer(asset, start, duration or project_module.DEFAULT_LAYER_DURATION)
            self.toast.emit(f"{bold(asset.name)} added to the timeline")
        else:
            layer.start = max(0, start)
            if duration is not None:
                layer.duration = duration
        return self._layer_changed("add", layer, assets=True)

    def layer_update(self, asset_path, start=None, duration=None, x=None, y=None, width=None, height=None,
                     visible=None):
        """Moves, resizes or hides the layer of a picture: start and duration in frames, x, y (top left corner),
        width and height in pixels of the 3DS top screen (400x240, origin at the top left)."""
        layer = self._layer(asset_path)
        values = {name: number(value, name) for name, value in
                  (("start", start), ("duration", duration), ("x", x), ("y", y), ("width", width), ("height", height))
                  if value is not None}
        if values.get("start", 0) < 0:
            raise ControllerError("INVALID_ARGUMENT", "The start is a frame from 0.")
        if values.get("duration", 1) < 1:
            raise ControllerError("INVALID_ARGUMENT", "The duration is at least 1 frame.")
        if values.get("width", 1) <= 0 or values.get("height", 1) <= 0:
            raise ControllerError("INVALID_ARGUMENT", "The width and the height are more than 0.")
        if "start" in values:
            layer.start = int(values["start"])
        if "duration" in values:
            layer.duration = int(values["duration"])
        for name in ("x", "y", "width", "height"):
            if name in values:
                setattr(layer, name, values[name])
        if visible is not None:
            layer.visible = bool(visible)
        return self._layer_changed("update", layer, rebuild=False)

    def layer_place(self, asset_path, anchor="center", scale=None, keep_ratio=True, margin=0):
        """Places a layer on the screen: anchor (center, top_left, top, top_right, left, right, bottom_left, bottom,
        bottom_right) at margin pixels from the edges. scale: its size, 1 being one pixel of the picture per pixel of
        the screen (None keeps its size); keep_ratio: the proportions of the picture, its height kept."""
        layer = self._layer(asset_path)
        if anchor not in ANCHORS:
            raise ControllerError("INVALID_ARGUMENT", f"The anchor is one of {', '.join(ANCHORS)}.", anchor=anchor)
        margin = number(margin, "margin")
        image_height, image_width = layer.asset.image.shape[:2]
        if scale is not None:
            scale = number(scale, "scale")
            if scale <= 0:
                raise ControllerError("INVALID_ARGUMENT", "The scale is more than 0.")
            layer.width, layer.height = image_width * scale, image_height * scale
        elif keep_ratio:
            layer.width = layer.height * image_width / image_height
        share_x, share_y = ANCHORS[anchor]
        screen_width, screen_height = images.SCREEN
        layer.x = margin + share_x * (screen_width - 2 * margin - layer.width)
        layer.y = margin + share_y * (screen_height - 2 * margin - layer.height)
        return self._layer_changed("update", layer, rebuild=False)

    def layer_fit(self, asset_path):
        """Native size (shrunk to fit the screen), centred."""
        layer = self._layer(asset_path)
        layer.fit()
        return self._layer_changed("fit", layer, rebuild=False)

    def layer_order(self, asset_path, step=None, to_index=None):
        """Draw order: step +1 brings the layer one forward (drawn later), -1 sends it back; or to_index (0 is drawn
        first, under the others)."""
        layer = self._layer(asset_path)
        if (step is None) == (to_index is None):
            raise ControllerError("INVALID_ARGUMENT", "Give either step or to_index.")
        layers = self.project.layers
        index = layers.index(layer)
        if to_index is not None:
            to_index = int(number(to_index, "to_index"))
            if not 0 <= to_index < len(layers):
                raise ControllerError("INVALID_ARGUMENT", f"to_index goes from 0 to {len(layers) - 1}.")
            step = to_index - index
        self.project.move_layer(layer, int(number(step, "step")))
        return self._layer_changed("order", layer)

    def layer_remove(self, asset_path):
        layer = self._layer(asset_path)
        self.project.remove_layer(layer)
        self.layers_changed.emit(LayersChange("remove", layer.asset.path, assets=True))
        self.toast.emit(f"{bold(layer.asset.name)} removed from the timeline")
        return {"removed": layer.asset.path}

    def layer_align_to_cut(self, asset_path, cut_index=None, split_name=None):
        """The layer starts and ends with a cut of the game camera (its index in the cameras played) or a split."""
        layer = self._layer(asset_path)
        if (cut_index is None) == (split_name is None):
            raise ControllerError("INVALID_ARGUMENT", "Give either cut_index or split_name.")
        if cut_index is not None:
            cuts = self.camera.list_game_cameras()["cameras"]
            index = int(number(cut_index, "cut_index"))
            if not 0 <= index < len(cuts):
                raise ControllerError("CUT_NOT_FOUND", f"There is no cut {cut_index} ({len(cuts)} cuts).",
                                      cut_index=cut_index, cuts=len(cuts))
            start, end = cuts[index]["start"], cuts[index]["end"]
        else:
            split = next(((a, b) for name, a, b in self.player.splits if name == split_name), None)
            if split is None:
                raise ControllerError("SPLIT_NOT_FOUND", f"There is no split {split_name}.", name=split_name,
                                      splits=[name for name, _, _ in self.player.splits])
            start, end = split
        layer.start, layer.duration = int(start), int(end) - int(start) + 1
        return self._layer_changed("update", layer, rebuild=False)

    # Texts: pictures drawn with a bitmap font of the game

    @staticmethod
    def text_fonts():
        return {
            "default_font": images.DEFAULT_FONT,
            "default_color": images.DEFAULT_COLOR,
            "fonts": [{"name": name, "characters": "".join(sorted(module.GLYPHS))} for name, module in images.FONTS.items()],
        }

    @staticmethod
    def _text_spec(text, font=None, color=None, base=None):
        """The {"text", "font", "color"} of a text, from base for what is None; FONT_UNKNOWN, INVALID_ARGUMENT."""
        base = base or {"text": "", "font": images.DEFAULT_FONT, "color": images.DEFAULT_COLOR}
        if font is not None and font not in images.FONTS:
            raise ControllerError("FONT_UNKNOWN", f"There is no font {font}.", font=font, fonts=list(images.FONTS))
        if color is not None and not COLOR.fullmatch(str(color).strip()):
            raise ControllerError("INVALID_ARGUMENT", f"{color} is not a color #RRGGBB.", color=color)
        return images.text_spec(base["text"] if text is None else str(text), font or base["font"],
                                base["color"] if color is None else str(color).strip())

    @staticmethod
    def _text_report(spec):
        width, height = images.FONTS[spec["font"]].size(spec["text"])
        return {"missing_characters": images.missing_characters(spec), "drawable": images.drawable(spec),
                "size": [width, height]}

    def text_check(self, text, font=None):
        """The characters the font does not have (they are not drawn) and the size of the picture, without making it."""
        return self._text_report(self._text_spec(text, font))

    def text_add(self, text, font=None, color=None, add_to_timeline=False, start=None, duration=None):
        """A new text asset (font and color #RRGGBB: the defaults when None), put in the timeline when asked."""
        spec = self._text_spec(text, font, color)
        if not images.drawable(spec):
            raise ControllerError("TEXT_NOT_DRAWABLE", f"{spec['font']} draws none of the characters of the text.",
                                  **self._text_report(spec))
        try:
            asset = self.project.add_text(spec)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("TEXT_FAILED", f"The text could not be made: {error}")
        self.assets_changed.emit(AssetsChange("text", [asset], select=asset))
        self.toast.emit(f"{bold(asset.name)} added: drag it into the timeline")
        layer = self.layer_add(asset.path, start, duration) if add_to_timeline else None
        return dict(self._text_report(spec), asset=self.asset_summary(asset), layer=layer)

    def text_update(self, path, text=None, font=None, color=None):
        """New text, font or color of a text asset; its layer keeps its place, its scale and its timing."""
        asset = self._get(path)
        if asset.kind != assets_module.TEXT:
            raise ControllerError("NOT_A_TEXT", f"{asset.name} is not a text.", path=asset.path)
        spec = self._text_spec(text, font, color, base=asset.text)
        if not images.drawable(spec):
            raise ControllerError("TEXT_NOT_DRAWABLE", f"{spec['font']} draws none of the characters of the text.",
                                  **self._text_report(spec))
        if spec != asset.text:
            self.project.set_text(asset, spec)
            self.layers_changed.emit(LayersChange("text", asset.path, assets=True))
        return dict(self._text_report(spec), asset=self.asset_summary(asset), text=dict(asset.text))

    # Custom objects and animations

    def _members(self, members):
        assets = [self._get(path) for path in members]
        refused = [asset.path for asset in assets if not self.project.groupable(asset)]
        if refused:
            raise ControllerError("NOT_GROUPABLE", "Only models of the top level of the assets go into a custom "
                                                   f"object: {', '.join(refused)}.", paths=refused)
        if not assets:
            raise ControllerError("INVALID_ARGUMENT", "A custom object needs at least one model.")
        return list(dict.fromkeys(assets))

    def custom_create(self, name, members, index=None):
        """A custom object: models of the top level drawn together as one object (head, body, studs), animated by one
        animation (an animation of a member goes to the object). index: its place in the assets (the end by default)."""
        assets = self._members(members)
        try:
            custom = self.project.create_custom(name, assets, None if index is None else int(number(index, "index")))
        except ProjectError as error:
            raise ControllerError("INVALID_NAME", str(error), name=name)
        self.assets_changed.emit(AssetsChange("custom", [custom], thumbnails=[custom], release=True, select=custom))
        self.toast.emit(f"{bold(custom.name)} created: drop an animation on it")
        return self.asset_summary(custom)

    def custom_update(self, path, members):
        """Other members for a custom object; it keeps its place, its name and its animation."""
        custom = self._get(path)
        if custom.kind != assets_module.CUSTOM:
            raise ControllerError("NOT_A_CUSTOM", f"{custom.name} is not a custom object.", path=custom.path)
        if custom.lock is not None:
            raise ControllerError("LOCKED_ASSET", f"{custom.name} is locked by the template: its members stay.",
                                  path=custom.path)
        self.project.set_members(custom, self._members(members))
        self.assets_changed.emit(AssetsChange("custom", thumbnails=[custom], release=True))
        return self.asset_summary(custom)

    def set_animation(self, target_path, animation_path=None):
        """The one animation of a custom object or an archive with an armature; None removes it."""
        project = self.project
        target = self._get(target_path)
        source = self._get(animation_path) if animation_path is not None else None
        if not project.animatable(target):
            raise ControllerError("NOT_ANIMATABLE", f"{target.name} takes no animation: only custom objects and archives "
                                                    "with an armature of the top level do.", path=target.path)
        if source is not None and source.kind != assets_module.ANIMATION:
            raise ControllerError("NOT_AN_ANIMATION", f"{source.name} is not an animation.", path=source.path)
        if project.set_animation(target, source):
            if source is not None and project.animation_of(target) is not source:
                self.assets_changed.emit(AssetsChange("animation"))
                raise ControllerError("BIND_FAILED", f"{source.name} has nothing to drive {target.name}.",
                                      path=target.path, animation=source.path)
            if source is not None:
                self.toast.emit(f"{bold(source.name)} animates {bold(target.name)}")
            else:
                self.toast.emit(f"{bold(target.name)} has no animation")
        self.assets_changed.emit(AssetsChange("animation"))
        return self.asset_summary(target)

    def animation_bind(self, animation_path, target_path):
        """The animation drives the target (in place of its animation)."""
        return self.set_animation(target_path, animation_path)

    def animation_unbind(self, animation_path, target_path=None):
        """The animation no longer drives the target (every object it drives when target_path is None)."""
        source = self._get(animation_path)
        target = self._get(target_path) if target_path is not None else None
        targets = self.project.bound_targets(source)
        if target is not None and target not in targets:
            raise ControllerError("NOT_BOUND", f"{source.name} does not animate {target.name}.", path=source.path)
        self.project.unbind(source, target)
        self.assets_changed.emit(AssetsChange("animation"))
        return {"animation": source.path, "unbound": [t.path for t in targets if target is None or t is target]}

    def set_swapped(self, swapped):
        """The swap switch of a template: its slots take the other archives of the .pck, linked at once."""
        if self.project.template is None:
            raise ControllerError("NO_TEMPLATE", "The project is not a template.")
        linked = self.project.set_swapped(bool(swapped))
        self.assets_changed.emit(AssetsChange("animation"))
        if linked:
            self.toast.emit(", ".join(f"{bold(target.name)} {html.escape(source.stem) if source else '(none)'}"
                                      for target, source in linked))
        return {"swapped": self.project.template.swapped,
                "linked": [{"target": target.path, "animation": source.path if source else None}
                           for target, source in linked]}

    def role_set(self, path, role):
        """What a top level asset or custom object is for the script of a template ("map", "gol", "bal1"...); None
        or "" removes it."""
        asset = self._get(path)
        if asset.parent is not None:
            raise ControllerError("INVALID_ARGUMENT", f"{asset.path} is in a package: its role comes from the template.",
                                  path=asset.path)
        role = str(role).strip() if role else None
        if role is not None and not re.fullmatch(r"[A-Za-z0-9_]+", role):
            raise ControllerError("INVALID_ARGUMENT", f"{role!r} is not a role (letters, digits, _).", role=role)
        if asset.role != role:
            asset.role = role
            self.project.scene.revision += 1
            self.project.touch()
        self.assets_changed.emit(AssetsChange("role"))
        return self.asset_summary(asset)

    # Squirrel scripts

    def _script(self, path):
        asset = self._get(path)
        if asset.kind != assets_module.SQUIRREL or asset.parent is not None:
            raise ControllerError("NOT_A_SCRIPT", f"{asset.name} is not a Squirrel script of the project.", path=asset.path)
        return asset

    @staticmethod
    def source_text(data):
        """The text of a script source: UTF-8, else Shift-JIS, else Latin-1."""
        for encoding in ("utf-8", "shift-jis", "latin-1"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
        return data.decode("latin-1", "replace")

    def script_get(self, path):
        """The source of a script (a .nutb is decompiled when imported), its compiler error, the file it is written to."""
        asset = self._script(path)
        compiled = squirrel.is_compiled(asset.data)
        return {
            "path": asset.path,
            "source": None if compiled else self.source_text(asset.data),
            "compiled": compiled,
            "error": asset.error,
            "source_path": asset.source_path,
            "reference": self.project.reference is asset,
        }

    def script_set_source(self, path, source):
        """New source of a script: compiled first (SCRIPT_ERROR with the message of the compiler, nothing changes),
        then kept and written to the file it was imported from, if any (as source for a .nut, compiled for a .nutb).
        Without the compiler (not Windows), it is kept in the project only, with a warning."""
        asset = self._script(path)
        if squirrel.is_compiled(asset.data):
            raise ControllerError("SCRIPT_READ_ONLY", f"{asset.name} could not be decompiled: it cannot be edited.",
                                  path=asset.path)
        data = source.encode("utf-8") if isinstance(source, str) else bytes(source)
        warning = None
        try:
            self.project.write_script(asset, data)
        except squirrel.SquirrelUnavailable as error:
            warning = f"{error}\nThe changes are kept in the project only."
            asset.data = data
            self.project.touch()
        except squirrel.SquirrelError as error:
            raise ControllerError("SCRIPT_ERROR", f"{asset.name} does not compile:\n\n{error}", path=asset.path,
                                  error=str(error))
        except OSError as error:
            raise ControllerError("WRITE_FAILED", f"{asset.source_path} could not be written: {error}",
                                  path=asset.source_path)
        self.assets_changed.emit(AssetsChange("script"))
        return {"path": asset.path, "written": asset.source_path if warning is None else None, "warning": warning}

    def _convert_script(self, path, compile_, overwrite):
        asset = self._script(path)
        if not squirrel.available():
            code = "UNSUPPORTED_PLATFORM" if sys.platform != "win32" else "TOOLS_MISSING"
            raise ControllerError(code, "Squirrel scripts are converted by the Windows tools of tools/, which are not "
                                        "available here.")
        if compile_:
            try:
                squirrel.compile(asset.data, asset.name)
            except squirrel.SquirrelError as error:
                raise ControllerError("SCRIPT_ERROR", f"{asset.name} could not be compiled:\n\n{error}",
                                      path=asset.path, error=str(error))
        project = self.project
        name = asset.stem + (".nutb" if compile_ else ".nut")
        # The asset keeps the source text either way, a .nutb is compiled again when it is written
        data = asset.data
        existing = next((a for a in project.items if a.name.lower() == name.lower()), None)
        allowed, rule = project.import_rule(name)
        if rule is not None and existing is None:
            # A template holds one script: the converted one takes its place
            existing = project.holder(rule)
        elif not allowed:
            raise ControllerError("NOT_TAKEN", f"{name} cannot be imported in this project.", name=name)
        if existing is not None and existing is not asset and not overwrite:
            raise ControllerError("ASSET_EXISTS", f"{name} already exists: replace it (overwrite).", name=name,
                                  path=existing.path)
        removed = []
        try:
            if existing is not None:
                removed = [existing]
                added, _ = project.replace(existing, name, data)
            else:
                added = project.add(name, data)
        except ProjectError as error:
            raise ControllerError("LOCKED_ASSET", str(error), path=existing.path if existing else None)
        project.check_script(added)
        self.assets_changed.emit(AssetsChange("convert", [added], removed, select=added))
        self.toast.emit(f"{bold(name)} added to the assets")
        return self.asset_summary(added)

    def script_compile(self, path, overwrite=False):
        """A .nutb asset made from the script, compiled when written (overwrite: in place of an asset of that name)."""
        return self._convert_script(path, True, overwrite)

    def script_decompile(self, path, overwrite=False):
        """A .nut asset made from the script: its source text."""
        return self._convert_script(path, False, overwrite)

    # Archive editing: the files of an archive asset read and changed through the editing library (edit/)

    def _archive(self, path, write=False):
        """(asset, bytes) of an archive asset; NOT_AN_ARCHIVE otherwise, LOCKED_ASSET for a write the template refuses."""
        asset = self._get(path)
        data = asset.packed() if asset.is_package else asset.data
        if asset.kind == assets_module.CUSTOM or not isinstance(data, (bytes, bytearray)) \
                or not assets_module.is_archive(data):
            raise ControllerError("NOT_AN_ARCHIVE", f"{asset.name} is not a Level-5 archive.", path=asset.path,
                                  kind=asset.kind)
        if write and not self.project.can_replace(asset):
            raise ControllerError("LOCKED_ASSET", f"{asset.name} cannot be changed: {self.project.lock_text(asset)}",
                                  path=asset.path)
        return asset, bytes(data)

    def _open_archive(self, path, write=False, compression=None, best_pixel_format=None):
        """(asset, edit.ArchiveEdit) with the export options of the preferences, or those given."""
        import edit
        asset, data = self._archive(path, write)
        compression = compression or self.preferences.compression
        if compression not in edit.COMPRESSIONS:
            raise ControllerError("INVALID_ARGUMENT", f"compression is one of {', '.join(edit.COMPRESSIONS)}.",
                                  parameter="compression")
        best = self.preferences.best_pixel_format if best_pixel_format is None else bool(best_pixel_format)
        try:
            return asset, edit.ArchiveEdit(data, asset.name, self.project.engine_id, compression, best)
        except Exception as error:
            raise ControllerError("READ_FAILED", f"{asset.name} could not be opened: {error}", path=asset.path)

    def archive_transaction(self, path, work, commit=True, render=False, frame=None, width=400, height=240,
                            label="edited", compression=None, best_pixel_format=None):
        """Runs work(archive) on an edit.ArchiveEdit of the asset, validates it and, when commit and something changed
        without a validation error, puts the archive packed again in place of the asset (same name: the bindings,
        custom objects, layer, lock and role stay) and keeps the bytes before for asset_undo.

        Returns {asset, changed, validation, committed, undo_depth, result (what work returned)} and png (bytes of
        render_frame) when render. VALIDATION_FAILED when commit is asked and validate finds errors; an EditError of
        work is EDIT_FAILED. compression / best_pixel_format: the export options (the preferences by default); each
        entry of changed says the compression (and pixel_format) a file was written with."""
        import edit
        asset, archive = self._open_archive(path, commit, compression, best_pixel_format)
        try:
            outcome = work(archive)
        except edit.EditError as error:
            raise ControllerError("EDIT_FAILED", str(error), path=asset.path)
        return self._finish_edit(asset, archive, commit, render, frame, width, height, label, {"result": outcome})

    def _finish_edit(self, asset, archive, commit, render, frame, width, height, label, extra):
        import edit
        changed = archive.changes()
        validation = edit.validate(archive) if changed else {"errors": [], "warnings": []}
        result = {"asset": asset.path, "changed": changed, "validation": validation, "committed": False,
                  "compression": archive.compression, "best_pixel_format": archive.best_pixel_format}
        result.update(extra)
        if commit and changed:
            if validation["errors"]:
                raise ControllerError("VALIDATION_FAILED", f"{asset.name} was not changed: "
                                      + "; ".join(validation["errors"][:5]), path=asset.path, **result)
            before = asset.packed() if asset.is_package else bytes(asset.data)
            record = self._edits.get(asset) or {"original": before, "undo": []}
            new, lost = self._replace(asset, asset.name, archive.pack(), asset.source_path,
                                      lambda new: f"{bold(new.name)} {label}")
            record["undo"].append(before)
            self._edits[new] = record
            result.update(asset=new.path, committed=True, lost=lost)
        elif commit:
            result["note"] = "No file changed: a decoded object changes nothing until it is saved (archive.save(obj))."
        record = self._edits.get(self.find(result["asset"], strict=True))
        result["undo_depth"] = len(record["undo"]) if record else 0
        if render:
            try:
                result["png"] = self.render_frame(frame, width, height)
            except ControllerError as error:
                result["render_error"] = error.message
        return result

    def archive_edit(self, path, script, commit=True, render=False, frame=None, width=400, height=240,
                     compression=None, best_pixel_format=None):
        """Runs a Python script on the archive of an asset: archive (edit.ArchiveEdit), np (numpy) and edit (the
        editing library) are in its namespace, its prints are returned (stdout, cut to STDOUT_LIMIT characters). Then
        archive_transaction: validate, and with commit, the archive takes the place of the asset (undoable).

        SCRIPTS_DISABLED when the allow_scripts preference is off, SCRIPT_ERROR (details: error, traceback, stdout)
        when the script raises, VALIDATION_FAILED, LOCKED_ASSET, NOT_AN_ARCHIVE. compression / best_pixel_format
        override the preferences for this edit (archive.compression / archive.best_pixel_format in the script)."""
        import contextlib
        import numpy
        import edit
        if not self.preferences.allow_scripts:
            raise ControllerError("SCRIPTS_DISABLED", "Scripts are turned off (preference allow_scripts, Options > "
                                                      "MCP server > Allow scripts).")
        if not isinstance(script, str) or not script.strip():
            raise ControllerError("INVALID_ARGUMENT", "The script is empty.", parameter="script")
        asset, archive = self._open_archive(path, commit, compression, best_pixel_format)
        try:
            code = compile(script, "<script>", "exec")
        except SyntaxError as error:
            raise ControllerError("SCRIPT_ERROR", f"The script does not compile: {error}", path=asset.path,
                                  error=str(error), traceback=traceback.format_exception_only(error), stdout="")
        output = io.StringIO()
        namespace = {"archive": archive, "np": numpy, "edit": edit, "__name__": "__archive_edit__"}
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                exec(code, namespace)
        except (Exception, SystemExit) as error:
            # The frames of the script and below, not this method's
            lines = traceback.format_exception(type(error), error, error.__traceback__.tb_next)
            raise ControllerError("SCRIPT_ERROR", f"The script failed: {type(error).__name__}: {error}",
                                  path=asset.path, error=f"{type(error).__name__}: {error}",
                                  traceback="".join(lines)[-6000:], stdout=_cut(output.getvalue()))
        return self._finish_edit(asset, archive, commit, render, frame, width, height, "edited",
                                 {"stdout": _cut(output.getvalue())})

    def _record(self, path):
        asset = self._get(path)
        record = self._edits.get(asset)
        if record is None:
            raise ControllerError("NOTHING_TO_UNDO", f"{asset.name} was not edited since the project was opened.",
                                  path=asset.path)
        return asset, record

    def asset_undo(self, path):
        """Puts back the archive as it was before its last committed edit (archive_edit, texture_set...)."""
        asset, record = self._record(path)
        if not record["undo"]:
            raise ControllerError("NOTHING_TO_UNDO", f"{asset.name} has no edit left to undo.", path=asset.path)
        self._archive(path, write=True)
        data = record["undo"].pop()
        new, lost = self._replace(asset, asset.name, data, asset.source_path,
                                  lambda new: f"{bold(new.name)}: edit undone", keep_edits=True)
        return {"asset": self.asset_summary(new), "undo_depth": len(record["undo"]),
                "original": data == record["original"], "lost": lost}

    def asset_restore_original(self, path):
        """Puts back the archive as it was before its first edit since the project was opened (undoable)."""
        asset, record = self._record(path)
        _, current = self._archive(path, write=True)
        if current == record["original"]:
            return {"asset": self.asset_summary(asset), "undo_depth": len(record["undo"]), "original": True,
                    "lost": []}
        record["undo"].append(current)
        new, lost = self._replace(asset, asset.name, record["original"], asset.source_path,
                                  lambda new: f"{bold(new.name)} restored", keep_edits=True)
        return {"asset": self.asset_summary(new), "undo_depth": len(record["undo"]), "original": True, "lost": lost}

    def archive_list_files(self, path):
        import edit
        asset, archive = self._open_archive(path)
        files = edit.list_files(archive)
        return {"asset": asset.path, "count": len(files), "files": files}

    def archive_summary(self, path):
        import edit
        asset, archive = self._open_archive(path)
        return dict(edit.summary(archive), asset=asset.path)

    def archive_read_file(self, path, file, format="summary", max_items=200):
        """A file of an archive: its decoded summary, its decoded content as JSON (arrays cut to max_items rows), its
        bytes in base64, or a texture as PNG ({"png": bytes, ...})."""
        import base64
        import edit
        asset, archive = self._open_archive(path)
        if file not in archive.files:
            raise ControllerError("FILE_NOT_FOUND", f"{asset.name} has no file {file}.", path=asset.path, file=file,
                                  files=archive.names())
        data = archive.raw(file)
        base = {"asset": asset.path, "file": file, "size": len(data), "format": edit.file_format(file)}
        if format == "base64":
            return dict(base, data_base64=base64.b64encode(data).decode("ascii"))
        try:
            obj = archive.decode(file)
            if format == "png":
                if not isinstance(obj, edit.Texture):
                    raise ControllerError("INVALID_ARGUMENT", f"{file} is not a texture: png is for .xi files.",
                                          file=file)
                return dict(base, png=obj.to_png(), **obj.summary())
            if obj is None:
                return dict(base, decoded=None, note="Kept as bytes by the library: read it with format base64.")
            if isinstance(obj, dict):
                return dict(base, decoded=obj)
            if format == "json":
                if isinstance(obj, edit.Mesh):
                    decoded = obj.to_json(max_items)
                elif isinstance(obj, edit.Animation):
                    decoded = obj.to_json(archive.name_of)
                elif isinstance(obj, edit.Res):
                    decoded = {"tables": obj.tables, "render_library": obj.library}
                else:
                    decoded = obj.to_json()
            else:
                decoded = obj.summary()
        except edit.EditError as error:
            raise ControllerError("EDIT_FAILED", str(error), path=asset.path, file=file)
        return dict(base, decoded=jsonable(decoded))

    def texture_get(self, path, texture):
        """(PNG bytes, summary) of a texture of an archive (by file, name or index)."""
        import edit
        asset, archive = self._open_archive(path)
        try:
            found = archive.texture(_key(texture))
            return found.to_png(), dict(found.summary(), asset=asset.path)
        except edit.EditError as error:
            raise ControllerError("EDIT_FAILED", str(error), path=asset.path)

    def texture_set(self, path, texture, png, pixel_format=None, commit=True, render=False, best_pixel_format=None,
                    compression=None):
        """Paints a texture of an archive with a picture (PNG bytes), written in pixel_format when given, else in the
        best pixel format or its own (best_pixel_format, the preference by default); through archive_transaction
        (validated, undoable)."""
        def work(archive):
            found = archive.texture(_key(texture))
            try:
                found.set_png(png)
            except Exception as error:
                raise ControllerError("INVALID_ARGUMENT", f"The picture cannot be read: {error}", parameter="png")
            archive.save_texture(found, pixel_format)
            return found.summary()
        return self.archive_transaction(path, work, commit, render, label="texture changed", compression=compression,
                                        best_pixel_format=best_pixel_format)

    def mesh_summary(self, path, mesh=None):
        """The meshes of an archive (summaries), or one mesh in detail (by file, name or index)."""
        import edit
        asset, archive = self._open_archive(path)
        try:
            if mesh is None:
                return {"asset": asset.path, "meshes": [found.summary() for found in archive.meshes()]}
            found = archive.mesh(_key(mesh))
        except edit.EditError as error:
            raise ControllerError("EDIT_FAILED", str(error), path=asset.path)
        data = dict(found.summary(), asset=asset.path)
        data["used_bones"] = [found.bone_names[index] for index in found.used_bones()]
        data["material_detail"] = jsonable(archive.material(found.material).summary()) \
            if found.material in archive.material_names() else None
        return data

    # Structural edits: meshes, textures and materials added, renamed or removed with RES.bin (archive_transaction)

    def mesh_duplicate(self, path, mesh, name, material=None, commit=True, render=False):
        """Adds a copy of a mesh of an archive (by file, name or index) under a new name, with its material or
        another one of the archive (ArchiveEdit.duplicate_mesh: a new .prm and MESH_NAME entry); validated and
        undoable like archive_edit. result: the summary of the new mesh."""
        return self.archive_transaction(
            path, lambda archive: archive.duplicate_mesh(_key(mesh), name, material).summary(), commit, render,
            label="mesh added")

    def mesh_rename(self, path, mesh, name, commit=True, render=False):
        """Renames a mesh of an archive: its .prm, RES.bin and the outlines and animations naming it
        (ArchiveEdit.rename_mesh)."""
        return self.archive_transaction(
            path, lambda archive: archive.rename_mesh(_key(mesh), name).summary(), commit, render,
            label="mesh renamed")

    def mesh_remove(self, path, mesh, commit=True, render=False):
        """Removes a mesh of an archive: its .prm (the next ones numbered again) and its RES.bin entry
        (ArchiveEdit.remove_mesh)."""
        return self.archive_transaction(path, lambda archive: archive.remove_mesh(_key(mesh)), commit, render,
                                        label="mesh removed")

    def texture_add(self, path, name, png, material=None, slot=None, mode="TEXTURE_2D", sampler=None,
                    pixel_format=None, commit=True, render=False, best_pixel_format=None, compression=None):
        """Adds a texture to an archive from a picture (PNG bytes): a new .xi and TEXTURE_DATA entry with its sampler
        ({wrap_s, wrap_t, mag_filter, min_filter, mip_filter}), bound to a texture unit of material when given
        (ArchiveEdit.add_texture). result: the summary of the texture and the units of the material."""
        def work(archive):
            texture = archive.add_texture(name, bytes(png), material, slot, mode, sampler or None, pixel_format)
            result = texture.summary()
            if material is not None:
                result["units"] = archive.res.texture_units(material)
            return result
        return self.archive_transaction(path, work, commit, render, label="texture added", compression=compression,
                                        best_pixel_format=best_pixel_format)

    def material_duplicate(self, path, material, name, commit=True, render=False):
        """Adds a copy of a material of an archive under a new name: its .atr, .mtr, RES.bin entries and texture
        projections (ArchiveEdit.duplicate_material). result: the summary of the new material."""
        return self.archive_transaction(
            path, lambda archive: archive.duplicate_material(_key(material), name).summary(), commit, render,
            label="material added")

    def material_assign(self, path, mesh, material, commit=True, render=False):
        """Gives a mesh of an archive another material of the archive (ArchiveEdit.assign_material)."""
        return self.archive_transaction(
            path, lambda archive: archive.assign_material(_key(mesh), material).summary(), commit, render,
            label="material assigned")

    # Render introspection: what StudioRender draws with (core/render_info.py), read only

    def _render_engines(self, engine_id=None):
        """(engine id, the studio_eleven engines a lookup tries in order): the engine given (or the project's), or
        the two of a composite engine. ENGINE_UNKNOWN / ENGINE_NOT_INSTALLED otherwise."""
        engine_id = engine_id or self.project.engine_id
        if engine_id not in eleven.engine_ids() and engine_id not in eleven.COMPOSITE_ENGINES:
            raise ControllerError("ENGINE_UNKNOWN", f"There is no engine {engine_id}.", engine=engine_id)
        try:
            eleven.ensure_game(engine_id)
        except eleven.EngineUnavailable as error:
            raise ControllerError("ENGINE_NOT_INSTALLED", str(error), engine=engine_id)
        return engine_id, list(eleven.engine_parts(engine_id))

    def _engine_lookup(self, engine_id, find):
        """find(part) on each engine of engine_id until one has the resource; the result gets "engine"."""
        from core import render_info
        engine_id, parts = self._render_engines(engine_id)
        missing = None
        for part in parts:
            try:
                return dict(find(part), engine=part)
            except render_info.InfoError as error:
                missing = missing or error
        raise ControllerError(missing.code, missing.message, **missing.details)

    def render_engine_resources(self, engine_id=None):
        """The render data of an installed engine (the project's by default); a composite engine gives its parts."""
        from core import render_info
        engine_id, parts = self._render_engines(engine_id)
        if len(parts) == 1:
            return render_info.engine_resources(engine_id)
        return {"engine": engine_id, "composite": True, "parts": [render_info.engine_resources(part) for part in parts]}

    def render_default_get(self, engine_id=None, name=None, hash=None):
        """A render default of an engine by name ("#FIX_TON_12_SIL") or by render program hash (int or "0x...")."""
        from core import render_info
        if (name is None) == (hash is None):
            raise ControllerError("INVALID_ARGUMENT", "Give either name or hash.")
        program_hash = None
        if hash is not None:
            try:
                program_hash = int(hash, 16) if isinstance(hash, str) else int(hash)
            except ValueError:
                raise ControllerError("INVALID_ARGUMENT", f"{hash!r} is not a hash (0x1234ABCD).", parameter="hash")
        return self._engine_lookup(engine_id, lambda part: render_info.render_default(part, name, program_hash))

    def _archive_resource(self, path, file, read):
        """read(archive) on an archive asset, an EditError (no such file) as FILE_NOT_FOUND."""
        import edit
        from core import render_info
        asset, archive = self._open_archive(path)
        try:
            return dict(read(archive), asset=asset.path)
        except edit.EditError as error:
            raise ControllerError("FILE_NOT_FOUND", str(error), path=asset.path, file=file)
        except render_info.InfoError as error:
            raise ControllerError(error.code, error.message, path=asset.path, **error.details)
        except ControllerError:
            raise
        except Exception as error:
            raise ControllerError("READ_FAILED", f"{asset.name}: {file} could not be read: {error}", path=asset.path,
                                  file=file)

    @staticmethod
    def _resource_source(name, asset_path, file):
        if asset_path is None and name is None:
            raise ControllerError("INVALID_ARGUMENT", "Give name (a resource of the engine) or asset_path and file "
                                                      "(a file of an archive).")
        if asset_path is not None and file is None:
            raise ControllerError("INVALID_ARGUMENT", "With asset_path, give file.", parameter="file")

    def render_combiner_get(self, engine_id=None, name=None, asset_path=None, file=None):
        """A combiner of an engine (name) or of the render library of an archive (asset_path + file, a .cmb by
        file, name or index): its stages, the program built from them and its GLSL."""
        from core import render_info
        self._resource_source(name, asset_path, file)
        if asset_path is None:
            return self._engine_lookup(engine_id, lambda part: render_info.engine_combiner(part, name))

        def read(archive):
            combiner = archive.combiner(_key(file))
            return render_info.combiner(list(combiner.stages), combiner.name, f"archive file {combiner.file}")
        return self._archive_resource(asset_path, file, read)

    def render_atr_get(self, engine_id=None, name=None, asset_path=None, file=None):
        """An ATR render state: a preset of an engine (name) or the .atr of an archive (asset_path + file: the .atr
        file or the name of its material), decoded and resolved as the draw uses it."""
        from core import render_info
        self._resource_source(name, asset_path, file)
        if asset_path is None:
            return self._engine_lookup(engine_id, lambda part: render_info.engine_atr(part, name))

        def read(archive):
            atr_file = file
            if not str(file).lower().endswith(".atr"):
                material = archive.material(_key(file))
                if material.atr_file is None:
                    raise render_info.InfoError("FILE_NOT_FOUND", f"The material {material.name} has no .atr.",
                                                file=file)
                atr_file = material.atr_file
            part = eleven.engine_parts(engine_id or self.project.engine_id)[0]
            version = eleven.engines().get_engine(part).file_version
            data = render_info.archive_atr(archive.raw(atr_file), atr_file, version)
            data["materials"] = [name for name in archive.material_names()
                                 if archive.material(name).atr_file == atr_file]
            return data
        return self._archive_resource(asset_path, file, read)

    def render_lut_get(self, engine_id=None, name=None, asset_path=None, file=None, values=True):
        """A lighting table of an engine (name) or of the render library of an archive (asset_path + file)."""
        from core import render_info
        self._resource_source(name, asset_path, file)
        if asset_path is None:
            return self._engine_lookup(engine_id, lambda part: render_info.engine_lut(part, name, values))

        def read(archive):
            table = archive.lut(_key(file))
            return render_info.lut(table.lut, table.name, f"archive file {table.file}", values)
        return self._archive_resource(asset_path, file, read)

    def render_gls_get(self, name, engine_id=None):
        """A shipped GLSL source of an engine: VTX000, FRG001, GEO000..."""
        from core import render_info
        return self._engine_lookup(engine_id, lambda part: render_info.gls(part, name))

    def render_vertex_program_get(self, engine_id=None, name=None, asset_path=None, shdc=None, program_index=0):
        """A vertex program: of an engine (name), or of an archive: a vertex shader binary (asset_path + shdc, the
        SHDnnn.shdc by file or index, and program_index) or a vertex program of its render library (asset_path +
        name: its binary and program are looked up)."""
        from core import render_info
        if asset_path is None:
            if name is None:
                raise ControllerError("INVALID_ARGUMENT", "Give name, or asset_path with shdc or name.")
            return self._engine_lookup(engine_id, lambda part: render_info.engine_vertex_program(part, name))
        if (shdc is None) == (name is None):
            raise ControllerError("INVALID_ARGUMENT", "With asset_path, give either shdc or name.")

        def read(archive):
            index = int(program_index)
            binary = shdc
            if name is not None:
                vertex_binary = eleven.vertex_binary()
                programs = archive.res.library.get("vertex_programs", [])
                entry = next((item for item in programs if item["name"] == name), None)
                if entry is None:
                    raise render_info.InfoError("RESOURCE_NOT_FOUND", f"{archive.name} has no vertex program {name}.",
                                                name=name, available=[item["name"] for item in programs])
                binary = f"SHD{vertex_binary.get_binary_index(entry['data']):03d}.shdc"
                index = vertex_binary.get_program_index(entry["data"])
            found = archive.shader(_key(binary))
            data = render_info.shader_binary(archive.raw(found.file), found.file, index)
            if name is not None:
                data["name"] = name
            return data
        return self._archive_resource(asset_path, shdc or name, read)

    def _asset_mesh(self, path, mesh):
        """(asset, model part, mesh, drawing engine) of a mesh of a model asset, by name or index (in the order of
        mesh_summary, over the archives of the model)."""
        asset = self._get(path)
        if asset.model is None:
            raise ControllerError("NOT_A_MODEL", f"{asset.name} has no meshes (a {asset.kind}).", path=asset.path,
                                  kind=asset.kind)
        meshes = [(part, each) for part in asset.model.walk() for each in part.meshes]
        key = _key(mesh)
        if isinstance(key, int):
            if not 0 <= key < len(meshes):
                raise ControllerError("MESH_NOT_FOUND", f"{asset.name} has {len(meshes)} meshes, no index {key}.",
                                      path=asset.path, meshes=[each.name for _, each in meshes])
            part, found = meshes[key]
        else:
            match = [item for item in meshes if item[1].name == key]
            if not match:
                raise ControllerError("MESH_NOT_FOUND", f"{asset.name} has no mesh {mesh!r}.", path=asset.path,
                                      meshes=[each.name for _, each in meshes])
            part, found = match[0]
        entry = next((each for each in self.project.scene.entries if each.owner is asset and each.model is part), None)
        if entry is not None:
            engine_id = entry.engine_id
        else:
            engine_id = eleven.drawing_engine(getattr(asset, "engine", None) or self.project.engine_id, part)
        return asset, part, found, engine_id

    def render_material_inspect(self, path, mesh, lighting=None, compile=True, sources=True):
        """Everything the renderer decides to draw a mesh (renderer.MaterialBinding): the drawing engine, the render
        program (the archive's library or an engine render default), the combiner program and GLSL, textures and
        samplers, palette, lighting, LUTs, render state, shader options and the final vertex and fragment sources.
        compile: compile them in the context without a window as the renderer does (the vertex stage of an archive
        falls back on StudioRender's when it does not compile). lighting: as the player draws when None."""
        from core import render_info
        asset, part, found, engine_id = self._asset_mesh(path, mesh)
        lit = self.lighting if lighting is None else bool(lighting)
        try:
            data, binding, options = render_info.material_binding(engine_id, part, found, lit)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("READ_FAILED", f"{asset.name}: the material of {found.name} could not be resolved: "
                                                 f"{error}", path=asset.path)
        data = dict(data, asset=asset.path, archive=part.name, project_engine=self.project.engine_id)
        if compile and data["vertex_source"] is not None:
            data["compile"] = self._compile_sources(data["vertex_source"], data["fragment_source"], data["vertex_kind"],
                                                    options)
        if not sources:
            for key in ("vertex_source", "fragment_source"):
                if data[key] is not None:
                    data[key] = f"({len(data[key])} characters, sources=true to read them)"
        return jsonable(data)

    def _compile_sources(self, vertex, fragment, kind, options):
        """{ok, vertex_used, errors} of compiling the sources of a mesh as renderer.Renderer.program does."""
        stages = [(kind, vertex)]
        if kind == "archive":
            stages.append(("studio_render", eleven.shaders().vertex_source(options)))
        errors = []
        ctx = self.offscreen().ctx
        with ctx:
            for name, stage in stages:
                try:
                    program = ctx.program(vertex_shader="#version 330 core\n" + stage,
                                          fragment_shader="#version 330 core\n" + fragment)
                    program.release()
                    return {"ok": True, "vertex_used": name, "errors": errors}
                except Exception as error:
                    errors.append({"vertex": name, "error": str(error).strip()})
        return {"ok": False, "vertex_used": None, "errors": errors}

    def render_lighting_get(self):
        """The lighting the player draws with: the switch (player_set_display), the light StudioRender puts in every
        scene, and the scene ambient of each engine of the project."""
        engine_id, parts = self._render_engines(self.project.engine_id)
        return {"lighting": self.lighting, "outlines": self.outlines,
                "lights": [eleven.lighting().default_light()],
                "scene_ambient": {part: eleven.engines().get_scene_ambient(part) for part in parts},
                "engine": engine_id,
                "note": "The light and the scene ambients are fixed by StudioRender; player_set_display(lighting=...) "
                        "switches the fragment lighting on or off."}

    # Exports of files: the files of an archive, textures, cameras and animations as JSON, packages for the game

    @staticmethod
    def _export_target(dest, name, overwrite):
        """(absolute path, temporary) of the file an export writes: dest is a file, an existing folder (the file is
        named name) or None (a new temporary folder). FILE_EXISTS / INVALID_ARGUMENT (no such folder)."""
        temporary = dest is None
        if temporary:
            dest = tempfile.mkdtemp(prefix="studio_render_export_")
        if os.path.isdir(dest):
            dest = os.path.join(dest, name)
        dest = os.path.abspath(dest)
        if not os.path.isdir(os.path.dirname(dest)):
            raise ControllerError("INVALID_ARGUMENT", f"The folder of {dest} does not exist.", path=dest)
        if os.path.exists(dest) and not overwrite:
            raise ControllerError("FILE_EXISTS", f"{dest} already exists.", path=dest)
        return dest, temporary

    @staticmethod
    def _export_folder(dest_dir, prefix="studio_render_export_"):
        """(absolute folder, temporary): dest_dir (made when missing, its parent must exist) or a new temporary one."""
        if dest_dir is None:
            return tempfile.mkdtemp(prefix=prefix), True
        folder = os.path.abspath(dest_dir)
        if not os.path.isdir(folder):
            if not os.path.isdir(os.path.dirname(folder)):
                raise ControllerError("INVALID_ARGUMENT", f"The folder of {folder} does not exist.", path=folder)
            os.makedirs(folder)
        return folder, False

    @staticmethod
    def _write(path, data):
        try:
            with open(path, "wb") as stream:
                stream.write(data)
        except OSError as error:
            raise ControllerError("EXPORT_FAILED", f"{path} could not be written: {error}", path=path)

    def archive_export_file(self, path, file, dest=None, overwrite=False):
        """Writes one file of an archive as it is stored in it (.prm, .xi, .mtr, .mtn2...)."""
        asset, archive = self._open_archive(path)
        if file not in archive.files:
            raise ControllerError("FILE_NOT_FOUND", f"{asset.name} has no file {file}.", path=asset.path, file=file,
                                  files=archive.names())
        data = archive.raw(file)
        target, temporary = self._export_target(dest, file, overwrite)
        self._write(target, data)
        return {"asset": asset.path, "file": file, "path": target, "size": len(data), "temporary": temporary}

    def archive_extract(self, path, dest_dir=None, overwrite=False):
        """Writes every file of an archive, as stored, into a folder (a new temporary one by default)."""
        asset, archive = self._open_archive(path)
        files = archive.files
        folder, temporary = self._export_folder(dest_dir)
        existing = [os.path.join(folder, name) for name in files if os.path.exists(os.path.join(folder, name))]
        if existing and not overwrite:
            raise ControllerError("FILE_EXISTS", f"{existing[0]} already exists.", path=existing[0], files=existing)
        for name, data in files.items():
            self._write(os.path.join(folder, name), data)
        return {"asset": asset.path, "folder": folder, "temporary": temporary, "count": len(files),
                "files": [{"file": name, "size": len(data)} for name, data in files.items()]}

    def texture_export(self, path, texture=None, dest=None, overwrite=False):
        """Writes a texture of an archive (by file, name or index; the first by default) as a PNG, decoded to RGBA."""
        png, summary = self.texture_get(path, 0 if texture is None else texture)
        label = summary.get("name") or os.path.splitext(summary.get("file") or "texture")[0]
        name = export_module.file_name(f"{self._get(path).stem}_{label}", "texture") + ".png"
        target, temporary = self._export_target(dest, name, overwrite)
        if not target.lower().endswith(".png"):
            raise ControllerError("INVALID_ARGUMENT", f"{target} is not a .png file.", path=target)
        self._write(target, png)
        return dict(summary, path=target, size=len(png), temporary=temporary)

    def _json_export(self, path, dest, overwrite, suffix, build):
        import json
        import edit
        asset, archive = self._open_archive(path)
        try:
            document = build(asset, archive)
        except edit.EditError as error:
            raise ControllerError("EDIT_FAILED", str(error), path=asset.path)
        name = export_module.file_name(f"{asset.stem}_{suffix}", suffix) + ".json"
        target, temporary = self._export_target(dest, name, overwrite)
        document = dict({"asset": asset.path}, **jsonable(document))
        data = json.dumps(document, indent=1, ensure_ascii=False).encode("utf-8")
        self._write(target, data)
        return document, {"asset": asset.path, "path": target, "size": len(data), "temporary": temporary}

    def camera_export(self, path, dest=None, overwrite=False):
        """Writes the cameras of an archive, decoded (keys of location, aim, focal_length, roll), as JSON."""
        def build(asset, archive):
            cameras = archive.cameras()
            if not cameras:
                raise ControllerError("NOT_EXPORTABLE", f"{asset.name} has no camera.", path=asset.path)
            return {"camera_order": archive.camera_order(), "cameras": [camera.to_json() for camera in cameras]}
        document, result = self._json_export(path, dest, overwrite, "camera", build)
        return dict(result, cameras=len(document["cameras"]))

    def animation_export(self, path, dest=None, overwrite=False):
        """Writes the animations of an archive, decoded (tracks, nodes, keys), and their splits as JSON."""
        def build(asset, archive):
            animations = archive.animations()
            if not animations:
                raise ControllerError("NOT_EXPORTABLE", f"{asset.name} has no animation.", path=asset.path)
            return {"animations": [animation.to_json(archive.name_of) for animation in animations],
                    "splits": [split.to_json() for split in archive.splits()]}
        document, result = self._json_export(path, dest, overwrite, "animation", build)
        return dict(result, animations=len(document["animations"]), splits=len(document["splits"]))

    def modified_assets(self):
        """The archives changed through the editing library (archive_edit, texture_set...) since the project was
        opened and still different from their original."""
        return [asset for asset, record in self._edits.items()
                if asset.data != record["original"] and self.project.find(asset.path) is asset]

    def asset_export_many(self, paths=None, kind=None, all=False, dest_dir=None, only_modified=False, format=None,
                          overwrite=False):
        """Exports several assets into one folder (a new temporary one by default), keeping their names: natively
        (format None) or converted (format dae / fbx / obj / png). The assets: paths, every asset of a kind (the
        archives of the packages included), or all (the top level assets natively, every convertible asset
        converted); only_modified keeps those edited since the project was opened (a package: when one of its
        archives was). An asset that cannot be exported is skipped with its reason."""
        if sum(bool(each) for each in (paths, kind, all)) != 1:
            raise ControllerError("INVALID_ARGUMENT", "Give one of paths, kind or all.")
        if paths:
            chosen = [self._get(path) for path in paths]
        else:
            walked = list(self.project.walk()) if format is not None or kind is not None else list(self.project.items)
            chosen = [asset for asset in walked if kind is None or asset.kind == kind]
        if only_modified:
            modified = self.modified_assets()
            chosen = [asset for asset in chosen
                      if asset in modified or any(child in modified for child in asset.children)]
        folder, temporary = self._export_folder(dest_dir)
        exported, skipped = [], []
        for asset in chosen:
            try:
                if format is None:
                    exported.append(dict(self.export_asset_native(asset.path, folder, overwrite), asset=asset.path))
                else:
                    if not export_module.asset_formats(asset):
                        raise ControllerError("NOT_EXPORTABLE", f"{asset.name} has nothing to convert.")
                    exported.append(self.export_asset(asset.path, folder, format=format, overwrite=overwrite))
            except ControllerError as error:
                if error.code == "FILE_EXISTS":
                    raise
                skipped.append({"asset": asset.path, "code": error.code, "reason": error.message})
        return {"folder": folder, "temporary": temporary, "format": format or "native", "count": len(exported),
                "exported": exported, "skipped": skipped}

    def project_export_package(self, dest_dir=None, overwrite=False):
        """Writes the game files of the modified archives (an edited archive of a package: the package packed
        again), ready to copy over the same files of a game dump, plus manifest.json: for each file its SHA-256
        before (as imported into the project) and after, and the files changed inside each archive."""
        import hashlib
        import json

        def sha(data):
            return hashlib.sha256(data).hexdigest()

        def changed_files(before, after):
            old, new = eleven.xpck().open_file(before), eleven.xpck().open_file(after)
            return sorted(name for name in set(old) | set(new) if old.get(name) != new.get(name))

        modified = self.modified_assets()
        if not modified:
            raise ControllerError("NOTHING_MODIFIED", "No archive was edited since the project was opened "
                                                      "(archive_edit, texture_set...).")
        tops = []
        for asset in modified:
            top = asset.parent or asset
            if top not in tops:
                tops.append(top)
        folder, temporary = self._export_folder(dest_dir, "studio_render_package_")
        manifest_path = os.path.join(folder, "manifest.json")
        targets = [os.path.join(folder, top.name) for top in tops] + [manifest_path]
        existing = [target for target in targets if os.path.exists(target)]
        if existing and not overwrite:
            raise ControllerError("FILE_EXISTS", f"{existing[0]} already exists.", path=existing[0], files=existing)
        entries = []
        for top in tops:
            after = bytes(top.packed())
            if top.is_package:
                before = bytes(top.data) if isinstance(top.data, (bytes, bytearray)) and top.data else None
                archives = []
                for child in top.children:
                    if child in modified:
                        original = self._edits[child]["original"]
                        archives.append({"file": child.name, "sha256_before": sha(original),
                                         "sha256_after": sha(child.data),
                                         "changed_files": changed_files(original, child.data)})
            else:
                before = self._edits[top]["original"]
                archives = [{"file": top.name, "sha256_before": sha(before), "sha256_after": sha(after),
                             "changed_files": changed_files(before, after)}]
            self._write(os.path.join(folder, top.name), after)
            entries.append({"file": top.name, "size": len(after), "sha256_before": sha(before) if before else None,
                            "sha256_after": sha(after), "archives": archives})
        manifest = {"engine": self.project.engine_id,
                    "project": os.path.basename(self.project.path) if self.project.path else None,
                    "note": "Copy each file over the file of the same name in the game dump; sha256_before is the "
                            "file as it was imported into the project.",
                    "files": entries}
        self._write(manifest_path, json.dumps(manifest, indent=1).encode("utf-8"))
        return {"folder": folder, "temporary": temporary, "manifest": manifest_path, "files": entries}

    # Renders without a window

    def offscreen(self):
        """The OpenGL context without a window of the renders (thumbnails, render_frame, export_mp4), made when first
        needed, on the owner thread."""
        if self._offscreen is None:
            from core import offscreen as offscreen_module
            self._offscreen = offscreen_module.Offscreen()
        return self._offscreen

    def _release_offscreen(self):
        if self._offscreen is not None:
            self._offscreen.release_scene()

    def _render_view(self, frame, width, height, camera):
        """The View a frame is drawn from: "current" (as the player draws it), "game" or "free"."""
        from core.player import FREE, GAME, copy_view
        if camera not in ("current", GAME, FREE):
            raise ControllerError("INVALID_ARGUMENT", f"The camera is current, game or free, not {camera!r}.")
        if camera == "current":
            camera = self.camera.mode
        view = copy_view(self.camera.view)
        view.width, view.height = width, height
        scene = self.project.scene
        pose = scene.camera_at(frame) if camera == GAME else None
        if pose is not None:
            view.update_game(*pose, far=scene.game_camera_far)
        else:
            view.update_orbit()
        return view

    @staticmethod
    def _render_size(width, height):
        width, height = int(number(width, "width")), int(number(height, "height"))
        if not (1 <= width <= 4096 and 1 <= height <= 4096):
            raise ControllerError("INVALID_ARGUMENT", "The size goes from 1 to 4096 pixels.")
        return width, height

    def render_pixels(self, frame=None, width=800, height=480, camera="current", layers=True, outlines=None,
                      lighting=None, antialias=True):
        """(height, width, 3) uint8 pixels of a frame drawn without a window, top row first (see render_frame)."""
        return self._render(self.offscreen(), frame, width, height, camera, layers, outlines, lighting, antialias)

    def _render(self, offscreen, frame, width, height, camera, layers, outlines, lighting, antialias=True):
        if frame is None:
            frame = self.player.frame
        frame = int(max(0, min(self.player.last_frame, int(number(frame, "frame")))))
        width, height = self._render_size(width, height)
        view = self._render_view(frame, width, height, camera)
        try:
            return offscreen.render(
                self.project.scene, view, frame, width, height,
                outlines=self.outlines if outlines is None else bool(outlines),
                lighting=self.lighting if lighting is None else bool(lighting),
                layers=self.project.layers_at(frame) if layers else (), samples=None if antialias else 0)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("RENDER_FAILED", f"Frame {frame} could not be drawn: {error}", frame=frame)

    def render_frame(self, frame=None, width=800, height=480, camera="current", layers=True, outlines=None,
                     lighting=None, antialias=True):
        """PNG bytes of a frame (the frame shown by default) drawn without a window, from the camera "current" (as the
        player draws it), "game" or "free"; layers: the pictures of the timeline; outlines and lighting as the player
        draws them when None. The view of the window does not move."""
        from PIL import Image
        pixels = self.render_pixels(frame, width, height, camera, layers, outlines, lighting, antialias)
        stream = io.BytesIO()
        Image.fromarray(pixels).save(stream, "PNG")
        return stream.getvalue()

    def render_contact_sheet(self, frames=None, step=None, columns=4, width=400, height=240, camera="current",
                             layers=True, labels=True):
        """Several frames drawn as render_frame draws them, in a grid of columns (left to right, then top to bottom):
        the frames given, or every step frames from 0 to the last frame (8 frames spread over the scene when neither is
        given). width, height: the size of one frame; labels: the frame number in the top left corner of each one.

        Returns (PNG bytes, the frames drawn)."""
        frames = self._sheet_frames(frames, step, self.player.last_frame)
        width, height = self._sheet_size(len(frames), columns, width, height)
        png = self._sheet(frames, columns, width, height, labels,
                          lambda frame: self.render_pixels(frame, width, height, camera, layers))
        return png, frames

    @staticmethod
    def _sheet_frames(frames, step, last):
        """The frames of a contact sheet, kept in [0, last] (see render_contact_sheet)."""
        if frames is not None and step is not None:
            raise ControllerError("INVALID_ARGUMENT", "Give either frames or step.")
        if frames is not None:
            frames = [int(max(0, min(last, int(number(frame, "frames"))))) for frame in frames]
        elif step is not None:
            step = int(number(step, "step"))
            if step < 1:
                raise ControllerError("INVALID_ARGUMENT", "The step is at least 1 frame.")
            frames = list(range(0, last + 1, step))
        else:
            count = min(8, last + 1)
            frames = sorted({int(round(index * last / max(1, count - 1))) for index in range(count)})
        if not frames:
            raise ControllerError("INVALID_ARGUMENT", "No frame to draw.")
        if len(frames) > CONTACT_SHEET_MAX:
            raise ControllerError("INVALID_ARGUMENT", f"At most {CONTACT_SHEET_MAX} frames ({len(frames)} asked): "
                                                      "give a larger step.", count=len(frames))
        return frames

    def _sheet_size(self, count, columns, width, height):
        """(width, height) of one frame of a sheet of count frames, checked: the sheet stays within 8192 pixels."""
        columns = int(number(columns, "columns"))
        if columns < 1:
            raise ControllerError("INVALID_ARGUMENT", "There is at least 1 column.")
        width, height = self._render_size(width, height)
        columns = min(columns, count)
        rows = (count + columns - 1) // columns
        if columns * width > 8192 or rows * height > 8192:
            raise ControllerError("INVALID_ARGUMENT", "The sheet would be larger than 8192 pixels: draw smaller frames.")
        return width, height

    @staticmethod
    def _sheet(frames, columns, width, height, labels, draw_frame):
        """PNG bytes of the frames drawn by draw_frame(frame) -> pixels, in a grid (see render_contact_sheet)."""
        from PIL import Image, ImageDraw
        columns = min(int(columns), len(frames))
        rows = (len(frames) + columns - 1) // columns
        sheet = Image.new("RGB", (columns * width, rows * height), (0, 0, 0))
        draw = ImageDraw.Draw(sheet)
        for index, frame in enumerate(frames):
            x, y = (index % columns) * width, (index // columns) * height
            sheet.paste(Image.fromarray(draw_frame(frame)), (x, y))
            if labels:
                box = draw.textbbox((x + 4, y + 2), str(frame))
                draw.rectangle((box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1), fill=(0, 0, 0))
                draw.text((x + 4, y + 2), str(frame), fill=(255, 255, 255))
        stream = io.BytesIO()
        sheet.save(stream, "PNG")
        return stream.getvalue()

    def frame_range(self, start=None, end=None):
        """(start, end) of an export, inclusive, in [0, last_frame]: the whole scene by default. INVALID_ARGUMENT
        when a bound is outside the scene or start > end."""
        last = self.player.last_frame
        start = 0 if start is None else int(number(start, "start"))
        end = last if end is None else int(number(end, "end"))
        if not 0 <= start <= last or not 0 <= end <= last:
            raise ControllerError("INVALID_ARGUMENT", f"The frames go from 0 to {last}: start {start}, end {end}.",
                                  last_frame=last, start=start, end=end)
        if start > end:
            raise ControllerError("INVALID_ARGUMENT", f"start ({start}) is after end ({end}).", start=start, end=end)
        return start, end

    def frame_warnings(self, frames, last=None, where="the scene"):
        """Warnings for the frames outside [0, last] (last_frame by default): a render draws the nearest frame
        instead."""
        last = self.player.last_frame if last is None else last
        warnings = []
        for frame in frames:
            if frame is None:
                continue
            value = int(number(frame, "frame"))
            if not 0 <= value <= last:
                drawn = max(0, min(last, value))
                warnings.append(f"Frame {value} is outside {where} (frames 0 to {last}): frame {drawn} is drawn.")
        return warnings

    def export_mp4(self, path=None, wait=True, overwrite=True, width=EXPORT_SIZE[0], height=EXPORT_SIZE[1],
                   camera="current", layers=True, progress=None, start=None, end=None):
        """Writes the frames start to end (inclusive, the whole scene by default) to an H.264 .mp4 at 30 fps, drawn
        as render_frame draws them, in a job. path None: a new .mp4 in a temporary folder (its path is in the result).

        wait=True renders now and returns the result; wait=False returns the job: the frames are encoded in a worker
        thread and drawn on the owner thread through call_on_owner (headless, without one, the worker thread draws
        them in an OpenGL context of its own). progress(job), for the window, is called on the owner thread after each
        frame when wait is True (job.cancel() stops the export). A cancelled or failed export leaves no file."""
        first, last = self.frame_range(start, end)
        path, temporary = self._video_path(path, overwrite)
        width, height = self._render_size(width, height)
        self._render_view(0, width, height, camera)
        outlines, lighting = self.outlines, self.lighting

        def draw(frame, offscreen):
            return self._render(offscreen, frame, width, height, camera, layers, outlines, lighting)

        return self._video(path, temporary, first, last, width, height, draw, wait, progress)

    @staticmethod
    def _video_path(path, overwrite):
        """(absolute path of the .mp4 to write, temporary): a new .mp4 in a temporary folder when path is None."""
        temporary = path is None
        if temporary:
            path = os.path.join(tempfile.mkdtemp(prefix="studio_render_video_"), "studio_render.mp4")
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        path = os.path.abspath(path)
        if os.path.exists(path) and not overwrite:
            raise ControllerError("FILE_EXISTS", f"{path} already exists.", path=path)
        if not os.path.isdir(os.path.dirname(path)):
            raise ControllerError("INVALID_ARGUMENT", f"The folder of {path} does not exist.", path=path)
        return path, temporary

    def _video(self, path, temporary, first, last, width, height, draw, wait, progress=None, release=False,
               extra=None):
        """The job writing to path the frames first to last drawn by draw(frame, offscreen) -> pixels (see
        export_mp4); extra: more items of its result. release: a job that does not wait releases the scene of the offscreen context at its end (a
        scene of its own, as an asset preview); a job that waits always does."""
        from core.video import Mp4Writer
        self.player.pause()
        count = last - first + 1

        def draw_on_owner(frame):
            # The frame is drawn on the owner thread (OpenGL), its encoding stays in the worker thread
            box, done = [], threading.Event()

            def owner_part():
                try:
                    box.append(draw(frame, self.offscreen()))
                except Exception as error:
                    box.append(error)
                finally:
                    done.set()

            self.call_on_owner(owner_part)
            done.wait()
            if isinstance(box[0], Exception):
                raise box[0]
            return box[0]

        def work(job):
            job.set_progress(0, count, "Rendering the video")
            writer = None
            own = None
            try:
                if not wait and not self._owner_loop:
                    from core import offscreen as offscreen_module
                    own = offscreen_module.Offscreen()
                writer = Mp4Writer(path, width, height, 30)
                for frame in range(first, last + 1):
                    job.check_cancel()
                    if own is not None:
                        pixels = draw(frame, own)
                    else:
                        pixels = draw(frame, self.offscreen()) if wait else draw_on_owner(frame)
                    writer.append(pixels)
                    job.set_progress(frame - first + 1)
                    if progress is not None and wait:
                        progress(job)
                job.check_cancel()
                writer.close()
                writer = None
            except BaseException:
                if writer is not None:
                    try:
                        writer.close()
                    except Exception:
                        pass
                if os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                raise
            finally:
                if own is not None:
                    own.release()
                    own.ctx.release()
                if wait:
                    self._release_offscreen()
                elif release and own is None:
                    self.call_on_owner(self._release_offscreen)
            result = {"path": path, "frames": count, "start": first, "end": last, "width": width, "height": height,
                      "size": os.path.getsize(path), "temporary": temporary}
            result.update(extra or {})
            return result

        def finish(result):
            self.toast.emit(f"{bold(os.path.basename(path))} exported")
            return result

        job = self.jobs.run("export", f"Exporting {os.path.basename(path)}", work, finish, background=not wait)
        if not wait:
            return job.to_json()
        if job.status == CANCELLED:
            raise ControllerError("CANCELLED", "The export was cancelled.", job=job.id)
        if job.status == FAILED:
            raise ControllerError("EXPORT_FAILED", f"The video could not be written: {job.error}", job=job.id, path=path)
        return job.result

    # One asset alone (the asset window)

    def asset_preview(self, path, animation=None, split=None):
        """The scene of one asset (or custom object) alone, as the asset window shows it (preview.AssetPreview).

        animation: path of an asset whose archives hold animations, played in place of the one bound to the asset;
        split: name of a split of the animations played, played alone (its frames from 0). Errors: ASSET_NOT_FOUND,
        NOTHING_TO_RENDER (images, scripts, texts, animations without meshes...), NOT_AN_ANIMATION, SPLIT_NOT_FOUND."""
        from core import preview as preview_module
        asset = self._get(path)
        if not preview_module.renderable(asset):
            raise ControllerError("NOTHING_TO_RENDER", f"{asset.name} has nothing to render on its own: only models "
                                                       "and custom objects with meshes do.", path=asset.path,
                                  kind=asset.kind)
        source = None
        if animation is not None:
            source = self._get(animation)
            if source is not asset and not preview_module.animated_entries(self.project, source):
                raise ControllerError("NOT_AN_ANIMATION", f"{source.name} holds no animation.", path=source.path,
                                      animations=self._preview_animations())
        preview = preview_module.AssetPreview(self.project, asset, source)
        if split is not None and not preview.set_split(str(split)):
            raise ControllerError("SPLIT_NOT_FOUND", f"The animations of {asset.name} have no split {split}.",
                                  split=split, available=[s["name"] for s in preview.splits])
        return preview

    def _preview_animations(self):
        """Paths of the assets an asset preview can play as its animation: the animation archives of the project."""
        from core import preview as preview_module
        return [asset.path for asset in self.project.walk() if asset.kind == assets_module.ANIMATION
                and preview_module.animated_entries(self.project, asset)]

    def asset_preview_info(self, path, animation=None):
        """What asset_preview_render can play for an asset: the animation played by default (bound to it), whether
        its parts have animations of their own, its last frame, its splits {name, start, end, last_frame} and the
        animation archives of the project that can be played instead."""
        preview = self.asset_preview(path, animation)
        data = preview.to_json()
        data["animations"] = [p for p in self._preview_animations() if p != preview.asset.path]
        data["busiest_frame"] = preview.busiest_frame()
        return data

    @staticmethod
    def _background(value):
        """(r, g, b) in 0..1 of a "#rrggbb" color, None for the default background."""
        if value is None:
            return None
        text = str(value).strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
            raise ControllerError("INVALID_ARGUMENT", f"The background is a color #rrggbb, not {value!r}.")
        return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _preview_camera(self, preview, yaw=None, pitch=None, distance=None, target=None, fov=None, follow=None,
                        framing="clip"):
        """frame, width, height -> the View of an asset preview at that frame.

        Framed as the asset window frames it (from the front, 8 degrees above): framing "clip" on the frame where the
        most meshes are drawn, "frame" on each frame drawn. The explicit values (degrees, scene units) apply after.
        follow: the target is the center of the object at each frame (by default when an animation of another archive
        moves it and no target is given, as the Follow box of the window)."""
        from core.player import _vector, copy_view
        if framing not in ("clip", "frame"):
            raise ControllerError("INVALID_ARGUMENT", f"framing is clip or frame, not {framing!r}.")
        values = {name: number(value, name) for name, value in
                  (("yaw", yaw), ("pitch", pitch), ("distance", distance), ("fov", fov)) if value is not None}
        if not -90.0 <= values.get("pitch", 0.0) <= 90.0:
            raise ControllerError("INVALID_ARGUMENT", "The pitch goes from -90 to 90 degrees.")
        if values.get("distance", 1.0) <= 0:
            raise ControllerError("INVALID_ARGUMENT", "The distance must be positive.")
        if not 0.0 < values.get("fov", 40.0) < 180.0:
            raise ControllerError("INVALID_ARGUMENT", "The fov goes from 0 to 180 degrees, exclusive.")
        target = _vector(target, "target") if target is not None else None
        if follow is None:
            follow = preview.animated and target is None
        framed = preview.framed_view(preview.busiest_frame()) if framing == "clip" else None

        def view_at(frame, width, height):
            view = copy_view(framed) if framed is not None else preview.framed_view(frame)
            if "fov" in values:
                view.fov = math.radians(values["fov"])
            if "yaw" in values:
                view.yaw = math.radians(values["yaw"])
            if "pitch" in values:
                view.pitch = math.radians(values["pitch"])
            if "distance" in values:
                view.distance = values["distance"]
            view.near = max(view.distance / 1000.0, 0.01)
            view.far = max(view.distance * 100.0, 100.0)
            if target is not None:
                view.target = target.copy()
            if follow:
                view.target = preview.center(frame)
            view.width, view.height = width, height
            view.update_orbit()
            return view

        view_at.follow = bool(follow)
        return view_at

    def _preview_pixels(self, offscreen, preview, view_at, frame, width, height, background, outlines, lighting,
                        antialias=True):
        view = view_at(frame, width, height)
        try:
            return offscreen.render(preview.scene, view, frame, width, height, background=background,
                                    outlines=self.outlines if outlines is None else bool(outlines),
                                    lighting=self.lighting if lighting is None else bool(lighting),
                                    samples=None if antialias else 0)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("RENDER_FAILED", f"Frame {frame} of {preview.asset.name} could not be drawn: {error}",
                                  frame=frame, path=preview.asset.path)

    def _preview_info(self, preview, view_at, width, height):
        return {"asset": preview.asset.path, "animation": preview.animation.path if preview.animation else None,
                "split": preview.split["name"] if preview.split else None, "last_frame": preview.last_frame,
                "width": width, "height": height, "follow": view_at.follow}

    def asset_preview_render(self, path, frame=None, animation=None, split=None, width=800, height=480, yaw=None,
                             pitch=None, distance=None, target=None, fov=None, follow=None, framing="clip",
                             background=None, outlines=None, lighting=None, antialias=True):
        """A frame of one asset alone (see asset_preview), drawn without a window, as the asset window draws it; the
        project, the player and its camera do not change. frame None: the frame where the most meshes are drawn (the
        one the window opens on); a frame outside [0, last_frame] draws the nearest one, with a warning. The camera:
        see _preview_camera; background "#rrggbb"; outlines and lighting as the player draws them when None.
        antialias False draws without multisampling (as render_frame): the only way to get the same pixels from the
        same scene every time, the resolve of the multisampled image may change a few edge pixels by 1 level.

        Returns (PNG bytes, info {asset, animation, split, frame, last_frame, width, height, follow, camera
        (yaw, pitch, distance, target, eye, fov...), warnings?})."""
        from PIL import Image
        preview = self.asset_preview(path, animation, split)
        width, height = self._render_size(width, height)
        background = self._background(background)
        view_at = self._preview_camera(preview, yaw, pitch, distance, target, fov, follow, framing)
        warnings = self.frame_warnings([frame], preview.last_frame, "the animation")
        frame = preview.busiest_frame() if frame is None else preview.clamp(number(frame, "frame"))
        try:
            pixels = self._preview_pixels(self.offscreen(), preview, view_at, frame, width, height, background,
                                          outlines, lighting, antialias)
        finally:
            self._release_offscreen()
        stream = io.BytesIO()
        Image.fromarray(pixels).save(stream, "PNG")
        info = self._preview_info(preview, view_at, width, height)
        info["frame"] = frame
        info["camera"] = self.camera._pose_json(view_at(frame, width, height))
        if warnings:
            info["warnings"] = warnings
        return stream.getvalue(), info

    def asset_preview_contact_sheet(self, path, frames=None, step=None, columns=4, width=400, height=240,
                                    animation=None, split=None, yaw=None, pitch=None, distance=None, target=None,
                                    fov=None, follow=None, framing="clip", background=None, outlines=None,
                                    lighting=None, labels=True):
        """Several frames of one asset alone in a grid, as render_contact_sheet lays them out and asset_preview_render
        draws them: the frames given (kept in [0, last_frame], with warnings), every step frames, or 8 frames spread
        over the animation. Returns (PNG bytes, info {..., frames, columns, rows, warnings?})."""
        preview = self.asset_preview(path, animation, split)
        background = self._background(background)
        view_at = self._preview_camera(preview, yaw, pitch, distance, target, fov, follow, framing)
        warnings = self.frame_warnings(frames or [], preview.last_frame, "the animation")
        frames = self._sheet_frames(frames, step, preview.last_frame)
        width, height = self._sheet_size(len(frames), columns, width, height)
        offscreen = self.offscreen()
        try:
            png = self._sheet(frames, columns, width, height, labels, lambda frame: self._preview_pixels(
                offscreen, preview, view_at, frame, width, height, background, outlines, lighting))
        finally:
            self._release_offscreen()
        info = self._preview_info(preview, view_at, width, height)
        shown = min(int(columns), len(frames))
        info.update(frames=frames, columns=shown, rows=-(-len(frames) // shown))
        if warnings:
            info["warnings"] = warnings
        return png, info

    def asset_preview_video(self, path, dest=None, start=None, end=None, animation=None, split=None,
                            width=EXPORT_SIZE[0], height=EXPORT_SIZE[1], yaw=None, pitch=None, distance=None,
                            target=None, fov=None, follow=None, framing="clip", background=None, outlines=None,
                            lighting=None, overwrite=True, wait=True):
        """Writes the frames start to end (inclusive; the whole animation by default) of one asset alone to an H.264
        .mp4 at 30 fps, drawn as asset_preview_render draws them, in a job (see export_mp4: dest None writes a new
        temporary file). start and end outside [0, last_frame] are kept in it, with warnings in the result;
        INVALID_ARGUMENT when start is after end."""
        preview = self.asset_preview(path, animation, split)
        last_frame = preview.last_frame
        warnings = self.frame_warnings([start, end], last_frame, "the animation")
        first = 0 if start is None else preview.clamp(number(start, "start"))
        last = last_frame if end is None else preview.clamp(number(end, "end"))
        if first > last:
            raise ControllerError("INVALID_ARGUMENT", f"start ({first}) is after end ({last}).", start=first, end=last)
        background = self._background(background)
        view_at = self._preview_camera(preview, yaw, pitch, distance, target, fov, follow, framing)
        dest, temporary = self._video_path(dest, overwrite)
        width, height = self._render_size(width, height)
        outlines = self.outlines if outlines is None else bool(outlines)
        lighting = self.lighting if lighting is None else bool(lighting)

        def draw(frame, offscreen):
            return self._preview_pixels(offscreen, preview, view_at, frame, width, height, background, outlines,
                                        lighting)

        extra = self._preview_info(preview, view_at, width, height)
        if warnings:
            extra["warnings"] = warnings
        return self._video(dest, temporary, first, last, width, height, draw, wait, release=True, extra=extra)

    # Jobs

    def job_status(self, job_id):
        return self.jobs.get(job_id).to_json()

    def job_wait(self, job_id, timeout=None):
        """Waits for a job (not on the owner thread for a job that finishes there, see Job.wait)."""
        job = self.jobs.get(job_id)
        job.wait(timeout)
        return job.to_json()

    def job_cancel(self, job_id):
        """Asks a job to stop (an export stops at its next frame; other jobs run to their end)."""
        job = self.jobs.get(job_id)
        job.cancel()
        return job.to_json()
