"""Camera regression. Optionally pass a directory containing the seven x151 camera triplets.

blender --background --factory-startup --python-exit-code 1 --python tests/native_camera.py
blender --background --factory-startup --python-exit-code 1 --python tests/native_camera.py -- /path/to/patch
"""

from math import floor, isclose, pi, radians
from pathlib import Path
import shutil
import struct
import sys
from tempfile import TemporaryDirectory

import bpy
from mathutils import Matrix, Quaternion, Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import DSTS_Unified
from DSTS_Unified.src.anim import AnimFileBinaryHundredLine, AnimFileHundredLine
from DSTS_Unified.src.camera import ABSOLUTE_CAMERA_POSE, create_camera_previews, read_camera_section
from DSTS_Unified.src.utilities.Hash import dscs_hash_string


def fake_camera_file(path, *, name='Original camera', projection=0, offset=0xA8, meshes=0):
    content = bytearray(0xA8 + 56)
    struct.pack_into('<I4H', content, 0, 316, meshes, 0, 0, 1)
    struct.pack_into('<Q', content, 0x60, offset)
    struct.pack_into('<If4x2f12xI', content, 0xA8, dscs_hash_string(name), 44.0, 0.1, 1400.0, projection)
    path.write_bytes(content)


def synthetic_armature(collection):
    data = bpy.data.armatures.new('Synthetic camera skeleton')
    rig = bpy.data.objects.new('Synthetic camera rig', data)
    collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    root = data.edit_bones.new('Blender camera bone')
    root.tail = (0, 1, 0)
    child = data.edit_bones.new('Parented camera bone')
    child.head = root.tail
    child.tail = (0, 2, 0)
    child.parent = root
    bpy.ops.object.mode_set(mode='OBJECT')
    return rig


def assert_optics(camera, fov, near, far):
    assert camera.type == 'CAMERA' and camera.data.type == 'PERSP'
    assert camera.data.sensor_fit == 'VERTICAL'
    assert isclose(camera.data.angle_y, radians(fov), abs_tol=1e-6), camera.data.angle_y
    assert isclose(camera.data.clip_start, near, abs_tol=1e-6)
    assert isclose(camera.data.clip_end, far, abs_tol=1e-6)


def test_camera_section(directory):
    fixture = directory / 'camera.geom'
    fake_camera_file(fixture)
    section = read_camera_section(fixture)
    assert section.count == 1 and section.camera_only and section.warning is None

    collection = bpy.data.collections.new('Synthetic camera tests')
    bpy.context.scene.collection.children.link(collection)
    rig = synthetic_armature(collection)
    assert 'one bone' in create_camera_previews(section.records, rig, collection)[0]
    assert list(collection.objects) == [rig]

    name_map = {'Original camera': 'Blender camera bone'}
    fake_camera_file(fixture, projection=4)
    section = read_camera_section(fixture)
    assert 'unsupported projection 4' in create_camera_previews(section.records, rig, collection, bone_name_map=name_map)[0]
    assert list(collection.objects) == [rig]

    fake_camera_file(fixture, name='Parented camera bone')
    section = read_camera_section(fixture)
    assert 'parented bone' in create_camera_previews(section.records, rig, collection, absolute_motion=True)[0]
    assert list(collection.objects) == [rig]

    fake_camera_file(fixture, offset=0x1000)
    section = read_camera_section(fixture)
    assert section.count == 1 and not section.records and 'outside' in section.warning

    fake_camera_file(fixture, meshes=1)
    section = read_camera_section(fixture)
    assert not section.camera_only
    assert create_camera_previews(section.records, rig, collection, bone_name_map=name_map) == []
    camera = next(obj for obj in collection.objects if obj.type == 'CAMERA')
    assert_optics(camera, 44.0, 0.1, 1400.0)
    assert camera.constraints[0].subtarget == 'Blender camera bone'
    assert ABSOLUTE_CAMERA_POSE not in rig.data.bones['Blender camera bone']


def read_animation(path):
    binary = AnimFileBinaryHundredLine()
    binary.read(path)
    return AnimFileHundredLine.from_binary(binary)


def native_quaternion(value):
    x, y, z, w = value
    return Quaternion((w, x, y, z)).normalized()


def assert_x151_motion(camera, track, clip, bone_index):
    positions = clip.positions[bone_index]
    rotations = clip.rotations[bone_index]
    samples = sorted(positions.keys() & rotations.keys())
    first = samples[0]
    moving = next(frame for frame in samples[1:] if (Vector(positions[frame]) - Vector(positions[first])).length > 0.01)
    strip = track.strips[0]
    axes = Matrix.Rotation(pi / 2, 4, 'X')
    rig = camera.constraints[0].target
    scene = bpy.context.scene
    previous_camera = scene.camera
    scene.camera = camera
    track.mute = False
    try:
        for frame in (first, moving):
            scene_time = strip.frame_start + (frame + 1 - strip.action_frame_start) * strip.scale
            scene.frame_set(floor(scene_time), subframe=scene_time - floor(scene_time))
            rig.update_tag(refresh={'OBJECT', 'DATA', 'TIME'})
            depsgraph = bpy.context.evaluated_depsgraph_get()
            depsgraph.update()
            actual = camera.evaluated_get(depsgraph).matrix_world.copy()
            expected_position = axes @ Vector(positions[frame])
            offset = (actual.translation - expected_position).length
            assert offset < 1e-4, (frame, offset, actual.translation, expected_position)
            expected_rotation = axes.to_quaternion() @ native_quaternion(rotations[frame])
            for direction in (Vector((0, 0, -1)), Vector((0, 1, 0))):
                received_axis = actual.to_quaternion() @ direction
                expected_axis = expected_rotation @ direction
                assert (received_axis - expected_axis).length < 1e-4, (frame, received_axis, expected_axis)
    finally:
        track.mute = True
        scene.camera = previous_camera
        scene.frame_set(1)


def assert_anim_roundtrip(original, written):
    assert written.bone_count == original.bone_count
    assert written.frame_end == original.frame_end
    assert isclose(written.playback_rate, original.playback_rate, rel_tol=1e-6)
    assert list(written.bone_blend_factors) == list(original.bone_blend_factors)
    assert list(written.unknown_section) == list(original.unknown_section)
    for kind in ('positions', 'rotations', 'scales'):
        source = getattr(original, kind)
        cloned = getattr(written, kind)
        assert source.keys() == cloned.keys()
        for bone_index, keys in source.items():
            assert keys.keys() == cloned[bone_index].keys(), (kind, bone_index)
            for frame, value in keys.items():
                actual = cloned[bone_index][frame]
                if kind == 'rotations':
                    assert abs(native_quaternion(actual).dot(native_quaternion(value))) > 0.99999
                else:
                    assert (Vector(actual) - Vector(value)).length < 1e-5, (kind, frame, actual, value)


def test_x151_imports(source, directory):
    from DSTS_Unified.src.geom import export_geom_files

    files = sorted(source.glob('cam_x151*.geom'))
    assert len(files) == 7, files
    for model in files:
        copied = directory / model.name
        for suffix in ('.geom', '.anim', '.nlst'):
            shutil.copyfile(model.with_suffix(suffix), copied.with_suffix(suffix))
        section = read_camera_section(copied)
        assert len(section.records) == 1 and section.camera_only
        previous_collections = set(bpy.data.collections.keys())
        assert bpy.ops.import_scene.dsts_geom(filepath=str(copied)) == {'FINISHED'}
        imported = set(bpy.data.collections.keys()) - previous_collections
        assert len(imported) == 1
        collection = bpy.data.collections[imported.pop()]
        cameras = [obj for obj in collection.all_objects if obj.type == 'CAMERA']
        assert len(cameras) == 1, (model.name, cameras)
        camera = cameras[0]
        record = section.records[0]
        assert_optics(camera, record.vertical_fov, record.near, record.far)
        binding = camera.constraints[0]
        rig = binding.target
        assert binding.type == 'COPY_TRANSFORMS' and binding.target.type == 'ARMATURE'
        bone_index = rig.data.bones.find(binding.subtarget)
        assert bone_index >= 0 and dscs_hash_string(binding.subtarget) == record.bone_hash
        assert rig.data.bones[bone_index].get(ABSOLUTE_CAMERA_POSE)

        track = rig.animation_data.nla_tracks[copied.stem]
        original = read_animation(copied.with_suffix('.anim'))
        assert track.mute
        assert_x151_motion(camera, track, original, bone_index)
        exported = directory / f'{model.stem}-roundtrip.anim'
        assert bpy.ops.export_scene.dsts_anim(filepath=str(exported), armature_name=rig.name,
                                            nla_track_name=track.name) == {'FINISHED'}
        assert_anim_roundtrip(original, read_animation(exported))
        if model == files[0]:
            unsupported = directory / 'camera-export-guard.geom'
            try:
                export_geom_files(collection, unsupported)
            except ValueError as error:
                assert 'camera' in str(error).lower(), error
            else:
                raise AssertionError('Expected camera GEOM export to be refused')
            assert not unsupported.exists()
            assert not unsupported.with_suffix('.nlst').exists()
        print(f'Camera pose, optics and ANIM roundtrip verified for {model.name}')


DSTS_Unified.register()
try:
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        test_camera_section(directory)
        if '--' in sys.argv:
            test_x151_imports(Path(sys.argv[sys.argv.index('--') + 1]), directory)
finally:
    DSTS_Unified.unregister()
print('DSTS native camera regression passed')
