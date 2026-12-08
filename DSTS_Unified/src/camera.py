"""Import perspective camera records from DSTS GEOM files."""

from dataclasses import dataclass
from math import isfinite, radians, tan
from os import SEEK_END
from pathlib import Path
from struct import Struct, unpack_from

import bpy
from mathutils import Matrix, Quaternion

from .utilities.Hash import dscs_hash_string
from .utils import flop, unflop


ABSOLUTE_CAMERA_POSE = "DSTS Camera Absolute Pose"
_GEOM_HEADER_SIZE = 0xA8
# Native camera record: bone hash, vertical FOV, near, far, projection flag.
# The remaining fields are opaque to this preview.
_CAMERA_BINARY = Struct("<If4x2f12xI20x")
_SENSOR_HEIGHT = 36.0


@dataclass(frozen=True)
class CameraRecord:
    bone_hash: int
    vertical_fov: float
    near: float
    far: float
    projection: int


@dataclass(frozen=True)
class CameraSection:
    count: int = 0
    camera_only: bool = False
    records: tuple[CameraRecord, ...] = ()
    warning: str | None = None


def read_camera_section(filepath):
    """Read camera records while retaining the declared count on malformed sections."""
    with Path(filepath).open("rb") as source:
        header = source.read(_GEOM_HEADER_SIZE)
        if len(header) < 0xC or unpack_from("<I", header)[0] != 316:
            return CameraSection()
        meshes, materials, lights, count = unpack_from("<4H", header, 4)
        if not count:
            return CameraSection()
        camera_only = not (meshes or materials or lights)
        if len(header) < _GEOM_HEADER_SIZE:
            return CameraSection(count, camera_only, warning="Truncated GEOM camera header")
        offset = unpack_from("<Q", header, 0x60)[0]
        byte_count = count * _CAMERA_BINARY.size
        if offset < _GEOM_HEADER_SIZE or offset + byte_count > source.seek(0, SEEK_END):
            return CameraSection(count, camera_only, warning="Camera records are outside the GEOM file")
        source.seek(offset)
        payload = source.read(byte_count)
        if len(payload) != byte_count:
            return CameraSection(count, camera_only, warning="Truncated GEOM camera records")

    records = tuple(CameraRecord(*fields) for fields in _CAMERA_BINARY.iter_unpack(payload))
    return CameraSection(count, camera_only, records)


def _camera_bones(armature, bone_name_map):
    names = {bone.name: bone.name for bone in armature.data.bones}
    names.update(bone_name_map or {})
    targets = {}
    for source_name, blender_name in names.items():
        if blender_name in armature.data.bones:
            targets.setdefault(dscs_hash_string(source_name), set()).add(blender_name)
    return targets


def _camera_optics(record):
    if (not all(isfinite(value) for value in (record.vertical_fov, record.near, record.far))
            or not 0 < record.vertical_fov < 180 or not 0 < record.near < record.far):
        return None
    lens = _SENSOR_HEIGHT / (2 * tan(radians(record.vertical_fov) / 2))
    optics = {'lens': lens, 'clip_start': record.near, 'clip_end': record.far}
    properties = bpy.types.Camera.bl_rna.properties
    if any(not properties[key].hard_min <= value <= properties[key].hard_max for key, value in optics.items()):
        return None
    return optics


def create_camera_previews(records, armature, collection, *, bone_name_map=None, absolute_motion=False):
    """Link new cameras to the source rig and return notices about unsupported records."""
    if not records:
        return []
    targets = _camera_bones(armature, bone_name_map)
    warnings = []
    for index, record in enumerate(records, 1):
        matches = targets.get(record.bone_hash, ())
        if len(matches) != 1:
            warnings.append(f"Camera {index} could not resolve bone hash 0x{record.bone_hash:08X} to one bone")
            continue
        bone_name = next(iter(matches))
        bone = armature.data.bones[bone_name]
        if absolute_motion:
            if bone.parent is not None:
                warnings.append(f"Camera {index} uses a parented bone and its native motion preview is unsupported")
                continue
            bone[ABSOLUTE_CAMERA_POSE] = True
            armature.pose.bones[bone_name].rotation_mode = 'QUATERNION'
        if record.projection != 0:
            warnings.append(f"Camera {index} uses unsupported projection {record.projection}")
            continue
        optics = _camera_optics(record)
        if optics is None:
            warnings.append(f"Camera {index} has invalid or unsupported FOV or clipping values")
            continue

        name = f"{bone_name} Camera"
        data = bpy.data.cameras.new(name)
        data.type = 'PERSP'
        data.sensor_fit = 'VERTICAL'
        data.sensor_height = _SENSOR_HEIGHT
        for field, value in optics.items():
            setattr(data, field, value)
        camera = bpy.data.objects.new(name, data)
        collection.objects.link(camera)
        constraint = camera.constraints.new('COPY_TRANSFORMS')
        constraint.name = "DSTS Camera Bone"
        constraint.target = armature
        constraint.subtarget = bone_name
        # The imported bone already has the game-to-Blender axes conversion.
        # Both native and Blender perspective cameras look down local -Z.
    return warnings


def convert_camera_keys(bone, channel, samples, *, to_native=False):
    """Convert absolute root-camera locations or rotations and Blender pose channels."""
    keys = {}
    previous_rotation = None
    for frame, value in sorted(samples.items()):
        if channel == 'positions':
            matrix = Matrix.Translation(value)
        else:
            x, y, z, w = value
            matrix = Quaternion((w, x, y, z)).to_matrix().to_4x4()
        if to_native:
            matrix = flop(bone.convert_local_to_pose(matrix, bone.matrix_local))
        else:
            matrix = bone.convert_local_to_pose(unflop(matrix), bone.matrix_local, invert=True)
        if channel == 'positions':
            keys[frame] = tuple(matrix.to_translation())
        else:
            rotation = matrix.to_quaternion().normalized()
            if previous_rotation is not None:
                rotation.make_compatible(previous_rotation)
            keys[frame] = (rotation.x, rotation.y, rotation.z, rotation.w)
            previous_rotation = rotation
    return keys
