# SHDC: vertex shader binaries (SHDnnn.shdc)

One `SHDnnn.shdc` file is one vertex shader binary of the archive's render library: compiled programs for the 3DS GPU's vertex processor (a DVLB: shared code plus one program entry per shader).

## In game

A render program pairs a combiner with a **vertex program**: the vertex shader that transforms the positions (skinning included), outputs the normal as a quaternion, the vertex color and the texture coordinates. The engine's render defaults use the engine's own shaders. An archive that brings its own render programs stores its shader binaries as `SHD000.shdc`, `SHD001.shdc`..., numbered in the order of `library["shader_binaries"]` of RES.bin. The `vertex_programs` entries of the library point into them.

## Structure

The file is compressed (see `formats/compression`). Once decompressed: a `DVLB` header with the program count; a `DVLP` block with the shared code (32-bit instruction words) and the operand descriptors (swizzles, masks); one `DVLE` block per program with its entry point (`main`, `endmain`), its constants, labels, outputs and uniform names. V1 and V2 games write different DVLB versions.

## In the editing library

`archive.shader(key)` (by file `"SHD000.shdc"` or index) gives a `ShaderBinary` whose `shader` is a dict:

| Key | Meaning |
|---|---|
| `version` | DVLB version |
| `code` | The instruction words of the shared code |
| `operand_descriptors` | The operand descriptors the instructions refer to |
| `file_names` | Names of the source files kept in the binary |
| `programs` | One dict per program: `type`, `main`, `endmain` (instruction indices), `input_mask`, `output_mask`, `constants` (`{type, register, values}`), `labels`, `outputs` (`{type, register, mask}`, types `POSITION`, `NORMAL_QUATERNION`, `COLOR`, `TEXCOORD0`, `TEXCOORD0_W`, `TEXCOORD1`, `TEXCOORD2`, `VIEW`), `uniforms` (`{name, start, end}`) |

Change it, then `archive.save_shader(binary)`: written by studio_eleven's DVLB writer and compressed like the addon's custom shaders. `summary()` / `to_json()` give the programs and their outputs. `docs_read("rendering")` explains how studio_render turns these programs into GLSL to preview them.

## Constraints

* This is machine code for the 3DS vertex processor: a wrong instruction or register breaks every mesh drawn with it. Change constants (a scale, an offset) rather than instructions, and check the result with `render_frame`.
* Every render program of the archive whose vertex program lives in the binary is affected.
* The inputs of a program (the vertex attributes) must match what the meshes store (see `formats/xmpr`).
* Linking a new shader binary to meshes is a structural change (render library entries in RES.bin), not supported yet.

## Examples

List the programs of each shader binary with their outputs and uniforms:

```python
for file in archive.names("*.shdc"):
    binary = archive.shader(file)
    print(file, binary.summary())
    for program in binary.shader["programs"]:
        print("  main", program["main"], [output["type"] for output in program["outputs"]],
              [uniform["name"] for uniform in program["uniforms"]])
```

Print the constants of the first program, the values a script would change:

```python
for file in archive.names("*.shdc"):
    program = archive.shader(file).shader["programs"][0]
    for constant in program["constants"]:
        print(file, "register", constant["register"], constant["values"])
```
