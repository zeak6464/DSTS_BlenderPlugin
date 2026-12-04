"""Convert between DSTS animations and Blender NLA tracks."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy
from bpy_extras.anim_utils import action_get_channelbag_for_slot

from . import AnimFileBinaryHundredLine, AnimFileHundredLine


TRANSFORMS = (
    ("rotation_quaternion", "rotations", (3, 0, 1, 2), (0, 0, 0, 1), 'BEZIER'),
    ("location", "positions", (0, 1, 2), (0, 0, 0), 'LINEAR'),
    ("scale", "scales", (0, 1, 2), (1, 1, 1), 'LINEAR'),
)


def import_animation(filepath, armature):
    binary = AnimFileBinaryHundredLine()
    binary.read(filepath)
    animation = AnimFileHundredLine.from_binary(binary)
    name = Path(filepath).stem
    action = bpy.data.actions.new(name)
    track = None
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
                group = channelbag.groups.get(bone.name) or channelbag.groups.new(bone.name)
                path = pose_bone.path_from_id(property_name)
                for index, component in enumerate(components):
                    curve = channelbag.fcurves.new(path, index=index)
                    curve.group = group
                    points = curve.keyframe_points
                    points.add(len(keyframes))
                    points.foreach_set("co", [
                        coordinate
                        for frame, value in keyframes.items()
                        for coordinate in (frame + 1, value[component])
                    ])
                    for point in points:
                        point.interpolation = interpolation
                    curve.update()

        if not channelbag.fcurves:
            raise ValueError("No animation channels match the armature's bones")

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
        raise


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

    if strip.action.use_frame_range:
        start = int(strip.action.frame_range[0])
    else:
        start = min(int(curve.range()[0]) for curve in curves.values())
    animation = AnimFileHundredLine()
    animation.playback_rate = 24.0 / strip.scale if strip.scale > 0 else 30.0
    animation.bone_count = len(armature.data.bones)
    animation.bone_blend_factors = [255] * animation.bone_count
    for bone_index, bone in enumerate(armature.data.bones):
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
                getattr(animation, channel)[bone_index] = samples

    if not (animation.rotations or animation.positions or animation.scales):
        raise ValueError("No keyed bone locations, quaternion rotations, or scales found")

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
