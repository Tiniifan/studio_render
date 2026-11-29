"""What StudioRender draws with, as JSON: the render data of the engines and, for one mesh, every decision of
renderer.MaterialBinding with the final shader sources. Read only, no Qt, no OpenGL (the controller compiles the
sources when asked, with its context without a window).

The engine data come from the installed engine folders (render_defaults/, combiners/, atr/, luts/, gls/,
vertex_programs.json, engine.json) and are never written here: they are shared by every project and replaced at each
update. The files of the archives (render library: .cmb, .lut, SHDnnn.shdc; .atr of the materials) are read from the
archive bytes.
"""
import os
import zlib

from core import eleven
from core import renderer
from core import scene as scene_module

LUT_SAMPLE_POINTS = (-1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5, 0.75, 1.0)


class InfoError(Exception):
    """A missing resource: code is the ControllerError code the controller raises with it."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def name_hash(name):
    return zlib.crc32(name.encode("shift-jis"))


def hex_hash(value):
    return f"0x{value:08X}"


def gl_name(value):
    """The name of a GL enum of the render states (SRC_ALPHA, LEQUAL...), the value itself when unknown."""
    if isinstance(value, bool) or not isinstance(value, int):
        return value
    import edit
    return edit.atr_constants().get(value, value)


# Engines

def engine_folder(engine_id):
    return eleven.game_manager().data_directory(engine_id)


def gls_names(engine_id):
    folder = os.path.join(engine_folder(engine_id), "gls")
    if not os.path.isdir(folder):
        return []
    return sorted(os.path.splitext(name)[0] for name in os.listdir(folder) if name[:3] in ("VTX", "FRG", "GEO"))


def render_default_summary(render_default):
    data = render_default.data
    summary = {"name": render_default.name, "hash": hex_hash(render_default.render_program_hash)}
    summary.update({key: value for key, value in data.items() if key not in ("name", "stages")})
    if "stages" in data:
        summary["own_combiner_stages"] = len(data["stages"])
    return summary


def engine_resources(engine_id):
    """The render data of an installed engine: names of its combiners, LUTs, ATR presets, GLSL sources, render
    defaults and vertex programs."""
    engines, render_defaults, resources = eleven.engines(), eleven.render_defaults(), eleven.resources()
    engine = engines.get_engine(engine_id)
    info = resources.engine_info(engine_id)
    vertex_programs = resources.load_vertex_programs(engine_id)
    return {
        "engine": engine_id,
        "name": engine.name,
        "data_version": info.get("version"),
        "file_version": engine.file_version,
        "scene_ambient": engines.get_scene_ambient(engine_id),
        "default_render_default": info.get("default_render_default"),
        "render_defaults": [render_default_summary(each) for each in render_defaults.get_render_defaults(engine_id)],
        "combiners": resources.combiner_names(engine_id),
        "luts": resources.engine_lut_names(engine_id),
        "atr": resources.engine_atr_names(engine_id),
        "gls": gls_names(engine_id),
        "vertex_programs": [{"name": name, "skinned": bool(entry.get("skinned")),
                             "gls_vertex": _gls_name("VTX", entry.get("gls_vertex"))}
                            for name, entry in vertex_programs.items()],
    }


def _gls_name(prefix, index):
    return None if index is None else f"{prefix}{int(index):03d}"


def _shipped(name):
    """The name of a shipped resource as engine.json and the render defaults write it (with its '#')."""
    return name if name.startswith("#") else "#" + name


def render_default(engine_id, name=None, program_hash=None):
    """A render default resolved: what it ties (combiner, vertex program, ATR, LUTs, lighting, skinning) and
    whether the engine has each of them."""
    render_defaults, resources = eleven.render_defaults(), eleven.resources()
    if program_hash is not None:
        found = render_defaults.find_render_default_by_hash(engine_id, program_hash)
    else:
        found = render_defaults.find_render_default(engine_id, name) or \
            render_defaults.find_render_default(engine_id, _shipped(name))
    if found is None:
        what = hex_hash(program_hash) if program_hash is not None else name
        raise InfoError("RESOURCE_NOT_FOUND", f"The engine {engine_id} has no render default {what}.",
                        engine=engine_id, kind="render_default", name=what,
                        available=[each.name for each in render_defaults.get_render_defaults(engine_id)])
    data = render_default_summary(found)
    stages = resources.render_default_stages(engine_id, found)
    combiner = found.data.get("combiner")
    data["combiner_found"] = stages is not None
    data["combiner_source"] = "render default" if "stages" in found.data else "engine"
    if stages is not None:
        data["program"] = program_summary(eleven.combiner().build_program(stages))
    vertex = found.data.get("vertex_program")
    entry = resources.find_vertex_program(engine_id, vertex) if vertex else None
    data["vertex_program_entry"] = entry
    data["is_engine_default"] = found.name == render_defaults.get_default_render_default(engine_id).name
    if combiner is not None and stages is None:
        data["note"] = f"The engine has no combiner {combiner}: the mesh is drawn with the combiner of the default " \
                       f"render default."
    return data


# Combiners

def program_summary(program):
    """What build_program made of the stages: texture units, sources, palette channels, lighting."""
    if program is None:
        return None
    summary = {
        "texture_units": sorted(program.texture_units),
        "sources": sorted(program.sources),
        "palette_channels": {str(stage): channel for stage, channel in sorted(program.palette_channels.items())},
        "uses_fragment_lighting": program.uses_fragment_lighting,
        "uses_primary_color": program.uses_primary_color,
        "buffer_color": list(program.buffer_color),
        "statements": len(program.statements),
    }
    if program.base is not None:
        summary["base"] = program_summary(program.base)
    return summary


def combiner(stages, name=None, source=None):
    """The stages of a combiner, the program build_program makes of them and its GLSL (generate_glsl: the body of
    the combiner function of the fragment shader)."""
    module = eleven.combiner()
    program = module.build_program(stages)
    data = {"name": name, "source": source, "stage_count": len(stages),
            "stages": [stage.to_dict() for stage in stages], "program": program_summary(program),
            "glsl": module.generate_glsl(program)}
    if program.base is not None:
        data["base_glsl"] = module.generate_glsl(program.base)
    return data


def engine_combiner(engine_id, name):
    stages = eleven.resources().load_combiner(engine_id, name) or eleven.resources().load_combiner(engine_id, _shipped(name))
    if stages is None:
        raise InfoError("RESOURCE_NOT_FOUND", f"The engine {engine_id} has no combiner {name}.", engine=engine_id,
                        kind="combiner", name=name, available=eleven.resources().combiner_names(engine_id))
    return combiner(stages, name, f"engine {engine_id}")


def archive_combiner(data, name, file):
    _, stages = eleven.cmb().read_cmb(data)
    return combiner(list(stages), name, f"archive file {file}")


# Render states

STATE_FIELDS = ("cull", "depth_test", "depth_write", "depth_func", "alpha_test", "alpha_func", "alpha_ref", "blend",
                "blend_rgb_equation", "blend_rgb_source", "blend_rgb_destination", "blend_alpha_equation",
                "blend_alpha_source", "blend_alpha_destination", "color_mask")


def resolved_state(resolved):
    """A state.ResolvedState as JSON, the GL enums by name."""
    return {field: (list(getattr(resolved, field)) if field == "color_mask" else gl_name(getattr(resolved, field)))
            for field in STATE_FIELDS}


def atr(state, file_version, name=None, source=None):
    """An ATR state: the fields as written (None: not set, inherited from the engine) and the state the draw uses
    (atr.resolve_state, as renderer.MaterialBinding resolves it)."""
    inherited = renderer._InheritedState(state)
    inherited["version"] = file_version
    resolved = eleven.state().ResolvedState(eleven.atr().resolve_state(inherited))
    unsupported = [field for field in eleven.state().UNSUPPORTED_FIELDS if state.get(field) not in (None, 0, 0.0, False)]
    return {"name": name, "source": source, "file_version": file_version,
            "fields": {key: gl_name(value) for key, value in state.items() if key != "version"},
            "resolved": resolved_state(resolved),
            "not_drawn": unsupported}


def engine_atr(engine_id, name):
    state = eleven.resources().load_atr(engine_id, name) or eleven.resources().load_atr(engine_id, _shipped(name))
    if state is None:
        raise InfoError("RESOURCE_NOT_FOUND", f"The engine {engine_id} has no ATR preset {name}.", engine=engine_id,
                        kind="atr", name=name, available=eleven.resources().engine_atr_names(engine_id))
    return atr(state, eleven.engines().get_engine(engine_id).file_version, name, f"engine {engine_id}")


def archive_atr(data, file, file_version):
    state = eleven.atr().read_atr(data)
    if state is None:
        raise InfoError("READ_FAILED", f"{file} is not an ATR file.", file=file)
    return atr(state, file_version, file, f"archive file {file}")


# LUTs

def lut(table, name=None, source=None, values=True):
    """A lighting table: 256 values and deltas, and samples (lighting.sample) at a few inputs, absolute (|x| in 0..1)
    and signed (-1..1)."""
    lighting = eleven.lighting()
    data = {"name": name, "source": source, "flag": getattr(table, "flag", None),
            "first": float(table.values[0]), "last": float(table.values[-1]),
            "min": float(min(table.values)), "max": float(max(table.values)),
            "samples_absolute": [[x, float(lighting.sample(table, x, True))] for x in LUT_SAMPLE_POINTS if x >= 0],
            "samples_signed": [[x, float(lighting.sample(table, x, False))] for x in LUT_SAMPLE_POINTS]}
    if values:
        data["values"] = [float(value) for value in table.values]
        data["deltas"] = [float(value) for value in table.deltas]
    return data


def engine_lut(engine_id, name, values=True):
    table = eleven.resources().load_lut(engine_id, name) or eleven.resources().load_lut(engine_id, _shipped(name))
    if table is None:
        raise InfoError("RESOURCE_NOT_FOUND", f"The engine {engine_id} has no LUT {name}.", engine=engine_id,
                        kind="lut", name=name, available=eleven.resources().engine_lut_names(engine_id))
    return lut(table, name, f"engine {engine_id}", values)


def archive_lut(data, name, file, values=True):
    return lut(eleven.module("formats.material.lut").read_lut(data), name, f"archive file {file}", values)


# GLSL sources and vertex programs

def gls(engine_id, name):
    source = eleven.resources().load_gls(engine_id, name)
    if source is None:
        raise InfoError("RESOURCE_NOT_FOUND", f"The engine {engine_id} has no GLSL source {name}.", engine=engine_id,
                        kind="gls", name=name, available=gls_names(engine_id))
    return {"engine": engine_id, "name": name, "source": source}


def engine_vertex_program(engine_id, name):
    """A vertex program of the engine: its entry of vertex_programs.json and the shipped GLSL it was written from.
    The engine's programs are drawn with StudioRender's own vertex stage (shaders.vertex_source)."""
    resources = eleven.resources()
    entry = resources.find_vertex_program(engine_id, name) or resources.find_vertex_program(engine_id, _shipped(name))
    if entry is None:
        raise InfoError("RESOURCE_NOT_FOUND", f"The engine {engine_id} has no vertex program {name}.",
                        engine=engine_id, kind="vertex_program", name=name,
                        available=list(resources.load_vertex_programs(engine_id)))
    vertex = _gls_name("VTX", entry.get("gls_vertex"))
    geometry = _gls_name("GEO", entry.get("gls_geometry"))
    return {"engine": engine_id, "name": name, "source": f"engine {engine_id}", "entry": entry,
            "gls_vertex": vertex, "gls_vertex_source": resources.load_gls(engine_id, vertex) if vertex else None,
            "gls_geometry": geometry,
            "drawn_with": "StudioRender's vertex stage (shaders.vertex_source): the engine ships no vertex binary"}


def shader_binary(data, file, program_index=0):
    """A vertex shader binary of an archive (SHDnnn.shdc): its programs (a summary of the disassembly: entry points,
    outputs, uniforms, constants) and the GLSL vertex stage StudioRender writes for one of them."""
    vertex_binary = eleven.vertex_binary()
    shader = vertex_binary.get_shader(data)
    programs = []
    for index, program in enumerate(shader["programs"]):
        programs.append({
            "index": index, "type": "vertex" if program["type"] == 0 else "geometry",
            "main": program["main"], "endmain": program["endmain"],
            "instructions": max(0, program["endmain"] - program["main"]),
            "input_mask": program["input_mask"], "output_mask": program["output_mask"],
            "outputs": program["outputs"], "uniforms": program["uniforms"],
            "constants": len(program["constants"]), "labels": [label["name"] for label in program["labels"]],
        })
    if not 0 <= program_index < len(programs):
        raise InfoError("INVALID_ARGUMENT", f"{file} has {len(programs)} programs, no program {program_index}.",
                        file=file, programs=len(programs))
    result = {"file": file, "version": shader.get("version"), "code_words": len(shader["code"]),
              "programs": programs, "program_index": program_index, "glsl": None, "glsl_error": None}
    try:
        result["glsl"] = vertex_binary.make_vertex_glsl(data, program_index)
    except Exception as error:
        result["glsl_error"] = str(error)
    return result


# One mesh

def texture_info(texture, mode, sampler):
    if texture is None:
        return {"texture": None, "mode": mode}
    width, height = texture.size
    return {"texture": texture.name, "mode": mode, "width": width, "height": height,
            "sampler": dict(sampler)}


def lighting_material(material):
    """The lighting material (mtr.Material) a mesh is lit with: colors, config, tables."""
    tables = {}
    for name in eleven.lighting().LUT_TABLES:
        table = material.tables[name]
        tables[name] = {"embedded": table.lut is not None, "input": table.input_select, "absolute": table.abs_input,
                        "scale": table.scale_value}
    return {"config": material.config, "emission": list(material.emission), "ambient": list(material.ambient),
            "diffuse": list(material.diffuse), "specular0": list(material.specular0),
            "specular1": list(material.specular1), "lut_enabled_d0": material.lut_enabled_d0,
            "lut_enabled_d1": material.lut_enabled_d1, "lut_enabled_refl": material.lut_enabled_refl,
            "fresnel_selector": material.fresnel_selector, "clamp_highlights": material.clamp_highlights,
            "tables": tables}


def options_json(options):
    return {"texture_units": list(options.texture_units), "fragment_lighting": options.fragment_lighting,
            "light_count": options.light_count, "alpha_test": options.alpha_test,
            "alpha_func": gl_name(options.alpha_func), "gamma_correct": options.gamma_correct,
            "display_output": options.display_output, "outline": options.outline}


def mesh_sources(binding, lighting=True, light_count=1):
    """(vertex source, fragment source, options, vertex kind) the renderer compiles for a mesh; None sources
    when the mesh has no program (it is not drawn)."""
    shaders = eleven.shaders()
    options = renderer.mesh_options(binding, light_count, lighting)
    if binding.program is None:
        return None, None, options, None
    fragment = shaders.fragment_source(binding.program, options)
    if binding.vertex is not None:
        return binding.vertex, fragment, options, "archive"
    return shaders.vertex_source(options), fragment, options, "studio_render"


def material_binding(engine_id, model, mesh, lighting=True, scene_ambient=None):
    """Everything renderer.MaterialBinding decides for a mesh of a model part, with the shader sources."""
    binding = renderer.MaterialBinding(engine_id, model, mesh)
    lighting_module = eleven.lighting()
    if scene_ambient is None:
        scene_ambient = eleven.engines().get_scene_ambient(engine_id)
    library = renderer._library_program(model, mesh.render_program_hash)
    if binding.program_key and binding.program_key[0] == "library":
        program_source = "archive"
    else:
        program_source = "engine"
    render_program = {"hash": hex_hash(mesh.render_program_hash), "source": program_source}
    if library is not None:
        render_program.update(name=library["name"], combiner=library["combiner"],
                              vertex_program=library["vertex_program"],
                              combiner_in_archive=renderer._library_combiner(model, library["combiner"]) is not None)
        if program_source == "engine":
            render_program["note"] = "The archive's render program names a combiner neither the archive nor the " \
                                     "engine has: drawn with a render default of the engine."
    if binding.render_default is not None:
        render_program["render_default"] = render_default_summary(binding.render_default)
        render_program["render_default_matched"] = \
            binding.render_default.render_program_hash == mesh.render_program_hash
        if not render_program["render_default_matched"]:
            render_program["note"] = "The engine has no render default of this hash: drawn with its default one."

    material = binding.material
    material_data = None
    if material is not None:
        material_data = {"name": material.name, "atr": None, "lit_by": "archive" if material.lighting is not None
                         else "engine default material"}
        if material.atr:
            material_data["atr"] = {key: gl_name(value) for key, value in material.atr.items() if key != "version"}

    vertex, fragment, options, vertex_kind = mesh_sources(binding, lighting)
    lights = [lighting_module.default_light()] if options.fragment_lighting else []
    environment = lighting_module.environment_of(binding.lighting, (scene_ambient,) * 3)
    textures = []
    for unit, texture in enumerate(binding.textures):
        mode = material.textures[unit][1] if material is not None and unit < len(material.textures) else None
        info = texture_info(texture, mode, binding.samplers[unit])
        info["unit"] = unit
        info["sampled"] = unit in binding.texture_units
        if texture is not None and unit in binding.texture_units:
            info["mipmaps"] = binding.uses_mip(unit)
        textures.append(info)

    outline_options, base = renderer.Renderer._outline_options(binding)
    mismatch = scene_module.program_mismatch(model, mesh, engine_id)
    data = {
        "mesh": mesh.name, "index": mesh.index, "material": mesh.material_name, "drawing_engine": engine_id,
        "drawn": binding.program is not None and mismatch is None, "not_drawn": mismatch,
        "render_program": render_program,
        "program": program_summary(binding.program),
        "combiner_glsl": eleven.combiner().generate_glsl(binding.program) if binding.program is not None else None,
        "textures": textures, "texture_units": list(binding.texture_units),
        "palette": {channel: list(color) for channel, color in binding.palette.items()} if binding.palette else None,
        "state": resolved_state(binding.state), "material_detail": material_data,
        "lighting": {"fragment_lighting": options.fragment_lighting, "program_uses_lighting": binding.fragment_lighting,
                     "switched_on": bool(lighting), "scene_ambient": scene_ambient, "lights": lights,
                     "material": lighting_material(binding.lighting),
                     "environment": {key: (dict(value) if isinstance(value, dict) else
                                           list(value) if isinstance(value, tuple) else value)
                                     for key, value in environment.items()},
                     "luts_embedded": sorted(lighting_module.material_tables(binding.lighting))},
        "options": options_json(options), "vertex_kind": vertex_kind,
        "vertex_source": vertex, "fragment_source": fragment,
        "outline_options": options_json(outline_options), "outline_merges_base": base is not None,
        "bucket": mesh.bucket, "skinned": mesh.weights is not None and mesh.single_bind is None,
    }
    return data, binding, options
