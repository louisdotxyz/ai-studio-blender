# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings of AI Studio: scene, camera, light and queue entry properties and the preferences."""

import math

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, PointerProperty, StringProperty)
from bpy.types import PropertyGroup

from . import background, cameras, core, hdri, lights, matpresets, orbit, quality, sync
from .matpresets import _color_input
from .keymaps import SHORTCUTS, _user_keymap_item

# Length fields of camera and light: 1 mm per click on the arrows and per pixel when dragging
# (Blender turns the step of a length into its nearest unit: 0.05 gives millimeters).
FINE_STEP = 0.05


def _get_short_name(self):
    return self.id_data.name


def _set_short_name(self, value):
    cameras.rename(self.id_data, value)


def _cam_value(key, default=0.0):
    def get(self):
        cam = cameras.active_camera(self.id_data)
        if cam is None:
            return default
        owner = cam.data.dof if key == "focus_distance" else cam.data
        return getattr(owner, key)

    def set(self, value):
        cam = cameras.active_camera(self.id_data)
        if cam is not None:
            owner = cam.data.dof if key == "focus_distance" else cam.data
            setattr(owner, key, value)
    return get, set


# ---------------------------------------------------------------------- Data

# (short label, long label, width, height)
FORMAT_PRESETS = (
    ("IG Portrait", "Instagram Portrait", 1080, 1350),
    ("IG Landscape", "Instagram Landscape", 1080, 566),
    ("HD", "HD 16:9", 1920, 1080),
    ("Square", "Square", 1080, 1080),
)


_FORMAT_ITEMS = [('CUSTOM', "Custom Format", "The resolution matches none of the presets", 'NONE', 0)] + [
    ("P%d" % i, "%s (%d × %d)" % (long, w, h), "%d × %d pixels" % (w, h), 'NONE', i + 1)
    for i, (_short, long, w, h) in enumerate(FORMAT_PRESETS)
]


# Aspect ratio: the short side is BASE_SIZE pixels at 1x.
BASE_SIZE = 1080


PPI = 72


def aspect_ratio(width, height):
    """(a, b) as small whole numbers (4:5, 16:9 …); odd sizes get the closest whole-number ratio."""
    target = width / height
    for b in range(1, 33):
        a = round(target * b)
        if a and abs(a / b - target) < 0.004 and a <= 64:
            return a, b
    from fractions import Fraction
    f = Fraction(width, height).limit_denominator(99)
    return max(1, f.numerator), max(1, f.denominator)


def size_for_ratio(a, b):
    """Pixels for the aspect ratio a:b with the short side BASE_SIZE."""
    if a <= 0 or b <= 0:
        return None
    if a >= b:
        return max(4, round(BASE_SIZE * a / b)), BASE_SIZE
    return BASE_SIZE, max(4, round(BASE_SIZE * b / a))


def _current_aspect(settings):
    """The ratio as typed (e.g. 16:9) while it still matches the resolution, otherwise
    the ratio of the resolution (after a preset or a change in the Output panel)."""
    render = settings.id_data.render
    w, h = render.resolution_x, render.resolution_y
    stored = settings.get("aspect_typed")
    if stored and min(stored) >= 1 and abs(stored[0] / stored[1] - w / h) < 0.004:
        return [int(round(v)) for v in stored]
    return list(aspect_ratio(w, h))


def _get_aspect(index):
    def get(settings):
        return _current_aspect(settings)[index]
    return get


def _set_aspect(index):
    def set_(settings, value):
        ratio = _current_aspect(settings)
        ratio[index] = value
        size = size_for_ratio(*ratio)
        if size:
            render = settings.id_data.render
            render.resolution_x, render.resolution_y = size
            settings["aspect_typed"] = ratio
            from . import render_size
            render_size.follow(settings.id_data)     # the chosen render size (1K/2K/4K) stays
            sync.schedule_fit()
    return set_


def _get_format(settings):
    render = settings.id_data.render
    for i, (_s, _l, w, h) in enumerate(FORMAT_PRESETS):
        if (render.resolution_x, render.resolution_y) == (w, h):
            return i + 1
    return 0


def _set_format(settings, value):
    if value <= 0:
        return
    _s, _l, w, h = FORMAT_PRESETS[value - 1]
    render = settings.id_data.render
    render.resolution_x, render.resolution_y = w, h
    sync.schedule_fit()


def _is_camera(_self, obj):
    return obj.type == 'CAMERA'


def _is_not_camera(_self, obj):
    return obj.type != 'CAMERA'


def _is_light(_self, obj):
    return obj.type == 'LIGHT'


def _is_not_camera_or_light(_self, obj):
    return obj.type not in {'CAMERA', 'LIGHT'}


def _has_material(_self, obj):
    return hasattr(obj.data, "materials") and obj.active_material is not None


def _color_pick_update(settings, context):
    """Pipette "Take color from…": copies only the color into the active material."""
    source = settings.color_source
    if source is None:
        return
    target_obj = context.active_object
    src = _color_input(source.active_material)
    dst = _color_input(target_obj.active_material) if target_obj is not None else None
    if src is not None and dst is not None and target_obj != source:
        if src.is_linked:
            print("AI Studio: the picked color comes from a texture, only its default value is copied")
        if dst.is_linked:
            dst.links[0].from_socket.node.id_data.links.remove(dst.links[0])
        dst.default_value = tuple(src.default_value)
    elif source.active_material is not None and target_obj is not None and target_obj.active_material:
        target_obj.active_material.diffuse_color = source.active_material.diffuse_color
    settings.color_source = None


def _material_pick_update(settings, context):
    """Picker in the Material tab: the selected objects take the material of the picked
    object. Then the field empties again, ready for the next pick."""
    source = settings.material_source
    if source is None:
        return
    material = source.active_material
    selected = set(getattr(context, "selected_objects", None) or ())
    if context.active_object is not None:
        selected.add(context.active_object)
    selected.discard(source)
    if material is not None:
        matpresets.assign(material, sorted(selected, key=lambda o: o.name))
    settings.material_source = None



def _farm_sort(self, context):
    from . import renderfarm
    renderfarm.sort_changed(self, context)


def _floor_changed(self, context):
    from . import environment
    environment.on_floor(self, context)


def _floor_look_changed(self, context):
    from . import environment
    environment.on_floor_look(self, context)


def _haze_changed(self, context):
    from . import environment
    environment.on_haze(self, context)

class STUDIO_CameraSettings(PropertyGroup):
    short_name: StringProperty(
        name="Name", description="Rename the camera: \"side\" becomes \"P_side_01\" (Preferences › Studio › "
        "Name Scheme)", get=_get_short_name, set=_set_short_name, options=set())
    use_resolution: BoolProperty(
        name="Resolution per Camera",
        description="Pin the resolution to this camera. When it becomes active, the scene switches to it",
        default=False,
        update=sync.on_use_resolution,
        options=set(),
    )
    resolution_x: IntProperty(name="Width", default=1920, min=4, max=65536, subtype='PIXEL',
                              update=sync.on_camera_resolution, options=set())
    resolution_y: IntProperty(name="Height", default=1080, min=4, max=65536, subtype='PIXEL',
                              update=sync.on_camera_resolution, options=set())
    queue_count: IntProperty(options={'HIDDEN'})   # how often this camera was added to the queue


class STUDIO_Item(PropertyGroup):
    camera: PointerProperty(type=bpy.types.Object, poll=_is_camera)
    # Unique number so the running queue still recognizes entries after they
    # are moved or removed.
    uid: IntProperty(options={'HIDDEN'})
    # What was set when the entry was added ("" in files from before 0.6).
    quality: StringProperty(options={'HIDDEN'})          # 'LOW' / 'HIGH'
    batch: StringProperty(options={'HIDDEN'})            # "Batch_03": several cameras at once go into one folder
    mode: StringProperty(options={'HIDDEN'})             # 'STILL' / 'ANIM'
    number: IntProperty(options={'HIDDEN'})              # "45 grad 3"
    # The camera as it was when added, so the same camera can be added several times.
    has_snapshot: BoolProperty(options={'HIDDEN'})
    # Material variant from Varianten.json, applied only to this entry's render (see variants.py)
    variant: StringProperty(options={'HIDDEN'})
    matrix: FloatVectorProperty(size=16, options={'HIDDEN'})
    lens: FloatProperty(options={'HIDDEN'})
    resolution_x: IntProperty(options={'HIDDEN'})
    resolution_y: IntProperty(options={'HIDDEN'})
    percentage: IntProperty(options={'HIDDEN'})
    # A film: its own frame range (0 / 0 = the scene's) and in how many parts it renders
    frame_start: IntProperty(options={'HIDDEN'})
    frame_end: IntProperty(options={'HIDDEN'})
    parts: IntProperty(default=1, options={'HIDDEN'})
    # A section of the film (its frames go to animation/Frames/<section>/); keep_frames: only the
    # frames from frame_start to frame_end render again, the others stay
    section: StringProperty(options={'HIDDEN'})
    keep_frames: BoolProperty(options={'HIDDEN'})
    redo: BoolProperty(options={'HIDDEN'})          # every frame again (else frames there in its quality stay)
    # this job only (the scene stays): its own size and samples, 0 = the scene's
    job_width: IntProperty(options={'HIDDEN'})
    job_height: IntProperty(options={'HIDDEN'})
    job_samples: IntProperty(options={'HIDDEN'})
    job_folder: StringProperty(options={'HIDDEN'})   # a version of its own: Frames/<section> <this>
    # where it renders: AUTO = stills and short previews on this Mac, longer films on the farm (when on);
    # LOCAL / FARM only when asked for
    where: StringProperty(default='AUTO', options={'HIDDEN'})
    origin: StringProperty(options={'HIDDEN'})     # who sent it: you, the chat, HQ after the preview …


def _pin_changed(self, context):
    from . import world_modes
    world_modes.on_change(self.id_data)


def _item_get(name):
    """A getter of light_items.py, looked up when it is used (that module needs this one)."""
    def get(self):
        from . import light_items
        return getattr(light_items, name)(self)
    return get


def _item_set(name):
    def set_(self, value):
        from . import light_items
        getattr(light_items, name)(self, value)
    return set_


# How a click on the product places the open light (light_paint.py)
PLACE_MODES = (
    ('REFLECTION', "Reflection", "The light's reflection appears where you click"),
    ('ILLUMINATION', "Light", "The light shines straight onto the spot you click"),
    ('RIM', "Rim", "The light comes from behind the spot you click (edge light)"),
    ('SHADE', "Shade", "The spot you click falls into shadow: the light goes to the other side"),
    ('SHADOW', "Shadow", "The product's shadow falls onto the spot you click (click the floor)"),
)


class STUDIO_HdriPin(PropertyGroup):
    """A light on the studio HDRI (World › Studio): a softbox painted into the environment."""
    name: StringProperty(name="Name", default="Light")
    on: BoolProperty(name="On", default=True, update=_pin_changed)
    horizontal: FloatProperty(name="Left / Right", description="Around the product: 0° = from the camera, "
                              "negative = left", subtype='ANGLE', default=-0.785, soft_min=-math.pi,
                              soft_max=math.pi, update=_pin_changed)
    vertical: FloatProperty(name="Height", description="0° = at the horizon, 90° = straight from above",
                            subtype='ANGLE', default=0.61, min=-math.pi / 2, max=math.pi / 2, update=_pin_changed)
    width: FloatProperty(name="Width", subtype='ANGLE', default=0.87, min=0.02, max=math.pi, update=_pin_changed)
    height: FloatProperty(name="Height", subtype='ANGLE', default=0.7, min=0.02, max=math.pi, update=_pin_changed)
    strength: FloatProperty(name="Brightness", default=8.0, min=0.0, soft_max=50.0, update=_pin_changed)
    softness: FloatProperty(name="Softness", description="0 = hard edge, 1 = fades out from the middle",
                            subtype='FACTOR', default=0.35, min=0.0, max=1.0, update=_pin_changed)
    shape: EnumProperty(name="Shape", items=(('RECT', "Rectangle", "A softbox"), ('ROUND', "Round", "A round light")),
                        default='RECT', update=_pin_changed)
    color: FloatVectorProperty(name="Color", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                               default=(1.0, 1.0, 1.0), update=_pin_changed)
    size: FloatProperty(name="Size", description="How big the light is (width and height together)",
                        subtype='ANGLE', min=0.02, max=math.pi, get=_item_get("get_pin_size"),
                        set=_item_set("set_pin_size"), options=set())
    kelvin: FloatProperty(name="Color Temperature", description="Warm (2700 K) to cool (8000 K) light",
                          min=1000.0, max=20000.0, soft_min=2000.0, soft_max=10000.0, step=10000, precision=0,
                          get=_item_get("get_pin_kelvin"), set=_item_set("set_pin_kelvin"), options=set())


class STUDIO_Look(PropertyGroup):
    """A lighting mood of this file (looks.py): its name and everything it holds, as JSON."""
    name: StringProperty(name="Name", default="A")
    data: StringProperty(options={'HIDDEN'})


def _world_mode_changed(self, context):
    from . import world_modes
    world_modes.on_mode(context.scene)


def _sky_changed(self, context):
    from . import world_modes
    world_modes.on_sky(context.scene)


class STUDIO_MotionStep(PropertyGroup):
    """One step of a section's chain (Camera tab · Motion): a preset over some frames."""
    section: StringProperty(name="Section", options=set())
    preset: EnumProperty(name="Preset", items=lambda _s, _c: _motion_items(), options=set())
    frames: IntProperty(name="Frames", description="How long this step lasts (0 = to the end of the section)",
                        default=24, min=0, soft_max=480, options=set())
    amount: FloatProperty(name="Amount", description="How strong (degrees, % of the distance or frames)",
                          default=0.0, options=set())
    reverse: BoolProperty(name="Other Way", description="The other direction (left, down, from white)",
                          default=False, options=set())


class STUDIO_CutItem(PropertyGroup):
    """How a section goes into the next one (Video Editor · Studio): changed in place on the strips."""
    section: StringProperty(name="Section", options=set())
    transition: EnumProperty(name="Transition", description="Into the next section", options=set(),
                             update=lambda s, _c: _cut_changed(s),
                             items=(('CUT', "Cut", "A hard cut", 'IPO_CONSTANT', 0),
                                    ('CROSS', "Cross", "Blend into the next section", 'IPO_EASE_IN_OUT', 1),
                                    ('BLACK', "Black", "Through black", 'RADIOBUT_ON', 2),
                                    ('WHITE', "White", "Through white", 'RADIOBUT_OFF', 3)))
    frames: IntProperty(name="Frames", description="How long the transition lasts", default=12, min=1,
                        max=240, options=set(), update=lambda s, _c: _cut_changed(s))
    hold: IntProperty(name="Hold", description="Frames the last image stands still after the section "
                      "(0 = none)", default=0, min=0, soft_max=240, options=set(),
                      update=lambda s, _c: _cut_changed(s))
    camera_lock: BoolProperty(name="Lock Camera", description="The section keeps this camera: changed on its "
                              "marker by hand or by a tool, it is set back", default=False, options=set())
    camera: PointerProperty(type=bpy.types.Object, poll=_is_camera, name="Locked Camera")
    shared_ok: BoolProperty(name="Shared Camera is Fine", description="This section uses the camera of another "
                            "section on purpose", default=False, options=set())


def _cut_changed(item):
    """A section's transition or hold (or the music) changed: in place, on the strips as they are."""
    from . import cut
    cut.apply_soon(item.id_data, getattr(item, "section", None) or None)


def _tracks():
    from . import anim_tracks
    return anim_tracks


def _motion_items():
    from . import motion
    return motion.PRESET_ITEMS


def _motion_preset_changed(settings):
    """A new preset shows its own strength (360°, 60 % …), to change from there."""
    from . import motion
    settings.motion_amount = motion.amount_of(settings.motion_preset)


class STUDIO_Shot(PropertyGroup):
    """A shot (Render tab): camera + scene preset + material variant + quality."""
    name: StringProperty(name="Name", default="Shot")
    camera: PointerProperty(type=bpy.types.Object, poll=_is_camera, name="Camera")
    scene_preset: StringProperty(name="Scene Preset", description="Applied before this shot renders "
                                 "(empty: the scene as it is)")
    variant: StringProperty(name="Variant", description="Material variant from Varianten.json (empty: none)")
    quality: EnumProperty(name="Quality", items=(('LOW', "Low", "Preview quality"), ('HIGH', "High", "Final quality")),
                          default='HIGH')


class STUDIO_LightSettings(PropertyGroup):
    """Per light (Object.studio_light): its own target and height."""
    short_name: StringProperty(
        name="Name", description="Rename the light: \"key\" becomes \"A_key_01\" (Preferences › Studio › "
        "Name Scheme)", get=_get_short_name, set=_set_short_name, options=set())
    target: PointerProperty(
        type=bpy.types.Object, poll=_is_not_camera_or_light, update=lights.on_light_target,
        name="Target", description="This light points at this object. Empty = the setup's object")
    lift: FloatProperty(subtype='DISTANCE', options={'HIDDEN'})
    height: FloatProperty(
        name="Height", description="The light and the point it looks at move up or down together",
        step=FINE_STEP, precision=3, subtype='DISTANCE', get=lights.get_light_height, set=lights.set_light_height, options=set())
    # the same few values for every kind of light (light_items.py)
    size: FloatProperty(name="Size", description="How big the light is: bigger gives softer shadows and wider "
                        "reflections", subtype='DISTANCE', min=0.001, soft_max=10.0, step=FINE_STEP, precision=3,
                        get=_item_get("get_light_size"), set=_item_set("set_light_size"), options=set())
    softness: FloatProperty(name="Softness", description="0 = the light shines straight ahead with a hard edge, "
                            "1 = it spreads to all sides", subtype='FACTOR', min=0.0, max=1.0,
                            get=_item_get("get_light_softness"), set=_item_set("set_light_softness"), options=set())
    kelvin: FloatProperty(name="Color Temperature", description="Warm (2700 K) to cool (8000 K) light",
                          min=1000.0, max=20000.0, soft_min=2000.0, soft_max=10000.0, step=10000, precision=0,
                          get=_item_get("get_light_kelvin"), set=_item_set("set_light_kelvin"), options=set())


def _look_changed(settings, context):
    from . import look
    look.on_change(settings, context)


def _edit_changed(self, context):
    from . import image_edit
    image_edit.changed()


class STUDIO_Settings(PropertyGroup):
    items: CollectionProperty(type=STUDIO_Item)
    shots: CollectionProperty(type=STUDIO_Shot)
    motion_steps: CollectionProperty(type=STUDIO_MotionStep)
    cut_items: CollectionProperty(type=STUDIO_CutItem)
    # Output presets (gear menu in the Queue tab)
    still_format: EnumProperty(
        name="Still Format",
        items=[('PNG', "PNG", "Lossless, with alpha"), ('JPEG', "JPG", "Small files, no alpha"),
               ('TIFF', "TIFF", "Lossless, for print and editing"), ('EXR', "EXR", "HDR, for compositing")],
        default='PNG')
    still_depth: EnumProperty(
        name="Bit Depth",
        items=[('8', "8 Bit", "Standard"), ('16', "16 Bit", "More headroom for editing (PNG, TIFF, EXR half)"),
               ('32', "32 Bit", "Full float (EXR)")],
        default='8')
    jpeg_quality: IntProperty(name="JPG Quality", subtype='PERCENTAGE', min=10, max=100, default=92)
    anim_format: EnumProperty(
        name="Animation Format",
        items=[('PNG_SEQ', "PNG Frames", "One PNG per frame, lossless"),
               ('JPEG_SEQ', "JPG Frames", "One JPG per frame, small"),
               ('EXR_SEQ', "EXR Frames", "One EXR per frame, for compositing"),
               ('MP4', "MP4 (H.264)", "One video file, plays everywhere"),
               ('PRORES', "ProRes (.mov)", "One video file for editing (large)")],
        default='PNG_SEQ')
    video_quality: EnumProperty(
        name="Video Quality",
        items=[('LOW', "Low", "Small file, for previews"), ('MEDIUM', "Medium", "Smaller file"),
               ('HIGH', "High", "Recommended"), ('PERC_LOSSLESS', "Lossless", "Visually lossless, large file")],
        default='HIGH')
    low_fast_light: BoolProperty(
        name="Fast Light", default=False,
        description="Low Quality: at most 3 light bounces, no caustics, no motion blur (faster, light a bit flatter)")
    low_simplify: BoolProperty(
        name="Simplify", default=False,
        description="Low Quality: subdivision at most 1, textures at most 1024 px (faster, less memory)")
    low_denoise: BoolProperty(name="Denoise", description="Always denoise Low Quality renders (Cycles)",
                              default=True)
    # Render quality per kind (quality.py): High and Low, for stills and for animations
    q_still_high: PointerProperty(type=quality.STUDIO_Quality)
    q_still_low: PointerProperty(type=quality.STUDIO_Quality)
    q_anim_high: PointerProperty(type=quality.STUDIO_Quality)
    q_anim_low: PointerProperty(type=quality.STUDIO_Quality)
    quality_ready: BoolProperty(options={'HIDDEN'})
    quality_view: EnumProperty(
        name="Render Settings For", options=set(),
        items=[('STILL', "Stills", "High and Low Quality of still images", 'IMAGE_DATA', 0),
               ('ANIM', "Animation", "High and Low Quality of animations and film sections", 'RENDER_ANIMATION', 1)])
    name_pattern: EnumProperty(name="File Names", items=core.NAME_PATTERNS, default='NAME_CAM')
    name_template: StringProperty(
        name="Template", default="{name}_{camera}",
        description="File name of renders: {name} {camera} {quality} {date} {scene} and the scene's own "
        "properties, e.g. {Farbe} ({NCS}) - {Lasur} - {camera}; the number comes after it")
    output_name: StringProperty(
        name="Name",
        description="Name for the folder and the files. Empty = name of the blend file",
        default="", options=set(),
    )
    aspect_x: IntProperty(name="Width", description="Aspect ratio, width part (the short side is 1080 px at 1x)",
                          min=1, max=999, soft_max=64, get=_get_aspect(0), set=_set_aspect(0), options=set())
    aspect_y: IntProperty(name="Height", description="Aspect ratio, height part (the short side is 1080 px at 1x)",
                          min=1, max=999, soft_max=64, get=_get_aspect(1), set=_set_aspect(1), options=set())
    format_preset: EnumProperty(
        name="Format", description="Resolution of the active camera or the scene",
        items=_FORMAT_ITEMS, get=_get_format, set=_set_format, options=set(),
    )
    next_uid: IntProperty(default=1, options={'HIDDEN'})
    quality: EnumProperty(
        name="Quality",
        items=[
            ('LOW', "Low Quality", "Quick test: reduced resolution and samples (see Preferences)"),
            ('HIGH', "High Quality", "With the render settings of the scene"),
        ],
        default='LOW',
        options=set(),
    )
    mode: EnumProperty(
        name="Mode",
        items=[
            ('STILL', "Still", "Images (the default of entries without their own)"),
            ('ANIM', "Film", "Films (only for entries of older files)"),
        ],
        default='STILL',
        options=set(),
    )
    motion_ease: EnumProperty(
        name="Ease", items=(('SMOOTH', "Smooth", "Slow at the start and the end"),
                            ('LINEAR', "Linear", "The same speed all the way (a turntable that loops)")),
        default='SMOOTH', options=set())
    anim_track: StringProperty(name="Track", description="The track that is edited (Animation tab)",
                               default="", options={'SKIP_SAVE'})
    anim_start: IntProperty(name="Start", description="Where the keys start: moves the whole animation",
                            get=lambda s: _tracks().get_start(s), set=lambda s, v: _tracks().set_start(s, v),
                            options=set())
    anim_length: IntProperty(name="Length", description="How many frames it takes: shorter is faster",
                             min=1, get=lambda s: _tracks().get_length(s),
                             set=lambda s, v: _tracks().set_length(s, v), options=set())
    anim_curve: EnumProperty(name="Curve", description="How it moves between the keys",
                             items=lambda _s, _c: _tracks().CURVE_ITEMS,
                             get=lambda s: _tracks().get_curve(s), set=lambda s, v: _tracks().set_curve_index(s, v),
                             options=set())
    motion_preset: EnumProperty(name="Preset", items=lambda _s, _c: _motion_items(), options=set(),
                                update=lambda s, _c: _motion_preset_changed(s))
    motion_amount: FloatProperty(name="Amount", description="How strong: degrees, % of the distance or frames "
                                 "(0 = the preset's own)", default=360.0, options=set())
    motion_reverse: BoolProperty(name="Other Way", description="The other direction (left instead of right, "
                                 "down instead of up, from white instead of black)", default=False, options=set())
    motion_from: IntProperty(name="From", description="First frame of the movement (0 = the section's start)",
                             default=0, min=0, options=set())
    motion_to: IntProperty(name="To", description="Last frame of the movement (0 = the section's end)",
                           default=0, min=0, options=set())
    cut_music: StringProperty(name="Music", description="Sound file under the film (Video Editor)",
                              subtype='FILE_PATH', options=set(), update=lambda s, _c: _cut_changed(s))
    cut_export_format: EnumProperty(
        name="Format", options=set(), default='MP4',
        items=[('MP4', "MP4 · H.264", "One video that plays everywhere"),
               ('H265', "MP4 · H.265", "Smaller file at the same quality (newer players)"),
               ('PRORES', "MOV · ProRes 422 HQ", "For further editing (large)"),
               ('WEBM', "WebM · VP9", "For the web"),
               ('PNG', "PNG Frames", "One PNG per frame, lossless")])
    cut_export_quality: EnumProperty(
        name="Quality", options=set(), default='HIGH',
        items=[('PERC_LOSSLESS', "Lossless", "Visually lossless, large file"), ('HIGH', "High", "Recommended"),
               ('MEDIUM', "Medium", "Smaller file"), ('LOW', "Low", "Small file, for previews")])
    cut_export_size: EnumProperty(
        name="Size", options=set(), default='100',
        items=[('100', "100 %", "The scene's resolution"), ('50', "50 %", "Half the width and height"),
               ('25', "25 %", "A quarter, to send around"),
               ('FRAMES', "As Rendered", "The size the frames have (1080 frames are not scaled up to the "
                "film's 2K, 4K frames come out in 4K)")])
    cut_export_range: EnumProperty(
        name="Range", options=set(), default='ALL',
        items=[('ALL', "Whole Film", "All strips"),
               ('PREVIEW', "Preview Range", "Only the timeline's preview range (Ctrl P in the timeline)"),
               ('CLIP', "Active Clip", "Only the clip that is selected")])
    farm_on: BoolProperty(name="Render Farm", description="Every render (stills and sections) goes to the "
                          "ZHdK render farm over the DDE share and comes back by itself: stills into the "
                          "renders, a section's frames into the Video Editor", default=False, options=set())
    farm_sort: EnumProperty(
        name="Farm Order", options=set(), default='SHORT', update=lambda self, ctx: _farm_sort(self, ctx),
        description="Which job the render Macs take next (Low Quality always before High Quality)",
        items=[('SHORT', "Shortest First", "The job with the fewest frames left first: an almost finished job "
                                           "or a short one is done soon", 'SORTSIZE', 0),
               ('ORDER', "As Sent", "In the order the jobs were sent", 'SORTTIME', 1)])
    farm_resend: EnumProperty(
        name="After a Restart", options=set(), default='ASK',
        description="Frames of a section that are neither here nor on the farm after Blender was closed",
        items=[('ASK', "Ask", "Show what is missing and send it with one click", 'QUESTION', 0),
               ('AUTO', "Send by Itself", "Send only the missing frames again, from the film's scene", 'PLAY', 1),
               ('OFF', "Only Show", "Show what is missing, send nothing", 'HIDE_OFF', 2)])
    farm_mode: EnumProperty(
        name="Render Farm", options=set(),
        items=[('OFF', "This Mac", "Renders run on this Mac", 'DESKTOP', 0),
               ('ON', "Render Farm", "Renders go to the ZHdK workers and come back by themselves (images into "
                                     "the renders, a film's frames into the Video Editor)", 'NETWORK_DRIVE', 1)],
        get=lambda self: 1 if self.farm_on else 0,
        set=lambda self, value: setattr(self, "farm_on", bool(value)))
    cut_export_skip: StringProperty(name="Left Out", description="Sections left out of the export (one per line)",
                                    default="", options=set())
    cut_export_split: EnumProperty(
        name="Files", options=set(), default='ONE',
        items=[('ONE', "One File", "The chosen sections in one video, one after the other", 'FILE_MOVIE', 0),
               ('EACH', "Per Section", "One video per chosen section", 'DOCUMENTS', 1)])
    cut_export_music: BoolProperty(name="With Music", description="The music strip goes into the video",
                                   default=True, options=set())
    cut_export_name: StringProperty(name="File Name", description="Name of the export (empty: the scene's "
                                    "name); an older file of that name goes to archiv", default="", options=set())
    cut_bpm: FloatProperty(name="BPM", description="Beats per minute of the music: section lengths on whole "
                           "beats (0 = none)", default=0.0, min=0.0, max=300.0, options=set())
    film_parts: IntProperty(
        name="Parts", description="A film renders in this many parts, one after the other (each part also as "
        "its own video); in its own process, so it goes on when Blender crashes and resumes where it stopped",
        default=1, min=1, max=24, options=set())
    look_glow: FloatProperty(name="Glow", description="Soft glow around bright parts (compositor)",
                             default=0.0, min=0.0, max=1.0, subtype='FACTOR', options=set(), update=_look_changed)
    look_contrast: FloatProperty(name="Contrast", description="More contrast (compositor)",
                                 default=0.0, min=0.0, max=1.0, subtype='FACTOR', options=set(), update=_look_changed)
    look_vignette: FloatProperty(name="Vignette", description="Darker corners (compositor)",
                                 default=0.0, min=0.0, max=1.0, subtype='FACTOR', options=set(), update=_look_changed)
    look_saturation: FloatProperty(name="Saturation", description="How strong the colors are: 0 = gray, 1 = as "
                                   "rendered (compositor)", default=1.0, min=0.0, max=2.0, soft_max=1.5,
                                   options=set(), update=_look_changed)
    # Refine tab: adjustments of the finished render (image_edit), -100 … 100, exposure in stops
    edit_exposure: FloatProperty(name="Exposure", description="Brighter or darker, in stops", default=0.0,
                                 min=-4.0, max=4.0, soft_min=-2.0, soft_max=2.0, options=set(), update=_edit_changed)
    edit_contrast: FloatProperty(name="Contrast", description="Difference between light and dark parts",
                                 default=0.0, min=-100.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_highlights: FloatProperty(name="Highlights", description="Only the bright parts: darker (−) or brighter (+)",
                                   default=0.0, min=-100.0, max=100.0, precision=0, options=set(),
                                   update=_edit_changed)
    edit_shadows: FloatProperty(name="Shadows", description="Only the dark parts: brighter (+) or darker (−)",
                                default=0.0, min=-100.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_temperature: FloatProperty(name="Temperature", description="Cooler, bluer (−) or warmer, more orange (+)",
                                    default=0.0, min=-100.0, max=100.0, precision=0, options=set(),
                                    update=_edit_changed)
    edit_tint: FloatProperty(name="Tint", description="Greener (−) or more magenta (+)", default=0.0,
                             min=-100.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_vibrance: FloatProperty(name="Vibrance", description="Stronger colors, mostly where they are weak",
                                 default=0.0, min=-100.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_saturation: FloatProperty(name="Saturation", description="All colors stronger (+) or grayer (−)",
                                   default=0.0, min=-100.0, max=100.0, precision=0, options=set(),
                                   update=_edit_changed)
    edit_whites: FloatProperty(name="Whites", description="The brightest parts: brighter (+) or softer (−)",
                               default=0.0, min=-100.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_blacks: FloatProperty(name="Blacks", description="The darkest parts: deeper (−) or lifted (+)",
                               default=0.0, min=-100.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_fade: FloatProperty(name="Fade", description="A matte, faded look: the blacks become gray", default=0.0,
                             min=0.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_vignette: FloatProperty(name="Vignette", description="Darker (−) or lighter (+) edges", default=0.0,
                                 min=-100.0, max=100.0, precision=0, options=set(), update=_edit_changed)
    edit_grain: FloatProperty(name="Grain", description="Film grain", default=0.0, min=0.0, max=100.0, precision=0,
                              options=set(), update=_edit_changed)
    background_mode: EnumProperty(
        name="Background",
        items=[
            ('NORMAL', "World", "The World (HDRI or color) as background: pick, rotate or generate an HDRI"),
            ('TRANSPARENT', "Transparent", "Transparent background, saved as PNG with alpha channel"),
            ('COLOR', "Color", "A color behind the image: Alpha Over in the compositor, shown in the viewport "
                       "(Material Preview / Rendered, camera view). Renders get exactly this color"),
        ],
        default='NORMAL',
        options=set(),
        update=background.on_mode,
    )
    background_color: FloatVectorProperty(
        name="Color", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
        default=(0.95, 0.95, 0.95), options=set(), update=background.on_color,
    )
    use_gradient: BoolProperty(name="Gradient", description="Vertical gradient: bottom color → top color",
                               default=False, options=set(), update=background.on_color)
    background_color_top: FloatVectorProperty(
        name="Top Color", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
        default=(1.0, 1.0, 1.0), options=set(), update=background.on_color,
    )
    noise_intensity: FloatProperty(
        name="Noise", description="Monochrome grain on the background (0 = none)",
        default=0.0, min=0.0, max=1.0, subtype='FACTOR', options=set(), update=background.on_color,
    )
    noise_size: FloatProperty(
        name="Noise Size", description="Size of the grain in pixels",
        default=1.0, min=1.0, soft_max=20.0, subtype='PIXEL', options=set(), update=background.on_color,
    )
    # World (see world_modes.py): an HDRI image, a studio painted from lights, or a sky by time of day
    world_mode: EnumProperty(
        name="World",
        items=[('IMAGE', "Image", "An HDRI image lights the scene"),
               ('STUDIO', "Studio", "A studio environment made of lights you place (like an HDRI light editor)"),
               ('SKY', "Sky", "A sky by time of day: day, golden hour, night")],
        default='IMAGE', options=set(), update=_world_mode_changed)
    hdri_pins: CollectionProperty(type=STUDIO_HdriPin)
    hdri_pin_index: IntProperty(default=-1, options=set())
    place_mode: EnumProperty(name="Place", description="How a click on the product places the open light",
                             items=PLACE_MODES, default='ILLUMINATION', options=set())
    # Looks: several lighting moods in this file (looks.py)
    light_looks: CollectionProperty(type=STUDIO_Look)
    light_look_index: IntProperty(default=-1, options=set())
    studio_ambient: FloatProperty(name="Ambient", description="Brightness of the studio around the lights",
                                  default=0.25, min=0.0, soft_max=2.0, options=set(), update=_pin_changed)
    studio_color: FloatVectorProperty(name="Ambient Color", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                                      default=(1.0, 1.0, 1.0), options=set(), update=_pin_changed)
    sky_time: FloatProperty(name="Time", description="Time of day (hours): the sun's height and direction follow",
                            default=14.0, min=0.0, max=24.0, step=25, precision=1, options=set(),
                            update=_sky_changed)
    sky_north: FloatProperty(name="North", description="Turns the sky: where north is", subtype='ANGLE',
                             default=0.0, options=set(), update=_sky_changed)
    # Environment tab (see environment.py)
    scene_preset: StringProperty(name="Scene Preset", default="", options=set())
    floor_mode: EnumProperty(
        name="Floor",
        items=[('NONE', "None", "No floor of our own"),
               ('FLOOR', "Floor", "A floor under the product"),
               ('COVE', "Cove", "A floor that curves up into a back wall (infinity cove), opposite the camera")],
        default='NONE', options=set(), update=_floor_changed)
    floor_color: FloatVectorProperty(name="Floor Color", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                                     default=(0.9, 0.9, 0.9), options=set(), update=_floor_look_changed)
    floor_roughness: FloatProperty(name="Roughness", description="0 = mirror-like reflections, 1 = matte",
                                   default=0.6, min=0.0, max=1.0, subtype='FACTOR', options=set(),
                                   update=_floor_look_changed)
    floor_size: FloatProperty(name="Size", description="Width of the floor as a multiple of the product's size",
                              default=6.0, min=2.0, soft_max=30.0, options=set(), update=_floor_changed)
    floor_curve: FloatProperty(name="Curve", description="How round the cove curves up into the wall",
                               default=0.35, min=0.0, max=1.0, subtype='FACTOR', options=set(),
                               update=_floor_changed)
    floor_shadow_catcher: BoolProperty(
        name="Shadow Catcher", description="The floor itself is invisible, only shadows and reflections on it "
        "stay (with a transparent or colored background)", default=False, options=set(),
        update=_floor_look_changed)
    haze_density: FloatProperty(name="Haze", description="Haze in the air: makes light beams visible (0 = off). "
                                "Slower renders", default=0.0, min=0.0, soft_max=0.2, options=set(),
                                update=_haze_changed)
    haze_color: FloatVectorProperty(name="Haze Color", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                                    default=(1.0, 1.0, 1.0), options=set(), update=_haze_changed)
    world_background_strength: FloatProperty(
        name="World Strength", description="Strength of the World's Background node (HDRI brightness)",
        min=0.0, soft_max=5.0, get=background.get_world_strength, set=background.set_world_strength,
        options=set(),
    )
    # Cameras (see cameras.py)
    show_cameras: BoolProperty(
        name="Show Cameras", description="Show the cameras in the viewport (hidden by default)",
        get=cameras.get_show, set=cameras.set_show, options=set(),
    )
    camera_locked: BoolProperty(
        name="Lock Camera",
        description="Fix position and rotation of the active camera so it cannot be moved by accident",
        get=cameras.get_lock, set=cameras.set_lock, options=set(),
    )
    cameras_hidden_once: BoolProperty(options={'HIDDEN'})
    samples_set_once: BoolProperty(options={'HIDDEN'})
    # Orbit (see orbit.py): applies to all cameras, stays until changed
    orbit_target: PointerProperty(
        type=bpy.types.Object, poll=_is_not_camera, update=orbit.on_target,
        name="Orbit Around",
        description="The camera circles around this object and looks at it. Empty = around the 3D cursor",
    )
    orbit_horizontal: FloatProperty(
        name="Horizontal", description="Angle around the object",
        subtype='ANGLE', get=orbit.get_horizontal, set=orbit.set_horizontal, options=set(),
    )
    orbit_vertical: FloatProperty(
        name="Vertical", description="Height above (+) or below (−) the object",
        subtype='ANGLE', min=-orbit.MAX_VERTICAL, max=orbit.MAX_VERTICAL,
        get=orbit.get_vertical, set=orbit.set_vertical, options=set(),
    )
    orbit_roll: FloatProperty(
        name="Roll", description="Tilt the camera around its view axis (0 = level horizon)",
        subtype='ANGLE', min=-math.pi, max=math.pi, soft_min=-math.radians(45), soft_max=math.radians(45),
        get=orbit.get_roll, set=orbit.set_roll, options=set(),
    )
    orbit_distance: FloatProperty(
        name="Distance", description="Distance to the center of the object",
        step=FINE_STEP, precision=3, subtype='DISTANCE', min=orbit.MIN_DISTANCE,
        get=orbit.get_distance, set=orbit.set_distance, options=set(),
    )
    orbit_height: FloatProperty(
        name="Height", description="Camera and the point it looks at move up or down together",
        step=FINE_STEP, precision=3, subtype='DISTANCE', get=orbit.get_height, set=orbit.set_height, options=set(),
    )
    orbit_side_offset: FloatProperty(
        name="Left / Right", description="Camera and the point it looks at move sideways together (0 = centered)",
        step=FINE_STEP, precision=3, subtype='DISTANCE', get=orbit.get_side, set=orbit.set_side, options=set(),
    )
    orbit_up_offset: FloatProperty(
        name="Up / Down", description="Camera and the point it looks at move up or down in the picture together "
                                      "(also in a straight top view; 0 = centered)",
        step=FINE_STEP, precision=3, subtype='DISTANCE', get=orbit.get_up, set=orbit.set_up, options=set(),
    )
    cam_ortho_scale: FloatProperty(
        name="Ortho Scale", description="Width the orthographic camera shows", min=0.001,
        step=FINE_STEP, precision=3, subtype='DISTANCE', get=_cam_value("ortho_scale", 1.0)[0],
        set=_cam_value("ortho_scale")[1], options=set())
    cam_focus_distance: FloatProperty(
        name="Distance", description="Distance to the sharp plane (depth of field)", min=0.0,
        step=FINE_STEP, precision=3, subtype='DISTANCE', get=_cam_value("focus_distance", 1.0)[0],
        set=_cam_value("focus_distance")[1], options=set())
    cam_clip_start: FloatProperty(
        name="Start", description="Nothing closer to the camera is drawn or rendered", min=0.0001,
        step=FINE_STEP, precision=4, subtype='DISTANCE', get=_cam_value("clip_start", 0.1)[0],
        set=_cam_value("clip_start")[1], options=set())
    cam_clip_end: FloatProperty(
        name="End", description="Nothing farther from the camera is drawn or rendered", min=0.001,
        step=FINE_STEP, precision=3, subtype='DISTANCE', get=_cam_value("clip_end", 100.0)[0],
        set=_cam_value("clip_end")[1], options=set())
    orbit_lift: FloatProperty(subtype='DISTANCE', options={'HIDDEN'})
    orbit_side: FloatProperty(subtype='DISTANCE', options={'HIDDEN'})
    orbit_up: FloatProperty(subtype='DISTANCE', options={'HIDDEN'})
    material_source: PointerProperty(
        type=bpy.types.Object, poll=_has_material, update=_material_pick_update,
        name="Link Material From",
        description="Pick an object (pipette): the selected objects use the same material – a change "
                    "applies to all of them. Unlink separates them again",
    )
    color_source: PointerProperty(
        type=bpy.types.Object, poll=_has_material, update=lambda self, ctx: _color_pick_update(self, ctx),
        name="Take Color From",
        description="Pick an object (pipette): only its color goes into the active material, "
                    "nothing is linked",
    )
    # Lights (see lights.py): the light edited in the Light tab and its own orbit object
    light_level: FloatProperty(
        name="Strength", description="Strength of all lights together in EV (+1 = twice as bright). "
                                       "The lights keep their ratio; presets keep this brightness",
        soft_min=-3.0, soft_max=3.0, min=-8.0, max=8.0, step=10, precision=1,
        get=lambda self: lights.get_level(self.id_data), set=lambda self, v: lights.set_level(self.id_data, v),
        options=set(),
    )
    active_light: PointerProperty(type=bpy.types.Object, poll=_is_light, name="Light")
    light_orbit_target: PointerProperty(
        type=bpy.types.Object, poll=_is_not_camera_or_light, update=lights.on_target,
        name="Orbit Around",
        description="Lights circle around this object and point at it. Independent of the camera's orbit object",
    )
    light_orbit_horizontal: FloatProperty(
        name="Horizontal", description="Angle around the object",
        subtype='ANGLE', get=lights.get_horizontal, set=lights.set_horizontal, options=set(),
    )
    light_orbit_vertical: FloatProperty(
        name="Vertical", description="Height above (+) or below (−) the object",
        subtype='ANGLE', min=-orbit.MAX_VERTICAL, max=orbit.MAX_VERTICAL,
        get=lights.get_vertical, set=lights.set_vertical, options=set(),
    )
    light_orbit_distance: FloatProperty(
        name="Distance", description="Distance to the center of the object",
        step=FINE_STEP, precision=3, subtype='DISTANCE', min=orbit.MIN_DISTANCE,
        get=lights.get_distance, set=lights.set_distance, options=set(),
    )
    # World / HDRI (see hdri.py)
    previous_world: PointerProperty(type=bpy.types.World, options={'HIDDEN'})
    hdri_choice: EnumProperty(
        name="Environment", description="HDRI from the HDRI folder (BlenderKit downloads are copied there)",
        items=hdri.enum_items, get=hdri.get_choice, set=hdri.set_choice, options=set(),
    )
    hdri_only_favorites: BoolProperty(name="Favorites Only", description="Show only favorite HDRIs",
                                      default=False, options=set())
    world_strength: FloatProperty(
        name="Strength", description="Brightness of the HDRI", min=0.0, soft_max=10.0,
        get=hdri.get_strength, set=hdri.set_strength, options=set(),
    )
    world_rotation: FloatProperty(
        name="Rotation Z", description="Turns the World (HDRI, image or sky) around the vertical axis",
        subtype='ANGLE', get=hdri.get_rotation, set=hdri.set_rotation, options=set(),
    )
    # For the per-camera resolution (see sync.py)
    last_camera: PointerProperty(type=bpy.types.Object, options={'HIDDEN'})
    base_resolution_x: IntProperty(options={'HIDDEN'})
    base_resolution_y: IntProperty(options={'HIDDEN'})


def _frame_update(_self, _context):
    sync.schedule_fit()


class STUDIO_Preferences(PropertyGroup):
    """Studio settings, shown in the extension's preferences (formerly their own add-on)."""

    krea_token: StringProperty(
        name="Krea API Token", subtype='PASSWORD',
        description="For refining renders in the Refine tab (krea.ai/app/api/tokens). Uses the API balance of "
                    "your Krea workspace, not the plan's credits")

    # Camera frame (passepartout) in the viewport, see sync.py
    frame_auto: BoolProperty(
        name="Auto Fit",
        description="Keep the camera frame centered and sized in the free part of the viewport",
        default=True, update=_frame_update,
    )
    frame_size: IntProperty(
        name="Size", description="How much of the free part of the viewport the frame fills "
                                 "(over 100 %: bigger than the free part, under sidebar and headers)",
        subtype='PERCENTAGE', min=20, max=400, soft_max=200, default=50, update=_frame_update,
    )
    frame_shift_x: IntProperty(
        name="Horizontal", description="Move the frame left (−) or right (+), in % of the free width",
        subtype='PERCENTAGE', min=-50, max=50, default=0, update=_frame_update,
    )
    frame_shift_y: IntProperty(
        name="Vertical", description="Move the frame down (−) or up (+), in % of the free height",
        subtype='PERCENTAGE', min=-50, max=50, default=0, update=_frame_update,
    )

    min_clipping: BoolProperty(
        name="Minimal Clipping",
        description="Clipping start of all cameras at 1 mm, so nothing close to the camera is cut off "
                    "(applied to every camera, also new ones and when a file is opened)",
        default=True, update=lambda self, ctx: _apply_clipping(),
    )
    # Material tab: what is shown
    mat_view: EnumProperty(
        name="Material View",
        items=[('COMPACT', "Compact", "Only the values chosen below"),
               ('FULL', "All Settings", "Every setting of the shader, like Properties › Material")],
        default='COMPACT')
    mat_show_color: BoolProperty(name="Color", default=True)
    mat_show_roughness: BoolProperty(name="Roughness", default=True)
    mat_show_metallic: BoolProperty(name="Metallic", default=True)
    mat_show_normal: BoolProperty(name="Normal / Bump", default=True)
    mat_show_emission: BoolProperty(name="Emission", default=False)
    mat_show_transmission: BoolProperty(name="Transmission", default=False)
    mat_show_coat: BoolProperty(name="Coat", default=False)
    mat_library_view: EnumProperty(
        name="Library View",
        items=[('TILES', "Tiles", "Previews in a grid", 'IMGDISPLAY', 0),
               ('LIST', "List", "One material per row, more at a glance", 'ALIGN_JUSTIFY', 1)],
        default='TILES')
    mat_preview: BoolProperty(name="Preview", description="Show a preview image of the material", default=True)
    mat_preview_size: EnumProperty(
        name="Preview Size",
        items=[('4', "S", "Small"), ('7', "M", "Medium"), ('10', "L", "Large")], default='7')
    material_preset_folder: StringProperty(
        name="Material Presets Folder",
        description="Folder for your material presets (material_presets.json). Empty = the Studio data folder",
        subtype='DIR_PATH', default="",
        update=lambda self, ctx: matpresets.reload(),
    )

    output_root: StringProperty(
        name="Output Folder",
        description="Where the renders go: a folder per file (<name> + suffix) with subfolders for "
                    "Low, High and Animation. Empty: right next to "
                    "the .blend file (unsaved files: Documents/AI Studio)",
        subtype='DIR_PATH',
        default="",
    )
    output_suffix: StringProperty(
        name="Folder Suffix", description="Appended to the file name for its render folder, e.g. Chair_renders",
        default="_renders")
    low_dir: StringProperty(name="Low Quality", description="Subfolder for Low Quality renders", default="low")
    high_dir: StringProperty(name="High Quality", description="Subfolder for High Quality renders", default="high")
    anim_dir: StringProperty(name="Animation", description="Subfolder for animations", default="animation")
    render_archive_dir: StringProperty(
        name="Archive", description="Subfolder for sorting images by hand (the add-on never writes there)",
        default="archive")
    camera_collection: StringProperty(
        name="Cameras", description="Collection for new cameras (an existing one of this name is used)",
        default="Camera")
    light_collection: StringProperty(
        name="Lights", description="Collection for new lights (an existing one of this name is used)",
        default="Light")
    archive_collection: StringProperty(
        name="Archive", description="Collection for replaced objects (e.g. the old CAD version): hidden, "
        "you delete them yourself", default="Archive")
    name_scheme: BoolProperty(
        name="Name Scheme",
        description="Cameras P_ (perspective) or O_ (orthographic), lights A_ (area), P_ (point), S_ (spot) or "
        "D_ (sun), then what they show or do and a number: P_side_01, O_front_01, A_key_01. Off: only "
        "\".001\" and old prefixes are fixed", default=True)
    temp_collection: StringProperty(
        name="Temporary", description="Collection for Claude's helper objects, emptied after each answer",
        default="temp")
    material_library: StringProperty(
        name="Base Materials",
        description="A .blend file with materials marked as assets: shown as a group in the Material tab's "
                    "library (empty: a 'Base Materials.blend' in one of your asset libraries)",
        subtype='FILE_PATH', default="")
    farm_share: StringProperty(
        name="Render Farm Share", subtype='DIR_PATH',
        description="The render farm's folder on the DDE share (queue/, renders/, _worker/): jobs go there as files, "
                    "the ZHdK Mac Studios render them",
        default="/Volumes/DDE/BDE_VID/BA/02_Studierende/Louis Widmer/Flamenco")
    low_resolution: IntProperty(
        name="Low: Resolution",
        description="Share of the scene resolution used for Low Quality",
        subtype='PERCENTAGE',
        default=50, min=1, max=100,
    )
    low_samples_percent: IntProperty(
        name="Low: Samples",
        description="Share of the High Quality samples (Render tab > Sampling) used for Low Quality",
        subtype='PERCENTAGE', default=50, min=1, max=100,
    )
    default_samples: IntProperty(
        name="High: Samples",
        description="Cycles samples for High Quality in new files and in files that still have Blender's "
                    "4096 (set once per scene; with Denoise and Noise Threshold 512 is enough for product shots)",
        default=512, min=1, max=65536,
    )
    auto_render: BoolProperty(
        name="Render Right Away",
        description="Start rendering as soon as a camera is added to the queue",
        default=True,
    )
    worker_gpu_only: BoolProperty(
        name="GPU Only",
        description="The queue renders on the GPU alone, without the CPU (on Apple Silicon much faster: "
                    "39 s instead of 96 s in a test). Off = the devices from Preferences › System",
        default=True,
    )
    notify: BoolProperty(
        name="Notify When Done",
        description="macOS notification with sound when a queue with several cameras is done",
        default=True,
    )
    hdri_folder: StringProperty(
        name="HDRI Folder",
        description="HDRI files (.hdr, .exr) in this folder and its subfolders appear in the Light tab "
                    "(empty: an 'HDRI' folder in the add-on's data folder)",
        subtype='DIR_PATH',
        default="",
    )

    def draw_renders(self, layout):
        """Preferences › Renders: where images go and how good they are."""
        col = layout.column()
        col.use_property_split = True
        col.prop(self, "output_root")
        col.prop(self, "default_samples")
        col.prop(self, "low_resolution")
        col.prop(self, "farm_share")
        col.prop(self, "low_samples_percent")
        col.separator()
        col.prop(self, "auto_render")
        col.prop(self, "notify")

    def draw_studio(self, layout):
        """Preferences › Studio: HDRIs, base materials, names, Krea."""
        col = layout.column()
        col.use_property_split = True
        col.prop(self, "hdri_folder")
        col.prop(self, "material_library")
        col.prop(self, "name_scheme")
        col.prop(self, "krea_token")

    def draw_advanced(self, layout):
        """Preferences › Advanced: the Studio part (folder names, collections, shortcuts)."""
        box = layout.box()
        box.label(text="Render Folders", icon='RENDER_STILL')
        col = box.column()
        col.use_property_split = True
        col.prop(self, "output_suffix")
        sub = col.column(heading="Subfolders", align=True)
        for key in ("low_dir", "high_dir", "anim_dir"):
            sub.prop(self, key)
        col.prop(self, "worker_gpu_only")
        col.prop(self, "material_preset_folder")

        box = layout.box()
        box.label(text="Collections and Shortcuts", icon='OUTLINER_COLLECTION')
        col = box.column()
        col.use_property_split = True
        info = col.row()
        info.active = False
        info.label(text="Every scene: Camera, Set, Light, Object, Archiv, TEMP", icon='OUTLINER_COLLECTION')
        col.separator()
        for idname, _key, _modifiers, props, label in SHORTCUTS:
            kmi = _user_keymap_item(idname, props)
            if kmi is not None:
                row = col.row()
                row.label(text=label)
                row.prop(kmi, "type", text="", full_event=True)
        col.label(text="The shortcuts also work in the Node and Image Editor and in Edit Mode")


def _apply_clipping():
    try:
        cameras.apply_min_clipping()
    except Exception as ex:
        print("AI Studio: clipping:", ex)
