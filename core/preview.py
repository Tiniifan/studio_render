"""One asset (or custom object) alone in a scene of its own, with its animations: what the asset window shows
(asset_windows.AssetPlayer) and what the asset.preview operations render. No Qt here.

The scene holds the parts of the asset that have meshes, bones or animations; they play their own animations and the
animation bound to the asset in the project (a custom object or a top level archive with an armature), or another
animation archive chosen in its place. A split of those animations ("01", "02"...) can be played alone: its frames
then count from 0.
"""
import math

import numpy as np

from core import assets as assets_module
from core.scene import Entry, Scene, View

FRAMING_PITCH = 8.0     # degrees above the object of the framed view (as the thumbnails)
BUSIEST_SAMPLES = 24    # frames looked at to find the one where the most meshes are drawn


def renderable(asset):
    """The asset has something to draw on its own: a custom object with members, or an archive with meshes."""
    if asset.kind == assets_module.CUSTOM:
        return bool(asset.members)
    return asset.model is not None and any(part.meshes for part in asset.model.walk())


def animated_entries(project, asset):
    """The entries of an asset in the project scene that hold animations of their own."""
    return [entry for entry in project.scene.owned(asset) if entry.own_animations]


class AssetPreview:
    """The scene of one asset alone. animation: an asset whose archives hold animations, played in place of the one
    bound to the asset (None: the bound one); it must hold animations (see animated_entries)."""

    def __init__(self, project, asset, animation=None):
        self.asset = asset
        self.scene = Scene()
        self.scene.engine_id = project.engine_id
        self.chosen = animation is not None
        if animation is None and project.animatable(asset):
            animation = project.animation_of(asset)
        if animation is asset:
            animation = None    # its own animations are played anyway
        self.animation = animation
        self.sources = animated_entries(project, animation) if animation is not None else []
        members = asset.members if asset.kind == assets_module.CUSTOM else [asset]
        for member in members:
            for part in member.model.walk():
                if part.meshes or part.bones or part.animations:
                    entry = Entry(part, self.scene.engine_id)
                    entry.bound = list(self.sources)
                    self.scene.entries.append(entry)
        if asset.kind == assets_module.CUSTOM:
            for entry in self.scene.entries:
                entry.skin_group = self.scene.entries
        self.drawn = [entry for entry in self.scene.entries if entry.has_meshes]
        self.frame_count = max((a.frame_count for entry in self.scene.entries for a in entry.animations), default=0)
        self.splits = self._splits()
        self.split = None

    def _splits(self):
        """[{name, start, end}] of the animations played, by first frame (the first archive that names a split)."""
        found = {}
        models = [entry.model for entry in self.scene.entries] + [source.model for source in self.sources]
        for model in models:
            for splits in model.splits.values():
                for split in splits:
                    found.setdefault(split["name"], {"name": split["name"], "start": int(split["start"]),
                                                     "end": int(split["end"])})
        return sorted(found.values(), key=lambda split: (split["start"], split["name"]))

    def set_split(self, name):
        """Plays only the split name (frames from 0), None the whole animation; False when there is no such split."""
        if name is None:
            self.split = None
            self.scene.frame_map = None
            return True
        split = next((s for s in self.splits if s["name"] == name), None)
        if split is None:
            return False
        self.split = split
        ranges = {"bone": (split["start"], split["end"])}
        models = [entry.model for entry in self.scene.entries] + [source.model for source in self.sources]
        for kind in ("uv", "material"):
            # The UV and material animations play their own .imminf / .mtminf split (one frame later in the game)
            own = next((s for model in models for splits in model.kind_splits.get(kind, {}).values() for s in splits
                        if s["name"] == name), None)
            ranges[kind] = (own["start"], own["end"]) if own is not None else ranges["bone"]

        def frame_map(entry, frame):
            local = max(float(frame), 0.0)
            return {kind: float(a) + min(local, float(b) - float(a)) for kind, (a, b) in ranges.items()}

        self.scene.frame_map = frame_map
        return True

    @property
    def last_frame(self):
        """Last frame played (30 fps): the end of the longest animation, or of the split from its start."""
        if self.split is not None:
            return self.split["end"] - self.split["start"]
        return self.frame_count

    @property
    def animated(self):
        """The asset is moved by an animation of another archive: the camera may follow it."""
        return bool(self.sources)

    def clamp(self, frame):
        return int(max(0, min(self.last_frame, int(frame))))

    def bounds(self, frame):
        """(low, high) corners of what is drawn at a frame, in scene units."""
        return self.scene.bounds(float(frame), self.drawn)

    def center(self, frame):
        low, high = self.bounds(frame)
        return (np.asarray(low) + np.asarray(high)) * 0.5

    def busiest_frame(self):
        """Frame where the most meshes are drawn: effects are often invisible at frame 0."""
        last = self.last_frame
        frames = sorted({int(round(f)) for f in np.linspace(0, last, min(last + 1, BUSIEST_SAMPLES))}) \
            if last > 0 else [0]
        best, best_count = 0, -1
        for frame in frames:
            count = sum(len(self.scene.evaluate(entry, float(frame), None)) for entry in self.drawn)
            if count > best_count:
                best, best_count = frame, count
        return best

    def frame_view(self, view, frame):
        """Frames the view on what is drawn at a frame, from the front, slightly above, straight."""
        low, high = self.bounds(frame)
        view.frame_bounds(low, high)
        view.yaw, view.pitch, view.roll = 0.0, math.radians(FRAMING_PITCH), 0.0
        return view

    def framed_view(self, frame):
        """A new View framed on a frame (see frame_view), with the default field of view."""
        return self.frame_view(View(), frame)

    def to_json(self):
        animation = self.animation
        return {
            "asset": self.asset.path,
            "kind": self.asset.kind,
            "animation": animation.path if animation is not None else None,
            "chosen": self.chosen,
            "own_animations": any(entry.own_animations for entry in self.scene.entries),
            "animated": self.animated,
            "split": self.split["name"] if self.split is not None else None,
            "last_frame": self.last_frame,
            "frames": self.last_frame + 1,
            "splits": [dict(split, last_frame=split["end"] - split["start"]) for split in self.splits],
        }
