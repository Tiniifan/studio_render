"""What the window does to a project, without the window: open, save, import, replace, rename, remove, engines.

StudioController holds the Project and changes it through methods with explicit parameters: where the window asks
the user (save the changes? install the engine?), a parameter says it (discard_changes, install_engine...), and a
refusal raises ControllerError with a stable code. The window, the MCP server and the console all call it.

No Qt here. The window follows the controller through its signals (project_changed, assets_changed, engine_changed,
saving, saved, toast) and does the GPU part itself: releasing the scene, thumbnails, redrawing.

Threads: the controller is used from one thread, its owner (the Qt thread in the window). Long work (reading archives,
installing an engine) runs as a Job in a worker thread; what must run on the owner thread afterwards (cache
invalidation, reloading the scene) is handed to call_on_owner. In the window that is a queued Qt call; headless it is
a direct call.
"""
import html
import itertools
import os
import re
import threading
import time
import traceback

import assets as assets_module
import eleven
import model as model_module
import project as project_module
from preferences import Preferences
from project import Project, ProjectError, ProjectVersionError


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
        if self.status == FAILED:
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
        self.reason = reason        # "import", "replace", "remove", "rename", "visible", "reference"
        self.added = list(added)
        self.removed = list(removed)
        self.thumbnails = list(thumbnails)
        self.release = release
        self.select = select


def bold(name):
    """A name highlighted in a toast; the toasts are HTML with <b> and <br> only (see plain)."""
    return f"<b>{html.escape(str(name))}</b>"


def plain(text):
    """The text of a toast without its markup, for a console."""
    return html.unescape(re.sub(r"<[^>]+>", "", text.replace("<br>", "\n")))


def _model_assets(asset):
    """The asset and its archives that have a model: their thumbnails are rendered."""
    return [each for each in [asset] + asset.children if each.kind == assets_module.MODEL and each.model is not None]


class StudioController:
    """The project and what can be done to it, the same for the window, the MCP server and the console.

    preferences: the settings of studio_render.ini (Preferences(), or one on another file for the tests).
    call_on_owner(fn): runs fn on the owner thread (default: at once, on the calling thread).
    wait_job(job): waits on the owner thread for a background job without finish, such as the reading of archives
    (default: job.wait(); the window keeps drawing behind a progress dialog)."""

    def __init__(self, engine=None, preferences=None, call_on_owner=None, wait_job=None):
        self.preferences = preferences if preferences is not None else Preferences()
        self.call_on_owner = call_on_owner or (lambda fn: fn())
        self.wait_job = wait_job or (lambda job: job.wait())
        self.jobs = Jobs(self.call_on_owner)

        self.project_changed = Signal()     # (project): another project, new or opened
        self.assets_changed = Signal()      # (AssetsChange)
        self.engine_changed = Signal()      # (engine id): the scene is drawn with another engine, or a new version
        self.saving = Signal()              # (path): before the project is written (the window renders its thumbnails)
        self.saved = Signal()               # (path)
        self.toast = Signal()               # (text): a short notice, HTML with <b> and <br> only

        self.project = Project(engine or self.preferred_engine())

    # Queries

    def find(self, path):
        """The asset at path (package/archive, or a top level name), or ASSET_NOT_FOUND."""
        asset = self.project.find(path) if path else None
        if asset is None:
            raise ControllerError("ASSET_NOT_FOUND", f"There is no asset {path} in the project.", path=path)
        return asset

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
            "assets": [asset.path for asset in project.items],
            "asset_count": sum(1 for _ in project.walk()),
            "bindings": [{"animation": source.path, "target": target.path} for source, target in project.bindings],
            "layers": [layer.asset.path for layer in project.layers],
            "frame_count": max(scene.frame_count, project.layers_end(), 0),
            "cameras": len(scene.cameras),
        }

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
        """The summary of an asset with its size, the files of its archive and what its model holds."""
        asset = self.find(path)
        data = self.asset_summary(asset)
        content = asset.data if isinstance(asset.data, (bytes, bytearray)) else None
        data["size"] = len(content) if content is not None else None
        data["users"] = [custom.path for custom in self.project.users_of(asset)]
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
            data["model"] = {
                "meshes": [{"name": mesh.name, "material": mesh.material_name} for part in parts for mesh in part.meshes],
                "bones": sum(len(part.bones) for part in parts),
                "materials": sorted({name for part in parts for name in part.materials}),
                "textures": sorted({str(name) for part in parts for name in part.textures}),
                "animations": sorted({str(name) for part in parts for name in part.animations}),
                "cameras": sum(len(part.cameras) for part in parts),
            }
        return data

    # Projects

    def _check_discard(self, discard_changes):
        if not discard_changes and self.has_unsaved_changes():
            raise ControllerError("UNSAVED_CHANGES", f"{self.project.name} has unsaved changes: save it first, "
                                                     "or discard them (discard_changes).", project=self.project.name)

    def _set_project(self, project):
        self.project = project
        self.project_changed.emit(project)

    def new_project(self, engine=None, discard_changes=False):
        """An empty untitled project, with the engine of the current one by default."""
        self._check_discard(discard_changes)
        if engine is not None:
            self._known_engine(engine)
        self._set_project(Project(engine or self.project.engine_id))
        return self.project_info()

    def open_project(self, path, discard_changes=False, install_engine=False):
        """Opens a .srp. Its engine is checked first: a project is not read with an engine that is not installed
        (ENGINE_NOT_INSTALLED, or installed first with install_engine). An official template opens untitled."""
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
            self.install_engine(engine_id)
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

    def _engine_job(self, kind, engine_ids, wait):
        label = ("Installing " if kind == "install" else "Updating ") + ", ".join(engine_ids)

        def work(job):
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

        job = self.jobs.run(kind, label, work, finish, background=not wait)
        if not wait:
            return job.to_json()
        if job.status == FAILED:
            names = ", ".join(engine_ids)
            raise ControllerError("ENGINE_INSTALL_FAILED", f"{names} could not be installed: {job.error}",
                                  engine=names, job=job.id)
        return job.result

    def install_engine(self, engine_id, wait=True):
        """Installs (or installs again) an engine from its zip; a composite engine installs its missing parts.

        wait=True runs it now and returns the result; wait=False returns the job (see job_status)."""
        self._known_engine(engine_id)
        if eleven.engine_state(engine_id) == "missing":
            raise ControllerError("ENGINE_MISSING", f"The zip of {engine_id} is missing from studio_eleven/rendering/games.",
                                  engine=engine_id)
        return self._engine_job("install", [engine_id], wait)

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
        return self._engine_job("update", engine_ids, wait)

    def reload_engine(self):
        """Material bindings, programs and textures are made again (engine_changed: the window renders the thumbnails
        again)."""
        self.project.scene.set_engine_all(self.project.engine_id)
        self.engine_changed.emit(self.project.engine_id)

    def set_engine(self, engine_id, install_if_missing=False):
        """The engine the project is drawn with."""
        if engine_id == self.project.engine_id:
            return self.project_info()
        self._known_engine(engine_id)
        state = eleven.engine_state(engine_id)
        if state == "missing":
            raise ControllerError("ENGINE_MISSING", f"Neither the zip nor the folder of {engine_id} is there.",
                                  engine=engine_id)
        if state != "ready":
            if not install_if_missing:
                raise ControllerError("ENGINE_NOT_INSTALLED", f"{engine_id} is downloaded but not installed.",
                                      engine=engine_id)
            self.install_engine(engine_id)
        self.project.set_engine(engine_id)
        self.reload_engine()
        return self.project_info()

    def set_default_engine(self, engine_id, install_if_missing=True):
        """The preferred engine, kept in the .ini; an empty untitled project takes it at once."""
        self._known_engine(engine_id)
        state = eleven.engine_state(engine_id)
        if state == "missing":
            raise ControllerError("ENGINE_MISSING", f"Neither the zip nor the folder of {engine_id} is there.",
                                  engine=engine_id)
        if state != "ready":
            if not install_if_missing:
                raise ControllerError("ENGINE_NOT_INSTALLED", f"{engine_id} is downloaded but not installed.",
                                      engine=engine_id)
            self.install_engine(engine_id)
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
        users = project.users_of(asset)
        gone = [asset] + asset.children
        self.read_archives(project_module.archives_to_read(name, data))
        try:
            new, lost = project.replace(asset, name, data,
                                        source_path=os.path.abspath(source_path) if source_path is not None else None)
            if new.kind == assets_module.SQUIRREL:
                project.check_script(new)
        except Exception as error:
            traceback.print_exc()
            raise ControllerError("REPLACE_FAILED", f"{asset.name} could not be replaced: {error}", path=asset.path)
        thumbnails = _model_assets(new) + [custom for custom in users if custom in project.items]
        self.assets_changed.emit(AssetsChange("replace", [new], gone, thumbnails, release=True, select=new))
        self.toast.emit(f"{bold(asset.name)} replaced by {bold(new.name)}")
        return {
            "asset": self.asset_summary(new),
            "lost": lost,
            "warning": new.error if new.error and new.kind == assets_module.IMAGE else None,
        }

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

    def export_asset(self, path, dest, overwrite=False):
        """Writes the file of an asset as it is saved (a package packed again, a .nutb compiled) to dest, a file or
        an existing folder."""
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

    # Jobs

    def job_status(self, job_id):
        return self.jobs.get(job_id).to_json()

    def job_wait(self, job_id, timeout=None):
        """Waits for a job (not on the owner thread for a job that finishes there, see Job.wait)."""
        job = self.jobs.get(job_id)
        job.wait(timeout)
        return job.to_json()
