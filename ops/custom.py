"""Custom objects: models of the top level drawn together as one object (a head, a body, studs), animated by one
animation."""
from core import assets as assets_module
from core.controller import ControllerError, StudioController
from ops.registry import operation


def _custom(ctl, path):
    asset = ctl.find(path, strict=True)
    if asset.kind != assets_module.CUSTOM:
        raise ControllerError("NOT_A_CUSTOM", f"{asset.name} is not a custom object.", path=asset.path)
    return asset


@operation("custom.create", mutates=True)
def custom_create(ctl: StudioController, name: str, members: list[str], index: int | None = None) -> dict:
    """A custom object made of models of the top level (not inside a package), drawn as one object: bind an animation
    to it with animation_bind (an animation bound to a member goes to the object). Returns its summary (its path is its
    name). Errors: NOT_GROUPABLE (not a model of the top level), INVALID_NAME (empty or taken), ASSET_NOT_FOUND.

    Args:
        name: name of the custom object.
        members: paths of the models, at least one.
        index: its place among the top level assets (the end by default).
    """
    return ctl.custom_create(name, members, index)


@operation("custom.update", mutates=True)
def custom_update(ctl: StudioController, path: str, members: list[str]) -> dict:
    """Other members for a custom object; it keeps its place, name and animation. Returns its summary.
    Errors: NOT_A_CUSTOM, LOCKED_ASSET (a template's), NOT_GROUPABLE.

    Args:
        path: path (name) of the custom object.
        members: paths of the models, at least one.
    """
    return ctl.custom_update(path, members)


@operation("custom.delete", mutates=True)
def custom_delete(ctl: StudioController, path: str) -> dict:
    """Deletes a custom object; its member models stay in the project. Returns {removed}.
    Errors: NOT_A_CUSTOM, LOCKED_ASSET.

    Args:
        path: path (name) of the custom object.
    """
    return ctl.remove_asset(_custom(ctl, path).path)


@operation("custom.rename", mutates=True)
def custom_rename(ctl: StudioController, path: str, new_name: str) -> dict:
    """Renames a custom object; returns its summary. Errors: NOT_A_CUSTOM, LOCKED_ASSET, INVALID_NAME.

    Args:
        path: path (name) of the custom object.
        new_name: its new name.
    """
    return ctl.rename_asset(_custom(ctl, path).path, new_name)
