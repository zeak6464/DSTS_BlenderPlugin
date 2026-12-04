"""
DSTS Unified - Digimon Time Stranger Blender Tools
Combines geom import/export with animation import/export support.
"""

import bpy
import os
from bpy_extras.io_utils import ImportHelper, ExportHelper
from bpy.props import StringProperty, EnumProperty, BoolProperty
from bpy.types import Operator

bl_info = {
    "name": "DSTS Unified (Digimon Time Stranger)",
    "author": "Nymic_Razor, Pherakki (Animation), Combined by Assistant",
    "version": (1, 0, 2),
    "blender": (4, 5, 0),
    "category": "Import-Export",
    "description": "Import/Export .geom and .anim files for Digimon Time Stranger",
    "location": "File > Import/Export",
}


# =============================================================================
# GEOM IMPORT/EXPORT OPERATORS
# =============================================================================

class DSTS_OT_GeomImport(Operator, ImportHelper):
    """Import DSTS .geom file"""
    bl_idname = "import_scene.dsts_geom"
    bl_label = "DSTS Geom (.geom)"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".geom"
    filter_glob: StringProperty(
        default="*.geom",
        options={'HIDDEN'}
    )
    
    use_custom_images_path: BoolProperty(
        name="Custom Images Folder",
        description="Use a custom folder for loading textures instead of the default 'images' subfolder",
        default=False
    )
    
    images_path: StringProperty(
        name="Images Folder",
        description="Folder containing texture files (.img/.dds)",
        subtype='DIR_PATH',
        default=""
    )

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        
        layout.prop(self, "use_custom_images_path")
        
        row = layout.row()
        row.enabled = self.use_custom_images_path
        row.prop(self, "images_path")

    def execute(self, context):
        # Determine images path
        if self.use_custom_images_path and self.images_path:
            images_folder = bpy.path.abspath(self.images_path)
        else:
            images_folder = None  # Use default (geom_folder/images)

        try:
            from .src.geom import import_geom

            imported_collection = import_geom(context, self.filepath, images_folder)
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.report({'ERROR'}, f"Model import failed. {error}")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Imported: {imported_collection.name}")
        return {'FINISHED'}


class DSTS_OT_GeomExport(Operator, ExportHelper):
    """Export DSTS .geom file"""
    bl_idname = "export_scene.dsts_geom"
    bl_label = "DSTS Geom (.geom)"
    bl_options = {'REGISTER', 'UNDO'}

    def collection_items(self, context):
        return [(col.name, col.name, "") for col in bpy.data.collections if "unknown_0x10" in col]

    collection_name: EnumProperty(
        name="Collection",
        description="Select collection to export",
        items=collection_items
    )
    
    export_textures: BoolProperty(
        name="Export Textures",
        description="Export all textures used by materials to an 'images' folder",
        default=True
    )
    
    export_textures_as_png: BoolProperty(
        name="Export as PNG",
        description="Export textures as PNG files instead of .img (DDS) format",
        default=False
    )

    filename_ext = ".geom"
    filter_glob: StringProperty(
        default="*.geom",
        options={'HIDDEN'}
    )

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "collection_name")
        layout.prop(self, "export_textures")
        
        row = layout.row()
        row.enabled = self.export_textures
        row.prop(self, "export_textures_as_png")

    def execute(self, context):
        collection = bpy.data.collections.get(self.collection_name)
        if not collection:
            self.report({'ERROR'}, f"Collection '{self.collection_name}' not found")
            return {'CANCELLED'}

        try:
            from .src.geom import export_geom_files, export_textures

            export_geom_files(collection, self.filepath)
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.report({'ERROR'}, f"Model export failed. {error}")
            return {'CANCELLED'}

        # Export textures if enabled
        if self.export_textures:
            output_dir = os.path.dirname(self.filepath)
            exported_textures = export_textures(
                collection,
                output_dir,
                as_png=self.export_textures_as_png,
                on_warning=lambda message: self.report({'WARNING'}, message),
            )
            if exported_textures:
                fmt = "PNG" if self.export_textures_as_png else "IMG"
                self.report({'INFO'}, f"Exported: {self.filepath} + {len(exported_textures)} {fmt} texture(s)")
                return {'FINISHED'}

        self.report({'INFO'}, f"Exported: {self.filepath}")
        return {'FINISHED'}

    def invoke(self, context, event):
        collection = bpy.data.collections.get(self.collection_name)
        if collection:
            blend_dir = os.path.dirname(bpy.data.filepath)
            default_name = f"{collection.name}.geom"
            self.filepath = os.path.join(blend_dir, default_name)
        else:
            self.filepath = ""
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}


# =============================================================================
# ANIMATION IMPORT/EXPORT OPERATORS
# =============================================================================

def fetch_armatures(self, context):
    """Get list of armatures in scene for dropdown"""
    armature_list = []
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE":
            armature_list.append((obj.name, obj.name, obj.name, "OUTLINER_OB_ARMATURE", len(armature_list)))
    return tuple(armature_list) if armature_list else (("NONE", "No Armatures", "No armatures in scene", "ERROR", 0),)


def fetch_nla_tracks(self, context):
    """Get list of NLA tracks for the selected armature"""
    if self.armature_name == "NONE" or self.armature_name not in bpy.data.objects:
        return (("NONE", "No Armature Selected", "", "ERROR", 0),)
    
    armature_obj = bpy.data.objects[self.armature_name]
    if armature_obj.type != "ARMATURE" or not armature_obj.animation_data or not armature_obj.animation_data.nla_tracks:
        return (("NONE", "No NLA Tracks", "", "ERROR", 0),)
    
    track_list = []
    for track in armature_obj.animation_data.nla_tracks:
        if track.strips:
            track_list.append((track.name, track.name, track.name, "ACTION", len(track_list)))
    return tuple(track_list) if track_list else (("NONE", "No Tracks With Strips", "", "ERROR", 0),)


class DSTS_OT_AnimImport(Operator, ImportHelper):
    """Import DSTS .anim file"""
    bl_idname = "import_scene.dsts_anim"
    bl_label = "DSTS Animation (.anim)"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".anim"
    filter_glob: StringProperty(
        default="*.anim",
        options={'HIDDEN'}
    )

    files: bpy.props.CollectionProperty(
        type=bpy.types.OperatorFileListElement,
        options={'HIDDEN', 'SKIP_SAVE'},
    )
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    armature_name: EnumProperty(
        items=fetch_armatures,
        name="Armature"
    )

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "armature_name")

    def execute(self, context):
        from .src.anim.nla import import_animation

        armature = bpy.data.objects.get(self.armature_name)
        if armature is None or armature.type != "ARMATURE":
            self.report({'ERROR'}, "Select an armature to import animations")
            return {'CANCELLED'}

        filepath = bpy.path.abspath(self.filepath) if self.filepath else ""
        folder = bpy.path.abspath(self.directory) if self.directory else os.path.dirname(filepath)
        paths = [os.path.join(folder, entry.name) for entry in self.files]
        if not paths and filepath:
            paths = [filepath]
        if not paths:
            self.report({'WARNING'}, "Select at least one .anim file")
            return {'CANCELLED'}

        imported = 0
        for path in paths:
            try:
                import_animation(path, armature)
                imported += 1
            except Exception as error:
                self.report({'WARNING'}, f"Could not import {os.path.basename(path)}: {error}")

        if not imported:
            return {'CANCELLED'}
        self.report({'INFO'}, f"Imported {imported} of {len(paths)} animation(s)")
        return {'FINISHED'}


class DSTS_OT_AnimExport(Operator, ExportHelper):
    """Export DSTS .anim file"""
    bl_idname = "export_scene.dsts_anim"
    bl_label = "DSTS Animation (.anim)"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".anim"
    filter_glob: StringProperty(
        default="*.anim",
        options={'HIDDEN'}
    )

    armature_name: EnumProperty(
        items=fetch_armatures,
        name="Armature"
    )

    nla_track_name: EnumProperty(
        items=fetch_nla_tracks,
        name="NLA Track"
    )

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "armature_name")
        layout.prop(self, "nla_track_name")

    def execute(self, context):
        from .src.anim.nla import export_animation

        armature = bpy.data.objects.get(self.armature_name)
        if armature is None or armature.type != "ARMATURE":
            self.report({'ERROR'}, "Select an armature to export an animation")
            return {'CANCELLED'}

        track = armature.animation_data and armature.animation_data.nla_tracks.get(self.nla_track_name)
        if track is None or not track.strips:
            self.report({'ERROR'}, "Select an NLA track with an action")
            return {'CANCELLED'}

        if not self.filepath:
            self.report({'ERROR'}, "Choose a path for the .anim file")
            return {'CANCELLED'}
        filepath = bpy.path.abspath(self.filepath)
        try:
            export_animation(filepath, armature, track)
        except Exception as error:
            self.report({'ERROR'}, f"Could not export {track.name}: {error}")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Exported animation to {filepath}")
        return {'FINISHED'}


class DSTS_OT_AnimExportAll(Operator):
    """Export all NLA tracks as separate .anim files"""
    bl_idname = "export_scene.dsts_anim_all"
    bl_label = "DSTS All Animations"
    bl_options = {'REGISTER', 'UNDO'}

    directory: StringProperty(
        name="Output Directory",
        subtype='DIR_PATH'
    )

    armature_name: EnumProperty(
        items=fetch_armatures,
        name="Armature"
    )
    
    skip_muted: BoolProperty(
        name="Skip Muted Tracks",
        description="Skip NLA tracks that are muted",
        default=False
    )

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "armature_name")
        layout.prop(self, "skip_muted")

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        from .src.anim.nla import export_animation_tracks

        armature = bpy.data.objects.get(self.armature_name)
        if armature is None or armature.type != "ARMATURE":
            self.report({'ERROR'}, "Select an armature to export animations")
            return {'CANCELLED'}

        if not self.directory:
            self.report({'ERROR'}, "Choose a folder for the .anim files")
            return {'CANCELLED'}
        directory = bpy.path.abspath(self.directory)
        exported, failures = export_animation_tracks(directory, armature, skip_muted=self.skip_muted)
        for failure in failures:
            self.report({'WARNING'}, f"Could not export {failure}")
        if not exported:
            if not failures:
                self.report({'WARNING'}, "No animations to export")
            return {'CANCELLED'}
        self.report({'INFO'}, f"Exported {exported} animation(s) to {directory}")
        return {'FINISHED'}


class DSTS_OT_ExportAll(Operator, ExportHelper):
    """Export everything: Geom + Textures + All Animations"""
    bl_idname = "export_scene.dsts_all"
    bl_label = "DSTS Export All"
    bl_options = {'REGISTER', 'UNDO'}

    def collection_items(self, context):
        return [(col.name, col.name, "") for col in bpy.data.collections if "unknown_0x10" in col]

    collection_name: EnumProperty(
        name="Collection",
        description="Select collection to export",
        items=collection_items
    )
    
    export_textures_as_png: BoolProperty(
        name="Export Textures as PNG",
        description="Export textures as PNG files instead of .img (DDS) format",
        default=False
    )

    filename_ext = ".geom"
    filter_glob: StringProperty(
        default="*.geom",
        options={'HIDDEN'}
    )

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "collection_name")
        layout.prop(self, "export_textures_as_png")
        layout.separator()
        tex_fmt = "PNG" if self.export_textures_as_png else "IMG"
        layout.label(text="Will export:")
        layout.label(text="  • Geom file (.geom)")
        layout.label(text="  • Name list (.nlst)")
        layout.label(text=f"  • All textures (images/*.{tex_fmt.lower()})")
        layout.label(text="  • All animations (.anim)")

    def execute(self, context):
        collection = bpy.data.collections.get(self.collection_name)
        if not collection:
            self.report({'ERROR'}, f"Collection '{self.collection_name}' not found")
            return {'CANCELLED'}
        
        output_dir = os.path.dirname(self.filepath)

        try:
            from .src.geom import export_geom_files, export_textures

            nlst_path = export_geom_files(collection, self.filepath)
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.report({'ERROR'}, f"Model export failed. {error}")
            return {'CANCELLED'}
        
        # --- Export Textures ---
        exported_textures = export_textures(
            collection,
            output_dir,
            as_png=self.export_textures_as_png,
            on_warning=lambda message: self.report({'WARNING'}, message),
        )
        
        from .src.anim.nla import export_animation_tracks

        armature = next((obj for obj in collection.objects if obj.type == "ARMATURE"), None)
        exported_anims = 0
        if armature is not None:
            exported_anims, failures = export_animation_tracks(output_dir, armature)
            for failure in failures:
                self.report({'WARNING'}, f"Could not export {failure}")

        # Report results
        results = [f"Geom: {self.filepath}"]
        results.append(f"NLST: {nlst_path}")
        if exported_textures:
            results.append(f"Textures: {len(exported_textures)}")
        if exported_anims:
            results.append(f"Animations: {exported_anims}")
        
        self.report({'INFO'}, f"Exported: {', '.join(results)}")
        return {'FINISHED'}

    def invoke(self, context, event):
        collection = bpy.data.collections.get(self.collection_name)
        if collection:
            blend_dir = os.path.dirname(bpy.data.filepath)
            default_name = f"{collection.name}.geom"
            self.filepath = os.path.join(blend_dir, default_name)
        else:
            self.filepath = ""
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}


# =============================================================================
# ERROR WINDOW OPERATOR
# =============================================================================

class DSTS_OT_ShowErrors(Operator):
    """Show errors in a new window"""
    bl_idname = "wm.show_errors_window"
    bl_label = "Import Errors"

    errors: StringProperty()
    window_name: StringProperty(default="Import Errors Window")
    text_name: StringProperty(default="Import Errors")

    def execute(self, context):
        return {'FINISHED'}

    def invoke(self, context, event):
        bpy.ops.screen.area_dupli('INVOKE_DEFAULT')
        new_window = context.window_manager.windows[-1]

        for area in new_window.screen.areas:
            area.type = 'TEXT_EDITOR'
            for space in area.spaces:
                if space.type == 'TEXT_EDITOR':
                    text = bpy.data.texts.new(name=self.text_name)
                    text.clear()
                    text.write("Errors during import:\n\n" + self.errors)
                    space.text = text
                    text.current_line_index = 0
                    space.top = 0

        new_window.screen.name = self.window_name
        return {'FINISHED'}


# =============================================================================
# SUBMENUS
# =============================================================================

class DSTS_MT_ImportSubmenu(bpy.types.Menu):
    """DSTS Import Submenu"""
    bl_idname = "DSTS_MT_import_submenu"
    bl_label = "DSTS"

    def draw(self, context):
        layout = self.layout
        layout.operator(DSTS_OT_GeomImport.bl_idname, text="DSTS Geom")
        layout.operator(DSTS_OT_AnimImport.bl_idname, text="DSTS Animation")


class DSTS_MT_ExportSubmenu(bpy.types.Menu):
    """DSTS Export Submenu"""
    bl_idname = "DSTS_MT_export_submenu"
    bl_label = "DSTS"

    def draw(self, context):
        layout = self.layout
        layout.operator(DSTS_OT_ExportAll.bl_idname, text="DSTS Export All")
        layout.separator()
        layout.operator(DSTS_OT_GeomExport.bl_idname, text="DSTS Geom Only")
        layout.operator(DSTS_OT_AnimExport.bl_idname, text="DSTS Animation (Single)")
        layout.operator(DSTS_OT_AnimExportAll.bl_idname, text="DSTS Animations (All)")


def menu_func_import(self, context):
    self.layout.menu(DSTS_MT_ImportSubmenu.bl_idname)


def menu_func_export(self, context):
    self.layout.menu(DSTS_MT_ExportSubmenu.bl_idname)


# =============================================================================
# REGISTRATION
# =============================================================================

CLASSES = (
    DSTS_OT_GeomImport,
    DSTS_OT_GeomExport,
    DSTS_OT_AnimImport,
    DSTS_OT_AnimExport,
    DSTS_OT_AnimExportAll,
    DSTS_OT_ExportAll,
    DSTS_OT_ShowErrors,
    DSTS_MT_ImportSubmenu,
    DSTS_MT_ExportSubmenu,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_func_export)
    
    # Register material nodes from data module
    from .data import material_nodes
    material_nodes.register()


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
    
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    
    from .data import material_nodes
    material_nodes.unregister()


if __name__ == "__main__":
    register()
