"""The MCP server of studio_render (server.py) and how it is started: with the window or without.

The tools and resources are those of the operation registry (ops/). The documents served by docs_list / docs_read
are the .md files of studio_mcp/docs.
"""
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
    thread (the window's QtDispatcher). The connection file is written, kept up to date with the project open, and
    removed when the application quits. Returns the HttpServer (None when it could not start: a warning is shown)."""
    from PySide6 import QtWidgets

    from studio_mcp.server import (DEFAULT_PORT, HttpServer, build_server, connection_path, remove_connection,
                                   write_connection)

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

    def update(*_):
        write_connection(http, controller.project.path)

    update()
    controller.project_changed.connect(update)
    controller.saved.connect(update)

    def stop():
        remove_connection()
        http.stop()

    QtWidgets.QApplication.instance().aboutToQuit.connect(stop)
    print(f"[studio_render] MCP server on {http.url} (token in {connection_path()})",
          file=sys.stderr)
    controller.toast.emit(f"MCP server on <b>{http.host}:{http.port}</b>")
    return http

