"""The MCP server of studio_render (server.py) and how it is started: with the window or without.

The tools and resources are those of the operation registry (ops/). The documents served by docs_list / docs_read
are the .md files of studio_mcp/docs.
"""
import os
import sys


def run_headless(engine=None):
    """main.py --mcp-headless: the server on stdin/stdout, without Qt. One thread owns the controller (OwnerThread),
    the player runs on a virtual clock, renders use an OpenGL context without a window. Returns at the end of the
    connection."""
    import asyncio

    from controller import StudioController
    from studio_mcp.dispatch import OwnerThread
    from studio_mcp.server import build_server, run_stdio

    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController(engine, call_on_owner=owner)).result()
    server = build_server(controller, owner.submit)
    try:
        asyncio.run(run_stdio(server))
    finally:
        owner.stop()
        import model
        model.shutdown_pool()
    return 0


def serve_window(window, port=None):
    """main.py --mcp: the server of a window on streamable HTTP, in a thread of its own; every call runs on the Qt
    thread (the window's QtDispatcher). The instance file is written, kept up to date with the project open, and
    removed when the application quits. Returns the HttpServer (None when it could not start: a warning is shown)."""
    from PySide6 import QtWidgets

    from studio_mcp.instances import WINDOW, instance_path, remove_instance, write_instance
    from studio_mcp.server import DEFAULT_PORT, HttpServer, build_server

    controller = window.controller
    server = build_server(controller, window.dispatcher.submit)
    http = None
    for candidate in ([port] if port else [DEFAULT_PORT, 0]):
        try:
            http = HttpServer(server, candidate).start()
            break
        except OSError as error:
            failure = error
    if http is None:
        QtWidgets.QMessageBox.warning(window, "studio_render", f"The MCP server could not start: {failure}")
        return None

    started = write_instance(WINDOW, f"window-{os.getpid()}", http, controller.project.path)["started"]

    def update(*_):
        write_instance(WINDOW, f"window-{os.getpid()}", http, controller.project.path, started)

    controller.project_changed.connect(update)
    controller.saved.connect(update)

    def stop():
        remove_instance()
        http.stop()

    QtWidgets.QApplication.instance().aboutToQuit.connect(stop)
    print(f"[studio_render] MCP server on {http.url} (token in {instance_path()})", file=sys.stderr)
    controller.toast.emit(f"MCP server on <b>{http.host}:{http.port}</b>")
    return http


def serve_session(name, project=None, engine=None, install_engine=False, port=0, ready=None):
    """cli.py session start: the server without a window on streamable HTTP, for the console (a detached process).

    The project is opened first (its errors are raised: ControllerError); then the instance file (kind session) is
    written and ready(instance data) is called. Returns when POST /shutdown is accepted: refused with UNSAVED_CHANGES
    while the project has changes, unless the request discards them."""
    import asyncio
    import threading

    from controller import ControllerError, StudioController
    from ops import error_json
    from studio_mcp.dispatch import OwnerThread
    from studio_mcp.instances import SESSION, remove_instance, write_instance
    from studio_mcp.server import HttpServer, build_server

    owner = OwnerThread()
    stopping = threading.Event()
    http = None
    try:
        controller = owner.submit(lambda: StudioController(engine, call_on_owner=owner)).result()
        if project:
            owner.submit(controller.open_project, os.path.abspath(project), install_engine=install_engine).result()

        async def on_shutdown(discard_changes):
            changed = await asyncio.wrap_future(owner.submit(controller.has_unsaved_changes))
            if changed and not discard_changes:
                error = ControllerError("UNSAVED_CHANGES", f"{controller.project.name} has unsaved changes: save it "
                                        "first (project save), or stop with --discard-changes.",
                                        project=controller.project.name, session=name)
                return error_json(error)
            # Answered first, then the process ends
            asyncio.get_running_loop().call_later(0.2, stopping.set)
            return None

        http = HttpServer(build_server(controller, owner.submit), port, on_shutdown=on_shutdown).start()
        # Written once here: the console that started the session reads it as soon as it exists
        written = write_instance(SESSION, name, http, controller.project.path)
        started = written["started"]

        def update(*_):
            write_instance(SESSION, name, http, controller.project.path, started)

        controller.project_changed.connect(update)
        controller.saved.connect(update)
        if ready is not None:
            ready(dict(written))
        stopping.wait()
    finally:
        remove_instance()
        if http is not None:
            http.stop()
        owner.stop()
        import model
        model.shutdown_pool()
    return 0
