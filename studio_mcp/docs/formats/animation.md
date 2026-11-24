# Animations (.mtn2, .imm2, .mtm2) and splits (.mtninf, .imminf, .mtminf)

Keyframed animations of bones (`.mtn2`, XMTN), of texture coordinates (`.imm2`, XIMA) and of materials (`.mtm2`, XMTM), and the splits that cut an animation into named frame ranges.

## In game

An animation drives targets **by hash**: the nodes of a `.mtn2` are bone hashes, those of a `.imm2` texture projection hashes (`formats/txp`), those of a `.mtm2` material hashes. So an animation archive (`whs0096_aa1.xc`: one `.mtn2` and its splits) can drive any model whose nodes have those names. In studio_render, a project binds animation archives to models. Animations play at 30 frames per second; frame numbers are integers from 0 to `frame_count`.

A **split** (`.mtninf` for a `.mtn2`, `.imminf` for a `.imm2`, `.mtminf` for a `.mtm2`) names a range of frames of an animation (`01` = frames 0 to 62...) with a speed. In the technique archives the splits of every part follow the camera cuts. studio_render shows them on the timeline, and `player_seek(split=...)` goes to one.

The eyes (`DefaultLib.cp_20`) and mouth (`DefaultLib.cp_21`) of an IE5 / IE6 head draw the expression mask with texture unit 0 and its colours with unit 1, so their `.txp` has a `_texproj1` beside the `_texproj0`. Chrono Stone and Galaxy character animations move both with the same keys; GO ones (IE4) only move the `_texproj0`. As a compensation of the preview, when no animation driving a mesh moves its unit 1 projection while unit 0 is moved, studio_render gives unit 1 the move, scale and rotation of unit 0 at the same frame, whatever the engine; the game itself plays the `_texproj1` tracks of its own animations.

## Tracks

An animation has tracks; a track has nodes (one per target); a node has keys (`Frame`: `Key` = frame number, `Value`).

| Track | File | Value | Meaning |
|---|---|---|---|
| `BoneLocation` | `.mtn2` | `X, Y, Z` | Location of the node, relative to its parent (like the rest location of `formats/mbn`) |
| `BoneRotation` | `.mtn2` | `X, Y, Z, W` | Rotation of the node, a quaternion |
| `BoneScale` | `.mtn2` | `X, Y, Z` | Scale of the node |
| `BoneBool` | `.mtn2` | `X` (0 / 1) | Visibility of the node: 0 hides the meshes that follow it |
| `UVMove` | `.imm2` | `X, Y` | Texture offset |
| `UVScale` | `.imm2` | `X, Y` | Texture scale |
| `UVRotate` | `.imm2` | `X` | Texture rotation, radians |
| `MaterialTransparency` | `.mtm2` | `transparency` | The material's alpha: 1 opaque, 0 invisible (studio_render skips meshes under 0.001) |
| `MaterialAttribute` | `.mtm2` | `hue, saturation, value` | Three floats studio_eleven names hue, saturation and value; studio_render applies them as the RGB tint of the material (their exact use in game is **uncertain**) |

Each node also has an interpolation: 0 holds each key until the next one (constant), 1 interpolates linearly (rotations: quaternion interpolation).

## Versions

* **V1** (`IE4`): the nodes are in four groups (location-like, rotation-like, scale-like, and a group that holds its keys: `UVMove`, `BoneBool`). The group decides the interpolation. A node also stores a frame → key table that the game reads instead of the key list, so its keys must be in increasing order; the writer refuses a node whose table would not match its keys. After the last key, the game interpolates back toward the first key: put a key on the last frame to stop there.
* **V2** (other engines): each node stores its own interpolation; up to 8191 keys per node.
* **V3** (`.mtn3`, `.imm3`, `.mtm3`): read by the same reader, **read only** (studio_eleven has no writer for V3).

An animation keeps its version when saved.

## In the editing library

`archive.animation(key)` (by file `"000.mtn2"`, animation name or index) gives an `Animation`; change it, then `archive.save_animation(animation)`. `archive.animations()` gives them all.

* `animation.manager`: studio_eleven's `AnimationManager`: `Tracks` (list of `Track`: `Name`, `Nodes`), `FrameCount`, `AnimationName` (at most 40 characters), `Version` (`"V1"` / `"V2"`), `Format` (`XMTN`, `XIMA`, `XMTM`).
* A `Node`: `Name` (the target's hash: `archive.name_of(node.Name)` gives the name), `Interpolation`, `Frames` (list of `Frame(Key, Value)`, sorted by `Key`). The value classes have the fields of the table above (`frame.Value.X`...).
* Helpers: `animation.frame_count` (settable), `animation.nodes()` → `[(track name, node)]`, `animation.shift(offset)` (moves every key, drops keys before 0), `summary()`, `to_json(names)`, `read_only`.

`archive.split(key)` / `archive.splits()` give `Split` objects (`name` at most 36 characters, `animation` (its name), `start`, `end` (frames), `speed`); change one, then `archive.save_split(split)`.

## Constraints

* Keys past `frame_count`, and splits that end past their animation, are written with a warning (validate).
* Keep the keys of a node sorted by frame and without duplicates. `node.add_frame(frame, value)` inserts a key in order (and does nothing when the frame already has one).
* A node targets a hash: to animate another bone, set `node.Name = edit.name_hash("bone_name")`. The bone must exist in the models it drives.
* A new animation or split file, or a renamed one, is a structural change (RES.bin's `ANIMATION_*` / `*INF` tables), not supported yet.
* **Speed** (split, camera): the shipped technique archives use 0.5 everywhere; it seems to be the playback rate of the range, but its exact use in game is **uncertain**. studio_render keeps it and plays frames at 30 per second.
* Some files cannot be read: an empty `.mtn2` (96 bytes, no track) in one of the test archives makes the reader fail. It stays bytes only, and validate reports it as a warning while it is unchanged.
* `.mtninf2` files (several splits in one file) are not decoded by the editing library: bytes only.

## Examples

Play an animation twice as slow: every key at twice its frame, and the splits with it:

```python
animation = archive.animation(0)
for _, node in animation.nodes():
    for frame in node.Frames:
        frame.Key = frame.Key * 2
animation.frame_count = animation.frame_count * 2
archive.save_animation(animation)
for split in archive.splits():
    split.start, split.end = split.start * 2, split.end * 2
    archive.save_split(split)
print(animation.summary())
```

Raise every location key of one bone by 1 unit on Y:

```python
animation = archive.animation(0)
for track, node in animation.nodes():
    if track == "BoneLocation":
        print("moving", archive.name_of(node.Name) or edit.hash_name(node.Name))
        for frame in node.Frames:
            frame.Value.Y += 1.0
        break
archive.save_animation(animation)
```
