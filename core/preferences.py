"""Settings kept between sessions in studio_render.ini, at the root of the sources (next to studio_render.exe once built)."""
import configparser
import os

from core import app_paths

# A built studio_render keeps its modules in _internal: the settings stay next to the exes the user sees
FOLDER = app_paths.app_folder()
PATH = os.path.join(FOLDER, "studio_render.ini")

# Ports an MCP server may take (Options > MCP server)
PORTS = (1024, 65535)

# The compressions of the addon's preferences (edit.common.COMPRESSIONS)
COMPRESSIONS = ("BEST", "NONE", "LZ10", "HUFFMAN_4", "HUFFMAN_8", "RLE")

SCREENSHOT_FILE = "file"
SCREENSHOT_CLIPBOARD = "clipboard"

DEFAULTS = {
    ("view", "assets"): True,
    ("view", "timeline"): False,
    ("languages", "squirrel"): True,
    ("screenshot", "destination"): SCREENSHOT_FILE,
    ("home", "path"): "",
    ("home", "enabled"): True,
    ("engine", "default"): "",          # chosen at the first start, empty until then
    ("mcp", "enabled"): False,          # the window serves agents (MCP server) from its start, without --mcp
    ("mcp", "port"): 8765,              # port of that server (another free one when it is taken)
    ("mcp", "allow_scripts"): True,     # archive_edit runs the Python scripts of the agents
    ("edit", "compression"): "BEST",    # the export options of the addon, for the files the edits write
    ("edit", "best_pixel_format"): True,
}


class Preferences:
    def __init__(self, path=PATH):
        self.path = path
        self.config = configparser.ConfigParser()
        try:
            self.config.read(path, encoding="utf-8")
        except (OSError, configparser.Error) as error:
            print(f"[studio_render] {path}: {error}")
        if not os.path.exists(path):
            self._write_defaults()

    def _write_defaults(self):
        """First start: the file is made with every setting at its default, so it can be edited by hand."""
        for (section, key), value in DEFAULTS.items():
            if not self.config.has_option(section, key):
                if not self.config.has_section(section):
                    self.config.add_section(section)
                self.config.set(section, key, ("true" if value else "false") if isinstance(value, bool) else str(value))
        self._save()

    def _get(self, section, key):
        default = DEFAULTS[(section, key)]
        if not self.config.has_option(section, key):
            return default
        if isinstance(default, bool):
            try:
                return self.config.getboolean(section, key)
            except ValueError:
                return default
        if isinstance(default, int):
            try:
                return self.config.getint(section, key)
            except ValueError:
                return default
        return self.config.get(section, key)

    def _set(self, section, key, value):
        if not self.config.has_section(section):
            self.config.add_section(section)
        self.config.set(section, key, ("true" if value else "false") if isinstance(value, bool) else str(value))
        self._save()

    def _save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as stream:
                self.config.write(stream)
        except OSError as error:
            print(f"[studio_render] {self.path}: {error}")

    @property
    def show_assets(self):
        return self._get("view", "assets")

    @show_assets.setter
    def show_assets(self, value):
        self._set("view", "assets", bool(value))

    @property
    def show_timeline(self):
        return self._get("view", "timeline")

    @show_timeline.setter
    def show_timeline(self, value):
        self._set("view", "timeline", bool(value))

    @property
    def squirrel(self):
        return self._get("languages", "squirrel")

    @squirrel.setter
    def squirrel(self, value):
        self._set("languages", "squirrel", bool(value))

    @property
    def screenshot(self):
        value = self._get("screenshot", "destination")
        return value if value in (SCREENSHOT_FILE, SCREENSHOT_CLIPBOARD) else SCREENSHOT_FILE

    @screenshot.setter
    def screenshot(self, value):
        self._set("screenshot", "destination", value)

    @property
    def engine(self):
        """Preferred engine: the one of a new project. Empty until it is chosen (first start)."""
        return self._get("engine", "default")

    @engine.setter
    def engine(self, value):
        self._set("engine", "default", value or "")

    @property
    def home_project(self):
        return self._get("home", "path")

    @home_project.setter
    def home_project(self, value):
        self._set("home", "path", value or "")

    @property
    def home_enabled(self):
        return self._get("home", "enabled")

    @home_enabled.setter
    def home_enabled(self, value):
        self._set("home", "enabled", bool(value))

    @property
    def mcp_enabled(self):
        """The window starts its MCP server when it starts (Options > MCP server); --mcp starts it anyway."""
        return self._get("mcp", "enabled")

    @mcp_enabled.setter
    def mcp_enabled(self, value):
        self._set("mcp", "enabled", bool(value))

    @property
    def mcp_port(self):
        """Port of the window's MCP server (--mcp-port wins over it)."""
        value = self._get("mcp", "port")
        return value if PORTS[0] <= value <= PORTS[1] else DEFAULTS[("mcp", "port")]

    @mcp_port.setter
    def mcp_port(self, value):
        self._set("mcp", "port", int(value))

    @property
    def allow_scripts(self):
        """archive_edit may run the Python scripts of the agents (Options > MCP server > Allow scripts)."""
        return self._get("mcp", "allow_scripts")

    @allow_scripts.setter
    def allow_scripts(self, value):
        self._set("mcp", "allow_scripts", bool(value))

    @property
    def compression(self):
        """Compression of the files the edits write: BEST, NONE, LZ10, HUFFMAN_4, HUFFMAN_8 or RLE (the addon's)."""
        value = self._get("edit", "compression")
        return value if value in COMPRESSIONS else "BEST"

    @compression.setter
    def compression(self, value):
        self._set("edit", "compression", value)

    @property
    def best_pixel_format(self):
        """A texture an edit writes takes the lightest pixel format that keeps it (the addon's "best pixel format")."""
        return self._get("edit", "best_pixel_format")

    @best_pixel_format.setter
    def best_pixel_format(self, value):
        self._set("edit", "best_pixel_format", bool(value))
