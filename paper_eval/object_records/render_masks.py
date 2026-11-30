import bpy, json, sys, os
from mathutils import Vector
args = sys.argv[sys.argv.index("--") + 1:]; out, manifest_path = args[0], args[1]; os.makedirs(out, exist_ok=True)
scene = bpy.context.scene
rooms = {r["room_id"]: r["bounds_m"] for r in json.load(open(manifest_path))["rooms"]}

def label_of(o):
    cur = o
    while cur is not None:
        ks = cur.keys()
        for k in ("entity_id", "source_node_entity_id"):
            if k in ks: return "entity:" + str(cur[k])
        if "portal_id" in ks: return "portal:" + str(cur["portal_id"])
        if "structural_object_id" in ks: return "structure:" + str(cur["structural_object_id"])
        cur = cur.parent
    return "other:" + o.name

proxy_coll = bpy.data.collections.get("99_Collision_Proxies")
proxy_objs = set(proxy_coll.all_objects) if proxy_coll else set()
meshes = []
for o in scene.objects:
    if o.type != "MESH": continue
    if o in proxy_objs or str(o.get("kind", "")).startswith("door_swing_keepout"):
        o.hide_render = True; continue
    if not o.hide_render: meshes.append(o)
labels = sorted({label_of(o) for o in meshes}); index = {lab: i + 1 for i, lab in enumerate(labels)}
aabb = {}
for o in meshes:
    lab = label_of(o); pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
    lo = [min(p[i] for p in pts) for i in range(3)]; hi = [max(p[i] for p in pts) for i in range(3)]
    a = aabb.get(lab); aabb[lab] = [lo, hi] if a is None else [[min(a[0][i], lo[i]) for i in range(3)], [max(a[1][i], hi[i]) for i in range(3)]]

def center(lab):
    lo, hi = aabb[lab]; return Vector([(lo[i] + hi[i]) / 2 for i in range(3)])
targets = {"kitchen": ("kitchen", "entity:kitchen_counter"), "dining": ("dining", "entity:dining_table"),
           "living": ("living", "entity:media_console"), "master": ("master", "entity:nightstand")}
cams = {}
for name, (room, lab) in targets.items():
    x0, y0, x1, y1 = rooms[room]; t = center(lab); t.z = 0.6; m = 0.35
    corners = [Vector((x, y, 1.55)) for x in (x0 + m, x1 - m) for y in (y0 + m, y1 - m)]
    loc = max(corners, key=lambda c: (c.x - t.x) ** 2 + (c.y - t.y) ** 2)
    cd = bpy.data.cameras.new("pilot_" + name); cd.lens = 14; cd.clip_start = 0.05
    co = bpy.data.objects.new("pilot_" + name, cd); scene.collection.objects.link(co)
    co.location = loc; co.rotation_euler = (t - loc).to_track_quat("-Z", "Y").to_euler(); cams[name] = co

r = scene.render; r.engine = "CYCLES"; scene.cycles.device = "CPU"
r.resolution_x, r.resolution_y, r.resolution_percentage = 800, 550, 100
r.threads_mode = "FIXED"; r.threads = 32; r.dither_intensity = 0.0
r.image_settings.file_format = "PNG"; r.image_settings.color_mode = "RGB"; r.image_settings.color_depth = "8"
scene.cycles.samples = 96; scene.cycles.use_denoising = True
for name, co in cams.items():
    scene.camera = co; r.filepath = os.path.join(out, "rgb_%s.png" % name); bpy.ops.render.render(write_still=True)

mat = bpy.data.materials.new("pilot_id"); mat.use_nodes = True; nt = mat.node_tree; nt.nodes.clear()
info = nt.nodes.new("ShaderNodeObjectInfo"); em = nt.nodes.new("ShaderNodeEmission"); outn = nt.nodes.new("ShaderNodeOutputMaterial")
nt.links.new(info.outputs["Color"], em.inputs["Color"]); nt.links.new(em.outputs["Emission"], outn.inputs["Surface"])
for o in meshes:
    i = index[label_of(o)]; o.color = ((i % 256) / 255.0, (i // 256) / 255.0, 0.0, 1.0)
    if len(o.material_slots) == 0: o.data.materials.append(mat)
    for s in o.material_slots: s.link = "OBJECT"; s.material = mat
    for md in list(o.modifiers):
        if md.type == "NODES": md.show_render = False
for o in scene.objects:
    if o.type == "LIGHT": o.hide_render = True
if scene.world: scene.world.use_nodes = False; scene.world.color = (0, 0, 0)
scene.cycles.samples = 1; scene.cycles.use_denoising = False; scene.cycles.filter_width = 0.01; scene.cycles.max_bounces = 0
scene.view_settings.view_transform = "Raw"; scene.view_settings.look = "None"; scene.view_settings.exposure = 0; scene.view_settings.gamma = 1
for name, co in cams.items():
    scene.camera = co; r.filepath = os.path.join(out, "idx_%s.png" % name); bpy.ops.render.render(write_still=True)
cam_info = {n: {"location": list(c.location), "rotation_euler": list(c.rotation_euler), "lens_mm": c.data.lens, "resolution": [800, 550]} for n, c in cams.items()}
json.dump({"index": index, "aabb": aabb, "cameras": cam_info, "encoding": "id = R + 256*G (8-bit PNG, Raw, dither 0)"}, open(os.path.join(out, "mask_index.json"), "w"), indent=1)
print("DONE labels", len(labels))
