"""StudioRender introspection, read only: the render data of the installed engines (render defaults, combiners, ATR
presets, LUTs, GLSL sources, vertex programs), the same resources inside an archive, and what the renderer decides
for one mesh (render.material_inspect). See docs_read("rendering") for the pipeline and how to debug a material."""
from typing import Annotated

from pydantic import Field

from core.controller import StudioController
from ops.registry import operation

ENGINE_HELP = "engine id (IE4, IE5, YW2...); the project's engine when omitted. A composite engine (IE4+IE5) " \
              "looks in each of its engines in order."


@operation("render.engine_resources")
def render_engine_resources(ctl: StudioController, engine_id: str | None = None) -> dict:
    """The render data of an installed engine: its render defaults (name, hash, combiner, vertex program, skinned,
    fragment_lighting), the names of its combiners, LUTs, ATR presets and GLSL sources (gls), its vertex programs,
    its default render default, file version and scene ambient. A composite engine returns {composite, parts}.
    The engine data are read only. Errors: ENGINE_UNKNOWN, ENGINE_NOT_INSTALLED.

    Args:
        engine_id: engine id (IE4, IE5, YW2...); the project's engine when omitted.
    """
    return ctl.render_engine_resources(engine_id)


@operation("render.default_get")
def render_default_get(ctl: StudioController, engine_id: str | None = None, name: str | None = None,
                       hash: str | None = None) -> dict:
    """A render default of an engine, resolved: the combiner and vertex program it ties (and whether the engine has
    them), skinning, fragment lighting, the program built from its combiner (texture units, sources, lighting).
    A mesh names its render program by hash: render_material_inspect shows which one it got. Give name or hash.
    Errors: RESOURCE_NOT_FOUND (details.available), INVALID_ARGUMENT.

    Args:
        engine_id: engine id (IE4, IE5, YW2...); the project's engine when omitted. A composite engine (IE4+IE5)
            looks in each of its engines in order.
        name: name of the render default, e.g. "#FIX_TON_12_SIL" (the "#" may be left out).
        hash: render program hash as "0x1234ABCD" (as material_inspect and mesh_summary give it).
    """
    return ctl.render_default_get(engine_id, name, hash)


@operation("render.combiner_get")
def render_combiner_get(ctl: StudioController, engine_id: str | None = None, name: str | None = None,
                        asset_path: str | None = None, file: str | None = None) -> dict:
    """A texture combiner (the fragment stages of the 3DS): of an engine (name), or of the render library of an
    archive (asset_path + file). Returns its stages (sources, operands, combine functions, scale, buffer), the program
    built from them (texture units, sources, palette channels, lighting) and glsl, the body of the combiner function
    of the fragment shader (base_glsl: the stages before lighting, for the outlines of characters).
    Errors: RESOURCE_NOT_FOUND, FILE_NOT_FOUND, INVALID_ARGUMENT.

    Args:
        engine_id: engine id; the project's engine when omitted (with name).
        name: combiner of the engine, e.g. "#FIX_MDL" (see render_engine_resources).
        asset_path: an archive asset, for a combiner of its render library.
        file: with asset_path, the .cmb by file ("000.cmb"), name or index.
    """
    return ctl.render_combiner_get(engine_id, name, asset_path, file)


@operation("render.atr_get")
def render_atr_get(ctl: StudioController, engine_id: str | None = None, name: str | None = None,
                   asset_path: str | None = None, file: str | None = None) -> dict:
    """A render state (ATR): a preset of an engine (name) or the .atr of an archive (asset_path + file). Returns
    fields (as written, GL enums by name; null = not set, the engine default applies), resolved (what the draw uses:
    blend factors and equations, depth test / write / function, alpha test / function / reference, cull, color
    mask) and not_drawn (stencil or depth bias set in the file, which studio_render does not draw).
    Errors: RESOURCE_NOT_FOUND, FILE_NOT_FOUND, INVALID_ARGUMENT.

    Args:
        engine_id: engine id; the project's engine when omitted.
        name: ATR preset of the engine, e.g. "#FIX_3D".
        asset_path: an archive asset, for one of its .atr files.
        file: with asset_path, the .atr file ("000.atr") or the name of its material.
    """
    return ctl.render_atr_get(engine_id, name, asset_path, file)


@operation("render.lut_get")
def render_lut_get(ctl: StudioController, engine_id: str | None = None, name: str | None = None,
                   asset_path: str | None = None, file: str | None = None, values: bool = True) -> dict:
    """A fragment lighting table (LUT): of an engine (name) or of the render library of an archive (asset_path +
    file). Returns its 256 values and deltas, min / max, and samples at a few inputs as the shader reads it
    (samples_absolute for |x| in 0..1, samples_signed for -1..1). Errors: RESOURCE_NOT_FOUND, FILE_NOT_FOUND.

    Args:
        engine_id: engine id; the project's engine when omitted.
        name: LUT of the engine, e.g. "#FIX_TN".
        asset_path: an archive asset, for a LUT of its render library.
        file: with asset_path, the .lut by file ("000.lut"), name or index.
        values: include the 256 values and deltas (false: the summary and samples only).
    """
    return ctl.render_lut_get(engine_id, name, asset_path, file, values)


@operation("render.gls_get")
def render_gls_get(ctl: StudioController, name: str, engine_id: str | None = None) -> dict:
    """A GLSL source shipped with an engine (gls folder: VTX000..., FRG000..., GEO000), the reference StudioRender's
    shaders were written from. Errors: RESOURCE_NOT_FOUND (details.available).

    Args:
        name: VTX000, FRG001, GEO000... (see render_engine_resources, gls).
        engine_id: engine id; the project's engine when omitted.
    """
    return ctl.render_gls_get(name, engine_id)


@operation("render.vertex_program_get")
def render_vertex_program_get(ctl: StudioController, engine_id: str | None = None, name: str | None = None,
                              asset_path: str | None = None, shdc: str | None = None,
                              program_index: Annotated[int, Field(ge=0)] = 0) -> dict:
    """A vertex program. Of an engine (name): its entry (skinned, skin uniforms, shipped GLSL index) and the shipped
    GLSL source; the engine's programs are drawn with StudioRender's own vertex stage. Of an archive: a vertex shader
    binary (asset_path + shdc) or a vertex program of its render library (asset_path + name): a summary of its
    programs (entry points, instruction count, inputs and outputs, uniforms, constants, labels) and glsl, the vertex
    stage StudioRender translates from the binary (glsl_error when an instruction cannot be translated: the mesh is
    then drawn with the default vertex stage). Errors: RESOURCE_NOT_FOUND, FILE_NOT_FOUND, INVALID_ARGUMENT.

    Args:
        engine_id: engine id; the project's engine when omitted.
        name: vertex program of the engine ("#FIX_CLR"), or with asset_path one of the archive's render library.
        asset_path: an archive asset, for its vertex shader binaries.
        shdc: with asset_path, the SHDnnn.shdc by file or index.
        program_index: the program of the binary (with shdc).
    """
    return ctl.render_vertex_program_get(engine_id, name, asset_path, shdc, program_index)


@operation("render.material_inspect")
def render_material_inspect(ctl: StudioController, asset_path: str, mesh: str, lighting: bool | None = None,
                            compile: bool = True, sources: bool = True) -> dict:
    """Everything the renderer decides to draw one mesh, to debug a material that looks wrong:
    drawing_engine (for a composite engine, the one that knows all the archive's render programs), render_program
    (hash; source "archive" when the archive's render library has it, else "engine" with the render default used and
    whether it matched the hash), program (texture units, sources, palette channels, lighting) and combiner_glsl,
    textures (per unit: texture, mode, size, sampler, sampled, mipmaps), palette (mask colors of Miximax heads),
    state (resolved ATR: blend, depth, alpha test, cull, color mask), material_detail (the material's own ATR fields),
    lighting (on or off, the light, scene ambient, the lighting material and its tables, the environment uniforms),
    options (shader options), vertex_kind ("archive": the vertex stage translated from its shader binary,
    "studio_render": StudioRender's), vertex_source and fragment_source (the final GLSL, without the #version line),
    compile (ok, vertex_used, errors) and the outline options. drawn is false when the mesh has no program, or when
    its vertex program is of the other kind than the mesh (not_drawn says why: a skinned mesh under #FIX_MDL /
    #FIX_SPR, a rigid mesh under #FIX_MDS; the game shows nothing of it).
    Errors: MESH_NOT_FOUND (details.meshes), NOT_A_MODEL, ASSET_NOT_FOUND.

    Args:
        asset_path: path of a model asset (see asset_list).
        mesh: the mesh by name or index (as mesh_summary lists them).
        lighting: fragment lighting on or off; as the player draws it when omitted.
        compile: compile the sources as the renderer does and report the errors.
        sources: include the full vertex and fragment sources (they are long; false gives their length).
    """
    return ctl.render_material_inspect(asset_path, mesh, lighting, compile, sources)


@operation("render.lighting_get")
def render_lighting_get(ctl: StudioController) -> dict:
    """The lighting the player draws with: the fragment lighting switch (and the outlines), the light StudioRender
    puts in every scene (a white light from the upper left of the viewer, in eye space) and the scene ambient of
    each engine of the project. They are fixed by StudioRender: player_set_display(lighting=...) switches the
    lighting on or off."""
    return ctl.render_lighting_get()
