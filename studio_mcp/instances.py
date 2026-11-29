"""The instances registry: how the console and the MCP clients find the running servers of studio_render.

Every process that serves MCP over HTTP (a window started with --mcp, a console session) writes one file,
%LOCALAPPDATA%/studio_render/instances/<pid>.json (~/.local/share/studio_render/instances elsewhere; the
STUDIO_RENDER_INSTANCES environment variable names another folder, for the tests):

    {"kind": "window" | "session", "name", "url", "host", "port", "token", "pid", "project" (path of the .srp open,
     null when untitled), "version", "started" (time.time() of the start)}

It is removed when the process ends; the file of a process that died (killed, crashed) is ignored and removed by the
next list_instances().
"""
import json
import os
import sys
import time

# Windows: replacing a file another process has open fails (PermissionError), and opening a file being replaced can
# fail the same way. The console reads these files while a server writes them: both sides try again a moment.
RETRIES = 40
RETRY_DELAY = 0.05

from core.version import VERSION

WINDOW = "window"
SESSION = "session"


def instances_folder():
    """The folder of the instance files."""
    folder = os.environ.get("STUDIO_RENDER_INSTANCES")
    if folder:
        return os.path.normpath(folder)
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "studio_render", "instances")


def instance_path(pid=None):
    return os.path.join(instances_folder(), f"{pid or os.getpid()}.json")


def pid_alive(pid):
    """True when a process of that id runs."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return kernel32.GetLastError() == 5                 # access denied: it runs, as another user
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259                            # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def write_instance(kind, name, http, project=None, started=None):
    """Writes (or rewrites: the project changed) the instance file of this process; returns the data written."""
    folder = instances_folder()
    os.makedirs(folder, exist_ok=True)
    data = {"kind": kind, "name": name, "url": http.url, "host": http.host, "port": http.port, "token": http.token,
            "pid": os.getpid(), "project": project, "version": VERSION, "started": started or time.time()}
    path = instance_path()
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
    for attempt in range(RETRIES):
        try:
            os.replace(temporary, path)
            break
        except PermissionError:
            if attempt == RETRIES - 1:
                raise
            time.sleep(RETRY_DELAY)
    return data


def remove_instance(pid=None):
    """Removes the instance file of this process (or of pid)."""
    try:
        os.remove(instance_path(pid))
    except OSError:
        pass


def read_instance(path):
    """The data of an instance file, or None when it cannot be read."""
    data = None
    for attempt in range(RETRIES):
        try:
            with open(path, encoding="utf-8") as stream:
                data = json.load(stream)
            break
        except PermissionError:
            # Being replaced by its server (Windows)
            time.sleep(RETRY_DELAY)
        except (OSError, ValueError):
            return None
    return data if isinstance(data, dict) and data.get("url") and data.get("token") else None


def list_instances(kind=None):
    """The running instances, oldest first; the files of dead processes are removed."""
    folder = instances_folder()
    if not os.path.isdir(folder):
        return []
    found = []
    for name in os.listdir(folder):
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        data = read_instance(path)
        if data is None or not pid_alive(data.get("pid")) or name != f"{data.get('pid')}.json":
            if data is not None or time.time() - _mtime(path) > 10:   # a file being written: left alone a moment
                try:
                    os.remove(path)
                except OSError:
                    pass
            continue
        if kind is None or data.get("kind") == kind:
            found.append(data)
    return sorted(found, key=lambda data: data.get("started") or 0)


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def same_file(a, b):
    """True when two paths name the same file."""
    if not a or not b:
        return False
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def public(data):
    """An instance without its token (what the console shows)."""
    return {key: value for key, value in data.items() if key not in ("token", "host")}
