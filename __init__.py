import bpy
import bmesh
import math
import mathutils
import os
from bpy.types import Operator, Panel, PropertyGroup
from bpy.props import (
    StringProperty,
    FloatProperty,
    EnumProperty,
    BoolProperty,
    PointerProperty,
)


class NAMEPEN_PG_Settings(PropertyGroup):
    text_value: StringProperty(
        name="Text",
        description="Text to place on the pen sleeve",
        default="Name",
    )
    font_path: StringProperty(
        name="Font (.ttf/.otf)",
        description="Path to a custom font file (leave blank for default Blender font)",
        default="",
        subtype='FILE_PATH',
    )
    char_spacing: FloatProperty(
        name="Char Spacing",
        description="Spacing between characters",
        default=1.00,
        min=0.1,
        max=5.0,
        step=5,
    )
    base_offset: FloatProperty(
        name="Base Offset (mm)",
        description="Padding around the text in millimeters",
        default=1.0,
        min=0.0,
        max=30.0,
        step=10,
    )
    base_height: FloatProperty(
        name="Base Height (mm)",
        description="Wall thickness around the pen hole in millimeters",
        default=1.5,
        min=0.5,
        max=30.0,
        step=10,
    )
    letter_height: FloatProperty(
        name="Letter Height (mm)",
        description="Extrusion height of the letters in millimeters",
        default=0.8,
        min=0.1,
        max=20.0,
        step=10,
    )
    body_shape: EnumProperty(
        name="Shape",
        description="Shape of the pen sleeve body",
        items=[
            ('CUBE', "Cube", "Rectangular block body"),
            ('CYLINDER', "Cylinder", "Cylindrical sleeve body"),
        ],
        default='CUBE',
    )
    wrap_on_cylinder: BoolProperty(
        name="Wrap Text Around Cylinder",
        description="Bend the text radially around the curved surface of the cylinder",
        default=True,
    )
    hole_diameter: FloatProperty(
        name="Hole diameter (mm)",
        description="Inner diameter for the pen barrel in millimeters",
        default=6.0,
        min=0.0,
        max=40.0,
        step=10,
    )
    boolean_union: BoolProperty(
        name="Merge into Single Shell (Boolean Union)",
        description="Fuse text and body into one watertight shell for 3D printing",
        default=True,
    )


def mm_to_scene_units(context, mm_value):
    """Converts millimeters into current Blender scene units."""
    scale = context.scene.unit_settings.scale_length
    return (mm_value * 0.001) / scale


def wrap_mesh_radially_around_x(mesh_obj, radius, radial_height, sink_depth):
    """
    Deforms a flat mesh (lying in XY, extruded in +Z) radially around the X-axis.
    Y becomes arc length along the circumference; Z becomes radial distance from center.
    """
    mesh = mesh_obj.data
    verts = mesh.vertices
    if not verts:
        return

    min_z = min(v.co.z for v in verts)
    max_z = max(v.co.z for v in verts)
    z_span = max(max_z - min_z, 1e-6)

    for v in verts:
        t = (v.co.z - min_z) / z_span
        r = (radius - sink_depth) + (t * (radial_height + sink_depth))
        theta = v.co.y / max(radius, 1e-6)

        v.co.y = r * math.sin(theta)
        v.co.z = r * math.cos(theta)

    mesh.update()


class NAMEPEN_OT_CreateObject(Operator):
    bl_idname = "namepen.create_object"
    bl_label = "Create Pen Name"
    bl_description = "Generate the 3D pen sleeve with raised text"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        props = context.scene.namepen_props

        if not props.text_value.strip():
            self.report({'WARNING'}, "Please enter some text first.")
            return {'CANCELLED'}

        if context.active_object and context.active_object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        # Convert mm inputs to Blender scene units
        offset = mm_to_scene_units(context, props.base_offset)
        wall_thickness = mm_to_scene_units(context, props.base_height)
        letter_h = mm_to_scene_units(context, props.letter_height)
        hole_d = mm_to_scene_units(context, props.hole_diameter)
        hole_r = hole_d / 2.0
        sink_overlap = mm_to_scene_units(context, 0.15)

        # 1. Create Text Curve
        font_curve = bpy.data.curves.new(type="FONT", name="Namepen_TextCurve")
        font_curve.body = props.text_value
        font_curve.align_x = 'CENTER'
        font_curve.align_y = 'CENTER'
        font_curve.space_character = props.char_spacing
        font_curve.extrude = letter_h / 2.0
        font_curve.size = mm_to_scene_units(context, 8.0)

        if props.font_path:
            abs_font_path = bpy.path.abspath(props.font_path)
            if os.path.isfile(abs_font_path):
                try:
                    font_curve.font = bpy.data.fonts.load(abs_font_path)
                except Exception as e:
                    self.report({'WARNING'}, f"Could not load font: {e}")

        text_obj = bpy.data.objects.new("Namepen_Text", font_curve)
        context.collection.objects.link(text_obj)

        # Convert Text to Mesh
        bpy.ops.object.select_all(action='DESELECT')
        text_obj.select_set(True)
        context.view_layer.objects.active = text_obj
        bpy.ops.object.convert(target='MESH')

        # Clean duplicate vertices on converted text for reliable booleans
        bm_txt = bmesh.new()
        bm_txt.from_mesh(text_obj.data)
        bmesh.ops.remove_doubles(bm_txt, verts=bm_txt.verts, dist=1e-6)
        bm_txt.to_mesh(text_obj.data)
        bm_txt.free()

        context.view_layer.update()
        text_dims = text_obj.dimensions.copy()

        # 2. Calculate Body Dimensions
        body_length = text_dims.x + (offset * 2.0)
        min_cross_section = hole_d + (wall_thickness * 2.0)

        if props.body_shape == 'CYLINDER' and props.wrap_on_cylinder:
            required_circumference = (text_dims.y + (offset * 2.0)) * 1.15
            min_r_from_text = required_circumference / (2.0 * math.pi)
            outer_r = max(min_cross_section / 2.0, min_r_from_text)
            body_width = outer_r * 2.0
            body_height = outer_r * 2.0
        else:
            body_width = max(text_dims.y + (offset * 2.0), min_cross_section)
            body_height = min_cross_section
            outer_r = max(body_width, body_height) / 2.0

        # 3. Create Body Mesh along X-axis
        body_mesh = bpy.data.meshes.new("Namepen_BodyMesh")
        body_obj = bpy.data.objects.new(f"Namepen_{props.text_value}", body_mesh)
        context.collection.objects.link(body_obj)

        bm = bmesh.new()
        if props.body_shape == 'CUBE':
            bmesh.ops.create_cube(bm, size=1.0)
            for v in bm.verts:
                v.co.x *= body_length
                v.co.y *= body_width
                v.co.z *= body_height
        else:
            rot_y = mathutils.Matrix.Rotation(math.pi / 2.0, 4, 'Y')
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=96,
                radius1=outer_r,
                radius2=outer_r,
                depth=body_length,
                matrix=rot_y,
            )

        bm.to_mesh(body_mesh)
        bm.free()

        # 4. Cut Pen Barrel Hole along X-axis (if hole_diameter > 0)
        if hole_r > 0.0:
            cutter_mesh = bpy.data.meshes.new("Namepen_CutterMesh")
            cutter_obj = bpy.data.objects.new("Namepen_Cutter", cutter_mesh)
            context.collection.objects.link(cutter_obj)

            bm_cut = bmesh.new()
            rot_y = mathutils.Matrix.Rotation(math.pi / 2.0, 4, 'Y')
            bmesh.ops.create_cone(
                bm_cut,
                cap_ends=True,
                cap_tris=False,
                segments=64,
                radius1=hole_r,
                radius2=hole_r,
                depth=body_length * 1.25,
                matrix=rot_y,
            )
            bm_cut.to_mesh(cutter_mesh)
            bm_cut.free()

            bool_hole = body_obj.modifiers.new(name="PenHole", type='BOOLEAN')
            bool_hole.operation = 'DIFFERENCE'
            bool_hole.solver = 'EXACT'
            bool_hole.object = cutter_obj

            bpy.ops.object.select_all(action='DESELECT')
            body_obj.select_set(True)
            context.view_layer.objects.active = body_obj
            bpy.ops.object.modifier_apply(modifier="PenHole")

            bpy.data.objects.remove(cutter_obj, do_unlink=True)
            bpy.data.meshes.remove(cutter_mesh)

        # 5. Position or Wrap Text onto Body
        context.view_layer.update()

        if props.body_shape == 'CYLINDER' and props.wrap_on_cylinder:
            text_obj.location = (0.0, 0.0, 0.0)
            wrap_mesh_radially_around_x(
                mesh_obj=text_obj,
                radius=outer_r,
                radial_height=letter_h,
                sink_depth=sink_overlap,
            )
        else:
            top_z = body_obj.bound_box[1][2]
            text_current_min_z = min(v.co.z for v in text_obj.data.vertices)
            text_obj.location.z = (top_z - text_current_min_z) - sink_overlap

            if props.body_shape == 'CYLINDER':
                half_text_y = text_dims.y / 2.0
                if half_text_y < outer_r:
                    chord_drop = outer_r - math.sqrt(outer_r**2 - half_text_y**2)
                    text_obj.location.z -= chord_drop

        # 6. Merge Text and Body into One Object
        bpy.ops.object.select_all(action='DESELECT')
        body_obj.select_set(True)
        context.view_layer.objects.active = body_obj

        if props.boolean_union:
            bool_union = body_obj.modifiers.new(name="MergeText", type='BOOLEAN')
            bool_union.operation = 'UNION'
            bool_union.solver = 'EXACT'
            bool_union.object = text_obj

            try:
                bpy.ops.object.modifier_apply(modifier="MergeText")
                text_mesh_data = text_obj.data
                bpy.data.objects.remove(text_obj, do_unlink=True)
                bpy.data.meshes.remove(text_mesh_data)
            except Exception:
                if "MergeText" in body_obj.modifiers:
                    body_obj.modifiers.remove(body_obj.modifiers["MergeText"])
                text_obj.select_set(True)
                bpy.ops.object.join()
                self.report({'WARNING'}, "Used standard join (font mesh prevented exact boolean union).")
        else:
            text_obj.select_set(True)
            bpy.ops.object.join()

        bpy.data.curves.remove(font_curve)

        self.report({'INFO'}, f"Created '{body_obj.name}' successfully.")
        return {'FINISHED'}


class NAMEPEN_OT_ResetSettings(Operator):
    bl_idname = "namepen.reset_settings"
    bl_label = "Reset Settings"
    bl_description = "Reset all Namepen parameters to default values"

    def execute(self, context):
        props = context.scene.namepen_props
        props.text_value = "Name"
        props.font_path = ""
        props.char_spacing = 1.00
        props.base_offset = 1.0
        props.base_height = 1.5
        props.letter_height = 0.8
        props.body_shape = 'CUBE'
        props.wrap_on_cylinder = True
        props.hole_diameter = 6.0
        props.boolean_union = True
        return {'FINISHED'}


class NAMEPEN_PT_MainPanel(Panel):
    bl_label = "Name written on the pen"
    bl_idname = "NAMEPEN_PT_main_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Namepen'

    def draw(self, context):
        layout = self.layout
        props = context.scene.namepen_props

        # --- Text Section ---
        box_text = layout.box()
        row = box_text.row()
        row.label(text="Text", icon='FONT_DATA')
        box_text.prop(props, "text_value", text="Text")
        box_text.prop(props, "font_path", text="Font (.ttf)")
        box_text.prop(props, "char_spacing", text="Char Spacing")

        # --- Base Section ---
        box_base = layout.box()
        row = box_base.row()
        row.label(text="Base", icon='MESH_CUBE')
        box_base.prop(props, "base_offset", text="Base Offset (mm)")
        box_base.prop(props, "base_height", text="Base Height (mm)")
        box_base.prop(props, "letter_height", text="Letter Height (mm)")

        # --- Body Section ---
        box_body = layout.box()
        row = box_body.row()
        row.label(text="Body", icon='LINKED')
        box_body.label(text="Shape of the object")
        box_body.prop(props, "body_shape", text="")
        if props.body_shape == 'CYLINDER':
            box_body.prop(props, "wrap_on_cylinder")
        box_body.prop(props, "hole_diameter", text="Hole diameter (mm)")
        box_body.prop(props, "boolean_union")

        layout.separator()

        # --- Action Buttons ---
        row_create = layout.row()
        row_create.scale_y = 1.3
        row_create.operator("namepen.create_object", text="Create Pen Name", icon='MESH_DATA')

        row_reset = layout.row()
        row_reset.scale_y = 1.1
        row_reset.operator("namepen.reset_settings", text="Reset Settings", icon='LOOP_BACK')


classes = (
    NAMEPEN_PG_Settings,
    NAMEPEN_OT_CreateObject,
    NAMEPEN_OT_ResetSettings,
    NAMEPEN_PT_MainPanel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.namepen_props = PointerProperty(type=NAMEPEN_PG_Settings)


def unregister():
    del bpy.types.Scene.namepen_props
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()