"""Convert between DSTS animations and Blender NLA tracks."""

import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import bpy
from bpy_extras.anim_utils import action_get_channelbag_for_slot

from ..camera import ABSOLUTE_CAMERA_POSE, convert_camera_keys
from ..float_targets import FLOAT_CHANNEL_TARGETS_PROPERTY
from . import AnimFileBinaryHundredLine, AnimFileHundredLine


TRANSFORMS = (
    ("rotation_quaternion", "rotations", (3, 0, 1, 2), (0, 0, 0, 1), 'BEZIER'),
    ("location", "positions", (0, 1, 2), (0, 0, 0), 'LINEAR'),
    ("scale", "scales", (0, 1, 2), (1, 1, 1), 'LINEAR'),
)
FLOAT_CHANNEL_GROUP = "DSTS Float Channels"
FLOAT_CHANNEL_PREFIX = "DSTS Float Channel "
FLOAT_CHANNEL_PATH = re.compile(r'\["DSTS Float Channel (0|[1-9][0-9]{0,4})"\]')


def _add_curve(channelbag, group, path, index, keyframes, interpolation):
    curve = channelbag.fcurves.new(path, index=index)
    curve.group = group
    coordinates = [coordinate for frame, value in keyframes for coordinate in (frame + 1, value)]
    points = curve.keyframe_points
    points.add(len(coordinates) // 2)
    points.foreach_set("co", coordinates)
    for point in points:
        point.interpolation = interpolation
    curve.update()


def import_animation(filepath, armature):
    binary = AnimFileBinaryHundredLine()
    binary.read(filepath)
    animation = AnimFileHundredLine.from_binary(binary)
    name = Path(filepath).stem
    action = bpy.data.actions.new(name)
    track = None
    created_properties = []
    camera_bones = set()
    try:
        slot = action.slots.new('OBJECT', armature.name)
        layer = action.layers.new("Animation")
        channelbag = layer.strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
        for bone_index, bone in enumerate(armature.data.bones):
            if bone_index >= animation.bone_count:
                break
            pose_bone = armature.pose.bones[bone.name]
            for property_name, channel, components, _, interpolation in TRANSFORMS:
                keyframes = getattr(animation, channel).get(bone_index)
                if not keyframes:
                    continue
                if bone.get(ABSOLUTE_CAMERA_POSE) and channel in ('positions', 'rotations'):
                    keyframes = convert_camera_keys(bone, channel, keyframes)
                    camera_bones.add(bone_index)
                group = channelbag.groups.get(bone.name) or channelbag.groups.new(bone.name)
                path = pose_bone.path_from_id(property_name)
                for index, component in enumerate(components):
                    samples = ((frame, value[component]) for frame, value in keyframes.items())
                    _add_curve(channelbag, group, path, index, samples, interpolation)

        float_channels = {index: keys for index, keys in animation.float_channels.items() if keys}
        if float_channels:
            group = channelbag.groups.get(FLOAT_CHANNEL_GROUP) or channelbag.groups.new(FLOAT_CHANNEL_GROUP)
            targets = armature.get(FLOAT_CHANNEL_TARGETS_PROPERTY, {})
            if not hasattr(targets, "get"):
                targets = {}
            for index, keyframes in float_channels.items():
                property_name = f"{FLOAT_CHANNEL_PREFIX}{index}"
                if property_name not in armature:
                    armature[property_name] = 0.0
                    created_properties.append(property_name)
                    description = targets.get(str(index), f"DSTS animation float channel {index}")
                    armature.id_properties_ui(property_name).update(description=description)
                elif not isinstance(armature[property_name], float):
                    raise ValueError(f"Armature property '{property_name}' must be a float")
                path = f'["{property_name}"]'
                _add_curve(channelbag, group, path, 0, keyframes.items(), 'LINEAR')

        if animation.float_channel_count or float_channels or camera_bones:
            action[FLOAT_CHANNEL_GROUP] = {
                "slot": slot.handle,
                "count": animation.float_channel_count,
                "blend_factors": list(animation.float_channel_blend_factors),
                "bone_count": animation.bone_count,
                "bone_blend_factors": list(animation.bone_blend_factors),
                "header_floats": list(animation.unknown_section),
            }
            if camera_bones:
                action[FLOAT_CHANNEL_GROUP]["absolute_camera_bones"] = sorted(camera_bones)

        if not channelbag.fcurves:
            raise ValueError("No animation channels match the armature's bones")

        if (float_channels or camera_bones) and animation.frame_end + 1 > action.frame_range[1]:
            action.use_frame_range = True
            action.frame_start = 1
            action.frame_end = animation.frame_end + 1

        tracks = armature.animation_data_create().nla_tracks
        track = tracks.new()
        track.name = name
        track.mute = True
        start = max(1, int(action.frame_range[0]))
        strip = track.strips.new(action.name, start, action)
        strip.action_slot = slot
        strip.scale = 24.0 / animation.playback_rate if animation.playback_rate > 0 else 1.0
        strip.blend_type = 'COMBINE'
    except Exception:
        if track is not None:
            tracks.remove(track)
        bpy.data.actions.remove(action)
        for property_name in created_properties:
            del armature[property_name]
        raise


def _export_float_channels(animation, curves, start, metadata):
    for (path, array_index), curve in curves.items():
        match = FLOAT_CHANNEL_PATH.fullmatch(path)
        if match is None or array_index != 0:
            continue
        index = int(match[1])
        if index >= 0xFFFF:
            raise ValueError(f"Float channel index {index} is outside the .anim range")
        samples = {
            int(point.co[0]) - start: point.co[1]
            for point in curve.keyframe_points
            if int(point.co[0]) >= start
        }
        if samples:
            animation.float_channels[index] = samples

    needed = max(animation.float_channels, default=-1) + 1
    animation.float_channel_count = max(needed, metadata.get("count", 0))
    blend_factors = list(metadata.get("blend_factors", ()))
    if blend_factors or not metadata:
        animation.float_channel_blend_factors = blend_factors + [255] * (
            animation.float_channel_count - len(blend_factors)
        )

    if metadata:
        animation.unknown_section = list(metadata["header_floats"])
        last_bone = max((*animation.rotations, *animation.positions, *animation.scales), default=-1)
        source_bone_count = metadata["bone_count"]
        if last_bone < source_bone_count:
            animation.bone_count = source_bone_count
        bone_masks = list(metadata["bone_blend_factors"])
        animation.bone_blend_factors = (
            bone_masks + [255] * (animation.bone_count - len(bone_masks)) if bone_masks else []
        )


def export_animation(filepath, armature, track):
    if len(track.strips) != 1:
        raise ValueError("Use an NLA track with exactly one action strip")
    strip = track.strips[0]
    if strip.type != 'CLIP' or strip.action is None:
        raise ValueError("The NLA strip must contain an action")
    channelbag = action_get_channelbag_for_slot(strip.action, strip.action_slot)
    curves = {
        (curve.data_path, curve.array_index): curve
        for curve in channelbag.fcurves if curve.keyframe_points
    } if channelbag else {}
    if not curves:
        raise ValueError("The NLA strip's action slot has no keyframes")

    metadata = strip.action.get(FLOAT_CHANNEL_GROUP)
    if not hasattr(metadata, "get") or metadata.get("slot") != strip.action_slot.handle:
        metadata = {}
    camera_bones = set(metadata.get("absolute_camera_bones", ()))
    bones = armature.data.bones
    if any(not 0 <= index < len(bones) or not bones[index].get(ABSOLUTE_CAMERA_POSE) or bones[index].parent
           for index in camera_bones):
        raise ValueError("Camera animation requires the original camera rig and root bones")

    if strip.action.use_frame_range:
        start = int(strip.action.frame_range[0])
    else:
        start = min(int(curve.range()[0]) for curve in curves.values())
    animation = AnimFileHundredLine()
    animation.playback_rate = 24.0 / strip.scale if strip.scale > 0 else 30.0
    animation.bone_count = len(bones)
    animation.bone_blend_factors = [255] * animation.bone_count
    for bone_index, bone in enumerate(bones):
        pose_bone = armature.pose.bones[bone.name]
        for property_name, channel, components, defaults, _ in TRANSFORMS:
            path = pose_bone.path_from_id(property_name)
            transform_curves = [curves.get((path, index)) for index in range(len(components))]
            frame_times = {
                point.co[0]
                for curve in transform_curves if curve is not None
                for point in curve.keyframe_points
            }
            samples = {}
            for time in sorted(frame_times):
                frame = int(time) - start
                if frame < 0:
                    continue
                values = list(defaults)
                for curve, component in zip(transform_curves, components):
                    if curve is not None:
                        values[component] = curve.evaluate(time)
                samples[frame] = values
            if samples:
                if bone_index in camera_bones and channel in ('positions', 'rotations'):
                    samples = convert_camera_keys(bone, channel, samples, to_native=True)
                getattr(animation, channel)[bone_index] = samples

    _export_float_channels(animation, curves, start, metadata)
    if (animation.float_channel_count or camera_bones) and strip.action.use_frame_range:
        animation.frame_end = max(0, int(strip.action.frame_range[1]) - start)
    if not (animation.rotations or animation.positions or animation.scales or animation.float_channels):
        raise ValueError("No keyed bone transforms or DSTS float channels found")

    filepath = Path(filepath)
    with TemporaryDirectory(dir=filepath.parent) as temporary:
        staged_path = Path(temporary) / "animation.anim"
        animation.to_file(staged_path)
        staged_path.replace(filepath)


def export_animation_tracks(directory, armature, *, skip_muted=False):
    if armature.animation_data is None:
        return 0, []

    exported = 0
    failures = []
    used_names = set()
    for track in armature.animation_data.nla_tracks:
        if not track.strips or (skip_muted and track.mute):
            continue
        try:
            filename = f"{track.name}.anim"
            if any(character in filename for character in '/\\:'):
                raise ValueError("Track names used as filenames cannot contain '/', '\\', or ':'")
            filename_key = os.path.normcase(filename)
            if filename_key in used_names:
                raise ValueError("Another track has already exported to this filename")
            export_animation(Path(directory) / filename, armature, track)
            used_names.add(filename_key)
            exported += 1
        except Exception as error:
            failures.append(f"{track.name}: {error}")

    return exported, failures
