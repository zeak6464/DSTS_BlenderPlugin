"""Run with Blender 4.5 LTS on 64-bit Windows.

blender --background --factory-startup --python-exit-code 1 --python tests/mesh_export_seams.py
"""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy
from mathutils import Matrix
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import DSTS_Unified
from DSTS_Unified.src import dsts_formats, material


def model_collection(directory):
    collection = bpy.data.collections.new('Mesh export fixture')
    bpy.context.scene.collection.children.link(collection)
    collection['unknown_0x10'] = 0
    collection['unknown_0x30'] = 5
    collection['unknown_0x34'] = 0
    collection['CLUT'] = ''

    armature = bpy.data.armatures.new('Rig')
    rig = bpy.data.objects.new(armature.name, armature)
    collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    root = armature.edit_bones.new('root')
    root.tail = (0.0, 1.0, 0.0)
    tip = armature.edit_bones.new('tip')
    tip.head = root.tail
    tip.tail = (0.0, 2.0, 0.0)
    tip.parent = root
    bpy.ops.object.mode_set(mode='OBJECT')

    native_material = dsts_formats.Material()
    native_material.name = 'Test material'
    blender_material = bpy.data.materials.new(native_material.name)
    material.resolve_material(collection, blender_material, native_material, str(directory))
    group_tree = next(node.node_tree for node in blender_material.node_tree.nodes if node.type == 'GROUP')
    shader_data = next(node for node in group_tree.nodes if node.bl_idname == 'DSTS_ShaderData')
    shader_data.bytes_per_vertex = 56
    for atype, dtype, count, offset in (
        ('position', 'float', 3, 0),
        ('normal', 'float16', 3, 12),
        ('tangent', 'float16', 4, 20),
        ('uv1', 'float', 2, 28),
        ('uv2', 'float', 2, 36),
        ('color', 'uByte', 4, 44),
        ('index', 'uByte', 2, 48),
        ('weight', 'float16', 2, 52),
    ):
        attribute = shader_data.attributes.add()
        attribute.atype, attribute.dtype, attribute.count, attribute.offset = atype, dtype, count, offset
    return collection, blender_material


def make_mesh(collection, blender_material, name, positions, faces, *, loose_vertex=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(positions, [], faces)
    mesh.materials.append(blender_material)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)

    root = obj.vertex_groups.new(name='root')
    root.add([index for index in range(1, len(positions)) if index != loose_vertex], 1.0, 'REPLACE')
    root.add([0], 0.25, 'REPLACE')
    tip = obj.vertex_groups.new(name='tip')
    tip.add([0], 0.75, 'REPLACE')
    if loose_vertex is not None:
        tip.add([loose_vertex], 1.0, 'REPLACE')

    mesh.uv_layers.new(name='uv1')
    mesh.uv_layers.new(name='uv2')
    mesh.color_attributes.new(name='Color', type='FLOAT_COLOR', domain='CORNER')
    primary = mesh.uv_layers['uv1']
    secondary = mesh.uv_layers['uv2']
    colors = mesh.color_attributes['Color']
    for loop in mesh.loops:
        x, y, _ = positions[loop.vertex_index]
        uv = (0.5 + x / 8, 0.5 + y / 8)
        primary.data[loop.index].uv = uv
        secondary.data[loop.index].uv = uv
        colors.data[loop.index].color = (1.0, 0.0, 0.0, 1.0)
    mesh.polygons.foreach_set('use_smooth', [True] * len(faces))
    mesh.normals_split_custom_set([(0, 0, 1)] * len(mesh.loops))
    mesh.calc_loop_triangles()
    return mesh


def exported_weights(exported, vertex):
    return {
        exported.matrix_palette[int(index)].name: float(weight)
        for index, weight in zip(vertex.index, vertex.weight)
        if weight > 0.0
    }


def check_triangle_corners(mesh, exported):
    axes = Matrix.Rotation(-np.pi / 2, 3, 'X')
    indices = np.asarray(exported.get_indices()).reshape(-1, 3)
    assert len(indices) == len(mesh.loop_triangles)
    referenced = set()
    for source_triangle, exported_triangle in zip(mesh.loop_triangles, indices):
        for loop_index, game_index in zip(source_triangle.loops, exported_triangle):
            index = int(game_index)
            vertex = exported.vertices[index]
            referenced.add(index)
            source_index = mesh.loops[loop_index].vertex_index
            np.testing.assert_allclose(vertex.position[:3], axes @ mesh.vertices[source_index].co, atol=1e-5)
            np.testing.assert_allclose(vertex.normal[:3], axes @ mesh.corner_normals[loop_index].vector, atol=2e-3)
            np.testing.assert_allclose(vertex.uv1, mesh.uv_layers['uv1'].data[loop_index].uv, atol=1e-5)
            np.testing.assert_allclose(vertex.uv2, mesh.uv_layers['uv2'].data[loop_index].uv, atol=1e-5)
            loop_color = mesh.color_attributes['Color'].data[loop_index].color
            np.testing.assert_array_equal(vertex.color, [round(x * 255) for x in loop_color])
            assert np.isclose(np.linalg.norm(vertex.tangent[:3]), 1.0, atol=2e-3)
            assert exported_weights(exported, vertex) == (
                {'root': 0.25, 'tip': 0.75} if source_index == 0 else {'root': 1.0}
            )
    return indices, referenced


def check_export(directory):
    collection, blender_material = model_collection(directory)
    seam_mesh = make_mesh(
        collection, blender_material, 'Split corners',
        [(0, 0, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0), (4, 3, 2)],
        [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 1)], loose_vertex=5,
    )
    # Independently change the UV, color, and normal on three different corners of vertex 0.
    seam_mesh.uv_layers['uv2'].data[3].uv = (0.75, 0.5)
    seam_mesh.color_attributes['Color'].data[6].color = (0.0, 0.0, 1.0, 1.0)
    normals = [(0, 0, 1)] * len(seam_mesh.loops)
    normals[9] = (0.6, 0, 0.8)
    seam_mesh.normals_split_custom_set(normals)

    ngon = make_mesh(
        collection, blender_material, 'Six-sided face',
        [(0, 0, 0), (2, 0, 0), (3, 1, 0), (2, 2, 0), (0, 2, 0), (-1, 1, 0)],
        [(0, 1, 2, 3, 4, 5)],
    )

    filepath = directory / 'mesh_seams.geom'
    assert bpy.ops.export_scene.dsts_geom(
        filepath=str(filepath), collection_name=collection.name, export_textures=False,
    ) == {'FINISHED'}
    exported = dsts_formats.Geom.from_file(str(filepath))
    seam = next(mesh for mesh in exported.meshes if mesh.name == seam_mesh.name)
    triangles, referenced = check_triangle_corners(seam_mesh, seam)
    assert len(set(triangles[:, 0])) == 4, triangles

    loose, = set(range(len(seam.vertices))) - referenced
    np.testing.assert_allclose(seam.vertices[loose].position[:3], (4, 2, -3), atol=1e-5)
    assert exported_weights(seam, seam.vertices[loose]) == {'tip': 1.0}

    exported_ngon = next(mesh for mesh in exported.meshes if mesh.name == ngon.name)
    ngon_indices, _ = check_triangle_corners(ngon, exported_ngon)
    assert len(ngon_indices) == 4
    np.testing.assert_array_equal(ngon_indices, [tuple(triangle.vertices) for triangle in ngon.loop_triangles])
    assert len(exported_ngon.vertices) == len(ngon.vertices)


DSTS_Unified.register()
try:
    with TemporaryDirectory() as temporary:
        check_export(Path(temporary))
finally:
    DSTS_Unified.unregister()
print('DSTS mesh corner attributes, skin weights, loose vertices, and n-gon export passed')
