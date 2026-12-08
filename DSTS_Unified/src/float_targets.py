"""Preserve material-animation bindings in v316 GEOM skeletons."""

from collections import Counter
from dataclasses import dataclass
import os
import struct


FLOAT_CHANNEL_TARGETS_PROPERTY = "DSTS Float Channel Targets"
FLOAT_CHANNEL_BINDINGS_PROPERTY = "DSTS Float Channel Bindings"

GEOM_HEADER_SIZE = 0xA0
GEOM_SKELETON_SIZE = 0x38
GEOM_SKELETON_OFFSET = 0x98
SKELETON_HEADER_SIZE = 0x40
SKELETON_FILE_SIZE = 0x04
SKELETON_HASHES_SIZE = 0x0C
SKELETON_BONE_COUNT = 0x10
SKELETON_CHANNEL_COUNT = 0x12
SKELETON_BONE_HASHES = 0x20
CHANNEL_ARRAYS = ((0x24, "I"), (0x28, "I"), (0x2C, "B"))

# Verified against DSTS shader bindings. The native codec's older table has
# off-by-one labels for several of these IDs.
UNIFORM_NAMES = {
    25: "DiffuseColor",
    62: "ScrollSpeedSet2",
    68: "OffsetSet1",
    71: "OffsetSet2",
    117: "InnerGrowAValue",
    150: "InnerGrowAColor",
    153: "ViewOffset",
    301: "EmissiveColor",
    302: "EmissiveIntensity",
}


@dataclass(frozen=True)
class FloatChannelBinding:
    target: int
    material_hash: int
    flags: int


def _read_skeleton_header(stream):
    header = stream.read(GEOM_HEADER_SIZE)
    if len(header) != GEOM_HEADER_SIZE:
        raise ValueError("Truncated .geom header")
    version, = struct.unpack_from("<I", header)
    skeleton_offset, = struct.unpack_from("<Q", header, GEOM_SKELETON_OFFSET)
    if version != 316 or not skeleton_offset:
        return None

    skeleton_size, = struct.unpack_from("<Q", header, GEOM_SKELETON_SIZE)
    file_size = stream.seek(0, os.SEEK_END)
    if (skeleton_offset < GEOM_HEADER_SIZE or skeleton_size < SKELETON_HEADER_SIZE
            or skeleton_offset + skeleton_size > file_size):
        raise ValueError("60SE block is outside the .geom file")

    stream.seek(skeleton_offset)
    skeleton_header = stream.read(SKELETON_HEADER_SIZE)
    if len(skeleton_header) != SKELETON_HEADER_SIZE or skeleton_header[:4] != b"60SE":
        raise ValueError("Missing or incomplete 60SE header")
    declared_size, = struct.unpack_from("<Q", skeleton_header, SKELETON_FILE_SIZE)
    if declared_size != skeleton_size:
        raise ValueError("Inconsistent 60SE block size")
    return skeleton_offset, skeleton_size, skeleton_header, file_size


def read_float_channel_bindings(filepath):
    """Return the original words for every channel, in on-disk order."""
    with open(filepath, "rb") as source:
        skeleton = _read_skeleton_header(source)
        if skeleton is None:
            return ()
        skeleton_offset, skeleton_size, header, _ = skeleton
        channel_count, = struct.unpack_from("<H", header, SKELETON_CHANNEL_COUNT)
        if not channel_count:
            return ()

        arrays = []
        spans = []
        for field, element_format in CHANNEL_ARRAYS:
            array_format = f"<{channel_count}{element_format}"
            start = field + struct.unpack_from("<I", header, field)[0]
            end = start + struct.calcsize(array_format)
            if start < SKELETON_HEADER_SIZE or end > skeleton_size:
                raise ValueError("Float channel array is outside the 60SE block")
            source.seek(skeleton_offset + start)
            arrays.append(struct.unpack(array_format, source.read(end - start)))
            spans.append((start, end))
        spans.sort()
        if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
            raise ValueError("Float channel arrays overlap")

    return tuple(FloatChannelBinding(*words) for words in zip(*arrays))


def read_float_channel_targets(filepath, materials):
    """Return display labels keyed by the model's original channel ordinals."""
    return describe_float_channel_bindings(read_float_channel_bindings(filepath), materials)


def describe_float_channel_bindings(bindings, materials):
    original_names = {}
    for material in materials:
        if material.name:
            original_names.setdefault(material.name_hash, set()).add(material.name)

    descriptions = {}
    for index, binding in enumerate(bindings):
        uniform_id, component = divmod(binding.target, 16)
        name = " / ".join(sorted(original_names.get(binding.material_hash, ())))
        hash_label = f"0x{binding.material_hash:08X}"
        material_label = f"{name} ({hash_label})" if name else f"Material {hash_label}"
        uniform_name = UNIFORM_NAMES.get(uniform_id)
        uniform_label = f"{uniform_name} (uniform {uniform_id})" if uniform_name else f"uniform {uniform_id}"
        descriptions[str(index)] = f"{material_label}, {uniform_label}, component {component}"
    return descriptions


def store_float_channel_bindings(bindings, imported_materials_by_source_hash):
    """Build Blender ID properties that maintain the identity of local materials."""
    stored = {}
    for index, binding in enumerate(bindings):
        matches = imported_materials_by_source_hash.get(binding.material_hash, ())
        entry = {
            # Blender ID properties use signed integer storage.
            "target": f"{binding.target:08X}",
            "material_hash": f"{binding.material_hash:08X}",
            "flags": binding.flags,
            "local_matches": len(matches),
        }
        if len(matches) == 1:
            entry["material"] = matches[0]
        stored[str(index)] = entry
    return stored


def resolve_float_channel_bindings(stored, exported_material_hashes):
    """Map local targets to their final on-disk hashes and retain external ones."""
    counts = Counter(exported_material_hashes.values())
    resolved = []
    for index in range(len(stored)):
        try:
            entry = stored[str(index)]
            target = int(entry["target"], 16)
            material_hash = int(entry["material_hash"], 16)
            flags = entry["flags"]
            local_matches = entry["local_matches"]
            if not (0 <= target <= 0xFFFFFFFF and 0 <= material_hash <= 0xFFFFFFFF
                    and isinstance(flags, int) and 0 <= flags <= 0xFF
                    and isinstance(local_matches, int) and local_matches >= 0):
                raise ValueError("Binding values are out of range")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Invalid DSTS float channel metadata at channel {index}") from error

        if local_matches > 1:
            raise ValueError(f"Float channel {index} originally matched multiple materials (0x{material_hash:08X})")
        if local_matches == 1:
            material = entry.get("material")
            if material is None or material not in exported_material_hashes:
                raise ValueError(f"Float channel {index} needs its original material (0x{material_hash:08X}) in the export")
            material_hash = exported_material_hashes[material]
            if counts[material_hash] != 1:
                raise ValueError(f"Float channel {index} cannot distinguish exported materials with hash 0x{material_hash:08X}")
        resolved.append(FloatChannelBinding(target, material_hash, flags))
    return tuple(resolved)


def write_float_channel_bindings(filepath, bindings):
    """Append the binding table to a fresh, staged native GEOM output."""
    if not bindings:
        return
    count = len(bindings)
    if count > 0xFFFF:
        raise ValueError("Too many float channels for a GEOM skeleton")

    with open(filepath, "r+b") as output:
        skeleton = _read_skeleton_header(output)
        if skeleton is None:
            raise ValueError("Cannot write float channels without a v316 GEOM skeleton")
        start, size, original_header, file_size = skeleton
        if start + size != file_size:
            raise ValueError("Cannot append float channels to a GEOM with data after its skeleton")
        if struct.unpack_from("<H", original_header, SKELETON_CHANNEL_COUNT)[0]:
            raise ValueError("The staged GEOM already contains float channel bindings")

        header = bytearray(original_header)
        bone_hashes = SKELETON_BONE_HASHES + struct.unpack_from("<I", header, SKELETON_BONE_HASHES)[0]
        bone_count, = struct.unpack_from("<H", header, SKELETON_BONE_COUNT)
        if not SKELETON_HEADER_SIZE <= bone_hashes <= size - 4 * bone_count:
            raise ValueError("Bone hashes are outside the 60SE block")

        payload = bytearray(b"\x00" * (-size % 4))
        tables = (
            [binding.target for binding in bindings],
            [binding.material_hash for binding in bindings],
            [binding.flags for binding in bindings],
        )
        try:
            for (field, element_format), values in zip(CHANNEL_ARRAYS, tables):
                struct.pack_into("<I", header, field, size + len(payload) - field)
                payload.extend(struct.pack(f"<{count}{element_format}", *values))
            payload.extend(b"\x00" * (-(size + len(payload)) % 16))
            new_size = size + len(payload)
            struct.pack_into("<Q", header, SKELETON_FILE_SIZE, new_size)
            struct.pack_into("<I", header, SKELETON_HASHES_SIZE, new_size - bone_hashes)
            struct.pack_into("<H", header, SKELETON_CHANNEL_COUNT, count)
        except struct.error as error:
            raise ValueError("Float channel data does not fit in the GEOM skeleton") from error

        output.seek(file_size)
        output.write(payload)
        output.seek(start)
        output.write(header)
        output.seek(GEOM_SKELETON_SIZE)
        output.write(struct.pack("<Q", new_size))
