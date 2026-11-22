# MBN: the nodes of a skeleton (.mbn)

One `.mbn` file is one node (bone) of the archive's skeleton: its hash, its parent, its rest transform and its bind pose; read only in the editing library.

## In game

The nodes form the hierarchy that skinned meshes are weighted to and rigid meshes follow (`parent_node` of a `.prm`). Bone animations (`.mtn2`) drive the nodes by hash. Effect archives have nodes too (`output_eff`, `scale`...). A node can turn to face the camera (billboard).

## Structure

A flat block of little-endian values, not compressed:

* the hash of the node's name, the hash of its parent (0 for a root), a flag;
* the rest transform relative to the parent: location (3 floats), rotation (3x3 matrix), scale (3 floats);
* the bind pose: a 3x3 rotation and a translation, which together form the inverse bind matrix the game skins with; then the bone's axes, its length (tail - head) and its head in model space.

## In the editing library

`archive.bones()` gives every node, in file order, as a dict:

| Key | Meaning |
|---|---|
| `file`, `name`, `hash` | File, name (`"0x1234ABCD"` when the archive does not know it), hash |
| `parent` | Name of the parent node, None for a root |
| `flag` | Bits 0-1 hold the billboard mode. studio_eleven's export writes 4 for a plain node and 5 for a node named `billboard` or `cam_rot`; a node read from the game keeps its flag |
| `location` | Rest location relative to the parent |
| `rotation` | Rest rotation relative to the parent, a quaternion (w, x, y, z) |
| `scale` | Rest scale |
| `head`, `tail` | The bone in model space at bind time (its start and its end) |

`archive_read_file(asset, "000.mbn")` shows one node without a script.

**Read only**: studio_eleven writes `.mbn` files from Blender's bones (pose and bind matrices), which the editing library does not have. A node can still be replaced as bytes (`archive.set_raw`), at your own risk.

## Constraints

* A node is found by hash everywhere (mesh node tables, `parent_node`, animation nodes, the parent of other nodes): renaming or adding a node is a structural change, not supported yet.
* A skinned mesh's vertices are in the bind pose of these nodes. Changing the bind pose of a node (its bytes) moves every vertex weighted to it.
* The node order of the files does not matter to the hierarchy (each node names its parent).

## Examples

Print the skeleton as a tree:

```python
bones = archive.bones()
children = {}
for bone in bones:
    children.setdefault(bone["parent"], []).append(bone)

def show(parent, depth):
    for bone in children.get(parent, []):
        print("  " * depth + bone["name"], "flag", bone["flag"], "scale", bone["scale"])
        show(bone["name"], depth + 1)

show(None, 0)
```

Which nodes each mesh uses, and where the bones are:

```python
heads = {bone["name"]: bone["head"] for bone in archive.bones()}
for mesh in archive.meshes():
    used = [mesh.bone_names[index] for index in mesh.used_bones()]
    print(mesh.name, "skinned to" if mesh.skinned else "follows", used or mesh.parent_node_name)
    for name in used:
        print("  ", name, heads.get(name))
```
