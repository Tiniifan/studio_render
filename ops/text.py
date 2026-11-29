"""Texts: picture assets drawn with a bitmap font of the game, placed in the timeline like images."""
from core.controller import StudioController
from ops.registry import operation


@operation("text.fonts", standalone=True)
def text_fonts(ctl: StudioController) -> dict:
    """The fonts a text can use, each with every character it draws, and the default font and color (#RRGGBB)."""
    return ctl.text_fonts()


@operation("text.check", standalone=True)
def text_check(ctl: StudioController, text: str, font: str | None = None) -> dict:
    """What a text would give, without making it: missing_characters (not in the font: they are not drawn),
    drawable (at least one character is) and size [width, height] of the picture in pixels (of the 400x240 3DS top
    screen at scale 1). Errors: FONT_UNKNOWN.

    Args:
        text: the text; "\\n" starts a new line.
        font: name of a font (see text_fonts); the default font when not given.
    """
    return ctl.text_check(text, font)


@operation("text.add", mutates=True)
def text_add(ctl: StudioController, text: str, font: str | None = None, color: str | None = None,
             add_to_timeline: bool = False, start: int | None = None, duration: int | None = None) -> dict:
    """A new text asset; with add_to_timeline, its layer too (native size, centred on the screen: place it with
    layer_place or layer_update). Returns {missing_characters, drawable, size, asset: summary, layer (or null)}.
    Errors: FONT_UNKNOWN, INVALID_ARGUMENT (color), TEXT_NOT_DRAWABLE (the font draws none of the characters),
    TEXT_FAILED.

    Args:
        text: the text; "\\n" starts a new line.
        font: name of a font (see text_fonts); the default font when not given.
        color: color "#RRGGBB"; the default color when not given.
        add_to_timeline: put it in the timeline at once.
        start: first frame of its layer (30 fps); the frame shown by default.
        duration: frames its layer lasts (90 by default, at least 1).
    """
    return ctl.text_add(text, font, color, add_to_timeline, start, duration)


@operation("text.update", mutates=True)
def text_update(ctl: StudioController, path: str, text: str | None = None, font: str | None = None,
                color: str | None = None) -> dict:
    """Another text, font or color for a text asset (what is not given stays); its layer keeps its place, scale and
    timing. Returns {missing_characters, drawable, size, asset, text}. Errors: NOT_A_TEXT, FONT_UNKNOWN,
    TEXT_NOT_DRAWABLE.

    Args:
        path: path of the text asset.
        text: the new text.
        font: the new font.
        color: the new color "#RRGGBB".
    """
    return ctl.text_update(path, text, font, color)
