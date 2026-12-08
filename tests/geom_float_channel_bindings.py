"""Run from the repository root with Blender 4.5 or later.

blender --background --factory-startup --python-exit-code 1 --python tests/geom_float_channel_bindings.py
"""

from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from DSTS_Unified.src.float_targets import (
    FLOAT_CHANNEL_BINDINGS_PROPERTY,
    FloatChannelBinding,
    read_float_channel_bindings,
    read_float_channel_targets,
    resolve_float_channel_bindings,
    store_float_channel_bindings,
    write_float_channel_bindings,
)


def fixture():
    """Make a v316 header and a trailing 60SE block with one bone hash."""
    header = bytearray(0xA0)
    skeleton = bytearray(0x50)
    struct.pack_into("<I", header, 0, 316)
    struct.pack_into("<Q", header, 0x38, len(skeleton))
    struct.pack_into("<Q", header, 0x98, len(header))
    struct.pack_into("<4sQIH", skeleton, 0, b"60SE", len(skeleton), 0x10, 1)
    struct.pack_into("<I", skeleton, 0x20, 0x20)
    struct.pack_into("<I", skeleton, 0x40, 0xC3456123)
    return bytes(header + skeleton)


def expect_value_error(operation, expected):
    try:
        operation()
    except ValueError as error:
        assert expected in str(error), error
    else:
        raise AssertionError(f"Expected {expected!r}")


local_hash = 0xFEDCBA98
external_hash = 0xF1234567
bindings = (
    FloatChannelBinding((302 << 4) | 2, local_hash, 0x80),
    FloatChannelBinding(0xFEDC1234, external_hash, 0xFF),
    FloatChannelBinding((301 << 4) | 13, local_hash, 0),
)
material = bpy.data.materials.new("Crest Original")
conflicting_material = bpy.data.materials.new("Second Material")
rig = bpy.data.objects.new("DSTS Rig", bpy.data.armatures.new("DSTS Rig"))
bpy.context.scene.collection.objects.link(rig)
rig[FLOAT_CHANNEL_BINDINGS_PROPERTY] = store_float_channel_bindings(bindings, {local_hash: [material]})
material.name = "Renamed Crest"
renamed_hash = 0x12345678
remapped = (
    FloatChannelBinding(bindings[0].target, renamed_hash, bindings[0].flags),
    bindings[1],
    FloatChannelBinding(bindings[2].target, renamed_hash, bindings[2].flags),
)
stored = rig[FLOAT_CHANNEL_BINDINGS_PROPERTY]
assert resolve_float_channel_bindings(stored, {material: renamed_hash}) == remapped
expect_value_error(lambda: resolve_float_channel_bindings(stored, {}), "needs its original material")
expect_value_error(
    lambda: resolve_float_channel_bindings(stored, {material: renamed_hash, conflicting_material: renamed_hash}),
    "cannot distinguish exported materials",
)
ambiguous = store_float_channel_bindings(bindings, {local_hash: [material, conflicting_material]})
expect_value_error(lambda: resolve_float_channel_bindings(ambiguous, {}), "originally matched multiple materials")

with TemporaryDirectory() as directory:
    directory = Path(directory)
    blank = fixture()
    geom = directory / "test.geom"
    geom.write_bytes(blank)
    write_float_channel_bindings(geom, ())
    assert geom.read_bytes() == blank
    assert not read_float_channel_bindings(geom)
    write_float_channel_bindings(geom, remapped)
    assert read_float_channel_bindings(geom) == remapped
    material_metadata = [SimpleNamespace(name="Renamed Crest", name_hash=renamed_hash)]
    labels = read_float_channel_targets(geom, material_metadata)
    assert labels["0"] == "Renamed Crest (0x12345678), EmissiveIntensity (uniform 302), component 2"
    assert labels["1"].startswith("Material 0xF1234567, uniform ")
    assert labels["2"].endswith("component 13")

    encoded = geom.read_bytes()
    skeleton_size, = struct.unpack_from("<Q", encoded, 0x38)
    declared_size, hashes_size = struct.unpack_from("<QI", encoded, 0xA4)
    assert skeleton_size == declared_size == len(encoded) - 0xA0
    assert hashes_size == skeleton_size - 0x40 and skeleton_size % 16 == 0
    offsets = [field + struct.unpack_from("<I", encoded, 0xA0 + field)[0] for field in (0x24, 0x28, 0x2C)]
    assert offsets == [0x50, 0x5C, 0x68]
    assert encoded[0xE0:0xF0] == blank[0xE0:0xF0]
    expect_value_error(lambda: write_float_channel_bindings(geom, bindings), "already contains")
    assert geom.read_bytes() == encoded

    invalid = directory / "invalid.geom"
    overlap = bytearray(encoded)
    struct.pack_into("<I", overlap, 0xA0 + 0x28, offsets[0] - 0x28)
    invalid.write_bytes(overlap)
    expect_value_error(lambda: read_float_channel_bindings(invalid), "arrays overlap")
    invalid.write_bytes(blank + b"extra bytes")
    expect_value_error(lambda: write_float_channel_bindings(invalid, bindings), "data after its skeleton")
    assert invalid.read_bytes() == blank + b"extra bytes"

    blend_file = directory / "bindings.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_file))
    bpy.ops.wm.open_mainfile(filepath=str(blend_file))
    rig = bpy.data.objects["DSTS Rig"]
    material = bpy.data.materials["Renamed Crest"]
    stored = rig[FLOAT_CHANNEL_BINDINGS_PROPERTY]
    assert resolve_float_channel_bindings(stored, {material: renamed_hash}) == remapped
    bpy.data.materials.remove(material, do_unlink=True)
    expect_value_error(lambda: resolve_float_channel_bindings(stored, {}), "needs its original material")

print("GEOM float-channel binding tests passed")
