"""Read the region palettes of public Litematica files and export an MCE build."""

import gzip
import io
import struct
from pathlib import Path


NUMBERS = {1: "b", 2: "h", 3: "i", 4: "q", 5: "f", 6: "d"}
ARRAYS = {7: "b", 11: "i", 12: "q"}
MAX_NBT_BYTES = 4 * 1024 * 1024
LONG_MASK = (1 << 64) - 1


class Reader:
    def __init__(self, data):
        self.stream = io.BytesIO(data)

    def number(self, form):
        return struct.unpack(">" + form, self.stream.read(struct.calcsize(">" + form)))[0]

    def text(self):
        return self.stream.read(self.number("H")).decode("utf-8", errors="replace")

    def length(self):
        length = self.number("i")
        if not 0 <= length <= MAX_NBT_BYTES:
            raise ValueError(f"NBT length outside supported range: {length}")
        return length

    def value(self, kind, depth=0):
        if depth > 64:
            raise ValueError("NBT depth exceeds benchmark limit")
        if kind in NUMBERS:
            return self.number(NUMBERS[kind])
        if kind == 8:
            return self.text()
        if kind == 9:
            child = self.number("B")
            return [self.value(child, depth + 1) for _ in range(self.length())]
        if kind == 10:
            fields = {}
            while (child := self.number("B")):
                name = self.text()
                fields[name] = self.value(child, depth + 1)
            return fields
        if kind in ARRAYS:
            size = self.length()
            form = ARRAYS[kind]
            data = self.stream.read(size * struct.calcsize(">" + form))
            if len(data) != size * struct.calcsize(">" + form):
                raise ValueError("Truncated NBT array")
            return [value for value, in struct.iter_unpack(">" + form, data)]
        raise ValueError(f"Unsupported NBT tag {kind}")


def load(path):
    with gzip.open(path, "rb") as file:
        encoded = file.read(MAX_NBT_BYTES + 1)
    if len(encoded) > MAX_NBT_BYTES:
        raise ValueError("Compressed NBT exceeds the supported size limit")
    reader = Reader(encoded)
    if reader.number("B") != 10:
        raise ValueError("Expected a single NBT compound")
    reader.text()
    return reader.value(10)


def shape(region):
    return tuple(abs(region["Size"][axis]) for axis in "xyz")


def unpack_region(region):
    """Return positions relative to the minimum corner of the selected region."""
    width, height, depth = shape(region)
    if width * height * depth not in range(1, 100001):
        raise ValueError("Region size outside benchmark range")
    palette = region["BlockStatePalette"]
    bits = max(2, (len(palette) - 1).bit_length())
    words = [word & LONG_MASK for word in region["BlockStates"]]
    blocks = []
    for index in range(width * height * depth):
        offset = index * bits
        slot, local = divmod(offset, 64)
        value = words[slot] >> local
        if local + bits > 64:
            value |= words[slot + 1] << (64 - local)
        state = palette[value & ((1 << bits) - 1)]
        if state["Name"] in {"minecraft:air", "minecraft:cave_air", "minecraft:void_air"}:
            continue
        x = index % width
        y, z = divmod(index // width, depth)
        blocks.append({"pos": [x, y, z], "block": state["Name"], "states": state.get("Properties", {})})
    return blocks


def nbt_string(value):
    encoded = value.encode("utf-8")
    return struct.pack(">H", len(encoded)) + encoded


def payload(kind, value):
    if kind in NUMBERS:
        return struct.pack(">" + NUMBERS[kind], value)
    if kind == 8:
        return nbt_string(value)
    if kind == 9:
        child, values = value
        return struct.pack(">Bi", child, len(values)) + b"".join(payload(child, item) for item in values)
    if kind == 10:
        return b"".join(bytes((child,)) + nbt_string(key) + payload(child, item)
                        for key, (child, item) in value.items()) + b"\0"
    if kind == 12:
        return struct.pack(">i", len(value)) + b"".join(struct.pack(">Q", word) for word in value)
    raise ValueError(f"Cannot serialize NBT tag {kind}")


def vector(coords):
    return 10, {key: (3, value) for key, value in zip("xyz", coords)}


def export(path, name, blocks, description="Four-block lift synthesized by MCE"):
    lower = tuple(min(block["pos"][axis] for block in blocks) for axis in range(3))
    extent = tuple(max(block["pos"][axis] for block in blocks) - lower[axis] + 1 for axis in range(3))
    width, height, depth = extent
    palette = [("minecraft:air", ())]
    index = [0] * (width * height * depth)
    for block in blocks:
        state = (block["block"], tuple(sorted(block["states"].items())))
        if state not in palette:
            palette.append(state)
        x, y, z = (coord - minimum for coord, minimum in zip(block["pos"], lower))
        index[x + width * (z + depth * y)] = palette.index(state)
    bits = max(2, (len(palette) - 1).bit_length())
    words = [0] * ((bits * len(index) + 63) // 64)
    for number, identity in enumerate(index):
        slot, local = divmod(number * bits, 64)
        words[slot] |= (identity << local) & LONG_MASK
        if local + bits > 64:
            words[slot + 1] |= identity >> (64 - local)
    entries = [{"Name": (8, block)} for block, _ in palette]
    for entry, (_, states) in zip(entries, palette):
        if states:
            entry["Properties"] = (10, {key: (8, value) for key, value in states})
    region = {
        "Position": vector((0, 0, 0)), "Size": vector(extent),
        "BlockStatePalette": (9, (10, entries)), "BlockStates": (12, words),
        **{key: (9, (10, [])) for key in ("TileEntities", "Entities", "PendingBlockTicks",
                                         "PendingFluidTicks")},
    }
    doc = {"Version": (3, 6), "SubVersion": (3, 1), "MinecraftDataVersion": (3, 3465),
           "Metadata": (10, {"Name": (8, name), "Author": (8, "Minecraft Engineering"),
                             "Description": (8, description),
                             "RegionCount": (3, 1), "TotalBlocks": (3, len(blocks)),
                             "TotalVolume": (3, len(index)), "EnclosingSize": vector(extent),
                             "TimeCreated": (4, 0), "TimeModified": (4, 0)}),
           "Regions": (10, {name: (10, region)})}
    Path(path).write_bytes(gzip.compress(b"\x0a\0\0" + payload(10, doc), mtime=0))
