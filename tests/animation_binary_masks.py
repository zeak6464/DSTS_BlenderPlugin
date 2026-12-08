"""Run from the repository root with Blender 4.5 or newer.

blender --background --factory-startup --python-exit-code 1 --python tests/animation_binary_masks.py
"""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from DSTS_Unified.src.anim import AnimFileBinaryHundredLine, AnimFileHundredLine


def round_trip(bone_count, bone_masks, float_count, float_masks):
    animation = AnimFileHundredLine()
    animation.bone_count = bone_count
    animation.bone_blend_factors = bone_masks
    animation.float_channel_count = float_count
    animation.float_channel_blend_factors = float_masks
    animation.unknown_section = [0.125, 0.25, -0.5, -0.75, 1.0, 3.0, 4.0, 8.0]

    if bone_count:
        animation.positions = {0: {0: [1.0, 2.0, 3.0], 266: [4.0, 5.0, 6.0]}}
        animation.rotations = {0: {0: [0, 0, 0, 1], 2: [0, 0, 0, 1], 266: [0, 0, 0, 1]}}
    if float_count:
        animation.float_channels = {
            0: {0: 0.25},
            2: {0: -0.5, 3: 0.5, 130: -2.0, 266: 1.5},
            5: {0: 0.0, 130: 100.0, 266: -0.125},
        }

    encoded = animation.to_binary().tobytes()
    binary = AnimFileBinaryHundredLine()
    binary.frombytes(encoded)
    decoded = AnimFileHundredLine.from_binary(binary)

    assert decoded.bone_count == bone_count
    assert decoded.float_channel_count == float_count
    assert decoded.frame_end == 266
    assert list(decoded.bone_blend_factors) == bone_masks
    assert list(decoded.float_channel_blend_factors) == float_masks
    assert list(decoded.unknown_section) == animation.unknown_section
    for index, keyframes in animation.float_channels.items():
        for frame, value in keyframes.items():
            assert decoded.float_channels[index][frame] == value
    assert binary.tobytes() == encoded


bone_mask = [10, 20]
float_mask = [7, 8, 9, 10, 11, 12]
round_trip(2, bone_mask, 6, float_mask)
round_trip(0, [], 6, float_mask)
round_trip(2, [], 6, float_mask)
round_trip(2, bone_mask, 6, [])
round_trip(2, [], 6, [])
round_trip(2, bone_mask, 0, [])

for frame_end in (240, 0x10001):
    static_animation = AnimFileHundredLine()
    static_animation.frame_end = frame_end
    static_animation.float_channel_count = 1
    static_animation.float_channels = {0: {0: -0.25}}
    binary = AnimFileBinaryHundredLine()
    binary.frombytes(static_animation.to_binary().tobytes())
    decoded = AnimFileHundredLine.from_binary(binary)
    assert binary.frame_count == (frame_end + 1) % 0x10000
    assert decoded.frame_end == frame_end
    assert decoded.float_channels == static_animation.float_channels

    # A mismatched or non-finite duration cannot override the stored frame count.
    binary.animation_duration = 1.0
    assert AnimFileHundredLine.from_binary(binary).frame_end == binary.frame_count - 1
    binary.animation_duration = float("inf")
    assert AnimFileHundredLine.from_binary(binary).frame_end == binary.frame_count - 1

print("DSTS animation binary mask and duration round trips passed")
