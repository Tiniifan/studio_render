"""The MCP server of studio_render (server.py) and how it is started: with the window (window.py: WindowServer, which
the window starts and stops, --mcp or Options > MCP server), without a window on stdio (run_headless) or for a console
session (serve_session).

The tools and resources are those of the operation registry (ops/). The documents served by docs_list / docs_read
are the .md files of studio_mcp/docs.
"""
import os


def run_headless(engine=None):
    """gui/main.py --mcp-headless: the server on stdin/stdout, without Qt. One thread owns the controller (OwnerThread),
    the player runs on a virtual clock, renders use an OpenGL context without a window. Returns at the end of the
    connection."""
    import asyncio

    from core.controller import StudioController
    from studio_mcp.dispatch import OwnerThread
    from studio_mcp.server import build_server, run_stdio

    owner = OwnerThread()
    controller = owner.submit(lambda: StudioController(engine, call_on_owner=owner)).result()
    server = build_server(controller, owner.submit)
    try:
        asyncio.run(run_stdio(server))
    finally:
        owner.stop()
        from core import model
        model.shutdown_pool()
    return 0


def serve_session(name, project=None, engine=None, install_engine=False, port=0, ready=None):
    """console/cli.py session start: the server without a window on streamable HTTP, for the console (a detached process).

    The project is opened first (its errors are raised: ControllerError); then the instance file (kind session) is
    written and ready(instance data) is called. Returns when POST /shutdown is accepted: refused with UNSAVED_CHANGES
    while the project has changes, unless the request discards them."""
    import asyncio
    import threading

    from core.controller import ControllerError, StudioController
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
        from core import model
        model.shutdown_pool()
    return 0
