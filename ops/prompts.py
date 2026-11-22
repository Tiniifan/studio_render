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


@prompt("edit_mesh_geometry")
def edit_mesh_geometry(asset: str, change: str, mesh: str = "") -> str:
    """Changes the geometry of a mesh of an archive with archive_edit (move, scale, delete or reshape vertices),
    checks the render before and after, and keeps the change only when it looks right.

    Args:
        asset: path of the archive asset (see asset_list), e.g. "b000002.xc".
        change: what to do to the mesh, in words ("raise it by 2 units", "remove the triangles below the waist"...).
        mesh: the mesh (file "000.prm", name or index); found from the summary when empty.
    """
    target = f"the mesh {mesh!r}" if mesh else "the mesh the change is about (pick it from the summary)"
    return "\n".join([
        f"Edit the geometry of {target} of {asset} in studio_render: {change}.",
        "",
        "1. docs_read(\"editing\") if you have not: the Mesh fields and the examples; docs_read(\"formats/xmpr\") "
        "for the mesh format (24 bones at most, skinned / rigid render programs, what saving does).",
        f"2. mesh_summary({{\"asset_path\": {asset!r}}}) (or archive_summary): vertices, triangles, bounds, bones, "
        "material. Units are those of the file; y is up.",
        f"3. asset_preview({{\"path\": {asset!r}}}) to see the asset alone before the change, framed on it "
        "(asset_preview_info: its animations, splits and last frame; asset_preview_sheet for several frames of its "
        "animation). Keep the camera of its info (yaw, pitch, distance, target) to draw the same view after. "
        "render_frame shows it in the scene.",
        "4. Write the script on `archive.mesh(...)` with numpy: positions (N, 3), normals, uv0/uv1, triangles (M, 3). "
        "Every triangle of an outlined mesh is stored twice (the second copy reversed): delete or move both. Keep "
        "normals consistent (recompute them when the shape changes a lot). Print a few numbers (bounds, counts).",
        f"5. archive_edit({{\"asset_path\": {asset!r}, \"script\": ..., \"commit\": false}}): a dry run. Read stdout and "
        "validation (errors block the commit, warnings are the addon's checks).",
        "6. archive_edit again with commit true; asset_preview again with the same frame and camera values, and "
        "compare the image with the one before.",
        "7. If it is wrong, asset_undo and try again. When it is right, project_save.",
        "",
        "Report the change (counts and bounds before / after), the warnings, and the frames you checked.",
    ])


@prompt("debug_material")
def debug_material(asset: str, mesh: str = "") -> str:
    """Investigates why a mesh is drawn wrong (too dark, not transparent, wrong color, missing): its material, render
    state, lighting, textures and render program, then a fix tried with archive_edit and checked on a render.

    Args:
        asset: path of the archive asset.
        mesh: the mesh drawn wrong (file, name or index); every mesh of the archive when empty.
    """
    which = f"mesh_summary({{\"asset_path\": {asset!r}, \"mesh\": {mesh!r}}})" if mesh else \
        f"mesh_summary({{\"asset_path\": {asset!r}}})"
    return "\n".join([
        f"Find why a mesh of {asset} is drawn wrong in studio_render, and fix it if the archive is at fault.",
        "",
        f"1. {which}: material, render program (hash), draw priority, base transparency, bones.",
        f"2. archive_summary({{\"asset_path\": {asset!r}}}): the material's render state (blend, depth, alpha test, "
        "cull), whether it is lit, its textures (size, pixel format). archive_read_file with format \"json\" on its "
        ".atr / .mtr for the whole state; texture_get to look at a texture.",
        "3. render_frame (or asset_preview: the asset alone, closer) to see the problem; the validation warnings of a dry run (archive_edit with commit false and "
        "an empty change such as print(archive.material(0).resolved())) tell an unknown render program or a skinned / "
        "rigid mismatch. docs_read(\"formats/atr\") (render state), \"formats/mtr\" (lighting), \"formats/imgc\" "
        "(textures and pixel formats), \"formats/cmb\" (combiners) explain the fields.",
        f"   render_material_inspect({{\"asset_path\": {asset!r}, \"mesh\": ...}}) shows what the renderer decided for "
        "a mesh: render program (archive or engine render default, matched or not), combiner, texture units, "
        "resolved state, lighting and the final shaders (docs_read(\"rendering\"), section Debugging a material).",
        "4. Try a fix with archive_edit (render state through archive.material(...).atr + save_material, a texture "
        "with save_texture, mesh fields with save_mesh), commit true and render true; asset_undo when it does not help.",
        "",
        "Report the cause you found (with the field values), what you changed, and the render before / after.",
    ])


@prompt("add_mesh_variant")
def add_mesh_variant(asset: str, mesh: str = "0", look: str = "") -> str:
    """Adds a copy of a mesh of an archive with a material and texture of its own (a structural edit: new .prm,
    material, texture and RES.bin entries), checks it on a render, and keeps it only when it looks right.

    Args:
        asset: path of the archive asset (see asset_list), e.g. "b000002.xc".
        mesh: the mesh to copy (file "000.prm", name or index).
        look: what the copy should look like, in words ("red", "a checker texture", "moved to the right"...).
    """
    wanted = f" It should look: {look}." if look else ""
    return "\n".join([
        f"Add a variant of the mesh {mesh!r} of {asset} in studio_render: a copy with its own material and texture."
        + wanted,
        "",
        "1. docs_read(\"formats/res\"): how RES.bin numbers the files and links mesh -> material -> textures; "
        "docs_read(\"editing\") section Structural changes.",
        f"2. mesh_summary({{\"asset_path\": {asset!r}, \"mesh\": {mesh!r}}}): its name, material and bounds; "
        f"asset_preview({{\"path\": {asset!r}}}) to see it before, keeping the camera of the info.",
        f"3. material_duplicate({{\"asset_path\": {asset!r}, \"material\": <its material>, \"name\": <new name>}}).",
        "4. Make the picture (a PNG, 8 to 1024 pixels a side, multiples of 8), then texture_add with the new "
        "material and slot 0 (unit 0 is the main texture), and the sampler you need (wrap_s, wrap_t...).",
        f"5. mesh_duplicate({{\"asset_path\": {asset!r}, \"mesh\": {mesh!r}, \"name\": <new name>, \"material\": "
        "<the new material>}}); move it with archive_edit (archive.mesh(<new name>).positions, save_mesh) so it does "
        "not sit inside the original.",
        "6. asset_preview again with the same frame and camera values: the copy must show with its texture. Each step "
        "is undone with asset_undo; read the validation of each result (an error means nothing changed).",
        "",
        "Report the new mesh, material and texture names, the files added (changed) and what the render showed.",
    ])
