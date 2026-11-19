"""Operations on the assets of the project."""
from typing import Literal

from controller import StudioController
from ops.registry import operation

AssetKind = Literal["model", "skeleton", "animation", "camera", "light", "image", "other", "squirrel", "package",
                    "custom", "text"]


@operation("asset.list")
def asset_list(ctl: StudioController, kind: AssetKind | None = None, recursive: bool = True) -> dict:
    """The assets of the project in project order, with their summary: path (the stable id the other operations
    take, e.g. "whs0001.pck/whs0001_aa1.xc"), uid, kind, parent, visible, lock, role, error, children, animation
    bound, whether it is in the timeline, and what can be done to it (remove, replace, rename).

    Args:
        kind: only the assets of this kind.
        recursive: include the archives inside the packages (.pck) and the members of custom objects.
    """
    assets = ctl.asset_list(kind, recursive)
    return {"count": len(assets), "assets": assets}
