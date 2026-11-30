import bpy, json, sys, os
from mathutils import Vector
args = sys.argv[sys.argv.index("--") + 1:]; out, manifest_path = args[0], args[1]
scene = bpy.context.scene; rooms = {r["room_id"]: r["bounds_m"] for r in json.load(open(manifest_path))["rooms"]}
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
proxy = bpy.data.collections.get("99_Collision_Proxies"); proxy_objs = set(proxy.all_objects) if proxy else set()
meshes = []
for o in scene.objects:
    if o.type != "MESH": continue
    if o in proxy_objs or str(o.get("kind", "")).startswith("door_swing_keepout"): o.hide_render = True; continue
    if not o.hide_render: meshes.append(o)
index = json.load(open(os.path.join(out, "mask_index.json")))["index"]
dg = bpy.context.evaluated_depsgraph_get()
tgt_obj = [o for o in meshes if label_of(o) == "entity:dining_table"]
pts = [o.matrix_world @ Vector(c) for o in tgt_obj for c in o.bound_box]
t = Vector([sum(p[i] for p in pts) / len(pts) for i in range(3)]); t.z = 0.7
x0, y0, x1, y1 = rooms["dining"]; best = None
for i in range(7):
    for j in range(9):
        for z in (1.6, 2.2):
            c = Vector((x0 + 0.25 + (x1 - x0 - 0.5) * i / 6, y0 + 0.25 + (y1 - y0 - 0.5) * j / 8, z))
            d = t - c
            hit, loc, nrm, fi, ob, mx = scene.ray_cast(dg, c, d.normalized(), distance=d.length + 0.5)
            if hit and ob is not None and label_of(ob) == "entity:dining_table":
                score = d.length
                if best is None or score > best[0]: best = (score, c)
print("dining camera", best)
cd = bpy.data.cameras.new("pilot_dining2"); cd.lens = 16; cd.clip_start = 0.05
cam = bpy.data.objects.new("pilot_dining2", cd); scene.collection.objects.link(cam)
cam.location = best[1]; cam.rotation_euler = (t - best[1]).to_track_quat("-Z", "Y").to_euler()
top = bpy.data.cameras.new("pilot_top"); top.type = "ORTHO"; top.ortho_scale = 15.6; top.clip_start = 0.1
camt = bpy.data.objects.new("pilot_top", top); scene.collection.objects.link(camt)
camt.location = (4.42, 7.4, 2.9); camt.rotation_euler = (0, 0, 0)
r = scene.render; r.engine = "CYCLES"; scene.cycles.device = "CPU"; r.threads_mode = "FIXED"; r.threads = 32; r.dither_intensity = 0.0
r.image_settings.file_format = "PNG"; r.image_settings.color_mode = "RGB"; r.image_settings.color_depth = "8"
scene.cycles.samples = 96; scene.cycles.use_denoising = True
r.resolution_x, r.resolution_y = 800, 550; scene.camera = cam; r.filepath = os.path.join(out, "rgb_dining2.png"); bpy.ops.render.render(write_still=True)
ceil = [o for o in meshes if o.get("geometry_role") == "full_house_top_plate" or "ceiling" in o.name.lower()]
for o in ceil: o.hide_render = True
if scene.world:
    scene.world.use_nodes = False; scene.world.color = (0.8, 0.8, 0.8)
r.resolution_x, r.resolution_y = 560, 990; scene.camera = camt; r.filepath = os.path.join(out, "rgb_top.png"); bpy.ops.render.render(write_still=True)
for o in ceil: o.hide_render = False
mat = bpy.data.materials.new("pilot_id"); mat.use_nodes = True; nt = mat.node_tree; nt.nodes.clear()
info = nt.nodes.new("ShaderNodeObjectInfo"); em = nt.nodes.new("ShaderNodeEmission"); on = nt.nodes.new("ShaderNodeOutputMaterial")
nt.links.new(info.outputs["Color"], em.inputs["Color"]); nt.links.new(em.outputs["Emission"], on.inputs["Surface"])
for o in meshes:
    i = index.get(label_of(o), 0); o.color = ((i % 256) / 255.0, (i // 256) / 255.0, 0.0, 1.0)
    if len(o.material_slots) == 0: o.data.materials.append(mat)
    for s in o.material_slots: s.link = "OBJECT"; s.material = mat
for o in scene.objects:
    if o.type == "LIGHT": o.hide_render = True
scene.world.color = (0, 0, 0)
scene.cycles.samples = 1; scene.cycles.use_denoising = False; scene.cycles.filter_width = 0.01; scene.cycles.max_bounces = 0
scene.view_settings.view_transform = "Raw"; scene.view_settings.look = "None"; scene.view_settings.exposure = 0; scene.view_settings.gamma = 1
r.resolution_x, r.resolution_y = 800, 550; scene.camera = cam; r.filepath = os.path.join(out, "idx_dining2.png"); bpy.ops.render.render(write_still=True)
print("DONE")
