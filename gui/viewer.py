"""The window: assets, player (OpenGL view drawn by moderngl) and timeline, in Qt."""
import html
import os
import sys
import time
import traceback

import moderngl
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtSvg import QSvgRenderer

from gui import asset_windows
from core import assets as assets_module
from core import eleven
import export as export_module
from core import images
from core import model as model_module
from core import offscreen as offscreen_module
from core import project as project_module
from gui import text_dialog
from core.controller import ControllerError, StudioController
from core.overlays import OverlayRenderer
from core.player import FPS, FREE, GAME, SPEEDS, MonotonicClock, timecode, two
from core.preferences import COMPRESSIONS, PORTS, Preferences, SCREENSHOT_CLIPBOARD, SCREENSHOT_FILE
from core.renderer import Renderer
from studio_mcp.qt import QtDispatcher
from studio_mcp.window import CLIENTS, HTTP, STDIO, ActionDigest, WindowServer, client_config_text
from core.version import VERSION

APP = "studio_render"
SCREEN_RATIO = 5 / 3
ASSET_MIME = "application/x-studio-render-asset"
ICON_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icons")

BG = "#1c1c1c"
PANEL = "#202020"
PANEL_2 = "#2b2b2b"
RAISED = "#373737"
LINE = "#3a3a3a"
FG = "#ffffff"
MUTED = "#c5c5c5"
FAINT = "#8a8a8a"
ACCENT = "#4cc2ff"
ICON_REST = "#9aa3b0"
DANGER = "#e85c5c"
WARNING = "#f0b44c"
# Badge of each template lock: icon, text, color
LOCK_BADGES = {
    assets_module.LOCKED: ("lock", "locked", DANGER),
    assets_module.REPLACE_ONLY: ("lock_replace", "replace only", WARNING),
}
CLIP_ANIM = "#2f6a8f"
CLIP_FX = "#2c7d8c"
CLIP_CAM = ("#5a5f6b", "#4f5460")
CLIP_PLAN = ("#3d3d3d", "#343434")
CLIP_IMAGE = "#7a55a8"
CLIP_TEXT = "#9a6e2a"

KIND_ICONS = {
    assets_module.ANIMATION: "animation", assets_module.SKELETON: "skeleton", assets_module.IMAGE: "image",
    assets_module.CAMERA: "camera", assets_module.SQUIRREL: "squirrel", assets_module.LIGHT: "light",
    assets_module.OTHER: "other", assets_module.MODEL: "other", assets_module.PACKAGE: "other",
    assets_module.CUSTOM: "skeleton", assets_module.TEXT: "text",
}

STYLE = f"""
QMainWindow, QWidget#root {{ background: {BG}; }}
QMenuBar {{ background: {PANEL}; border-bottom: 1px solid {LINE}; padding: 4px 6px; }}
QMenuBar::item {{ padding: 5px 9px; border-radius: 4px; color: {MUTED}; background: transparent; }}
QMenuBar::item:selected, QMenuBar::item:pressed {{ background: {RAISED}; color: {FG}; }}
QMenu {{ background: {PANEL_2}; border: 1px solid {LINE}; border-radius: 6px; padding: 4px; }}
QMenu::item {{ padding: 6px 28px 6px 26px; border-radius: 4px; color: {FG}; }}
QMenu::item:selected {{ background: {RAISED}; }}
QMenu::item:disabled {{ color: {FAINT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 2px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 6px; }}
QSplitter::handle {{ background: {PANEL}; }}
QSplitter::handle:horizontal {{ border-left: 1px solid {LINE}; width: 5px; }}
QSplitter::handle:vertical {{ border-top: 1px solid {LINE}; height: 5px; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
QWidget#panelHead {{ background: {PANEL}; border-bottom: 1px solid {LINE}; }}
QWidget#transport {{ background: {PANEL}; border-top: 1px solid {LINE}; }}
QLabel#panelTitle {{ font-size: 8pt; font-weight: 600; letter-spacing: 1px; color: {MUTED}; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#version {{ color: {MUTED}; font-size: 11px; }}
QLineEdit {{ background: {BG}; border: 1px solid {LINE}; border-radius: 4px; padding: 3px 8px; color: {FG}; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit#rename {{ border: 1px solid {ACCENT}; border-radius: 3px; padding: 1px 4px; }}
QPushButton#importButton, QToolButton#speed {{ background: {PANEL_2}; border: 1px solid {LINE}; border-radius: 4px;
    padding: 3px 9px; color: {FG}; }}
QPushButton#importButton:hover, QToolButton#speed:hover {{ background: {RAISED}; }}
QToolButton#speed::menu-indicator {{ image: none; width: 0; }}
QPushButton#seg {{ background: {PANEL_2}; border: 1px solid {LINE}; padding: 3px 10px; color: {MUTED}; }}
QPushButton#seg:checked {{ background: {RAISED}; color: {FG}; }}
QPushButton#segLeft {{ background: {PANEL_2}; border: 1px solid {LINE}; border-top-left-radius: 4px;
    border-bottom-left-radius: 4px; padding: 3px 10px; color: {MUTED}; }}
QPushButton#segRight {{ background: {PANEL_2}; border: 1px solid {LINE}; border-left: 0; border-top-right-radius: 4px;
    border-bottom-right-radius: 4px; padding: 3px 10px; color: {MUTED}; }}
QPushButton#segLeft:checked, QPushButton#segRight:checked {{ background: {RAISED}; color: {FG}; }}
QCheckBox {{ color: {MUTED}; spacing: 6px; }}
QToolButton#tool {{ border: 1px solid transparent; border-radius: 5px; background: transparent; color: {MUTED}; padding: 0 6px; }}
QToolButton#tool:hover {{ background: {RAISED}; border-color: {LINE}; color: {FG}; }}
QToolButton#head {{ border: 0; border-radius: 4px; background: transparent; }}
QToolButton#head:hover {{ background: {RAISED}; }}
QToolButton#play {{ border: 0; border-radius: 19px; background: {ACCENT}; }}
QToolButton#play:hover {{ background: #7fd3ff; }}
QComboBox#engine {{ background: {PANEL_2}; border: 1px solid {LINE}; border-radius: 4px; padding: 3px 8px; color: {FG}; min-width: 230px; }}
QScrollArea {{ border: 0; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 12px; margin: -5px 0; border-radius: 6px; }}
QLabel#toast {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 6px; padding: 7px 12px; color: {FG}; }}
QLabel#overlay {{ background: rgba(10, 12, 16, 158); padding: 2px 6px; border-radius: 3px; color: #e8edf5; }}
QToolTip {{ background: {PANEL_2}; color: {FG}; border: 1px solid {LINE}; }}
QWidget#templateBar {{ background: {PANEL_2}; border-top: 1px solid {LINE}; border-left: 3px solid {ACCENT}; }}
QLabel#templateName {{ color: {FG}; font-weight: 600; }}
QLabel#templateTag {{ color: {ACCENT}; font-size: 8pt; font-weight: 600; letter-spacing: 1px; }}
"""


def mono_font(pixel_size=11, weight=QtGui.QFont.Medium):
    font = QtGui.QFont()
    font.setFamilies(["Cascadia Mono", "Consolas", "Courier New"])
    font.setPixelSize(pixel_size)
    font.setWeight(weight)
    font.setStyleHint(QtGui.QFont.Monospace)
    return font


# Icons

_svg_cache = {}
_pixmap_cache = {}


def svg_source(name):
    if name not in _svg_cache:
        with open(os.path.join(ICON_FOLDER, name + ".svg"), "r", encoding="utf-8") as stream:
            _svg_cache[name] = stream.read()
    return _svg_cache[name]


def svg_renderer(name, color):
    key = (name, color)
    if key not in _pixmap_cache:
        _pixmap_cache[key] = QSvgRenderer(QtCore.QByteArray(svg_source(name).replace("currentColor", color).encode("utf-8")))
    return _pixmap_cache[key]


def draw_icon(painter, name, color, rect):
    """Draws an icon in rect, keeping its aspect ratio."""
    renderer = svg_renderer(name, color)
    box = renderer.viewBoxF()
    if box.width() <= 0 or box.height() <= 0:
        return
    scale = min(rect.width() / box.width(), rect.height() / box.height())
    width, height = box.width() * scale, box.height() * scale
    target = QtCore.QRectF(rect.x() + (rect.width() - width) / 2, rect.y() + (rect.height() - height) / 2, width, height)
    renderer.render(painter, target)


def icon(name, color=FG, size=16):
    result = QtGui.QIcon()
    for scale in (1, 2):
        pixmap = QtGui.QPixmap(size * scale, size * scale)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        draw_icon(painter, name, color, QtCore.QRectF(0, 0, size * scale, size * scale))
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        result.addPixmap(pixmap)
    return result


def themed_icon(name, rest=MUTED, hover=FG, size=16):
    result = icon(name, rest, size)
    active = icon(name, hover, size)
    for pixmap_size in (QtCore.QSize(size, size), QtCore.QSize(size * 2, size * 2)):
        result.addPixmap(active.pixmap(pixmap_size), QtGui.QIcon.Active)
    return result


def tool_button(name, tip, size=16, object_name="tool", text=None, color=MUTED, hover=FG):
    button = QtWidgets.QToolButton()
    button.setObjectName(object_name)
    button.setIcon(themed_icon(name, color, hover, size))
    button.setIconSize(QtCore.QSize(size, size))
    button.setToolTip(tip)
    button.setCursor(QtCore.Qt.PointingHandCursor)
    button.setFocusPolicy(QtCore.Qt.NoFocus)
    if text:
        button.setText(text)
        button.setFont(mono_font(11))
    return button


# Player


# Longest stretch of idle work (GPU uploads, poses) between two events of the window, in seconds
PREPARE_SLICE = 0.02


class GLView(QOpenGLWidget):
    """The 3D view: the game camera of the scene, or the free camera (the CameraState of the controller)."""
    drawn = QtCore.Signal()

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.renderer = None
        self.overlays = None
        self.ctx = None
        self._last = None
        self._prepare = []
        self._prepare_timer = QtCore.QTimer(self, singleShot=True, interval=0)
        self._prepare_timer.timeout.connect(self._prepare_step)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.setMinimumSize(100, 60)

    @property
    def scene(self):
        return self.window_.scene

    @property
    def frame(self):
        return self.window_.frame

    @property
    def camera(self):
        return self.window_.controller.camera

    @property
    def view(self):
        return self.camera.view

    @property
    def game_camera(self):
        return self.camera.mode == GAME

    @property
    def draw_outlines(self):
        return self.window_.controller.outlines

    @property
    def fragment_lighting(self):
        return self.window_.controller.lighting

    def initializeGL(self):
        self.ctx = moderngl.create_context()
        self.renderer = Renderer(self.ctx)
        self.overlays = OverlayRenderer(self.ctx)

    def release_scene(self):
        if self.renderer is None:
            return
        self.makeCurrent()
        self.renderer.release_scene()
        self.overlays.release_textures()
        self.doneCurrent()

    def queue_prepare(self):
        """In idle time, what the scene needs to be drawn (programs, buffers, textures), then the poses of every
        frame: the first playback runs as fast as the next ones."""
        scene = self.scene
        work = []
        for entry in scene.entries:
            for _, mesh, _, _, outline, _ in entry.draw_order:
                work.append(("mesh", entry, mesh, outline is not None))
        frames = max(scene.frame_count, 0) + 1
        for entry in scene.entries:
            if entry.model.bones and entry.animations:
                work.append(("poses", entry, 0, frames))
        self._prepare = work
        self._prepare_timer.start()

    def _prepare_step(self):
        if not self._prepare:
            return
        scene = self.scene
        deadline = time.perf_counter() + PREPARE_SLICE
        current = False
        try:
            while self._prepare and time.perf_counter() < deadline:
                work = self._prepare[0]
                if work[1] not in scene.entries:
                    self._prepare.pop(0)
                    continue
                if work[0] == "mesh":
                    if self.renderer is None:
                        break
                    if not current:
                        self.makeCurrent()
                        current = True
                    self._prepare.pop(0)
                    self.renderer.draw_outlines = self.draw_outlines
                    self.renderer.fragment_lighting = self.fragment_lighting
                    self.renderer.prepare(work[1], work[2], work[3])
                else:
                    if getattr(self.window_, "playing", False):
                        # The playback evaluates the poses itself, the window keeps its time for the frames
                        break
                    _, entry, frame, frames = work
                    mapped = scene.animation_frames(entry, float(frame))["bone"]
                    entry.pose.update(entry.animations, mapped)
                    if frame + 1 < frames:
                        self._prepare[0] = ("poses", entry, frame + 1, frames)
                    else:
                        self._prepare.pop(0)
        except Exception:
            traceback.print_exc()
            self._prepare = []
        finally:
            if current:
                self.doneCurrent()
        if self._prepare:
            waiting = self.renderer is None or (self._prepare[0][0] == "poses" and getattr(self.window_, "playing", False))
            self._prepare_timer.start(250 if waiting else 0)

    def game_pose(self):
        return self.scene.camera_at(self.frame) if self.game_camera else None

    def apply_camera(self, view, width, height):
        view.width, view.height = width, height
        pose = self.scene.camera_at(self.frame) if self.game_camera else None
        if pose is not None:
            view.update_game(*pose, far=self.scene.game_camera_far)
        else:
            view.update_orbit()

    def paintGL(self):
        if self.ctx is None:
            return
        ratio = self.devicePixelRatioF()
        width, height = max(int(self.width() * ratio), 1), max(int(self.height() * ratio), 1)
        fbo = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
        fbo.viewport = (0, 0, width, height)
        self.apply_camera(self.view, width, height)
        self.renderer.draw_outlines = self.draw_outlines
        self.renderer.fragment_lighting = self.fragment_lighting
        try:
            self.renderer.render(fbo, self.scene, self.view, float(self.frame))
            self.overlays.draw(fbo, self.window_.project.layers_at(self.frame))
        except Exception:
            traceback.print_exc()
        self.drawn.emit()

    def _free(self):
        """The first gesture in game camera mode goes free, from where the game camera is."""
        if self.game_camera:
            self.camera.set_mode(FREE, keep_view=True)
            self.view.width, self.view.height = max(self.width(), 1), max(self.height(), 1)
            self.view.update_orbit()

    def mousePressEvent(self, event):
        if event.button() in (QtCore.Qt.LeftButton, QtCore.Qt.RightButton):
            self._last = event.position()
            self._free()

    def mouseMoveEvent(self, event):
        if self._last is None:
            return
        delta = event.position() - self._last
        self._last = event.position()
        if event.buttons() & QtCore.Qt.LeftButton:
            self.camera.drag(delta.x(), delta.y())
        elif event.buttons() & QtCore.Qt.RightButton:
            self.camera.drag(delta.x(), delta.y(), pan=True)

    def mouseReleaseEvent(self, event):
        self._last = None

    def contextMenuEvent(self, event):
        event.accept()

    def wheelEvent(self, event):
        self._free()
        self.camera.wheel(event.angleDelta().y() / 120.0)


class LayerEditor(QtWidgets.QWidget):
    """Over the 3D view: click a picture of the timeline to select it (frame and corner handles), drag it to move it,
    drag a corner to resize it (Shift: without keeping its proportions). Elsewhere, the mouse drives the camera."""
    HANDLE = 9
    MINIMUM = 4.0       # smallest side, in pixels of the 3DS screen

    def __init__(self, window, gl):
        super().__init__()
        self.window_ = window
        self.gl = gl
        self._drag = None           # (mode, layer, press in screen pixels, rectangle at the press)
        self._camera = False        # the press went to the 3D view
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)

    def scale(self):
        return self.width() / images.SCREEN[0]

    def rect_of(self, layer):
        scale = self.scale()
        return QtCore.QRectF(layer.x * scale, layer.y * scale, layer.width * scale, layer.height * scale)

    def shown(self):
        return self.window_.project.layers_at(self.window_.frame)

    @staticmethod
    def corners(rect):
        return [rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()]

    def hit(self, position):
        """(mode, layer): a corner (0 to 3) of the selected layer, else "move" and the top layer under the mouse."""
        shown = self.shown()
        selected = self.window_.selected_layer
        if selected in shown:
            for index, corner in enumerate(self.corners(self.rect_of(selected))):
                if abs(position.x() - corner.x()) <= self.HANDLE and abs(position.y() - corner.y()) <= self.HANDLE:
                    return index, selected
        for layer in reversed(shown):
            if self.rect_of(layer).contains(position):
                return "move", layer
        return None, None

    def paintEvent(self, event):
        layer = self.window_.selected_layer
        if layer is None or layer not in self.shown():
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = self.rect_of(layer)
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 150), 3))
        painter.drawRect(rect)
        painter.setPen(QtGui.QPen(QtGui.QColor(ACCENT), 1.5, QtCore.Qt.DashLine))
        painter.drawRect(rect)
        painter.setPen(QtGui.QPen(QtGui.QColor(ACCENT), 1.5))
        painter.setBrush(QtGui.QColor(FG))
        half = self.HANDLE / 2
        for corner in self.corners(rect):
            painter.drawRect(QtCore.QRectF(corner.x() - half, corner.y() - half, half * 2, half * 2))

    @staticmethod
    def _cursor(mode):
        if mode == "move":
            return QtCore.Qt.SizeAllCursor
        if mode in (0, 2):
            return QtCore.Qt.SizeFDiagCursor
        if mode in (1, 3):
            return QtCore.Qt.SizeBDiagCursor
        return QtCore.Qt.ArrowCursor

    def mousePressEvent(self, event):
        position = event.position()
        if event.button() == QtCore.Qt.LeftButton:
            mode, layer = self.hit(position)
            if layer is not None:
                self.window_.select_layer(layer)
                self._drag = (mode, layer, position / self.scale(), (layer.x, layer.y, layer.width, layer.height))
                self.setCursor(QtCore.Qt.ClosedHandCursor if mode == "move" else self._cursor(mode))
                return
            if self.window_.selected_layer is not None:
                self.window_.select_layer(None)
        self._camera = True
        self.gl.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        position = event.position()
        if self._drag is not None:
            self._drag_to(position / self.scale(), bool(event.modifiers() & QtCore.Qt.ShiftModifier))
            return
        if self._camera:
            self.gl.mouseMoveEvent(event)
            return
        self.setCursor(self._cursor(self.hit(position)[0]))

    def _drag_to(self, point, free):
        mode, layer, press, (x, y, width, height) = self._drag
        controller = self.window_.controller
        if mode == "move":
            controller.layer_update(layer.asset.path, x=x + point.x() - press.x(), y=y + point.y() - press.y())
        else:
            # The opposite corner stays where it is
            corners = [(x, y), (x + width, y), (x + width, y + height), (x, y + height)]
            anchor_x, anchor_y = corners[(mode + 2) % 4]
            new_width = max(self.MINIMUM, abs(point.x() - anchor_x))
            new_height = max(self.MINIMUM, abs(point.y() - anchor_y))
            if not free:
                factor = max(new_width / width, new_height / height)
                new_width, new_height = max(self.MINIMUM, width * factor), max(self.MINIMUM, height * factor)
            controller.layer_update(layer.asset.path, x=anchor_x - new_width if mode in (0, 3) else anchor_x,
                                    y=anchor_y - new_height if mode in (0, 1) else anchor_y,
                                    width=new_width, height=new_height)

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self.setCursor(self._cursor(self.hit(event.position())[0]))
            self.window_.layers_changed()
            return
        if self._camera:
            self._camera = False
            self.gl.mouseReleaseEvent(event)

    def wheelEvent(self, event):
        self.gl.wheelEvent(event)

    def contextMenuEvent(self, event):
        _, layer = self.hit(QtCore.QPointF(event.pos()))
        event.accept()
        if layer is not None:
            self.window_.select_layer(layer)
            self.window_.layer_menu(layer, event.globalPos())

    def keyPressEvent(self, event):
        layer = self.window_.selected_layer
        if layer is not None and event.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            self.window_.remove_layer(layer)
            return
        super().keyPressEvent(event)


class Stage(QtWidgets.QWidget):
    """Keeps the 3D view at the 5:3 ratio of the 3DS screen, centred and as large as possible."""

    def __init__(self, gl, window):
        super().__init__()
        self.gl = gl
        self.setAutoFillBackground(True)
        palette = self.palette()
        palette.setColor(QtGui.QPalette.Window, QtGui.QColor(BG))
        self.setPalette(palette)
        gl.setParent(self)
        self.editor = LayerEditor(window, gl)
        self.editor.setParent(self)
        self.split_label = QtWidgets.QLabel(self, objectName="overlay")
        self.camera_label = QtWidgets.QLabel(self, objectName="overlay")
        for label in (self.split_label, self.camera_label):
            label.setFont(mono_font(11))
            label.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)

    def resizeEvent(self, event):
        width, height = max(self.width() - 28, 10), max(self.height() - 28, 6)
        width = min(width, int(height * SCREEN_RATIO))
        height = int(width / SCREEN_RATIO)
        self.gl.setGeometry((self.width() - width) // 2, (self.height() - height) // 2, width, height)
        self.editor.setGeometry(self.gl.geometry())
        self.place_overlays()

    def set_overlays(self, split, camera):
        for label, text in ((self.split_label, split), (self.camera_label, camera)):
            label.setText(text or "")
            label.setVisible(bool(text))
            label.adjustSize()
        self.place_overlays()

    def place_overlays(self):
        rect = self.gl.geometry()
        self.split_label.move(rect.x() + 10, rect.y() + 8)
        self.camera_label.move(rect.right() - 10 - self.camera_label.width(), rect.y() + 8)
        self.editor.raise_()
        self.split_label.raise_()
        self.camera_label.raise_()


class Transport(QtWidgets.QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("transport")
        self.setAttribute(QtCore.Qt.WA_StyledBackground)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 10)
        layout.setSpacing(4)

        info = QtWidgets.QVBoxLayout()
        info.setSpacing(0)
        self.timecode = QtWidgets.QLabel("00:00:00")
        self.timecode.setFont(mono_font(15))
        self.frame_label = QtWidgets.QLabel("frame 0 / 0 · 30 fps", objectName="muted")
        self.frame_label.setFont(mono_font(11, QtGui.QFont.Normal))
        info.addWidget(self.timecode)
        info.addWidget(self.frame_label)
        left = QtWidgets.QWidget()
        left.setLayout(info)
        layout.addWidget(left, 1)

        def button(name, tip, slot, text=None, text_after=False):
            widget = tool_button(name, tip, text=text)
            widget.setFixedHeight(30)
            if not text:
                widget.setFixedWidth(34)
            if text_after:
                widget.setLayoutDirection(QtCore.Qt.RightToLeft)
            if text:
                widget.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            widget.clicked.connect(slot)
            layout.addWidget(widget)
            return widget

        button("start", "Go to start (Home)", window.go_start)
        button("back10", "Back 10 s (J)", window.back_10, "10 s")
        button("previous", "Previous frame (←)", window.previous_frame)
        self.play = QtWidgets.QToolButton(objectName="play")
        self.play.setFixedSize(38, 38)
        self.play.setIconSize(QtCore.QSize(15, 15))
        self.play.setCursor(QtCore.Qt.PointingHandCursor)
        self.play.setFocusPolicy(QtCore.Qt.NoFocus)
        self.play.clicked.connect(window.toggle_play)
        layout.addSpacing(6)
        layout.addWidget(self.play)
        layout.addSpacing(6)
        self.set_playing(False)
        button("next", "Next frame (→)", window.next_frame)
        button("forward10", "Forward 10 s (L)", window.forward_10, "10 s", text_after=True)
        button("end", "Go to end (End)", window.go_end)

        right = QtWidgets.QHBoxLayout()
        right.setSpacing(8)
        right.addStretch(1)
        self.loop = QtWidgets.QToolButton(objectName="tool")
        self.loop.setCheckable(True)
        self.loop.setChecked(True)
        self.loop.setFixedSize(34, 30)
        self.loop.setIconSize(QtCore.QSize(16, 16))
        self.loop.setToolTip("Loop playback")
        self.loop.setFocusPolicy(QtCore.Qt.NoFocus)
        self.loop.toggled.connect(self._loop_icon)
        self._loop_icon(True)
        self.loop.toggled.connect(window.set_loop)
        right.addWidget(self.loop)

        self.speed = QtWidgets.QToolButton(objectName="speed")
        self.speed.setFont(mono_font(12))
        self.speed.setToolTip("Playback speed")
        self.speed.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.speed.setMinimumWidth(62)
        self.speed.setFocusPolicy(QtCore.Qt.NoFocus)
        menu = QtWidgets.QMenu(self.speed)
        group = QtGui.QActionGroup(menu)
        self.speed_actions = {}
        for value in SPEEDS:
            action = menu.addAction(f"{value:g}×")
            action.setCheckable(True)
            action.setChecked(value == 1.0)
            action.setFont(mono_font(12, QtGui.QFont.Normal))
            group.addAction(action)
            self.speed_actions[value] = action
            action.triggered.connect(lambda checked=False, v=value: window.set_speed(v))
        self.speed.setMenu(menu)
        self.speed.setText("1×")
        right.addWidget(self.speed)
        right_widget = QtWidgets.QWidget()
        right_widget.setLayout(right)
        layout.addWidget(right_widget, 1)

    def _loop_icon(self, on):
        self.loop.setIcon(icon("loop", ACCENT if on else FAINT))

    def set_playing(self, playing):
        self.play.setIcon(icon("pause" if playing else "play", "#002033", 15))
        self.play.setToolTip("Pause (Space)" if playing else "Play (Space)")


class PlayerPanel(QtWidgets.QWidget):
    def __init__(self, window):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        head = QtWidgets.QWidget(objectName="panelHead")
        head.setAttribute(QtCore.Qt.WA_StyledBackground)
        row = QtWidgets.QHBoxLayout(head)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(10)
        row.addWidget(QtWidgets.QLabel("PLAYER", objectName="panelTitle"))
        segment = QtWidgets.QHBoxLayout()
        segment.setSpacing(0)
        self.game_button = QtWidgets.QPushButton("Game camera", objectName="segLeft")
        self.free_button = QtWidgets.QPushButton("Free", objectName="segRight")
        group = QtWidgets.QButtonGroup(self)
        for button in (self.game_button, self.free_button):
            button.setCheckable(True)
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.setFocusPolicy(QtCore.Qt.NoFocus)
            group.addButton(button)
            segment.addWidget(button)
        self.game_button.setChecked(True)
        self.game_button.clicked.connect(lambda: window.set_game_camera(True))
        self.free_button.clicked.connect(lambda: window.set_game_camera(False))
        row.addLayout(segment)
        row.addStretch(1)
        self.outlines = QtWidgets.QCheckBox("Outlines")
        self.outlines.setChecked(True)
        # _success of the technique script: the game plays another branch when the technique fails
        success = QtWidgets.QHBoxLayout()
        success.setSpacing(0)
        self.success_button = QtWidgets.QPushButton("Success", objectName="segLeft")
        self.failure_button = QtWidgets.QPushButton("Failure", objectName="segRight")
        outcome = QtWidgets.QButtonGroup(self)
        for button in (self.success_button, self.failure_button):
            button.setCheckable(True)
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.setFocusPolicy(QtCore.Qt.NoFocus)
            button.setToolTip("_success of the technique script (SkillFunc): the if (_success) / else it runs")
            outcome.addButton(button)
            success.addWidget(button)
        self.success_button.setChecked(True)
        self.success_button.clicked.connect(lambda: window.set_success(True))
        self.failure_button.clicked.connect(lambda: window.set_success(False))
        row.addLayout(success)
        row.addSpacing(6)
        self.lighting = QtWidgets.QCheckBox("Fragment lighting")
        self.lighting.setChecked(True)
        for box in (self.outlines, self.lighting):
            box.setFocusPolicy(QtCore.Qt.NoFocus)
            row.addWidget(box)
        self.shot = tool_button("screenshot", "Take a screenshot of the player")
        self.shot.setFixedSize(30, 26)
        self.shot.clicked.connect(window.screenshot)
        row.addWidget(self.shot)
        layout.addWidget(head)

        self.gl = GLView(window)
        self.stage = Stage(self.gl, window)
        layout.addWidget(self.stage, 1)
        self.transport = Transport(window)
        layout.addWidget(self.transport)

    def set_game_camera(self, on):
        (self.game_button if on else self.free_button).setChecked(True)


# Assets


class Switch(QtWidgets.QAbstractButton):
    """An on/off switch: a track with a knob, the accent color when on."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.NoFocus)

    def sizeHint(self):
        return QtCore.QSize(36, 20)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        track = QtCore.QRectF(1, 2, 34, 16)
        painter.setPen(QtGui.QPen(QtGui.QColor(ACCENT if self.isChecked() else "#5a5a5a"), 1))
        painter.setBrush(QtGui.QColor(ACCENT if self.isChecked() else BG))
        painter.drawRoundedRect(track, 8, 8)
        knob = 12
        x = track.right() - knob - 2 if self.isChecked() else track.left() + 2
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(BG if self.isChecked() else MUTED))
        painter.drawEllipse(QtCore.QRectF(x, track.top() + 2, knob, knob))


class Tile(QtWidgets.QWidget):
    """A card: thumbnail (render of a model, or the icon of its kind) and file name."""
    NAME_HEIGHT = 40        # file name, then what it is linked to (empty when nothing)

    def __init__(self, panel, asset):
        super().__init__()
        self.panel = panel
        self.asset = asset
        self.hover = False
        self.drop_target = False
        self._press = None
        self.editor = None
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setAcceptDrops(True)
        project = panel.window_.project
        tip = asset.name
        if asset.kind == assets_module.CUSTOM:
            tip += "\nCustom object: " + ", ".join(member.name for member in asset.members)
        users = project.users_of(asset) if asset.parent is None else []
        if users:
            tip += "\nDrawn by the custom object " + ", ".join(user.name for user in users)
        if project.animatable(asset):
            animation = project.animation_of(asset)
            tip += f"\nAnimation: {animation.name}" if animation else "\nDrop an animation here (or this card on an animation)"
        elif asset.kind == assets_module.ANIMATION:
            targets = project.bound_targets(asset)
            tip += "\nAnimates " + ", ".join(t.name for t in targets) if targets else "\nDrop it on a custom object or an archive with an armature"
        if asset.is_picture:
            height, width = asset.image.shape[:2]
            what = f"Text · {asset.text['font']} · {asset.text['color']}" if asset.kind == assets_module.TEXT else "Image"
            tip += f"\n{what} · {width}×{height}"
            tip += ("\nIn the timeline" if project.layer_of(asset) is not None
                    else "\nDrag it into the timeline (or right click > Add to the timeline)")
        if asset.error:
            tip += "\n\n" + asset.error
        if project.reference is asset:
            tip += "\nReference script"
        if project.map is asset:
            tip += "\nMap: drawn before the other models"
        lock = project.lock_text(asset)
        if lock:
            tip += "\n\n" + lock[0].upper() + lock[1:]
        self.setToolTip(tip)

    @property
    def selected(self):
        return self.asset in self.panel.selection

    def thumb_height(self, width=None):
        return int(round(((width or self.width()) - 2) * 3 / 5))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.fillPath(path, QtGui.QColor(PANEL_2))

        thumb = QtCore.QRectF(rect.x(), rect.y(), rect.width(), self.thumb_height())
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(thumb, QtGui.QColor(BG))
        pixmap = self.panel.thumbnail(self.asset)
        member = self.asset.parent is None and bool(self.panel.window_.project.users_of(self.asset))
        if member:
            # Drawn by its custom object, not on its own
            painter.setOpacity(0.45)
        if pixmap is not None:
            scale = max(thumb.width() / pixmap.width(), thumb.height() / pixmap.height())
            width, height = pixmap.width() * scale, pixmap.height() * scale
            painter.drawPixmap(QtCore.QRectF(thumb.center().x() - width / 2, thumb.center().y() - height / 2, width, height),
                               pixmap, QtCore.QRectF(pixmap.rect()))
        else:
            name = KIND_ICONS.get(self.asset.kind, "other")
            color = ACCENT if self.hover or self.selected else ICON_REST
            share = 0.30 if name == "squirrel" else 0.46
            width = thumb.width() * share
            box = svg_renderer(name, color).viewBoxF()
            height = width * box.height() / box.width()
            area = QtCore.QRectF(thumb.center().x() - width / 2, thumb.center().y() - height / 2, width, height)
            if name == "squirrel":
                painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
            draw_icon(painter, name, color, area)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setOpacity(1.0)
        painter.setPen(QtGui.QPen(QtGui.QColor(LINE), 1))
        painter.drawLine(QtCore.QPointF(rect.left(), thumb.bottom() + 0.5), QtCore.QPointF(rect.right(), thumb.bottom() + 0.5))
        project = self.panel.window_.project
        right = rect.right() - 4
        lock = self.asset.lock or (self.asset.parent.lock if self.asset.parent is not None else None)
        if lock in LOCK_BADGES:
            right = self._lock_badge(painter, rect, right, *LOCK_BADGES[lock]) - 4
        if project.reference is self.asset:
            badge = QtCore.QRectF(right - 20, rect.top() + 4, 20, 18)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(0, 0, 0, 153))
            painter.drawRoundedRect(badge, 3, 3)
            draw_icon(painter, "star", ACCENT, badge.adjusted(3, 2, -3, -2))
        if self.asset.kind == assets_module.CUSTOM:
            self._flag(painter, rect, "object", MUTED)
        elif project.map is self.asset:
            self._flag(painter, rect, "map", ACCENT)
        elif self.asset.parent is None:
            users = project.users_of(self.asset)
            if users:
                self._flag(painter, rect, "in " + ", ".join(user.name for user in users), FAINT)
        painter.restore()

        if self.editor is None:
            painter.setFont(mono_font(11))
            painter.setPen(QtGui.QColor(FG))
            text_rect = QtCore.QRectF(rect.x() + 7, thumb.bottom() + 4, rect.width() - 14, 16)
            text = QtGui.QFontMetrics(painter.font()).elidedText(self.asset.name, QtCore.Qt.ElideRight, int(text_rect.width()))
            painter.drawText(text_rect, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, text)
            link = self.panel.link_text(self.asset)
            if link:
                painter.setFont(mono_font(10, QtGui.QFont.Normal))
                painter.setPen(QtGui.QColor(ACCENT))
                link_rect = text_rect.translated(0, 16)
                painter.drawText(link_rect, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                                 QtGui.QFontMetrics(painter.font()).elidedText(link, QtCore.Qt.ElideRight, int(link_rect.width())))

        if self.asset.error:
            pen = QtGui.QPen(QtGui.QColor(DANGER), 2 if self.selected else 1.5)
        elif self.panel.dragging is not None and self.panel.can_link(self.panel.dragging, self.asset) and not self.drop_target:
            # While a card is dragged, the cards it can be linked to are outlined
            pen = QtGui.QPen(QtGui.QColor(ACCENT), 1.5, QtCore.Qt.DashLine)
        elif self.selected or self.drop_target:
            pen = QtGui.QPen(QtGui.QColor(ACCENT), 2)
        elif self.hover:
            pen = QtGui.QPen(QtGui.QColor("#565656"), 1)
        else:
            pen = QtGui.QPen(QtGui.QColor(LINE), 1)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.NoBrush)
        inset = pen.widthF() / 2
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(inset, inset, -inset, -inset), 6, 6)

    def _lock_badge(self, painter, rect, right, icon_name, text, color):
        """Template lock in the top right corner: its icon only (the tooltip says what it allows). Returns its left."""
        badge = QtCore.QRectF(right - 22, rect.top() + 4, 22, 18)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(0, 0, 0, 170))
        painter.drawRoundedRect(badge, 3, 3)
        draw_icon(painter, icon_name, color, badge.adjusted(4, 2, -4, -2))
        return badge.left()

    def _flag(self, painter, rect, text, color, right=False):
        painter.setFont(mono_font(10))
        metrics = QtGui.QFontMetrics(painter.font())
        text = metrics.elidedText(text, QtCore.Qt.ElideRight, int(rect.width() * 0.6))
        width = metrics.horizontalAdvance(text) + 10
        x = rect.right() - 4 - width if right else rect.left() + 4
        badge = QtCore.QRectF(x, rect.top() + 4, width, 16)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(0, 0, 0, 160))
        painter.drawRoundedRect(badge, 3, 3)
        painter.setPen(QtGui.QColor(color))
        painter.drawText(badge, QtCore.Qt.AlignCenter, text)

    def enterEvent(self, event):
        self.hover = True
        self.update()

    def leaveEvent(self, event):
        self.hover = False
        self.update()

    def mousePressEvent(self, event):
        modifiers = event.modifiers()
        if event.button() == QtCore.Qt.LeftButton:
            if modifiers & QtCore.Qt.ControlModifier:
                self.panel.select(self.asset, "toggle")
            elif modifiers & QtCore.Qt.ShiftModifier:
                self.panel.select(self.asset, "range")
            else:
                self.panel.select(self.asset)
            self._press = event.position()
        elif event.button() == QtCore.Qt.RightButton:
            if not self.selected:
                self.panel.select(self.asset)
            self._press = None

    def mouseMoveEvent(self, event):
        if self._press is None or not (self.panel.linkable(self.asset) or self.asset.is_picture):
            return
        if (event.position() - self._press).manhattanLength() < QtWidgets.QApplication.startDragDistance():
            return
        self._press = None
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setData(ASSET_MIME, QtCore.QByteArray(str(self.asset.uid).encode()))
        drag.setMimeData(mime)
        pixmap = self.grab()
        drag.setPixmap(pixmap.scaledToWidth(min(pixmap.width(), 110), QtCore.Qt.SmoothTransformation))
        self.panel.set_dragging(self.asset)
        try:
            drag.exec(QtCore.Qt.LinkAction | QtCore.Qt.CopyAction)
        finally:
            self.panel.set_dragging(None)

    def mouseReleaseEvent(self, event):
        self._press = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.panel.window_.open_asset(self.asset)

    def contextMenuEvent(self, event):
        self.panel.context_menu(self.asset, event.globalPos())

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        if event.mimeData().hasFormat(ASSET_MIME):
            source = self.panel.asset_of(event.mimeData())
            if source is not None and self.panel.can_link(source, self.asset):
                event.setDropAction(QtCore.Qt.LinkAction)
                event.accept()
                self.drop_target = True
                self.update()
                return
        event.ignore()

    def dragLeaveEvent(self, event):
        self.drop_target = False
        self.update()

    def dropEvent(self, event):
        self.drop_target = False
        self.update()
        if event.mimeData().hasUrls():
            self.panel.window_.dropEvent(event)
            return
        source = self.panel.asset_of(event.mimeData())
        if source is not None:
            event.setDropAction(QtCore.Qt.LinkAction)
            event.accept()
            self.panel.link(source, self.asset)

    def edit_name(self):
        self.editor = RenameEdit(self, self.asset, self.panel)
        top = self.thumb_height() + 2
        self.editor.setGeometry(4, top, self.width() - 8, 20)
        self.editor.show()
        self.editor.setFocus()
        self.editor.selectAll()
        self.update()


class RenameEdit(QtWidgets.QLineEdit):
    """Edits a name in place: Enter keeps it, Escape cancels, leaving the field keeps it."""

    def __init__(self, parent, asset, panel):
        super().__init__(asset.name, parent)
        self.setObjectName("rename")
        self.setFont(mono_font(11))
        self.asset = asset
        self.panel = panel
        self.done = False

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            self.finish(True)
        elif event.key() == QtCore.Qt.Key_Escape:
            self.finish(False)
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.finish(True)

    def finish(self, commit):
        if self.done:
            return
        self.done = True
        name = self.text().strip()
        QtCore.QTimer.singleShot(0, lambda: self.panel.finish_rename(self.asset, name if commit else None))


class FolderHead(QtWidgets.QWidget):
    """Head of a package: arrow, name, rename and remove buttons, number of archives."""
    HEIGHT = 28

    def __init__(self, panel, asset):
        super().__init__()
        self.panel = panel
        self.asset = asset
        self.hover = False
        self.setFixedHeight(self.HEIGHT)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(6)
        self.caret = QtWidgets.QLabel("▾" if asset.expanded else "▸")
        self.caret.setFixedWidth(12)
        self.caret.setStyleSheet(f"color: {FAINT}; font-size: 10px;")
        layout.addWidget(self.caret)
        self.name = QtWidgets.QLabel(asset.name)
        self.name.setFont(mono_font(12))
        self.name.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Preferred)
        self.name_layout = layout
        layout.addWidget(self.name, 0)
        project = panel.window_.project
        rename = tool_button("pencil", "Rename", 13, "head", color=FAINT, hover=FG)
        rename.setFixedSize(22, 22)
        rename.clicked.connect(lambda: panel.start_rename(asset))
        rename.setEnabled(project.can_rename(asset))
        remove = tool_button("cross", "Remove", 13, "head", color=DANGER, hover="#ff6b6b")
        remove.setFixedSize(22, 22)
        remove.clicked.connect(lambda: panel.window_.remove_asset(asset))
        remove.setEnabled(project.can_remove(asset))
        if asset.lock:
            self.setToolTip(project.lock_text(asset))
        layout.addWidget(rename)
        layout.addWidget(remove)
        layout.addStretch(1)
        count = len(asset.children)
        self.count = QtWidgets.QLabel(f"{count} archive{'s' if count != 1 else ''}")
        self.count.setStyleSheet(f"color: {FAINT}; font-size: 8pt;")
        layout.addWidget(self.count)
        self.editor = None
        self._fit_name()

    def _fit_name(self):
        metrics = QtGui.QFontMetrics(self.name.font())
        self.name.setMinimumWidth(min(metrics.horizontalAdvance(self.asset.name) + 4, 160))
        self.name.setMaximumWidth(metrics.horizontalAdvance(self.asset.name) + 4)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if self.hover or self.panel.selected is self.asset:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(PANEL_2))
            painter.drawRoundedRect(QtCore.QRectF(self.rect()), 4, 4)

    def enterEvent(self, event):
        self.hover = True
        self.update()

    def leaveEvent(self, event):
        self.hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.panel.select(self.asset, refresh=False)
            self.asset.expanded = not self.asset.expanded
            self.panel.refresh()
        elif event.button() == QtCore.Qt.RightButton:
            self.panel.select(self.asset)

    def contextMenuEvent(self, event):
        self.panel.context_menu(self.asset, event.globalPos())

    def edit_name(self):
        self.editor = RenameEdit(self, self.asset, self.panel)
        self.editor.setFont(mono_font(12))
        index = self.name_layout.indexOf(self.name)
        self.name.hide()
        self.name_layout.insertWidget(index, self.editor, 1)
        self.editor.setFocus()
        self.editor.selectAll()


class AssetCanvas(QtWidgets.QWidget):
    """Lays out the cards and the package folders, the number of columns follows the width."""
    PADDING = 10
    GAP = 8
    CARD = 125

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.rows = []      # (widget, kind) in order: "tiles" lists or "head" widgets
        self.empty = QtWidgets.QLabel("No asset. Drop .xc, .pck, .nut or image files here.", self)
        self.empty.setStyleSheet(f"color: {FAINT};")

    def columns(self):
        return max(1, min(8, round(self.width() / self.CARD)))

    def set_rows(self, rows):
        for widgets, _ in self.rows:
            for widget in widgets if isinstance(widgets, list) else [widgets]:
                widget.hide()
                widget.deleteLater()
        self.rows = rows
        for widgets, _ in rows:
            for widget in widgets if isinstance(widgets, list) else [widgets]:
                widget.setParent(self)
                widget.show()
        self.empty.setVisible(not rows)
        self.relayout()

    def relayout(self):
        columns = self.columns()
        y = self.PADDING
        for widgets, indent in self.rows:
            left = self.PADDING + (indent and 26)
            width = self.width() - left - self.PADDING
            if isinstance(widgets, list):
                card = max(20, (width - self.GAP * (columns - 1)) / columns)
                height = 0
                for index, tile in enumerate(widgets):
                    row, column = divmod(index, columns)
                    height = tile.thumb_height(int(card)) + Tile.NAME_HEIGHT
                    tile.setGeometry(int(left + column * (card + self.GAP)), int(y + row * (height + self.GAP)), int(card), height)
                rows = (len(widgets) + columns - 1) // columns
                y += rows * height + max(rows - 1, 0) * self.GAP + (self.GAP if indent else 0) + self.GAP
            else:
                widgets.setGeometry(self.PADDING, y, self.width() - 2 * self.PADDING, FolderHead.HEIGHT)
                y += FolderHead.HEIGHT + 4
        self.empty.setGeometry(self.PADDING + 2, self.PADDING, self.width() - 2 * self.PADDING, 20)
        self.setMinimumHeight(y + self.PADDING)
        self.update()

    def resizeEvent(self, event):
        if event.oldSize().width() != event.size().width():
            self.relayout()

    def paintEvent(self, event):
        # The line along the archives of an open package
        painter = QtGui.QPainter(self)
        painter.setPen(QtGui.QPen(QtGui.QColor(LINE), 1))
        for widgets, indent in self.rows:
            if indent and isinstance(widgets, list) and widgets:
                top = widgets[0].y() - 4
                bottom = max(w.geometry().bottom() for w in widgets) + 8
                painter.drawLine(self.PADDING + 11, top, self.PADDING + 11, bottom)


class AssetPanel(QtWidgets.QWidget):
    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.selection = []         # selected assets, the last one clicked at the end
        self.dragging = None        # animation being dragged over the cards
        self._pixmaps = {}
        self.setMinimumWidth(200)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setAutoFillBackground(True)
        palette = self.palette()
        palette.setColor(QtGui.QPalette.Window, QtGui.QColor(PANEL))
        self.setPalette(palette)

        head = QtWidgets.QWidget(objectName="panelHead")
        head.setAttribute(QtCore.Qt.WA_StyledBackground)
        row = QtWidgets.QHBoxLayout(head)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(8)
        row.addWidget(QtWidgets.QLabel("ASSETS", objectName="panelTitle"))
        row.addStretch(1)
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("Filter")
        self.filter.setClearButtonEnabled(True)
        # Files dropped on the field are imported by the window, not typed in
        self.filter.setAcceptDrops(False)
        # Keys like F, J, L and Space drive the player until the field is clicked
        self.filter.setFocusPolicy(QtCore.Qt.ClickFocus)
        self.filter.setMaximumWidth(200)
        self.filter.textChanged.connect(self.refresh)
        row.addWidget(self.filter, 1)
        self.import_button = QtWidgets.QPushButton("+ Import", objectName="importButton")
        self.import_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.import_button.clicked.connect(window.import_dialog)
        row.addWidget(self.import_button)
        self.text_button = QtWidgets.QPushButton("+ Add text", objectName="importButton")
        self.text_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.text_button.setToolTip("A text drawn with a font of the game, to put in the timeline")
        self.text_button.clicked.connect(window.add_text_dialog)
        row.addWidget(self.text_button)
        layout.addWidget(head)

        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.canvas = AssetCanvas(self)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)

        # Shown while several cards are selected: what can be done with them
        self.selection_bar = QtWidgets.QWidget(objectName="transport")
        self.selection_bar.setAttribute(QtCore.Qt.WA_StyledBackground)
        bar = QtWidgets.QHBoxLayout(self.selection_bar)
        bar.setContentsMargins(10, 6, 10, 6)
        bar.setSpacing(8)
        self.selection_label = QtWidgets.QLabel(objectName="muted")
        bar.addWidget(self.selection_label, 1)
        self.group_button = QtWidgets.QPushButton("Group as custom object…", objectName="importButton")
        self.group_button.setCursor(QtCore.Qt.PointingHandCursor)
        self.group_button.setToolTip("Draw the selected models together as one object, animated as one (Ctrl+G)")
        self.group_button.clicked.connect(lambda: window.group_selection())
        bar.addWidget(self.group_button)
        layout.addWidget(self.selection_bar)
        self.selection_bar.hide()

        # Shown in a template project only: its name and, when it links animations, the swap switch
        self.template_bar = QtWidgets.QWidget(objectName="templateBar")
        self.template_bar.setAttribute(QtCore.Qt.WA_StyledBackground)
        bar = QtWidgets.QHBoxLayout(self.template_bar)
        bar.setContentsMargins(10, 7, 12, 7)
        bar.setSpacing(8)
        bar.addWidget(QtWidgets.QLabel("TEMPLATE", objectName="templateTag"))
        self.template_name = QtWidgets.QLabel(objectName="templateName")
        bar.addWidget(self.template_name)
        bar.addStretch(1)
        self.swap_label = QtWidgets.QLabel(objectName="muted")
        bar.addWidget(self.swap_label)
        self.swap = Switch()
        self.swap.toggled.connect(lambda on: window.set_swapped(on))
        self.swap_label.mousePressEvent = lambda event: self.swap.toggle()
        bar.addWidget(self.swap)
        layout.addWidget(self.template_bar)
        self.template_bar.hide()

        version = QtWidgets.QLabel(f"studio_render {VERSION}", objectName="version")
        version.setContentsMargins(12, 4, 12, 6)
        layout.addWidget(version)

        for keys, slot in (("F2", self._rename_selected), (QtGui.QKeySequence.Delete, self._remove_selected),
                           ("Return", self._open_selected), ("Enter", self._open_selected),
                           ("Ctrl+G", lambda: window.group_selection()), ("Ctrl+A", self._select_all)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(keys), self)
            shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)

    # Content

    def thumbnail(self, asset):
        if not asset.thumbnail:
            return None
        key = (asset.uid, id(asset.thumbnail))
        if key not in self._pixmaps:
            pixmap = QtGui.QPixmap()
            pixmap.loadFromData(asset.thumbnail, "PNG")
            self._pixmaps[key] = pixmap if not pixmap.isNull() else None
        return self._pixmaps[key]

    def visible_asset(self, asset):
        return self.window_.preferences.squirrel or asset.kind != assets_module.SQUIRREL

    def refresh(self):
        project = self.window_.project
        query = self.filter.text().strip().lower()

        def match(asset):
            return not query or query in asset.name.lower()

        # Custom objects first, then the files in import order
        top = [a for a in project.items if not a.is_package and self.visible_asset(a) and match(a)]
        top.sort(key=lambda a: a.kind != assets_module.CUSTOM)
        top = [Tile(self, a) for a in top]
        rows = [(top, 0)] if top else []
        for package in (a for a in project.items if a.is_package):
            children = [c for c in package.children if self.visible_asset(c) and (match(c) or match(package))]
            if not children and not match(package):
                continue
            rows.append((FolderHead(self, package), 0))
            if package.expanded and children:
                rows.append(([Tile(self, c) for c in children], 1))
        existing = set(map(id, project.walk()))
        self.selection = [a for a in self.selection if id(a) in existing]
        self.canvas.set_rows(rows)
        self._update_selection_bar()
        self._update_template_bar()

    def _update_template_bar(self):
        template = self.window_.project.template
        self.template_bar.setVisible(template is not None)
        if template is None:
            return
        self.template_name.setText(template.name)
        accepted = template.accepted()
        self.template_bar.setToolTip(f"Template project {template.name}" + (f"\nImports: {accepted}" if accepted else ""))
        swap = bool(template.slots)
        self.swap_label.setVisible(swap)
        self.swap.setVisible(swap)
        if swap:
            self.swap_label.setText(template.swap_label)
            tip = "Links the animations of the .pck the other way round:\n" + "\n".join(
                f"{slot['target']}: {slot.get('swapped' if not template.swapped else 'archive', '')}" for slot in template.slots)
            self.swap.setToolTip(tip)
            self.swap_label.setToolTip(tip)
            self.swap.blockSignals(True)
            self.swap.setChecked(template.swapped)
            self.swap.blockSignals(False)

    @property
    def selected(self):
        return self.selection[-1] if self.selection else None

    @selected.setter
    def selected(self, asset):
        self.selection = [asset] if asset is not None else []

    def repaint_tiles(self):
        for child in self.canvas.findChildren(Tile):
            child.update()

    def ordered_tiles(self):
        return sorted(self.canvas.findChildren(Tile), key=lambda tile: (tile.y(), tile.x()))

    def select(self, asset, mode="single", refresh=True):
        """single: only this asset; toggle (Ctrl+click): add or take it out; range (Shift+click): from the last one."""
        if mode == "toggle":
            if asset in self.selection:
                self.selection.remove(asset)
            else:
                self.selection.append(asset)
        elif mode == "range" and self.selection:
            order = [tile.asset for tile in self.ordered_tiles()]
            anchor = self.selection[-1]
            if anchor in order and asset in order:
                a, b = sorted((order.index(anchor), order.index(asset)))
                span = order[a:b + 1]
                self.selection = [x for x in self.selection if x not in span] + [x for x in span if x is not asset] + [asset]
            else:
                self.selection = [asset]
        else:
            self.selection = [asset]
        self.setFocus()
        self.repaint_tiles()
        for head in self.canvas.findChildren(FolderHead):
            head.update()
        self._update_selection_bar()

    def _select_all(self):
        self.selection = [tile.asset for tile in self.ordered_tiles()]
        self.repaint_tiles()
        self._update_selection_bar()

    def _update_selection_bar(self):
        count = len(self.selection)
        groupable = [a for a in self.selection if self.window_.project.groupable(a)]
        self.selection_bar.setVisible(count > 1)
        self.selection_label.setText(f"{count} selected")
        self.group_button.setEnabled(len(groupable) >= 2)

    def set_dragging(self, asset):
        self.dragging = asset
        self.repaint_tiles()

    def linkable(self, asset):
        """Cards that can be dragged to link: animations, and what an animation can drive."""
        return asset.kind == assets_module.ANIMATION or self.window_.project.animatable(asset)

    def can_link(self, dragged, target):
        project = self.window_.project
        if dragged.kind == assets_module.ANIMATION:
            return project.animatable(target)
        return project.animatable(dragged) and target.kind == assets_module.ANIMATION

    def link(self, dragged, target):
        """Either direction: an animation dropped on an object, or an object dropped on an animation."""
        if dragged.kind == assets_module.ANIMATION:
            self.window_.set_animation(target, dragged)
        else:
            self.window_.set_animation(dragged, target)

    def link_text(self, asset):
        """Second line of a card: the animation of an object, or the objects an animation drives."""
        project = self.window_.project
        if asset.kind == assets_module.ANIMATION:
            return ", ".join(target.stem for target in project.bound_targets(asset))
        if project.animatable(asset):
            animation = project.animation_of(asset)
            return animation.stem if animation is not None else ""
        return ""

    def targets_menu(self, menu, animation):
        """Animate ▸ the custom objects and archives with an armature, those it drives checked."""
        window = self.window_
        project = window.project
        submenu = menu.addMenu("Animate")
        targets = [a for a in project.items if project.animatable(a)]
        targets.sort(key=lambda a: a.kind != assets_module.CUSTOM)
        for target in targets:
            linked = project.animation_of(target) is animation
            other = project.animation_of(target)
            label = target.name + (f"   (now {other.stem})" if other is not None and not linked else "")
            action = submenu.addAction(label, lambda t=target, on=linked: window.set_animation(t, None if on else animation))
            action.setCheckable(True)
            action.setChecked(linked)
        if not targets:
            hint = submenu.addAction("Group models into a custom object first (Ctrl+G)")
            hint.setEnabled(False)

    def asset_of(self, mime):
        try:
            uid = int(bytes(mime.data(ASSET_MIME)).decode())
        except ValueError:
            return None
        return next((a for a in self.window_.project.walk() if a.uid == uid), None)

    def widget_of(self, asset):
        for widget in self.canvas.findChildren(Tile) + self.canvas.findChildren(FolderHead):
            if widget.asset is asset:
                return widget
        return None

    # Rename and remove

    def start_rename(self, asset):
        widget = self.widget_of(asset)
        if widget is None:
            return
        if not self.window_.project.can_rename(asset):
            self.window_.show_toast(f"<b style='color:{ACCENT}'>{asset.name}</b> keeps its name: the template needs it")
            return
        self.select(asset)
        widget.edit_name()

    def finish_rename(self, asset, name):
        if name:
            self.window_.rename_asset(asset, name)
        else:
            self.refresh()

    def _rename_selected(self):
        if self.selected is not None:
            self.start_rename(self.selected)

    def _open_selected(self):
        if self.selected is not None and not self.selected.is_package:
            self.window_.open_asset(self.selected)

    def _remove_selected(self):
        project = self.window_.project
        kept = [asset for asset in self.selection if not project.can_remove(asset)]
        for asset in [asset for asset in self.selection if asset not in kept]:
            self.window_.remove_asset(asset)
        if kept:
            names = ", ".join(asset.name for asset in kept)
            self.window_.show_toast(f"Locked by the template, not removed: <b style='color:{ACCENT}'>{names}</b>")

    def animation_menu(self, menu, target):
        """Animation ▸ None / the animations of the project, the current one checked."""
        window = self.window_
        project = window.project
        current = project.animation_of(target)
        submenu = menu.addMenu("Animation")
        group = QtGui.QActionGroup(submenu)
        none = submenu.addAction("None", lambda: window.set_animation(target, None))
        none.setCheckable(True)
        none.setChecked(current is None)
        group.addAction(none)
        animations = project.animations()
        if animations:
            submenu.addSeparator()
        for animation in animations:
            action = submenu.addAction(animation.path, lambda a=animation: window.set_animation(target, a))
            action.setCheckable(True)
            action.setChecked(animation is current)
            group.addAction(action)
        if not animations:
            hint = submenu.addAction("Import an archive with animations (.pck, .xc)")
            hint.setEnabled(False)

    def context_menu(self, asset, position):
        window = self.window_
        project = window.project
        menu = QtWidgets.QMenu(self)
        if len(self.selection) > 1 and asset in self.selection:
            count = len(self.selection)
            group = menu.addAction("Group as custom object…\tCtrl+G", window.group_selection)
            group.setEnabled(sum(1 for a in self.selection if project.groupable(a)) >= 2)
            menu.addSeparator()
            removable = sum(1 for a in self.selection if project.can_remove(a))
            if removable == count:
                menu.addAction(f"Remove {count} assets\tDel", self._remove_selected)
            else:
                remove = menu.addAction(f"Remove {removable} of {count} assets ({count - removable} locked)\tDel",
                                        self._remove_selected)
                remove.setEnabled(removable > 0)
            menu.exec(position)
            return
        if not asset.is_package:
            opened = menu.addAction("Edit text…\tEnter" if asset.kind == assets_module.TEXT else "Open\tEnter",
                                    lambda: window.open_asset(asset))
            opened.setEnabled(asset_windows.can_open(asset))
            menu.addSeparator()
        rename = menu.addAction("Rename\tF2", lambda: self.start_rename(asset))
        rename.setEnabled(project.can_rename(asset))
        if asset.kind != assets_module.CUSTOM:
            replace = menu.addAction("Replace…", lambda: window.replace_dialog(asset))
            replace.setEnabled(project.can_replace(asset))
        if project.can_remove(asset):
            menu.addAction("Remove\tDel" if asset.kind != assets_module.CUSTOM else "Remove (keeps its parts)\tDel",
                           lambda: window.remove_asset(asset))
        lock = project.lock_text(asset)
        if lock:
            # Says why the actions above are greyed out
            note = menu.addAction(icon("lock" if asset.lock == assets_module.LOCKED or asset.parent is not None else "lock_replace",
                                       LOCK_BADGES.get(asset.lock or (asset.parent.lock if asset.parent else None), ("", "", FAINT))[2]),
                                  lock[0].upper() + lock[1:])
            note.setEnabled(False)
        if export_module.asset_formats(asset):
            menu.addSeparator()
            menu.addAction("Export…", lambda: window.export_asset(asset))
        if project.animatable(asset):
            menu.addSeparator()
            self.animation_menu(menu, asset)
        elif asset.kind == assets_module.ANIMATION:
            menu.addSeparator()
            self.targets_menu(menu, asset)
        if project.can_be_map(asset):
            menu.addSeparator()
            labelled = project.map is asset
            label = menu.addAction("Map", lambda: window.set_map(None if labelled else asset))
            label.setCheckable(True)
            label.setChecked(labelled)
        if asset.is_picture:
            menu.addSeparator()
            if project.layer_of(asset) is None:
                menu.addAction("Add to the timeline", lambda: window.add_layer(asset))
            else:
                menu.addAction("Remove from the timeline", lambda: window.remove_layer(project.layer_of(asset)))
        if asset.kind == assets_module.SQUIRREL and asset.parent is None:
            menu.addSeparator()
            reference = menu.addAction("Set as reference script", lambda: window.set_reference(asset))
            reference.setEnabled(window.project.reference is not asset)
            if asset.extension == ".nut":
                menu.addAction("Compile to .nutb", lambda: window.convert_script(asset, compile_=True))
            elif asset.extension == ".nutb":
                menu.addAction("Decompile to .nut", lambda: window.convert_script(asset, compile_=False))
        menu.exec(position)


# Timeline


class TimelineCanvas(QtWidgets.QWidget):
    """Track heads on the left, lanes with the ruler on the right (scrolled by offset)."""
    HEADS = 220
    RULER = 26
    TRACK = 34

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.window_ = panel.window_
        self.tracks = []
        self.scale = 5.5
        self.offset = 0
        self._seeking = False
        self._drag = None       # editing a picture clip: (mode, layer, frame at the press, start, duration)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(QtCore.Qt.ClickFocus)

    # Tracks

    def build(self):
        window = self.window_
        project = window.project
        scene = project.scene
        tracks = []
        # The pictures on top, as in an editing software: the upper track is drawn over the lower ones
        for layer in reversed(project.layers):
            asset = layer.asset
            if asset.kind == assets_module.TEXT:
                sub = f"text · {asset.text['font']}"
            else:
                sub = f"image · {asset.image.shape[1]}×{asset.image.shape[0]}" if asset.image is not None else "image"
            tracks.append({"type": "text" if asset.kind == assets_module.TEXT else "image", "name": asset.name,
                           "sub": sub, "asset": asset, "layer": layer})
        splits = project.splits()
        if splits:
            tracks.append({"type": "plan", "name": "Splits", "sub": f"mtninf · {len(splits)} splits", "asset": None,
                           "clips": [(a, b, name) for name, a, b in splits]})
        starts = scene.camera_starts()
        played = scene.played_cameras()
        for asset in project.walk():
            cameras = [(i, c) for i, c in enumerate(played) if c.owner is asset]
            if cameras:
                clips = [(starts[i], starts[i] + c.frame_count, f"cam {n + 1}") for n, (i, c) in enumerate(cameras)]
                tracks.append({"type": "cam", "name": asset.name, "sub": f"cmr2 · {len(cameras)} cameras",
                               "asset": asset, "clips": clips})
        for asset in project.walk():
            animated = [entry for entry in scene.owned(asset) if entry.own_animations]
            if animated:
                kinds = sorted({a.kind for entry in animated for a in entry.own_animations if a.kind},
                               key=("bone", "uv", "material").index)
                label = " · ".join({"bone": "mtn", "uv": "imm", "material": "mtm"}[k] for k in kinds)
                targets = project.bound_targets(asset)
                sub = "→ " + ", ".join(t.stem for t in targets) if targets else label
                last = max(entry.frame_count for entry in animated)
                own = []
                for entry in animated:
                    for split_list in entry.model.splits.values():
                        own = sorted(((int(s["start"]), int(s["end"]), s["name"]) for s in split_list), key=lambda s: s[0])
                        break
                    if own:
                        break
                tracks.append({"type": "fx" if asset.kind == assets_module.MODEL else "anim", "name": asset.name, "sub": sub,
                               "asset": asset, "kinds": label, "end": last, "parts": own or [(a, b, n) for n, a, b in splits]})
        self.tracks = tracks
        self.setFixedHeight(self.RULER + self.TRACK * len(tracks) + 1)
        self.update()

    @property
    def last(self):
        return self.window_.last_frame

    def lanes_width(self):
        # Room after the end to lengthen a picture
        return int((self.last + 1) * self.scale + 40 + (300 if self.window_.project.layers else 0))

    def x_of(self, frame):
        return self.HEADS + frame * self.scale - self.offset

    def frame_at(self, x):
        return int(round((x - self.HEADS + self.offset) / self.scale - 0.5))

    @staticmethod
    def off(track):
        if "layer" in track:
            return not track["layer"].visible
        return track["asset"] is not None and not track["asset"].visible

    def clip_rect(self, index, layer):
        top = self.RULER + index * self.TRACK
        return QtCore.QRectF(self.x_of(layer.start) + 0.5, top + 4.5, layer.duration * self.scale - 2, self.TRACK - 9)

    # Drawing

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        width = self.width()
        frame = self.window_.frame
        split_index = self.window_.split_index(frame)
        painter.fillRect(self.rect(), QtGui.QColor(PANEL))

        # Lanes
        painter.save()
        painter.setClipRect(QtCore.QRect(self.HEADS, 0, width - self.HEADS, self.height()))
        painter.fillRect(QtCore.QRect(self.HEADS, 0, width - self.HEADS, self.RULER), QtGui.QColor(PANEL_2))
        painter.setFont(mono_font(10, QtGui.QFont.Normal))
        first = max(0, self.frame_at(self.HEADS) - 1)
        last_visible = min(self.last + 1, self.frame_at(width) + 2)
        for f in range(first, last_visible + 1):
            x = self.x_of(f)
            major = f % 15 == 0
            if major:
                painter.setPen(QtGui.QColor(FAINT))
                painter.drawLine(QtCore.QPointF(x, self.RULER - 10), QtCore.QPointF(x, self.RULER - 1))
                label = f"{two(f // FPS)}:00" if f % FPS == 0 else str(f)
                painter.drawText(QtCore.QPointF(x + 3, 13), label)
            elif (self.scale >= 6 and f % 5 == 0) or self.scale >= 10:
                painter.setPen(QtGui.QColor(LINE))
                painter.drawLine(QtCore.QPointF(x, self.RULER - 5), QtCore.QPointF(x, self.RULER - 1))
        painter.setPen(QtGui.QColor(LINE))
        painter.drawLine(self.HEADS, self.RULER - 0, width, self.RULER)

        for index, track in enumerate(self.tracks):
            top = self.RULER + index * self.TRACK
            off = self.off(track)
            painter.setOpacity(0.35 if off else 1.0)
            if "layer" in track:
                layer = track["layer"]
                rect = self.clip_rect(index, layer)
                selected = layer is self.window_.selected_layer
                self._clip(painter, rect, CLIP_TEXT if track["type"] == "text" else CLIP_IMAGE, layer.start <= frame <= layer.end)
                if selected:
                    painter.setPen(QtGui.QPen(QtGui.QColor(ACCENT), 2))
                    painter.setBrush(QtCore.Qt.NoBrush)
                    painter.drawRoundedRect(rect.adjusted(-0.5, -0.5, 0.5, 0.5), 4, 4)
                    # Grips of the two ends: drag them to change the duration
                    painter.setPen(QtCore.Qt.NoPen)
                    painter.setBrush(QtGui.QColor(255, 255, 255, 170))
                    for x in (rect.left() + 3, rect.right() - 5):
                        painter.drawRoundedRect(QtCore.QRectF(x, rect.top() + 6, 2, rect.height() - 12), 1, 1)
                self._clip_text(painter, rect.adjusted(4, 0, -4, 0), track["asset"].stem, f"{layer.duration} f")
            elif track["type"] in ("plan", "cam"):
                colors = CLIP_PLAN if track["type"] == "plan" else CLIP_CAM
                for n, (a, b, name) in enumerate(track["clips"]):
                    rect = QtCore.QRectF(self.x_of(a) + 0.5, top + 4.5, (b - a + 1) * self.scale - 2, self.TRACK - 9)
                    current = a <= frame <= b
                    self._clip(painter, rect, colors[n % 2], current)
                    text = name if track["type"] == "cam" else name
                    self._clip_text(painter, rect, text, f"{b - a + 1} f")
            else:
                color = CLIP_FX if track["type"] == "fx" else CLIP_ANIM
                rect = QtCore.QRectF(self.x_of(0) + 0.5, top + 4.5, (track["end"] + 1) * self.scale - 2, self.TRACK - 9)
                self._clip(painter, rect, color, False)
                painter.save()
                painter.setClipRect(rect.intersected(QtCore.QRectF(self.HEADS, 0, width, self.height())))
                for a, b, name in track["parts"]:
                    part = QtCore.QRectF(self.x_of(a), rect.top(), (b - a + 1) * self.scale, rect.height())
                    if a <= frame <= b:
                        painter.fillRect(part, QtGui.QColor(255, 255, 255, 30))
                    painter.setPen(QtGui.QColor(0, 0, 0, 90))
                    painter.drawLine(QtCore.QPointF(part.right(), part.top()), QtCore.QPointF(part.right(), part.bottom()))
                    if part.width() > 26:
                        painter.setFont(mono_font(10, QtGui.QFont.Medium))
                        painter.setPen(QtGui.QColor(255, 255, 255, 230 if a <= frame <= b else 200))
                        painter.drawText(part.adjusted(6, 0, 0, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, name)
                painter.setFont(mono_font(10, QtGui.QFont.Normal))
                painter.setPen(QtGui.QColor(238, 243, 250, 190))
                kinds_rect = QtCore.QRectF(rect.left(), rect.top(), min(rect.width(), width - rect.left()) - 6, rect.height())
                painter.drawText(kinds_rect, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight, track["kinds"])
                painter.restore()
            painter.setOpacity(1.0)
            painter.setPen(QtGui.QColor(LINE))
            painter.drawLine(self.HEADS, top + self.TRACK, width, top + self.TRACK)

        # Play head
        x = self.x_of(frame + 0.5)
        painter.setPen(QtGui.QPen(QtGui.QColor(ACCENT), 1))
        painter.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, self.height()))
        knob = QtGui.QPolygonF([QtCore.QPointF(x - 6, 0), QtCore.QPointF(x + 6, 0), QtCore.QPointF(x + 6, 8.4),
                                QtCore.QPointF(x, 14), QtCore.QPointF(x - 6, 8.4)])
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(ACCENT))
        painter.drawPolygon(knob)
        painter.restore()

        # Heads
        painter.fillRect(QtCore.QRect(0, 0, self.HEADS, self.height()), QtGui.QColor(PANEL))
        painter.fillRect(QtCore.QRect(0, 0, self.HEADS, self.RULER), QtGui.QColor(PANEL_2))
        painter.setPen(QtGui.QColor(FAINT))
        painter.setFont(mono_font(11, QtGui.QFont.Normal))
        painter.drawText(QtCore.QRect(10, 0, self.HEADS - 20, self.RULER), QtCore.Qt.AlignVCenter,
                         f"30 fps · {self.last + 1} frames")
        painter.setPen(QtGui.QColor(LINE))
        painter.drawLine(0, self.RULER, self.HEADS, self.RULER)
        for index, track in enumerate(self.tracks):
            top = self.RULER + index * self.TRACK
            off = self.off(track)
            if "layer" in track and track["layer"] is self.window_.selected_layer:
                painter.fillRect(QtCore.QRect(0, top + 1, self.HEADS, self.TRACK - 1), QtGui.QColor(PANEL_2))
            if track["asset"] is not None:
                draw_icon(painter, "eye", FAINT if off else MUTED, QtCore.QRectF(14, top + 10, 14, 14))
            name_color = FAINT if off else FG
            painter.setPen(QtGui.QColor(name_color))
            painter.setFont(mono_font(12))
            metrics = QtGui.QFontMetrics(painter.font())
            painter.drawText(QtCore.QRect(40, top + 3, self.HEADS - 60, 16), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                             metrics.elidedText(track["name"], QtCore.Qt.ElideRight, self.HEADS - 60))
            small = QtGui.QFont()
            small.setPixelSize(10)
            painter.setFont(small)
            painter.setPen(QtGui.QColor(FAINT if off else MUTED))
            painter.drawText(QtCore.QRect(40, top + 18, self.HEADS - 60, 13), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                             QtGui.QFontMetrics(small).elidedText(track["sub"], QtCore.Qt.ElideRight, self.HEADS - 60))
            tag = {"plan": FAINT, "cam": CLIP_CAM[0], "anim": CLIP_ANIM, "fx": CLIP_FX, "image": CLIP_IMAGE,
                   "text": CLIP_TEXT}[track["type"]]
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(tag))
            painter.drawRoundedRect(QtCore.QRectF(self.HEADS - 14, top + 8, 4, 18), 2, 2)
            painter.setPen(QtGui.QColor(LINE))
            painter.drawLine(0, top + self.TRACK, self.HEADS, top + self.TRACK)
        painter.drawLine(self.HEADS, 0, self.HEADS, self.height())

    def _clip(self, painter, rect, color, current):
        painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 140 if current else 20), 1))
        painter.setBrush(QtGui.QColor(color))
        painter.drawRoundedRect(rect, 4, 4)

    def _clip_text(self, painter, rect, text, small):
        painter.save()
        painter.setClipRect(rect)
        painter.setFont(mono_font(11))
        painter.setPen(QtGui.QColor("#eef3fa"))
        metrics = QtGui.QFontMetrics(painter.font())
        painter.drawText(rect.adjusted(7, 0, 0, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, text)
        painter.setFont(mono_font(11, QtGui.QFont.Normal))
        painter.setPen(QtGui.QColor(238, 243, 250, 180))
        painter.drawText(rect.adjusted(7 + metrics.horizontalAdvance(text) + 6, 0, 0, 0),
                         QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, small)
        painter.restore()

    # Mouse

    def track_at(self, y):
        index = int((y - self.RULER) // self.TRACK)
        return self.tracks[index] if y >= self.RULER and 0 <= index < len(self.tracks) else None

    GRIP = 6        # pixels at the ends of a picture clip that change its duration

    def clip_hit(self, position):
        """(mode, layer) of the picture clip under the mouse: "start" / "end" (its ends) or "move"."""
        track = self.track_at(position.y())
        if track is None or "layer" not in track or position.x() < self.HEADS:
            return None, None
        layer = track["layer"]
        rect = self.clip_rect(self.tracks.index(track), layer)
        if not rect.adjusted(-3, 0, 3, 0).contains(position):
            return None, None
        grip = min(self.GRIP, rect.width() / 3)
        if position.x() <= rect.left() + grip:
            return "start", layer
        if position.x() >= rect.right() - grip:
            return "end", layer
        return "move", layer

    def frame_float(self, x):
        return (x - self.HEADS + self.offset) / self.scale

    def mousePressEvent(self, event):
        position = event.position()
        if position.x() >= self.HEADS:
            if event.button() == QtCore.Qt.LeftButton:
                mode, layer = self.clip_hit(position)
                if layer is not None:
                    self.window_.select_layer(layer)
                    self._drag = (mode, layer, self.frame_float(position.x()), layer.start, layer.duration)
                    self.setCursor(QtCore.Qt.ClosedHandCursor if mode == "move" else QtCore.Qt.SizeHorCursor)
                    return
                self._seeking = True
                self.window_.seek(self.frame_at(position.x()))
            return
        track = self.track_at(position.y())
        if track is None or track["asset"] is None:
            return
        if "layer" in track and event.button() == QtCore.Qt.LeftButton:
            if 8 <= position.x() <= 34:
                self.window_.toggle_layer_visible(track["layer"])
            else:
                self.window_.select_layer(track["layer"])
            return
        if event.button() == QtCore.Qt.LeftButton and 8 <= position.x() <= 34:
            self.window_.toggle_visible(track["asset"])

    def mouseMoveEvent(self, event):
        position = event.position()
        if self._drag is not None:
            mode, layer, pressed, start, duration = self._drag
            delta = int(round(self.frame_float(position.x()) - pressed))
            controller = self.window_.controller
            if mode == "move":
                controller.layer_update(layer.asset.path, start=max(0, start + delta))
            elif mode == "start":
                # The end stays: the clip gets longer or shorter from its beginning
                new_start = max(0, min(start + duration - 1, start + delta))
                controller.layer_update(layer.asset.path, start=new_start, duration=start + duration - new_start)
            else:
                controller.layer_update(layer.asset.path, duration=max(1, duration + delta))
            self.update()
            return
        if self._seeking:
            self.window_.seek(self.frame_at(position.x()))
        track = self.track_at(position.y())
        mode, _ = self.clip_hit(position)
        if mode == "move":
            self.setCursor(QtCore.Qt.OpenHandCursor)
        elif mode is not None:
            self.setCursor(QtCore.Qt.SizeHorCursor)
        else:
            over_eye = position.x() < self.HEADS and track is not None and track["asset"] is not None and 8 <= position.x() <= 34
            self.setCursor(QtCore.Qt.PointingHandCursor if over_eye or position.x() >= self.HEADS else QtCore.Qt.ArrowCursor)

    def mouseReleaseEvent(self, event):
        self._seeking = False
        if self._drag is not None:
            self._drag = None
            self.window_.layers_changed()

    def keyPressEvent(self, event):
        layer = self.window_.selected_layer
        if layer is not None and event.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            self.window_.remove_layer(layer)
            return
        super().keyPressEvent(event)

    # A picture card dropped here goes into the timeline, from the frame under the mouse

    def _dropped_picture(self, event):
        if not event.mimeData().hasFormat(ASSET_MIME):
            return None
        asset = self.window_.assets_panel.asset_of(event.mimeData())
        return asset if asset is not None and asset.is_picture else None

    def dragEnterEvent(self, event):
        if self._dropped_picture(event) is not None:
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        asset = self._dropped_picture(event)
        if asset is None:
            event.ignore()
            return
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        x = event.position().x()
        start = self.frame_at(x) if x >= self.HEADS else self.window_.frame
        self.window_.add_layer(asset, max(0, start))

    def contextMenuEvent(self, event):
        track = self.track_at(event.pos().y())
        if track is not None and "layer" in track:
            if event.pos().x() < self.HEADS or self.clip_hit(QtCore.QPointF(event.pos()))[1] is not None:
                self.window_.select_layer(track["layer"])
                self.window_.layer_menu(track["layer"], event.globalPos())
            return
        if track is None or event.pos().x() >= self.HEADS or track["asset"] is None:
            return
        asset = track["asset"]
        menu = QtWidgets.QMenu(self)
        visible = menu.addAction("Visible", lambda: self.window_.toggle_visible(asset))
        visible.setCheckable(True)
        visible.setChecked(asset.visible)
        targets = self.window_.project.bound_targets(asset)
        if targets:
            menu.addSeparator()
            menu.addAction("Unbind", lambda: self.window_.unbind(asset))
        menu.exec(event.globalPos())

    def wheelEvent(self, event):
        if event.modifiers() & QtCore.Qt.ControlModifier:
            self.panel.zoom.setValue(self.panel.zoom.value() + (1 if event.angleDelta().y() > 0 else -1))
            event.accept()
        elif event.modifiers() & QtCore.Qt.ShiftModifier:
            self.panel.hbar.setValue(self.panel.hbar.value() - event.angleDelta().y())
            event.accept()
        else:
            event.ignore()


class TimelinePanel(QtWidgets.QWidget):
    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.setMinimumHeight(100)
        self.setAutoFillBackground(True)
        palette = self.palette()
        palette.setColor(QtGui.QPalette.Window, QtGui.QColor(PANEL))
        self.setPalette(palette)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QtWidgets.QWidget(objectName="panelHead")
        bar.setAttribute(QtCore.Qt.WA_StyledBackground)
        bar.setFixedHeight(34)
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(12)
        row.addWidget(QtWidgets.QLabel("TIMELINE", objectName="panelTitle"))
        self.split_label = QtWidgets.QLabel()
        self.frames_label = QtWidgets.QLabel()
        for label in (self.split_label, self.frames_label):
            label.setTextFormat(QtCore.Qt.RichText)
            row.addWidget(label)
        row.addStretch(1)
        row.addWidget(QtWidgets.QLabel("Zoom", objectName="muted"))
        self.zoom = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.zoom.setRange(6, 28)
        self.zoom.setValue(11)
        self.zoom.setFixedWidth(110)
        self.zoom.setFocusPolicy(QtCore.Qt.NoFocus)
        self.zoom.valueChanged.connect(self._zoom)
        row.addWidget(self.zoom)
        layout.addWidget(bar)

        self.canvas = TimelineCanvas(self)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)
        self.hbar = QtWidgets.QScrollBar(QtCore.Qt.Horizontal)
        self.hbar.valueChanged.connect(self._scrolled)
        layout.addWidget(self.hbar)

    def _zoom(self, value):
        center = self.window_.frame
        self.canvas.scale = value / 2.0
        self.update_range()
        self.hbar.setValue(int(center * self.canvas.scale - (self.canvas.width() - self.canvas.HEADS) / 2))
        self.canvas.update()

    def _scrolled(self, value):
        self.canvas.offset = value
        self.canvas.update()

    def update_range(self):
        visible = max(self.canvas.width() - self.canvas.HEADS, 1)
        self.hbar.setRange(0, max(0, self.canvas.lanes_width() - visible))
        self.hbar.setPageStep(visible)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QtCore.QTimer.singleShot(0, self.update_range)

    def rebuild(self):
        self.canvas.build()
        self.update_range()
        self.update_frame()

    def update_frame(self):
        window = self.window_
        frame = window.frame
        index = window.split_index(frame)
        if index is not None:
            name, a, b = window.splits[index]
            self.split_label.setText(f"<span style='color:{MUTED}'>Current split</span> <b><code>{name}</code></b>")
            self.frames_label.setText(f"<span style='color:{MUTED}'>Frames</span> <b><code>{a} – {b}</code></b>")
        else:
            self.split_label.setText(f"<span style='color:{MUTED}'>Current split</span> <b>–</b>")
            self.frames_label.setText(f"<span style='color:{MUTED}'>Frames</span> <b><code>0 – {window.last_frame}</code></b>")
        # Keep the play head in sight while playing
        x = frame * self.canvas.scale - self.hbar.value()
        visible = self.canvas.width() - self.canvas.HEADS
        if window.playing and (x < 0 or x > visible - 20):
            self.hbar.setValue(int(frame * self.canvas.scale - 20))
        self.canvas.update()


# Window


class FirstEngineDialog(QtWidgets.QDialog):
    """First start: the default engine. Only OK: no Cancel, no close button, Escape does nothing."""

    def __init__(self, parent, labels, current):
        super().__init__(parent, QtCore.Qt.Dialog | QtCore.Qt.CustomizeWindowHint | QtCore.Qt.WindowTitleHint)
        self.setWindowTitle(APP)
        self.setModal(True)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(QtWidgets.QLabel("Welcome to studio_render.\nWhich engine do you want to use by default?\n"
                                          "It is installed now; Options > Default engine changes it."))
        self.combo = QtWidgets.QComboBox()
        self.combo.addItems(labels)
        self.combo.setCurrentIndex(current)
        layout.addWidget(self.combo)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        ok = QtWidgets.QPushButton("OK")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        layout.addLayout(row)

    def reject(self):
        pass

    def closeEvent(self, event):
        event.ignore()


class McpDialog(QtWidgets.QDialog):
    """Options > MCP server: serve the window to AI agents, the port, scripts, the configuration of a client and the
    clients connected. Every change goes through the window (MainWindow.set_mcp_enabled...) and the controller."""

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle("MCP server")
        self.setMinimumWidth(560)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(8)

        self.enabled = QtWidgets.QCheckBox("Serve this window to AI agents (MCP server on 127.0.0.1)")
        self.enabled.setToolTip("Starts or stops the server now; it also starts with the window from now on")
        self.enabled.toggled.connect(self._enable)
        layout.addWidget(self.enabled)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Port"))
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(*PORTS)
        self.port.setToolTip("Port of the server (another free port is taken when it is busy at startup)")
        self.port.editingFinished.connect(self._port_changed)
        row.addWidget(self.port)
        self.state = QtWidgets.QLabel(objectName="muted")
        self.state.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        row.addWidget(self.state, 1)
        layout.addLayout(row)

        self.scripts = QtWidgets.QCheckBox("Allow scripts (archive_edit)")
        self.scripts.setToolTip("Agents may edit archives with Python scripts")
        self.scripts.toggled.connect(lambda on: window.set_preference("allow_scripts", on))
        layout.addWidget(self.scripts)
        warning = QtWidgets.QLabel("Scripts are plain Python, run by studio_render with your rights: allow them only "
                                   "for agents you trust.", objectName="muted")
        warning.setWordWrap(True)
        layout.addWidget(warning)

        layout.addSpacing(6)
        layout.addWidget(QtWidgets.QLabel("Client configuration"))
        row = QtWidgets.QHBoxLayout()
        self.client = QtWidgets.QComboBox()
        self.client.setToolTip("The client to configure")
        for key, label in CLIENTS.items():
            self.client.addItem(label, key)
        self.transport = QtWidgets.QComboBox()
        self.transport.setToolTip("How the client reaches studio_render")
        self.transport.addItem("Console (stdio): this window when it serves, else without a window", STDIO)
        self.transport.addItem("This window (HTTP and its token, while it runs)", HTTP)
        for combo in (self.client, self.transport):
            combo.currentIndexChanged.connect(self.refresh_config)
            row.addWidget(combo)
        row.addStretch(1)
        layout.addLayout(row)
        self.config = QtWidgets.QPlainTextEdit(readOnly=True)
        self.config.setFixedHeight(150)
        self.config.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        layout.addWidget(self.config)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.copy = QtWidgets.QPushButton("Copy client configuration")
        self.copy.clicked.connect(self._copy)
        row.addWidget(self.copy)
        layout.addLayout(row)

        layout.addSpacing(6)
        layout.addWidget(QtWidgets.QLabel("Clients connected (an open session, or a request in the last 2 minutes)"))
        self.clients = QtWidgets.QListWidget()
        self.clients.setFixedHeight(90)
        layout.addWidget(self.clients)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        close = QtWidgets.QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        row.addWidget(close)
        layout.addLayout(row)

        self._timer = QtCore.QTimer(self, interval=1000)
        self._timer.timeout.connect(self.refresh_clients)
        self._timer.start()
        self.refresh()

    def refresh(self):
        """Shows the state of the server and the preferences (also after an agent changed them)."""
        window = self.window_
        server = window.mcp_server
        preferences = window.preferences
        for widget, value in ((self.enabled, server.running), (self.scripts, preferences.allow_scripts)):
            widget.blockSignals(True)
            widget.setChecked(value)
            widget.blockSignals(False)
        if not self.port.hasFocus():
            self.port.setValue(server.port or preferences.mcp_port)
        self.state.setText(f"Serving on {server.url}" if server.running else "Stopped")
        self.refresh_config()
        self.refresh_clients()

    def refresh_config(self):
        server = self.window_.mcp_server
        client, transport = self.client.currentData(), self.transport.currentData()
        http_item = self.transport.model().item(1)
        http_item.setEnabled(client != "claude-desktop")
        if client == "claude-desktop" and transport == HTTP:
            self.transport.setCurrentIndex(0)
            return
        try:
            text = client_config_text(client, transport, server.url, server.token)
        except ValueError as error:
            text = str(error)
        self.config.setPlainText(text)
        self.copy.setEnabled(text.startswith("{"))

    def refresh_clients(self):
        clients = self.window_.mcp_server.clients()
        self.clients.clear()
        for client in clients:
            name = client["name"] or "client (no request yet)"
            version = f" {client['version']}" if client["version"] else ""
            self.clients.addItem(f"{name}{version} · {client['calls']} call{'s' if client['calls'] != 1 else ''}")
        if not clients:
            self.clients.addItem("None" if self.window_.mcp_server.running else "The server is stopped")

    def _enable(self, on):
        self.window_.set_mcp_enabled(on)
        self.refresh()

    def _port_changed(self):
        self.window_.set_mcp_port(self.port.value())
        self.refresh()

    def _copy(self):
        QtWidgets.QApplication.clipboard().setText(self.config.toPlainText())
        self.window_.show_toast("Client configuration copied to the clipboard")


class EngineBox(QtWidgets.QComboBox):
    pass


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, args):
        super().__init__()
        self.setAcceptDrops(True)
        self.resize(1440, 860)
        # Calls from other threads (background jobs, the MCP server) run on the Qt thread
        self.dispatcher = QtDispatcher(self)
        self.controller = StudioController(getattr(args, "engine", None), Preferences(),
                                           call_on_owner=self.dispatcher, wait_job=self._wait_job,
                                           clock=MonotonicClock())
        self.preferences = self.controller.preferences
        # The MCP server (--mcp, Options > MCP server): started by run() or the dialog
        self.mcp_server = WindowServer(self.controller, self.dispatcher.submit)
        self.mcp_server.activity.listeners.append(lambda event: self.dispatcher(lambda: self._agent_event(event)))
        self._mcp_dialog = None
        self._agent_digest = ActionDigest()
        self._agent_timer = QtCore.QTimer(self, singleShot=True, interval=1000)
        self._agent_timer.timeout.connect(self._agent_tick)
        self._mcp_timer = QtCore.QTimer(self, interval=1000)
        self._mcp_timer.timeout.connect(self._update_mcp_indicator)
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.mcp_server.stop)
        self.selected_layer = None      # picture of the timeline selected in the player and the timeline
        self._thumbnail_queue = []
        self._toast_timer = QtCore.QTimer(self, singleShot=True, interval=2200)
        self._last_folder = ""
        self._last_export_folder = ""

        self.assets_panel = AssetPanel(self)
        self.player = PlayerPanel(self)
        self.gl = self.player.gl
        self.timeline = TimelinePanel(self)

        self.horizontal = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.horizontal.addWidget(self.assets_panel)
        self.horizontal.addWidget(self.player)
        self.horizontal.setStretchFactor(1, 1)
        self.horizontal.setChildrenCollapsible(False)
        self.horizontal.setHandleWidth(5)
        self.vertical = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self.vertical.addWidget(self.horizontal)
        self.vertical.addWidget(self.timeline)
        self.vertical.setStretchFactor(0, 1)
        self.vertical.setChildrenCollapsible(False)
        self.vertical.setHandleWidth(5)
        self.setCentralWidget(self.vertical)
        self.horizontal.setSizes([520, 920])
        self.vertical.setSizes([600, 260])

        self.toast = QtWidgets.QLabel(self, objectName="toast")
        self.toast.setTextFormat(QtCore.Qt.RichText)
        self.toast.hide()
        self._toast_timer.timeout.connect(self.toast.hide)

        self._build_menus()
        self._build_shortcuts()

        self.player.outlines.toggled.connect(self._set_outlines)
        self.player.lighting.toggled.connect(self._set_lighting)
        self.player.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.player.setFocus()
        self.gl.drawn.connect(self._view_drawn)

        self.timer = QtCore.QTimer(self)
        self.timer.setTimerType(QtCore.Qt.PreciseTimer)
        self.timer.setInterval(8)
        self.timer.timeout.connect(self._tick)
        self.thumbnail_timer = QtCore.QTimer(self, singleShot=True, interval=0)
        self.thumbnail_timer.timeout.connect(self._render_next_thumbnail)

        controller = self.controller
        controller.project_changed.connect(self._project_changed)
        controller.assets_changed.connect(self._assets_changed)
        controller.engine_changed.connect(self._engine_changed)
        controller.saving.connect(lambda path: self.flush_thumbnails())
        controller.saved.connect(lambda path: self.update_title())
        controller.toast.connect(lambda text: self.show_toast(text.replace("<b>", f"<b style='color:{ACCENT}'>")))
        controller.frame_changed.connect(lambda frame: self.update_frame())
        controller.player_changed.connect(self._player_changed)
        controller.camera_changed.connect(self._camera_changed)
        controller.layers_changed.connect(self._layers_changed)
        controller.success_changed.connect(self._success_changed)
        controller.preferences_changed.connect(self._preferences_changed)
        controller.installing.connect(self._installing)

        self._apply_preferences()
        self._open_arguments(args)
        self.reset_free_camera(update=False)
        self.scene_changed()

    # Building

    def _build_menus(self):
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        file_menu.addAction("New", self.new_project, QtGui.QKeySequence("Ctrl+N"))
        file_menu.addAction("Open…", self.open_project_dialog, QtGui.QKeySequence("Ctrl+O"))
        file_menu.addAction("Save", self.write_project, QtGui.QKeySequence("Ctrl+S"))
        file_menu.addAction("Save as…", self.write_project_as, QtGui.QKeySequence("Ctrl+Shift+S"))
        file_menu.addSeparator()
        export = file_menu.addMenu("Export")
        export.addAction(".mp4…", self.export_mp4)

        view = bar.addMenu("&View")
        self.assets_action = view.addAction("Assets", self._toggle_assets, QtGui.QKeySequence("Ctrl+1"))
        self.assets_action.setCheckable(True)
        self.timeline_action = view.addAction("Timeline", self._toggle_timeline, QtGui.QKeySequence("Ctrl+T"))
        self.timeline_action.setCheckable(True)
        view.addSeparator()
        view.addAction("Frame all", self.frame_all, QtGui.QKeySequence("F"))
        view.addSeparator()
        view.addAction("Reset game camera", self.reset_game_camera)
        view.addAction("Reset free camera", self.reset_free_camera)

        options = bar.addMenu("&Options")
        languages = options.addMenu("Languages")
        self.squirrel_action = languages.addAction("Squirrel", self._toggle_squirrel)
        self.squirrel_action.setCheckable(True)
        shot = options.addMenu("Screenshot")
        group = QtGui.QActionGroup(self)
        self.shot_file = shot.addAction("Save to a file…", lambda: self._set_screenshot(SCREENSHOT_FILE))
        self.shot_clipboard = shot.addAction("Copy to the clipboard", lambda: self._set_screenshot(SCREENSHOT_CLIPBOARD))
        for action in (self.shot_file, self.shot_clipboard):
            action.setCheckable(True)
            group.addAction(action)
        self.home_menu = options.addMenu("Home project")
        self.home_menu.aboutToShow.connect(self._fill_home_menu)
        self.default_engine_menu = options.addMenu("Default engine")
        self.default_engine_menu.aboutToShow.connect(self._fill_default_engine_menu)
        editing = options.addMenu("Editing")
        compression = editing.addMenu("Compression")
        group = QtGui.QActionGroup(self)

        def chooser(name):
            return lambda: self.set_preference("compression", name)

        self.compression_actions = {}
        for name in COMPRESSIONS:
            action = self.compression_actions[name] = compression.addAction(name, chooser(name))
            action.setCheckable(True)
            group.addAction(action)
        self.best_pixel_action = editing.addAction(
            "Best pixel format", lambda: self.set_preference("best_pixel_format", self.best_pixel_action.isChecked()))
        self.best_pixel_action.setCheckable(True)
        options.addSeparator()
        options.addAction("MCP server…", self.show_mcp_dialog)

        # Kept on the window: the menu bar does not keep the Python object alive
        self._corner = corner = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 10, 0)
        row.setSpacing(8)
        self.mcp_indicator = QtWidgets.QLabel(objectName="muted")
        self.mcp_indicator.setTextFormat(QtCore.Qt.RichText)
        self.mcp_indicator.hide()
        row.addWidget(self.mcp_indicator)
        row.addSpacing(10)
        label = QtWidgets.QLabel("Engine", objectName="muted")
        row.addWidget(label)
        self.engine_box = EngineBox(objectName="engine")
        self.engine_box.setFocusPolicy(QtCore.Qt.NoFocus)
        model = QtGui.QStandardItemModel(self.engine_box)
        for engine_id, name in eleven.game_engines():
            item = QtGui.QStandardItem(f"{engine_id} · {name}")
            item.setData(engine_id, QtCore.Qt.UserRole)
            if eleven.engine_state(engine_id) == "missing":
                item.setEnabled(False)
                item.setToolTip("Neither the zip nor the folder of this engine is there.")
            model.appendRow(item)
        self.engine_box.setModel(model)
        self.engine_box.activated.connect(self._engine_chosen)
        row.addWidget(self.engine_box)
        bar.setCornerWidget(corner, QtCore.Qt.TopRightCorner)
        self._show_engine(self.project.engine_id)

    def _build_shortcuts(self):
        for key, slot in (("Space", self.toggle_play), ("Left", self.previous_frame), ("Right", self.next_frame),
                          ("J", self.back_10), ("L", self.forward_10), ("Home", self.go_start), ("End", self.go_end)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self)
            shortcut.activated.connect(slot)

    def _apply_preferences(self):
        preferences = self.preferences
        self.assets_action.setChecked(preferences.show_assets)
        self.assets_panel.setVisible(preferences.show_assets)
        self.timeline_action.setChecked(preferences.show_timeline)
        self.timeline.setVisible(preferences.show_timeline)
        self._show_preferences()

    def _show_preferences(self):
        """The checks of the Options menu, from the preferences (also when an agent changed them)."""
        preferences = self.preferences
        self.squirrel_action.setChecked(preferences.squirrel)
        (self.shot_clipboard if preferences.screenshot == SCREENSHOT_CLIPBOARD else self.shot_file).setChecked(True)
        self.compression_actions[preferences.compression].setChecked(True)
        self.best_pixel_action.setChecked(preferences.best_pixel_format)

    def _preferences_changed(self, key):
        self._show_preferences()
        if key == "squirrel":
            self.assets_panel.refresh()
        if self._mcp_dialog is not None and self._mcp_dialog.isVisible():
            self._mcp_dialog.refresh()

    def set_preference(self, key, value):
        """Changes a setting through the controller (as preferences.set does); False, with a notice, when refused."""
        try:
            self.controller.preferences_set(key, value)
        except ControllerError as error:
            self._show_preferences()
            QtWidgets.QMessageBox.warning(self, APP, error.message)
            return False
        return True

    # Home project: opened at startup when nothing else is asked

    def _fill_home_menu(self):
        menu = self.home_menu
        menu.clear()
        home = self.preferences.home_project
        current = menu.addAction(os.path.basename(home) if home else "No home project")
        current.setEnabled(False)
        if home:
            current.setToolTip(home)
            if not os.path.isfile(home):
                current.setText(f"{os.path.basename(home)} (missing)")
        menu.addSeparator()
        enabled = menu.addAction("Open at startup", lambda: self.set_preference("home_enabled", not self.preferences.home_enabled))
        enabled.setCheckable(True)
        enabled.setChecked(self.preferences.home_enabled)
        enabled.setEnabled(bool(home))
        menu.addAction("Choose…", self.choose_home_project)
        use_current = menu.addAction("Use the current project", lambda: self.set_home_project(self.project.path))
        use_current.setEnabled(bool(self.project.path) and os.path.normcase(self.project.path or "") != os.path.normcase(home))
        open_home = menu.addAction("Open the home project", lambda: self.open_project_checked(home))
        open_home.setEnabled(bool(home) and os.path.isfile(home))
        menu.addAction("Remove the home project", lambda: self.set_home_project("")).setEnabled(bool(home))

    def choose_home_project(self):
        home = self.preferences.home_project
        folder = os.path.dirname(home) if home else self._last_folder
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Home project", folder, "Studio Render Project (*.srp)")
        if path:
            self.set_home_project(path)

    def set_home_project(self, path):
        """The home project (preferences.set home_project): an existing .srp, refused otherwise, or "" for none."""
        if not self.set_preference("home_project", path or ""):
            return
        if path:
            self.set_preference("home_enabled", True)
            self.show_toast(f"<b style='color:{ACCENT}'>{os.path.basename(path)}</b> opens at startup")

    def _open_home_project(self):
        home = self.preferences.home_project
        if home and self.preferences.home_enabled and os.path.isfile(home):
            self.open_project(home)

    def _open_arguments(self, args):
        files = [item.partition("@")[0] for item in getattr(args, "files", [])]
        if not files and not getattr(args, "object", None) and not getattr(args, "animate", None):
            self._open_home_project()
        projects = [path for path in files if path.lower().endswith(project_module.EXTENSION)]
        if projects:
            self.open_project(projects[0])
        others = [path for path in files if not path.lower().endswith(project_module.EXTENSION)]
        if others:
            self.import_files(others)
        try:
            self.controller.apply_command_line(getattr(args, "object", []), getattr(args, "animate", []))
        except ControllerError as error:
            message = error.message
            QtCore.QTimer.singleShot(0, lambda: QtWidgets.QMessageBox.warning(self, APP, message))
        for custom in self.project.customs():
            self.queue_thumbnail(custom)

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_started", False):
            self._started = True
            QtCore.QTimer.singleShot(0, self._startup_questions)

    # Preferred engine: chosen at the first start, the engine of a new project

    def _engine_choices(self):
        """(id, label) of the engines that can be installed or are, in the order of the Engine list."""
        return [(engine_id, f"{engine_id} · {name}") for engine_id, name in eleven.game_engines()
                if eleven.engine_state(engine_id) != "missing"]

    def choose_first_engine(self):
        """First start: which engine studio_render uses by default; it is installed at once and kept in the .ini."""
        choices = self._engine_choices()
        if not choices:
            return
        current = next((i for i, (engine_id, _) in enumerate(choices) if engine_id == "IE4"), 0)
        # An engine is needed to draw anything: the question comes back until one is installed
        while self.no_engine_installed():
            dialog = FirstEngineDialog(self, [label for _, label in choices], current)
            dialog.exec()
            self.set_default_engine(choices[dialog.combo.currentIndex()][0])

    def set_default_engine(self, engine_id):
        """Preferred engine: installed if it is not, kept in the .ini; an empty untitled project takes it at once."""
        if eleven.engine_state(engine_id) == "not installed" and not self._install(engine_id):
            return False
        try:
            self.controller.set_default_engine(engine_id)
        except ControllerError as error:
            QtWidgets.QMessageBox.warning(self, APP, error.message)
            return False
        return True

    def _fill_default_engine_menu(self):
        menu = self.default_engine_menu
        menu.clear()
        group = QtGui.QActionGroup(menu)
        preferred = self.preferences.engine
        for engine_id, label in self._engine_choices():
            state = eleven.engine_state(engine_id)
            action = menu.addAction(label + ("" if state == "ready" else "   (installed when chosen)"),
                                    lambda e=engine_id: self.set_default_engine(e))
            action.setCheckable(True)
            action.setChecked(engine_id == preferred)
            group.addAction(action)

    def no_engine_installed(self):
        return self.controller.no_engine_installed()

    def _startup_questions(self):
        """First start (no engine installed yet): the default engine. Then the engines whose zip changed since they
        were installed: proposed at every start, nothing is remembered."""
        if self.no_engine_installed():
            self.choose_first_engine()
        for update in self.controller.engine_updates():
            engine_id = update["id"]
            answer = QtWidgets.QMessageBox.question(
                self, APP, f"A new version of {engine_id} is available. Update it now?",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes)
            if answer == QtWidgets.QMessageBox.Yes:
                self._install(engine_id, update=True)
            else:
                self.controller.ignore_update(engine_id)
        engine_id = self.project.engine_id
        if eleven.engine_state(engine_id) == "not installed":
            # Installing the engine of the project draws its scene again
            self._ask_install(engine_id)

    @property
    def project(self):
        return self.controller.project

    @property
    def scene(self):
        return self.project.scene

    # The player of the controller: frame, playback, splits

    @property
    def frame(self):
        return self.controller.player.frame

    @property
    def playing(self):
        return self.controller.player.playing

    @property
    def speed(self):
        return self.controller.player.speed

    @property
    def splits(self):
        return self.controller.player.splits

    @property
    def last_frame(self):
        return self.controller.player.last_frame

    @property
    def success(self):
        return self.controller.success

    def open_asset(self, asset):
        """Double click: the asset alone in its own window (a model), or the script editor."""
        self.controller.player.pause()
        if not asset_windows.open_asset(self, asset):
            self.show_toast(f"<b style='color:{ACCENT}'>{asset.name}</b> has nothing to render on its own")

    # Title, toast

    def update_title(self):
        project = self.project
        template = f" [{project.template.name}]" if project.template is not None and project.path else ""
        self.setWindowTitle(f"{project.name}{'*' if project.dirty else ''}{template} - {APP}")

    def show_toast(self, html):
        self.toast.setText(html)
        self.toast.adjustSize()
        self.toast.move((self.width() - self.toast.width()) // 2, self.height() - self.toast.height() - 24)
        self.toast.raise_()
        self.toast.show()
        self._toast_timer.start()

    # Scene and frame

    def scene_changed(self, assets=True):
        self.gl.queue_prepare()
        self.controller.player.refresh()
        if self.selected_layer not in self.project.layers:
            self.selected_layer = None
        self.player.stage.editor.update()
        if assets:
            self.assets_panel.refresh()
        self.timeline.rebuild()
        self.update_frame()
        self.update_title()

    def split_index(self, frame):
        return self.controller.player.split_index(frame)

    def update_frame(self):
        frame = self.frame
        transport = self.player.transport
        transport.timecode.setText(timecode(frame))
        transport.frame_label.setText(f"frame {frame} / {self.last_frame} · 30 fps")
        index = self.split_index(frame)
        split = None
        if index is not None:
            name, a, b = self.splits[index]
            split = f"Split {name} · {frame - a}/{b - a}"
        cut = self.controller.player.cut_at(frame)
        self.player.stage.set_overlays(split, cut["label"] if cut is not None else None)
        if self.timeline.isVisible():
            self.timeline.update_frame()
        self.gl.update()

    def _view_drawn(self):
        pass

    def seek(self, frame):
        self.controller.player.seek(frame)

    def go_start(self):
        self.controller.player.go_start()

    def go_end(self):
        self.controller.player.go_end()

    def back_10(self):
        self.controller.player.step_seconds(-10)

    def forward_10(self):
        self.controller.player.step_seconds(10)

    def previous_frame(self):
        self.controller.player.step(-1)

    def next_frame(self):
        self.controller.player.step(1)

    def set_speed(self, speed):
        self.controller.player.set_speed(speed)

    def set_loop(self, on):
        self.controller.player.set_loop(on)

    def toggle_play(self):
        self.controller.player.toggle()

    def _tick(self):
        self.controller.player.tick()

    def _player_changed(self):
        """Playing or not, speed, loop: the transport and the timer of the playback follow the player."""
        player = self.controller.player
        transport = self.player.transport
        transport.set_playing(player.playing)
        transport.speed.setText(f"{player.speed:g}×")
        action = transport.speed_actions.get(player.speed)
        if action is not None and not action.isChecked():
            action.setChecked(True)
        if transport.loop.isChecked() != player.loop:
            transport.loop.setChecked(player.loop)
        if player.playing and not self.timer.isActive():
            self.timer.start()
        elif not player.playing:
            self.timer.stop()

    # Cameras

    def set_game_camera(self, on, keep_view=False):
        self.controller.camera.set_mode(GAME if on else FREE, keep_view)

    def reset_game_camera(self):
        """Back to the cameras of the animation, whatever was done with the mouse."""
        self.controller.camera.reset(GAME)

    def reset_free_camera(self, update=True):
        """First frame of the first camera imported, otherwise from above the origin."""
        if update:
            self.controller.camera.reset(FREE)
        else:
            self.controller.camera.reset_free_view()

    def frame_all(self):
        self.controller.camera.frame_all()

    def _camera_changed(self):
        self.player.set_game_camera(self.controller.camera.mode == GAME)
        self.gl.update()

    def _set_outlines(self, on):
        self.controller.set_display(outlines=on)

    def set_success(self, success):
        """The preview plays the technique as a success or a failure (the _success of its script)."""
        self.controller.set_success(success)

    def _success_changed(self, success):
        (self.player.success_button if success else self.player.failure_button).setChecked(True)
        self.scene_changed(assets=False)
        self.gl.update()

    def _set_lighting(self, on):
        self.controller.set_display(lighting=on)

    # View and options

    def _toggle_assets(self):
        on = self.assets_action.isChecked()
        self.assets_panel.setVisible(on)
        self.preferences.show_assets = on

    def _toggle_timeline(self):
        on = self.timeline_action.isChecked()
        self.timeline.setVisible(on)
        self.preferences.show_timeline = on
        if on:
            self.timeline.rebuild()

    def _toggle_squirrel(self):
        self.set_preference("squirrel", self.squirrel_action.isChecked())

    def _set_screenshot(self, destination):
        self.set_preference("screenshot", destination)

    # MCP server: agents connected to the window

    def start_mcp(self, port=None, fallback=True):
        """Serves the window on port (the preference by default); fallback: another free port when it is taken.
        Returns False, with a warning, when the server cannot start."""
        port = port or self.preferences.mcp_port
        try:
            http = self.mcp_server.start(port, fallback)
        except OSError as error:
            self._update_mcp_indicator()
            QtWidgets.QMessageBox.warning(self, APP, f"The MCP server could not start on port {port}: {error}")
            return False
        self._mcp_timer.start()
        self._update_mcp_indicator()
        self.show_toast(f"MCP server on <b style='color:{ACCENT}'>{http.host}:{http.port}</b>")
        return True

    def stop_mcp(self):
        self.mcp_server.stop()
        self._mcp_timer.stop()
        self._update_mcp_indicator()

    def set_mcp_enabled(self, on):
        """Options > MCP server: starts or stops the server now, and at the next starts of the window."""
        self.set_preference("mcp_enabled", bool(on))
        if on:
            self.start_mcp()
        else:
            self.stop_mcp()

    def set_mcp_port(self, port):
        """The port of the server: kept, and the server moves to it when it runs on another one."""
        if not self.set_preference("mcp_port", int(port)):
            return
        if self.mcp_server.running and self.mcp_server.port != port:
            self.start_mcp(port, fallback=False)

    def show_mcp_dialog(self):
        if self._mcp_dialog is None:
            self._mcp_dialog = McpDialog(self)
        self._mcp_dialog.refresh()
        self._mcp_dialog.show()
        self._mcp_dialog.raise_()
        self._mcp_dialog.activateWindow()

    def _update_mcp_indicator(self):
        server = self.mcp_server
        indicator = self.mcp_indicator
        if not server.running:
            indicator.hide()
            return
        clients = server.clients()
        if clients:
            names = sorted({client["name"] or "client" for client in clients})
            indicator.setText(f"<span style='color:{ACCENT}'>●</span> Agent connected")
            indicator.setToolTip(f"{', '.join(names)} on {server.url} (Options > MCP server)")
        else:
            indicator.setText(f"<span style='color:{FAINT}'>●</span> MCP")
            indicator.setToolTip(f"Serving AI agents on {server.url}, none connected (Options > MCP server)")
        indicator.show()

    def _agent_event(self, event):
        """An agent's request (on the Qt thread): a toast for what changes the project or the settings, few for a
        burst (ActionDigest)."""
        if event["kind"] == "called" and event["mutates"] and event["ok"]:
            text = self._agent_digest.add(event["operation"])
            if text:
                self._agent_toast(text)
        self._update_mcp_indicator()
        if self._mcp_dialog is not None and self._mcp_dialog.isVisible():
            self._mcp_dialog.refresh_clients()

    def _agent_tick(self):
        text = self._agent_digest.tick()
        if text:
            self._agent_toast(text)

    def _agent_toast(self, text):
        self.show_toast(text.replace("<b>", f"<b style='color:{ACCENT}'>"))
        self._agent_timer.start()

    # Engines

    def _show_engine(self, engine_id):
        index = self.engine_box.findData(engine_id, QtCore.Qt.UserRole)
        if index >= 0:
            self.engine_box.setCurrentIndex(index)

    def _installing(self, job):
        """An engine install started (from a menu or by an agent): told by a toast, and again at its end. The unzip
        runs in a worker thread: the window keeps drawing and answering meanwhile."""
        self.show_toast(f"{html.escape(job.label)}…")
        timer = QtCore.QTimer(self, interval=200)

        def poll():
            if not job.finished:
                return
            timer.stop()
            timer.deleteLater()
            names = ", ".join(getattr(job, "engines", [])) or job.label
            if job.status == "done":
                self.show_toast(f"<b style='color:{ACCENT}'>{html.escape(names)}</b> installed")
            else:
                self.show_toast(f"<b style='color:{ACCENT}'>{html.escape(names)}</b> could not be installed")

        timer.timeout.connect(poll)
        timer.start()

    def _install(self, engine_id, update=False):
        """Installs (or updates) an engine behind a progress dialog (the unzip runs in a worker thread, see _wait_job);
        False, after telling why, when it failed."""
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            if update:
                self.controller.update_engine(engine_id)
            else:
                self.controller.install_engine(engine_id)
        except ControllerError as error:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(self, APP, error.message)
            return False
        QtWidgets.QApplication.restoreOverrideCursor()
        return True

    def _ask_install(self, engine_id):
        answer = QtWidgets.QMessageBox.question(
            self, APP, f"{engine_id} is downloaded but not installed. Install it now?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes)
        return answer == QtWidgets.QMessageBox.Yes and self._install(engine_id)

    def _engine_chosen(self, index):
        engine_id = self.engine_box.itemData(index, QtCore.Qt.UserRole)
        try:
            self.controller.set_engine(engine_id)
        except ControllerError as error:
            if error.code != "ENGINE_NOT_INSTALLED" or not self._ask_install(engine_id):
                self._show_engine(self.project.engine_id)
                return
            self.controller.set_engine(engine_id)

    def reload_engine(self):
        self.controller.reload_engine()

    def _engine_changed(self, engine_id):
        """Material bindings, programs and textures are made again, and the thumbnails of the models."""
        self._show_engine(engine_id)
        self.gl.release_scene()
        for asset in self.project.walk():
            if (asset.kind == assets_module.MODEL and asset.model is not None) or asset.kind == assets_module.CUSTOM:
                self.queue_thumbnail(asset)
        self.scene_changed()

    # Assets

    def import_dialog(self):
        patterns = "*.xc *.xv *.xk *.pck *.xi *.png *.jpg *.jpeg" + (" *.nut *.nutb" if self.preferences.squirrel else "")
        title = "Level-5 files and images"
        template = self.project.template
        if template is not None and template.imports is not None:
            patterns = " ".join(pattern for rule in template.imports for pattern in rule.get("patterns", []))
            title = f"Files of {template.name}"
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Import", self._last_folder, f"{title} ({patterns});;All files (*)")
        if paths:
            self._last_folder = os.path.dirname(paths[0])
            self.import_files(paths)

    def _wait_job(self, job):
        """The wait_job of the controller: the reading of archives and the engine installs run while the window keeps
        running behind a progress dialog (the wait cursor is lifted meanwhile); other jobs behind the wait cursor
        only."""
        if job.finished:
            return
        loop = QtCore.QEventLoop()
        timer = QtCore.QTimer(interval=50)
        dialog = None
        cursor = QtWidgets.QApplication.overrideCursor() is not None
        if job.kind in ("read", "install", "update"):
            if cursor:
                QtWidgets.QApplication.restoreOverrideCursor()
            dialog = QtWidgets.QProgressDialog(f"{job.label}…", None, 0, max(job.total, 1), self)
            dialog.setWindowTitle(APP)
            dialog.setWindowModality(QtCore.Qt.WindowModal)
            dialog.setMinimumDuration(400)
            dialog.setAutoClose(False)
            dialog.setAutoReset(False)
        else:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)

        def poll():
            if dialog is not None and (job.kind == "read" or job.total > 1):
                dialog.setMaximum(max(job.total, 1))
                dialog.setValue(job.done)
                dialog.setLabelText(f"{job.label}… {job.done} / {job.total}")
            elif dialog is not None:
                dialog.setMaximum(0)     # one engine: no steps to count, a busy bar
            if job.finished:
                loop.quit()

        timer.timeout.connect(poll)
        timer.start()
        loop.exec(QtCore.QEventLoop.AllEvents if dialog is not None else QtCore.QEventLoop.ExcludeUserInputEvents)
        timer.stop()
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()
            if cursor:
                QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        else:
            QtWidgets.QApplication.restoreOverrideCursor()

    def import_files(self, paths):
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            result = self.controller.import_files(paths)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        not_taken = result["not_taken"]
        if not_taken:
            QtWidgets.QMessageBox.warning(
                self, APP, ("This file cannot be imported in this project:" if len(not_taken) == 1 else
                            "These files cannot be imported in this project:") + "\n\n" + "\n".join(not_taken)
                + f"\n\n{result['template']} only takes {result['accepted']}.")
        if result["refused"]:
            QtWidgets.QMessageBox.information(
                self, APP, "Squirrel scripts are turned off (Options > Languages > Squirrel):\n" + "\n".join(result["refused"]))
        if result["failed"]:
            QtWidgets.QMessageBox.warning(self, APP, "\n".join(result["failed"]))

    def _assets_changed(self, change):
        """The assets changed (here or through the controller): thumbnails, GPU resources, panels."""
        for asset in change.removed:
            if asset in self._thumbnail_queue:
                self._thumbnail_queue.remove(asset)
        for asset in change.thumbnails:
            self.queue_thumbnail(asset)
        if change.reason == "visible":
            self.timeline.canvas.update()
            self.gl.update()
            return
        if change.release:
            self.gl.release_scene()
        if change.select is not None:
            self.assets_panel.selected = change.select
        self.scene_changed()

    def _queue_models(self, asset):
        for each in [asset] + asset.children:
            if each.kind == assets_module.MODEL and each.model is not None:
                self.queue_thumbnail(each)

    def queue_thumbnail(self, asset):
        if asset not in self._thumbnail_queue:
            self._thumbnail_queue.append(asset)
        self.thumbnail_timer.start(0)

    def _render_next_thumbnail(self, force=False):
        if self.playing and not force:
            # A thumbnail takes the window for a moment: it waits for the playback to stop
            self.thumbnail_timer.start(500)
            return
        while self._thumbnail_queue:
            asset = self._thumbnail_queue.pop(0)
            if asset not in list(self.project.walk()):
                continue
            self._render_thumbnail(asset)
            self.assets_panel.repaint_tiles()
            break
        if self._thumbnail_queue:
            self.thumbnail_timer.start(0)

    def flush_thumbnails(self):
        while self._thumbnail_queue:
            self._render_next_thumbnail(force=True)

    def offscreen(self):
        return self.controller.offscreen()

    def _render_thumbnail(self, asset):
        try:
            models = [m.model for m in asset.members] if asset.kind == assets_module.CUSTOM else asset.model
            asset.thumbnail = offscreen_module.thumbnail(self.offscreen(), models, self.project.engine_id)
        except Exception:
            traceback.print_exc()
            asset.thumbnail = None

    def remove_asset(self, asset):
        try:
            self.controller.remove_asset(asset.path)
        except ControllerError as error:
            if error.code != "LOCKED_ASSET":
                raise
            self.show_toast(f"<b style='color:{ACCENT}'>{asset.name}</b> cannot be removed: {self.project.lock_text(asset)}")

    def replace_dialog(self, asset):
        """Replace…: another file takes the place of the asset; the links that still make sense are kept."""
        if not self.project.can_replace(asset):
            self.show_toast(f"<b style='color:{ACCENT}'>{asset.name}</b> cannot be replaced: {self.project.lock_text(asset)}")
            return
        folder = os.path.dirname(asset.source_path) if asset.source_path else self._last_folder
        if assets_module.is_script(asset.name):
            pattern = "Squirrel scripts (*.nut *.nutb)"
        elif asset.is_picture:
            pattern = "Images (*.xi *.png *.jpg *.jpeg)"
        else:
            pattern = "Level-5 archives (*.xc *.xv *.xk *.pck)"
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, f"Replace {asset.name}", folder, f"{pattern};;All files (*)")
        if path:
            self._last_folder = os.path.dirname(path)
            self.replace_asset(asset, path)

    def replace_asset(self, asset, path):
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            result = self.controller.replace_asset(asset.path, source_path=path)
        except ControllerError as error:
            QtWidgets.QApplication.restoreOverrideCursor()
            if error.code == "SCRIPTS_DISABLED":
                QtWidgets.QMessageBox.information(self, APP, error.message)
            else:
                QtWidgets.QMessageBox.warning(self, APP, error.message)
            return None
        QtWidgets.QApplication.restoreOverrideCursor()
        if result["warning"]:
            QtWidgets.QMessageBox.warning(self, APP, result["warning"])
        if result["lost"]:
            QtWidgets.QMessageBox.information(self, APP, "These links could not be kept:\n\n" + "\n".join(result["lost"]))
        return self.project.find(result["asset"]["path"])

    def rename_asset(self, asset, name):
        try:
            self.controller.rename_asset(asset.path, name)
        except ControllerError as error:
            QtWidgets.QMessageBox.warning(self, APP, error.message)
            self.scene_changed()

    def set_reference(self, asset):
        self.controller.set_reference_script(asset.path)

    def set_map(self, asset):
        self.controller.set_map(asset.path if asset is not None else None)

    def toggle_visible(self, asset):
        self.controller.set_visible(asset.path, not asset.visible)

    def unbind(self, source):
        self.controller.animation_unbind(source.path)

    def set_swapped(self, swapped):
        """The swap switch of a template: its slots take the other archives of the .pck, linked at once."""
        self.controller.set_swapped(swapped)

    def set_animation(self, target, source):
        try:
            self.controller.set_animation(target.path, source.path if source is not None else None)
        except ControllerError as error:
            self.show_toast(error.message)

    def group_selection(self):
        """Ctrl+G: the selected models become one custom object, named by the user."""
        project = self.project
        members = [a for a in self.assets_panel.selection if project.groupable(a)]
        order = [a for a in project.items if a in members]
        if len(order) < 2:
            self.show_toast("Select at least two models of the top level (Ctrl+click) to group them")
            return
        suggested = order[0].stem
        taken = {a.name.lower() for a in project.items}
        name = assets_module.unique_name(suggested, taken)
        name, ok = QtWidgets.QInputDialog.getText(self, "Custom object", "Name of the object:", text=name)
        if not ok or not name.strip():
            return
        try:
            self.controller.custom_create(name, [asset.path for asset in order])
        except ControllerError as error:
            QtWidgets.QMessageBox.warning(self, APP, error.message)

    def convert_script(self, asset, compile_):
        """Compile to .nutb / Decompile to .nut: a new script asset, or in place of the one of that name."""
        convert = self.controller.script_compile if compile_ else self.controller.script_decompile
        try:
            try:
                convert(asset.path)
            except ControllerError as error:
                if error.code != "ASSET_EXISTS":
                    raise
                answer = QtWidgets.QMessageBox.question(self, APP, f"{error.details['name']} already exists. Replace it?",
                                                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
                if answer != QtWidgets.QMessageBox.Yes:
                    return
                convert(asset.path, overwrite=True)
        except ControllerError as error:
            QtWidgets.QMessageBox.warning(self, APP, error.message)

    # Layers: pictures of the timeline drawn over the player

    def _layers_changed(self, change):
        """A layer changed through the controller: the selection, the timeline, the player and the cards follow."""
        project = self.project
        if change.reason == "add":
            asset = project.find(change.path)
            self.selected_layer = project.layer_of(asset) if asset is not None else None
            if not self.timeline.isVisible():
                self.timeline_action.setChecked(True)
                self._toggle_timeline()
        if self.selected_layer not in project.layers:
            self.selected_layer = None
        self.layers_changed(timeline=change.rebuild)
        if change.assets:
            self.assets_panel.refresh()

    def layers_changed(self, timeline=True):
        """A layer moved, changed size, duration or visibility: the frames, the player and the timeline follow."""
        self.timeline.update_range()
        self.player.transport.frame_label.setText(f"frame {self.frame} / {self.last_frame} · 30 fps")
        if timeline:
            self.timeline.rebuild()
        else:
            self.timeline.canvas.update()
        self.player.stage.editor.update()
        self.gl.update()
        self.update_title()

    def select_layer(self, layer):
        if layer is not self.selected_layer:
            self.selected_layer = layer
            self.player.stage.editor.update()
            self.timeline.canvas.update()

    def add_layer(self, asset, start=None):
        """Puts a picture in the timeline at a frame (the current one by default); one already there moves to it."""
        self.controller.layer_add(asset.path, start)

    def remove_layer(self, layer):
        if layer is None:
            return
        self.controller.layer_remove(layer.asset.path)

    def toggle_layer_visible(self, layer):
        self.controller.layer_update(layer.asset.path, visible=not layer.visible)

    def move_layer(self, layer, step):
        self.controller.layer_order(layer.asset.path, step=step)

    def fit_layer(self, layer):
        self.controller.layer_fit(layer.asset.path)

    def layer_menu(self, layer, position):
        """Right click on a picture in the timeline or in the player."""
        menu = QtWidgets.QMenu(self)
        visible = menu.addAction("Visible", lambda: self.toggle_layer_visible(layer))
        visible.setCheckable(True)
        visible.setChecked(layer.visible)
        if layer.asset.kind == assets_module.TEXT:
            menu.addAction("Edit text…", lambda: self.edit_text(layer.asset))
        menu.addSeparator()
        index = self.project.layers.index(layer)
        forward = menu.addAction("Bring forward", lambda: self.move_layer(layer, 1))
        forward.setEnabled(index < len(self.project.layers) - 1)
        backward = menu.addAction("Send backward", lambda: self.move_layer(layer, -1))
        backward.setEnabled(index > 0)
        menu.addAction("Native size, centred", lambda: self.fit_layer(layer))
        menu.addSeparator()
        menu.addAction("Remove from the timeline\tDel", lambda: self.remove_layer(layer))
        menu.exec(position)

    # Texts

    def add_text_dialog(self):
        dialog = text_dialog.TextDialog(self, title="Add text")
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        spec = dialog.spec()
        try:
            self.controller.text_add(spec["text"], spec["font"], spec["color"])
        except ControllerError as error:
            QtWidgets.QMessageBox.warning(self, APP, error.message)

    def edit_text(self, asset):
        """The window of a text asset: OK draws it again with its new text, font and color."""
        dialog = text_dialog.TextDialog(self, asset.text, title=f"Edit text · {asset.name}")
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return None
        spec = dialog.spec()
        if spec != asset.text:
            try:
                self.controller.text_update(asset.path, spec["text"], spec["font"], spec["color"])
            except ControllerError as error:
                QtWidgets.QMessageBox.warning(self, APP, error.message)
        return asset

    # Drag and drop of files

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        event.acceptProposedAction()
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        projects = [p for p in paths if p.lower().endswith(project_module.EXTENSION)]
        if projects:
            self.open_project_checked(projects[0])
            return
        if paths:
            self.import_files(paths)

    # Projects

    def confirm_discard(self):
        """True when the changes can go: nothing to lose, saved, or the user does not want them."""
        if not self.controller.has_unsaved_changes():
            return True
        answer = QtWidgets.QMessageBox.question(
            self, APP, f"Save the changes of {self.project.name}?",
            QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Discard | QtWidgets.QMessageBox.Cancel,
            QtWidgets.QMessageBox.Save)
        if answer == QtWidgets.QMessageBox.Save:
            return self.write_project()
        return answer == QtWidgets.QMessageBox.Discard

    def new_project(self):
        """Empty project: no asset, nothing rendered."""
        if not self.confirm_discard():
            return
        self.controller.new_project(discard_changes=True)

    def _project_changed(self, project):
        """Another project (the controller stopped the player at frame 0 and put the game camera back)."""
        self._thumbnail_queue.clear()
        self.gl.release_scene()
        self.selected_layer = None
        self._show_engine(project.engine_id)
        self.assets_panel.selected = None
        self.scene_changed()
        for asset in project.walk():
            if asset.kind == assets_module.MODEL and asset.model is not None and not asset.thumbnail:
                self.queue_thumbnail(asset)

    def open_project_dialog(self):
        if not self.confirm_discard():
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open project", self._last_folder,
                                                        "Studio Render Project (*.srp)")
        if path:
            self._last_folder = os.path.dirname(path)
            self.open_project(path)

    def open_project_checked(self, path):
        if self.confirm_discard():
            self.open_project(path)

    def open_project(self, path):
        """Opens a project once the user agreed to lose the changes of the current one (confirm_discard)."""
        try:
            try:
                self._open_project(path)
            except ControllerError as error:
                # An engine that is not installed is installed first when the user wants it
                if error.code != "ENGINE_NOT_INSTALLED" or not self._ask_install(error.details["engine"]):
                    raise
                self._open_project(path)
        except ControllerError as error:
            QtWidgets.QMessageBox.warning(self, APP, error.message)
            return False
        return True

    def _open_project(self, path):
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self.controller.open_project(path, discard_changes=True)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def export_asset(self, asset):
        """Export… of the asset menu: a save dialog with the formats of the asset (export.asset_formats), the export
        itself by the controller (which shows the toast)."""
        formats = export_module.asset_formats(asset)
        if not formats:
            return
        filters = export_module.file_filter(formats).split(";;")
        folder = self._last_export_folder or self._last_folder
        suggested = os.path.join(folder, export_module.file_name(asset.stem, "export") + formats[0])
        path, chosen = QtWidgets.QFileDialog.getSaveFileName(self, f"Export {asset.name}", suggested, ";;".join(filters))
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += formats[filters.index(chosen)] if chosen in filters else formats[0]
        self._last_export_folder = os.path.dirname(path)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            # The file dialog already asked whether to replace the file
            self.controller.export_asset(asset.path, path, overwrite=True)
        except ControllerError as error:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(self, APP, f"{asset.name} was not exported: {error.message}")
            return
        QtWidgets.QApplication.restoreOverrideCursor()

    def write_project_as(self):
        return self.write_project(ask=True)

    def write_project(self, ask=False):
        path = self.project.path
        if not path or ask:
            stem = self.project.reference.stem if self.project.reference else "project"
            if self.project.template is not None:
                stem = self.project.template.name
            suggested = os.path.join(self._last_folder, stem + ".srp")
            if self.project.path:
                suggested = self.project.path
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save project", suggested, "Studio Render Project (*.srp)")
            if not path:
                return False
            if not path.lower().endswith(project_module.EXTENSION):
                path += project_module.EXTENSION
            self._last_folder = os.path.dirname(path)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self.controller.save_project(path)
        except ControllerError as error:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(self, APP, error.message)
            return False
        QtWidgets.QApplication.restoreOverrideCursor()
        return True

    def closeEvent(self, event):
        if not self.confirm_discard():
            event.ignore()
            return
        self.timer.stop()
        model_module.shutdown_pool()
        event.accept()

    # Screenshot and export

    def screenshot(self):
        image = self.gl.grabFramebuffer()
        if self.preferences.screenshot == SCREENSHOT_CLIPBOARD:
            QtWidgets.QApplication.clipboard().setImage(image)
            self.show_toast(f"Frame <b style='color:{ACCENT}'>{self.frame}</b> copied to the clipboard")
            return
        suggested = os.path.join(self._last_folder, f"{self.project.name}_{self.frame:03d}.png")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save screenshot", suggested, "PNG (*.png)")
        if path:
            self._last_folder = os.path.dirname(path)
            if not image.save(path):
                QtWidgets.QMessageBox.warning(self, APP, f"{path} could not be written.")
            else:
                self.show_toast(f"<b style='color:{ACCENT}'>{os.path.basename(path)}</b> saved")

    def export_mp4(self):
        suggested = os.path.join(self._last_folder, f"{self.project.name}.mp4")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export .mp4", suggested, "MPEG-4 video (*.mp4)")
        if not path:
            return
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        self._last_folder = os.path.dirname(path)
        self.controller.player.pause()

        progress = QtWidgets.QProgressDialog("Rendering the video…", "Cancel", 0, self.last_frame + 1, self)
        progress.setWindowTitle(APP)
        progress.setWindowModality(QtCore.Qt.WindowModal)
        progress.setMinimumDuration(0)

        def step(job):
            progress.setValue(job.done)
            QtWidgets.QApplication.processEvents()
            if progress.wasCanceled():
                job.cancel()

        try:
            self.controller.export_mp4(path, wait=True, progress=step)
        except ControllerError as error:
            if error.code != "CANCELLED":
                QtWidgets.QMessageBox.warning(self, APP, error.message)
        finally:
            progress.close()


def _palette():
    palette = QtGui.QPalette()
    colors = {
        QtGui.QPalette.Window: BG, QtGui.QPalette.WindowText: FG, QtGui.QPalette.Base: BG,
        QtGui.QPalette.AlternateBase: PANEL_2, QtGui.QPalette.Text: FG, QtGui.QPalette.Button: PANEL_2,
        QtGui.QPalette.ButtonText: FG, QtGui.QPalette.Highlight: ACCENT, QtGui.QPalette.HighlightedText: "#002033",
        QtGui.QPalette.ToolTipBase: PANEL_2, QtGui.QPalette.ToolTipText: FG, QtGui.QPalette.PlaceholderText: FAINT,
        QtGui.QPalette.Mid: LINE, QtGui.QPalette.Midlight: RAISED, QtGui.QPalette.Dark: PANEL, QtGui.QPalette.Light: RAISED,
        QtGui.QPalette.Link: ACCENT,
    }
    for role, color in colors.items():
        palette.setColor(role, QtGui.QColor(color))
    for role in (QtGui.QPalette.WindowText, QtGui.QPalette.Text, QtGui.QPalette.ButtonText):
        palette.setColor(QtGui.QPalette.Disabled, role, QtGui.QColor(FAINT))
    return palette


def run(args):
    import faulthandler
    # A crash in the GPU driver or in moderngl still prints where it happened
    faulthandler.enable()
    surface = QtGui.QSurfaceFormat()
    surface.setVersion(3, 3)
    surface.setProfile(QtGui.QSurfaceFormat.CoreProfile)
    surface.setDepthBufferSize(24)
    surface.setSamples(4)
    QtGui.QSurfaceFormat.setDefaultFormat(surface)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setApplicationVersion(VERSION)
    try:
        app.styleHints().setColorScheme(QtCore.Qt.ColorScheme.Dark)
    except AttributeError:
        pass
    font = QtGui.QFont("Segoe UI")
    font.setPointSizeF(9.5)
    app.setFont(font)
    app.setPalette(_palette())
    app.setStyleSheet(STYLE)
    window = MainWindow(args)
    window.show()
    # --mcp / --mcp-port win over Options > MCP server
    port = getattr(args, "mcp_port", None)
    if getattr(args, "mcp", False) or window.preferences.mcp_enabled:
        window.start_mcp(port, fallback=port is None)
    return app.exec()
