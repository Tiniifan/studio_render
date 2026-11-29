"""What the modules of the editing library share: the error, names and hashes, the compression of the files written."""
import contextlib
import struct
import zlib

from core import eleven

# The compression choices of the addon's preferences (operators/panels/settings.py, COMPRESSION_ENUM_TO_INT): BEST
# compresses each block with every Level-5 method and keeps the smallest
COMPRESSIONS = ("BEST", "NONE", "LZ10", "HUFFMAN_4", "HUFFMAN_8", "RLE")


def compression_method(name):
    """The value of studio_eleven's compressor for a compression name (EditError for an unknown one)."""
    compressor = eleven.module("compression.compressor")
    methods = {"BEST": compressor.BEST_COMPRESSION, "NONE": compressor.NO_COMPRESSION, "LZ10": compressor.LZ10,
               "HUFFMAN_4": compressor.HUFFMAN_4, "HUFFMAN_8": compressor.HUFFMAN_8, "RLE": compressor.RLE}
    if name not in methods:
        raise EditError(f"unknown compression {name!r} (one of {', '.join(COMPRESSIONS)})")
    return methods[name]


@contextlib.contextmanager
def compression(name):
    """Every block studio_eleven compresses inside the with uses the compression name (the addon's preference,
    compressor.default_compression); the previous value comes back afterwards, also on an error."""
    compressor = eleven.module("compression.compressor")
    method = compression_method(name)
    previous = compressor.default_compression
    compressor.default_compression = method
    try:
        yield
    finally:
        compressor.default_compression = previous


def export_compressions(name):
    """The compressions find_best_pixel_format may count on (get_export_compressions of the addon): all the Level-5
    ones with BEST, else the one chosen."""
    compressor = eleven.module("compression.compressor")
    if name == "BEST":
        return list(compressor.LEVEL5_COMPRESSIONS)
    return [compression_method(name)]


class EditError(Exception):
    """An edit that cannot be done: a file that is not there, a value that cannot be written..."""


def hash_name(value):
    """The name studio_eleven gives a hash whose name the archive did not keep: "0x1234ABCD"."""
    return f"0x{int(value):08X}"


def name_hash(name):
    """The hash of a name: crc32 of its shift-jis bytes, or the value of a "0x1234ABCD" name (as res.get_name_hash)."""
    name = str(name)
    if len(name) == 10 and name[:2].lower() == "0x":
        try:
            return int(name, 16)
        except ValueError:
            pass
    return zlib.crc32(name.encode("shift-jis"))


def patch_u32(data, offset, value):
    """data (bytes) with the 32 bit little endian int at offset replaced."""
    return bytes(data[:offset]) + struct.pack("<I", int(value) & 0xFFFFFFFF) + bytes(data[offset + 4:])
