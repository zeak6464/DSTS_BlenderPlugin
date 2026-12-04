"""Run with Blender 4.5 on 64-bit Windows from the repository root.

blender --background --factory-startup --python-exit-code 1 --python tests/weapon_attachment.py
"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy
from mathutils import Matrix, Quaternion, Vector
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import DSTS_Unified
from DSTS_Unified.src import dsts_formats


def bone(name, *, position=(0, 0, 0), quaternion=(0, 0, 0, 1), scale=(1, 1, 1), parent=None, geometry=False):
    result = dsts_formats.Bone()
    result.name = name
    result.transform.position = (*position, 0)
    result.transform.quaternion = quaternion
    result.transform.scale = (*scale, 1)
    result.parent = parent
    result.is_geometry = geometry
    return result


def make_mesh(name, *, material, attachment, flags=False):
    mesh = dsts_formats.Mesh()
    mesh.name = name
    mesh.material = material
    mesh.matrix_palette = [attachment]
    mesh.primitive = 1
    mesh.indices = [0, 1, 2]
    mesh.flag_0 = True
    mesh.flag_1 = False
    mesh.flag_2 = flags
    mesh.flag_3 = False
    mesh.flag_4 = False
    mesh.flag_5 = False
    mesh.flag_6 = False
    mesh.flag_7 = False
    mesh.set_vertex_count(3)
    mesh.set_position(np.array([(1, 0, 0), (0, 1, 0), (0, 0, 0)], dtype=np.float32))
    mesh.set_normal(np.array([(0, 0, 1)] * 3, dtype=np.float16))
    attributes, stride, _ = mesh.pack_vertices()
    mesh.mesh_attributes = attributes
    mesh.bytes_per_vertex = stride
    mesh.set_index(np.zeros((3, 1), dtype=np.uint8))
    mesh.set_weight(np.ones((3, 1), dtype=np.float16))
    return mesh


def evaluated_world(mesh):
    obj = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return tuple(obj.matrix_world @ vert.co for vert in obj.data.vertices)


def close(points, expected):
    assert len(points) == len(expected)
    for actual, wanted in zip(points, expected):
        assert (actual - wanted).length < 1e-5, (tuple(actual), tuple(wanted))


DSTS_Unified.register()
native = dsts_formats.Geom()
native.unknown_0x30 = 5
root = bone('root', position=(0, 2, 0))
rotation = Quaternion((0, 0, 1), 1.0)
attachment = bone('helper', position=(1, 0, 0), quaternion=(rotation.x, rotation.y, rotation.z, rotation.w),
                  scale=(1, 2, 1), parent=root, geometry=True)
native.skeleton.bones.append(root)
native.skeleton.bones.append(attachment)
material = dsts_formats.Material()
material.name = 'synthetic_material'
native.materials.append(material)
native.meshes.append(make_mesh('body', material=material, attachment=root))
native.meshes.append(make_mesh('shared_joint', material=material, attachment=root, flags=True))
native.meshes.append(make_mesh('attachment', material=material, attachment=attachment, flags=True))

with TemporaryDirectory() as directory:
    path = Path(directory) / 'synthetic.geom'
    print('Serializing geometry fixture', flush=True)
    native.to_file(str(path))
    print('Importing geometry fixture', flush=True)
    assert bpy.ops.import_scene.dsts_geom(filepath=str(path)) == {'FINISHED'}
    collection = bpy.data.collections['Geom']
    rig = next(obj for obj in collection.objects if obj.type == 'ARMATURE')
    body = collection.objects['body']
    weapon = collection.objects['attachment']
    assert rig.data.bones['helper']['DSTS_geometry']
    assert not rig.data.bones['root']['DSTS_geometry']
    assert all(abs(weapon.vertex_groups['helper'].weight(index) - 1.0) < 1e-5 for index in range(3))

    base = [Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 0))]
    axes = Matrix.Rotation(np.pi / 2, 4, 'X')
    bind = Matrix.LocRotScale(Vector((1, 2, 0)), rotation, Vector((1, 2, 1)))
    close(evaluated_world(body), [axes @ point for point in base])
    close(evaluated_world(collection.objects['shared_joint']), [axes @ point for point in base])
    close(evaluated_world(weapon), [axes @ bind @ point for point in base])

    # The attachment transform must survive saving the imported model as a .blend.
    blend_path = Path(directory) / 'imported.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    collection = bpy.data.collections['Geom']
    rig = next(obj for obj in collection.objects if obj.type == 'ARMATURE')
    body = collection.objects['body']
    weapon = collection.objects['attachment']
    close(evaluated_world(weapon), [axes @ bind @ point for point in base])

    pose = rig.pose.bones['helper']
    pose.location.x = 0.5
    pose.rotation_quaternion = Quaternion((1, 0, 0), 0.4)
    bpy.context.view_layer.update()
    posed = pose.matrix @ pose.bone.matrix_local.inverted() @ axes @ bind
    close(evaluated_world(weapon), [posed @ point for point in base])
    close(evaluated_world(body), [axes @ point for point in base])

    exported_path = Path(directory) / 'exported.geom'
    assert bpy.ops.export_scene.dsts_geom(
        filepath=str(exported_path), collection_name=collection.name, export_textures=False,
    ) == {'FINISHED'}
    exported = dsts_formats.Geom.from_file(str(exported_path))
    exported_weapon = next(mesh for mesh in exported.meshes if mesh.name == 'attachment')
    close([Vector(vertex.position[:3]) for vertex in exported_weapon.vertices], base)

DSTS_Unified.unregister()
print('WEAPON NATIVE ATTACHMENT SMOKE PASSED')
