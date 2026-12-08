import bpy
import math
import os
import re
import struct

from pathlib import Path

from . import dsts_formats
from .. import data


# The native codec uses legacy names for the three emission parameters.
EMISSIVE_COLOR_ID = 301
EMISSIVE_STRENGTH_ID = 302
EMISSIVE_TEXTURE_ID = 303
DIFFUSE_COLOR_ID = 25
ALPHA_TEST_ID = 123
GL_GREATER = 0x0204


def connect_emission(group, shader, texture, tint, strength):
    color = texture.outputs["Color"]
    if tint is not None:
        multiply = group.nodes.new("ShaderNodeMixRGB")
        multiply.label = "Emission Tint"
        multiply.blend_type = 'MULTIPLY'
        multiply.inputs[0].default_value = 1.0
        multiply.inputs[2].default_value = (*tint, 1.0)
        group.links.new(color, multiply.inputs[1])
        color = multiply.outputs["Color"]
    group.links.new(color, shader.inputs["Emission Color"])
    shader.inputs["Emission Strength"].default_value = 1.0 if strength is None else strength


def connect_alpha_cutout(group, shader, texture, cutoff, opacity):
    alpha = texture.outputs["Alpha"]
    if opacity != 1.0:
        multiply = group.nodes.new("ShaderNodeMath")
        multiply.label = "Diffuse Opacity"
        multiply.operation = 'MULTIPLY'
        multiply.inputs[1].default_value = opacity
        group.links.new(alpha, multiply.inputs[0])
        alpha = multiply.outputs["Value"]

    compare = group.nodes.new("ShaderNodeMath")
    compare.label = "Diffuse Alpha Cutoff"
    compare.operation = 'GREATER_THAN'
    compare.inputs[1].default_value = cutoff
    group.links.new(alpha, compare.inputs[0])
    group.links.new(compare.outputs["Value"], shader.inputs["Alpha"])


def layout_columns(node_groups, column_map, x_step=300, y_step=-220):
    """
    Automatically lays out nodes inside a node tree in vertical columns.
    """
    for col_name, nodes in node_groups.items():
        if not nodes:
            continue

        x = column_map[col_name] * x_step
        y = 0

        for n in nodes:
            n.location = (x, y)
            y += y_step

def get_collection_eye_offset_group(collection):
    """
    Creates or retrieves a node group associated with a specific collection.
    Each collection gets its own unique eye offset node group.
    """
    if not collection.get("eye_offset_group_name"):
        # Create a new node group
        group_name = f"{collection.name}_Eye_Offset"
        group = bpy.data.node_groups.new(group_name, 'ShaderNodeTree')

        nodes = group.nodes
        links = group.links

        # Value node for offset
        input_val = nodes.new("ShaderNodeValue")
        input_val.label = "COLLECTION Y OFFSET"
        input_val.location = (-200, 0)
        input_val.outputs[0].default_value = 0.0

        input_val_2 = nodes.new("ShaderNodeValue")
        input_val_2.label = "COLLECTION X OFFSET"
        input_val_2.location = (-200, 200)
        input_val_2.outputs[0].default_value = 0.0

        # Output node
        group_out = nodes.new("NodeGroupOutput")
        group_out.location = (200, 0)

        # Create output socket
        group.interface.new_socket(
            name="Offset Value",
            in_out='OUTPUT',
            socket_type='NodeSocketFloat'
        )

        group.interface.new_socket(
            name="Offset Value X",
            in_out='OUTPUT',
            socket_type='NodeSocketFloat'
        )

        # Connect Value node to output
        links.new(input_val.outputs[0], group_out.inputs[0])
        links.new(input_val_2.outputs[0], group_out.inputs[1])

        # Save reference in collection custom property
        collection["eye_offset_group_name"] = group.name
    else:
        group_name = collection["eye_offset_group_name"]
        group = bpy.data.node_groups.get(group_name)
        if group is None:
            # If the group was deleted, recreate
            del collection["eye_offset_group_name"]
            return get_collection_eye_offset_group(collection)

    return group

def find_texture_file(tex_folder, tex_name):
    """
    Search for a texture file with the given name in the folder.
    Supports .img, .dds, and .png extensions.
    Returns the full path if found, or None if not found.
    """
    # Supported extensions in order of preference
    extensions = ['.img', '.dds', '.png', '.IMG', '.DDS', '.PNG']
    
    for ext in extensions:
        tex_path = os.path.join(tex_folder, tex_name + ext)
        if os.path.exists(tex_path):
            return tex_path
    
    return None


def get_image(tex_path, fallback_size=(1024, 1024), *, channel_packed=False):
    tex_path = bpy.path.abspath(tex_path)

    # Opacity textures sharing the file need their own alpha interpretation.
    packed_source = None
    for img in bpy.data.images:
        if bpy.path.abspath(img.filepath) != tex_path:
            continue
        if (img.alpha_mode == 'CHANNEL_PACKED') == channel_packed:
            return img
        if img.packed_file is not None:
            packed_source = img

    if packed_source is not None:
        img = packed_source.copy()
    elif os.path.exists(tex_path):
        img = bpy.data.images.load(tex_path, check_existing=False)
    else:
        name = os.path.basename(tex_path) or tex_path
        img = bpy.data.images.new(name=name, width=fallback_size[0], height=fallback_size[1])
        img.filepath = tex_path

    if channel_packed:
        img.alpha_mode = 'CHANNEL_PACKED'
    elif img.alpha_mode == 'CHANNEL_PACKED':
        img.alpha_mode = 'STRAIGHT'

    return img


def texture_export_name(image):
    name = image.name
    filename = Path(image.filepath).name
    # Blender suffixes the second datablock when two roles use the same file.
    if filename and re.sub(r"\.[0-9]{3,}$", "", name) == filename:
        name = filename
    return Path(name).stem

def resolve_material(collection, mat, mat_data, tex_folder):

    mat.use_nodes = True
    mat.blend_method = 'BLEND'
    tree = mat.node_tree
    nodes = tree.nodes
    links = tree.links

    nodes.clear()

    # ---------------------------------------------------------------------
    # Create the main material group structure
    # ---------------------------------------------------------------------
    group = bpy.data.node_groups.new("DSTS_Data-"+mat.name, 'ShaderNodeTree')

    # Access nodes/links inside the group *immediately*
    g_nodes = group.nodes
    g_links = group.links

    # Group input/output
    group_in  = g_nodes.new("NodeGroupInput")
    group_out = g_nodes.new("NodeGroupOutput")

    # Create group output socket
    group.interface.new_socket(
        name="Shader",
        in_out='OUTPUT',
        socket_type='NodeSocketShader'
    )

    # ---------------------------------------------------------------------
    # Create Principled BSDF inside group
    # ---------------------------------------------------------------------
    principled = g_nodes.new("ShaderNodeBsdfPrincipled")
    hide_preview = any(name in mat_data.name for name in ("eye_", "MTR_line"))
    if hide_preview:
        #no idea how to render these, just hide for now
        principled.inputs['Alpha'].default_value = 0.0

    g_links.new(principled.outputs["BSDF"], group_out.inputs["Shader"])

    # DSTS shader data node
    shader_data_node = g_nodes.new(type="DSTS_ShaderData")

    for i, shader_name in enumerate((m.name for m in mat_data.shaders)):
        shader_data_node.shader_strings[i].value = shader_name

    # ---------------------------------------------------------------------
    # Texture handling inside the group
    # ---------------------------------------------------------------------
    is_eye = re.match(".*_f[0-9]{2}(\.[0-9]{3})?$", mat_data.name)

    normal_node = g_nodes.new("ShaderNodeNormalMap")
    normal_node.space = 'TANGENT'

    g_links.new(normal_node.outputs["Normal"], principled.inputs["Normal"])

    # Variables to hold UV logic
    final_eye_vector = None
    
    # Logic to process the offset
    offset_combiner = None
    offset_math = None
    global_offset_node = None

    if is_eye:
        eye_uv = g_nodes.new("ShaderNodeUVMap")
        eye_uv.uv_map = "uv3"

        # --- GLOBAL OFFSET LOGIC ---
        # 1. Add the Shared Global Group Node
        global_offset_node = g_nodes.new("ShaderNodeGroup")
        global_offset_node.node_tree = get_collection_eye_offset_group(collection)
        global_offset_node.label = "Global Offset Control"

        # 2. Create Combine XYZ (Input Y)
        offset_combiner = g_nodes.new("ShaderNodeCombineXYZ")
        
        # 3. Create Vector Math (Add)
        offset_math = g_nodes.new("ShaderNodeVectorMath")
        offset_math.operation = 'ADD'

        # 4. Link Global Node -> Combine XYZ (Y axis)
        g_links.new(global_offset_node.outputs[1], offset_combiner.inputs["X"])
        g_links.new(global_offset_node.outputs[0], offset_combiner.inputs["Y"])
        
        # 5. Link UV -> Math A
        g_links.new(eye_uv.outputs["UV"], offset_math.inputs[0])
        
        # 6. Link Combine XYZ -> Math B
        g_links.new(offset_combiner.outputs["Vector"], offset_math.inputs[1])

        # Store final vector for textures
        final_eye_vector = offset_math.outputs["Vector"]
        # ---------------------------

        overlay_eye_1 = g_nodes.new("ShaderNodeMixRGB")
        overlay_eye_alpha = g_nodes.new("ShaderNodeMath")
        overlay_eye_2 = g_nodes.new("ShaderNodeMixRGB")
        overlay_eye_normal = g_nodes.new("ShaderNodeMixRGB")

        overlay_eye_alpha.operation = "MAXIMUM"

        g_links.new(overlay_eye_1.outputs["Color"], overlay_eye_2.inputs["Color2"])
        g_links.new(overlay_eye_alpha.outputs["Value"], overlay_eye_2.inputs["Fac"])
        g_links.new(overlay_eye_2.outputs["Color"], principled.inputs["Base Color"])
        g_links.new(overlay_eye_normal.outputs["Color"], normal_node.inputs["Color"])

    diffuse_texture = None
    diffuse_opacity = 1.0
    emission_texture = None
    emission_tint = None
    emission_strength = None

    for uniform in mat_data.uniforms:
        if uniform.uniform_type == "texture":

            # Search for texture file with supported extensions (.img, .dds, .png)
            tex_path = find_texture_file(tex_folder, uniform.value)
            if tex_path is None:
                # Fallback to .img path for placeholder creation
                tex_path = os.path.join(tex_folder, uniform.value + ".img")

            tex_node = g_nodes.new("ShaderNodeTexImage")
            tex_node["unknown_0xC"] = uniform.unknown_0xC
            packed_mask = uniform.parameter_name == "OverlayMaskSampler"
            tex_node.image = get_image(tex_path, channel_packed=packed_mask)
            tex_node.label = "DSTS-" + uniform.parameter_name

            if uniform.parameter_name == "DiffuseColor":
                diffuse_texture = tex_node
                tex_node.image.colorspace_settings.name = 'sRGB'
                if is_eye:
                    g_links.new(tex_node.outputs["Color"], overlay_eye_2.inputs["Color1"])
                else:
                    g_links.new(tex_node.outputs["Color"], principled.inputs["Base Color"])

            if packed_mask:
                tex_node.image.colorspace_settings.name = 'sRGB'

                invert_node = g_nodes.new("ShaderNodeInvert")
                sep_node = g_nodes.new("ShaderNodeSeparateColor")

                g_links.new(tex_node.outputs["Color"], sep_node.inputs["Color"])
                g_links.new(sep_node.outputs["Red"], invert_node.inputs["Color"])

                g_links.new(sep_node.outputs["Green"], principled.inputs["Metallic"])
                g_links.new(invert_node.outputs["Color"], principled.inputs["Roughness"])

            if uniform.parameter_id == EMISSIVE_TEXTURE_ID:
                tex_node.image.colorspace_settings.name = 'sRGB'
                emission_texture = tex_node

            elif uniform.parameter_name == "OverlayNormalSampler" and is_eye:
                tex_node.image.colorspace_settings.name = 'sRGB'
                # Connect Offset Vector
                g_links.new(final_eye_vector, tex_node.inputs["Vector"])
                g_links.new(tex_node.outputs["Color"], overlay_eye_1.inputs["Color1"])
                g_links.new(tex_node.outputs["Alpha"], overlay_eye_alpha.inputs[0])

            elif uniform.parameter_name == "OverlayColorSampler3" and is_eye:
                tex_node.image.colorspace_settings.name = 'sRGB'
                # Connect Offset Vector
                g_links.new(final_eye_vector, tex_node.inputs["Vector"])
                g_links.new(tex_node.outputs["Color"], overlay_eye_1.inputs["Color2"])
                g_links.new(tex_node.outputs["Alpha"], overlay_eye_1.inputs["Fac"])
                g_links.new(tex_node.outputs["Alpha"], overlay_eye_alpha.inputs[1])

            elif uniform.parameter_name == "Bumpiness":
                tex_node.image.colorspace_settings.name = 'Non-Color'
                if is_eye:
                    g_links.new(tex_node.outputs["Color"], overlay_eye_normal.inputs["Color1"])
                else:
                    g_links.new(tex_node.outputs["Color"], normal_node.inputs["Color"])

            elif uniform.parameter_name == "OverlayNormalSampler3" and is_eye:
                tex_node.image.colorspace_settings.name = 'Non-Color'
                # Connect Offset Vector
                g_links.new(final_eye_vector, tex_node.inputs["Vector"])
                g_links.new(tex_node.outputs["Color"], overlay_eye_normal.inputs["Color2"])
                g_links.new(tex_node.outputs["Alpha"], overlay_eye_normal.inputs["Fac"])

        elif uniform.uniform_type == "float":
            values = tuple(float(value) for value in uniform.value)
            if uniform.parameter_id == EMISSIVE_COLOR_ID and len(values) == 3:
                if all(math.isfinite(value) and value >= 0.0 for value in values):
                    emission_tint = values
            elif uniform.parameter_id == EMISSIVE_STRENGTH_ID and len(values) == 1:
                if math.isfinite(values[0]) and values[0] >= 0.0:
                    emission_strength = values[0]
            elif uniform.parameter_id == DIFFUSE_COLOR_ID and len(values) == 4:
                if 0.0 <= values[3] <= 1.0:
                    diffuse_opacity = values[3]

            float_node = g_nodes.new(type="DSTS_ShaderFloatUniform")

            float_node.label = "DSTS-" + uniform.parameter_name
            base_width = 30
            char_width = 8
            float_node.width = base_width + len(float_node.label) * char_width

            for value in values:
                val = float_node.values.add()
                val.value = value


    # Fallback for base color
    if diffuse_texture is None:
        attr_node = g_nodes.new("ShaderNodeAttribute")
        attr_node.attribute_name = "Color"
        g_links.new(attr_node.outputs["Color"], principled.inputs["Base Color"])

    alpha_cutoff = None
    for setting in mat_data.settings:
        payload = bytes(setting.value)
        if setting.parameter_id == ALPHA_TEST_ID and len(payload) == 16:
            comparison, threshold = struct.unpack_from("<If", payload)
            if comparison == GL_GREATER and 0.0 <= threshold <= 1.0:
                alpha_cutoff = threshold

        setting_node = g_nodes.new(type="DSTS_ShaderSetting")
        setting_node.label = "DSTS-" + setting.parameter_name
        setting_node.width = 30 + len(setting_node.label) * 8
        setting_node["unknown_0x12"] = setting.unknown_0x12
        for value in payload:
            setting_node.values.add().value = value

    if emission_texture is not None:
        connect_emission(group, principled, emission_texture, emission_tint, emission_strength)
        # The native alpha setting also appears on opaque materials. Apply it to
        # textured effects with authored emission and a separate diffuse atlas.
        if (diffuse_texture is not None and alpha_cutoff is not None and emission_tint is not None
                and emission_strength is not None and not hide_preview and not is_eye):
            mat.surface_render_method = 'DITHERED'
            connect_alpha_cutout(group, principled, diffuse_texture, alpha_cutoff, diffuse_opacity)

    # ------------------------------------------------------------
    # Organize nodes into columns
    # ------------------------------------------------------------
    columns = {
        "shader_data": [],
        "shader_data_2": [],
        "textures": [],
        "utility": [],
        "shader": [],
        "output": []
    }

    # Categorize nodes
    for n in g_nodes:
        if isinstance(n, (data.material_nodes.ShaderDataNode,
                          data.material_nodes.ShaderFloatUniform)):
            columns["shader_data"].append(n)
        elif isinstance(n, data.material_nodes.ShaderSetting):
            columns["shader_data_2"].append(n)
        elif isinstance(n, bpy.types.NodeGroupOutput):
            columns["output"].append(n)
        elif isinstance(n, bpy.types.ShaderNodeTexImage):
            columns["textures"].append(n)
        elif isinstance(n, bpy.types.ShaderNodeBsdfPrincipled):
            columns["shader"].append(n)
        elif isinstance(n, (bpy.types.ShaderNodeNormalMap,
                            bpy.types.ShaderNodeMixRGB,
                            bpy.types.ShaderNodeMath,
                            bpy.types.ShaderNodeUVMap,
                            bpy.types.ShaderNodeCombineXYZ,
                            bpy.types.ShaderNodeVectorMath,
                            bpy.types.ShaderNodeAttribute,
                            bpy.types.ShaderNodeInvert,
                            bpy.types.ShaderNodeSeparateColor)):
            columns["utility"].append(n)
        elif isinstance(n, bpy.types.ShaderNodeGroup) and n.node_tree.name == f"{collection.name}_Eye_Offset":
            columns["shader_data_2"].append(n)

    # Define X-column indices
    column_map = {
        "shader_data": -1,
        "shader_data_2": 0,
        "textures": 1,
        "utility": 2,
        "shader": 3,
        "output": 4
    }

    # Apply layout
    layout_columns(columns, column_map)

    # ---------------------------------------------------------------------
    # Instantiate the group in the material tree
    # ---------------------------------------------------------------------
    group_node = nodes.new("ShaderNodeGroup")
    group_node.node_tree = group
    group_node.location = (0, 0)
    
    name = group_node.node_tree.name
    base_width = 60
    char_width = 8
    group_node.width = base_width + len(name) * char_width

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)

    mat['DSTS_unknown_0x314'] = mat_data.unknown_0x314
    mat['DSTS_unknown_0x318'] = mat_data.unknown_0x318
    mat['DSTS_unknown_0x31C'] = mat_data.unknown_0x31C
    mat['DSTS_unknown_0x324'] = mat_data.unknown_0x324
    mat['DSTS_unknown_0x326'] = mat_data.unknown_0x326

    links.new(group_node.outputs["Shader"], output.inputs["Surface"])

def get_shader_data(mat):
    for group in mat.node_tree.nodes:
        if group.type == "GROUP" and group.node_tree and group.node_tree.name.startswith("DSTS_Data-"):
            for node in group.node_tree.nodes:
                if isinstance(node, data.material_nodes.ShaderDataNode):
                    return node
    raise ValueError(f"Material '{mat.name}' is missing DSTS shader data.")


def export_material(mat):
    mat_out = dsts_formats.Material()
    shader_data = get_shader_data(mat)

    for node in shader_data.id_data.nodes:
        if type(node) == data.material_nodes.ShaderDataNode:
            for i in range(14):
                mat_out.shaders[i].name = node.shader_strings[i].value
        elif type(node) == bpy.types.ShaderNodeTexImage and node.label.startswith("DSTS-"):
            uniform = dsts_formats.ShaderUniform()
            uniform.parameter_name = node.label[5:]
            uniform.value = texture_export_name(node.image)
            uniform.unknown_0xC = node['unknown_0xC']

            mat_out.uniforms.append(uniform)
        elif type(node) == data.material_nodes.ShaderFloatUniform and node.label.startswith("DSTS-"):
            uniform = dsts_formats.ShaderUniform()
            uniform.parameter_name = node.label[5:]
            uniform.value = [v.value for v in node.values]

            mat_out.uniforms.append(uniform)
        elif type(node) == data.material_nodes.ShaderSetting and node.label.startswith("DSTS-"):
            setting = dsts_formats.ShaderSetting()
            setting.parameter_name = node.label[5:]
            setting.value = bytes([v.value for v in node.values])
            setting.unknown_0x12 = node["unknown_0x12"]

            mat_out.settings.append(setting)

    mat_out.name = mat.name

    mat_out.unknown_0x314 = mat['DSTS_unknown_0x314']
    mat_out.unknown_0x318 = mat['DSTS_unknown_0x318']
    mat_out.unknown_0x31C = mat['DSTS_unknown_0x31C']
    mat_out.unknown_0x324 = mat['DSTS_unknown_0x324']
    mat_out.unknown_0x326 = mat['DSTS_unknown_0x326']

    return mat_out
