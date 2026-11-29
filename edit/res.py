"""RES.bin as an editable model: its tables of names in file order, written back by studio_eleven's writers.

studio_eleven reads RES.bin into {hash: name} dicts (open_res), which drop what an archive needs to be written again:
the order of duplicate names, the bytes of an entry the reader does not decode, the string table. Here each table is
a list of entries kept as their bytes (the hash, the offset of the name in the string table, then what the table holds:
the sampler of a texture, the texture units of a material). An entry that is not changed is written back byte for byte,
the string table too (a new name is added at its end). Writing calls the addon's writers, write_xres (V1) and write_res
(V2), with the tables the way its XPCK export gives them (make_library); new entries are made by make_library itself.
"""
import contextlib
import io
import struct

from core import eleven
from edit.common import EditError, compression, hash_name, name_hash

# V1 (XRES): the header slot (offset, count) of each table the readers and the writer know
V1_SLOTS = {"MATERIAL_1": 6, "MATERIAL_2": 7, "TEXTURE_DATA": 8, "MATERIAL_DATA": 11, "MESH_NAME": 13, "BONE": 14,
            "ANIMATION_MTN2": 15, "ANIMATION_IMM2": 16, "ANIMATION_MTM2": 17, "SHADING": 18, "PROPERTIES": 20,
            "MTNINF": 21, "IMMINF": 22, "MTMINF": 23, "TEXPROJ": 24}
# Slots no reader decodes and write_xres does not write
V1_UNKNOWN_SLOTS = (9, 19)
NULL_TYPE = 9999

# The length of a new table's entries in a V2 file (write_res writes the length of the first entry)
V2_LENGTHS = {"TEXTURE_DATA": 20, "MATERIAL_DATA": 224}

UNIT_OFFSET = 16
UNIT_SIZE = 52
UNIT_COUNT = 4


def _res():
    return eleven.res()


def _decompress(data):
    try:
        return eleven.module("compression.compressor").decompress(data) or b""
    except Exception:
        return b""


class ResEntry:
    """An entry of a RES table: name, hash and data (its bytes: the hash, the offset of the name in the string table,
    then what the table holds). name is "0x1234ABCD" when the string table does not hold it."""

    __slots__ = ("name", "data", "_read_name")

    def __init__(self, name, data, read_name=None):
        self.name = name
        self.data = bytes(data)
        self._read_name = read_name

    @property
    def hash(self):
        return name_hash(self.name)

    @property
    def renamed(self):
        return self.name != self._read_name

    def __repr__(self):
        return f"<ResEntry {self.name!r} {hash_name(self.hash)}>"


class ResTable:
    """A table of RES.bin: kind ("MESH_NAME", "TEXTURE_DATA"... or "TYPE_<n>" for a type studio_eleven does not
    know), the length of its entries and its entries in file order."""

    def __init__(self, kind, length, entries=(), node=None):
        self.kind = kind
        self.length = length
        self.entries = list(entries)
        self.node = node        # V2: in the node list (else the material list)

    def __repr__(self):
        return f"<ResTable {self.kind} {len(self.entries)}>"


class Res:
    """RES.bin, editable: the tables of names and hashes of the archive and its render library.

    version: 1 (IE4, XRES) or 2 (RES); table(kind): a ResTable, its entries (ResEntry: name, hash, data) in file
    order; tables: {kind: {hash: name or entry}} as studio_eleven's reader gives them ("BONE", "MESH_NAME",
    "MATERIAL_1", "MATERIAL_2", "MATERIAL_DATA" ({name, textures, texture_modes}), "TEXTURE_DATA" ({name, sampler}),
    "ANIMATION_MTN2", "TEXPROJ", "PROPERTIES"...); library: the render library ({"render_programs",
    "vertex_programs", "combiners", "luts", "shader_binaries"}: lists of {name, ...}), read only.

    Changes: add_entry, rename_entry, remove_entry, set_sampler, set_texture_unit. They change the tables only: the
    files they number are ArchiveEdit's business (archive.add_texture, rename_mesh... keep both together, see
    edit/guide.md). changed tells whether the model differs from the bytes it was read from; encode() writes it.
    """

    def __init__(self, data):
        self.data = data
        self.version = 2
        self.magic = b"CHRC00\x00\x00"
        self.strings = b""
        self.order = []             # table kinds in file order
        self._tables = {}           # kind -> ResTable
        self.library_entries = {}   # render library kind -> [bytes]
        self.unsupported = []       # what keeps the tables from being written again
        self.changed = False
        self._compat = None
        self._names = {}
        if data is not None:
            raw = _decompress(data)
            try:
                if raw[:4] == b"XRES":
                    self._read_v1(raw)
                else:
                    self._read_v2(raw)
            except EditError:
                raise
            except Exception as error:
                raise EditError(f"RES.bin could not be read: {error}")
        try:
            self.library = _res().open_render_library(data) if data is not None else _res().new_render_library()
        except Exception:
            self.library = _res().new_render_library()

    # Reading

    def _name_of(self, value):
        return self._names.get(value) or hash_name(value)

    def _read_entries(self, raw, offset, count, length):
        entries = []
        for index in range(count):
            data = raw[offset + index * length:offset + (index + 1) * length]
            if len(data) < 8:
                raise EditError("RES.bin: a table ends past the end of the file")
            name = self._name_of(struct.unpack_from("<I", data)[0])
            entries.append(ResEntry(name, data, name))
        return entries

    def _read_v1(self, raw):
        res = _res()
        self.version = 1
        self.magic = b"XRES"
        string_offset = struct.unpack_from("<H", raw, 4)[0]
        self.strings = raw[string_offset:]
        self._names = res.read_string_table(self.strings)
        for slot in V1_UNKNOWN_SLOTS:
            offset, count = struct.unpack_from("<HH", raw, slot * 4)
            if count:
                self.unsupported.append(f"the V1 header slot {slot} holds {count} entries no reader decodes")
        for kind, slot in res.RENDER_LIBRARY_SLOTS.items():
            offset, count = struct.unpack_from("<HH", raw, slot * 4)
            length = res.RENDER_LIBRARY_LENGTHS[kind]
            if count:
                self.library_entries[kind] = [raw[offset + i * length:offset + (i + 1) * length] for i in range(count)]
        for kind, slot in V1_SLOTS.items():
            offset, count = struct.unpack_from("<HH", raw, slot * 4)
            if count:
                length = res.type_length[res.RESType[kind]]
                self._tables[kind] = ResTable(kind, length, self._read_entries(raw, offset, count, length))
                self.order.append(kind)

    def _read_v2(self, raw):
        res = _res()
        self.version = 2
        self.magic = raw[:8]
        string_offset, _, material_offset, material_count, node_offset, node_count = \
            struct.unpack_from("<HhHHHH", raw, 8)
        self.strings = raw[string_offset << 2:]
        self._names = res.read_string_table(self.strings)
        library_types = {value: kind for kind, value in res.RENDER_LIBRARY_TYPES.items()}
        writable = {"material": {kind.value for kind in res.materials_ordered},
                    "node": {kind.value for kind in res.nodes_ordered}}
        for part, base, count in (("material", material_offset << 2, material_count),
                                  ("node", node_offset << 2, node_count)):
            for index in range(count):
                offset, entry_count, value, length = struct.unpack_from("<HHHH", raw, base + index * 8)
                if value == NULL_TYPE:
                    continue
                if part == "material" and value in library_types:
                    kind = library_types[value]
                    self.library_entries[kind] = [raw[(offset << 2) + i * length:(offset << 2) + (i + 1) * length]
                                                  for i in range(entry_count)]
                    continue
                try:
                    kind = res.RESType(value).name
                except ValueError:
                    kind = f"TYPE_{value}"
                if value not in writable[part]:
                    if entry_count:
                        self.unsupported.append(f"the table {kind} (type {value}, {entry_count} entries) that "
                                                "studio_eleven's writer does not write")
                    continue
                if kind in self._tables:
                    self.unsupported.append(f"two tables {kind}")
                    continue
                self._tables[kind] = ResTable(kind, length, self._read_entries(raw, offset << 2, entry_count, length)
                                              if length else [], node=part == "node")
                self.order.append(kind)

    # Reading API (compatible with studio_eleven's reader)

    @property
    def tables(self):
        """{kind: {hash: name or entry}} as res.open_res gives them (a duplicate hash keeps one entry)."""
        if self._compat is None:
            res = _res()
            compat = {}
            for kind in self.order:
                table = self._tables[kind]
                found = compat.setdefault(kind, {})
                for entry in table.entries:
                    value = entry.hash
                    name = entry.name
                    if kind == "TEXTURE_DATA":
                        found[value] = {"name": name, "sampler": res.decode_sampler(entry.data[8], entry.data[9])}
                    elif kind == "MATERIAL_DATA":
                        units = [unit for unit in self._units(entry) if unit[0]]
                        found[value] = {"name": name, "textures": [unit[0] for unit in units],
                                        "texture_modes": [unit[1] for unit in units]}
                    elif table.length == 8:
                        found[value] = name
            self._compat = compat
        return self._compat

    def kinds(self):
        """The kinds of the tables of the file, in file order."""
        return list(self.order)

    def table(self, kind):
        """The ResTable of a kind, or None."""
        return self._tables.get(kind)

    def entries(self, kind):
        """The entries of a table in file order (a copy of the list; [] for a table the file does not have)."""
        table = self._tables.get(kind)
        return list(table.entries) if table else []

    def names(self, kind):
        """The names of a table in its order ("MATERIAL_2" -> ["mat_a", ...]), duplicates included."""
        return [entry.name for entry in self.entries(kind)]

    def index(self, kind, key):
        """The index of the entry of a table designated by key: an int below the table's length is an index, another
        int a hash, a str a name (the first entry with it); None when there is none."""
        entries = self.entries(kind)
        if isinstance(key, int) and not isinstance(key, bool):
            if 0 <= key < len(entries):
                return key
            return next((index for index, entry in enumerate(entries) if entry.hash == key), None)
        return next((index for index, entry in enumerate(entries) if entry.name == key), None)

    def entry(self, kind, key):
        """The entry of a table with that name, hash or index (EditError when there is none)."""
        index = self.index(kind, key)
        if index is None:
            raise EditError(f"RES.bin has no {kind} entry {key!r} ({kind}: {', '.join(self.names(kind)) or 'empty'})")
        return self._tables[kind].entries[index]

    def all_names(self):
        """{hash: name} of every name of every table and of the render library (the names it kept)."""
        found = {}
        for kind in self.order:
            for entry in self._tables[kind].entries:
                if not entry.name.startswith("0x"):
                    found[entry.hash] = entry.name
        for entries in self.library.values():
            for entry in entries:
                if entry.get("name") and not entry["name"].startswith("0x"):
                    found[_res().get_name_hash(entry["name"])] = entry["name"]
        return found

    def summary(self):
        return {"version": self.version, "tables": {kind: len(self._tables[kind].entries) for kind in self.order},
                "render_library": {kind: [entry.get("name") for entry in entries]
                                   for kind, entries in self.library.items() if entries},
                "writable": not self.unsupported}

    def to_json(self):
        """The tables in file order: {version, tables: {kind: [name, or {name, sampler} / {name, units}]},
        render_library: {kind: [names]}}."""
        tables = {}
        for kind in self.order:
            rows = []
            for index, entry in enumerate(self._tables[kind].entries):
                if kind == "TEXTURE_DATA":
                    rows.append({"name": entry.name, "sampler": self.sampler(index)})
                elif kind == "MATERIAL_DATA":
                    rows.append({"name": entry.name, "units": [(hash_name(value), mode) if value else None
                                                               for value, mode in self._units(entry)]})
                else:
                    rows.append(entry.name)
            tables[kind] = rows
        return {"version": self.version, "tables": tables,
                "render_library": {kind: [entry.get("name") for entry in entries]
                                   for kind, entries in self.library.items() if entries}}

    # Texture units and samplers

    def _units(self, entry):
        """[(texture hash, mode)] of the 4 units of a MATERIAL_DATA entry (hash 0: an empty unit)."""
        units = []
        for slot in range(UNIT_COUNT):
            offset = UNIT_OFFSET + slot * UNIT_SIZE
            if offset + 5 > len(entry.data):
                break
            units.append((struct.unpack_from("<I", entry.data, offset)[0], entry.data[offset + 4]))
        return units

    def texture_units(self, material):
        """The 4 texture units of a material (MATERIAL_DATA): [{slot, texture (name or None), mode}]."""
        entry = self.entry("MATERIAL_DATA", material)
        textures = {item.hash: item.name for item in self.entries("TEXTURE_DATA")}
        modes = _res().TEXTURE_MODE_VALUE_TO_NAME
        return [{"slot": slot, "texture": (textures.get(value) or hash_name(value)) if value else None,
                 "mode": modes.get(mode, mode) if value else None}
                for slot, (value, mode) in enumerate(self._units(entry))]

    def set_texture_unit(self, material, slot, texture=None, mode="TEXTURE_2D"):
        """Puts a texture (a TEXTURE_DATA name) in a unit (0..3) of a material's MATERIAL_DATA entry, with a mode
        (TEXTURE_2D, CUBE_MAP, SHADOW_2D, SHADOW_CUBE, PROJECTION); texture None empties the unit. The unit is
        made as the addon's make_library makes it."""
        self.check_writable()
        entry = self.entry("MATERIAL_DATA", material)
        slot = int(slot)
        if not 0 <= slot < UNIT_COUNT:
            raise EditError(f"a material has {UNIT_COUNT} texture units (0..{UNIT_COUNT - 1}), not {slot}")
        if texture is None:
            unit = _addon_unit(None, 0)
        else:
            self.entry("TEXTURE_DATA", texture)
            unit = _addon_unit(texture, _texture_mode(mode))
        offset = UNIT_OFFSET + slot * UNIT_SIZE
        entry.data = entry.data[:offset] + unit + entry.data[offset + UNIT_SIZE:]
        self._touch()

    def compact_units(self, material):
        """Moves the used texture units of a material to the first slots, in their order."""
        self.check_writable()
        entry = self.entry("MATERIAL_DATA", material)
        units = [entry.data[UNIT_OFFSET + slot * UNIT_SIZE:UNIT_OFFSET + (slot + 1) * UNIT_SIZE]
                 for slot in range(UNIT_COUNT)]
        used = [unit for unit in units if struct.unpack_from("<I", unit)[0]]
        units = used + [_addon_unit(None, 0)] * (UNIT_COUNT - len(used))
        data = entry.data[:UNIT_OFFSET] + b"".join(units) + entry.data[UNIT_OFFSET + UNIT_COUNT * UNIT_SIZE:]
        if data != entry.data:
            entry.data = data
            self._touch()

    def replace_texture(self, old, new):
        """Every texture unit holding the texture old (a name or hash) holds new instead (a name; None empties the
        unit and moves the next ones down). Returns the materials changed."""
        self.check_writable()
        old_hash = old if isinstance(old, int) else name_hash(old)
        changed = []
        for entry in self.entries("MATERIAL_DATA"):
            data = bytearray(entry.data)
            for slot, (value, _) in enumerate(self._units(entry)):
                if value == old_hash:
                    offset = UNIT_OFFSET + slot * UNIT_SIZE
                    if new is None:
                        data[offset:offset + UNIT_SIZE] = _addon_unit(None, 0)
                    else:
                        struct.pack_into("<I", data, offset, name_hash(new))
            if bytes(data) != entry.data:
                entry.data = bytes(data)
                if new is None:
                    self.compact_units(entry.name)
                changed.append(entry.name)
        if changed:
            self._touch()
        return changed

    def sampler(self, texture):
        """The sampler of a texture (TEXTURE_DATA): {wrap_s, wrap_t, mag_filter, min_filter, mip_filter}."""
        entry = self.entry("TEXTURE_DATA", texture)
        return _res().decode_sampler(entry.data[8], entry.data[9])

    def set_sampler(self, texture, **values):
        """Changes the sampler of a texture: wrap_s, wrap_t (EXTEND, CLIP, REPEAT, MIRROR or 0..3), mag_filter,
        min_filter (NEAREST, LINEAR or 0 / 1), mip_filter (DISABLED, ENABLED or 0 / 1)."""
        self.check_writable()
        entry = self.entry("TEXTURE_DATA", texture)
        sampler = self.sampler(texture)
        sampler.update(_sampler_values(values))
        filter_byte, wrap_byte = _res().encode_sampler(sampler)
        entry.data = entry.data[:8] + bytes((filter_byte, wrap_byte)) + entry.data[10:]
        self._touch()
        return sampler

    # Changes

    def _touch(self):
        self.changed = True
        self._compat = None

    def _table(self, kind, create=True):
        if kind in self._tables:
            return self._tables[kind]
        res = _res()
        if kind not in res.RESType.__members__ or kind in ("NULL", "MESH_GROUP"):
            raise EditError(f"unknown RES table {kind!r} (one of {', '.join(sorted(V1_SLOTS))})")
        if not create:
            return None
        if self.version == 1:
            if kind not in V1_SLOTS:
                raise EditError(f"a V1 RES.bin (XRES) has no table {kind}")
            length = res.type_length[res.RESType[kind]]
            node = None
        else:
            node = res.RESType[kind] in res.nodes_ordered
            if not node and res.RESType[kind] not in res.materials_ordered:
                raise EditError(f"studio_eleven's writer does not write a table {kind}")
            length = V2_LENGTHS.get(kind, 8)
        table = self._tables[kind] = ResTable(kind, length, node=node)
        # In the order the writers give the tables
        canonical = [kind.name for kind in res.materials_ordered + res.nodes_ordered]
        rank = canonical.index(kind) if kind in canonical else len(canonical)
        position = next((index for index, other in enumerate(self.order)
                         if other in canonical and canonical.index(other) > rank), len(self.order))
        self.order.insert(position, kind)
        return table

    def add_entry(self, kind, name, index=None, data=None, sampler=None):
        """Adds an entry named name to a table (created when the file does not have it), at index (the end by
        default). data: its bytes (the hash and name offset are set from name), else made like the addon's
        make_library (a TEXTURE_DATA entry with sampler, the default one when None; a MATERIAL_DATA entry with 4
        empty texture units). Returns the ResEntry."""
        self.check_writable()
        name = check_name(name)
        table = self._table(kind)
        if data is None:
            data = _addon_entry(kind, name, sampler)
        data = bytes(data)[:table.length].ljust(table.length, b"\x00")
        entry = ResEntry(name, data, None)
        if index is None:
            table.entries.append(entry)
        else:
            table.entries.insert(int(index), entry)
        if sampler is not None and kind == "TEXTURE_DATA":
            self._touch()
            self.set_sampler(name, **sampler)
        self._touch()
        return entry

    def rename_entry(self, kind, key, name, every=False):
        """Renames the entry of a table with that name or hash (every: all the entries with it). The other tables
        and the files are not changed. Returns the number of entries renamed."""
        self.check_writable()
        name = check_name(name)
        old = self.entry(kind, key)
        old_name, old_hash = old.name, old.hash
        count = 0
        for entry in self._tables[kind].entries:
            if entry is old or (every and entry.name == old_name):
                entry.name = name
                if kind == "MATERIAL_DATA":
                    # The two other hashes of the entry are the material's own (or 0)
                    data = bytearray(entry.data)
                    for offset in (8, 12):
                        if struct.unpack_from("<I", data, offset)[0] == old_hash:
                            struct.pack_into("<I", data, offset, name_hash(name))
                    entry.data = bytes(data)
                count += 1
        self._touch()
        return count

    def duplicate_entry(self, kind, key, name, index=None):
        """Adds a copy of an entry (its sampler, its texture units...) under another name, at index (the end by
        default). Returns the new ResEntry."""
        self.check_writable()
        source = self.entry(kind, key)
        data = bytearray(source.data)
        if kind == "MATERIAL_DATA":
            for offset in (8, 12):
                if struct.unpack_from("<I", data, offset)[0] == source.hash:
                    struct.pack_into("<I", data, offset, name_hash(check_name(name)))
        return self.add_entry(kind, name, index, bytes(data))

    def remove_entry(self, kind, key, every=False):
        """Removes the entry of a table with that name, hash or index; every: all the entries with its name.
        Returns the indices removed."""
        self.check_writable()
        index = self.index(kind, key)
        if index is None:
            raise EditError(f"RES.bin has no {kind} entry {key!r} ({kind}: {', '.join(self.names(kind)) or 'empty'})")
        table = self._tables[kind]
        first = table.entries[index]
        removed = [position for position, entry in enumerate(table.entries)
                   if entry is first or (every and entry.name == first.name)]
        for position in reversed(removed):
            del table.entries[position]
        self._touch()
        return removed

    # Writing

    def check_writable(self):
        if self.unsupported:
            raise EditError("RES.bin cannot be written again: it has " + "; ".join(self.unsupported))

    def encode(self, method="BEST"):
        """The bytes of RES.bin with its tables as they are now, written by write_xres (V1) or write_res (V2) and
        compressed with method (a compression name: BEST, NONE, LZ10...)."""
        self.check_writable()
        res = _res()
        strings = bytearray(self.strings)
        offsets = _string_offsets(self.strings)
        items = {}
        if self.version == 1:
            # The game gives an empty V1 table the offset where the data is: write_xres does it for an empty list
            for kind in res.type_order:
                items[kind] = []
        for kind in self.order:
            table = self._tables[kind]
            if not table.entries:
                continue
            rows = []
            for entry in table.entries:
                data = bytearray(entry.data)
                if entry.renamed:
                    struct.pack_into("<I", data, 0, entry.hash)
                    if entry.name.startswith("0x") and len(entry.name) == 10:
                        offset = 0
                    else:
                        if entry.name not in offsets:
                            # After the last name (the padding of the file goes), the offsets before stay
                            strings = _trimmed(strings)
                            offsets[entry.name] = len(strings)
                            strings += entry.name.encode("shift-jis") + bytes(1)
                        offset = offsets[entry.name]
                    struct.pack_into("<I", data, 4, offset)
                rows.append(bytes(data))
            items[res.RESType[kind]] = rows
        # The model now holds what is written: the names have their hash and offset, the string table its new names
        for kind in self.order:
            for entry, row in zip(self._tables[kind].entries, items.get(res.RESType[kind], [])):
                entry.data, entry._read_name = row, entry.name
        self.strings = bytes(strings)
        library = {kind: list(self.library_entries[kind]) for kind in res.RENDER_LIBRARY_TYPES
                   if self.library_entries.get(kind)}
        output = io.StringIO()
        with compression(method), contextlib.redirect_stdout(output):
            if self.version == 1:
                return res.write_xres(b"XRES", items, bytes(strings), library)
            return res.write_res(self.magic, items, bytes(strings), library)

    def decompressed(self):
        """The decompressed bytes RES.bin would have (encode() without compression)."""
        return _decompress(self.encode("NONE"))


def _trimmed(strings):
    """A string table without the zeros after its last name but one (nothing when it holds no name)."""
    data = bytes(strings)
    while data.endswith(bytes(2)):
        data = data[:-1]
    return bytearray(data if data.strip(bytes(1)) else b"")


def _string_offsets(strings):
    """{name: offset} of the first occurrence of each zero-terminated string of a string table."""
    offsets = {}
    position = 0
    for part in bytes(strings).split(b"\x00"):
        if part:
            try:
                offsets.setdefault(part.decode("shift-jis"), position)
            except UnicodeDecodeError:
                pass
        position += len(part) + 1
    return offsets


def check_name(name):
    if not isinstance(name, str) or not name:
        raise EditError(f"a RES name is a non-empty string, not {name!r}")
    try:
        name.encode("shift-jis")
    except UnicodeEncodeError:
        raise EditError(f"{name!r} cannot be written in shift-jis")
    return name


def _texture_mode(mode):
    modes = _res().TEXTURE_MODES
    if isinstance(mode, int) and not isinstance(mode, bool):
        if mode in modes.values():
            return mode
    elif str(mode).upper() in modes:
        return modes[str(mode).upper()]
    raise EditError(f"unknown texture mode {mode!r} (one of {', '.join(modes)})")


def _sampler_values(values):
    res = _res()
    names = {"wrap_s": res.WRAP_MODES, "wrap_t": res.WRAP_MODES, "mag_filter": res.FILTER_MODES,
             "min_filter": res.FILTER_MODES, "mip_filter": res.MIPMAP_MODES}
    result = {}
    for key, value in values.items():
        if key not in names:
            raise EditError(f"unknown sampler field {key!r} (one of {', '.join(names)})")
        choices = names[key]
        if isinstance(value, bool):
            value = int(value)
        if isinstance(value, int):
            if value not in choices.values():
                raise EditError(f"{key} = {value}: one of {', '.join(f'{v} {k}' for k, v in choices.items())}")
            result[key] = value
        elif str(value).upper() in choices:
            result[key] = choices[str(value).upper()]
        else:
            raise EditError(f"{key} = {value!r}: one of {', '.join(choices)}")
    return result


def _addon_entry(kind, name, sampler=None):
    """A new entry made by the addon's make_library (its string offset is set when written)."""
    res = _res()
    if kind == "TEXTURE_DATA":
        items, _ = res.make_library(textures={name: {"linked_material": []}})
        return items[res.RESType.TEXTURE_DATA][0]
    if kind == "MATERIAL_DATA":
        items, _ = res.make_library(textures={"studio_render": {"linked_material": [(name, 0, 1)]}})
        data = items[res.RESType.MATERIAL_DATA][0]
        return data[:UNIT_OFFSET] + _addon_unit(None, 0) + data[UNIT_OFFSET + UNIT_SIZE:]
    return name_hash(name).to_bytes(4, "little") + bytes(4)


def _addon_unit(texture, mode):
    """The 52 bytes of a texture unit as make_library writes it (texture None: an empty unit)."""
    res = _res()
    items, _ = res.make_library(textures={texture or "studio_render": {"linked_material": [("m", 0, mode)]}})
    data = items[res.RESType.MATERIAL_DATA][0]
    if texture is None:
        return data[UNIT_OFFSET + UNIT_SIZE:UNIT_OFFSET + 2 * UNIT_SIZE]
    unit = data[UNIT_OFFSET:UNIT_OFFSET + UNIT_SIZE]
    # make_library hashes the name: a "0x1234ABCD" name keeps its value
    return name_hash(texture).to_bytes(4, "little") + unit[4:]
