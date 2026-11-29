"""Template projects (the official .srp such as HissatsuScene): their swap switch and the roles of their script."""
from core.controller import StudioController
from ops.registry import operation


@operation("template.set_swapped", mutates=True)
def template_set_swapped(ctl: StudioController, swapped: bool) -> dict:
    """The swap switch of a template (the "Swap" of the window): its slots take the other archives of the .pck (the
    other team, the other player...), linked at once. Returns {swapped, linked [{target, animation}]}.
    Errors: NO_TEMPLATE (the project is not a template).

    Args:
        swapped: true takes the other archives, false the first ones.
    """
    return ctl.set_swapped(swapped)


@operation("role.set", mutates=True)
def role_set(ctl: StudioController, path: str, role: str | None = None) -> dict:
    """What a top level asset or custom object is for the script of a template ("map", "gol", "bal1"...): the script
    shows, hides and moves it by that role. Returns its summary. Errors: INVALID_ARGUMENT (inside a package: its role
    comes from the template; not letters, digits, _).

    Args:
        path: path of a top level asset or custom object.
        role: the role; null or "" removes it.
    """
    return ctl.role_set(path, role)
