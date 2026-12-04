import bpy
import os
import re
import base64
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    from . import dsts_formats
except ImportError as error:
    raise ImportError(
        "The DSTS model codec could not load. Model import and export require "
        "64-bit Windows Blender 4.5 LTS (Python 3.11)."
    ) from error

from . import skeleton
from . import mesh
from . import material
from . import utils
from .nlst import write_nlst
from .. import data
from .anim.nla import import_animation

def import_geom(context, filepath, images_folder=None):
    if not Path(filepath).is_file():
        raise FileNotFoundError(f"Model file does not exist: {filepath}")

    error_state_old = dsts_formats.get_throw_errors()
    error_list_old = dsts_formats.get_error_list()
    try:
        dsts_formats.set_throw_errors(False)
        dsts_formats.set_error_list([])
        geom = dsts_formats.Geom.from_file(filepath)
        new_collection, armature_obj = _build_geom_collection(context, filepath, geom, images_folder)
        error_list = dsts_formats.get_error_list()
    finally:
        dsts_formats.set_throw_errors(error_state_old)
        dsts_formats.set_error_list(error_list_old)

    benign_warnings = ("float channels", "ibpm does not match", "light data", "camera data")
    errors = [error for error in error_list if not any(warning in error.lower() for warning in benign_warnings)]
    if errors:
        messages = "\n\n".join(errors)
        if bpy.app.background:
            print(f"[DSTS] Model import warnings:\n{messages}")
        else:
            bpy.ops.wm.show_errors_window('INVOKE_DEFAULT', errors=messages)

    import_animations_for_geom(filepath, armature_obj)
    return new_collection


def _build_geom_collection(context, filepath, geom, images_folder):
    new_collection = bpy.data.collections.new(name="Geom")
    context.scene.collection.children.link(new_collection)

    new_collection["unknown_0x10"] = geom.unknown_0x10
    new_collection["unknown_0x30"] = geom.unknown_0x30
    new_collection["unknown_0x34"] = geom.unknown_0x34

    new_collection["CLUT"] = base64.b64encode(bytes(geom.clut)).decode("ascii")

    # Import Skeleton
    armature_obj, bone_name_map = skeleton.import_skeleton(geom.skeleton, new_collection, utils.unflop)

    # Import Materials
    blender_materials = {}
    # Use custom images folder if provided, otherwise default to geom_folder/images
    if images_folder:
        base_path = images_folder.rstrip(os.sep)
    else:
        base_path = str(Path(filepath).parent) + os.sep + "images"
    
    for mat_data in geom.materials:
        mat = bpy.data.materials.new(name=mat_data.name)
        # Fix name collision handled by Blender
        mat_data.name = mat.name 
        material.resolve_material(new_collection, mat, mat_data, base_path)
        blender_materials[mat_data.name] = mat

    # Import Objects (Optimized)
    for mesh_obj in geom.meshes:
        # The new function handles mesh build, obj creation, linking, materials, and weights
        mesh.import_mesh_object(
            mesh_obj, 
            armature_obj, 
            blender_materials, 
            new_collection,
            bone_name_map=bone_name_map
        )
        #handle material vertex buffer layout
        mat = blender_materials[mesh_obj.material.name]
        attr_list = [
            {"count": attr.count, "offset": attr.offset, "atype": attr.atype, "dtype": attr.dtype}
            for attr in mesh_obj.mesh_attributes
        ]
        g_node = next(n for n in mat.node_tree.nodes if n.type == "GROUP" and n.node_tree.name.startswith(f"DSTS_Data-{mat.name}") )
        data_node = next(n for n in g_node.node_tree.nodes if type(n) == data.material_nodes.ShaderDataNode)
        if len(data_node.attributes) == 0:
            data_node.bytes_per_vertex = mesh_obj.bytes_per_vertex
            for attr in attr_list:
                at = data_node.attributes.add()
                at.count, at.offset, at.atype, at.dtype = attr.values()


    return new_collection, armature_obj


def import_animations_for_geom(geom_filepath, armature_obj):
    """Automatically import .anim files that match the geom file."""
    if not armature_obj:
        return

    geom_path = Path(geom_filepath)
    stem = os.path.normcase(geom_path.stem)
    candidates = []
    for path in geom_path.parent.iterdir():
        name = os.path.normcase(path.stem)
        if path.suffix.lower() == ".anim" and (name == stem or name.startswith(stem + "_")) and path.is_file():
            candidates.append(path)

    for path in sorted(candidates, key=lambda path: (os.path.normcase(path.stem) != stem, path.name)):
        try:
            import_animation(path, armature_obj)
        except Exception as error:
            print(f"[DSTS] Warning: could not import {path}: {error}")


def export_geom(collection):
    armatures = [obj for obj in collection.objects if obj.type == "ARMATURE"]
    if not armatures:
        raise ValueError(f"Collection '{collection.name}' needs an armature to export a DSTS model.")

    model_properties = ("unknown_0x10", "unknown_0x30", "unknown_0x34", "CLUT")
    missing = [name for name in model_properties if name not in collection]
    if missing:
        raise ValueError(f"Collection '{collection.name}' is missing DSTS model data ({', '.join(missing)}).")

    mesh_objects = [obj for obj in collection.objects if obj.type == "MESH"]
    for obj in mesh_objects:
        if not obj.data.materials or not obj.data.materials[0]:
            raise ValueError(f"Assign a DSTS material to the first material slot of mesh '{obj.name}'.")

    geom = dsts_formats.Geom()

    geom.unknown_0x10 = collection["unknown_0x10"]
    geom.unknown_0x30 = collection["unknown_0x30"]
    geom.unknown_0x34 = collection["unknown_0x34"]

    try:
        geom.clut = base64.b64decode(collection["CLUT"], validate=True)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Collection '{collection.name}' has invalid DSTS color lookup data (CLUT).") from error

    geom.skeleton = skeleton.export_skeleton(armatures[0])

    name_to_mat = {}
    for mat in dict.fromkeys(obj.data.materials[0] for obj in mesh_objects):
        try:
            mat_data = material.export_material(mat)
        except (AttributeError, KeyError, StopIteration) as error:
            raise ValueError(f"Material '{mat.name}' is missing DSTS shader data.") from error
        geom.materials.append(mat_data)
        name_to_mat[mat_data.name] = mat_data

    for obj in mesh_objects:
        mesh_out = mesh.export_mesh_object(obj, geom.skeleton)
        mat_name = obj.data.materials[0].name
        mesh_out.material = name_to_mat[mat_name]
        geom.meshes.append(mesh_out)

    for obj in [*geom.skeleton.bones] + [*geom.materials] + [*geom.meshes]:
        obj.name = re.sub(r"\.[0-9]{3}$", "", obj.name)

    return geom


def export_geom_files(collection, filepath):
    """Serialize the model and name list before updating the destination files."""
    output = Path(filepath)
    if output.suffix.lower() != ".geom":
        raise ValueError("Choose a .geom output file.")

    geom = export_geom(collection)
    name_list = output.with_suffix(".nlst")
    with TemporaryDirectory(prefix=".dsts-", dir=output.parent) as directory:
        staged_model = Path(directory) / output.name
        staged_names = Path(directory) / name_list.name
        geom.to_file(str(staged_model))
        staged_names.write_bytes(write_nlst(geom).encode("utf-8"))

        previous_names = staged_names.with_suffix(".backup")
        if name_list.exists():
            shutil.copy2(name_list, previous_names)
        staged_names.replace(name_list)
        try:
            staged_model.replace(output)
        except OSError:
            if previous_names.exists():
                previous_names.replace(name_list)
            else:
                name_list.unlink()
            raise
    return name_list


def export_textures(collection, output_dir, as_png=False, *, on_warning=None):
    """
    Export all textures used by materials in the collection.
    
    Args:
        collection: The Blender collection containing meshes with materials
        output_dir: Base output directory
        as_png: If True, export as PNG files; otherwise export as DDS/IMG
        on_warning: Optional callback for directory or image write errors
    
    Returns a list of exported texture names.
    """
    def warn(message):
        if on_warning is None:
            print(f"[DSTS] Warning: {message}")
        else:
            on_warning(message)

    images_dir = os.path.join(output_dir, "images")
    try:
        os.makedirs(images_dir, exist_ok=True)
    except OSError as error:
        warn(f"Could not create texture folder '{images_dir}': {error}")
        return []
    
    exported = []
    processed_images = set()
    
    # Find all materials in the collection
    for obj in collection.objects:
        if obj.type != "MESH" or not obj.data.materials:
            continue
        
        for mat in obj.data.materials:
            if not mat or not mat.use_nodes:
                continue
            
            # Find the DSTS group node
            for node in mat.node_tree.nodes:
                if node.type == "GROUP" and node.node_tree and node.node_tree.name.startswith(f"DSTS_Data-"):
                    # Search inside the group for texture nodes
                    for g_node in node.node_tree.nodes:
                        if isinstance(g_node, bpy.types.ShaderNodeTexImage) and g_node.image:
                            img = g_node.image
                            
                            # Skip if already processed
                            if img.name in processed_images:
                                continue
                            processed_images.add(img.name)
                            
                            # Get texture name (without extension)
                            tex_name = os.path.splitext(img.name)[0]
                            
                            try:
                                if as_png:
                                    output_path = os.path.join(images_dir, tex_name + ".png")
                                    export_image_as_png(img, output_path)
                                else:
                                    output_path = os.path.join(images_dir, tex_name + ".img")
                                    export_image_as_dds(img, output_path)
                                exported.append(tex_name)
                            except Exception as error:
                                warn(f"Failed to export texture '{tex_name}': {error}")
    
    return exported


def export_image_as_dds(image, output_path):
    """
    Export a Blender image to DDS format.
    """
    import numpy as np
    
    # Check if image is packed or has filepath
    if image.packed_file:
        # Image is packed - try to save directly if it's already DDS
        data = image.packed_file.data
        if data[:4] == b'DDS ':
            # Already DDS format, save directly
            with open(output_path, 'wb') as f:
                f.write(data)
            return
    
    # If image has a valid filepath and it's a DDS/IMG, copy it
    if image.filepath:
        src_path = bpy.path.abspath(image.filepath)
        if os.path.isfile(src_path):
            # Check if source is already DDS
            with open(src_path, 'rb') as f:
                header = f.read(4)
            if header == b'DDS ':
                import shutil
                shutil.copy2(src_path, output_path)
                return
    
    # Otherwise, we need to convert from Blender's internal format
    # This requires creating a DDS file from pixel data
    import numpy as np
    
    width = image.size[0]
    height = image.size[1]
    
    if width == 0 or height == 0:
        raise ValueError(f"Image {image.name} has invalid dimensions")
    
    # Get pixel data (RGBA float)
    pixels = np.array(image.pixels[:], dtype=np.float32)
    pixels = pixels.reshape((height, width, 4))
    
    # Flip vertically (DDS is stored bottom-up in some cases)
    pixels = np.flipud(pixels)
    
    # Convert to 8-bit BGRA
    pixels_8bit = (pixels * 255).astype(np.uint8)
    
    # Swap R and B channels (RGBA -> BGRA)
    pixels_bgra = pixels_8bit.copy()
    pixels_bgra[:, :, 0] = pixels_8bit[:, :, 2]  # B = R
    pixels_bgra[:, :, 2] = pixels_8bit[:, :, 0]  # R = B
    
    # Build DDS header manually for uncompressed BGRA
    dds_header = bytearray(128)
    
    # Magic number
    dds_header[0:4] = b'DDS '
    
    # Header size (124)
    dds_header[4:8] = (124).to_bytes(4, 'little')
    
    # Flags (CAPS | HEIGHT | WIDTH | PIXELFORMAT | PITCH)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x8
    dds_header[8:12] = flags.to_bytes(4, 'little')
    
    # Height
    dds_header[12:16] = height.to_bytes(4, 'little')
    
    # Width
    dds_header[16:20] = width.to_bytes(4, 'little')
    
    # Pitch (width * 4 bytes per pixel)
    pitch = width * 4
    dds_header[20:24] = pitch.to_bytes(4, 'little')
    
    # Depth (0 for 2D)
    dds_header[24:28] = (0).to_bytes(4, 'little')
    
    # Mipmap count (1)
    dds_header[28:32] = (1).to_bytes(4, 'little')
    
    # Reserved (11 DWORDs)
    # Already zero
    
    # Pixel format starts at offset 76
    # Pixel format size (32)
    dds_header[76:80] = (32).to_bytes(4, 'little')
    
    # Pixel format flags (ALPHAPIXELS | RGB)
    pf_flags = 0x1 | 0x40
    dds_header[80:84] = pf_flags.to_bytes(4, 'little')
    
    # FourCC (0 for uncompressed)
    dds_header[84:88] = (0).to_bytes(4, 'little')
    
    # RGB bit count (32)
    dds_header[88:92] = (32).to_bytes(4, 'little')
    
    # R mask (0x00FF0000)
    dds_header[92:96] = (0x00FF0000).to_bytes(4, 'little')
    
    # G mask (0x0000FF00)
    dds_header[96:100] = (0x0000FF00).to_bytes(4, 'little')
    
    # B mask (0x000000FF)
    dds_header[100:104] = (0x000000FF).to_bytes(4, 'little')
    
    # A mask (0xFF000000)
    dds_header[104:108] = (0xFF000000).to_bytes(4, 'little')
    
    # Caps (TEXTURE)
    dds_header[108:112] = (0x1000).to_bytes(4, 'little')
    
    # Write DDS file
    with open(output_path, 'wb') as f:
        f.write(dds_header)
        f.write(pixels_bgra.tobytes())
    
    return True


def export_image_as_png(image, output_path):
    """
    Export a Blender image to PNG format.
    """
    # Store original settings
    original_path = image.filepath_raw
    original_format = image.file_format
    
    try:
        # Set up for PNG export
        image.filepath_raw = output_path
        image.file_format = 'PNG'
        image.save()
    finally:
        # Restore original settings
        image.filepath_raw = original_path
        image.file_format = original_format
    
    return True
