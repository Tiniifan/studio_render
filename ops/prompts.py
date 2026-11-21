"""The prompts: guided recipes an MCP client offers its user, sent to the agent as a first message."""
from ops.registry import prompt


@prompt("make_technique_preview")
def make_technique_preview(archives: str, engine: str = "", text: str = "", output: str = "") -> str:
    """Makes the preview of a technique: a new project, its archives, a custom object animated, a text, a check of the
    frames, then a video.

    Args:
        archives: the files to import, absolute paths separated by ";" (models, animation, camera archives, or a .pck).
        engine: the engine id of the game (IE4, IE5, YW2...); the default engine when empty.
        text: a text to show over the scene (the name of the technique...); none when empty.
        output: absolute path of the .mp4 to write; no video when empty.
    """
    steps = [
        "Make a preview of a special technique in studio_render. Read docs_read(\"guide\") first if you have not.",
        "",
        f"1. project_new({{\"engine\": \"{engine}\", \"discard_changes\": false}})" if engine else
        "1. project_new() (ask before discarding unsaved changes: UNSAVED_CHANGES).",
        "   Check engine_list: the engine must be \"ready\" (engine_install or engine_set with install_if_missing).",
        f"2. asset_import({{\"paths\": {[path.strip() for path in archives.split(';') if path.strip()]!r}}}) and read "
        "what was added, refused or failed.",
        "3. asset_list: find the models (kind model / skeleton), the animations and the cameras. A .pck links its "
        "animations by itself: check the animation field of each target.",
        "4. When a character is made of several models (head, body, studs), group them: custom_create(name, members), "
        "then animation_bind(animation_path, target_path) on the custom object.",
        "5. camera_set_mode(\"game\") and camera_list_game: the cuts of the camera archives.",
    ]
    if text:
        steps += [f"6. text_check({text!r}) for missing characters, then text_add({text!r}, add_to_timeline=true) and "
                  "layer_place (anchor, margin) or layer_align_to_cut to time it on a cut."]
    steps += [
        "7. Check the frames: render_contact_sheet (or render_frame at a few frames) and look at them. Fix what is "
        "wrong (an animation not bound, a model hidden, the camera...).",
        "8. project_save with a path when the project was never saved.",
    ]
    if output:
        steps += [f"9. render_export_mp4({{\"path\": {output!r}}}) and report its result (frames, size)."]
    steps += ["", "Report what you did, what the frames show, and anything refused (with its error code)."]
    return "\n".join(steps)


@prompt("retime_layers")
def retime_layers(rule: str = "") -> str:
    """Places the pictures and texts of the timeline on the camera cuts (or the splits) and checks them.

    Args:
        rule: how to time them ("one layer per cut", "the title on the first cut"...); free text, one layer per cut in
            order when empty.
    """
    rule = rule or "each layer, in order, lasts one camera cut (layer 0 on cut 0, layer 1 on cut 1...)"
    return "\n".join([
        "Retime the layers of the studio_render timeline on the camera cuts.",
        "",
        "1. timeline_get: the layers (asset, start, duration, x, y, width, height), the cuts (index, start, end) and "
        "the splits. Frames are at 30 fps; positions in pixels of the 400x240 3DS top screen, origin at the top left.",
        f"2. Rule: {rule}.",
        "3. For each layer: layer_align_to_cut(asset_path, cut_index) (or split_name); adjust with layer_update "
        "(start, duration) when the rule asks for an offset. Place it with layer_place (anchor, scale, margin).",
        "4. Draw order: layer_order (index 0 is drawn first, under the others).",
        "5. Check: for each cut, render_frame at a frame inside it (or one render_contact_sheet of those frames) and "
        "look that every layer shows where and when it should.",
        "6. Report the new timing of each layer (start, end) and the frames you checked.",
    ])
