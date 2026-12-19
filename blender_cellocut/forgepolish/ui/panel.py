# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted for CelloCut from FST ForgePolish by YLIANG. See NOTICE.md.
import bpy
import bmesh
import math

I18N_DEFAULT_CTXT = bpy.app.translations.contexts.default
STATUS_ICON = "KEYTYPE_MOVING_HOLD_VEC"


def has_valid_faceset(mesh, bm=None):
    if bm is not None and bm.faces.layers.int.get(".sculpt_face_set") is not None:
        return True
    face_attr = mesh.attributes.get(".sculpt_face_set")
    return face_attr is not None and face_attr.domain == "FACE"


def has_edit_selection(mesh, bm):
    select_mode = getattr(bm, "select_mode", None)
    if select_mode is None:
        return any(item.select for item in bm.select_history)

    mode = set(select_mode)

    if "VERT" in mode and getattr(mesh, "total_vert_sel", 0) > 0:
        return True
    if "EDGE" in mode and getattr(mesh, "total_edge_sel", 0) > 0:
        return True
    if "FACE" in mode and getattr(mesh, "total_face_sel", 0) > 0:
        return True

    return any(item.select for item in bm.select_history)


def update_algorithm_mode(self, _context):
    if self.algorithm_mode == "STANDARD":
        self.strength = 1.0
        self.hc_blend = 0.5
        self.boundary_strength = 1.0
        self.boundary_hc_blend = 1.0
    elif self.algorithm_mode == "TENSION":
        self.strength = 0.2
        self.boundary_strength = 0.1


class CELLOCUTPOLISH_PG_properties(bpy.types.PropertyGroup):
    algorithm_mode: bpy.props.EnumProperty(
        name="Mode",
        items=[
            (
                "STANDARD",
                "Standard HC (Volume Preserve)",
                "Smooth the surface while using HC correction to reduce volume loss",
            ),
            (
                "TENSION",
                "Tension First (Surface Shrink)",
                "Skip volume compensation and prioritize tension reduction for a sharper polish",
            ),
        ],
        default="STANDARD",
        update=update_algorithm_mode,
    )

    iterations: bpy.props.IntProperty(
        name="Polish Strength",
        default=7,
        min=1,
        max=200,
        description="Polish strength for face and edge smoothing",
    )

    feature_angle: bpy.props.FloatProperty(
        name="Corner Lock",
        default=0.0,
        min=0.0,
        max=math.pi,
        subtype="ANGLE",
        description="Lock sharp boundary corners; 0 disables corner protection",
    )

    show_advanced: bpy.props.BoolProperty(
        name="Advanced",
        description="Show low-level polish tuning controls",
        default=False,
    )

    strength: bpy.props.FloatProperty(
        name="Smooth",
        default=1.0,
        min=0.0,
        max=1.0,
        description="Single-step smoothing strength inside each face set",
    )

    hc_blend: bpy.props.FloatProperty(
        name="Preserve",
        default=0.5,
        min=0.0,
        max=1.0,
        description="Volume preservation strength for inner regions",
    )

    boundary_strength: bpy.props.FloatProperty(
        name="Smooth",
        default=1.0,
        min=0.0,
        max=1.0,
        description="Single-step smoothing strength on boundaries",
    )

    boundary_hc_blend: bpy.props.FloatProperty(
        name="Preserve",
        default=1.0,
        min=0.0,
        max=1.0,
        description="Volume preservation strength for boundary regions",
    )


class CELLOCUT_PT_smart_remesh(bpy.types.Panel):
    bl_label = "智能重网格 · ForgePolish"
    bl_idname = "CELLOCUT_PT_smart_remesh"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CelloCut"
    bl_order = 3

    def draw(self, context):
        layout = self.layout

        if not hasattr(context.scene, "cellocut_polish_props"):
            layout.label(text="Properties are not registered. Reload the add-on.", icon=STATUS_ICON)
            return

        obj = context.active_object
        props = context.scene.cellocut_polish_props
        in_edit_mode = obj is not None and obj.mode == "EDIT"

        if not obj or obj.type != "MESH":
            layout.label(text="Select a mesh object", text_ctxt=I18N_DEFAULT_CTXT, icon=STATUS_ICON)
            return

        mesh = obj.data
        has_faceset = has_valid_faceset(mesh)
        if in_edit_mode:
            bm = bmesh.from_edit_mesh(mesh)
            has_faceset = has_valid_faceset(mesh, bm=bm)
            has_selection = has_edit_selection(mesh, bm)
        else:
            has_selection = False

        layout.label(text=obj.name, icon="MESH_DATA")
        box_mode = layout.box()
        col_mode = box_mode.column(align=True)
        col_mode.prop(props, "algorithm_mode", text="", text_ctxt=I18N_DEFAULT_CTXT)

        box_params = layout.box()
        col_params = box_params.column(align=True)
        col_params.use_property_split = False
        col_params.use_property_decorate = False
        col_params.prop(props, "iterations")
        col_params.prop(props, "feature_angle")
        col_params.separator()

        row = box_params.row(align=True)
        row.alignment = 'LEFT'
        icon = "DISCLOSURE_TRI_DOWN" if props.show_advanced else "DISCLOSURE_TRI_RIGHT"
        row.prop(props, "show_advanced", icon=icon, emboss=False)

        if props.show_advanced:
            adv_box = box_params.box()

            inner_col = adv_box.column(align=True)
            inner_col.use_property_split = False
            inner_col.use_property_decorate = False
            inner_col.label(text="Inner", text_ctxt=I18N_DEFAULT_CTXT)
            inner_col.prop(props, "strength")
            if props.algorithm_mode != "TENSION":
                inner_col.prop(props, "hc_blend")


            bound_col = adv_box.column(align=True)
            bound_col.use_property_split = False
            bound_col.use_property_decorate = False
            bound_col.label(text="Boundary", text_ctxt=I18N_DEFAULT_CTXT)
            bound_col.prop(props, "boundary_strength")
            if props.algorithm_mode != "TENSION":
                bound_col.prop(props, "boundary_hc_blend")

        layout.separator()

        action_box = layout.box()
        row = action_box.row(align=True)

        if has_faceset:
            select_op_row = row.row(align=True)
            select_op_row.enabled = in_edit_mode
            select_op_row.operator(
                "mesh.cellocut_select_faceset_boundaries",
                icon="RESTRICT_SELECT_OFF",
                text="Select FaceSet Boundaries",
                text_ctxt=I18N_DEFAULT_CTXT,
            )

        create_op_row = row.row(align=True)
        create_op_row.enabled = in_edit_mode
        create_op_row.operator(
            "mesh.cellocut_create_facesets_from_edges",
            icon="MOD_MASK",
            text="Create FaceSets from Edges",
            text_ctxt=I18N_DEFAULT_CTXT,
        )

        if not in_edit_mode and not has_faceset:
            action_box.label(
                text="Enter Edit Mode, select edges, then create Face Sets",
                text_ctxt=I18N_DEFAULT_CTXT,
                icon=STATUS_ICON,
            )

        if not has_selection:
            action_box.label(text="抛光整个网格 · 保留拓扑", icon="INFO")
        if in_edit_mode and has_selection:
            if bm.verts.layers.float.get(".sculpt_mask") is not None:
                action_box.label(text="面和顶点选区会覆盖雕刻蒙版", icon="INFO")
            action_box.label(
                text="Polish selected elements only",
                text_ctxt=I18N_DEFAULT_CTXT,
                icon=STATUS_ICON,
            )

        row = action_box.row(align=True)
        row.scale_y = 1.75
        row.operator(
            "mesh.cellocut_polish_groups",
            icon="NONE",
            text="Polish",
            text_ctxt=I18N_DEFAULT_CTXT,
        )
