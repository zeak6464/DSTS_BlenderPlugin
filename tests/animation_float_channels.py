"""Run with Blender 4.5 or newer and --python-exit-code 1."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import DSTS_Unified
from DSTS_Unified.src.anim import AnimFileBinaryHundredLine, AnimFileHundredLine
from DSTS_Unified.src.float_targets import FLOAT_CHANNEL_TARGETS_PROPERTY


def check_round_trip(directory):
    source = directory / 'effects.anim'
    animation = AnimFileHundredLine()
    animation.playback_rate = 24.0
    animation.frame_end = 42
    animation.float_channel_count = 5
    animation.float_channel_blend_factors = [255, 127, 0, 4, 32]
    animation.float_channels = {1: {0: 0.25}, 3: {0: 0.0, 6: 0.75, 42: 0.75}}
    animation.unknown_section[1] = -0.125
    animation.to_file(source)

    rig = bpy.data.objects.new('Effects rig', bpy.data.armatures.new('Effects skeleton'))
    bpy.context.scene.collection.objects.link(rig)
    target = 'eye (0x12345678), OffsetSet1 (uniform 68), component 1'
    rig[FLOAT_CHANNEL_TARGETS_PROPERTY] = {'1': target}
    assert bpy.ops.import_scene.dsts_anim(filepath=str(source), armature_name=rig.name) == {'FINISHED'}
    track = rig.animation_data.nla_tracks['effects']
    strip = track.strips[0]
    channelbag = strip.action.layers[0].strips[0].channelbag(strip.action_slot)
    assert track.mute
    assert rig.id_properties_ui('DSTS Float Channel 1').as_dict()['description'] == target
    curve = channelbag.fcurves.find('["DSTS Float Channel 3"]', index=0)
    assert curve.group.name == 'DSTS Float Channels'
    curve.keyframe_points[1].co[1] = 0.5
    curve.update()
    track.mute = False
    bpy.context.scene.frame_set(7)
    evaluated = rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
    assert evaluated['DSTS Float Channel 3'] == 0.5

    destination = directory / 'edited.anim'
    assert bpy.ops.export_scene.dsts_anim(
        filepath=str(destination), armature_name=rig.name, nla_track_name=track.name,
    ) == {'FINISHED'}
    binary = AnimFileBinaryHundredLine()
    binary.read(destination)
    exported = AnimFileHundredLine.from_binary(binary)
    assert exported.bone_count == 0
    assert exported.frame_end == 42
    assert exported.float_channel_count == 5
    assert list(exported.float_channel_blend_factors) == animation.float_channel_blend_factors
    assert list(exported.unknown_section) == animation.unknown_section
    assert exported.float_channels[1] == {0: 0.25}
    assert exported.float_channels[3] == {0: 0.0, 6: 0.5, 42: 0.75}
    assert not any(exported.float_channels[index] for index in (0, 2, 4))


DSTS_Unified.register()
try:
    with TemporaryDirectory() as temporary:
        check_round_trip(Path(temporary))
finally:
    DSTS_Unified.unregister()
print('DSTS editable animation float channel round trip passed')
