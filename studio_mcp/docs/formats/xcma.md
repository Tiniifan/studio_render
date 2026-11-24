# XCMA / XCMT: camera cuts (.cmr2, .cmr) and their order (CMR.bin)

One `.cmr2` (or `.cmr`) file is one camera cut: keyframes of the camera's location, aim point, field of view and roll. `CMR.bin` lists the cuts in the order they play.

## In game

A camera archive (`whs0096_cam.xv`) holds the cuts of a scene, a technique for example. The cuts play one after the other in the order of `CMR.bin`. studio_render plays each for `frame_count + 1` frames at 30 frames per second, so cut n starts at the sum of the lengths before it. In the technique archives the animation splits (`formats/animation`) follow the same cuts. In studio_render, `camera_get` shows the game camera at the frame shown and the cut it belongs to.

A cut holds no clip planes. Inazuma Eleven GO draws its cameras up to 6000 units (its stadium reaches 5934): what lies farther is not drawn and the screen keeps the clear color. studio_render takes 6000 for the game cameras of IE4 projects and 10000 for the other engines, whose value is not known (`camera_get` gives `near` and `far` of the game camera); the free camera keeps its own planes.

## Structure

* `.cmr2`: magic `XCMA`; the hash of the cut's name, the frame count, the speed, then one block per track (location, aim, focal length, roll) with its keys and, for each frame, the index of the key at or before it. The track blocks are compressed (both versions).
* `CMR.bin`: magic `XCMT`, compressed: the number of cuts, then the hash of each cut in play order.

## Versions

* **V1** (`IE4`): track blocks right after a short header; a track may be missing.
* **V2** (other engines): a track table, then the blocks; a V2 cut has all four tracks.

A cut keeps its version when saved.

## In the editing library

`archive.camera(key)` (by file `"000.cmr2"`, name or index in file order) gives a `Camera`; change it, then `archive.save_camera(camera)`. `archive.cameras()` gives them in play order (then the cuts `CMR.bin` does not list).

| Field | Meaning |
|---|---|
| `values` | `{track: {frame: value}}`, tracks `location` ([x, y, z], scene units), `aim` ([x, y, z], the point the camera looks at), `focal_length` (float: studio_render reads it as the vertical field of view in **radians**), `roll` (float, radians) |
| `speed` | Float, 0.5 in the shipped technique cameras; its exact use in game is **uncertain** |
| `version` | `"V1"` or `"V2"` |
| `name` | The cut's name, usually only its hash (`"0x1234ABCD"`): the archives do not keep camera names |
| `frame_count` | The last key of all tracks, computed by the writer at save |

studio_render interpolates linearly between keys; before the first key and after the last one, the nearest key holds.

**Order**: `archive.camera_order()` gives the cut files in `CMR.bin` order; `archive.set_camera_order(keys)` writes `CMR.bin` with the cuts given (files, names or indices) in that order. A cut left out of the list does not play.

## Constraints

* Only the tracks `location`, `aim`, `focal_length` and `roll` can be written; a V2 cut needs all four.
* The length of a cut is its last key: adding a key after it makes the cut longer and shifts every cut after it. Keep the animation splits in step (same frame ranges) when you change cut lengths.
* A cut's name is its hash: keep it (the order in `CMR.bin` refers to it).
* A new cut file is a structural change for most archives, not supported yet. Reordering, removing a cut from the order, or playing the same cut twice only needs `CMR.bin`.

## Examples

Pull every cut back by 20 % from its aim point, and widen the field of view a little:

```python
for camera in archive.cameras():
    location, aim = camera.values.get("location", {}), camera.values.get("aim", {})
    for frame, point in location.items():
        target = aim.get(frame)
        if target is not None:
            location[frame] = [t + (p - t) * 1.2 for p, t in zip(point, target)]
    fov = camera.values.get("focal_length", {})
    for frame in fov:
        fov[frame] = fov[frame] * 1.1
    archive.save_camera(camera)
print([camera.summary()["frame_count"] for camera in archive.cameras()])
```

Play the cuts in reverse order:

```python
order = archive.camera_order()
archive.set_camera_order(list(reversed(order)))
print(archive.camera_order())
```
