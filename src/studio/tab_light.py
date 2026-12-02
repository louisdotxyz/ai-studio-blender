# SPDX-License-Identifier: GPL-3.0-or-later
"""The Environment tab: scene presets, lights, World / HDRI, background, floor, other add-ons."""

import math
import os

import bpy
from bpy.props import (BoolProperty, FloatProperty, IntProperty, StringProperty)
from bpy.types import Menu, Operator, Panel

from . import (addons, api, background, env_ui, hdri, light_paint, light_ui, lights, presets_io,
               runner)
from .ui_common import (LIGHT_TAB_ORDER, _SidebarPanel, _report_value_error, _select_only, _unpin, section,
                        studio_tab)


class STUDIO_OT_select_light(Operator):
    bl_idname = "studio.select_light"
    bl_label = "Select Light"
    bl_description = "Show the settings of this light (click again to close) and select it in the viewport"
    bl_options = {'UNDO', 'INTERNAL'}

    name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        obj = bpy.data.objects.get(self.name)
        if obj is None or obj.type != 'LIGHT':
            return {'CANCELLED'}
        rs = context.scene.studio
        if rs.active_light == obj and context.active_object != obj:
            rs.active_light = None   # close the details
            return {'FINISHED'}
        rs.active_light = obj
        _select_only(context, obj)
        return {'FINISHED'}


class STUDIO_OT_add_light(Operator):
    bl_idname = "studio.add_light"
    bl_label = "New Light"
    bl_description = ("Adds an area light front left, aimed at the orbit object "
                      "(or the 3D cursor if no orbit object is picked)")
    bl_options = {'UNDO'}

    def execute(self, context):
        scene = context.scene
        rs = scene.studio
        obj = lights.add_light(scene, rs.light_orbit_target)
        rs.active_light = obj
        _select_only(context, obj)
        return {'FINISHED'}


class STUDIO_OT_duplicate_light(Operator):
    bl_idname = "studio.duplicate_light"
    bl_label = "Duplicate Light"
    bl_description = "Duplicates the light (like Shift+D) and edits the copy"
    bl_options = {'UNDO'}

    name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        scene = context.scene
        rs = scene.studio
        src = bpy.data.objects.get(self.name) if self.name else rs.active_light
        if src is None or src.type != 'LIGHT':
            return {'CANCELLED'}
        obj = lights.duplicate_light(scene, src)
        rs.active_light = obj
        _select_only(context, obj)
        return {'FINISHED'}


class STUDIO_OT_light_preset(Operator):
    bl_idname = "studio.light_preset"
    bl_label = "Light Preset"
    bl_description = ("Places the lights of this preset around the light orbit object (or the 3D cursor), "
                      "relative to the active camera. Replaces the lights of the previous preset, "
                      "your own lights stay")
    bl_options = {'UNDO', 'INTERNAL'}

    name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        scene = context.scene
        rs = scene.studio
        spec = lights.preset(self.name)
        if spec is None:
            self.report({'ERROR'}, "Preset %r not found" % self.name)
            return {'CANCELLED'}
        created = _report_value_error(self, lambda: lights.apply_setup(scene, rs.light_orbit_target, spec))
        if not created:
            return {'CANCELLED'}
        rs.active_light = created[0]
        return {'FINISHED'}


class STUDIO_OT_light_slot(Operator):
    bl_idname = "studio.light_slot"
    bl_label = "Light Preset"
    bl_options = {'UNDO', 'INTERNAL'}

    index: IntProperty(min=1, max=lights.SLOTS, options={'HIDDEN', 'SKIP_SAVE'})
    action: StringProperty(default="APPLY", options={'HIDDEN', 'SKIP_SAVE'})   # APPLY / SAVE / CLEAR
    name: StringProperty(name="Name", options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        spec = lights.slots()[properties.index - 1]
        if properties.action == "SAVE":
            return ("Save the lights of the scene in slot %d" % properties.index
                    + (" (replaces %s)" % spec["name"] if spec else ""))
        if properties.action == "CLEAR":
            return "Empty slot %d (the lights in the scene stay)" % properties.index
        if spec is None:
            return ("Empty: set up the lights (yourself or with Claude, e.g. from a reference photo), "
                    "then click here to keep them in slot %d" % properties.index)
        return "%s: %d lights. Replaces the lights of the previous preset, your own lights stay" % (
            spec["name"], len(spec.get("lights", [])))

    def invoke(self, context, event):
        spec = lights.slots()[self.index - 1]
        if self.action == "APPLY" and spec is None:
            self.action = "SAVE"
        if self.action == "SAVE":
            if not lights.setup_lights(context.scene):
                self.report({'ERROR'}, "No lights in the scene yet: add some first (or ask Claude)")
                return {'CANCELLED'}
            self.name = (spec or {}).get("name") or current_preset(context.scene) or "Preset %d" % self.index
            return context.window_manager.invoke_props_dialog(self, title="Light Preset %d" % self.index)
        if self.action == "CLEAR":
            return context.window_manager.invoke_confirm(self, event, title="Empty slot %d?" % self.index)
        return self.execute(context)

    def execute(self, context):
        scene = context.scene
        rs = scene.studio
        if self.action == "SAVE":
            name = self.name.strip() or "Preset %d" % self.index
            spec = _report_value_error(self, lambda: lights.setup_from_scene(scene, rs.light_orbit_target, name))
            if spec is None:
                return {'CANCELLED'}
            lights.save_slot(self.index, spec)
            for obj in lights.setup_lights(scene):
                obj[lights.PRESET_KEY] = name
            self.report({'INFO'}, "Slot %d: %s" % (self.index, name))
            return {'FINISHED'}
        if self.action == "CLEAR":
            lights.clear_slot(self.index)
            return {'FINISHED'}
        spec = lights.slots()[self.index - 1]
        if spec is None:
            return {'CANCELLED'}
        created = _report_value_error(self, lambda: lights.apply_setup(scene, rs.light_orbit_target, spec))
        if not created:
            return {'CANCELLED'}
        rs.active_light = created[0]
        return {'FINISHED'}


class STUDIO_OT_light_level_reset(Operator):
    bl_idname = "studio.light_level_reset"
    bl_label = "Reset Brightness"
    bl_description = "All lights back to the brightness of their preset (0 EV)"
    bl_options = {'UNDO', 'INTERNAL'}

    def execute(self, context):
        lights.set_level(context.scene, 0.0)
        return {'FINISHED'}


class STUDIO_OT_light_preset_save(Operator):
    bl_idname = "studio.light_preset_save"
    bl_label = "Save Light Setup"
    bl_description = ("Saves all lights of the scene as a preset (available in every blend file). "
                      "Positions are stored relative to the light orbit object and the camera")
    bl_options = {'UNDO'}

    name: StringProperty(name="Name", default="My Setup")

    @classmethod
    def poll(cls, context):
        return any(o.type == 'LIGHT' for o in context.scene.objects)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        scene = context.scene
        name = self.name.strip() or "My Setup"
        if name in lights.BUILTIN_PRESETS:
            self.report({'ERROR'}, "%r is a built-in preset, pick another name" % name)
            return {'CANCELLED'}
        spec = _report_value_error(
            self, lambda: lights.setup_from_scene(scene, scene.studio.light_orbit_target, name))
        if spec is None:
            return {'CANCELLED'}
        lights.save_preset(spec)
        # These lights are now the current setup: the next preset replaces them.
        for obj in lights.scene_lights(scene):
            obj[lights.PRESET_KEY] = name
        self.report({'INFO'}, "Saved %r" % name)
        return {'FINISHED'}


class STUDIO_OT_light_preset_delete(Operator):
    bl_idname = "studio.light_preset_delete"
    bl_label = "Delete Preset"
    bl_description = "Delete this saved preset (the lights in the scene stay)"
    bl_options = {'INTERNAL'}

    name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        lights.delete_preset(self.name)
        return {'FINISHED'}


class STUDIO_OT_light_setup(Operator):
    bl_idname = "studio.light_setup"
    bl_label = "Apply Light Setup"
    bl_description = "Applies a light setup given as JSON (e.g. from Claude) and saves it as a preset"
    bl_options = {'UNDO'}

    spec: StringProperty(name="Setup (JSON)", options={'SKIP_SAVE'})
    save: BoolProperty(name="Save as Preset", default=True, options={'SKIP_SAVE'})

    def execute(self, context):
        created = _report_value_error(self, lambda: api.light_setup(self.spec, context.scene, self.save))
        if not created:
            return {'CANCELLED'}
        self.report({'INFO'}, "%d lights created" % len(created))
        return {'FINISHED'}


class STUDIO_OT_hdri_apply(Operator):
    bl_idname = "studio.hdri_apply"
    bl_label = "Use HDRI"
    bl_description = "Use this HDRI as the world of the scene"
    bl_options = {'UNDO', 'INTERNAL'}

    path: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        try:
            hdri.apply(context.scene, self.path, context.scene.studio)
        except RuntimeError as ex:
            self.report({'ERROR'}, str(ex))
            return {'CANCELLED'}
        return {'FINISHED'}


class STUDIO_OT_hdri_favorite(Operator):
    bl_idname = "studio.hdri_favorite"
    bl_label = "Favorite"
    bl_description = "Mark or unmark as favorite (shared by all blend files)"
    bl_options = {'INTERNAL'}

    path: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        hdri.toggle_favorite(self.path)
        return {'FINISHED'}


class STUDIO_OT_hdri_refresh(Operator):
    bl_idname = "studio.hdri_refresh"
    bl_label = "Refresh"
    bl_description = "Read the HDRI folder again and copy new BlenderKit HDRIs into it"

    def execute(self, context):
        p = runner.prefs(context)
        folder = p.hdri_folder if p else ""
        copied = hdri.import_blenderkit(folder, wait=True)
        hdri.scan(folder)
        if copied:
            self.report({'INFO'}, "%d HDRI(s) from BlenderKit added" % copied)
        return {'FINISHED'}


class STUDIO_OT_world_restore(Operator):
    bl_idname = "studio.world_restore"
    bl_label = "Original World"
    bl_description = "Switch back to the world the scene had before the HDRI"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.scene.world == hdri.hdri_world() and context.scene.world is not None

    def execute(self, context):
        hdri.restore(context.scene, context.scene.studio)
        return {'FINISHED'}


LIGHT_ICONS = {'POINT': 'LIGHT_POINT', 'SUN': 'LIGHT_SUN', 'SPOT': 'LIGHT_SPOT', 'AREA': 'LIGHT_AREA'}


# name: Principled BSDF values
class STUDIO_OT_light_focus_selection(Operator):
    bl_idname = "studio.light_focus_selection"
    bl_label = "Aim at Selection"
    bl_description = ("Aim the light setup at the selected object. With several objects: at the center of "
                      "all of them together (an empty \"AI Studio Focus\" marks it)")
    bl_options = {'UNDO'}

    def execute(self, context):
        subject = lights.focus_selection(context.scene, context.selected_objects)
        if subject is None:
            self.report({'WARNING'}, "Select one or more objects first")
            return {'CANCELLED'}
        context.scene.studio.light_orbit_target = subject
        return {'FINISHED'}


class STUDIO_OT_show_world(Operator):
    bl_idname = "studio.show_world"
    bl_label = "Show World"
    bl_description = ("Make the World visible as background: Film Transparent off, World visible to the camera, "
                      "strength above 0, viewport compositor off and viewports using the scene World")
    bl_options = {'UNDO'}

    def execute(self, context):
        background.fix_world(context.scene)
        return {'FINISHED'}


class STUDIO_OT_toggle_light(Operator):
    bl_idname = "studio.toggle_light"
    bl_label = "Light On/Off"
    bl_description = "Switch the light on or off (viewport and render)"
    bl_options = {'UNDO', 'INTERNAL'}

    name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        obj = bpy.data.objects.get(self.name)
        if obj is None or obj.type != 'LIGHT':
            return {'CANCELLED'}
        off = not obj.hide_render
        obj.hide_render = off
        obj.hide_viewport = off
        return {'FINISHED'}


class STUDIO_OT_hdri_step(Operator):
    bl_idname = "studio.hdri_step"
    bl_label = "Next HDRI"
    bl_description = "Switch to the previous or next HDRI of the folder"
    bl_options = {'UNDO', 'INTERNAL'}

    direction: IntProperty(options={'HIDDEN', 'SKIP_SAVE'}, default=1)

    def execute(self, context):
        p = runner.prefs(context)
        paths = hdri.files(p.hdri_folder if p else "")
        if not paths:
            return {'CANCELLED'}
        current = hdri.current_path(context.scene)
        norm = [os.path.normpath(x) for x in paths]
        index = norm.index(current) + self.direction if current in norm else (0 if self.direction > 0 else -1)
        hdri.apply(context.scene, paths[index % len(paths)], context.scene.studio)
        return {'FINISHED'}


class STUDIO_OT_lights_adjust(Operator):
    bl_idname = "studio.lights_adjust"
    bl_label = "All Lights"
    bl_description = "Change all lights of the scene together"
    bl_options = {'UNDO', 'INTERNAL'}

    what: StringProperty(default="POWER")   # POWER / SOFT / KELVIN
    value: FloatProperty(default=1.0)

    @classmethod
    def description(cls, context, properties):
        if properties.what == "POWER":
            return "All lights × %g" % properties.value
        if properties.what == "SOFT":
            return "All shadows softer" if properties.value > 1 else "All shadows harder"
        return "All lights %d K" % properties.value if properties.value else "Color temperature off (light colors)"

    def execute(self, context):
        objs = lights.scene_lights(context.scene)
        for obj in objs:
            data = obj.data
            if self.what == "POWER":
                data.energy *= self.value
            elif self.what == "SOFT":
                if data.type == 'AREA':
                    data.size *= self.value
                    data.size_y *= self.value
                elif data.type == 'SUN':
                    data.angle = min(math.radians(30), data.angle * self.value)
                else:
                    data.shadow_soft_size *= self.value
            elif self.what == "KELVIN":
                data.use_temperature = self.value > 0
                if self.value > 0:
                    data.temperature = self.value
        self.report({'INFO'}, "%d lights changed" % len(objs))
        return {'FINISHED'}


BOUNCE_PRESETS = {
    "Fast": dict(max_bounces=4, diffuse_bounces=2, glossy_bounces=2, transmission_bounces=4, volume_bounces=0,
                 transparent_max_bounces=8, caustics_reflective=False, caustics_refractive=False),
    "Standard": dict(max_bounces=12, diffuse_bounces=4, glossy_bounces=4, transmission_bounces=12,
                     volume_bounces=0, transparent_max_bounces=8, caustics_reflective=True,
                     caustics_refractive=True),
    "Glass": dict(max_bounces=24, diffuse_bounces=4, glossy_bounces=8, transmission_bounces=24, volume_bounces=2,
                  transparent_max_bounces=16, caustics_reflective=True, caustics_refractive=True),
}


class STUDIO_OT_bounces_preset(Operator):
    bl_idname = "studio.bounces_preset"
    bl_label = "Light Paths"
    bl_description = "Cycles light bounces: Fast (quick, darker glass), Standard, Glass (clean glass and liquids)"
    bl_options = {'UNDO', 'INTERNAL'}

    name: StringProperty(default="Standard")

    def execute(self, context):
        cy = context.scene.cycles
        for key, value in BOUNCE_PRESETS.get(self.name, {}).items():
            if hasattr(cy, key):
                setattr(cy, key, value)
        return {'FINISHED'}


def _bounce_preset(cy):
    return next((n for n, v in BOUNCE_PRESETS.items()
                 if all(getattr(cy, k, None) == x for k, x in v.items())), "")


class STUDIO_PT_light_settings(Panel):
    """Gear menu in the Light tab: all lights together, shadows and light bounces."""
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_label = "Light Settings"
    bl_ui_units_x = 14

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        box = layout.box()
        box.label(text="All Lights (%d)" % len(lights.scene_lights(scene)), icon='LIGHT')
        box.prop(scene.studio, "light_level", slider=True)
        row = box.row(align=True)
        split = row.split(factor=0.3, align=True)
        split.label(text="Shadows")
        sub = split.row(align=True)
        op = sub.operator(STUDIO_OT_lights_adjust.bl_idname, text="Harder")
        op.what, op.value = "SOFT", 1 / 1.5
        op = sub.operator(STUDIO_OT_lights_adjust.bl_idname, text="Softer")
        op.what, op.value = "SOFT", 1.5
        row = box.row(align=True)
        split = row.split(factor=0.3, align=True)
        split.label(text="Color")
        sub = split.row(align=True)
        for kelvin in (2700, 4000, 5600, 6500, 8000):
            op = sub.operator(STUDIO_OT_lights_adjust.bl_idname, text="%gK" % (kelvin / 1000))
            op.what, op.value = "KELVIN", kelvin
        op = sub.operator(STUDIO_OT_lights_adjust.bl_idname, text="", icon='X')
        op.what, op.value = "KELVIN", 0

        box = layout.box()
        box.label(text="Lights aim at", icon='PIVOT_CURSOR')
        row = box.row(align=True)
        rs = scene.studio
        row.prop(rs, "light_orbit_target", text="", placeholder="3D Cursor")
        row.operator(STUDIO_OT_light_focus_selection.bl_idname, text="", icon='RESTRICT_SELECT_OFF')
        current = current_preset(scene)
        row = box.row(align=True)
        row.operator(STUDIO_OT_light_preset_save.bl_idname, text="Save Light Preset", icon='ADD')
        if current and current in lights.saved_presets():
            row.operator(STUDIO_OT_light_preset_delete.bl_idname, text="", icon='TRASH').name = current
        layout.operator(light_ui.STUDIO_OT_light_mirror.bl_idname, text="Mirror All Lights",
                        icon='MOD_MIRROR').everything = True
        presets_io.draw(layout.box())
        addons.draw_list(layout)

        box = layout.box()
        box.label(text="Shadows & Bounces", icon='LIGHT_SUN')
        if scene.render.engine != 'CYCLES':
            box.label(text="Light bounces are a Cycles setting", icon='INFO')
            return
        cy = scene.cycles
        current = _bounce_preset(cy)
        row = box.row(align=True)
        for name in BOUNCE_PRESETS:
            row.operator(STUDIO_OT_bounces_preset.bl_idname, text=name, depress=name == current,
                         translate=False).name = name   # Blender's own catalog: "Fast" → "Einfügen"
        col = box.column(align=True)
        col.prop(cy, "max_bounces", text="Total")
        row = col.row(align=True)
        row.prop(cy, "diffuse_bounces", text="Diffuse")
        row.prop(cy, "glossy_bounces", text="Glossy")
        col.prop(cy, "transmission_bounces", text="Transmission")
        row = box.row(align=True)
        row.prop(cy, "caustics_reflective", text="Reflective Caustics", toggle=True)
        row.prop(cy, "caustics_refractive", text="Refractive Caustics", toggle=True)
        box.prop(cy, "sample_clamp_indirect", text="Clamp Indirect")


def current_preset(scene):
    """Name of the preset the lights in the scene come from ("" if none)."""
    names = [o.get(lights.PRESET_KEY) for o in lights.scene_lights(scene) if o.get(lights.PRESET_KEY)]
    return max(set(names), key=names.count) if names else ""


class STUDIO_MT_light_presets(Menu):
    bl_idname = "STUDIO_MT_light_presets"
    bl_label = "Light Presets"

    def draw(self, context):
        layout = self.layout
        current = current_preset(context.scene)
        for name in lights.BUILTIN_PRESETS:
            layout.operator(STUDIO_OT_light_preset.bl_idname, text=name,
                            icon='CHECKMARK' if name == current else 'BLANK1').name = name
        saved = sorted(lights.saved_presets())
        if saved:
            layout.separator()
            for name in saved:
                layout.operator(STUDIO_OT_light_preset.bl_idname, text=name,
                                icon='CHECKMARK' if name == current else 'BLANK1').name = name


class STUDIO_MT_light_more(Menu):
    """Behind the five slots: templates, light presets saved by name, save these lights by name."""
    bl_idname = "STUDIO_MT_light_more"
    bl_label = "More Light Presets"

    def draw(self, context):
        layout = self.layout
        current = current_preset(context.scene)
        for name in list(lights.BUILTIN_PRESETS) + sorted(lights.saved_presets()):
            layout.operator(STUDIO_OT_light_preset.bl_idname, text=name, translate=False,
                            icon='CHECKMARK' if name == current else 'BLANK1').name = name
        layout.separator()
        layout.operator(STUDIO_OT_light_preset_save.bl_idname, text="Save These Lights by Name …", icon='ADD')
        if current and current in lights.saved_presets():
            layout.operator(STUDIO_OT_light_preset_delete.bl_idname, text="Delete %s" % current,
                            icon='TRASH', translate=False).name = current


class STUDIO_MT_light_slot_edit(Menu):
    """Save the lights in a slot or empty one."""
    bl_idname = "STUDIO_MT_light_slot_edit"
    bl_label = "Light Preset Slots"

    def draw(self, context):
        layout = self.layout
        found = lights.slots()
        layout.label(text="Keep these lights in")
        for i, spec in enumerate(found, 1):
            op = layout.operator(STUDIO_OT_light_slot.bl_idname, translate=False, icon='IMPORT',
                                 text="%d  %s" % (i, spec["name"] if spec else "(empty)"))
            op.index, op.action = i, "SAVE"
        if any(found):
            layout.separator()
            for i, spec in enumerate(found, 1):
                if spec:
                    op = layout.operator(STUDIO_OT_light_slot.bl_idname, text="Empty %d  %s" % (i, spec["name"]),
                                         icon='TRASH', translate=False)
                    op.index, op.action = i, "CLEAR"


def draw_light_presets(layout, scene):
    """The five light presets as buttons (empty ones save the lights you have), then the brightness of all."""
    box = layout.box()
    current = current_preset(scene)
    head = box.row(align=True)
    head.label(text="Light Presets", icon='LIGHT')
    head.menu(STUDIO_MT_light_slot_edit.bl_idname, text="", icon='FILE_TICK')
    head.menu(STUDIO_MT_light_more.bl_idname, text="", icon='DOWNARROW_HLT')
    grid = box.grid_flow(row_major=True, columns=lights.SLOTS, even_columns=True, align=True)
    grid.scale_y = 1.3
    for i, spec in enumerate(lights.slots(), 1):
        cell = grid.row(align=True)
        if spec:
            op = cell.operator(STUDIO_OT_light_slot.bl_idname, text=spec["name"], translate=False,
                               depress=spec["name"] == current)
        else:
            cell.active = False
            op = cell.operator(STUDIO_OT_light_slot.bl_idname, text=str(i), icon='ADD')
        op.index, op.action = i, "APPLY"
    if lights.scene_lights(scene):
        row = box.row(align=True)
        row.prop(scene.studio, "light_level", slider=True)
        if abs(lights.get_level(scene)) > 1e-3:
            row.operator(STUDIO_OT_light_level_reset.bl_idname, text="", icon='LOOP_BACK')


def draw_scene_presets(layout, scene):
    """Whole scene (lights, World, backdrop, look): its own section, closed, apart from the light presets."""
    from . import environment
    box, head, is_open = section(layout, "scene_presets", "Scene Presets", 'SCENE_DATA', default_open=False)
    current = scene.studio.scene_preset
    if current:
        sub = head.row(align=True)
        sub.active = False
        sub.label(text=current, translate=False)
    head.operator(env_ui.STUDIO_OT_scene_preset_save.bl_idname, text="", icon='ADD')
    if not is_open:
        return
    note = box.row()
    note.active = False
    note.label(text="Lights, World, backdrop and look together")
    grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
    for name in environment.BUILTIN_SCENES:
        grid.operator(env_ui.STUDIO_OT_scene_preset.bl_idname, text=name, translate=False,
                      depress=name == current).name = name
    mine = sorted(environment.saved_scenes())
    if mine:
        sub = box.row()
        sub.active = False
        sub.label(text="Mine")
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for name in mine:
            grid.operator(env_ui.STUDIO_OT_scene_preset.bl_idname, text=name, translate=False,
                          depress=name == current).name = name
        if current in mine:
            box.operator(env_ui.STUDIO_OT_scene_preset_delete.bl_idname, text="Delete %s" % current,
                         icon='TRASH', translate=False).name = current


class STUDIO_MT_hdris(Menu):
    bl_idname = "STUDIO_MT_hdris"
    bl_label = "Environment"

    def draw(self, context):
        layout = self.layout
        p = runner.prefs(context)
        layout.operator(STUDIO_OT_world_restore.bl_idname, text="Original World", icon='WORLD')
        paths = hdri.files(p.hdri_folder if p else "")
        if paths:
            layout.separator()
        flow = layout.column_flow(columns=max(1, (len(paths) + 19) // 20))
        for path in paths:
            icon = hdri.preview_icon(path)
            op = flow.operator(STUDIO_OT_hdri_apply.bl_idname, text=hdri.display_name(path),
                               icon_value=icon) if icon else \
                flow.operator(STUDIO_OT_hdri_apply.bl_idname, text=hdri.display_name(path), icon='IMAGE')
            op.path = path
        if not paths:
            layout.label(text="No HDRIs in the folder", icon='INFO')
        layout.separator()
        layout.operator(STUDIO_OT_hdri_refresh.bl_idname, text="Refresh (incl. BlenderKit)", icon='FILE_REFRESH')


class STUDIO_PT_lighting(_SidebarPanel, Panel):
    """The Environment tab in one panel: Scene, Lights, World, Background, Floor, other add-ons.
    Without a header, so it stays at the top of the tab."""
    bl_label = "Lighting"
    studio_tab = 'LIGHT'
    bl_options = {'HIDE_HEADER'}
    bl_order = LIGHT_TAB_ORDER

    def draw(self, context):
        _unpin(self)
        scene = context.scene
        rs = scene.studio
        layout = self.layout

        # The same head as every tab: [presets ▾] [looks A B …] [+ save scene] [settings]
        light_ui.draw_head(layout, scene, STUDIO_PT_light_settings.__name__)
        light_ui.draw_setup_hint(layout, scene)       # files from before: lights per camera

        # The five light presets (filled by you, e.g. with Claude from reference photos) and All Lights
        draw_light_presets(layout, scene)

        # The open light, always here: how a click on the product places it, and its few values
        light_ui.draw_open_light(layout, context)

        # Lights: with light sets those of the camera you look through, by role (Key, Fill, Rim …)
        from . import lightsets
        title = "Lights"
        if lightsets.enabled(scene) and scene.camera is not None:
            title = "Lights · %s" % scene.camera.name
        box, head, is_open = section(layout, "lights", title, 'LIGHT')
        head.menu(light_ui.STUDIO_MT_light_new.bl_idname, text="", icon='ADD')
        if is_open:
            light_ui.draw_list(box, context)

        # World: one line (what it is, how bright); everything else inside
        box, head, is_open = section(layout, "world", "World · All Cameras" if lightsets.enabled(scene) else "World",
                                     'WORLD', default_open=False)
        from . import keys
        keys.button(head, 'WORLD')
        path = hdri.current_path(scene)
        name = {'STUDIO': "Studio", 'SKY': "Sky"}.get(rs.world_mode) or (hdri.display_name(path) if path else "")
        if name:
            sub = head.row(align=True)
            sub.active = False
            sub.label(text=name, translate=rs.world_mode != 'IMAGE')
        if path:
            power = head.row(align=True)
            power.ui_units_x = 4.5
            power.prop(rs, "world_strength", text="")
        if is_open:
            box.row(align=True).prop(rs, "world_mode", expand=True)
            if rs.world_mode == 'STUDIO':
                light_paint.draw_studio(box, scene)
            elif rs.world_mode == 'SKY':
                light_paint.draw_sky(box, scene)
            else:
                _draw_world(box, scene, rs)
            col = box.column(align=True)
            if rs.world_mode == 'STUDIO' and path:
                col.prop(rs, "world_rotation")
            env_ui.draw_world_extras(col, scene, sun=rs.world_mode == 'IMAGE')

        draw_scene_presets(layout, scene)


def _draw_world(box, scene, rs):
    """The World: ◀ dropdown ▶ with the current HDRI, its preview,
    strength and rotation."""
    path = hdri.current_path(scene)
    row = box.row(align=True)
    row.operator(STUDIO_OT_hdri_step.bl_idname, text="", icon='TRIA_LEFT').direction = -1
    if path:
        row.menu(STUDIO_MT_hdris.bl_idname, text=hdri.display_name(path), icon='IMAGE')
    else:
        row.menu(STUDIO_MT_hdris.bl_idname, text=scene.world.name if scene.world else "No World", icon='WORLD')
    row.operator(STUDIO_OT_hdri_step.bl_idname, text="", icon='TRIA_RIGHT').direction = 1
    if path:
        icon = hdri.preview_icon(path)
        if icon:
            box.template_icon(icon_value=icon, scale=6.0)   # preview of the HDRI
        box.prop(rs, "world_rotation")
    elif scene.world is not None and background.world_background_node(scene) is not None:
        box.prop(rs, "world_background_strength", text="Strength")
